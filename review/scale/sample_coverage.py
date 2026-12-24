"""Measure spatial coverage alone. No files are created or compressed.

From a checkout root run python -I -B review/scale/sample_coverage.py.
Limits and offsets are in bytes. Each circular translation preserves content.
"""

from __future__ import annotations

import json
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from archivist import __commit__, composition

MIB = 2**20
SIZE = 48 * MIB
CAP = 32 * MIB
STEP = MIB // 8


def centred(parts):
    """Use one centred window per equal stratum, preserving the exact budget."""
    for i in range(parts):
        width = CAP * (i + 1) // parts - CAP * i // parts
        yield SIZE * i // parts + (SIZE // parts - width) // 2, width


def opaque_bytes(regions, runs, shift):
    return sum(
        max(0, min(pos + width, end + delta) - max(pos, start + delta))
        for pos, width in regions
        for start, end in runs
        for delta in (shift - SIZE, shift)
    )


def measure(regions, runs):
    end = 0
    for pos, width in regions:
        if not end <= pos < pos + width <= SIZE:
            raise ValueError("Region outside file or overlapping")
        end = pos + width
    if sum(width for _, width in regions) != CAP:
        raise ValueError("Different byte budget")
    total = sum(end - start for start, end in runs)
    errors = [
        abs(opaque_bytes(regions, runs, shift) * SIZE / CAP - total) * 100 / total
        for shift in range(0, SIZE, STEP)
    ]
    return {
        "opaque_bytes": total,
        "opaque_read_at_zero": opaque_bytes(regions, runs, 0),
        "offsets": len(errors),
        "median_pct": statistics.median(errors),
        "worst_pct": max(errors),
        "within_one_pct": sum(value <= 1 for value in errors),
    }


def main():
    layouts = {"mixed": [(9 * MIB, 24 * MIB), (38 * MIB, SIZE)]}
    for repeats in (16, 32):
        cycle = SIZE // repeats
        layouts[f"periodic_{repeats}"] = [(i, i + cycle // 2) for i in range(0, SIZE, cycle)]
    selectors = {"checkout": composition._regions(SIZE, CAP)}
    for count in (4, 6, 8, 12, 16, 32):
        selectors[f"centred_{count}"] = list(centred(count))
    results = {
        name: {key: measure(regions, runs) for key, regions in selectors.items()}
        for name, runs in layouts.items()
    }
    print(
        json.dumps(
            {
                "commit": __commit__,
                "file_bytes": SIZE,
                "read_bytes": CAP,
                "step_bytes": STEP,
                "regions": selectors,
                "layouts": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
