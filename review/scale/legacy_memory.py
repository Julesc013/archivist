"""Compare retaining all legacy package templates with two ordered passes."""

from __future__ import annotations

import argparse
from contextlib import closing
import gc
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
import tracemalloc

from archivist import __commit__, evidence
from archivist.progress import Progress


def run(db, count, streaming):
    progress = Progress()
    if streaming:
        headers = evidence._legacy_templates(db, progress)
    else:
        headers = [
            evidence.unpack_legacy(row[0])
            for row in db.execute("SELECT template FROM packages ORDER BY ord")
        ]
    if not all(row["codec"]["name"] == "none" for row in headers):
        raise ValueError("Unexpected template")
    ordered = evidence._legacy_templates(db, progress) if streaming else headers
    if sum(1 for _ in ordered) != count:
        raise ValueError("Template count changed")


def measure(count):
    source = next(Path("tests/fixtures/legacy-v13/plans").resolve().glob("*/plan.sqlite"))
    with closing(evidence.readonly(source)) as db:
        template = db.execute("SELECT template FROM packages ORDER BY ord LIMIT 1").fetchone()[0]
    seconds = {"list": [], "stream": []}
    peaks = {}
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE packages(ord INTEGER PRIMARY KEY, template BLOB)")
        db.executemany(
            "INSERT INTO packages(template) VALUES (?)", ((template,) for _ in range(count))
        )
        for sequence in (("list", "stream"), ("stream", "list"), ("list", "stream")):
            for mode in sequence:
                gc.collect()
                start = time.process_time()
                run(db, count, mode == "stream")
                seconds[mode].append(time.process_time() - start)
        for mode in seconds:
            gc.collect()
            tracemalloc.start()
            try:
                run(db, count, mode == "stream")
                peaks[mode] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
    return {
        "commit": __commit__,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "templates": count,
        "encoded_bytes_each": len(template),
        "peak_python_bytes": peaks,
        "cpu_seconds": seconds,
        "median_cpu": {mode: statistics.median(times) for mode, times in seconds.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", type=int, nargs="+")
    args = parser.parse_args()
    if min(args.counts) < 1:
        parser.error("Use positive template counts")
    for count in args.counts:
        print(json.dumps(measure(count)), flush=True)
