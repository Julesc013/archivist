"""Disposable same-filesystem transfer rehearsal. No external paths accepted."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
from approval_helpers import approved_call, reviewed_app  # noqa: E402
from archivist import artifacts, inventory, recovery  # noqa: E402
from scripts.benchmark_v2 import rss, workspace_footprint  # noqa: E402
from archivist.operations import approval_action  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("codec", choices=("none", "gzip", "zstd"))
    parser.add_argument(
        "--many-small",
        action="store_true",
        help="2,000 small files instead of sixteen 8 MiB inputs",
    )
    parser.add_argument(
        "--hash-scan", action="store_true", help="Read contents during inventory as well"
    )
    parser.add_argument(
        "--compare-source",
        action="store_true",
        help="Time an independent reread against staged receipts on this generated fixture",
    )
    args = parser.parse_args()
    times, peaks, control = {}, {}, {}

    def measure(key, function, *pos, **options):
        start = time.perf_counter()
        result = function(*pos, **options)
        times[key] = round(time.perf_counter() - start, 6)
        peaks[key] = rss()["peak_rss_bytes"]
        if (base / "workspace").is_dir():
            control[key] = workspace_footprint(base / "workspace")["logical_bytes"]
        return result

    with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as tmp:
        base = Path(tmp)
        if shutil.disk_usage(base).free < 2_000_000_000:
            raise RuntimeError("Insufficient disposable space")
        src = base / "source"
        src.mkdir()
        expected = {}
        files = 2000 if args.many_small else 16
        size = 512 if args.many_small else 8 * 1024**2
        for i in range(files):
            file = src / ("sample-%02d.bin" % i)
            data = hashlib.shake_256(str(i).encode()).digest(size // 2) + bytes([i % 256]) * (
                size // 2
            )
            file.write_bytes(data)
            expected[file.name] = hashlib.sha256(data).hexdigest()

        def digests(root):
            return {
                f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in root.rglob("*")
                if f.is_file()
            }

        app = reviewed_app(base / "workspace")

        def execute(key, arguments):
            prep = approval_action(key)
            review = measure(key + "_review", app.call, prep, arguments)
            return measure(key, app.call, key, dict(arguments, approval=review["approval"]))

        scanargs = dict(
            root=str(src),
            backend="filesystem",
            hash_files=args.hash_scan,
            cache_extensions=True,
            cache_fingerprints=False,
        )
        scan_bytes = scan_opens = 0
        open_source = inventory.regular_source

        @contextmanager
        def counted_source(*pos, **kw):
            nonlocal scan_opens
            with open_source(*pos, **kw) as (stream, opened):
                scan_opens += 1

                class Reader:
                    def read(self, amount):
                        nonlocal scan_bytes
                        block = stream.read(amount)
                        scan_bytes += len(block)
                        return block

                    def fileno(self):
                        return stream.fileno()

                yield Reader(), opened

        with patch.object(inventory, "regular_source", counted_source):
            scan = measure("scan", approved_call, app, "scan", scanargs)
        if (scan_opens, scan_bytes) != (files * args.hash_scan, files * size * args.hash_scan):
            raise RuntimeError((scan_opens, scan_bytes))
        if scan["counts"]["eligible_files"] != files or scan["counts"]["issues"]:
            raise RuntimeError(scan["counts"])
        spec = {
            "snapshots": [scan["snapshot_id"]],
            "policy": {"minimum": 0, "codec": args.codec, "level": 3},
        }
        plan = execute("plan", spec)
        read_bytes = 0
        original = artifacts.HashReader.read

        def count(stream, amount=-1):
            nonlocal read_bytes
            block = original(stream, amount)
            read_bytes += len(block)
            return block

        with patch.object(artifacts.HashReader, "read", count):
            built = execute("build", {"plan_id": plan["id"], "output": str(base / "stage")})
        if built["state"] != "COMPLETE" or read_bytes != files * size:
            raise RuntimeError((built["state"], read_bytes))
        stage = Path(built["path"])
        idx = json.loads((stage / "ARCHIVE.json").read_text(encoding="utf-8"))
        namespace = idx["sources"][0]["namespace"]
        total = sum(f.stat().st_size for f in stage.rglob("*") if f.is_file())

        def compare():
            # Only these generated, single-directory fixtures are supported here.
            root, _, refs = recovery.inspect(stage)
            matched = {}
            amount = 0
            for ref in refs:
                _, _, manifest = recovery.validate_receipt(root, ref, hash_payload=False)
                for row in recovery.manifest_rows(manifest):
                    if row["kind"] != "file":
                        continue
                    owner, separator, name = row["name"].partition("/")
                    if (
                        not separator
                        or owner != namespace
                        or name not in expected
                        or name in matched
                    ):
                        raise RuntimeError(row["name"])
                    with open_source(src, name) as (stream, _):
                        digest = hashlib.sha256()
                        while block := stream.read(1024 * 1024):
                            digest.update(block)
                            amount += len(block)
                    matched[name] = digest.hexdigest()
                    if row["sha256"] != matched[name]:
                        raise RuntimeError("Staged member differs from fixture")
            if matched != expected or amount != files * size:
                raise RuntimeError("Incomplete source comparison")
            return amount

        compare_bytes = measure("compare_original", compare) if args.compare_source else None
        # Exercise the ordinary folder case only, never a physical disconnect.
        src.rename(base / "offline")
        medium = base / "target"
        medium.mkdir()
        dst = execute("destination", {"kind": "disk", "label": "Fixture", "path": str(medium)})
        copied = execute("copy", {"bundle": str(stage), "destination": dst["id"]})
        if (
            copied["state"] != "COPY_READBACK"
            or copied["verification"]["state"] != "CONTENTS_VERIFIED"
        ):
            raise RuntimeError("Unverified replica")
        replica = Path(copied["path"])
        scratch = base / "scratch"
        scratch.mkdir()
        with recovery.scratch_scope(scratch):
            verify = measure("additional_verify", recovery.run, replica)
        if verify["logical_bytes"] != read_bytes:
            raise RuntimeError("Wrong decoded size")
        (base / "workspace").rename(base / "previous-workspace")
        (base / "stage").rename(base / "previous-stage")
        output = base / "restore"
        child = measure(
            "restore",
            subprocess.run,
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
            cwd=replica,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if child.returncode:
            raise RuntimeError(child.stderr)
        # This is the only child launched in the measured interval.
        peaks.pop("restore")
        if sys.platform == "linux":
            import resource

            peaks["restore_child"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
        if digests(output / namespace) != expected or digests(base / "offline") != expected:
            raise RuntimeError("Names or contents changed")
        # Separate control, after the transfer. A hash scan is not required above.
        hashed = reviewed_app(base / "hash-work")
        hashed_result = measure(
            "extra_hash_scan",
            approved_call,
            hashed,
            "scan",
            dict(scanargs, root=str(base / "offline"), hash_files=True),
        )
        if hashed_result["counts"]["issues"] or hashed_result["counts"]["eligible_files"] != files:
            raise RuntimeError("Hash control failed")
        print(
            json.dumps(
                dict(
                    seconds=times,
                    worker_peak_rss_bytes=peaks,
                    control_logical_bytes=control,
                    source_tree=subprocess.check_output(
                        ["git", "rev-parse", "HEAD:source"], text=True
                    ).strip(),
                    matched=len(expected),
                    hash_scan=args.hash_scan,
                    scan_stream_bytes=scan_bytes,
                    scan_opens=scan_opens,
                    compare_stream_bytes=compare_bytes,
                    build_stream_bytes=read_bytes,
                    format=idx["format"],
                    retained_stage_bytes=total,
                    codec=args.codec,
                    copy=copied["state"],
                ),
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    main()
