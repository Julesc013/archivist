"""Measure unwrapped foreign archives in fresh workers using only owned fixtures.

Run from a trusted checkout. The fixture generator and the independent output
comparison stay outside the measured services and their process RSS.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile


def payload(i, size):
    half = size // 2
    return hashlib.shake_256(str(i).encode()).digest(half) + bytes([i % 256]) * (size - half)


def name(i):
    return f"file-{i:07d}.bin"


def generate(folder, kind, count, size):
    path = folder / "archive"
    if kind == "pax":
        with tarfile.open(path, "x:", format=tarfile.PAX_FORMAT) as bundle:
            for i in range(count):
                info = tarfile.TarInfo(name(i))
                info.size = size
                bundle.addfile(info, io.BytesIO(payload(i, size)))
    else:
        method = zipfile.ZIP_STORED if kind == "stored" else zipfile.ZIP_DEFLATED
        with zipfile.ZipFile(path, "x", compression=method) as bundle:
            for i in range(count):
                info = zipfile.ZipInfo(name(i))
                bundle.writestr(info, payload(i, size), compress_type=method)
    return path.stat().st_size


def worker(folder, kind, count, size, verify_only):
    sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "tests")]
    from approval_helpers import reviewed_app
    from scripts.benchmark_v2 import rss, workspace_footprint

    app = reviewed_app(folder / "control")
    args = {"format": "tar" if kind == "pax" else "zip", "input": str(folder / "archive")}
    results = {}

    def timed(action, request):
        begin, cpu = time.perf_counter(), time.process_time()
        value = app.call(action, request)
        results[action] = {
            "seconds": round(time.perf_counter() - begin, 6),
            "cpu_seconds": round(time.process_time() - cpu, 6),
            "worker_peak_rss_bytes": rss()["peak_rss_bytes"],
            "control_bytes": workspace_footprint(folder / "control")["logical_bytes"],
        }
        return value

    verified = timed("archive_verify", args)
    if verified["files_hashed"] != count or verified["bytes_hashed"] != count * size:
        raise ValueError("Incomplete verification")
    if not verify_only:
        request = dict(args, data_only=True, output=str(folder / "new"))
        review = timed("preflight_archive_restore", request)
        restored = timed("archive_restore", dict(request, approval=review["approval"]))
        if (
            restored["state"] != "DATA_READBACK_VERIFIED"
            or restored["bytes_read_back"] != count * size
            or restored["selection_sha256"] != verified["selection_sha256"]
        ):
            raise ValueError("Independent service receipts disagree")
    print(json.dumps(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=1, choices=range(1, 6))
    parser.add_argument("--smoke", action="store_true")
    options = parser.parse_args()
    tree = subprocess.check_output(["git", "rev-parse", "HEAD:source"], text=True).strip()
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "source"], check=True)
    cases = (
        [(3, 512, False)]
        if options.smoke
        else [(16, 8 * 1024**2, False), (2000, 512, False), (20000, 0, False), (50000, 0, True)]
    )
    for count, size, verify_only in cases:
        for rep in range(1, options.repetitions + 1):
            for kind in ("pax", "stored", "deflate"):
                with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as tmp:
                    folder = Path(tmp).resolve()
                    if shutil.disk_usage(folder).free < 2_000_000_000:
                        raise RuntimeError("Insufficient disposable space")
                    actual = generate(folder, kind, count, size)
                    # No CLI mode accepts a user path for the fixture or restored output.
                    code = (
                        "from pathlib import Path; import runpy, sys; "
                        "runpy.run_path(sys.argv[1])['worker'](Path(sys.argv[2]),sys.argv[3],"
                        "int(sys.argv[4]),int(sys.argv[5]),sys.argv[6]=='True')"
                    )
                    data = json.loads(
                        subprocess.check_output(
                            [
                                sys.executable,
                                "-I",
                                "-c",
                                code,
                                str(Path(__file__).resolve()),
                                str(folder),
                                kind,
                                str(count),
                                str(size),
                                str(verify_only),
                            ],
                            text=True,
                        )
                    )
                    if not verify_only:
                        out = folder / "new"
                        if sum(1 for _ in out.iterdir()) != count:
                            raise ValueError("Unexpected file count")
                        for i in range(count):
                            if (out / name(i)).read_bytes() != payload(i, size):
                                raise ValueError("Unexpected file contents")
                    print(
                        json.dumps(
                            dict(
                                source_tree=tree,
                                trial=rep,
                                kind=kind,
                                files=count,
                                bytes_per_file=size,
                                archive_bytes=actual,
                                verify_only=verify_only,
                                measurements=data,
                            )
                        ),
                        flush=True,
                    )


if __name__ == "__main__":
    main()
