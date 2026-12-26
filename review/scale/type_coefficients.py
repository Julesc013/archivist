"""Python -I -B from the extracted ZIP root. Isolated training and evaluation archives.
Compare an extension x codec x level table with offline and sampled forecasts.
All lengths are payload object bytes including framing. Python 3.12 Linux.
"""

import collections
import hashlib
import json
import platform
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from archivist import __commit__, __version__, planning, sampling
from scripts import benchmark_projection as bench

if not __debug__:
    raise SystemExit("Run without -O to enable qualification assertions")
assert Path(planning.__file__).resolve().parent == Path.cwd() / "source"
# Match the earlier trial's actual byte exposure with an explicit allowance.
# Report the resulting number of opens independently.
LIMIT = 48 * 8192
base = planning.namespace


def steady(src, snapshot):
    return base(src, snapshot[:-8] + "42b20105")


def payload(ext, n, series):
    key = f"coefficients-v1:{series}:{n}:{ext}".encode("ascii")
    stream = hashlib.shake_256(key).digest(8192)
    change = series == "shift"
    if ext == "bin":
        if not change:
            return stream
        return b"".join(stream[i : i + 64] + bytes(448) for i in range(0, 1024, 64))
    if ext == "csv":
        values = []
        for i in range(256):
            start = i * 16
            token = stream[start : start + 16].hex()
            if not change:
                row = f"{n:05d},{i:05d},{token[:7]},status,{i % 4:04d}"
            else:
                row = f"{token[:15]},{token[15:30]}"
            values.append((row + "\n").encode())
        return b"".join(values)
    assert ext == "txt"
    rows = []
    for i in range(128):
        s = stream[i * 32 : i * 32 + 32].hex()
        if change:
            text = f"{n:03d} {s[:59]}"
        else:
            text = f"Device {n:03d} recorded event {i:03d}, group {i % 3:02d}, code {s[:8]}."
        rows.append(text.ljust(63).encode() + b"\n")
    return b"".join(rows)


types = ("csv", "txt", "bin")


def sets():
    for series in ["train", "repeat", "shift"]:
        for family in types + (("mix",) if series != "train" else ()):
            files = {}
            for n in range(192):
                ext = family if family != "mix" else types[n % 3]
                # Disjoint contents for mixed archives, including same-series individual files.
                block = payload(ext, n + (300 if family == "mix" else 0), series)
                assert len(block) == 8192
                files[f"part-{n:03d}.{ext}"] = block
            yield series, family, files


population = list(sets())
file_ids = set()
for _, _, files in population:
    for payload_bytes in files.values():
        key = hashlib.sha256(payload_bytes).hexdigest()
        assert key not in file_ids
        file_ids.add(key)
print(
    json.dumps(
        dict(
            version=__version__,
            commit=__commit__,
            host=platform.platform(),
            sqlite=sqlite3.sqlite_version,
            python=platform.python_version(),
            unique_files=len(file_ids),
            byte_limit=LIMIT,
            files_per_case=192,
            bytes_per_file=8192,
        )
    ),
    flush=True,
)
for method, levels in [("gzip", [1, 6]), ("zstd", [1, 3]), ("zip-deflate", [1, 6])]:
    for level in levels:
        by_type = {}
        for series, family, files in population:
            with tempfile.TemporaryDirectory() as d, patch.object(
                planning, "namespace", steady
            ), patch.object(sampling, "regular_source", wraps=sampling.regular_source) as opens:
                measured = bench.measure(
                    Path(d).resolve(), series + "-" + family, files, method, level, limit=LIMIT
                )
            totals = collections.Counter()
            for name, raw in files.items():
                totals[name.split(".")[-1]] += len(raw)
            assert (
                0 < opens.call_count <= LIMIT // 4096
                and measured["read"] == LIMIT
                and measured["logical"] == 192 * 8192
            )
            assert measured["level"] == level
            data = dict(
                **measured,
                family=family,
                series=series,
                opens=opens.call_count,
                weights=dict(totals),
                digest=hashlib.sha256(b"".join(files.values())).hexdigest(),
            )
            if series == "train":
                by_type[family] = measured["actual"]
            else:
                # One ratio per type, level and algorithm using total bytes including framing.
                num = sum(totals[t] * by_type[t] for t in types)
                den = 192 * 8192
                data["table"] = (num + den // 2) // den
            print(json.dumps(data), flush=True)
        print(method, level, by_type, file=sys.stderr, flush=True)
