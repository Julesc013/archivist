"""Linux only. Measure a reviewed RAM save, offline edits and process recovery.

Run with an extracted portable kit and its tests on PYTHONPATH. Only generated
sparse files in one new temporary directory are touched. No payload is archived.
"""

import argparse
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import resource
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from approval_helpers import approved_arguments, reviewed_app
from archivist import __commit__, __version__, evidence, inventory
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.util import Problem, canonical, hash_file


def footprint(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def measured(fn):
    start = time.monotonic()
    value = fn()
    return value, round(time.monotonic() - start, 4)


def limited_save(base):
    """Constrain compressed output in this disposable process, leaving control history writable."""
    control, source, output = base / "Control", base / "Files", base / "Limited.ap20"
    source.mkdir()
    for i in range(1000):
        (source / str(i)).touch()
    app = reviewed_app(control)
    journal = Journal(control)
    original = evidence._export_image

    @contextmanager
    def capped(*args):
        with original(*args) as image:
            old = resource.getrlimit(resource.RLIMIT_FSIZE)
            handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (4096, old[1]))
                yield image
            finally:
                resource.setrlimit(resource.RLIMIT_FSIZE, old)
                signal.signal(signal.SIGXFSZ, handler)

    args = approved_arguments(
        app, "export", dict(root=str(source), output=str(output), retain=True, no_disk_scratch=True)
    )
    with patch.object(evidence, "_export_image", capped):
        try:
            journal.run_session(app, "export", args, Progress())
        except Problem as exc:
            assert exc.detail["errno"] == errno.EFBIG, exc
            project = exc.detail["retained_project"]
        else:
            raise AssertionError("a compressed write must have exceeded the file ceiling")
    assert not output.exists() and not app.call("ram_current")["saved"]
    assert not app.call("ram_current", {"recoveries": True})["recoveries"]
    (partial,) = base.glob(".Limited.ap20.partial-*")
    saved_partial = hash_file(partial)
    source.rename(base / "Unavailable")
    retry = approved_arguments(
        app, "export", dict(project=project, output=str(base / "Retry.ap20"))
    )
    with patch.object(inventory, "scan_filesystem", side_effect=AssertionError):
        saved = journal.run_session(app, "export", retry, Progress())
    assert hash_file(partial) == saved_partial and not output.exists()
    app.trials.close()
    restored = app.call("ram_plan", dict(retain=True, recover_job=saved["checkpoint"]["job"]))
    assert restored["plan"]["counts"]["files"] == 1000
    print(
        json.dumps(
            dict(
                commit=__commit__,
                method="RLIMIT_FSIZE",
                limit=4096,
                partial_bytes=partial.stat().st_size,
                partial_unchanged=True,
                retry_bytes=saved["bytes"],
                recovered_files=1000,
                status="PASS",
            ),
            indent=2,
        )
    )
    app.trials.close()


def limited_journal(base):
    """Allow the edit, then cap the control database on the completion connection."""
    control, source, output = base / "Control", base / "Files", base / "Original.ap20"
    for i in range(120):
        folder = source / (f"item-{i:03d}" + "-archive" * 13)
        folder.mkdir(parents=True)
        with (folder / "file.txt").open("xb") as f:
            f.truncate(200 * 1024**3)
    app = reviewed_app(control)
    journal = Journal(control)
    finish, connection = journal.finish, journal.connection
    report = dict(commit=__commit__, sqlite=sqlite3.sqlite_version, method="max_page_count")

    def run(action, **args):
        if action == "export":
            args = approved_arguments(app, action, args)
        return journal.run_session(app, action, args, Progress())

    @contextmanager
    def limited():
        with connection() as store:
            pages = store.db.execute("PRAGMA page_count").fetchone()[0]
            report["max_pages"] = store.db.execute(f"PRAGMA max_page_count={pages}").fetchone()[0]
            report["page_size"] = store.db.execute("PRAGMA page_size").fetchone()[0]
            yield store

    def cap(*args, **kwargs):
        with patch.object(journal, "connection", limited):
            finish(*args, **kwargs)

    first = run(
        "export",
        root=str(source),
        retain=True,
        output=str(output),
        policy=dict(group_depth=1, codec="none"),
    )
    source.rename(base / "Offline")
    with patch.object(journal, "finish", cap):
        try:
            run("ram_plan", project=first["project"], policy=dict(group_depth=2))
        except sqlite3.OperationalError as exc:
            report["error"] = exc.sqlite_errorname
            assert exc.sqlite_errorcode == sqlite3.SQLITE_FULL
        else:
            raise AssertionError("Expected the completion record to exceed the page ceiling")
    current = app.call("ram_current")
    assert current["proposals"] == 2 and "checkpoint" not in current and current["recovery_gap"]
    journal.recover()
    third = run("ram_plan", project=current["project"], policy=dict(group_depth=3))
    assert third["recovery_gap"] and "checkpoint" not in third
    entries = app.call("ram_current", dict(recoveries=True))["recoveries"]
    assert [item["job"] for item in entries] == [first["checkpoint"]["job"]]
    saved = run("export", project=third["project"], output=str(base / "New.ap20"))
    for key, expected in (("original", first), ("fresh", third)):
        app.trials.close()
        job = (first if key == "original" else saved)["checkpoint"]["job"]
        restored = app.call("ram_plan", dict(retain=True, recover_job=job))
        assert restored["plan"]["fingerprint"] == expected["plan"]["fingerprint"]
        report[key] = restored["proposals"]
    app.trials.close()
    assert report["original"] == 1 and report["fresh"] == 3
    print(json.dumps(dict(report, status="PASS"), indent=2))


