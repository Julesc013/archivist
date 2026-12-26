"""Linux control for real ZIP64 counts, independent 7z streams and long paths.

Use PYTHONPATH=.:tests python review/scale/archive_limits.py count, depth or unicode.
Use the portable kit and its tests for repeat runs. Scratch lives under TMPDIR.
Each case creates its own tree and needs an external 7z or 7zz.
"""

import argparse
import gzip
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
from unittest import mock

from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, __version__, inventory, recovery
from archivist.util import canonical


LIMIT = 65536
CODECS = ("zip-deflate", "7z-copy", "7z-lzma2")

# Run the actual kit with only the standard library and a per-process
# address-space allowance. The acquisition and writer run outside this limit.
LIMITED_READER = """
import json, resource, runpy, sys
from pathlib import Path
limit = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
sys.argv = sys.argv[2:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    status = Path("/proc/self/status").read_text().splitlines()
    print(json.dumps({x.split(":")[0]:int(x.split()[1]) for x in status
                      if x.startswith(("VmHWM:", "VmPeak:"))}), file=sys.stderr)
"""


def payload(i):
    return hashlib.shake_256(f"data {i}".encode()).digest(277) if i % 13 == 0 else b""


def chain(root, names, create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    try:
        for n in names:
            if create:
                os.mkdir(n, dir_fd=fd)
            child = os.open(n, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.dup(fd)
    finally:
        os.close(fd)


def files_at(root, names, count, create):
    fd = chain(root, names, create)
    try:
        if not create:
            assert len(os.listdir(fd)) == count
        h = hashlib.sha256()
        for i in range(count):
            name = f"{i:05d}"
            data = payload(i)
            if create:
                with os.fdopen(
                    os.open(name, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600, dir_fd=fd), "wb"
                ) as f:
                    f.write(data)
                # Keep the ZIP DOS header (and hence the external artifact
                # digest) reproducible across clocks and source revisions.
                os.utime(name, (1700000000, 1700000000), dir_fd=fd)
            else:
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), "rb") as f:
                    assert f.read() == data
            h.update(name.encode() + hashlib.sha256(data).digest())
        return h.hexdigest()
    finally:
        os.close(fd)


def emit(**values):
    print(json.dumps(values, sort_keys=True), flush=True)


