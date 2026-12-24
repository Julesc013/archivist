#!/usr/bin/env python3
"""Measure blind and sampled projections against actual decoded, sealed builds."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import compression, recovery
from archivist.application import Application
from archivist.operations import approval_action

LIMIT = 98304


def inputs():
    opaque = hashlib.shake_256(b"Archivist blind holdout 1").digest(1572864)
    records = "".join(
        f"{n:07},{n % 19},camera{n % 11},saved,{n * 31 % 5309}\n" for n in range(45000)
    ).encode()
    yield "structured", {"records.csv": records}
    yield (
        "mixed",
        {
            "photo.jpg": opaque[:632000],
            "tables.csv": records,
            "unknown": opaque[632000:],
            "notes.txt": b"abc" * 2000,
        },
    )
    yield "mislabelled", {"notes.txt": opaque}
    yield "tiny", {f"log-{n:04}.txt": records[n * 73 : (n + 1) * 73] for n in range(130)}
    # Independent stress case. Deliberately surround opaque data with long
    # low-entropy spans at the ends and in the middle.
    edge = bytes(65536)
    yield (
        "hidden-entropy",
        {"backup.raw": edge + opaque[:700000] + edge + opaque[700000:1400000] + edge},
    )


def reviewed(app, action, **args):
    review = app.call(approval_action(action), args)
    return app.call(action, dict(args, approval=review["approval"]))


def measure(root, workload, files, codec, level=None, *, whole=False, planned=False, limit=LIMIT):
    src = root / "source"
    src.mkdir()
    for name, data in files.items():
        path = src / name
        path.write_bytes(data)
        os.utime(path, ns=(1700000000123456789,) * 2)
    workspace = root / "workspace"
    app = Application(
        workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
    )
    snapshot = reviewed(app, "scan", root=str(src), backend="filesystem", cache_extensions=True)
    plan = reviewed(
        app,
        "plan",
        snapshots=[snapshot["snapshot_id"]],
        policy=dict(
            codec=codec,
            minimum=0,
            target=8000000,
            maximum=10000000,
            **({"level": level} if level is not None else {}),
        ),
    )
    args = {"plan_id": plan["id"]}
    packages = app.call("packages", dict(args, kind="data"))["packages"]
    if len(packages) != 1:
        raise RuntimeError("Expected one payload")
    package = packages[0]["id"]

    def estimate():
        result = app.call("estimates", dict(args, package_id=package))
        if result["total"] != 1 or result["rows"][0]["package_id"] != package:
            raise RuntimeError("Package scope mismatch")
        return result["rows"][0]

    cold = estimate()
    sample = reviewed(
        app,
        "sample",
        **args,
        package_id=package,
        max_bytes=limit,
        **({"planned": True} if planned else {}),
        **({"whole": True} if whole else {}),
    )
    trial = estimate()
    stored = codec in ("zip-store", "7z-copy")
    recorded = stored and not any(
        item["planned"] and item.get("projection_method") == "complete_container"
        for item in sample["results"]
    )
    if (
        trial["basis"] != ("RECORDED" if recorded else "SAMPLED")
        or cold["basis"] != ("RECORDED" if stored else "HEURISTIC")
        or sample["sample_bytes"] > limit
        or (planned and len(sample["results"]) != 1)
    ):
        raise RuntimeError("Evidence leaked or budget exceeded")
    build = reviewed(app, "build", **args, output=str(root / "stage"))
    archive, _, refs = recovery.inspect(build["path"])
    ref = next(r for r in refs if r["package_id"] == package)
    receipt, path, _ = recovery.validate_receipt(archive, ref)
    actual = path.stat().st_size
    if (
        build["state"] != "COMPLETE"
        or receipt["artifact_bytes"] != actual
        or (
            stored
            and (
                cold["forecast_encoded_bytes"] != actual
                or trial["forecast_encoded_bytes"] != actual
            )
        )
        or estimate()["forecast_encoded_bytes"] != actual
    ):
        raise RuntimeError("Mismatch between measured bytes, receipt and advice")
    if (
        actual > trial["estimated_artifact_bytes"]
        or trial["estimated_artifact_bytes"] != cold["estimated_artifact_bytes"]
    ):
        raise RuntimeError("Budget violation")
    return dict(
        case=workload,
        codec=codec,
        level=packages[0]["level"],
        files=len(files),
        logical=sum(map(len, files.values())),
        read=sample["sample_bytes"],
        whole=sample["whole"],
        recipes=len(sample["results"]),
        cold=cold["forecast_encoded_bytes"],
        sampled=trial["forecast_encoded_bytes"],
        budget=trial["estimated_artifact_bytes"],
        actual=actual,
    )


def holdout():
    # Different series and file counts from the design cases above. Keep
    # incompressible data, repeating binary blocks and ambiguous suffixes.
    raw = hashlib.shake_256(b"second series").digest(2150000)
    table = "".join(
        f"{i * i},{raw[i]},{i % 31:02d}:{i % 59:02d},boot {i // 17}\n" for i in range(52000)
    ).encode()
    yield (
        "sparse-binary",
        {"device.img": (bytes(4096) + raw[0:1536]) * 320, "index.bin": raw[2000:39000]},
    )
    yield (
        "logs-and-archives",
        {
            "events.jsonl": table,
            "events.gz": gzip.compress(table, mtime=0),
            "photo.png": raw[:850000],
            "info": b"*" * 8192,
        },
    )
    yield (
        "mixed-same-suffix",
        {
            f"item-{i:03}.dat": (
                raw[i * 7000 : (i + 1) * 7000] if i % 4 == 0 else table[i * 7000 : (i + 1) * 7000]
            )
            for i in range(170)
        },
    )
    yield "repeated-objects", {f"file-{i:03}.txt": raw[:32000] for i in range(72)}


def validation():
    # Kept separate from the two diagnostic runs. Do not retune on this set.
    contents = hashlib.shake_256(b"Archivist unseen 3").digest(1800000)
    rows = "".join(
        f"{i:07d} {i % 53} {contents[i]} {contents[i + 73]} \n" for i in range(70000)
    ).encode()
    yield (
        "mixed-locales",
        {
            "資料.csv": rows,
            "image.avif": contents[:790000],
            "inventário.json": b'{"records":[]}\n' * 540,
        },
    )
    yield (
        "raw-and-deflated",
        {
            "part": contents[700000:],
            "part2.gz": gzip.compress(rows, mtime=0),
            "notes.log": rows[:104000],
        },
    )
    yield (
        "many-small",
        {
            f"item-{i:03}.bin": contents[i * 787 : i * 787 + 1734]
            if i % 7 == 1
            else rows[i * 449 : i * 449 + 1333]
            for i in range(220)
        },
    )
    yield (
        "nested-repetition",
        {
            "volume.raw": b"".join(
                bytes(341) + contents[(i % 7) * 1024 : (i % 7 + 1) * 1024] for i in range(1350)
            )
        },
    )


def skew():
    # Within each pair the size distribution and file extensions are identical.
    # Exchange which files contain opaque data without changing the review budget.
    raw = hashlib.shake_256(b"same-band imbalance").digest(4500000)
    for band, big, size, count in [
        ("medium", 1030000, 65536, 56),
        ("small", 61440, 384, 154),
    ]:
        for opaque in (True, False):
            files = {"0000.dat": raw[:big] if opaque else bytes(big)}
            for i in range(count):
                start = i * size
                files[f"{i + 1:04}.dat"] = bytes(size) if opaque else raw[start : start + size]
            yield band + ("-opaque" if opaque else "-blank"), files


def growth():
    """Separate holdout at non-default levels with independent and shared histories."""
    body = hashlib.shake_256(b"Archivist growth controls 2026.12").digest(2400000)
    tile = body[15000:29331]
    yield "recurring-template", {"catalogue.dat": tile * 139}
    yield (
        "variable-record",
        {"journal.bin": b"".join(tile + body[i * 1283 : (i + 1) * 1283] for i in range(132))},
    )
    yield "new-content", {"telemetry.csv": body[:2024387]}
    yield "changing-regions", {"disk.img": bytes(420000) + body[:1474129] + bytes(270100)}
    yield "midstream-switch", {"store.bin": tile * 56 + body[:720093] + tile * 33}
    yield (
        "separate-members",
        {f"block-{i:03}.bin": tile + body[i * 1601 : (i + 1) * 1601] for i in range(90)},
    )
    yield "blank", {"scratch.raw": bytes(1755939)}


def members():
    """Fixed records from independent, shared, alternating and sparse populations."""
    data = hashlib.shake_256(b"Archivist member study 2026-12").digest(3100000)
    for width, same, label in (
        (12288, 9403, "header"),
        (18432, 6107, "footer"),
        (16384, 0, "distinct"),
        (9216, 0, "mixed"),
        (12288, 7000, "alternate"),
        (21504, 21504, "identical"),
        (8192, 8192, "zeros"),
        (41017, 23001, "distant"),
    ):
        files = {}
        for i in range(64):
            start = (i + 1) * width
            tail = data[start : start + width - same]
            base = width * (i % 2) if label == "alternate" else 0
            common = data[base : base + same]
            payload = tail + common if label == "footer" else common + tail
            if label == "zeros" or (label == "mixed" and i % 3 == 0):
                payload = bytes(width)
            files[f"item-{i:04}.raw"] = payload
        yield label, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    series = parser.add_mutually_exclusive_group()
    series.add_argument("--holdout", action="store_true")
    series.add_argument("--validation", action="store_true")
    series.add_argument("--skew", action="store_true")
    series.add_argument("--growth", action="store_true")
    series.add_argument("--members", action="store_true")
    parser.add_argument("--planned", action="store_true", help="Use the desktop and CLI default")
    parser.add_argument("--max-bytes", type=int, default=LIMIT, help="Source read limit in bytes")
    options = parser.parse_args()
    if not shutil.which("zstd"):
        raise SystemExit("Install zstd to measure all recipes")
    rows = []
    fixtures = (
        members
        if options.members
        else growth
        if options.growth
        else skew
        if options.skew
        else validation
        if options.validation
        else holdout
        if options.holdout
        else inputs
    )
    for workload, files in fixtures():
        for codec in compression.PROFILES:
            if codec == "auto":
                continue
            with tempfile.TemporaryDirectory(prefix="archivist-projection-") as folder:
                level = (
                    {
                        "gzip": 2,
                        "zstd": 5,
                        "xz": 4,
                        "bzip2": 5,
                        "7z-lzma2": 4,
                        "zip-deflate": 3,
                    }.get(codec)
                    if options.growth
                    else None
                )
                row = measure(
                    Path(folder).resolve(),
                    workload,
                    files,
                    codec,
                    level,
                    planned=options.planned,
                    limit=options.max_bytes,
                )
                print(workload, codec, row["sampled"], row["actual"], file=sys.stderr, flush=True)
                rows.append(row)
    print(
        json.dumps(
            dict(
                python=platform.python_version(),
                platform=sys.platform,
                sqlite=sqlite3.sqlite_version,
                zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
                sample_limit=options.max_bytes,
                planned=options.planned,
                rows=rows,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
