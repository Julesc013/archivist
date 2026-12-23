"""Workspace-only encoding. Consumers see stable IDs and canonical hex digests."""

from __future__ import annotations

import re

from .util import require

OBSERVATIONS = """
CREATE TABLE observation_keys(
    id INTEGER PRIMARY KEY,
    snapshot_id TEXT UNIQUE NOT NULL REFERENCES snapshots(id)
);
"""

NODES = """
CREATE TABLE nodes(
    id INTEGER PRIMARY KEY,
    snapshot_key INTEGER NOT NULL REFERENCES observation_keys(id),
    parent INTEGER REFERENCES nodes(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('file','directory','link','special')),
    size INTEGER NOT NULL DEFAULT 0 CHECK(size>=0),
    mtime_ns INTEGER, ctime_ns INTEGER, mode INTEGER,
    device CHECK(typeof(device) IN ('integer','text','null')),
    inode CHECK(typeof(inode) IN ('integer','text','null')),
    attributes INTEGER NOT NULL DEFAULT 0,
    eligible INTEGER NOT NULL CHECK(eligible IN (0,1)),
    extension TEXT NOT NULL DEFAULT '', class TEXT NOT NULL DEFAULT 'unknown',
    sha256 BLOB CHECK(sha256 IS NULL OR (typeof(sha256)='blob' AND length(sha256)=32)),
    inferred INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0, total_files INTEGER NOT NULL DEFAULT 0,
    total_cost INTEGER NOT NULL DEFAULT 0, text_bytes INTEGER NOT NULL DEFAULT 0,
    digest BLOB
);
"""

INDEXES = """
CREATE UNIQUE INDEX node_root ON nodes(snapshot_key) WHERE parent IS NULL;
CREATE UNIQUE INDEX node_name ON nodes(parent,name);
CREATE INDEX node_children ON nodes(parent,name) WHERE kind='directory' AND eligible=1;
CREATE INDEX node_scan ON nodes(snapshot_key);
CREATE INDEX node_folders ON nodes(snapshot_key) WHERE kind='directory' AND eligible=1;
"""

# Install this read projection from code, never from a workspace or handoff.
# Keep the exact logical column order. The separate leaf fingerprint remains binary.
HASH_VALUE = """CASE WHEN sha256 IS NULL THEN NULL
    WHEN typeof(sha256)='blob' AND length(sha256)=32 THEN lower(hex(sha256))
    ELSE '' END AS sha256"""
FIELDS = f"""n.id,k.snapshot_id,n.parent,n.name,n.kind,n.size,n.mtime_ns,n.ctime_ns,n.mode,
    CAST(n.device AS TEXT) AS device,CAST(n.inode AS TEXT) AS inode,n.attributes,n.eligible,n.extension,n.class,
    {HASH_VALUE},
    n.inferred,n.total_bytes,n.total_files,n.total_cost,n.text_bytes,n.digest"""
VIEW = (
    "CREATE TEMP VIEW observed_nodes AS SELECT "
    + FIELDS
    + " FROM main.nodes n JOIN main.observation_keys k ON k.id=n.snapshot_key"
)


def identity(value):
    """Keep machine integers compact without rounding large Windows file IDs.

    No column affinity. Oversized numbers and imported spellings remain text.
    Older TEXT columns accept the same values without a table rewrite.
    """
    if value is None or type(value) is int and -(2**63) <= value < 2**63:
        return value
    return str(value)


def bounds(db, key):
    # Separate seeks use SQLite's MIN/MAX optimization on the implicit rowid.
    # A combined aggregate must step over the entire observation.
    return db.execute(
        """SELECT (SELECT min(id) FROM nodes WHERE snapshot_key=?),
                  (SELECT max(id) FROM nodes WHERE snapshot_key=?)""",
        (key, key),
    ).fetchone()


def encode_hash(value):
    if value is None:
        return None
    require(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None,
        "SCAN_HASH_EVIDENCE",
        "Invalid observed SHA-256",
    )
    return bytes.fromhex(value)


def compact(db):
    """Replace the original node table inside the backed-up upgrade transaction."""
    require(
        db.in_transaction and db.execute("PRAGMA foreign_keys").fetchone()[0] == 0,
        "MIGRATION_STATE",
        "Node conversion requires the migration transaction",
    )
    db.execute(OBSERVATIONS)
    db.execute("INSERT INTO observation_keys(snapshot_id) SELECT id FROM snapshots ORDER BY id")
    db.execute(NODES.replace("CREATE TABLE nodes(", "CREATE TABLE new_nodes("))
    # Rebuild without renaming the original. References from members and
    # parent still name nodes after replacement. No live source access.
    require(
        not db.execute("""
        SELECT 1 FROM nodes WHERE sha256 IS NOT NULL AND
        (typeof(sha256)!='text' OR length(sha256)!=64 OR length(CAST(sha256 AS BLOB))!=64
         OR sha256 GLOB '*[^0-9a-f]*') LIMIT 1
        """).fetchone(),
        "MIGRATION_HASH",
        "Invalid recorded SHA-256 in earlier workspace",
    )
    # Populate indexes as rows arrive. Building them after the copy sorts a
    # whole index in memory with the workspace's temp_store setting. Rollback
    # restores the old table and indexes together if conversion fails.
    for name in ("node_root", "node_name", "node_children", "node_scan"):
        db.execute("DROP INDEX IF EXISTS " + name)
    for statement in INDEXES.strip().splitlines():
        db.execute(statement.replace(" ON nodes(", " ON new_nodes("))
    db.create_function("pack_sha256", 1, bytes.fromhex)
    try:
        db.execute("""
            INSERT INTO new_nodes
            SELECT n.id, k.id, n.parent,n.name,n.kind,n.size,n.mtime_ns,n.ctime_ns,n.mode,
                   n.device,n.inode,n.attributes,n.eligible,n.extension,n.class,
                   CASE WHEN n.sha256 IS NOT NULL THEN pack_sha256(n.sha256) END,
                   n.inferred,n.total_bytes,n.total_files,n.total_cost,n.text_bytes,n.digest
            FROM nodes n LEFT JOIN observation_keys k ON k.snapshot_id=n.snapshot_id
            ORDER BY n.id
        """)
    finally:
        db.create_function("pack_sha256", 1, None)
    db.execute("DROP TABLE nodes")
    db.execute("ALTER TABLE new_nodes RENAME TO nodes")
