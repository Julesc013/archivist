"""Check ordinary ZIP64 and non-solid 7z counts and offsets, using sparse files on Linux.
Run manually with 7zz on PATH. Streams over 4 GiB per format. Requires sparse storage.
"""

import argparse
import hashlib
import io
import json
import os
import pathlib
import platform
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import artifacts, foreign_archive, seven
from archivist.util import Problem

TOTAL = (1 << 32) + 17
ZEROS = bytes(1024**2)
TAIL = "tail.dat"
CHECK = b"independent end marker"


class Zeros:
    done = 0

    def read(self, n):
        data = ZEROS[:n]
        self.done += len(data)
        return data


class SparseOutput:
    def __init__(self, file):
        self.file = file

    def __getattr__(self, key):
        return getattr(self.file, key)

    def write(self, data):
        # Represent only the zero-filled input body as a hole, leaving
        # both format writers in charge of real offsets, lengths and CRCs.
        if len(data) >= 4096 and data == ZEROS[: len(data)]:
            self.file.seek(len(data), 1)
            return len(data)
        return self.file.write(data)


class Tail(io.BytesIO):
    @property
    def done(self):
        return self.tell()


def write_z(archive, name, size, reader):
    artifacts._zip_file(
        archive,
        {"codec": "zip-store", "level": 0},
        dict(name=name, mtime_ns=0, size=size, mode=0o600),
        reader,
    )


def control(path, members, expected_digest):
    result = subprocess.run(
        ["7zz", "t", "-bd", str(path)], check=True, capture_output=True, timeout=120
    )
    assert b"Everything is Ok" in result.stdout
    tail = subprocess.run(
        ["7zz", "x", "-so", str(path), TAIL], check=True, capture_output=True, timeout=60
    )
    assert tail.stdout == CHECK
    reports = []
    for selection in [(TAIL,), ()]:
        view = foreign_archive.inspect(path, path.suffix[1:], verify=True, members=selection)
        assert view["state"] == "READ_COMPLETE" and len(view["entries"]) == members
        assert view["entries"][-1]["observed_sha256"] == hashlib.sha256(CHECK).hexdigest()
        assert view["bytes_hashed"] == (len(CHECK) if selection else view["logical_bytes"])
        assert view["files_hashed"] == (1 if selection else members)
        if not selection:
            expected_size = TOTAL if members == 2 else 1
            assert view["logical_bytes"] == expected_size * (members - 1) + len(CHECK)
            for i, row in enumerate(view["entries"][:-1]):
                assert row["path"] == ("beyond.bin" if members == 2 else f"f{i}")
                assert row["observed_sha256"] == expected_digest
        reports.append(
            {
                key: view[key]
                for key in ("metadata_bytes_read", "bytes_hashed", "files_hashed", "selection")
            }
        )
    return dict(
        external_test="PASS",
        external_last="PASS",
        checks=reports,
        file_bytes=path.stat().st_size,
        allocated=path.stat().st_blocks * 512,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scratch",
        type=pathlib.Path,
        required=True,
        help="Existing directory on a Linux sparse filesystem",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Use the standard Python interpreter without -O so every assertion runs")
    if not sys.platform.startswith("linux") or not args.scratch.is_dir():
        parser.error("Choose a disposable scratch location on Linux")
    report = dict(
        machine=platform.machine(),
        kernel=platform.release(),
        python=platform.python_version(),
        external=subprocess.check_output(["7zz", "i"], text=True).splitlines()[1].strip(),
    )
    expected = hashlib.sha256()
    blocks, tail = divmod(TOTAL, len(ZEROS))
    for _ in range(blocks):
        expected.update(ZEROS)
    expected.update(ZEROS[:tail])
    with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as tmp:
        # Avoid a full allocation on filesystems that materialise holes.
        with tempfile.TemporaryFile(dir=tmp) as probe:
            probe.seek(16 * 1024**2)
            probe.write(b"x")
            probe.flush()
            if os.fstat(probe.fileno()).st_blocks * 512 >= 1024**2:
                parser.error("Sparse files are unavailable here")
        for kind in ("7z", "zip"):
            path = pathlib.Path(tmp) / ("beyond." + kind)
            with path.open("w+b") as file:
                out = SparseOutput(file)
                if kind == "7z":
                    writer = seven.Writer(out, "7z-copy", 0)
                    writer.add("beyond.bin", TOTAL, Zeros())
                    writer.add(TAIL, len(CHECK), Tail(CHECK))
                    writer.finish()
                else:
                    with zipfile.ZipFile(out, "w", allowZip64=True) as archive:
                        write_z(archive, "beyond.bin", TOTAL, Zeros())
                        write_z(archive, TAIL, len(CHECK), Tail(CHECK))
            assert path.stat().st_size > TOTAL and path.stat().st_blocks * 512 < 10 * 1024**2
            report["offset_" + kind] = control(path, 2, expected.hexdigest())
            path.unlink()
            print(kind, "offset passed", file=sys.stderr, flush=True)
        for kind in ("7z", "zip"):
            path = pathlib.Path(tmp) / ("many." + kind)
            count = 65536
            with path.open("w+b") as file:
                if kind == "7z":
                    writer = seven.Writer(file, "7z-copy", 0)
                    for i in range(count - 1):
                        writer.add(f"f{i}", 1, Tail(b"x"))
                    writer.add(TAIL, len(CHECK), Tail(CHECK))
                    try:
                        writer.add("one-more", 1, Tail(b"x"))
                    except Problem as exc:
                        assert exc.code == "SEVEN_LIMIT"
                        report["7z_65537"] = exc.code
                    else:
                        raise AssertionError("Missing count guard")
                    writer.finish()
                else:
                    with zipfile.ZipFile(file, "w", allowZip64=True) as archive:
                        for i in range(count - 1):
                            write_z(archive, f"f{i}", 1, Tail(b"x"))
                        write_z(archive, TAIL, len(CHECK), Tail(CHECK))
            report["count_" + kind] = control(path, count, hashlib.sha256(b"x").hexdigest())
            print(kind, "count passed", file=sys.stderr, flush=True)
    report["state"] = "PASS"
    return report


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
