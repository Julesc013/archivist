"""Isolate membership fragmentation using the production allocator on dense synthetic IDs."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace

from fixture import ROOT
from archivist import membership, owner_schema
from archivist.progress import Progress


def measure(path, count, run):
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(
            """
            CREATE TABLE plans(id TEXT PRIMARY KEY);
            CREATE TABLE packages(plan_id TEXT,id TEXT,PRIMARY KEY(plan_id,id));
            CREATE TABLE nodes(id INTEGER PRIMARY KEY);
            INSERT INTO plans VALUES ('trial');
            INSERT INTO packages VALUES ('trial','A'),('trial','B');
        """
            + owner_schema.SCHEMA
        )
        db.execute(
            """WITH RECURSIVE seq(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM seq WHERE i<?)
                      INSERT INTO nodes SELECT i FROM seq""",
            (count,),
        )
        writer = membership.Draft(SimpleNamespace(db=db), "trial")
        for i, package in enumerate("AB"):
            writer.assign(
                package, "SELECT id FROM nodes WHERE ((id-1)/?)%2=?", (run, i), Progress()
            )
        db.commit()
        owner_schema.check_spans(db)
        if (
            db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
            or db.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Fixture integrity failure")
        rows = 0
        following = 1
        for node, span, package in db.execute(
            """SELECT m.node_id,m.span,k.package_id FROM members m
               JOIN owner_keys k ON k.plan_key=m.plan_key AND k.id=m.package_key
               ORDER BY m.plan_key,m.node_id"""
        ):
            block = (node - 1) // run
            if node != following or block != (node + span - 2) // run or package != "AB"[block % 2]:
                raise ValueError("Coverage or ownership mismatch")
            following += span
            rows += 1
        if following != count + 1:
            raise ValueError("Missing tail")
        trees = dict(
            db.execute("""SELECT name,sum(pgsize) FROM dbstat
            WHERE name IN ('members','package_members','plan_keys','owner_keys')
            OR name GLOB 'sqlite_autoindex_?*keys_*' GROUP BY name""")
        )
        if len(trees) != 8:
            raise ValueError("Unexpected ownership schema")
        return dict(
            logical=count,
            run=run,
            physical=rows,
            trees=trees,
            members_and_index=trees["members"] + trees["package_members"],
            including_keys=sum(trees.values()),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.scratch) as temp:
        print(
            json.dumps(
                dict(
                    baseline=subprocess.check_output(
                        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
                    ).strip(),
                    sqlite=sqlite3.sqlite_version,
                    cases=[
                        measure(Path(temp) / str(run), 1_000_000, run)
                        for run in (500000, 8192, 128, 16, 4, 2, 1)
                    ],
                )
            )
        )
