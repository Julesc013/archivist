"""Linux + bubblewrap. Run in kit root with its tests on PYTHONPATH.

Reproduce ENOSPC on a private tmpfs. No volume argument or host-space fallback.
Test control receipt commits, process death, direct continuation and clean retry.
"""

import errno
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

if not __debug__:
    raise SystemExit("Enable assertions for qualification")
sys.path.insert(0, str(Path.cwd()))
from approval_helpers import approved_arguments, reviewed_app
from archivist import __commit__, evidence
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem

MIB = 1024**2
LIMIT = 48 * MIB
SCRIPT = [sys.executable, "-B", str(Path(__file__).resolve())]


def volume(root, limit=LIMIT):
    path = root / "limited"
    assert path.resolve() == path and path.is_mount() and root.is_mount()
    assert shutil.disk_usage(path).total == limit
    assert any(
        line.split()[4] == str(path) and " - tmpfs " in line
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    )
    return path


def exhaust(root):
    path = volume(root)
    chunk = bytes(MIB)
    with (path / "fill").open("xb", buffering=0) as f:
        try:
            for _ in range(LIMIT // MIB + 2):
                f.write(chunk)
        except OSError as exc:
            assert exc.errno == errno.ENOSPC
        else:
            raise AssertionError("Expected ENOSPC in the isolated mount")
    assert shutil.disk_usage(path).free == 0


def full(exc):
    if isinstance(exc, sqlite3.Error):
        assert exc.sqlite_errorcode == sqlite3.SQLITE_FULL, repr(exc)
        return exc.sqlite_errorname
    assert exc.errno == errno.ENOSPC, repr(exc)
    return "ENOSPC"


def crash(root, after):
    mount_root = root
    control = volume(root) / ("post" if after else "control")
    if after:
        root = root / "after"
        root.mkdir()
    source = root / "input"
    source.mkdir()
    for i in range(100):
        (source / str(i)).write_bytes(b"example")
    app = reviewed_app(control)
    journal = Journal(control)
    args = approved_arguments(
        app, "export", dict(root=str(source), retain=True, output=str(root / "base.ap2"))
    )
    first = journal.run_session(app, "export", args, Progress())
    source.rename(root / "unplugged")
    event, publish = journal.event, journal.publish_binding
    progress = Progress()

    def commit(store, ident, kind, *args, **kwargs):
        event(store, ident, kind, *args, **kwargs)
        # Exhaust space after writing all completion rows, before SQLite commit.
        if kind == "COMPLETE":
            subprocess.run(SCRIPT + ["fill", str(mount_root)], check=True, timeout=15)

    def acknowledge(row):
        if row["state"] == "COMPLETE":
            subprocess.run(SCRIPT + ["fill", str(mount_root)], check=True, timeout=15)
        publish(row)

    hook = ("publish_binding", acknowledge) if after else ("event", commit)
    with patch.object(journal, *hook):
        try:
            journal.run_session(
                app,
                "ram_plan",
                dict(project=first["project"], policy=dict(group_depth=2)),
                progress,
            )
        except (OSError, sqlite3.Error) as exc:
            failure = full(exc)
        else:
            raise AssertionError("Expected the receipt to fail")
    current = app.call("ram_current")
    assert current["proposals"] == 2
    if after:
        assert current["checkpoint"]["job"] == progress.job_id
    else:
        assert "checkpoint" not in current and current["recovery_gap"]
    print(
        json.dumps(dict(error=failure, job=progress.job_id, base=first["checkpoint"])), flush=True
    )
    os._exit(23)


def restart(root, after):
    mode = "acknowledge" if after else "crash"
    run = subprocess.run(SCRIPT + [mode, str(root)], stdout=subprocess.PIPE, timeout=90)
    assert run.returncode == 23, run
    info = json.loads(run.stdout)
    limited = volume(root)
    (limited / "fill").unlink()
    control = limited / ("post" if after else "control")
    app = reviewed_app(control)
    journal = Journal(control)
    journal.recover()
    state = "COMPLETE" if after else "INTERRUPTED"
    assert journal.show(info["job"])["state"] == state
    entries = app.call("ram_current", dict(recoveries=True))["recoveries"]
    job = info["base"]["job"]
    assert [entry["job"] for entry in entries] == ([info["job"], job] if after else [job])
    if after:
        latest = app.call("ram_plan", dict(retain=True, recover_job=info["job"]))
        assert latest["proposals"] == 2
        assert (
            latest["plan"]["fingerprint"]
            == journal.show(info["job"])["result"]["plan"]["fingerprint"]
        )
        app.trials.close()
        return dict(error=info["error"], state=state, saved=2)
    saved = app.call("ram_plan", dict(retain=True, recover_job=job))
    assert saved["plan"]["fingerprint"] == info["base"]["fingerprint"]
    again = journal.run_session(
        app, "ram_plan", dict(project=saved["project"], policy=dict(group_depth=2)), Progress()
    )
    assert again["proposals"] == 2 and again["checkpoint"]["previous"] == job
    with journal.connection() as store:
        assert store.db.execute("PRAGMA integrity_check").fetchall()[0][0] == "ok"
    app.trials.close()
    return dict(error=info["error"], state="INTERRUPTED", saved=1, retried=2)


def continuation(root):
    limited = volume(root)
    target = limited / "Workspace"
    with Store.in_memory(16 * MIB) as store:
        store.db.execute("CREATE TABLE generated AS SELECT zeroblob(4194304) AS payload")
        store.db.commit()

        class Flood(Progress):
            def update(self, done, path=""):
                super().update(done, path)
                if done and path == "SQLite snapshot" and not (limited / "fill").exists():
                    exhaust(root)

        try:
            evidence.import_workspace(None, target, Flood(), retained=store)
        except Problem as exc:
            assert exc.code == "IMPORT_SPACE" and exc.detail["free_bytes"] == 0, exc
            failure = exc.code
        except (OSError, sqlite3.Error) as exc:
            failure = full(exc)
        else:
            raise AssertionError("Expected the backup to fail")
        assert not target.exists() and not list(limited.glob(".Workspace.partial-*")), [
            (p.name, p.stat().st_size) for p in limited.glob(".Workspace.partial-*/*")
        ]
        (limited / "fill").unlink()
        evidence.import_workspace(None, target, Progress(), retained=store)
    db = sqlite3.connect(target / "workspace.sqlite")
    try:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("SELECT length(payload) FROM generated").fetchone() == (4 * MIB,)
    finally:
        db.close()
    return dict(error=failure, partials=0, retry="ok")


def export_failure(root):
    """Fill only the independently limited mount, after exclusive AP2 creation."""
    limited = volume(root)
    output = limited / "Retry.ap2"
    other = limited / ".Retry.ap2.partial-earlier"
    other.write_bytes(b"unrelated")
    source = root / "for-export"
    source.mkdir()
    for i in range(1000):
        (source / str(i)).write_bytes(b"input")
    app = reviewed_app(root / "export-control")
    journal = Journal(app.workspace)
    args = approved_arguments(
        app, "export", dict(root=str(source), retain=True, output=str(output), no_disk_scratch=True)
    )

    class Flood(Progress):
        def phase(self, name, *args, **kwargs):
            super().phase(name, *args, **kwargs)
            if name == "Compress evidence":
                assert len(list(limited.glob(".Retry.ap2.partial-*"))) == 2
                # A competing process owns the filler. The job is only approved for the AP2 path.
                subprocess.run(SCRIPT + ["fill", str(root)], check=True, timeout=15)

    try:
        journal.run_session(app, "export", args, Flood())
    except Problem as exc:
        if exc.code == "EXPORT_SPACE":
            assert exc.detail["free_bytes"] == 0
            failure = exc.code
        else:
            assert exc.detail.get("errno") == errno.ENOSPC, exc
            failure = "ENOSPC"
        project = exc.detail["retained_project"]
    else:
        raise AssertionError("Expected the compressed output to run out of space")
    assert not output.exists() and list(limited.glob(".Retry.ap2.partial-*")) == [other]
    assert other.read_bytes() == b"unrelated" and not app.call("ram_current")["saved"]
    assert not app.call("ram_current", {"recoveries": True})["recoveries"]
    (limited / "fill").unlink()
    source.rename(root / "absent-export-source")
    retry = approved_arguments(app, "export", dict(project=project, output=str(output)))
    saved = journal.run_session(app, "export", retry, Progress())
    app.trials.close()
    restored = app.call("ram_plan", dict(retain=True, recover_job=saved["checkpoint"]["job"]))
    assert restored["plan"]["fingerprint"] == saved["checkpoint"]["fingerprint"]
    assert restored["plan"]["counts"]["files"] == 1000
    assert other.read_bytes() == b"unrelated"
    app.trials.close()
    return dict(
        error=failure,
        partials=0,
        unrelated_unchanged=True,
        recovered_plan_files=restored["plan"]["counts"]["files"],
    )


def isolated(script, limit=LIMIT):
    """Run a qualification driver with one disposable, independently limited mount."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td).resolve()
        subprocess.run(
            [
                "bwrap",
                "--unshare-user",
                "--ro-bind",
                "/",
                "/",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--size",
                str(128 * MIB),
                "--tmpfs",
                str(root),
                "--dir",
                str(root / "limited"),
                "--size",
                str(limit),
                "--tmpfs",
                str(root / "limited"),
                "--",
                *script,
                "isolated",
                str(root),
            ],
            env=dict(os.environ, TMPDIR=str(root), ARCHIVIST_CONFIG_HOME=str(root / "config")),
            check=True,
            timeout=180,
        )


def main():
    if len(sys.argv) == 1:
        isolated(SCRIPT)
    else:
        _, mode, name = sys.argv
        root = Path(name)
        if mode == "fill":
            exhaust(root)
            return
        if mode in ("crash", "acknowledge"):
            crash(root, mode == "acknowledge")
        assert mode == "isolated"
        result = dict(
            commit=__commit__,
            sqlite=sqlite3.sqlite_version,
            tmpfs_bytes=LIMIT,
            control=restart(root, False),
            acknowledgement=restart(root, True),
            continuation=continuation(root),
            export=export_failure(root),
            status="PASS",
        )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
