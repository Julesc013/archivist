"""Compare the planner's immediate-directory query on disposable node projections."""

from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time

from node_prices import ROOT, VIEW, check, project

QUERY = "SELECT * FROM nodes WHERE parent=? AND kind='directory' AND eligible=1 ORDER BY name"


def lookup(db, parents):
    start = time.perf_counter_ns()
    found = [(p, row) for p in parents for row in db.execute(QUERY, (p,))]
    return time.perf_counter_ns() - start, found


def main():
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as scratch, ExitStack() as stack:
        root = Path(scratch)
        work = root / "fixture"
        output = subprocess.check_output(
            [sys.executable, str(ROOT / "review/scale/fixture.py"), str(work),
             "--count", "100000", "--shape", "spread", "--cache-extensions"], text=True
        )
        source = work / "control/workspace.sqlite"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as control:
            parents = [row[0] for row in control.execute(
                "SELECT id FROM nodes WHERE kind='directory' ORDER BY id"
            )]
            control.execute(VIEW)
            expected = [(p,row) for p in parents for row in control.execute(QUERY.replace("FROM nodes", "FROM observed_nodes"), (p,))]
            check(len(parents) == 101 and len(expected) == 100)
        variants = ["control", "shared", "partial"]
        connections = {}
        results = {}
        for name in variants:
            target = root / name
            project(source, target, False, False, name != "control")
            db = stack.enter_context(closing(sqlite3.connect(target)))
            connections[name] = db
            if name == "partial":
                db.execute("CREATE INDEX dirs ON nodes(parent,name) WHERE kind='directory' AND eligible=1")
                db.commit()
            plan = db.execute("EXPLAIN QUERY PLAN " + QUERY, (parents[0],))
            results[name] = dict(total=target.stat().st_size, query=[r[3] for r in plan], ns=[])
            check(lookup(db, parents)[1] == expected)
        for i in range(9):
            for name in variants[i % 3:] + variants[:i % 3]:
                elapsed, found = lookup(connections[name], parents)
                check(found == expected)
                results[name]["ns"].append(elapsed)
        print(json.dumps(dict(environment=json.loads(output.splitlines()[0]), results=results),
                         indent=2))


if __name__ == "__main__":
    main()
