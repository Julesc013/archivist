"""Measure file mixes from a clean Archivist checkout and its two sealed packages.

Run with Python -I -B real_forecasts.py CHECKOUT PORTABLE_DIRECTORY > rows.jsonl
on a trusted checkout. Requires the Archivist runtime dependencies and zstd.
No source contents are written to the output. Inputs are staged under new names
with deterministic mtimes and a fixed scan suffix in disposable directories. Each measurement
uses a new scan, project, plan and verified build. Time covers the entire case.
"""

from __future__ import annotations
import argparse
import hashlib
import json
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("checkout", type=Path)
parser.add_argument("portable", type=Path)
group = parser.add_mutually_exclusive_group()
group.add_argument(
    "--wide",
    action="store_true",
    help="Compare 2 and 32 MiB read budgets on the same workloads",
)
group.add_argument(
    "--default-budget",
    action="store_true",
    help="Measure the historical 32 MiB budget on the same six compression profiles",
)
group.add_argument(
    "--planned",
    action="store_true",
    help="Measure the automatic planned setting with a 32 MiB allowance, including eligible complete trials",
)
args = parser.parse_args()
repo, bundle = (value.resolve(strict=True) for value in (args.checkout, args.portable))
# -I excludes the directory containing the paired workload driver.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stream_forecasts import fixed_namespace  # noqa: E402

sys.path[0] = str(repo)
from archivist import planning  # noqa: E402
from scripts import benchmark_projection as bench  # noqa: E402


def git(*args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def emit(**row):
    print(json.dumps(row, sort_keys=True), flush=True)


def workloads():
    paths = sorted(
        p for p in git("ls-files", "-z", "source", "tests", "docs").decode().split("\0") if p
    )

    def files(prefix, extensions):
        match = [p for p in paths if p.startswith(prefix + "/") and Path(p).suffix in extensions]
        return {
            f"entry-{n:04}{Path(p).suffix}": (repo / p).read_bytes() for n, p in enumerate(match)
        }

    application = files("source", {".py", ".js", ".css", ".html"})
    handbook = files("docs", {".md", ".csv", ".json"})
    tests = files("tests", {".py", ".cjs", ".txt", ".sqlite"})
    portable = {
        p.name: p.read_bytes()
        for p in sorted(bundle.iterdir())
        if p.name.endswith((".zip", ".tar.gz"))
    }
    assert len(portable) == 2
    yield "runtime", application
    yield "documentation-and-measurements", handbook
    yield "tests", tests
    yield "portable-distributions", portable
    yield "runtime-and-distributions", {**application, **portable}


def recipes():
    for method, profile in bench.compression.PROFILES.items():
        if method == "auto":
            continue
        levels = {profile["default"]}
        if profile["maximum"]:
            levels.update((1, profile["maximum"]))
        if method == "zstd":
            levels.update((9, 15, 19))
        for level in sorted(levels):
            yield method, level, level == profile["default"]


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    assert not git("status", "--porcelain")
    head = git("rev-parse", "HEAD").decode().strip()
    receipt = json.loads((bundle / "build-receipt.json").read_text())
    assert receipt["source_commit"] == head
    for item in receipt["artifacts"]:
        path = bundle / Path(item["file"]).name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
    emit(
        commit=head,
        tree=git("rev-parse", "HEAD^{tree}").decode().strip(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        platform=sys.platform,
        zstd=subprocess.check_output(["zstd", "--version"], text=True).strip(),
        packages=receipt["artifacts"],
        schema=2,
        fixed_namespace=True,
    )
    limits = [32 * 1024**2] if args.default_budget or args.planned else [98304, 524288, 2097152]
    if args.wide:
        limits = [2 * 1024**2, 32 * 1024**2]
    for name, files in workloads():
        actual_sizes = {}
        for limit in limits:
            for codec, level, default in recipes():
                if limit != 98304 and (not default or level == 0):
                    continue
                with tempfile.TemporaryDirectory(
                    prefix="archivist-real-forecast-"
                ) as area, fixed_namespace(planning):
                    start = time.monotonic()
                    row = bench.measure(
                        Path(area).resolve(),
                        name,
                        files,
                        codec,
                        level,
                        limit=limit,
                        planned=args.planned,
                    )
                    if actual_sizes.setdefault((codec, level), row["actual"]) != row["actual"]:
                        raise RuntimeError("Encoded size changed across read budgets")
                    if row["read"] > limit or (row["whole"] and row["read"] != row["logical"]):
                        raise RuntimeError("Read budget or full coverage mismatch")
                    if row["logical"] <= limit and not row["whole"]:
                        raise RuntimeError("Insufficient working memory for this complete trial")
                    emit(
                        limit=limit,
                        at_default=default,
                        planned=args.planned,
                        seconds=round(time.monotonic() - start, 5),
                        **row,
                    )
    assert git("rev-parse", "HEAD").decode().strip() == head and not git("status", "--porcelain")


if __name__ == "__main__":
    main()
