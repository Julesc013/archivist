"""Rebuild only node trees on matched generated fixtures. Never accepts a user database."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

from fixture import ROOT
from archivist.node_schema import VIEW

# Use the historical text-key DDL as a fixed control, independent of the
# current runtime representation.
SCHEMA = (ROOT/"tests/fixtures/workspace-v3.sql").read_text()


def check(condition):
    if not condition:
        raise ValueError("Generated node projection failed reconciliation")


def project(source, target, keys, binary, shared):
    """One observation. Keep the public identifier in a charged dictionary."""
    with closing(sqlite3.connect(target, uri=True)) as db:
        db.execute("PRAGMA page_size=4096")
        db.execute("ATTACH ? AS control", (source.as_uri() + "?mode=ro",))
        db.execute(VIEW.replace("main.", "control."))
        ddl = SCHEMA[SCHEMA.index("CREATE TABLE nodes"):SCHEMA.index("CREATE TABLE issues")]
        if keys:
            ddl = ddl.replace("snapshot_id TEXT", "snapshot_id INTEGER")
            db.execute("CREATE TABLE ids(k INTEGER PRIMARY KEY, external TEXT UNIQUE NOT NULL)")
            db.execute("INSERT INTO ids SELECT 1,id FROM control.snapshots")
        if binary:
            ddl = ddl.replace("sha256 TEXT", "sha256 BLOB")
        if shared:
            ddl = ddl.replace("UNIQUE(snapshot_id,parent,name)", "UNIQUE(parent,name)")
            ddl = ddl.replace("CREATE INDEX node_children ON nodes(parent,kind,name);", "")
        db.executescript(ddl)
        fields = [r[1] for r in db.execute("PRAGMA main.table_info(nodes)")]
        encode = dict(zip(fields, fields))
        decode = encode.copy()
        if keys:
            encode["snapshot_id"] = "1"
            decode["snapshot_id"] = "(SELECT external FROM ids WHERE k=nodes.snapshot_id)"
        if binary:
            db.create_function("raw_digest", 1, bytes.fromhex)
            encode["sha256"] = "CASE WHEN sha256 IS NOT NULL THEN raw_digest(sha256) END"
            decode["sha256"] = "CASE WHEN sha256 IS NOT NULL THEN lower(hex(sha256)) END"
        db.execute("INSERT INTO main.nodes SELECT " + ",".join(encode.values())
                   + " FROM observed_nodes ORDER BY id")
        db.commit()
    with closing(sqlite3.connect(target, uri=True)) as db:
        db.execute("ATTACH ? AS control", (source.as_uri() + "?mode=ro",))
        db.execute(VIEW.replace("main.", "control."))
        check(db.execute("PRAGMA main.integrity_check").fetchall() == [("ok",)])
        actual = db.execute("SELECT " + ",".join(decode.values()) + " FROM main.nodes ORDER BY id")
        expected = db.execute("SELECT * FROM observed_nodes ORDER BY id")
        count = 0
        for row in expected:
            check(next(actual, None) == row)
            count += 1
        check(next(actual, None) is None)
        trees = dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name"))
        check(sum(trees.values()) == target.stat().st_size)
        query = ("SELECT id FROM nodes WHERE parent=? AND kind='file' AND eligible=1 "
                 "AND name>? ORDER BY name LIMIT ?")
        for parent, in db.execute("SELECT id FROM control.nodes WHERE kind='directory'"):
            args = (parent, "", 50)
            check(db.execute(query, args).fetchall() == db.execute(
                query.replace("FROM nodes", "FROM control.nodes"), args
            ).fetchall())
        plan = db.execute("EXPLAIN QUERY PLAN " + query, (1, "", 50))
        return dict(rows=count, trees=trees, total=sum(trees.values()), seek=[r[3] for r in plan])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--count", type=int, default=100000)
    parser.add_argument("--shape", choices=["spread", "short", "long"], default="spread")
    args = parser.parse_args()
    for hashed in (False, True):
        with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as folder:
            root = Path(folder)
            work = root / "trial"
            command = [sys.executable, str(ROOT / "review/scale/fixture.py"), str(work),
                       "--count", str(args.count), "--shape", args.shape, "--cache-extensions"]
            output = subprocess.check_output(command + (["--hash"] if hashed else []), text=True)
            env = json.loads(output.splitlines()[0])
            source = work / "control/workspace.sqlite"
            results = {}
            for name, keys, binary, shared in [
                ("control", False, False, False),
                ("integer", True, False, False),
                ("raw", False, True, False),
                ("shared", False, False, True),
                ("combined", True, hashed, True),
            ]:
                if binary and not hashed:
                    continue
                results[name] = project(source, root / name, keys, binary, shared)
                check(results[name]["rows"] == args.count + (args.count + 999) // 1000 + 1)
            print(json.dumps(dict(environment=env, results=results), sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
