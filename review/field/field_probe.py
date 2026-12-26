"""Offline field reproducer. Run from the checkout being examined.

Uses only generated paths in a new temporary directory. Linux only. The optional
transfer writes about 1.5 GB to temporary storage. No disk or path arguments.
A reproduced RC1 failure is evidence, never a passing qualification test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch

ROOT = Path.cwd().resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from approval_helpers import approved_call, reviewed_app  # noqa: E402
from archivist import inventory, recovery  # noqa: E402
from archivist.operations import approval_action  # noqa: E402

EVENTS = []


def report(event, **fields):
    EVENTS.append(dict(event=event, **fields))
    print(json.dumps(EVENTS[-1], sort_keys=True), flush=True)


def fixture_call(app, action, args):
    """The historical reader predates reviewed scan, EFU and plan operations."""
    if approval_action(action):
        return approved_call(app, action, args)
    return app.call(action, args)


def scan(app, directory):
    return fixture_call(
        app, "scan", {"root": str(directory), "backend": "filesystem", "hash_files": False}
    )


def check_metadata(field, value):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        app = reviewed_app(base / "work")
        directory = base / "source"
        directory.mkdir()
        item = directory / "one.bin"
        item.write_bytes(b"x")
        original = inventory.entry_stat

        def substitute(entry):
            stat = original(entry)

            class ChangedStat:
                def __getattr__(self, key):
                    return value if key == field else getattr(stat, key)

            return ChangedStat()

        if field == "sparse_size":
            with item.open("r+b") as stream:
                stream.truncate(value)
            if item.stat().st_size != value or item.stat().st_blocks * 512 >= 1024 * 1024:
                raise RuntimeError("Sparse control unavailable on this filesystem")
        if field == "native_mtime":
            os.utime(item, ns=(value, value))
            if item.stat().st_mtime_ns != value:
                raise RuntimeError("Filesystem did not retain the requested timestamp")
        try:
            if field == "efu_time":
                export = base / "input.efu"
                export.write_text(
                    "Filename,Size,Date Modified,Attributes\nD:\\x,1,%d,32\n" % value,
                    encoding="utf-8",
                )
                result = fixture_call(
                    app, "import_efu", {"input": str(export), "root": "D:\\", "label": "demo"}
                )
            elif field.startswith("st_"):
                with patch.object(inventory, "entry_stat", substitute):
                    result = scan(app, directory)
            else:
                result = scan(app, directory)
        except OverflowError as exc:
            frames = traceback.extract_tb(exc.__traceback__)
            report(
                "overflow",
                field=field,
                value=value,
                error=str(exc),
                frames=[f"{f.name}:{f.lineno}" for f in frames[-3:]],
                states=[row["state"] for row in app.call("scans")],
            )
            return
        counts = result["counts"]
        report(
            "scan",
            field=field,
            value=value,
            state=app.call("scans")[0]["state"],
            errors=counts["errors"],
            issues=counts["issues"],
            observed=counts["observed_bytes"],
        )


# Representative exact decimal lengths derived from rounded labels, not a disk dump.
SAMPLES = [
    ("", 12, 1420000),
    ("Misc Archive", 73, 342700000),
    ("System Volume Information", 2, 88),
    ("Test Archive", 285, 135200000),
]


def fixture(base):
    directory = base / "source"
    directory.mkdir()
    for group, count, total in SAMPLES:
        folder = directory / group
        folder.mkdir(exist_ok=True)
        for index in range(count):
            with (folder / f"file-{index}.bin").open("xb") as f:
                size = total // count + int(index < total % count)
                f.write(hashlib.sha256(f"{group}/{index}".encode()).digest()[:size])
                f.truncate(size)
    app = reviewed_app(base / "work")
    result = scan(app, directory)
    plan = fixture_call(
        app,
        "plan",
        {
            "snapshots": [result["snapshot_id"]],
            "policy": {
                "minimum": 100000000,
                "target": 200000000,
                "maximum": 400000000,
                "codec": "none",
            },
        },
    )
    return app, plan


def fingerprints(root):
    files = {}
    directories = set()
    for name in root.rglob("*"):
        key = name.relative_to(root).as_posix()
        if name.is_dir():
            directories.add(key)
            continue
        h = hashlib.sha256()
        with name.open("rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
        files[key] = (name.stat().st_size, h.hexdigest())
    return files, directories


def transfer(base, app, plan):
    expected = fingerprints(base / "source")
    built = approved_call(app, "build", {"plan_id": plan["id"], "output": str(base / "stage")})
    stage = Path(built["path"])
    with recovery.scratch_scope(base / "work"):
        check = recovery.run(stage)
    if built["state"] != "COMPLETE" or check["logical_bytes"] != 479320088:
        raise RuntimeError("Unexpected staged set")
    (base / "source").rename(base / "detached")
    medium = base / "medium"
    medium.mkdir()
    dest = approved_call(app, "destination", {"path": str(medium), "kind": "disk", "label": "Demo"})
    copy = approved_call(app, "copy", {"bundle": str(stage), "destination": dest["id"]})
    if copy["state"] != "COPY_READBACK" or copy["verification"]["state"] != "CONTENTS_VERIFIED":
        raise RuntimeError("Unexpected copy verification")
    replica = Path(copy["path"])
    namespace = json.loads((replica / "ARCHIVE.json").read_text(encoding="utf-8"))["sources"][0][
        "namespace"
    ]
    (base / "work").rename(base / "work-offline")
    (base / "stage").rename(base / "stage-offline")
    scratch = base / "scratch"
    scratch.mkdir()
    output = base / "restored"
    subprocess.run(
        [
            sys.executable,
            "-I",
            str(replica / "RESTORE.py"),
            "--scratch",
            str(scratch),
            "--yes",
            str(replica),
            "--to",
            str(output),
        ],
        check=True,
        timeout=240,
        cwd=replica,
        stdout=subprocess.PIPE,
    )
    if fingerprints(output / namespace) != expected or fingerprints(base / "detached") != expected:
        raise RuntimeError("Source or restored membership, sizes or file hashes changed")
    report(
        "transfer",
        build=built["state"],
        readback=copy["state"],
        verify=copy["verification"]["state"],
        matched_files=len(expected[0]),
        matched_subdirectories=len(expected[1]),
        logical=check["logical_bytes"],
    )


def packages(app, plan):
    rows = app.call("packages", {"plan_id": plan["id"]})["packages"]
    report(
        "plan",
        exact_once=plan["counts"]["exact_once"],
        packages=[
            [
                r[k]
                for k in (
                    "id",
                    "anchor",
                    "status",
                    "file_count",
                    "logical_bytes",
                    "estimated_bytes",
                )
            ]
            for r in rows
        ],
    )
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--transfer", action="store_true", help="Also build, copy and restore disposable fixtures"
    )
    parser.add_argument(
        "--sparse", action="store_true", help="Include one sparse 1 TB metadata control on Linux"
    )
    parser.add_argument("--evidence", type=Path, help="Require and save all current field cases")
    args = parser.parse_args()
    if args.evidence and not (args.transfer and args.sparse and approval_action("scan")):
        parser.error("Current evidence requires reviewed scans, --sparse and --transfer")
    if not sys.platform.startswith("linux") or sys.flags.optimize:
        parser.error("Use Linux with ordinary Python assertions enabled")
    report(
        "runtime",
        system=platform.platform(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        source=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    )
    if args.sparse:
        check_metadata("sparse_size", 10**12)
    check_metadata("native_mtime", 10**19)
    for value in (-(2**63), 2**63 - 1, -(2**63) - 1, 2**63):
        check_metadata("st_mtime_ns", value)
    check_metadata("st_ctime_ns", -11644473600000000000)
    check_metadata("st_ino", 2**127)
    check_metadata("st_dev", 2**80)
    check_metadata("efu_time", 1)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        if args.transfer and shutil.disk_usage(base).free < 2500000000:
            raise RuntimeError("Transfer fixture needs at least 2.5 GB free temporary space")
        app, plan = fixture(base)
        rows = packages(app, plan)
        if [r["status"] for r in rows] == ["SMALL", "READY", "SMALL", "READY", "METADATA"]:
            plan = fixture_call(
                app, "revise", {"plan_id": plan["id"], "merge": [rows[i]["id"] for i in (3, 0, 2)]}
            )
            report("manual_merge")
            rows = packages(app, plan)
        if args.transfer:
            if not plan["counts"]["exact_once"] or sorted(
                (r["file_count"], r["logical_bytes"]) for r in rows
            ) != [(0, 0), (73, 342700000), (299, 136620088)]:
                raise RuntimeError("Inspect unexpected grouping before transfer")
            transfer(base, app, plan)
    if args.evidence:
        from archivist import __commit__, __version__
        from scripts.field_evidence import check_field

        receipt = dict(
            source_commit=__commit__,
            product_version=__version__,
            source_dirty=bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
            events=EVENTS,
        )
        check_field(receipt, __commit__)
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        with args.evidence.open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2)
            stream.write("\n")


if __name__ == "__main__":
    main()
