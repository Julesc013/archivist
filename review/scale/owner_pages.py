"""Offline owner-index space controls. Only create and read our generated fixture."""

from contextlib import closing
from itertools import groupby, islice
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

from fixture import physical_owners, ROOT, emit

PAGE = 512


def require(ok):
    if not ok:
        raise ValueError("Generated membership or reverse lookup disagrees")


def groups(owners, first):
    for owner, same in groupby(owners):
        count = sum(1 for _ in same)
        yield first, count, owner
        first += count


def pages(owners):
    stream = iter(owners)
    first = 1
    while True:
        part = bytes(islice(stream, PAGE))
        if not part:
            break
        yield first, part
        first += len(part)


def encode(db, owners, layout, labels):
    db.executescript("""
        PRAGMA page_size=4096;
        CREATE TABLE label(id INTEGER PRIMARY KEY, name TEXT UNIQUE);
        CREATE TABLE span(first INTEGER PRIMARY KEY, n INTEGER, owner INTEGER);
        CREATE INDEX back ON span(owner,first);
    """)
    db.executemany("INSERT INTO label VALUES(?,?)", enumerate(labels))
    if layout == "rows":
        db.executemany("INSERT INTO span VALUES(?,1,?)", enumerate(owners, 1))
    elif layout == "runs":
        db.executemany("INSERT INTO span VALUES(?,?,?)", groups(owners, 1))
    else:
        db.executescript("""
            CREATE TABLE dense(first INTEGER PRIMARY KEY, body BLOB);
            CREATE TABLE hits(owner INTEGER, first INTEGER, PRIMARY KEY(owner,first)) WITHOUT ROWID;
        """)
        for first, body in pages(owners):
            runs = list(groups(body, first))
            # Trial heuristic only. Include a reverse entry per distinct package.
            distinct = sorted(set(body))
            if 22 * len(runs) <= len(body) + 12 * len(distinct):
                db.executemany("INSERT INTO span VALUES(?,?,?)", runs)
            else:
                db.execute("INSERT INTO dense VALUES(?,?)", (first, body))
                db.executemany(
                    "INSERT INTO hits VALUES(?,?)", ((owner, first) for owner in distinct)
                )
    db.commit()


def replay(db, layout, selected=None):
    sql = "SELECT first,n,owner,NULL FROM span"
    if selected is not None:
        sql += " WHERE owner=:owner"
    if layout == "hybrid":
        sql += " UNION ALL SELECT first,NULL,NULL,body FROM dense"
        if selected is not None:
            sql += " JOIN hits USING(first) WHERE hits.owner=:owner"
    for first, count, owner, body in db.execute(sql + " ORDER BY 1", {"owner": selected}):
        if body is None:
            for node in range(first, first + count):
                yield node, owner
        else:
            for node, entry in enumerate(body, first):
                if selected is None or selected == entry:
                    yield node, entry


def trial(folder, owners, labels, case, layout):
    path = folder / f"{case}-{layout}.db"
    with closing(sqlite3.connect(path)) as db:
        encode(db, owners, layout, labels)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        require([s for (s,) in db.execute("SELECT name FROM label ORDER BY id")] == labels)
        require(list(replay(db, layout)) == list(enumerate(owners, 1)))
        by_owner = [[] for _ in labels]
        for node, owner in enumerate(owners, 1):
            by_owner[owner].append((node, owner))
        for owner, expected in enumerate(by_owner):
            require(list(replay(db, layout, owner)) == expected)
        emit(
            case=case,
            layout=layout,
            assignments=len(owners),
            spans=db.execute("SELECT COUNT(*) FROM span").fetchone()[0],
            dense=db.execute("SELECT COUNT(*) FROM dense").fetchone()[0]
            if layout == "hybrid"
            else 0,
            database_bytes=path.stat().st_size,
        )


def main():
    with tempfile.TemporaryDirectory(dir=ROOT.parent) as tmp:
        folder = Path(tmp).resolve()
        work = folder / "trial"
        out = subprocess.check_output(
            [
                sys.executable,
                str(Path(__file__).with_name("fixture.py")),
                str(work),
                "--count",
                "100000",
                "--fanout",
                "1000",
                "--shape",
                "spread",
                "--cache-extensions",
            ],
            text=True,
            timeout=600,
        )
        records = {r["phase"]: r for r in map(json.loads, out.splitlines())}
        trees = records["btree"]["bytes"]
        emit(
            environment=records["environment"],
            membership_bytes=trees["members"] + trees["package_members"],
            workspace_bytes=records["plan"]["footprint"]["logical_bytes"],
        )
        with closing(
            sqlite3.connect((work / "control/workspace.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as db:
            physical_owners(db)
            labels = [name for (name,) in db.execute("SELECT id FROM packages ORDER BY id")]
            data = [
                name
                for (name,) in db.execute("SELECT id FROM packages WHERE kind='data' ORDER BY id")
            ]
            require(labels[:100] == data)
            code = {name: i for i, name in enumerate(labels)}
            original = bytearray()
            for node, package in db.execute(
                "SELECT node_id,package_id FROM owned_members ORDER BY node_id"
            ):
                require(node == len(original) + 1)
                original.append(code[package])
            require(len(original) == 100101 and len(labels) == 101)
            directories = {i for (i,) in db.execute("SELECT id FROM nodes WHERE kind='directory'")}
            require(len(directories) == 101)
            require(
                all(
                    (node in directories) == (owner == 100)
                    for node, owner in enumerate(original, 1)
                )
            )
        # Stress transformations redistribute only files. No edited plan is authorised.
        for case in ("actual", "one_move", "every_100", "alternating", "rotating"):
            owners = original.copy()
            for i, owner in enumerate(original):
                if i + 1 in directories:
                    continue
                if (case == "one_move" and i == 50000) or (case == "every_100" and i % 100 == 0):
                    owners[i] = (owner + 1) % 100
                elif case == "alternating":
                    owners[i] = i % 2
                elif case == "rotating":
                    owners[i] = i % 100
            if case == "one_move":
                require(sum(a != b for a, b in zip(owners, original)) == 1)
            for layout in ("rows", "runs", "hybrid"):
                trial(folder, owners, labels, case, layout)


if __name__ == "__main__":
    main()
