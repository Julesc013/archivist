"""Linux comparison of standalone tape-image inventory memory with a damaged tail.

Run with the checkout and tests on PYTHONPATH. The first three positions are a
valid fixture. All later positions are empty placeholders, never real payloads.
"""

import argparse
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from archivist import __commit__, transport_reader
from test_transport_reader import image


CHILD = """
import json, resource, runpy, sys
from pathlib import Path
path, medium, budget = sys.argv[1:]
if int(budget):
    resource.setrlimit(resource.RLIMIT_AS, (int(budget), int(budget)))
inspect = runpy.run_path(path)["inspect_volume"]
try:
    result = inspect(medium)
except MemoryError:
    report = dict(state="memory_error")
else:
    report = dict(state=result["state"], groups=[r["group_id"] for r in result["groups"]],
                  issues=result["issues"], missing=result["missing_group_ids"])
status = Path("/proc/self/status").read_text().splitlines()
report["peak_kib"] = {row.split(":")[0]: int(row.split()[1]) for row in status
                      if row.startswith(("VmHWM:", "VmPeak:"))}
print(json.dumps(report))
"""


def exercise(positions, limit):
    with tempfile.TemporaryDirectory(prefix="tape-inventory-") as directory:
        root = Path(directory)
        medium = root / "image"
        _, group = image(medium)
        tape = medium / "tape"
        for i in range(3, positions):
            for suffix in ("tar", "mark.json"):
                (tape / f"{i:06d}.{suffix}").touch(exist_ok=False)
        runs = []
        for budget in (0, limit):
            content = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    CHILD,
                    transport_reader.__file__,
                    str(medium),
                    str(budget),
                ],
                cwd=root,
                text=True,
            )
            row = json.loads(content)
            if row["state"] != "memory_error":
                assert row["state"] == "INCOMPLETE" and row["groups"] == [group["group_id"]]
                assert not row["missing"] and row["issues"][0]["tape_file"] == 3
            runs.append({"limit": budget, **row})
    assert not root.exists()
    print(
        json.dumps(
            dict(
                commit=__commit__,
                python=platform.python_version(),
                platform=platform.platform(),
                positions=positions,
                runs=runs,
                cleanup=True,
            )
        ),
        flush=True,
    )
    if any(row["state"] == "memory_error" for row in runs):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--positions", type=int, default=100000)
    parser.add_argument("--limit", type=int, default=64000000)
    args = parser.parse_args()
    if not __debug__ or not 3 < args.positions <= transport_reader.MAX_FILES or args.limit <= 0:
        parser.error("Enable assertions and supply a supported position count and positive limit")
    exercise(args.positions, args.limit)
