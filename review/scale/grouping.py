"""Compare two equivalent grouping queries on a local fixture, each in a new process."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from fixture import physical_owners, emit, rss
from archivist.compat import configure_sqlite
from archivist.util import canonical

CURRENT = """SELECT p.id,p.anchor,p.reason,p.codec,p.level,SUM(n.size) size,SUM(n.total_cost) cost
               FROM packages p JOIN owned_members m ON m.plan_id=p.plan_id AND m.package_id=p.id
               JOIN nodes n ON n.id=m.node_id
               WHERE p.plan_id=? AND p.snapshot_id=? AND p.kind='data' GROUP BY p.id"""
# Keep p on the outside of the nested loops. The package-members index covers the next key.
ORDERED = CURRENT.replace(" JOIN ", " CROSS JOIN ")


def sample(path, mode):
    sql = CURRENT if mode == "current" else ORDERED
    with closing(
        sqlite3.connect((path / "control/workspace.sqlite").as_uri() + "?mode=ro", uri=True)
    ) as db:
        physical_owners(db)
        configure_sqlite(db, read_only=True)
        db.execute("PRAGMA cache_size=-8192")
        (params,) = db.execute("SELECT plan_id,snapshot_id FROM plan_sources")
        strategy = [row[-1] for row in db.execute("EXPLAIN QUERY PLAN " + sql, params)]
        h = hashlib.sha256()
        count = 0
        start, cpu = time.perf_counter(), time.process_time()
        for row in db.execute(sql, params):
            h.update(canonical(row))
            count += 1
        emit(
            phase="group",
            mode=mode,
            seconds=time.perf_counter() - start,
            cpu=time.process_time() - cpu,
            query=strategy,
            groups=count,
            digest=h.hexdigest(),
            memory=rss(),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--worker", choices=("current", "ordered"))
    args = parser.parse_args()
    if args.worker:
        sample(args.fixture.resolve(), args.worker)
    else:
        expected = None
        for modes in [("current", "ordered"), ("ordered", "current"), ("current", "ordered")]:
            for mode in modes:
                line = subprocess.check_output(
                    [sys.executable, __file__, str(args.fixture), "--worker", mode], text=True
                )
                row = json.loads(line)
                outcome = (row["groups"], row["digest"])
                if expected is not None and expected != outcome:
                    raise ValueError("group sequence or values changed")
                expected = outcome
                print(line.strip(), flush=True)
