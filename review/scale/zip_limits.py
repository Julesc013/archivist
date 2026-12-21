"""Test ZIP64 boundaries on generated ordinary files in an existing disposable parent."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile

from fixture import Application, ROOT, emit
from layout import check
from scripts.qualified_operations import approved_call


def exercise(work, source, count, size, expected=None):
    start = time.monotonic()
    control = work / "control"
    app = Application(control, workspace_approval=Application.review_workspace(control)["approval"])
    scan = approved_call(
        app, "scan", dict(root=str(source), backend="filesystem", label="scale", hash_files=False)
    )
    policy = dict(
        minimum=0,
        target=5 * 1024**3,
        maximum=6 * 1024**3,
        codec="zip-store" if expected is None else "zip-deflate",
        level=1,
    )
    plan = approved_call(app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=policy))
    check(
        plan["counts"]["exact_once"]
        and plan["counts"]["files"] == count
        and plan["counts"]["logical_bytes"] == size,
        "unexpected plan",
    )
    packages = [
        p for p in app.call("packages", {"plan_id": plan["id"]})["packages"] if p["kind"] == "data"
    ]
    counts = sorted(p["file_count"] for p in packages)
    check(counts == ([count] if count <= 65536 else [32768, 32769]), "unexpected split")
    stage = work / "stage"
    result = approved_call(app, "build", dict(plan_id=plan["id"], output=str(stage)))
    check(result["state"] == "COMPLETE", "incomplete build")
    index = json.loads((stage / "ARCHIVE.json").read_bytes())
    names = set()
    encoded = 0
    external = shutil.which("unzip")
    ns = index["sources"][0]["namespace"]
    for ref in index["packages"]:
        receipt = json.loads((stage / ref["receipt"]).read_bytes())
        if receipt["codec"] == "none":
            continue
        payload = stage / receipt["artifact"]
        encoded += payload.stat().st_size
        with zipfile.ZipFile(payload) as reader:
            for info in reader.infolist():
                check(info.filename not in names, "duplicate member")
                names.add(info.filename)
                check(info.file_size == size, "size changed")
        if external:
            subprocess.run(
                [external, "-tqq", str(payload)], capture_output=True, check=True, timeout=300
            )
    check(
        names == ({ns + "/dense.bin"} if expected else {ns + "/f%05d" % i for i in range(count)}),
        "path mismatch",
    )
    source.rename(work / "offline-input")
    control.rename(work / "offline-project")
    try:
        scratch = work / "scratch"
        scratch.mkdir()
        command = [
            sys.executable,
            "-I",
            "-S",
            str(stage / "RESTORE.py"),
            str(stage),
            "--yes",
            "--scratch",
            str(scratch),
        ]
        out = work / "output"
        if expected is not None:
            command.extend(["--to", str(out)])
        proc = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=600)
        check(proc.returncode == 0, proc.stderr[-500:])
        state = json.loads(proc.stdout)["state"]
        check(
            state == ("RESTORED_VERIFIED" if expected else "CONTENTS_VERIFIED"),
            "independent reader",
        )
        if expected:
            observed = hashlib.sha256()
            with (out / ns / "dense.bin").open("rb") as stream:
                while block := stream.read(1024**2):
                    observed.update(block)
            check(observed.hexdigest() == expected, "restored bytes differ")
        emit(
            phase="checked",
            codec=policy["codec"],
            files=count,
            bytes=size,
            allocated_input_bytes=(
                (work / "offline-input/dense.bin").stat().st_blocks * 512
                if expected and hasattr(os.stat_result, "st_blocks")
                else None
            ),
            groups=counts,
            artifact_bytes=encoded,
            unzip=bool(external),
            reader=state,
            sha256=expected,
            wall_s=time.monotonic() - start,
        )
    finally:
        (work / "offline-input").rename(source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument(
        "--large",
        action="store_true",
        help="Write, compress and restore around 4 GiB. Needs 12 GiB free.",
    )
    args = parser.parse_args()
    emit(
        phase="environment",
        baseline=subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip(),
        python=sys.version.split()[0],
        sqlite=sqlite3.sqlite_version,
    )
    with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as parent:
        base = Path(parent)
        source = base / "source"
        source.mkdir()
        if args.large:
            check(shutil.disk_usage(base).free >= 12 * 1024**3, "need 12 GiB free")
            sha = hashlib.sha256()
            with (source / "dense.bin").open("xb") as stream:
                block = bytes(range(256)) * 4096
                for n in range(4096):
                    data = block if n < 4095 else block[:-1]
                    stream.write(data)
                    sha.update(data)
            for offset in (-1, 0, 1):
                if offset >= 0:
                    with (source / "dense.bin").open("ab") as stream:
                        stream.write(b"X")
                        sha.update(b"X")
                with tempfile.TemporaryDirectory(dir=base) as work:
                    exercise(Path(work), source, 1, 2**32 + offset, sha.hexdigest())
        else:
            for i in range(65537):
                (source / ("f%05d" % i)).touch()
                if i >= 65534:
                    with tempfile.TemporaryDirectory(dir=base) as work:
                        exercise(Path(work), source, i + 1, 0)


if __name__ == "__main__":
    main()
