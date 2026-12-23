"""Compare observation and membership representations on fixture.py data only.

This is an offline space experiment. It cannot acquire or open a production project.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import itertools
import json
from pathlib import Path
import random
import sqlite3
import statistics
import tempfile
import time
import zlib

from columns import Binary
from fixture import physical_owners, emit, rss
from archivist.inventory import classify, node_digest, tar_cost
from archivist.util import canonical
from archivist.node_schema import VIEW
from archivist import issue_schema

# Each fixture has a single source and one plan, with root and immediate folders first.
# Keep directory facts and aggregates, derive the file-only caches at readback.
SCHEMA = """
CREATE TABLE binding(snapshot TEXT, plan TEXT);
CREATE TABLE directories(id INTEGER PRIMARY KEY, parent, name, size, mtime_ns, ctime_ns,
    mode, device, inode, attributes, eligible, inferred, bytes, files, cost, text_bytes, digest,
    UNIQUE(parent,name));
CREATE TABLE spans(first INTEGER PRIMARY KEY, last INTEGER, package INTEGER);
CREATE INDEX by_package ON spans(package,first);
"""
ROWS = """
CREATE TABLE facts(id INTEGER PRIMARY KEY, parent, name, size, mtime_ns, ctime_ns,
    mode, device, inode, attributes, eligible, inferred, sha, UNIQUE(parent,name));
