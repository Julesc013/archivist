"""Time collection placement on generated package facts, without payload or device I/O."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from archivist import __commit__, artifact_locations, capacity
from archivist.progress import Progress
from archivist.util import canonical


def trial(count, sets):
    roots = []
    rows = []
    expected = 0
    for index in range(sets):
        key = f"set-{index}"
        kit = 4321 + index
        packages = {}
        for number in range(index, count, sets):
            ident = f"payload-{number:09d}"
            packages[ident] = 1024 + (number % 37)
        packages[f"directory-{index}"] = 711
        expected += sum(packages.values()) + kit + capacity.COPY_SET_ALLOWANCE_BYTES
        facts = {
            name: dict(
                id=name,
                kind="directories" if name.startswith("directory") else "data",
                snapshot_id=key,
                allocation_bytes=size,
            )
            for name, size in packages.items()
        }
        rows.extend(facts.values())
        roots.append(
            dict(
                root=key,
                packages=facts,
                measurement={
                    "archive_selection": key,
                    "recovery_kit": {"recovery_kit_bytes": kit, "largest_file_bytes": kit},
                },
            )
        )
    store = SimpleNamespace(need=lambda *args: {"fingerprint": "test"}, rows=lambda *args: rows)
    media = [dict(id="one", capacity=expected)]
    with patch.object(artifact_locations, "measured_sets", return_value=(roots, [])):
        started = time.perf_counter()
        cpu = time.process_time()
        result = artifact_locations.allocate(store, "plan", media, Progress())
        elapsed, process = time.perf_counter() - started, time.process_time() - cpu
    (medium,) = result["media"]
    groups = sorted(medium["copy_groups"], key=lambda g: g["bundle"])
    actual = {g["bundle"]: g["packages"] for g in groups}
    if (
        result["unallocated"]
        or len(groups) != sets
        or actual != {r["root"]: sorted(r["packages"]) for r in roots}
        or medium["used"] != expected
        or sum(g["required_bytes"] for g in groups) != expected
    ):
        raise ValueError("Placement differs from independently counted packages and sets")
    return dict(
        commit=__commit__,
        python=sys.version.split()[0],
        payloads=count,
        sets=sets,
        charged=expected,
        selection_sha256=hashlib.sha256(canonical(groups)).hexdigest(),
        wall_seconds=elapsed,
        cpu_seconds=process,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", nargs="+", type=int)
    parser.add_argument("--sets", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if not 0 < args.sets <= min(args.counts) or args.repeats < 1:
        parser.error("Choose one or more sets with at least one payload each and positive repeats")
    for n in args.counts:
        for _ in range(args.repeats):
            print(json.dumps(trial(n, args.sets)), flush=True)
