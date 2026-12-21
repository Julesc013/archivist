"""Exercise real Linux directories with a known leaf and iterative teardown.

An open probe performs one checked descent. A scan runs the real application
separately and compares the entire ancestry and content against the generator.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import time

from fixture import Application, approved_call, emit, filesystem_facts, rss
from archivist.store import Store
from archivist.traversal import MAX_PATH_BYTES, directory_stat
from archivist.util import regular_source


def trial(base, depth, width, scan, filename):
    required = (width + 1) * depth + len(filename)
    if required > MAX_PATH_BYTES:
        raise ValueError("This physical probe exceeds the current inventory path budget")
    if shutil.disk_usage(base).free < (1 << 30) + depth * 16384:
        raise RuntimeError("Keep at least 1 GiB free")
    if os.statvfs(base).f_favail < depth + 10000:
        raise RuntimeError("Insufficient spare inodes")
    root = Path(tempfile.mkdtemp(prefix="chain-", dir=base))
    name = "d" * width
    leaf = b"independent chain truth\n"
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current = os.open(root, flags)
    levels = 0
    created = False
    start = time.monotonic()
    try:
        for _ in range(depth):
            os.mkdir(name, 0o700, dir_fd=current)
            child = os.open(name, flags, dir_fd=current)
            os.close(current)
            current = child
            levels += 1
        with os.fdopen(
            os.open(filename, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=current), "wb"
        ) as stream:
            created = True
            stream.write(leaf)
        emit(
            phase="created",
            levels=levels,
            relative_bytes=required,
            seconds=time.monotonic() - start,
        )
        relative = (name + "/") * depth + filename
        start = time.monotonic()
        observed = directory_stat((root / relative).parent)
        if not os.path.samestat(observed, os.fstat(current)):
            raise ValueError("Directory object changed")
        with regular_source(root, relative, max_bytes=MAX_PATH_BYTES) as (stream, _):
            if stream.read(len(leaf) + 1) != leaf:
                raise ValueError("Unexpected leaf")
        emit(phase="checked_open", seconds=time.monotonic() - start, memory=rss())
        if scan:
            with tempfile.TemporaryDirectory(dir=base) as work:
                path = Path(work) / "control"
                app = Application(
                    path, workspace_approval=Application.review_workspace(path)["approval"]
                )
                start = time.monotonic()
                result = approved_call(
                    app,
                    "scan",
                    dict(root=str(root), backend="filesystem", hash_files=True, label="depth"),
                )
                elapsed = time.monotonic() - start
                with Store(path) as store:
                    rows = store.db.execute(
                        "SELECT id,parent,name,kind,sha256 FROM observed_nodes ORDER BY id"
                    )
                    previous = None
                    for i in range(depth + 2):
                        entry = next(rows)
                        expected = (
                            (filename, "file", hashlib.sha256(leaf).hexdigest())
                            if i == depth + 1
                            else (name if i else "", "directory", None)
                        )
                        if tuple(entry)[1:] != (previous,) + expected:
                            raise ValueError("Unexpected row at level %d" % i)
                        previous = entry[0]
                    if next(rows, None) is not None or store.path(previous) != relative:
                        raise ValueError("Unexpected tree")
                if result["state"] != "COMPLETE":
                    raise ValueError(result["counts"])
                emit(phase="hashed_scan", counts=result["counts"], seconds=elapsed, memory=rss())
    finally:
        try:
            if created:
                os.unlink(filename, dir_fd=current)
            while levels:
                parent = os.open("..", flags, dir_fd=current)
                os.close(current)
                current = parent
                os.rmdir(name, dir_fd=current)
                levels -= 1
        finally:
            os.close(current)
        root.rmdir()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path, help="Existing private disposable test directory")
    parser.add_argument("--depth", type=int, default=256)
    parser.add_argument("--width", type=int, default=1, help="Bytes in each directory name")
    parser.add_argument("--scan", action="store_true", help="Also enumerate and hash all levels")
    parser.add_argument("--leaf-bytes", type=int, default=1)
    args = parser.parse_args()
    if (
        not sys.platform.startswith("linux")
        or not 1 <= args.depth <= 65536
        or not 1 <= args.width <= 255
        or not 1 <= args.leaf_bytes <= 255
    ):
        parser.error("Linux only, depth 1–65536 and component length 1–255")
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    ceiling = min(soft, 512 << 20) if soft != resource.RLIM_INFINITY else 512 << 20
    resource.setrlimit(resource.RLIMIT_AS, (ceiling, hard))
    base = args.scratch.resolve(strict=True)
    emit(
        phase="environment",
        platform=platform.platform(),
        python=platform.python_version(),
        filesystem=filesystem_facts(base).get("filesystem_type"),
        depth=args.depth,
        width=args.width,
        leaf_bytes=args.leaf_bytes,
        address_space_limit=ceiling,
        scan=args.scan,
    )
    trial(base, args.depth, args.width, args.scan, "f" * args.leaf_bytes)
