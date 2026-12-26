"""Optional AP2/12 lookup cache for verified external manifest names.

Only explicit members are indexed. Removing a package generation drops its
cache through the first package's foreign key, including in earlier readers.
The package records and independent recovery kit remain authoritative.
"""

from __future__ import annotations

from . import recovery
from .util import DigestReader, require


def begin(db, catalogue_id):
    """Called inside the adoption transaction after inserting package zero."""
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_indexes (
           id INTEGER PRIMARY KEY, catalogue_id TEXT NOT NULL UNIQUE,
           first_position INTEGER NOT NULL DEFAULT 0 CHECK(first_position=0),
           FOREIGN KEY(catalogue_id,first_position)
           REFERENCES archive_catalogue_packages(catalogue_id,position) ON DELETE CASCADE)"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_names (
           index_id INTEGER NOT NULL REFERENCES archive_member_indexes(id) ON DELETE CASCADE,
           name TEXT NOT NULL, position INTEGER NOT NULL, size INTEGER,
           PRIMARY KEY(index_id,name)) WITHOUT ROWID"""
    )
    return db.execute(
        "INSERT INTO archive_member_indexes(catalogue_id) VALUES(?)", (catalogue_id,)
    ).lastrowid


def append(db, index_id, position, root, record, progress):
    """Bind the exact compressed bytes used for lookup to their verified seal."""
    obj = next(item for item in record["objects"] if item["role"] == "manifest")
    path = recovery.located(root, obj["path"])
    count = logical = 0
    with path.open("rb") as stream:
        source = DigestReader(stream, obj["bytes"], progress, "CATALOGUE_CHANGED")
        for row in recovery.manifest_rows(source):
            progress.check()
            # NULL distinguishes a directory from an empty file.
            size = row["size"] if row["kind"] == "file" else None
            db.execute(
                "INSERT INTO archive_member_names(index_id,name,position,size) VALUES(?,?,?,?)",
                (index_id, row["name"], position, size),
            )
            count += 1
            logical += row["size"]
        require(
            source.remaining == 0
            and not stream.read(1)
            and source.checksum.hexdigest() == obj["sha256"]
            and count == record["members"]
            and logical == record["logical_bytes"],
            "CATALOGUE_CHANGED",
            "Manifest changed while indexing its members",
        )
    return count


def lookup(store, catalogue_id):
    if store.one(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_member_indexes'"
    ):
        return store.one(
            "SELECT id FROM archive_member_indexes WHERE catalogue_id=?", (catalogue_id,)
        )
    return None


def page(store, catalogue_id, prefix, after, limit):
    """Seek the binary prefix and return at most one page plus a lookahead."""
    require(
        isinstance(prefix, str)
        and isinstance(after, str)
        and "\0" not in prefix + after
        and (not after or after.startswith(prefix)),
        "CATALOGUE_QUERY",
        "Use a literal path prefix and the last returned name from that prefix",
    )
    index = lookup(store, catalogue_id)
    require(
        index is not None,
        "CATALOGUE_NAMES_UNAVAILABLE",
        "Reverify this archive with offline filename indexing enabled",
    )
    # A binary name prefix occupies a contiguous range. Stop at the first
    # mismatch, even if the requested prefix has no representable successor.
    comparison = ">" if after else ">="
    cursor = store.db.execute(
        "SELECT name,position,size FROM archive_member_names "
        f"WHERE index_id=? AND name{comparison}? ORDER BY name LIMIT ?",
        (index["id"], after or prefix, limit + 1),
    )
    rows = []
    for name, position, size in cursor:
        if not name.startswith(prefix):
            break
        if len(rows) == limit:
            return rows, rows[-1][0]
        rows.append((name, position, size))
    return rows, None
