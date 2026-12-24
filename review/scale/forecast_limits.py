"""Check how often individual forecasts meet a target and vary only text content."""

from __future__ import annotations

import base64
import hashlib
import json
import math
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from forecast_summary import check, summarize


def tails(path):
    prior = check(path)
    original, *rows = map(json.loads, path.read_text().splitlines())
    header, *extra = map(
        json.loads, path.with_name("forecast-default.jsonl").read_text().splitlines()
    )
    assert header == original and len(extra) == 30

    def keys(group):
        return {
            (r["case"], r["codec"], r["level"], r["files"], r["logical"], r["cold"]) for r in group
        }

    assert all(
        r["at_default"]
        and r["level"]
        and r["limit"] == 32 * 1024**2
        and 0 < r["read"] <= min(r["limit"], r["logical"])
        and r["actual"] <= r["budget"]
        for r in extra
    )
    assert keys(extra) == keys(r for r in rows if r["limit"] == 2097152)
    wide_header, *wide = map(
        json.loads, path.with_name("forecast-wide.jsonl").read_text().splitlines()
    )
    assert wide_header == original and len(wide) == 60
    for budget in (2097152, 33554432):
        current = [r for r in wide if r["limit"] == budget]
        assert len(current) == 30 and keys(current) == keys(extra)
        assert all(
            r["file_limit"] == 256
            and r["at_default"]
            and r["level"]
            and r["actual"] <= r["budget"]
            and 0 < r["read"] <= min(budget, r["logical"])
            for r in current
        )
    rows.extend(extra)
    result = {}
    for name, cap in (
        ("offline", 98304),
        ("96 KiB", 98304),
        ("512 KiB", 524288),
        ("2 MiB", 2097152),
        ("32 MiB", 33554432),
        ("wide 2 MiB", 2097152),
        ("wide 32 MiB", 33554432),
    ):
        selected = wide if name.startswith("wide") else rows
        subset = [r for r in selected if r["at_default"] and r["level"] and r["limit"] == cap]
        key = "cold" if name == "offline" else "sampled"
        errors = sorted(100 * abs(r[key] - r["actual"]) / r["actual"] for r in subset)
        summary = summarize(subset)
        result[name] = dict(
            comparisons=len(errors),
            source_read_percent=summary["source_read_percent"] if name != "offline" else 0,
            weighted_error_percent=summary["weighted_absolute_error_percent"][key],
            median_percent=round(statistics.median(errors), 3),
            p95_nearest_rank_percent=round(errors[math.ceil(0.95 * len(errors)) - 1], 3),
            worst_percent=round(max(errors), 3),
            below_ten_percent=sum(x < 10 for x in errors),
            at_most_five_percent=sum(x <= 5 for x in errors),
            underestimates=sum(r[key] < r["actual"] for r in subset),
        )
    return dict(commit=prior["commit"], comparison=result)


def matched(root):
    from scripts import benchmark_projection as bench

    size = 4 * 1024**2
    raw = base64.b64encode(hashlib.shake_256(b"retention comparison").digest(3 * size // 4))
    line = b"Journal entry 00001, closed normally.\n"
    repeated = (line * (1 + size // len(line)))[:size]
    output = []
    for name, content in (
        ("repeated line", repeated),
        ("unique printable data", raw),
        ("two equal sections", repeated[: size // 2] + raw[size // 2 :]),
    ):
        for cap in (98304, 2097152):
            with tempfile.TemporaryDirectory() as work:
                row = bench.measure(
                    Path(work).resolve(), name, {"journal.txt": content}, "zstd", 3, limit=cap
                )
                assert row["read"] == cap
                output.append(row)
    assert {r["logical"] for r in output} == {size}
    assert len({r["cold"] for r in output}) == len({r["budget"] for r in output}) == 1
    return dict(
        commit=subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
        ).strip(),
        python=platform.python_version(),
        platform=platform.platform(),
        zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
        cases=output,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    folder = Path(__file__).resolve().parent
    root = Path(sys.argv[1]).resolve(strict=True)
    sys.path.insert(0, str(root))
    print(
        json.dumps(
            dict(historical=tails(folder / "real-forecasts.jsonl"), matched=matched(root)), indent=2
        )
    )
