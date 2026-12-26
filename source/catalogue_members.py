"""Optional AP2/12 lookup cache for verified external manifest names.

Only explicit members are indexed. Removing a package generation drops its
cache through the first package's foreign key, including in earlier readers.
The package records and independent recovery kit remain authoritative.
"""

from __future__ import annotations

from datetime import date, timedelta
import re
from time import monotonic

from . import recovery, resources
from .util import DigestReader, Problem, bytes_value, require

EPOCH = date(1970, 1, 1)
DAY_NS = 86_400_000_000_000
# Yield a continuation during sparse searches, well inside the desktop read timeout.
SEARCH_SECONDS = 0.25
FILTERS = ("query", "kind", "min_bytes", "max_bytes", "since", "before", "sha256")


def _supports_filters(db):
    return any(
        row[1] == "revision" for row in db.execute("PRAGMA table_info(archive_member_indexes)")
    )


def begin(db, catalogue_id):
    """Called inside the adoption transaction after inserting package zero."""
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_indexes (
           id INTEGER PRIMARY KEY, catalogue_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
           first_position INTEGER NOT NULL DEFAULT 0 CHECK(first_position=0),
           FOREIGN KEY(catalogue_id,first_position)
           REFERENCES archive_catalogue_packages(catalogue_id,position) ON DELETE CASCADE)"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_names (
           index_id INTEGER NOT NULL REFERENCES archive_member_indexes(id) ON DELETE CASCADE,
           name TEXT NOT NULL, position INTEGER NOT NULL, size INTEGER,
           mtime_ns INTEGER NOT NULL, sha256 BLOB,
           PRIMARY KEY(index_id,name)) WITHOUT ROWID"""
    )
    # The first alpha cache kept names and sizes only. An older record
    # cannot supply timestamps or digests until its media are checked again.
    if not _supports_filters(db):
        db.execute(
            "ALTER TABLE archive_member_indexes ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
        )
        db.execute("ALTER TABLE archive_member_names ADD COLUMN mtime_ns INTEGER")
        db.execute("ALTER TABLE archive_member_names ADD COLUMN sha256 BLOB")
    return db.execute(
        "INSERT INTO archive_member_indexes(catalogue_id,revision) VALUES(?,2)", (catalogue_id,)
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
                "INSERT INTO archive_member_names(index_id,name,position,size,mtime_ns,sha256)"
                " VALUES(?,?,?,?,?,?)",
                (
                    index_id,
                    row["name"],
                    position,
                    size,
                    row["mtime_ns"],
                    bytes.fromhex(row["sha256"]) if size is not None else None,
                ),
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
    if _supports_filters(store.db):
        return store.one(
            "SELECT id FROM archive_member_indexes WHERE catalogue_id=? AND revision=2",
            (catalogue_id,),
        )
    return None


def _day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return (date.fromisoformat(value) - EPOCH).days * DAY_NS
        except ValueError:
            pass
    raise Problem("CATALOGUE_DATE", "Use a valid UTC calendar date in YYYY-MM-DD form")


def _predicate(filters):
    require(
        isinstance(filters, dict) and not filters.keys() - set(FILTERS),
        "CATALOGUE_QUERY",
        "Unknown offline search filter",
    )
    kind = filters.get("kind")
    query = filters.get("query", "")
    require(
        isinstance(query, str) and kind in (None, "file", "directory"),
        "CATALOGUE_QUERY",
        "Use a text query and choose files or directories",
    )
    needle = query.casefold()
    low = bytes_value(filters.get("min_bytes", 0))
    high = bytes_value(filters.get("max_bytes", recovery.MAX_BYTES))
    since = _day(filters["since"]) if "since" in filters else -(2**63)
    before = _day(filters["before"]) if "before" in filters else 2**63
    require(low <= high and since < before, "CATALOGUE_RANGE", "Invalid size or date interval")
    sha = filters.get("sha256")
    if sha is not None:
        require(
            isinstance(sha, str) and re.fullmatch("[0-9a-fA-F]{64}", sha),
            "CATALOGUE_HASH",
            "Use a full hexadecimal SHA-256",
        )
        sha = bytes.fromhex(sha)

    def matches(name, size, modified, checksum):
        return (
            (kind is None or (kind == "file") == (size is not None))
            and low <= (size or 0) <= high
            and since <= modified < before
            and (sha is None or sha == checksum)
            and (not needle or needle in name.casefold())
        )

    return matches


def page(store, catalogue_id, prefix, after, limit, filters, progress):
    """Seek once, yield at the row, memory or latency budget, and resume exactly."""
    require(
        isinstance(prefix, str)
        and isinstance(after, str)
        and "\0" not in prefix + after
        and (not after or after.startswith(prefix)),
        "CATALOGUE_QUERY",
        "Use a literal path prefix and the last cursor returned for that prefix",
    )
    matches = _predicate(filters)
    index = lookup(store, catalogue_id)
    require(
        index is not None,
        "CATALOGUE_NAMES_UNAVAILABLE",
        "Reverify this archive with offline filename indexing enabled",
    )
    comparison = ">" if after else ">="
    cursor = store.db.execute(
        "SELECT name,position,size,mtime_ns,sha256 FROM archive_member_names "
        f"WHERE index_id=? AND name{comparison}? ORDER BY name",
        (index["id"], after or prefix),
    )
    rows = []
    examined = 0
    remaining = resources.window().queue
    deadline = monotonic() + SEARCH_SECONDS
    for name, position, size, modified, checksum in cursor:
        # Prefixes form a contiguous range in binary order. Never walk unrelated names.
        if not name.startswith(prefix):
            break
        if examined and (len(rows) == limit or remaining <= 0 or monotonic() >= deadline):
            return rows, after, examined
        progress.check()
        examined += 1
        after = name
        if matches(name, size, modified, checksum):
            remaining -= 4 * len(name) + 512
            rows.append(
                (
                    position,
                    {
                        "name": name,
                        "kind": "directory" if size is None else "file",
                        "size": size or 0,
                        "modified_utc": (EPOCH + timedelta(days=modified // DAY_NS)).isoformat(),
                        "mtime_ns": str(modified),
                        "sha256": checksum.hex() if checksum is not None else None,
                    },
                )
            )
    return rows, None, examined
