"""Exercise real ZIP and 7z header ceilings in long paths on Linux.

Run from the matching checkout or unpacked kit with it and tests on PYTHONPATH.
Generate only disposable files. No synthetic reader settings are substituted.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, recovery


def run(base):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    source = base / "Source"
    tail = Path(*(str(i) + "x" * 219 for i in range(8)))
    directory = source / tail
    directory.mkdir(parents=True)
    count = 5200
    for i in range(count):
        (directory / f"entry-{i:05d}").write_bytes(hashlib.sha256(str(i).encode()).digest())
    workspace = base / "Workspace"
    app = reviewed_app(workspace)
    scan = approved_call(app, "scan", dict(root=str(source)))
    sid = scan["snapshot_id"]
    offline = base / "offline"
    source.rename(offline)
    records = []
    for codec in ("zip-store", "7z-copy"):
        start = time.monotonic()
        plan = approved_call(
            app, "plan", dict(snapshots=[sid], policy=dict(codec=codec, outer_depth=1))
        )
        assert plan["state"] == "READY" and plan["counts"]["exact_once"]
        result = app.call("packages", dict(plan_id=plan["id"]))
        prefix = result["sources"][0]["namespace"]
        rows = [g for g in result["packages"] if g["kind"] == "data"]
        assert len(rows) > 1 and sum(g["file_count"] for g in rows) == count
        assert all(g["reason"] == "CONTAINER_HEADER_LIMIT" for g in rows)
        # Independent arithmetic on fixed-width generated names.
        name = f"{prefix}/{tail.as_posix()}/entry-00000"
        if codec == "zip-store":
            overhead, unit, bound = 0, 74 + len(name.encode()), recovery.MAX_ZIP_CENTRAL
        else:
            overhead, unit, bound = (
                128,
                40 + len(name.encode("utf-16-le")),
                recovery.MAX_SEVEN_HEADER,
            )
        maximum = (bound - overhead) // unit
        assert count > maximum and max(r["file_count"] for r in rows) <= maximum
        record = dict(
            codec=codec,
            plan=plan["id"],
            namespace=prefix,
            limit=bound,
            unsplit_header_budget=overhead + unit * count,
            max_entries=maximum,
            counts=[r["file_count"] for r in rows],
            plan_seconds=time.monotonic() - start,
        )
        records.append(record)
        print("planned", codec, record["counts"], file=sys.stderr, flush=True)
    offline.rename(source)
    for record in records:
        start = time.monotonic()
        result = approved_call(
            app, "build", dict(plan_id=record["plan"], output=str(base / record["codec"]))
        )
        assert result["state"] == "COMPLETE"
        record.update(bundle=result["path"], build_seconds=time.monotonic() - start)
        print("built", record["codec"], file=sys.stderr, flush=True)
    source.rename(offline)
    workspace.rename(base / "Detached")
    scratch = base / "scratch"
    scratch.mkdir()
    for record in records:
        start = time.monotonic()
        out = base / ("Restore-" + record["codec"])
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "RESTORE.py",
                ".",
                "--scratch",
                str(scratch),
                "--to",
                str(out),
                "--yes",
            ],
            cwd=record.pop("bundle"),
            text=True,
            capture_output=True,
            timeout=600,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        assert json.loads(proc.stdout)["state"] == "RESTORED_VERIFIED"
        record.update(restore_seconds=time.monotonic() - start)
        restored = out / record["namespace"] / tail
        assert sum(1 for f in out.rglob("*") if f.is_file()) == count
        for i in range(count):
            assert (restored / f"entry-{i:05d}").read_bytes() == hashlib.sha256(
                str(i).encode()
            ).digest()
        record.update(restored_files=count)
        print("restored", record["codec"], file=sys.stderr, flush=True)
    return dict(commit=__commit__, encodings=records, state="PASS")


if __name__ == "__main__":
    if not sys.platform.startswith("linux") or not __debug__:
        raise SystemExit("Requires Linux with assertions enabled")
    with TemporaryDirectory() as temp:
        print(json.dumps(run(Path(temp).resolve()), indent=2))
