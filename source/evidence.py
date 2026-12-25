"""Portable, data-only evidence transfers and explicit one-way V12/V13 migration."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager, suppress
import gzip
from itertools import islice
import hashlib
import io
import json
import math
import os
import sqlite3
import stat
import zipfile
import zlib
from pathlib import Path
from . import (
    issue_schema,
    owner_schema,
    quantities,
    recovery,
    resources,
    source_media,
    write_access,
)
from .workspace_budget import pending_write
from .compat import configure_sqlite, require_runtime
from .inventory import InventoryBuilder, classify, node_digest
from .recovery import publish_new
from .planning import Planner, Policy
from .schema import SCHEMA_VERSION, database_bytes
from .util import (
    APP_ID,
    DigestReader,
    regular_identity,
    Problem,
    canonical,
    disjoint,
    fsync_dir,
    hash_file,
    json_read,
    no_links,
    now,
    parse_json,
    rel_parts,
    require,
    sizes,
    uid,
    within,
)

MAX_DATABASE = resources.SQLITE_PAGES * resources.SQLITE_PAGE_SIZE
AUTO_RAM_IMAGE_BYTES = resources.ADDRESSABLE

# Both legacy spellings stop at 10. Wide totals require AP2/11.
# The database application ID and independent recovery contracts stay fixed.
PROJECT_FORMAT = f"AP2/{SCHEMA_VERSION}"
PROJECT_SCHEMAS = {
    **{f"AP20Workspace/{i}": i for i in range(1, 11)},
    "AP2Workspace/10": 10,
    **{f"AP2/{i}": i for i in range(10, SCHEMA_VERSION + 1)},
}


def readonly(path):
    require_runtime()
    path = no_links(Path(path))
    for ending in ("-wal", "-journal"):
        journal = Path(str(path) + ending)
        require(
            not (journal.exists() and journal.stat().st_size),
            "LIVE_DATABASE",
            "Stop the old writer before importing evidence with a live journal",
            path=str(path),
        )
    # The live-journal refusal above is mandatory before immutable mode: it
    # reads only the checked database file and cannot create source WAL/shm.
    db = write_access.connect_immutable(path)
    try:
        db.row_factory = sqlite3.Row
        configure_sqlite(db, read_only=True)
        check_schema(db)
    except BaseException:
        db.close()
        raise
    return db


def check_schema(db):
    require(
        not db.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('view','trigger') OR UPPER(sql) LIKE 'CREATE VIRTUAL%'"
        ).fetchone(),
        "SQL_SCHEMA",
        "Executable/virtual schema objects are not accepted",
    )


def check_database(db):
    require(
        db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
        and 1 <= db.execute("PRAGMA user_version").fetchone()[0] <= SCHEMA_VERSION,
        "EVIDENCE_VERSION",
        "Unsupported Archivist workspace database",
    )
    require(
        db.execute("PRAGMA quick_check").fetchone()[0] == "ok",
        "SQL_INTEGRITY",
        "SQLite integrity check failed",
    )
    require(
        db.execute("PRAGMA foreign_key_check").fetchone() is None,
        "SQL_REFERENCES",
        "Broken evidence references",
    )
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version >= 10:
        issue_schema.check(db)
        quantities.check(db, version)
    compact = version >= 6
    owned = "members"
    if version >= 9:
        owner_schema.register(db)
        owner_schema.check_spans(db)
        owned = "(" + owner_schema.OWNED + ")"
    elif version == 8:
        owner_schema.check_spans(db, legacy=True)
        owned = "(" + owner_schema.OWNED_V8 + ")"
    elif version == 7:
        owned = "(" + owner_schema.SINGLETONS + ")"
    key = "snapshot_key" if compact else "snapshot_id"
    if compact:
        require(
            not db.execute(
                "SELECT 1 FROM nodes WHERE sha256 IS NOT NULL AND "
                "(typeof(sha256)!='blob' OR length(sha256)!=32) LIMIT 1"
            ).fetchone(),
            "SCAN_HASH_EVIDENCE",
            "Invalid stored SHA-256",
        )
    require(
        not db.execute(
            f"SELECT n.id FROM nodes n JOIN nodes p ON p.id=n.parent WHERE n.{key}!=p.{key} OR n.id<=p.id OR p.kind!='directory' LIMIT 1"
        ).fetchone(),
        "PARENT_GRAPH",
        "Invalid inventory ancestry",
    )
    require(
        not db.execute(
            f"SELECT m.node_id FROM {owned} m JOIN nodes n ON n.id=m.node_id JOIN packages p ON p.plan_id=m.plan_id AND p.id=m.package_id "
            + (
                "LEFT JOIN observation_keys k ON k.id=n.snapshot_key WHERE k.snapshot_id IS NOT p.snapshot_id"
                if compact
                else "WHERE n.snapshot_id!=p.snapshot_id"
            )
            + " OR n.eligible!=1 LIMIT 1"
        ).fetchone(),
        "MEMBERSHIP",
        "Invalid package member references",
    )

    if db.execute("PRAGMA user_version").fetchone()[0] >= 5:
        require(
            not db.execute(f"""SELECT 1 FROM shared_packages s
                JOIN packages p ON p.plan_id=s.plan_id AND p.id=s.package_id
                JOIN packages o ON o.plan_id=s.owner_id AND o.id=s.package_id
                WHERE o.snapshot_id<>p.snapshot_id OR o.logical_id<>p.logical_id OR o.kind<>p.kind
                   OR o.file_count<>p.file_count OR o.dir_count<>p.dir_count
                   OR EXISTS(SELECT 1 FROM shared_packages x WHERE x.plan_id=s.owner_id AND x.package_id=s.package_id)
                   OR EXISTS(SELECT 1 FROM {owned} m WHERE m.plan_id=s.plan_id AND m.package_id=s.package_id)
                LIMIT 1""").fetchone(),
            "MEMBERSHIP",
            "Invalid shared package references",
        )


def _try_image(db):
    """Return None if the private main database cannot fit in a contiguous image."""
    try:
        return memoryview(db.serialize())
    except (MemoryError, OverflowError):
        return None
    except sqlite3.OperationalError as error:
        # CPython can fail inside SQLite before allocating the Python bytes.
        # Do not retry cancellations, locking errors or other database failures.
        if error.args != ("unable to serialize 'main'",):
            raise
        return None


def _snapshot(db, dbpath, progress, *, scratch=False):
    """Take one SQLite backup for a portable export or a new local workspace."""
    progress.check()
    require(
        not dbpath.exists() or dbpath.stat().st_size == 0,
        "IMPORT_CHANGED",
        "SQLite backup requires a new empty destination",
    )
    length = database_bytes(db)
    page = db.execute("PRAGMA page_size").fetchone()[0]
    with pending_write(
        dbpath.parent,
        role="scratch" if scratch else "workspace",
        reserve=0 if scratch else _workspace_reserve(length),
        code="EXPORT_SPACE" if scratch else "IMPORT_SPACE",
    ) as check:
        check(length)

        def copied(status, left, total):
            progress.update(total - left, "SQLite snapshot")
            # The source can grow or restart during backup. SQLite can also
            # buffer dirty pages, so account for the actual file extent.
            check(max(0, total * page - dbpath.stat().st_size))

        target = sqlite3.connect(dbpath)
        try:
            configure_sqlite(target)
            # No existing pages to preserve in this private, unpublished copy.
            # A disk journal can outlive a failed backup on a full volume.
            target.execute("PRAGMA journal_mode=MEMORY")
            db.backup(target, pages=256, progress=copied)
            target.execute("PRAGMA journal_mode=DELETE")
            target.close()
        finally:
            with suppress(sqlite3.Error):
                target.close()


def _check_export_size(length):
    require(
        0 < length <= MAX_DATABASE,
        "BUNDLE_SIZE",
        "The project database cannot fit a SQLite database",
        database_bytes=length,
        maximum=MAX_DATABASE,
    )


def _use_ram_image(db, length, memory_only, claim=None):
    """Preview a route or atomically claim both copies for execution."""
    if not callable(getattr(db, "serialize", None)):
        return False
    room = resources.window(fresh=True)
    if not memory_only and (room.available is None or length > AUTO_RAM_IMAGE_BYTES):
        return False
    limit = room.available if memory_only else room.working
    if claim is None:
        fits = limit is None or length * 2 + resources.image_claims.pending("ram") <= limit
    else:
        fits = claim.resize(length * 2, limit)
    if memory_only:
        require(
            fits and length <= resources.ADDRESSABLE,
            "RAM_IMAGE",
            "Insufficient room for two image copies. Free memory or allow approved scratch.",
            needed=2 * length,
            available=room.available,
        )
    return fits


def save_space(db, length, memory_only, *, disk_workspace=False):
    """Plan one retained database. The compressed destination is always additional."""
    _check_export_size(length)
    in_memory = not disk_workspace and _use_ram_image(db, length, memory_only)
    require(in_memory or not memory_only, "RAM_IMAGE", "This runtime requires temporary storage")
    # SQLite serialization and the Python bytes may coexist during the copy.
    extra = length * 2 if in_memory else 0
    reusable = None
    if disk_workspace:
        # The RAM review runs on the control connection. Only report free
        # pages when this handle actually owns the image being saved.
        reusable = (
            db.execute("PRAGMA freelist_count").fetchone()[0]
            * db.execute("PRAGMA page_size").fetchone()[0]
        )
        note = f"Allow about {sizes(length)} for a temporary copy of the disk workspace. The database can grow before saving."
        if reusable:
            note += f" This includes {sizes(reusable)} that SQLite can reuse inside the workspace."
    elif not in_memory:
        note = f"Allow {sizes(length)} for a temporary database on disk."
    elif memory_only:
        note = f"Budget about {sizes(extra)} of extra RAM for image copies. If memory runs low, saving stops."
    else:
        note = f"Try RAM first. If memory runs low, allow {sizes(length)} for a temporary database on disk."
    return dict(
        initial_image="memory" if in_memory else "scratch",
        maximum_database_bytes=MAX_DATABASE,
        database_bytes=length,
        reusable_page_bytes=reusable,
        scratch_image_bytes=0 if memory_only else length,
        extra_image_ram_estimate_bytes=extra,
        note=note + " The compressed project needs separate space.",
    )


@contextmanager
def _export_image(store, progress, memory_only=False):
    """Keep small private images in memory. Stream larger backups from approved scratch."""
    length = database_bytes(store.db)
    _check_export_size(length)
    if store.root is None:
        progress.check()
        with resources.image_claims.claim("ram") as claim:
            use_ram = _use_ram_image(store.db, length, memory_only, claim)
            image = _try_image(store.db) if use_ram else None
        # The OS now accounts for the returned bytes. The SQLite
        # serialization buffer has gone away, even when allocation failed.
        if image is not None:
            with image:
                require(len(image) == length, "EXPORT_IMAGE", "Unexpected database image size")
                yield (
                    length,
                    (image[i : i + 1024**2] for i in range(0, length, 1024**2)),
                    "memory",
                )
            return
        progress.check()
    require(
        not memory_only,
        "RAM_IMAGE",
        "Cannot allocate a RAM image. Free memory or allow approved scratch and retry.",
    )
    scratch = Path(recovery.scratch_directory()) / (".ap20-export-" + uid("image"))
    with _database_draft(scratch, temporary=True) as (root, create, validate):
        dbpath = root / "workspace.sqlite"
        create(dbpath.name)
        _snapshot(store.db, dbpath, progress, scratch=True)
        validate()
        with dbpath.open("rb") as source:
            before = os.fstat(source.fileno())
            _check_export_size(before.st_size)
            yield (
                before.st_size,
                recovery.transfer_blocks(source, resources.transfer_bytes),
                "scratch",
            )
            after = os.fstat(source.fileno())
            require(
                (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                and os.path.samestat(before, dbpath.stat()),
                "EXPORT_IMAGE",
                "The scratch database changed during compression",
            )


class _ProjectOutput:
    """Charge actual ZIP growth, including buffered data and the final directory."""

    def __init__(self, stream, check):
        self.stream = stream
        self.check = check
        self.seek = stream.seek
        self.tell = stream.tell
        self.flush = stream.flush
        self.seekable = stream.seekable
        self.extent = 0

    def write(self, block):
        end = self.tell() + len(block)
        # zipfile seeks back to fill headers. Those bytes are already paid for.
        if end > self.extent:
            allocated = os.fstat(self.stream.fileno()).st_size
            self.check(max(0, end - allocated))
            self.extent = end
        return self.stream.write(block)


def _compress_image(store, stream, progress, memory_only):
    # Keep the final memoryview and all scratch handles local to this pass.
    # Write the descriptor last so the database is read and hashed just once.
    with _export_image(store, progress, memory_only) as (length, chunks, storage):
        progress.phase("Compress evidence", length, "bytes")
        h = hashlib.sha256()
        written = 0
        with zipfile.ZipFile(
            stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True
        ) as z:
            with z.open("workspace.sqlite", "w", force_zip64=True) as out:
                for block in chunks:
                    progress.check()
                    written += len(block)
                    require(written <= length, "EXPORT_IMAGE", "Database is longer than expected")
                    h.update(block)
                    out.write(block)
                    progress.advance(len(block))
            require(written == length, "EXPORT_IMAGE", "Database is shorter than expected")
            metadata = {
                "format": PROJECT_FORMAT,
                "workspace_schema": SCHEMA_VERSION,
                "created": now(),
                "database": "workspace.sqlite",
                "bytes": length,
                "sha256": h.hexdigest(),
                "contains_payload": False,
                "contains_reusable_approvals": False,
                "description": "Observations, plans and operation history. No source files or built archives.",
            }
            z.writestr("FORMAT.json", canonical(metadata) + b"\n")
        return metadata, storage


@contextmanager
def _export_draft(temp):
    """Exclusively create this attempt's output. Never sweep by name."""
    stream = temp.open("x+b")
    try:
        created = os.fstat(stream.fileno())

        def owned():
            item = no_links(temp).lstat()
            return (
                created.st_ino
                and stat.S_ISREG(item.st_mode)
                and item.st_nlink == 1
                and os.path.samestat(item, created)
            )

        try:
            yield stream
            stream.close()  # required before publishing on Windows
            require(owned(), "EXPORT_CHANGED", "The temporary file changed before publication")
        except BaseException as error:
            if isinstance(error, Problem) and error.code == "EXPORT_CHANGED":
                raise
            # On uncertainty retain the file. A cleanup failure must not hide
            # the original I/O, readback or cancellation error.
            with suppress(Exception):
                if owned():
                    # A full filesystem can fail again flushing buffered data
                    # on close, even though the descriptor was released.
                    with suppress(OSError):
                        stream.close()
                    if stream.closed and owned():
                        temp.unlink()
                        fsync_dir(temp.parent)
            raise
    finally:
        with suppress(Exception):
            stream.close()


