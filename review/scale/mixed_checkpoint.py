"""Linux mixed written/sparse scan, save, disconnect and fresh-process AP2 checks.

Run with the checkout and tests/ on PYTHONPATH and two disposable parent directories.
No file data is archived. Use --files 1000000 for the 8 TB logical case.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time

from approval_helpers import reviewed_app, approved_arguments
from archivist import __commit__, membership
from archivist.jobs import Journal
from archivist.progress import Progress
from scripts.benchmark_v2 import rss
from working_modes import written


def generate(root, files):
    root.mkdir()
    logical = 0
    for i in range(files):
        if i % 1000 == 0:
            if os.statvfs(root).f_bavail * os.statvfs(root).f_frsize < 512 * 1024**2:
                raise ValueError("Source is too full to continue")
            folder = root / "Collection" / ("Group-%05d" % (i // 1000))
            folder.mkdir(parents=True)
        name = hashlib.sha256(str(i).encode()).hexdigest()[:28]
        leaf = folder / (name + (".txt" if i % 2 else ".dat"))
        if i % 2:
            length = i % 256 + 1
            leaf.write_bytes(bytes([i % 256]) * length)
        else:
            length = 16_000_000
            with leaf.open("xb") as out:
                out.truncate(length)
            if not i and leaf.stat().st_blocks * 512 > 4096:
                raise ValueError("Choose a filesystem with sparse file support")
        logical += length
    return logical


def measurement(stage, action):
    w = written()
    start = time.monotonic()
    data = action()
    duration = time.monotonic() - start
    io = written()
    print(json.dumps(dict(stage=stage, seconds=duration, write_bytes=io - w, **rss())), flush=True)
    return data


def check(app, value, files, logical):
    counts = value["plan"]["counts"]
    assert counts["files"] == files and counts["logical_bytes"] == logical
    digest = hashlib.sha256()
    with app.trials.access_plan(value["plan_ref"], Progress()) as (store, plan):
        hi = store.db.execute("SELECT max(id) FROM nodes").fetchone()[0]
        seen = bytearray(hi + 1)
        n = groups = 0
        for row in store.db.execute(
            "SELECT id FROM packages WHERE plan_id=? AND kind='data' ORDER BY id", (plan["id"],)
        ):
            groups += 1
            digest.update(row[0].encode())
            with membership.identities(store, plan["id"], row[0]) as rows:
                for r in rows:
                    key = r["id"]
                    assert r["kind"] == "file" and not seen[key]
                    seen[key] = 1
                    n += 1
                    digest.update(key.to_bytes(8, "little"))
        assert n == files
        for r in store.db.execute("SELECT id FROM nodes WHERE kind='file' AND eligible=1"):
            assert seen[r[0]]
    return dict(
        assignment=digest.hexdigest(),
        files=n,
        groups=groups,
        database=value["database_bytes"],
        plan=plan["fingerprint"],
        scan=value["scan"]["fingerprint"],
    )


def run(stage, root, base, files, logical):
    control = base / "control"
    app = reviewed_app(control)
    meta = base / "expected.json"
    if stage == "save":
        value = measurement(
            "scan-and-plan",
            lambda: app.call(
                "ram_plan",
                dict(
                    root=str(root),
                    retain=True,
                    ram_budget=512 * 1024**2,
                    policy=dict(group_depth=4, target_slack=10, codec="none"),
                ),
            ),
        )
        root.rename(root.with_name("detached"))
        expected = check(app, value, files, logical)
        print(json.dumps(expected), flush=True)
        jobs = []
        for strict in (False, True):
            args = approved_arguments(
                app,
                "export",
                dict(
                    project=value["project"],
                    output=str(base / ("%s.ap2" % strict)),
                    no_disk_scratch=strict,
                ),
            )
            rec = measurement(
                "strict" if strict else "auto",
                lambda: Journal(control).run_session(app, "export", args, Progress()),
            )
            assert rec["readback"] and (not strict or rec["database_image"] == "memory")
            jobs.append(rec["checkpoint"]["job"])
            print(
                json.dumps(
                    {
                        k: rec[k]
                        for k in ("database_image", "database_bytes", "bytes", "format", "sha256")
                    }
                ),
                flush=True,
            )
        meta.write_text(json.dumps([expected, jobs]))
    else:
        assert not root.exists()
        expected, jobs = json.loads(meta.read_text())
        job = jobs[int(stage)]
        value = measurement(
            "reopen-" + stage, lambda: app.call("ram_plan", dict(retain=True, recover_job=job))
        )
        assert check(app, value, files, logical) == expected
        print(json.dumps({"offline": True, "equivalent": True}), flush=True)
    app.call("ram_discard", dict(project=value["project"]))


def main():
    if not __debug__ or not sys.platform.startswith("linux"):
        raise SystemExit("Use Linux with assertions enabled")
    if sys.argv[1:2] == ["worker"]:
        run(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6]))
        return
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("control", type=Path)
    p.add_argument("--files", type=int, default=10000)
    args = p.parse_args()
    if not 1 <= args.files <= 1_000_000:
        p.error("Choose 1 to 1000000 files")
    source, control = args.source.resolve(), args.control.resolve()
    stats = os.statvfs(source)
    if stats.f_files and stats.f_favail < args.files * 1.05 + 1000:
        p.error("Insufficient free inodes on source")
    shared = source.stat().st_dev == control.stat().st_dev
    control_stats = os.statvfs(control)
    reserve = 2 * 1024**3
    if control_stats.f_bavail * control_stats.f_frsize < reserve:
        p.error("Insufficient free control space")
    if stats.f_bavail * stats.f_frsize < args.files * 2500 + 512 * 1024**2 + reserve * shared:
        p.error("Insufficient free source space")
    with tempfile.TemporaryDirectory(dir=source) as sd, tempfile.TemporaryDirectory(
        dir=control
    ) as cd:
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(Path(cd) / "config")
        root = Path(sd) / "source"
        logical = generate(root, args.files)
        print(
            json.dumps(
                dict(
                    commit=__commit__,
                    python=platform.python_version(),
                    host=platform.platform(),
                    sqlite=sqlite3.sqlite_version,
                    files=args.files,
                    logical=logical,
                    written=args.files // 2,
                    separate_devices=source.stat().st_dev != control.stat().st_dev,
                )
            ),
            flush=True,
        )
        for stage in ("save", "0", "1"):
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    __file__,
                    "worker",
                    stage,
                    str(root),
                    cd,
                    str(args.files),
                    str(logical),
                ],
                check=True,
            )
    assert not Path(sd).exists() and not Path(cd).exists()
    print(json.dumps(dict(cleanup=True)))


if __name__ == "__main__":
    main()