def exercise(base, files):
    root, control, output = base / "Source", base / "Control", base / "Scan.ap20"
    suffixes = ["txt", "jpg", "zip", "json", "raw"]
    for i in range(files):
        folder = (
            root
            / ("set-%03d" % (i // 1000))
            / "one/two/three/four"
            / ("day-%02d" % (i // 100 % 10))
        )
        if i % 100 == 0:
            folder.mkdir(parents=True)
        with (folder / ("item-%08d." % i + suffixes[i % len(suffixes)])).open("xb") as f:
            f.truncate(8000000 + (i % 29) * 1000)
    app = reviewed_app(control)
    journal = Journal(control)
    request = dict(
        root=str(root),
        label="Original",
        retain=True,
        output=str(output),
        no_disk_scratch=True,
        ram_budget=256 * 1024**2,
        policy=dict(codec="none", group_depth=1, cache_mix=False),
    )

    def save():
        approved = approved_arguments(app, "export", request)
        return journal.run_session(app, "export", approved, Progress())

    value, elapsed = measured(save)
    assert value["plan"]["counts"]["files"] == files and value["saved"]
    assert value["export"]["database_image"] == "memory"
    receipt = dict(
        version=__version__,
        commit=__commit__,
        python=sys.version.split()[0],
        sqlite=sqlite3.sqlite_version,
        files=files,
        logical_bytes=value["plan"]["counts"]["logical_bytes"],
        save_seconds=elapsed,
        original_database_bytes=value["database_bytes"],
        save_bytes=output.stat().st_size,
        control_after_save=footprint(control),
        changes=[],
    )
    checked = output.stat()
    original_hash = value["export"]["sha256"]
    root.rename(base / "Disconnected")
    for depth in (4, 7, 16):
        edit = dict(
            project=value["project"], label=f"Depth {depth}", policy=dict(group_depth=depth)
        )
        value, elapsed = measured(lambda: journal.run_session(app, "ram_plan", edit, Progress()))
        assert value["plan"]["counts"]["exact_once"] and value["payload_bytes_read"] == 0
        assert (
            output.stat().st_mtime_ns == checked.st_mtime_ns and hash_file(output) == original_hash
        )
        receipt["changes"].append(
            dict(
                depth=depth,
                seconds=elapsed,
                database_bytes=value["database_bytes"],
                job_result_bytes=len(canonical(value)),
                link_bytes=len(canonical(value["checkpoint"])),
                control_bytes=footprint(control),
                groups=value["plan"]["counts"]["packages"],
            )
        )
    receipt.update(
        tip=value["checkpoint"]["job"],
        fingerprint=value["plan"]["fingerprint"],
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    (base / "expected.json").write_bytes(canonical(receipt))
    # Terminate this isolated child without closing the private connection.
    os._exit(23)


def check(base):
    app = reviewed_app(base / "Control")
    expected = json.loads((base / "expected.json").read_bytes())
    with patch.object(inventory, "scan_filesystem", side_effect=AssertionError):
        result, elapsed = measured(
            lambda: app.call("ram_plan", dict(retain=True, recover_job=expected["tip"]))
        )
    assert result["plan"]["fingerprint"] == expected["fingerprint"]
    assert result["proposals"] == 4 and not result["saved"] and not app.call("scans")
    assert result["plan"]["counts"]["files"] == expected["files"]
    assert app.call("ram_current", dict(recoveries=True))["recoveries"][0]["job"] == expected["tip"]
    assert result["payload_bytes_read"] == 0
    expected.update(
        recovery_seconds=elapsed,
        recovery_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        recovered_database_bytes=result["database_bytes"],
        control_after_recovery=footprint(base / "Control"),
        control_growth_bytes=expected["changes"][-1]["control_bytes"]
        - expected["control_after_save"],
        status="PASS",
    )
    app.trials.close()
    print(json.dumps(expected, indent=2))


if __name__ == "__main__":
    assert sys.platform.startswith("linux") and __debug__
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--worker", choices=("save", "recover", "limit", "journal"))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--journal-limit",
        dest="mode",
        action="store_const",
        const="journal",
        help="Limit SQLite growth while recording an offline change",
    )
    modes.add_argument(
        "--file-limit",
        dest="mode",
        action="store_const",
        const="limit",
        help="Exercise a real 4 KiB file ceiling and offline retry instead",
    )
    args = parser.parse_args()
    if args.worker:
        folder = Path(os.environ["RAM_FIXTURE"])
        if args.worker == "limit":
            limited_save(folder)
        elif args.worker == "journal":
            limited_journal(folder)
        elif args.worker == "save":
            exercise(folder, args.files)
        else:
            check(folder)
    else:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td).resolve()
            env = dict(
                os.environ, RAM_FIXTURE=str(folder), ARCHIVIST_CONFIG_HOME=str(folder / "config")
            )
            for op, rc in [(args.mode, 0)] if args.mode else [("save", 23), ("recover", 0)]:
                run = subprocess.run(
                    [sys.executable, __file__, "--files", str(args.files), "--worker", op], env=env
                )
                assert run.returncode == rc, run.returncode
