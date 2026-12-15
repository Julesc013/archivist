"""Compare the packing kernel with independent checks on tiny sibling sets.

The exhaustive search is deliberately more permissive. It can put small units
from the same directory into different hosts. It never joins two intact hosts.
No output here describes an actual media allocation.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path.cwd()))
from archivist.packing import _group  # noqa: E402
from archivist.progress import Progress  # noqa: E402

MB = 1000000
MIN = 100 * MB
TARGET = 200 * MB
MAX = 400 * MB
HEADER = 10240
VALUES = (0, 1, 20, 30, 40, 60, 88, 100, 150, 300, 345, 350, 355, 365, 390)


def cost(size):
    # One short path per group. Each file uses padded content plus five blocks.
    return 512 * ((size + 511) // 512 + 5)


def all_healthy(parts, groups=()):
    if not parts:
        return all(size >= MIN for size, _ in groups)
    size = parts[0]
    if size < MIN:
        for i, (amount, used) in enumerate(groups):
            if used + cost(size) <= MAX:
                combined = (amount + size, used + cost(size))
                if all_healthy(parts[1:], groups[:i] + (combined,) + groups[i + 1 :]):
                    return True
    return all_healthy(parts[1:], groups + ((size, HEADER + cost(size)),))


def actual(db, sizes, reverse=False):
    # Data fixtures at the kernel boundary only. The application tests cover
    # unit derivation, membership persistence and independent reconstruction.
    for table in ("assignments", "units", "bins", "parts"):
        db.execute("DELETE FROM " + table)
    db.execute("DROP TABLE IF EXISTS residuals")
    rows = [(str(i), str(i), "", "none", 3, v, cost(v)) for i, v in enumerate(sizes)]
    db.executemany("INSERT INTO units VALUES (?,?,?,?,?,?,?)", rows[::-1] if reverse else rows)
    _group(db, MIN, TARGET - HEADER, MAX - HEADER, Progress())
    bins = {row["id"]: [] for row in db.execute("SELECT id FROM bins")}
    for member, owner in db.execute("SELECT id,owner FROM assignments"):
        bins[owner].append(int(member))
    result = sorted(tuple(sorted(members)) for members in bins.values())
    assert sorted(itertools.chain(*result)) == list(range(len(sizes)))
    for group in result:
        assert group and sum(sizes[i] >= MIN for i in group) <= 1
        assert HEADER + sum(cost(sizes[i]) for i in group) <= MAX
    return result


def run():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE units(id TEXT PRIMARY KEY,anchor TEXT,parent TEXT,codec TEXT,level INTEGER,size INTEGER,cost INTEGER);
        CREATE TABLE bins(id TEXT PRIMARY KEY,anchor TEXT,parent TEXT,codec TEXT,level INTEGER,size INTEGER,cost INTEGER,kind TEXT,merged INTEGER);
        CREATE TABLE assignments(id TEXT PRIMARY KEY,owner TEXT);
        CREATE TABLE parts(id TEXT PRIMARY KEY);
    """)
    tested = residuals = avoidable = 0
    examples = []
    try:
        for count in range(1, 6):
            for case in itertools.combinations_with_replacement(VALUES, count):
                sizes = [n * MB for n in case]
                result = actual(db, sizes)
                assert result == actual(db, sizes, True), case
                tested += 1
                small = [g for g in result if sum(sizes[i] for i in g) < MIN]
                if not small:
                    continue
                residuals += 1
                for group in small:
                    for other in result:
                        if other != group:
                            assert HEADER + sum(cost(sizes[i]) for i in group + other) > MAX, case
                if all_healthy(tuple(reversed(sizes))):
                    avoidable += 1
                    if len(examples) < 5:
                        examples.append(
                            dict(input_MB=case, groups=[[case[i] for i in g] for g in result])
                        )
    finally:
        db.close()
    print(
        json.dumps(
            dict(
                cases=tested,
                insertion_orders=2,
                cases_with_small=residuals,
                avoidable_with_global_reassignment=avoidable,
                examples=examples,
                missed_direct_fits=0,
            ),
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    run()
