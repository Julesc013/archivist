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


class _Writer:
    """A prefix gets one local ID, independent of package and insertion order."""

    def __init__(self, ident, width):
        self.ident = ident
        self.width = width
        self.branches = 0

    def add(self, db, name, position, size, modified, checksum):
        parent = start = 0
        # Full pieces are branches. A shorter piece (possibly empty) terminates
        # a name. Thus a directory can sort immediately before its descendants.
        while len(name) - start >= self.width:
            piece = name[start : start + self.width]
            key = self.ident, parent, piece
            found = db.execute(
                "SELECT child FROM archive_member_parts WHERE index_id=? AND parent=? AND piece=?",
                key,
            ).fetchone()
            if found is None:
                self.branches += 1
                db.execute(
                    "INSERT INTO archive_member_parts(index_id,parent,piece,child) VALUES(?,?,?,?)",
                    (*key, self.branches),
                )
                parent = self.branches
            else:
                parent = found[0]
            start += self.width
        db.execute(
            "INSERT INTO archive_member_parts(index_id,parent,piece,position,size,mtime_ns,sha256)"
            " VALUES(?,?,?,?,?,?,?)",
            (self.ident, parent, name[start:], position, size, modified, checksum),
        )


def begin(db, catalogue_id):
    """Called inside the adoption transaction after inserting package zero."""
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_indexes (
           id INTEGER PRIMARY KEY, catalogue_id TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
           first_position INTEGER NOT NULL DEFAULT 0 CHECK(first_position=0),
           part_chars INTEGER,
           FOREIGN KEY(catalogue_id,first_position)
           REFERENCES archive_catalogue_packages(catalogue_id,position) ON DELETE CASCADE)"""
    )
    columns = {row[1] for row in db.execute("PRAGMA table_info(archive_member_indexes)")}
    if "revision" not in columns:
        db.execute(
            "ALTER TABLE archive_member_indexes ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
        )
        db.execute("ALTER TABLE archive_member_names ADD COLUMN mtime_ns INTEGER")
        db.execute("ALTER TABLE archive_member_names ADD COLUMN sha256 BLOB")
    if "part_chars" not in columns:
        db.execute("ALTER TABLE archive_member_indexes ADD COLUMN part_chars INTEGER")
    db.execute(
        """CREATE TABLE IF NOT EXISTS archive_member_parts (
           index_id INTEGER NOT NULL REFERENCES archive_member_indexes(id) ON DELETE CASCADE,
           parent INTEGER NOT NULL, piece TEXT NOT NULL, child INTEGER,
           position INTEGER, size INTEGER, mtime_ns INTEGER, sha256 BLOB,
           CHECK((child IS NULL) != (position IS NULL)),
           PRIMARY KEY(index_id,parent,piece)) WITHOUT ROWID"""
    )
    # Aim below a quarter page per index key. Allow four bytes per character
    # and room for the digest, integers and record header. This sets grouping,
    # never a path limit. Persist it so a later page-size change is harmless.
    page = db.execute("PRAGMA page_size").fetchone()[0]
    width = max(1, (page // 4 - 96) // 4)
    ident = db.execute(
        "INSERT INTO archive_member_indexes(catalogue_id,revision,part_chars) VALUES(?,3,?)",
        (catalogue_id, width),
    ).lastrowid
    return _Writer(ident, width)


def append(db, writer, position, root, record, progress):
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
            writer.add(
                db,
                row["name"],
                position,
                size,
                row["mtime_ns"],
                bytes.fromhex(row["sha256"]) if size is not None else None,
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
            "SELECT * FROM archive_member_indexes WHERE catalogue_id=? AND revision IN (2,3)",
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


def _rows(db, index, lower, after, progress):
    if index["revision"] == 2:
        comparison = ">" if after else ">="
        yield from db.execute(
            "SELECT name,position,size,mtime_ns,sha256 FROM archive_member_names "
            f"WHERE index_id=? AND name{comparison}? ORDER BY name",
            (index["id"], lower),
        )
        return

    width = index["part_chars"]
    require(
        type(width) is int and width > 0,
        "CATALOGUE_REFRESH_REQUIRED",
        "Invalid offline name index",
    )
    # Iterative ordered descent. Keep a single live cursor, even on the longest
    # names. A matching branch continues the initial seek at the next piece.
    path = []
    parent = 0
    start = lower[:width]
    comparison = ">="
    while True:
        cursor = db.execute(
            "SELECT piece,child,position,size,mtime_ns,sha256 FROM archive_member_parts "
            f"WHERE index_id=? AND parent=? AND piece{comparison}? ORDER BY piece",
            (index["id"], parent, start),
        )
        for piece, child, position, size, modified, checksum in cursor:
            if child is None:
                name = "".join(part for _, part in path) + piece if path else piece
                if name != after:
                    yield name, position, size, modified, checksum
                continue
            progress.check()
            require(
                len(piece) == width and type(child) is int and child > parent,
                "CATALOGUE_REFRESH_REQUIRED",
                "Invalid offline name branch",
            )
            path.append((parent, piece))
            parent = child
            offset = len(path) * width
            start = lower[offset : offset + width] if piece == start else ""
            comparison = ">="
            break
        else:
            if not path:
                return
            parent, start = path.pop()
            comparison = ">"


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
    cursor = _rows(store.db, index, after or prefix, after, progress)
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
