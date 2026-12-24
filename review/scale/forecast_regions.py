"""Compare the current large-file sampler with the previous six-region control.

Run on the matching portable build with its scripts on PYTHONPATH. All data
is generated in disposable directories. The output has one JSON row per build.
"""

from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch
from archivist import __commit__, composition, planning, recovery
from scripts.benchmark_projection import reviewed, Application

M = 2**20
DEFAULT = composition._regions
NAMESPACE = planning.namespace
CODECS = ("gzip", "zip-deflate", "zstd", "bzip2", "xz", "7z-lzma2")


def run_case(label, runs, offset, codec, root, layouts, size, limit, settings):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(root / "config")
    folder = root / "source"
    folder.mkdir()
    source = folder / "export.bin"
    data = bytearray(size)
    for n, (a, b) in enumerate(runs):
        data[a:b] = hashlib.shake_256(f"archivist-a-{n}".encode()).digest(b - a)
    if offset:
        data = data[-offset:] + data[:-offset]
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    del data
    os.utime(source, ns=(1700000000123456789,) * 2)
    workspace = root / "workspace"
    app = Application(
        workspace,
        workspace_approval=Application.review_workspace(workspace)["approval"],
    )
    snap = reviewed(app, "scan", root=str(folder), backend="filesystem", cache_extensions=True)
    # Use a fixed suffix for reproducibility, matching the in-tree dense control.
    with patch.object(planning, "namespace", lambda p, s: NAMESPACE(p, s[:-8] + "fedc1234")):
        plan = reviewed(
            app,
            "plan",
            snapshots=[snap["snapshot_id"]],
            policy=dict(minimum=0, target=96 * M, maximum=128 * M, codec=codec, **settings),
        )
    args = dict(plan_id=plan["id"])
    (p,) = app.call("packages", dict(args, kind="data"))["packages"]
    scope = dict(args, package_id=p["id"])

    def estimate():
        (row,) = app.call("estimates", scope)["rows"]
        return row

    cold = estimate()
    forecasts = {}
    for name, layout in layouts.items():
        calls = []

        def selector(length, count):
            assert (length, count) == (size, limit), (length, count)
            calls.append(1)
            return layout

        start = time.monotonic()
        # Delegate the control entirely to the unmodified application.
        with patch.object(composition, "_regions", DEFAULT if name == "checkout" else selector):
            sample = reviewed(app, "sample", **scope, planned=True, max_bytes=limit)
        row = estimate()
        assert name == "checkout" or calls
        assert row["basis"] == "SAMPLED" and sample["sample_bytes"] == limit and not sample["whole"]
        assert row["estimated_artifact_bytes"] == cold["estimated_artifact_bytes"]
        forecasts[name] = dict(
            bytes=row["forecast_encoded_bytes"],
            read=sample["sample_bytes"],
            seconds=round(time.monotonic() - start, 5),
        )
    build = reviewed(app, "build", **args, output=str(root / "stage"))
    archive, _, refs = recovery.inspect(build["path"])
    ref = next(r for r in refs if r["package_id"] == p["id"])
    receipt, path, _ = recovery.validate_receipt(archive, ref)
    actual = path.stat().st_size
    assert (
        build["state"] == "COMPLETE"
        and actual == receipt["artifact_bytes"] == estimate()["forecast_encoded_bytes"]
    )
    assert (
        actual <= cold["estimated_artifact_bytes"]
        and digest == hashlib.sha256(source.read_bytes()).hexdigest()
    )
    for row in forecasts.values():
        row["error_pct"] = 100 * (row["bytes"] - actual) / actual
    return dict(
        layout=label,
        codec=codec,
        level=p["level"],
        input_sha256=digest,
        actual=actual,
        allowance=cold["estimated_artifact_bytes"],
        forecasts=forecasts,
    )


def former(size, count):
    target = count - 8192
    return (
        [(0, 4096)]
        + [
            (
                4096 + target * i // 4 + (size - count) * (2 * i + 1) // 8,
                target * (i + 1) // 4 - target * i // 4,
            )
            for i in range(4)
        ]
        + [(size - 4096, 4096)]
    )


def fresh(size):
    yield (
        "paired-islands",
        [(size // 13, size // 11), (size * 8 // 13, size * 11 // 13)],
        size // 47,
    )
    yield (
        "phased-13",
        [(j * size // 13, j * size // 13 + size * 7 // (16 * 13)) for j in range(13)],
        size // 71,
    )
    pts = sorted(random.Random(20261225 + size).sample(range(size // 4096), 34))
    yield "irregular-17", [(a * 4096, b * 4096) for a, b in zip(pts[0::2], pts[1::2])], size // 102


def pilot(size):
    yield "island", [(size * 3 // 16, size * 5 // 16)], size // 32
    yield (
        "period-11",
        [(j * size // 11, j * size // 11 + size // 33) for j in range(11)],
        size // 59,
    )
    pts = sorted(random.Random(8113 + size).sample(range(size // 4096), 22))
    yield "bands-11", [(a * 4096, b * 4096) for a, b in zip(pts[0::2], pts[1::2])], size // 80


def holdout(size):
    # This holdout exposed resonance in the fixed-gap prototype. Retain
    # it as a regression control. It is no longer a blind validation set.
    yield "ends", [(0, size // 8), (size * 15 // 16, size)], size // 113
    yield (
        "period-41",
        [(j * size // 41, j * size // 41 + size // 123) for j in range(41)],
        size // 159,
    )
    pts = sorted(random.Random(20262711 + size).sample(range(size // 4096), 14))
    yield "bands-7", [(a * 4096, b * 4096) for a, b in zip(pts[0::2], pts[1::2])], size // 31


def independent(size):
    yield "middle-17pct", [(size * 41 // 100, size * 58 // 100)], size // 91
    yield (
        "period-29",
        [(j * size // 29, j * size // 29 + size * 4 // (29 * 7)) for j in range(29)],
        size // 269,
    )
    pts = sorted(random.Random(64516 + size).sample(range(size // 4096), 26))
    yield "bands-13", [(a * 4096, b * 4096) for a, b in zip(pts[0::2], pts[1::2])], size // 51


def main():
    suites = {
        "independent": (independent, [(26, 20), (39, 18), (67, 26)], {"level": 1}),
        "pilot": (pilot, [(48, 32), (64, 32), (96, 32)], {}),
        "fresh": (fresh, [(23, 16), (41, 21), (97, 32)], {"level": 1}),
        "holdout": (holdout, [(27, 17), (47, 24), (68, 19)], {"level": 1}),
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=sorted(suites))
    args = parser.parse_args()
    layouts, budgets, settings = suites[args.suite]
    for mib, read in budgets:
        size = mib * M
        limit = read * M
        choices = {"checkout": DEFAULT(size, limit), "previous": former(size, limit)}
        for name, runs, offset in layouts(size):
            for codec in CODECS:
                with TemporaryDirectory() as td:
                    r = run_case(
                        name, runs, offset, codec, Path(td), choices, size, limit, settings
                    )
                r.update(
                    suite=args.suite,
                    size=size,
                    limit=limit,
                    offset=offset,
                    commit=__commit__,
                    runs=runs,
                    regions=choices,
                )
                print(json.dumps(r), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    main()
