"""Measure a Linux process reading a deterministic non-solid 7z Copy package."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import resource
import sys
import tempfile
import time

from archivist import __commit__, recovery, seven


def source(index):
    name = f"photos/年-📷-{index:06d}.raw"
    data = b"" if index % 11 == 0 else index.to_bytes(4, "big")
    return name, data


def write(path, count):
    with path.open("wb") as stream:
        writer = seven.Writer(stream, "7z-copy", 0)
        for index in range(count):
            name, data = source(index)
            writer.add(name, len(data), io.BytesIO(data))
        writer.finish()
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def check(path, count):
    with path.open("rb") as stream:
        entries = recovery.SevenArchive(stream, path.stat().st_size, "7z-copy")
        rows = entries.infolist()
        assert len(rows) == count
        for index, row in enumerate(reversed(rows)):
            name, data = source(count - index - 1)
            assert row["name"] == name and row["size"] == len(data)
            with entries.open(row) as decoded:
                assert decoded.read(5) == data and not decoded.read(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=65536)
    parser.add_argument("--address-space", type=int)
    options = parser.parse_args()
    if not __debug__ or sys.platform != "linux" or options.count < 1:
        parser.error("Use Linux with assertions enabled and a positive member count")
    if options.address_space:
        resource.setrlimit(resource.RLIMIT_AS, (options.address_space, options.address_space))
    with tempfile.TemporaryDirectory() as home:
        path = Path(home) / "input.7z"
        sha = write(path, options.count)
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        start = time.perf_counter()
        try:
            check(path, options.count)
            status = "PASS"
        except MemoryError:
            status = "MemoryError"
        result = dict(
            commit=__commit__,
            python=sys.version.split()[0],
            files=options.count,
            bytes=path.stat().st_size,
            sha256=sha,
            address_space_bytes=options.address_space,
            peak_before_kib=before,
            peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            read_seconds=round(time.perf_counter() - start, 4),
            status=status,
        )
    assert not Path(home).exists()
    print(json.dumps(dict(result, cleanup=True)))
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
