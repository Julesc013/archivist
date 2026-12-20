"""Measure disposable scan, plan and export representations. No external input."""

from __future__ import annotations

import gzip
import hashlib
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "review/acquisition-study")]
from approval_helpers import approved_call, reviewed_app  # noqa: E402
from measure import create  # noqa: E402


def sizes(work):
    return sum(p.stat().st_size for p in work.rglob("*") if p.is_file())


def encode(name, data, level):
    if name == "gzip":
        return gzip.compress(data, compresslevel=level, mtime=0)
    return subprocess.run(
        ["zstd", "-q", "-c", "-%s" % level],
        input=data,
        stdout=subprocess.PIPE,
        check=True,
        timeout=90,
    ).stdout


def trial(root, mode):
    operation, arguments, logical, _ = create(root, mode, 10000, 0)
    work = root / "workspace"
    app = reviewed_app(work)
    scan = app.call(operation, arguments)
    assert scan["counts"]["eligible_files"] == 10000 and not scan["counts"]["errors"]
    after_scan = sizes(work)
    sid = scan["snapshot_id"]
    plan = approved_call(app, "plan", {"snapshots": [sid], "policy": {"codec": "none"}})
    assert plan["counts"]["logical_bytes"] == logical and plan["counts"]["exact_once"]
    planned = sizes(work)
    files = {}
    for action, arg, name in (
        ("export_inventory", {"snapshot_id": sid}, "scan"),
        ("handoff_export", {"plan_id": plan["id"]}, "plan"),
    ):
        target = root / (name + ".out")
        approved_call(app, action, dict(arg, output=str(target)))
        raw = target.read_bytes()
        data = gzip.decompress(raw) if name == "scan" else raw
        trials = []
        for codec, level in [
            ("gzip", 1),
            ("gzip", 9),
            ("zstd", 1),
            ("zstd", 3),
            ("zstd", 9),
            ("zstd", 19),
        ]:
            start = time.perf_counter()
            blob = encode(codec, data, level)
            elapsed = time.perf_counter() - start
            start = time.perf_counter()
            decoded = (
                gzip.decompress(blob)
                if codec == "gzip"
                else subprocess.run(
                    ["zstd", "-q", "-c", "-d"],
                    input=blob,
                    stdout=subprocess.PIPE,
                    check=True,
                    timeout=90,
                ).stdout
            )
            elapsed_read = time.perf_counter() - start
            assert decoded == data
            trials.append(
                dict(
                    codec=codec,
                    level=level,
                    bytes=len(blob),
                    seconds=round(elapsed, 5),
                    decode_seconds=round(elapsed_read, 5),
                )
            )
        files[name] = dict(
            as_exported=len(raw),
            decoded_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            trials=trials,
        )
    # A size-only ablation on an isolated copy. This deliberately breaks
    # fingerprints. Never reopen this copy as a real workspace.
    db = sqlite3.connect(str(root / "size-only.sqlite"))
    source = sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
    try:
        source.backup(db)
        db.execute("VACUUM")
        before = (root / "size-only.sqlite").stat().st_size
        db.execute("UPDATE nodes SET mtime_ns=NULL,ctime_ns=NULL")
        db.commit()
        db.execute("VACUUM")
        after = (root / "size-only.sqlite").stat().st_size
    finally:
        db.close()
        source.close()
    return dict(
        mode=mode,
        files=10000,
        logical=logical,
        scan_workspace=after_scan,
        one_plan_workspace=planned,
        compacted=before,
        compacted_without_times=after,
        export=files,
    )


if __name__ == "__main__":
    if not shutil.which("zstd") or not __debug__:
        raise SystemExit("Use normal Python and the zstd executable")
    for mode in ("small", "small-long"):
        with tempfile.TemporaryDirectory(dir=ROOT.parent) as folder:
            row = trial(Path(folder), mode)
            row.update(
                source_tree=subprocess.check_output(
                    ["git", "rev-parse", "HEAD:source"], cwd=ROOT, text=True
                ).strip(),
                python=platform.python_version(),
                sqlite=sqlite3.sqlite_version,
                zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
            )
            print(json.dumps(row, sort_keys=True), flush=True)