class _ProjectReader:
    """Track the longest continuous prefix seen while ZIP seeks between members.

    Standard saves have the database at offset zero. For a legacy layout with
    gaps or a prefix, finish() simply reads the rest of the compressed file.
    Never hash overlapping bytes twice or skip an unobserved region.
    """

    def __init__(self, stream, code):
        self.stream = stream
        self.code = code
        self.seek = stream.seek
        self.tell = stream.tell
        self.seekable = stream.seekable
        self.covered = 0
        self.checksum = hashlib.sha256()

    def read(self, size=-1):
        start = self.tell()
        block = self.stream.read(size)
        if start <= self.covered < start + len(block):
            self.checksum.update(memoryview(block)[self.covered - start :])
            self.covered = start + len(block)
        return block

    def finish(self, length, progress, phase):
        progress.phase(phase, length, "bytes")
        progress.update(self.covered)
        self.seek(self.covered)
        while self.covered < length:
            block = self.read(min(1024**2, length - self.covered))
            require(block, self.code, "Project ended while checking its receipt")
            progress.update(self.covered)
        require(
            self.covered == length and not self.stream.read(1),
            self.code,
            "Project length changed while checking its receipt",
        )
        progress.check()
        return self.checksum.hexdigest()


def _check_export(stream, metadata, progress):
    stream.flush()
    os.fsync(stream.fileno())
    written = os.fstat(stream.fileno())
    length, digest = metadata["bytes"], metadata["sha256"]
    progress.phase("Check compressed project", length, "bytes")
    actual = hashlib.sha256()
    reader = _ProjectReader(stream, "EXPORT_CHANGED")
    with _project_zip(reader) as archive:
        require(
            _directory(archive) == length
            and archive.read("FORMAT.json") == canonical(metadata) + b"\n",
            "EXPORT_READBACK",
            "Project descriptor or length differs",
        )
        with archive.open("workspace.sqlite") as saved:
            for block in recovery.transfer_blocks(saved, resources.transfer_bytes):
                progress.check()
                actual.update(block)
                progress.advance(len(block))
    require(
        actual.hexdigest() == digest, "EXPORT_READBACK", "Saved project differs from the database"
    )
    checksum = reader.finish(written.st_size, progress, "Hash compressed project")
    _check_stream(stream, written)
    return written, checksum