"""
BLOCKS = """
CREATE TABLE blocks(first INTEGER PRIMARY KEY, parent, count, payload BLOB, seal BLOB);
CREATE INDEX children ON blocks(parent,first);
"""
SELECT_FILES = """SELECT id,parent,name,size,mtime_ns,ctime_ns,mode,device,inode,attributes,
    eligible,inferred,sha256 FROM observed_nodes WHERE kind='file' ORDER BY id"""
DIGEST_KEYS = (
    "name",
    "kind",
    "size",
    "mtime_ns",
    "ctime_ns",
    "mode",
    "attributes",
    "eligible",
    "sha256",
    "inferred",
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def codec(name):
    if name in ("zstd", "binary", "hybrid"):
        try:
            from compression import zstd
        except ImportError:
            from backports import zstd
        return (Binary(zstd) if name in ("binary", "hybrid") else zstd), zstd.zstd_version
    return zlib, zlib.ZLIB_RUNTIME_VERSION


def ranges(source):
    start = last = owner = None
    for node, group in source.execute(
        "SELECT node_id,package_id FROM owned_members ORDER BY node_id"
    ):
        if start is not None and (node != last + 1 or owner != group):
            yield start, last, int(owner[1:])
            start = None
        if start is None:
            start = node
        owner, last = group, node
    if start is not None:
        yield start, last, int(owner[1:])


def encode(group, library):
    # Group consecutive files from one directory. Names, times, size and IDs are lossless.
    batch = list(group)
    if isinstance(library, Binary):
        return library.encode(batch)
    first, parent = batch[0][:2]
    check(all(v[:2] == (first + i, parent) for i, v in enumerate(batch)), "unexpected IDs")
    columns = list(zip(*(v[2:] for v in batch)))
    raw = json.dumps(columns, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return first, parent, len(batch), library.compress(raw, level=1), hashlib.sha256(raw).digest()


def batches(source, limit):
    for _, group in itertools.groupby(source.execute(SELECT_FILES), key=lambda r: r[1]):
        while True:
            part = list(itertools.islice(group, limit))
            if not part:
                break
            yield part


def decode(block, library):
    if isinstance(library, Binary):
        yield from library.decode(block)
        return
    first, parent, count, payload, seal = block
    raw = library.decompress(payload)
    check(hashlib.sha256(raw).digest() == seal, "damaged page")
    values = json.loads(raw)
    check(len(values) == 11 and all(len(v) == count for v in values), "page length")
    for offset, row in enumerate(zip(*values)):
        yield (first + offset, parent) + row


def build(db, source, mode, library, limit):
    db.executescript(
        SCHEMA + (ROWS if mode in ("sql", "hybrid") else "") + (BLOCKS if mode != "sql" else "")
    )
    (sid,) = source.execute("SELECT id FROM snapshots WHERE state IN ('COMPLETE','REVIEW')")
    if source.execute("SELECT count(*) FROM issues").fetchone()[0]:
        # Only this exact fixture notice can be represented with a shared descriptor.
        (notices,) = source.execute("SELECT DISTINCT severity,code,detail FROM issues")
        check(notices[:2] == ("info", "SPARSE_EXPANDED"), "unsupported notice")
        db.execute("CREATE TABLE notice(severity,code,detail)")
        db.execute("INSERT INTO notice VALUES(?,?,?)", notices)
        db.execute("CREATE TABLE affected(id INTEGER PRIMARY KEY,node INTEGER NOT NULL)")
        db.executemany(
            "INSERT INTO affected VALUES(?,?)", source.execute("SELECT id,node_id FROM issues")
        )
    (plan,) = source.execute("SELECT id FROM plans WHERE state='READY'")
    db.execute("INSERT INTO binding VALUES(?,?)", (sid[0], plan[0]))
    db.executemany(
        "INSERT INTO directories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        source.execute("""SELECT id,parent,name,size,mtime_ns,ctime_ns,mode,device,inode,
        attributes,eligible,inferred,total_bytes,total_files,total_cost,text_bytes,digest
        FROM observed_nodes WHERE kind='directory' ORDER BY id"""),
    )
    if mode == "sql":
        db.executemany(
            "INSERT INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                r[:-1] + (bytes.fromhex(r[-1]) if r[-1] else None,)
                for r in source.execute(SELECT_FILES)
            ),
        )
    else:
        for batch in batches(source, limit):
            if mode == "hybrid" and len(batch) == 1:
                row = batch[0]
                db.execute(
                    "INSERT INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    row[:-1] + (bytes.fromhex(row[-1]) if row[-1] else None,),
                )
            else:
                db.execute("INSERT INTO blocks VALUES(?,?,?,?,?)", encode(batch, library))
    db.executemany("INSERT INTO spans VALUES(?,?,?)", ranges(source))
    db.commit()


def replay_files(db, mode, library):
    if mode == "hybrid":
        yield from heapq.merge(
            replay_files(db, "sql", library), replay_files(db, "binary", library)
        )
    elif mode == "sql":
        for row in db.execute("SELECT * FROM facts ORDER BY id"):
            yield row[:-1] + (row[-1].hex() if row[-1] else None,)
    else:
        for block in db.execute("SELECT * FROM blocks ORDER BY first"):
            yield from decode(block, library)


def observations(db, mode, library, sid):
    for row in db.execute("SELECT * FROM directories ORDER BY id"):
        ident, parent, name, size, mtime, ctime, access, dev, ino, attr, ok, inferred, *totals = row
        yield (
            ident,
            sid,
            parent,
            name,
            "directory",
            size,
            mtime,
            ctime,
            access,
            dev,
            ino,
            attr,
            ok,
            *classify(name),
            None,
            inferred,
            *totals,
        )
    previous = None
    for row in replay_files(db, mode, library):
        ident, parent, name, size, mtime, ctime, access, dev, ino, attr, ok, inferred, sha = row
        if previous != parent:
            directory = db.execute(
                "SELECT parent,name FROM directories WHERE id=?", (parent,)
            ).fetchone()
            check(directory[0] == 1, "experiment only supports files one directory below root")
            path_bytes = len(directory[1].encode("utf-8")) + 1
            previous = parent
        ext, group = classify(name)
        leaf = (name, "file", size, mtime, ctime, access, attr, ok, sha, inferred)
        digest = hashlib.sha256(canonical(dict(zip(DIGEST_KEYS, leaf)))).digest()
        yield (
            ident,
            sid,
            parent,
            name,
            "file",
            size,
            mtime,
            ctime,
            access,
            dev,
            ino,
            attr,
            ok,
            ext,
            group,
            sha,
            inferred,
            size,
            1,
            tar_cost(size, path_bytes + len(name.encode("utf-8")) + 80),
            size if group == "text" else 0,
            digest,
        )


def logical_observations(source, sid):
    """Compare the reopened logical records and verify physical cache choices."""
    saved = source.execute("SELECT provenance FROM snapshots WHERE id=?", (sid,)).fetchone()
    options = json.loads(saved[0])
    fingerprints = options.get("cache_fingerprints", True)
    extensions = options.get("cache_extensions", True)
    rows = source.cursor()
    rows.row_factory = sqlite3.Row
    for row in rows.execute("SELECT * FROM observed_nodes ORDER BY id"):
        expected = dict(row)
        if row["kind"] == "file":
            check((row["digest"] is not None) == fingerprints, "unexpected leaf digest storage")
        if not extensions:
            check(row["extension"] == "", "unexpected stored extension")
            expected["extension"] = classify(row["name"])[0]
        expected["digest"] = node_digest(row)
        yield tuple(expected.values())


def verify(db, source, mode, library):
    sid, plan = db.execute("SELECT * FROM binding").fetchone()
    count = 0
    for actual, expected in itertools.zip_longest(
        observations(db, mode, library, sid), logical_observations(source, sid)
    ):
        check(actual == expected, "observation differs at row %d" % (count + 1))
        count += 1

    def expanded():
        cursor = 1
        for first, last, group in db.execute("SELECT * FROM spans ORDER BY first"):
            check(first == cursor and first <= last, "membership overlap or gap")
            for i in range(first, last + 1):
                yield plan, i, "P%06d" % group
            cursor = last + 1
        check(cursor == count + 1, "unexpected membership count")

    for actual, expected in itertools.zip_longest(
        expanded(), source.execute("SELECT * FROM owned_members ORDER BY node_id")
    ):
        check(actual == expected, "membership differs")
    if source.execute("SELECT count(*) FROM issues").fetchone()[0]:
        notice = db.execute("SELECT * FROM notice").fetchone()
        items = db.execute("SELECT * FROM affected ORDER BY id")
        # Parent/name reconstruction is separately checked against every node above.
        for saved, original in itertools.zip_longest(
            items,
            source.execute(
                "SELECT i.*,d.name||'/'||f.name FROM issues i JOIN nodes f ON f.id=i.node_id "
                "JOIN nodes d ON d.id=f.parent ORDER BY i.id"
            ),
        ):
            check(
                saved is not None
                and original is not None
                and (saved[0], sid, saved[1], original[-1], *notice) == original[:-1],
                "notice changed",
            )
    return count


def probes(db, source, mode, library, *, name_only=False):
    lo, hi = source.execute("SELECT min(id),max(id) FROM nodes WHERE kind='file'").fetchone()
    rng = random.Random(367)
    samples = []
    for _ in range(250):
        i = rng.randint(lo, hi)
        start = time.perf_counter_ns()
        ordinary = (
            db.execute("SELECT name FROM facts WHERE id=?", (i,)).fetchone()
            if mode in ("sql", "hybrid")
            else None
        )
        if ordinary:
            name = ordinary[0]
        else:
            check(mode != "sql", "missing indexed file")
            page = db.execute(
                "SELECT * FROM blocks WHERE first<=? ORDER BY first DESC LIMIT 1", (i,)
            ).fetchone()
            name = (
                library.name(page, i)
                if name_only
                else next(v[2] for v in decode(page, library) if v[0] == i)
            )
        samples.append(time.perf_counter_ns() - start)
        check(
            name == source.execute("SELECT name FROM nodes WHERE id=?", (i,)).fetchone()[0],
            "id lookup",
        )
    return {"median_us": statistics.median(samples) / 1000, "p95_us": sorted(samples)[237] / 1000}


def trial(base, mode, limit):
    source = sqlite3.connect((base / "control/workspace.sqlite").as_uri() + "?mode=ro", uri=True)
    physical_owners(source)
    source.execute(VIEW)
    if source.execute("PRAGMA user_version").fetchone()[0] >= 10:
        source.execute(issue_schema.VIEW)
    library, version = codec(mode)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        path = Path(tmp) / "test.sqlite"
        db = sqlite3.connect(path)
        try:
            start, cpu = time.perf_counter(), time.process_time()
            build(db, source, mode, library, limit)
            wall, cost = time.perf_counter() - start, time.process_time() - cpu
            db.close()
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            start = time.perf_counter()
            n = verify(db, source, mode, library)
            verification = time.perf_counter() - start
            emit(
                phase="layout",
                mode=mode,
                version=version if mode != "sql" else sqlite3.sqlite_version,
                page_rows=limit if mode != "sql" else None,
                entries=n,
                db_bytes=path.stat().st_size,
                node_lookup=probes(db, source, mode, library),
                **(
                    {"name_only_lookup": probes(db, source, mode, library, name_only=True)}
                    if isinstance(library, Binary)
                    else {}
                ),
                span_count=db.execute("SELECT COUNT(*) FROM spans").fetchone()[0],
                verified_all_rows=True,
                convert_s=wall,
                convert_cpu_s=cost,
                check_s=verification,
                bytes=dict(db.execute("SELECT name,sum(pgsize) FROM dbstat GROUP BY name")),
                memory=rss(),
            )
        finally:
            db.close()
            source.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("mode", choices=("sql", "zlib", "zstd", "binary", "hybrid"))
    parser.add_argument("--page-rows", type=int, default=512)
    args = parser.parse_args()
    if not 1 <= args.page_rows <= 4096:
        parser.error("page-rows must be 1..4096")
    trial(args.fixture.resolve(), args.mode, args.page_rows)