def run(base, mode, codecs, address_space):
    source, control = base / "S", base / "control"
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    source.mkdir()
    exe = shutil.which("7zz") or shutil.which("7z")
    assert exe
    count = LIMIT if mode == "count" else 3
    component = "é" * 97 if mode == "unicode" else "z" * 195
    names = [] if mode == "count" else [f"{i:03d}" + component for i in range(150)]
    emit(
        event="environment",
        mode=mode,
        reader_address_space=address_space,
        commit=__commit__,
        version=__version__,
        python=sys.version.split()[0],
        sqlite=sqlite3.sqlite_version,
        reader=subprocess.check_output([exe], text=True).strip().splitlines()[0],
    )
    check = files_at(source, names, count, True)
    app = reviewed_app(control)

    def scan(number):
        # Member paths contain the final eight digits of the observation ID.
        # Fix only that test identity. A second scan gets its own ID.
        original = inventory.uid

        def identifier(prefix):
            return f"scan-{number:016x}" if prefix == "scan" else original(prefix)

        with mock.patch.object(inventory, "uid", identifier):
            return approved_call(
                app, "scan", dict(root=str(source), cross_mounts=True, hash_files=bool(names))
            )

    start = time.monotonic()
    snap = scan(1)
    assert snap["counts"]["eligible_files"] == count and not snap["counts"]["errors"]
    emit(
        event="scan",
        files=count,
        payload_digest=check,
        seconds=time.monotonic() - start,
        relative_bytes=len("/".join(names + ["00000"]).encode()),
    )
    stages = []

    def plan(sid, codec):
        frozen = approved_call(
            app,
            "plan",
            dict(
                snapshots=[sid],
                policy=dict(codec=codec, minimum=0, target=100_000_000, maximum=200_000_000),
            ),
        )
        assert frozen["counts"]["exact_once"]
        groups = app.call("packages", dict(plan_id=frozen["id"], kind="data"))["packages"]
        return frozen, groups

    for codec in codecs:
        start = time.monotonic()
        frozen, groups = plan(snap["snapshot_id"], codec)
        (group,) = groups
        assert group["file_count"] == count
        stage = base / codec
        built = approved_call(app, "build", dict(plan_id=frozen["id"], output=str(stage)))
        assert built["state"] == "COMPLETE"
        _, index, refs = recovery.inspect(stage)
        ref = next(row for row in refs if row["package_id"] == group["id"])
        receipt, artifact, manifest = recovery.validate_receipt(stage, ref)
        lengths = {}
        if mode == "unicode":
            with gzip.open(manifest, "rb") as stream:
                lines = list(stream)
            lengths["longest_record_bytes"] = max(map(len, lines))
            lengths["longest_ascii_record_bytes"] = max(
                len(canonical(json.loads(x))) + 1 for x in lines
            )
            assert (
                lengths["longest_record_bytes"]
                <= recovery.MAX_LINE
                < lengths["longest_ascii_record_bytes"]
            )
        assert receipt["verification"] == "DECODE_VERIFIED"
        if mode == "count" and codec == "zip-deflate":
            with artifact.open("rb") as z:
                z.seek(-128, 2)
                tail = z.read()
                assert b"PK\x06\x06" in tail and b"PK\x06\x07" in tail
        result = subprocess.run(
            [exe, "t", "-bd", str(artifact)], capture_output=True, text=True, timeout=600
        )
        assert result.returncode == 0, (result.stderr[-500:], result.stdout[-500:])
        emit(
            event="verified",
            codec=codec,
            seconds=time.monotonic() - start,
            external_status=result.returncode,
            bytes=artifact.stat().st_size,
            sha256=receipt["artifact_sha256"],
            members=receipt["member_count"],
            **lengths,
        )
        stages.append((stage, index["sources"][0]["namespace"]))
    if mode == "count":
        (source / "extra").touch()
        sid = scan(2)["snapshot_id"]
        for codec in codecs:
            _, groups = plan(sid, codec)
            sizes = sorted(g["file_count"] for g in groups)
            assert sizes == [32768, 32769]
            emit(event="automatic_split", codec=codec, files=sizes)
    source.rename(base / "offline")
    control.rename(base / "disconnected")
    scratch = base / "restore-check"
    scratch.mkdir()
    for stage, namespace in stages:
        target = base / ("restored-" + stage.name)
        start = time.monotonic()
        launcher = [sys.executable, "-I", "-S"]
        if address_space:
            launcher.extend(["-c", LIMITED_READER, str(address_space)])
        restored = subprocess.run(
            [
                *launcher,
                str(stage / "RESTORE.py"),
                str(stage),
                "--to",
                str(target),
                "--scratch",
                str(scratch),
                "--yes",
            ],
            cwd=base,
            capture_output=True,
            text=True,
            timeout=900,
        )
        if restored.returncode != 0:
            emit(
                event="restore_error",
                codec=stage.name,
                status=restored.returncode,
                error=restored.stderr.strip().splitlines()[-1][:200]
                if restored.stderr.strip()
                else "no diagnostic",
            )
            raise AssertionError(restored.stderr[-800:])
        assert not list(scratch.iterdir())
        readback = json.loads(restored.stdout)["destination_readback"]
        assert readback["state"] == "DESTINATION_READBACK_VERIFIED" and readback["files"] == count
        assert files_at(target / namespace, names, count, False) == check
        emit(
            event="restore",
            codec=stage.name,
            seconds=time.monotonic() - start,
            readback=readback,
            peak_kib=json.loads(restored.stderr.splitlines()[-1]) if address_space else None,
            payload_digest=check,
        )
    emit(event="complete", mode=mode, sets=len(stages))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["count", "depth", "unicode"])
    parser.add_argument("--codec", choices=CODECS + ("none",), action="append")
    parser.add_argument("--reader-address-space", type=int)
    options = parser.parse_args()
    if options.mode == "count" and "none" in (options.codec or ()):
        parser.error("The count case exercises ZIP and 7z container limits")
    assert __debug__ and sys.platform.startswith("linux")
    scratch = tempfile.TemporaryDirectory()
    try:
        with scratch as tmp:
            run(
                Path(tmp),
                options.mode,
                list(dict.fromkeys(options.codec or CODECS)),
                options.reader_address_space,
            )
    finally:
        emit(event="cleanup", complete=not Path(scratch.name).exists())
    assert not Path(scratch.name).exists()