def _check_stream(stream, written):
    current = os.fstat(stream.fileno())
    require(
        stream.tell() == written.st_size == current.st_size
        and written.st_mtime_ns == current.st_mtime_ns
        and written.st_ctime_ns == current.st_ctime_ns,
        "EXPORT_CHANGED",
        "The compressed file changed during verification",
    )


def _publish_export(temp, output, checked, checksum):
    # Leave an ambiguous rename outcome intact for review.
    publish_new(temp, output)
    fsync_dir(output.parent)
    saved = no_links(output).lstat()
    require(
        os.path.samestat(checked, saved) and saved.st_size == checked.st_size,
        "EXPORT_CHANGED",
        "Published file differs from the checked file",
    )
    return {
        "path": str(output),
        "bytes": saved.st_size,
        "sha256": checksum,
        "readback": True,
    }


def export_workspace(store, output, progress, *, control_root=None, memory_only=False):
    source_media.require_transfer_supported(store.root if control_root is None else control_root)
    output = no_links(Path(output), missing_ok=True)
    require(not output.exists(), "EXPORT_EXISTS", "Export destination exists; choose a new file")
    for src in store.rows("SELECT root FROM sources"):
        require(
            disjoint(Path(src["root"]), output),
            "EXPORT_SOURCE",
            "Evidence export must not be written inside any recorded source, including an offline source",
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    progress.phase("Export evidence", None, "pages")
    temp = output.with_name("." + output.name + ".partial-" + uid("export"))
    with _export_draft(temp) as stream:
        with pending_write(output.parent, role="destination", code="EXPORT_SPACE") as check:
            metadata, image_storage = _compress_image(
                store, _ProjectOutput(stream, check), progress, memory_only
            )
            stream.flush()
        checked, project_hash = _check_export(stream, metadata, progress)
        require(not output.exists(), "EXPORT_EXISTS", "Export destination appeared")
    return {
        **_publish_export(temp, output, checked, project_hash),
        "database_image": image_storage,
        "database_bytes": metadata["bytes"],
        "database_sha256": metadata["sha256"],
        "format": PROJECT_FORMAT,
        "contains_payload": False,
    }


class _DirectoryReader:
    """Bound the ZIP directory read before zipfile allocates a declared size."""

    def __init__(self, stream):
        self.stream = stream
        self.tell = stream.tell
        self.seekable = stream.seekable
        self.directory = True

    def seek(self, offset, whence=os.SEEK_SET):
        # Older zipfile versions seek to a computed directory start before
        # checking it. Relative seeks from the end are normal for ZIP footers.
        require(
            whence != os.SEEK_SET or offset >= 0,
            "BUNDLE_MEMBERS",
            "A project ZIP offset points before the start of the file",
        )
        return self.stream.seek(offset, whence)

    def read(self, size=-1):
        if not self.directory:
            return self.stream.read(size)
        # Two central records, each with three unsigned 16-bit variable fields.
        limit = 2 * (46 + 3 * 65535)
        require(size <= limit, "BUNDLE_MEMBERS", "Oversized project directory")
        data = self.stream.read(limit + 1 if size < 0 else size)
        require(len(data) <= limit, "BUNDLE_MEMBERS", "Oversized project directory")
        return data


def _project_zip(stream):
    reader = _DirectoryReader(stream)
    archive = zipfile.ZipFile(reader)
    reader.directory = False
    return archive


def _directory(archive):
    require(
        sorted(archive.namelist()) == ["FORMAT.json", "workspace.sqlite"],
        "BUNDLE_MEMBERS",
        "Project must contain exactly FORMAT.json and workspace.sqlite",
    )
    info = archive.getinfo("FORMAT.json")
    require(info.file_size <= 65536, "BUNDLE_HEADER", "Oversized format descriptor")
    length = archive.getinfo("workspace.sqlite").file_size
    _check_export_size(length)
    return length


def project_review(path):
    """Inspect directory metadata only. Do not decompress either member."""
    from .intent_files import checked_input

    with checked_input(path, (1 << 63) - 1, code="IMPORT_CHANGED") as (stream, before):
        identity = regular_identity(before, "IMPORT_INPUT", "Select an ordinary project file")
        with _project_zip(stream) as archive:
            length = _directory(archive)
    return identity, length


def project_header(archive):
    """Apply the same bounded project contract before disk or RAM expansion."""
    length = _directory(archive)
    try:
        m = parse_json(archive.read("FORMAT.json").decode("utf-8-sig"))
    except (ValueError, Problem, RecursionError) as exc:
        raise Problem("BUNDLE_HEADER", "Invalid project descriptor") from exc
    require(isinstance(m, dict), "BUNDLE_HEADER", "Expected a project descriptor")
    name = m.get("format")
    version = PROJECT_SCHEMAS.get(name) if isinstance(name, str) else None
    declared = m.get("workspace_schema", 1)
    require(
        version is not None
        and type(declared) is int
        and declared == version
        and m.get("database") == "workspace.sqlite",
        "BUNDLE_VERSION",
        "Unsupported project format or workspace schema",
    )
    require(
        type(m.get("bytes")) is int and 0 < m["bytes"] <= MAX_DATABASE,
        "BUNDLE_SIZE",
        "Invalid SQLite image length",
    )
    require(
        length == m["bytes"],
        "BUNDLE_SIZE",
        "Database length differs from descriptor",
    )
    digest = m.get("sha256")
    require(
        isinstance(digest, str)
        and len(digest) == 64
        and all(c in "0123456789abcdef" for c in digest),
        "BUNDLE_HASH",
        "Invalid project database checksum",
    )
    return m


def _check_pages(block, length):
    # Two bytes encode the SQLite page size. 1 means a 64 KiB page.
    page = int.from_bytes(block[16:18], "big")
    if page == 1:
        page = resources.SQLITE_PAGE_SIZE
    require(
        block.startswith(b"SQLite format 3\0"), "BUNDLE_HASH", "Invalid project database header"
    )
    require(
        512 <= page <= resources.SQLITE_PAGE_SIZE
        and page & (page - 1) == 0
        and length % page == 0
        and length // page <= resources.SQLITE_PAGES,
        "BUNDLE_SIZE",
        "This image cannot fit its SQLite page layout",
    )


def _workspace_reserve(length):
    _check_export_size(length)
    # Allow growing headroom for bookkeeping. A later migration or
    # competing writer can still exhaust space after expansion.
    return math.isqrt(length * resources.SQLITE_PAGE_SIZE) + resources.SQLITE_PAGE_SIZE


def _unpack_project(source, temp, out, progress, *, reviewed_bytes=None):
    with _project_zip(source) as z:
        m = project_header(z)
        require(
            reviewed_bytes is None or m["bytes"] == reviewed_bytes,
            "IMPORT_CHANGED",
            "Expanded size changed after review",
        )
        progress.phase("Import evidence", m["bytes"], "bytes")
        h = hashlib.sha256()
        n = 0
        with pending_write(temp, reserve=_workspace_reserve(m["bytes"])) as check, z.open(
            "workspace.sqlite"
        ) as inp:
            check(m["bytes"])
            checkpoint = 16 * 1024**2
            for block in recovery.transfer_blocks(inp, resources.transfer_bytes):
                progress.check()
                if n == 0:
                    _check_pages(block, m["bytes"])
                elif n >= checkpoint:
                    check(m["bytes"] - n)
                    checkpoint = n + 16 * 1024**2
                n += len(block)
                require(
                    n <= m["bytes"],
                    "BUNDLE_SIZE",
                    "Expanded database exceeds its declared size",
                )
                h.update(block)
                out.write(block)
                progress.advance(len(block))
            out.flush()
            os.fsync(out.fileno())
            check(0)
        require(
            n == m["bytes"] and h.hexdigest() == m.get("sha256"),
            "BUNDLE_HASH",
            "Evidence digest mismatch",
        )
    return m


def _copy_project(store, temp, progress):
    require(
        store.root is None and not store.db.in_transaction,
        "RAM_OPTIONS",
        "Choose a completed in-memory project",
    )
    length = database_bytes(store.db)
    target = temp / "workspace.sqlite"
    progress.phase("Copy project", store.db.execute("PRAGMA page_count").fetchone()[0], "pages")
    _snapshot(store.db, target, progress)
    require(target.stat().st_size == length, "IMPORT_SIZE", "Incomplete workspace copy")
    progress.phase("Check workspace copy", length, "bytes")
    return {
        "format": PROJECT_FORMAT,
        "workspace_schema": SCHEMA_VERSION,
        "sha256": hash_file(target, progress),
    }


def _same_draft(root, directory, created):
    """Never adopt an earlier partial, a replaced path or a SQLite sidecar."""
    current = no_links(root).lstat()
    if not stat.S_ISDIR(current.st_mode) or not os.path.samestat(current, directory):
        return False
    if set(islice(root.iterdir(), len(created) + 1)) != set(created):
        return False
    for path, original in created.items():
        item = no_links(path).lstat()
        if not (
            stat.S_ISREG(item.st_mode) and item.st_nlink == 1 and os.path.samestat(item, original)
        ):
            return False
    return True


def _import_draft(destination):
    root = destination.with_name("." + destination.name + ".partial-" + uid("import"))
    return _database_draft(root)


@contextmanager
def _database_draft(root, *, temporary=False):
    """Track a new private directory until publication or scratch disposal."""
    root.mkdir(mode=0o700)
    directory = root.lstat()
    created = {}
    handles = ExitStack()

    def validate():
        require(
            _same_draft(root, directory, created),
            "EXPORT_IMAGE" if temporary else "IMPORT_CHANGED",
            "The private database directory changed during transfer",
            path=str(root),
        )

    def create(name):
        validate()
        path = root / name
        stream = handles.enter_context(path.open("xb"))
        created[path] = path.lstat()
        return stream

    def discard():
        # Recheck after the last handle closes, including on Windows. Never
        # walk a replacement directory or recursively remove an unknown file.
        validate()
        handles.close()
        validate()
        for path in created:
            path.unlink()
        root.rmdir()
        fsync_dir(root.parent)

    try:
        yield root, create, validate
        if temporary:
            discard()
        else:
            validate()
            handles.close()
            fsync_dir(root)
    except BaseException:
        # A second failure during cleanup must not obscure the cause.
        with suppress(Exception):
            if directory.st_ino and all(st.st_ino for st in created.values()):
                discard()
        raise
    finally:
        with suppress(Exception):
            handles.close()


def import_workspace(
    source,
    destination,
    progress,
    *,
    protected_roots=(),
    retained=None,
    expected=None,
    reviewed_bytes=None,
):
    require((retained is None) != (source is None), "IMPORT_INPUT", "Select exactly one project")
    source = no_links(Path(source)) if retained is None else None
    destination = no_links(Path(destination), missing_ok=True)
    require(not destination.exists(), "IMPORT_EXISTS", "Import requires a NEW workspace directory")
    require(
        source is None or not within(source, destination),
        "IMPORT_OVERLAP",
        "Input is inside the proposed destination",
    )
    for root in protected_roots:
        require(
            disjoint(no_links(Path(root), missing_ok=True), destination),
            "IMPORT_SOURCE",
            "Evidence import must not overlap a protected source or workspace",
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with _import_draft(destination) as (temp, create, validate):
        database = create("workspace.sqlite")
        if source is None:
            m = _copy_project(retained, temp, progress)
            origin = {"source": "memory"}
        else:
            from .intent_files import checked_input

            with checked_input(source, (1 << 63) - 1, code="IMPORT_CHANGED") as (stream, before):
                require(
                    expected is None
                    or regular_identity(before, "IMPORT_INPUT", "Select an ordinary project file")
                    == expected,
                    "IMPORT_CHANGED",
                    "The project changed after review",
                )
                reader = _ProjectReader(stream, "IMPORT_CHANGED")
                m = _unpack_project(reader, temp, database, progress, reviewed_bytes=reviewed_bytes)
                origin = {
                    "source_sha256": reader.finish(before.st_size, progress, "Check project file"),
                    "project_format": m["format"],
                }
        progress.check()
        validate()
        db = readonly(temp / "workspace.sqlite")
        try:
            check_database(db)
            version = db.execute("PRAGMA user_version").fetchone()[0]
            require(
                PROJECT_SCHEMAS[m["format"]] == version,
                "BUNDLE_VERSION",
                "Evidence descriptor and database schema disagree",
            )
        finally:
            db.close()
        # Import is a new local binding context, not authority to write to old devices.
        validate()
        db = sqlite3.connect(temp / "workspace.sqlite")
        try:
            configure_sqlite(db)
            db.execute("UPDATE destinations SET enabled=0")
            db.execute("UPDATE operations SET state='INTERRUPTED' WHERE state='RUNNING'")
            if version >= 2:
                db.execute(
                    "UPDATE volume_attachments SET detached=? WHERE detached IS NULL", (now(),)
                )
                db.execute("UPDATE staging_members SET enabled=0")
                db.execute("UPDATE staging_reservations SET state='RELEASED',updated=?", (now(),))
                db.execute("UPDATE artifact_locations SET state='HISTORICAL'")
                db.execute(
                    "UPDATE jobs SET local_authority=0,control_generation=control_generation+1,control=NULL"
                )
                db.execute(
                    "UPDATE jobs SET state='INTERRUPTED',control=NULL,wait_reason='Imported evidence requires a new local submission' "
                    "WHERE state IN ('QUEUED','RUNNING','WAITING','PAUSED')"
                )
                db.execute(
                    "UPDATE job_attempts SET state='INTERRUPTED',completed=? WHERE state='RUNNING'",
                    (now(),),
                )
            if version >= 4:
                # These are local qualification pointers, not portable authority.
                # The complete historical operations/receipts remain evidence.
                db.execute("DELETE FROM replica_lifecycle")
                db.execute("UPDATE archive_catalogues SET state='HISTORICAL'")
                db.execute("UPDATE archive_batches SET local_authority=0")
                db.execute(
                    "UPDATE archive_batches SET state='INTERRUPTED',updated=? "
                    "WHERE state IN ('PENDING','RUNNING','PARTIAL','WAITING')",
                    (now(),),
                )
                db.execute(
                    "UPDATE archive_batch_items SET state='INTERRUPTED',updated=? "
                    "WHERE state IN ('PENDING','RUNNING','WAITING')",
                    (now(),),
                )
            for row in db.execute("SELECT id,identity FROM sources").fetchall():
                identity = json.loads(row[1])
                identity["unbound"] = True
                db.execute(
                    "UPDATE sources SET identity=? WHERE id=?",
                    (canonical(identity).decode(), row[0]),
                )
            db.commit()
        finally:
            db.close()
        marker = create("IMPORT.json")
        marker.write(
            canonical(
                {
                    "format": "AP2Import/1" if source is not None else "ArchivistWorkspaceCopy/1",
                    **origin,
                    "original_database_sha256": m["sha256"],
                    "created": now(),
                    "sources_require_binding": True,
                    "destinations_disabled": True,
                }
            )
            + b"\n"
        )
        marker.flush()
        os.fsync(marker.fileno())
        progress.check()
        require(not destination.exists(), "IMPORT_EXISTS", "Import destination appeared")
    publish_new(temp, destination)
    fsync_dir(destination.parent)
    return {
        "workspace": str(destination),
        "state": "IMPORTED_UNBOUND",
        **origin,
        "contains_payload": False,
    }


def export_report(output, progress, generate, *, summary=False, before_publish=None):
    """Verify a gzip report and hash its compressed bytes in the same read."""
    name = "summary" if summary else "inventory"
    code = "SUMMARY_OUTPUT" if summary else "INVENTORY_OUTPUT"
    temp = output.with_name("." + output.name + ".partial-" + uid(name))
    expected = hashlib.sha256()
    with _export_draft(temp) as stream:
        with gzip.GzipFile(
            filename="", fileobj=stream, mode="wb", compresslevel=3 if summary else 9, mtime=0
        ) as archive:

            def emit(record):
                data = canonical(record) + b"\n"
                expected.update(data)
                try:
                    archive.write(data)
                except OSError as exc:
                    # A failed report must never become a source exclusion.
                    raise Problem(code, "Cannot write " + name, reason=str(exc)) from exc

            result = generate(emit)
        stream.flush()
        os.fsync(stream.fileno())
        written = os.fstat(stream.fileno())
        progress.phase("Check compressed " + name, None, "bytes")
        stream.seek(0)
        reader = DigestReader(stream, written.st_size, progress, code)
        actual = hashlib.sha256()
        with io.BufferedReader(reader) as compressed, gzip.GzipFile(
            fileobj=compressed, mode="rb"
        ) as decoded:
            while chunk := decoded.read(1024**2):
                progress.check()
                actual.update(chunk)
                progress.advance(len(chunk))
        require(
            not reader.remaining and expected.digest() == actual.digest(),
            code,
            "Report readback differs",
        )
        if before_publish:
            before_publish()
        progress.check()
        _check_stream(stream, written)
        require(not output.exists(), "EXPORT_EXISTS", "Export destination appeared")
    return {**result, **_publish_export(temp, output, written, reader.checksum.hexdigest())}


def export_inventory(store, snapshot, output, progress):
    scan = store.need("snapshots", snapshot)
    output = no_links(Path(output), missing_ok=True)
    require(not output.exists(), "EXPORT_EXISTS", "Inventory export must use a new filename")
    for src in store.rows("SELECT root FROM sources"):
        require(
            disjoint(Path(src["root"]), output),
            "EXPORT_SOURCE",
            "Do not write an export inside any recorded source, including an offline source",
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    progress.phase("Export records", json.loads(scan["counts"]).get("observations"), "records")

    def generate(emit):
        n = 0
        format_id = "AP20InventoryJSONL/1"
        emit(
            {
                "format": format_id,
                "snapshot": scan,
                "source": store.need("sources", scan["source_id"]),
            }
        )
        for row in store.ordered_nodes(snapshot):
            r = dict(row)
            r["path"] = store.observed_path(r)
            r["extension"] = r["extension"] or classify(r["name"])[0]
            r["digest"] = (
                node_digest(r).hex()
                if scan["state"] in ("COMPLETE", "REVIEW")
                else r["digest"].hex()
                if r["digest"]
                else None
            )
            emit({"record": "node", **r})
            n += 1
            progress.update(n)
        for row in store.db.execute(
            "SELECT * FROM issues WHERE snapshot_id=? ORDER BY id", (snapshot,)
        ):
            emit({"record": "issue", **dict(row)})
        return {"records": n, "format": format_id}

    return export_report(output, progress, generate)


def unpack_legacy(value):
    if isinstance(value, bytes):
        require(value.startswith(b"APJ1\0"), "LEGACY_ENCODING", "Unknown legacy JSON encoding")
        d = zlib.decompressobj()
        raw = d.decompress(value[5:], 64 * 1024 * 1024 + 1)
        require(
            len(raw) <= 64 * 1024 * 1024 and d.eof and not d.unused_data and not d.unconsumed_tail,
            "LEGACY_LIMIT",
            "Invalid or oversized legacy metadata",
        )
        value = raw.decode("utf-8")
    return json.loads(value)


def verified_legacy_database(folder, descriptor_name, database_name):
    seals = json_read(folder / "SHA256SUMS.json")
    for name in (descriptor_name, database_name):
        require(
            name in seals and hash_file(no_links(folder / name)) == seals[name],
            "LEGACY_HASH",
            "Legacy evidence failed its seal",
            path=str(folder / name),
        )
    return readonly(folder / database_name)


def migrate_legacy(store, source, progress):
    """Read-only conversion, no import of legacy executable modules or approvals.

    Logical membership is preserved for supported PAX codecs. An unsupported old
    plan is retained as a reference entry, never silently converted to another codec.
    """
    source = no_links(Path(source))
    require(
        disjoint(source, store.root), "MIGRATION_OVERLAP", "Old and new workspaces must be separate"
    )
    inventories = (
        [source]
        if (source / "inventory.json").is_file()
        else sorted(p.parent for p in source.glob("*/inventory.json"))
    )
    require(inventories, "LEGACY_MISSING", "No completed legacy inventories were found")
    mapping = {}
    results = []
    plans = []
    notes = []
    for folder in inventories:
        progress.check()
        old = json_read(folder / "inventory.json")
        oldid = folder.name
        require(
            old.get("schema_version") in (4, 5, 6)
            and old.get("state") in ("COMPLETE", "COMPLETE_WITH_ISSUES"),
            "LEGACY_VERSION",
            "Only completed V12/V13-compatible inventories can migrate",
        )
        prior = store.one(
            "SELECT * FROM legacy_refs WHERE kind='inventory' AND legacy_id=?", (oldid,)
        )
        if prior:
            require(
                prior["fingerprint"] == old.get("metadata_fingerprint"),
                "LEGACY_COLLISION",
                "Legacy ID now refers to different evidence",
            )
            mapping[oldid] = prior["new_id"]
            results.append({"legacy_id": oldid, "snapshot_id": prior["new_id"], "reused": True})
            continue
        db = verified_legacy_database(folder, "inventory.json", "inventory.sqlite")
        builder = None
        try:
            builder = InventoryBuilder(
                store,
                old["root"],
                old.get("source_id") or oldid,
                "legacy-import",
                {
                    "legacy_id": oldid,
                    "legacy_fingerprint": old.get("metadata_fingerprint"),
                    "database_sha256": hash_file(folder / "inventory.sqlite"),
                    "source_completeness_proven": False,
                },
                progress,
            )
            # Migration never binds an old absolute path as permission to read it.
            store.db.execute(
                "UPDATE sources SET identity=? WHERE id=?",
                (canonical({"unbound": True, "legacy": True}).decode(), builder.sid),
            )
            progress.phase(
                "Migrate inventory",
                old.get("file_count", 0) + old.get("directory_count", 0),
                "entries",
            )
            for n, row in enumerate(db.execute("SELECT * FROM entries ORDER BY path"), 1):
                r = dict(row)
                meta = unpack_legacy(r["metadata"])
                path = r["path"]
                builder.counts["input_rows"] += 1
                mode = int(meta["st_mode"]) & 0o777 if meta.get("st_mode") is not None else None
                builder.add(
                    path,
                    r["kind"]
                    if r["kind"] in ("file", "directory", "link", "special")
                    else "special",
                    size=r["size"] or 0,
                    mtime_ns=int(r["mtime_ns"]) if r["mtime_ns"] is not None else None,
                    ctime_ns=int(meta["st_ctime_ns"])
                    if meta.get("st_ctime_ns") is not None
                    else None,
                    mode=mode,
                    device=meta.get("st_dev"),
                    inode=meta.get("st_ino"),
                    attributes=r.get("attributes") or 0,
                    eligible=bool(r["eligible"]),
                    sha256=r.get("sha256"),
                    inferred=bool(r.get("inferred")),
                )
                builder.counts["accepted_rows" if r["eligible"] else "excluded_rows"] += 1
                progress.update(n, path)
            for issue in db.execute("SELECT * FROM issues"):
                r = dict(issue)
                builder.issue(
                    r.get("path", ""),
                    r.get("code", "LEGACY_ISSUE"),
                    r.get("detail", ""),
                    r.get("severity", "warning"),
                )
            record = builder.finish()
            mapping[oldid] = record["snapshot_id"]
            store.db.execute(
                "INSERT INTO legacy_refs VALUES (?,?,?,?)",
                ("inventory", oldid, record["snapshot_id"], old.get("metadata_fingerprint")),
            )
            store.commit()
            results.append(
                {"legacy_id": oldid, "snapshot_id": record["snapshot_id"], "reused": False}
            )
        except BaseException as exc:
            if builder:
                builder.failed(exc)
            raise
        finally:
            db.close()
    plan_root = source / "plans"
    for descriptor in sorted(plan_root.glob("*/plan.json")) if plan_root.is_dir() else []:
        progress.check()
        oldid = descriptor.parent.name
        desc = json_read(descriptor)
        if desc.get("format") != "org.archiveplanner.plan":
            notes.append(
                {
                    "plan": oldid,
                    "status": "REFERENCE_ONLY",
                    "reason": "Older non-compact plan; replan its imported inventory",
                }
            )
            continue
        prior = store.one("SELECT * FROM legacy_refs WHERE kind='plan' AND legacy_id=?", (oldid,))
        if prior:
            require(
                prior["fingerprint"] == desc.get("decision_fingerprint"),
                "LEGACY_COLLISION",
                "Legacy plan identity collision",
            )
            plans.append({"legacy_id": oldid, "plan_id": prior["new_id"], "reused": True})
            continue
        db = verified_legacy_database(descriptor.parent, "plan.json", "plan.sqlite")
        try:
            header = unpack_legacy(db.execute("SELECT value FROM document").fetchone()[0])
            templates = [
                unpack_legacy(r[0])
                for r in db.execute("SELECT template FROM packages ORDER BY ord")
            ]
            supported = all(
                p.get("codec", {}).get("name") in ("none", "gzip", "zstd")
                and p.get("codec", {}).get("container", "pax") == "pax"
                for p in templates
            )
            if not supported:
                notes.append(
                    {
                        "plan": oldid,
                        "status": "REFERENCE_ONLY",
                        "reason": "Contains a container or codec not executable in V20; imported scans remain available",
                    }
                )
                continue
            sources = [s["inventory_id"] for s in header["sources"]]
            require(
                all(s in mapping for s in sources),
                "LEGACY_SOURCES",
                "Legacy plan references an inventory outside this migration",
            )
            opt = header["options"]
            policy = Policy(
                minimum=int(opt.get("min_bytes", 0)),
                target=int(
                    opt.get("target_bytes")
                    or min(100_000_000_000, opt.get("max_bytes", 200_000_000_000))
                ),
                maximum=int(opt.get("max_bytes", 200_000_000_000)),
                outer_depth=int(opt.get("depth", 4)),
            )
            planner = Planner(
                store,
                policy,
                progress,
                header.get("label", "Migrated plan"),
                [mapping[s] for s in sources],
            )
            ns_to_inv = {
                s["source_id"] + "/" + s["run_id"]: s["inventory_id"] for s in header["sources"]
            }
            for template in templates:
                inv = ns_to_inv[template["source_namespace"]]
                snapshot = mapping[inv]
                pid = planner.new_package(
                    snapshot,
                    "directories" if template["kind"] == "directories" else "data",
                    template.get("anchor", ""),
                    "MIGRATED_MEMBERSHIP",
                    template["codec"]["name"],
                )
                level = 6 if template["codec"]["name"] == "gzip" else 3
                for arg in template["codec"].get("arguments", []):
                    if re_numeric_flag(arg):
                        level = int(arg[1:])
                Policy(codec=template["codec"]["name"], level=level).validate()
                store.db.execute(
                    "UPDATE packages SET level=? WHERE plan_id=? AND id=?", (level, planner.id, pid)
                )
                for block in db.execute(
                    "SELECT value,digest FROM member_blocks WHERE package_id=? ORDER BY first_member",
                    (template["id"],),
                ):
                    rows = unpack_legacy(block[0])
                    raw = (
                        json.dumps(
                            rows, ensure_ascii=True, allow_nan=False, separators=(",", ":")
                        ).encode()
                        + b"\n"
                    )
                    require(
                        hashlib.sha256(raw).hexdigest() == block[1],
                        "LEGACY_BLOCK",
                        "Legacy plan membership block digest mismatch",
                    )
                    for member in rows:
                        path = member["path"]
                        parent = None
                        node = None
                        for name in [""] + rel_parts(path, True):
                            node = store.one(
                                "SELECT id,kind FROM observed_nodes WHERE snapshot_id=? AND parent IS ? AND name=?",
                                (snapshot, parent, name),
                            )
                            require(
                                node is not None,
                                "LEGACY_MEMBER",
                                "Old plan member is absent from its imported inventory",
                                path=path,
                            )
                            parent = node["id"]
                        planner.add_node(pid, node["id"])
            # V20 additionally preserves the source-root directory metadata once.
            for snapshot in [mapping[s] for s in sources]:
                root = store.one(
                    "SELECT id FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL",
                    (snapshot,),
                )["id"]
                if not store.one(
                    "SELECT node_id FROM owned_members WHERE plan_id=? AND node_id=?",
                    (planner.id, root),
                ):
                    pid = planner.new_package(
                        snapshot, "directories", "", "SOURCE_ROOT_METADATA", "none"
                    )
                    planner.add_node(pid, root)
            migrated = planner.finish(
                {
                    "legacy_plan": oldid,
                    "legacy_decision_fingerprint": desc["decision_fingerprint"],
                    "file_membership_preserved": True,
                    "root_directory_metadata_added": True,
                    "execution_approvals_imported": False,
                }
            )
            store.db.execute(
                "INSERT INTO legacy_refs VALUES (?,?,?,?)",
                ("plan", oldid, migrated["id"], desc["decision_fingerprint"]),
            )
            store.commit()
            plans.append({"legacy_id": oldid, "plan_id": migrated["id"], "reused": False})
        except BaseException:
            store.db.rollback()
            raise
        finally:
            db.close()
    return {
        "inventories": results,
        "plans": plans,
        "notes": notes,
        "old_evidence_modified": False,
        "sources_require_binding": True,
    }


def re_numeric_flag(value):
    return isinstance(value, str) and value.startswith("-") and value[1:].isdigit()
