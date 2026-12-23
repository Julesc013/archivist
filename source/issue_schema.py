"""Lossless workspace encoding for repeated scan diagnostics."""

from __future__ import annotations

from itertools import zip_longest

from .util import require

SCHEMA = """
CREATE TABLE issue_groups(
    id INTEGER PRIMARY KEY,
    snapshot_key INTEGER NOT NULL REFERENCES observation_keys(id),
    severity TEXT NOT NULL,
    code TEXT NOT NULL,
    detail TEXT NOT NULL,
    prefix TEXT NOT NULL,
    UNIQUE(snapshot_key,severity,code,detail,prefix)
);
CREATE TABLE issue_records(
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES issue_groups(id),
    node_id INTEGER,
    literal TEXT,
    CHECK(literal IS NOT NULL OR node_id IS NOT NULL)
);
CREATE INDEX issue_group ON issue_records(group_id);
"""

# Keep the lookup inside COALESCE. Counts and severity summaries need no
# node reads. Literal errors (including rejected input rows) need none either.
ROWS = """
SELECT r.id,k.snapshot_id,r.node_id,
       coalesce(r.literal,g.prefix || (SELECT n.name FROM main.nodes n
                WHERE n.id=r.node_id AND n.snapshot_key=g.snapshot_key)) AS path,
       g.severity,g.code,g.detail
FROM main.issue_records r JOIN main.issue_groups g ON g.id=r.group_id
JOIN main.observation_keys k ON k.id=g.snapshot_key
"""
VIEW = "CREATE TEMP VIEW issues AS " + ROWS


def append(db, snapshot, node, path, severity, code, detail, row_id=None):
    """Only elide a leaf that the same observation can reproduce exactly."""
    folder, slash, leaf = path.rpartition("/") if node is not None else ("", "", "")
    key = snapshot, severity, code, detail, folder + slash
    # The common case reuses a group in a single statement. Resolve it
    # inside SQLite so no Python ID cache can survive a transaction rollback.
    insert = """INSERT INTO issue_records(id,group_id,node_id,literal)
                SELECT ?,g.id,?,CASE WHEN n.name=? THEN NULL ELSE ? END
                FROM issue_groups g LEFT JOIN nodes n ON n.id=? AND n.snapshot_key=g.snapshot_key
                WHERE g.snapshot_key=(SELECT id FROM observation_keys WHERE snapshot_id=?)
                  AND g.severity=? AND g.code=? AND g.detail=? AND g.prefix=?"""
    args = (row_id, node, leaf, path, node, *key)
    if not db.execute(insert, args).rowcount:
        db.execute(
            """INSERT INTO issue_groups(snapshot_key,severity,code,detail,prefix)
               VALUES((SELECT id FROM observation_keys WHERE snapshot_id=?),?,?,?,?)""",
            key,
        )
        require(
            db.execute(insert, args).rowcount == 1, "ISSUE_REFERENCE", "Cannot record diagnostic"
        )


def check(db):
    require(
        not db.execute(
            """SELECT 1 FROM issue_records r JOIN issue_groups g ON g.id=r.group_id
               LEFT JOIN nodes n ON n.id=r.node_id AND n.snapshot_key=g.snapshot_key
               WHERE r.literal IS NULL AND n.id IS NULL LIMIT 1"""
        ).fetchone(),
        "ISSUE_REFERENCE",
        "A diagnostic refers to a missing name in its inventory",
    )


def compact(db, statements):
    """Stream the original in ID order and compare every projected field before dropping it."""
    require(db.in_transaction, "MIGRATION_ISSUES", "Diagnostic conversion requires a transaction")
    for statement in statements(SCHEMA):
        db.execute(statement)
    for ident, snapshot, node, path, severity, code, detail in db.execute(
        "SELECT id,snapshot_id,node_id,path,severity,code,detail FROM issues ORDER BY id"
    ):
        append(db, snapshot, node, path, severity, code, detail, ident)
    original = db.execute("SELECT * FROM issues ORDER BY id")
    restored = db.execute(ROWS + " ORDER BY r.id")
    require(
        all(
            a is not None and b is not None and tuple(a) == tuple(b)
            for a, b in zip_longest(original, restored)
        ),
        "MIGRATION_ISSUES",
        "A diagnostic changed during conversion",
    )
    db.execute("DROP TABLE issues")
