"""Explicit whole-set staging quarantine and separately reviewed reclamation.

The caller owns the workspace writer lock. Automatic eviction is deliberately
absent. Freshly verified replicas qualify observed filesystem diversity, not
independent controllers, power supplies, buildings or physical tape retention.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path

from . import (
    artifacts,
    build_rebind,
    catalogue_format,
    destinations,
    ltfs_lifecycle,
    recovery,
    replicas,
    storage_capabilities,
)
from .compat import configure_sqlite
from .progress import Progress
from .util import (
    atomic_json,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    hash_file,
    json_read,
    locked,
    no_links,
    now,
    require,
    root_identity,
)

FORMAT = "ArchivistStagingRetirement/1"
MAX_OBJECTS = 25000
PATH_ARGUMENTS = frozenset(
    (
        "path",
        "root",
        "bundle",
        "bundles",
        "input",
        "output",
        "image",
        "images",
        "device",
        "target",
        "sets",
        "archives",
    )
)
SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE objects(name TEXT PRIMARY KEY,kind TEXT NOT NULL,bytes INTEGER NOT NULL,
 sha256 TEXT,identity TEXT NOT NULL,state TEXT NOT NULL
 CHECK(state IN ('PRESENT','PENDING_DELETE','DELETED')));
"""


def _json(value):
    return canonical(value).decode("utf-8")


def _domain(path):
    report = storage_capabilities.inspect_path(path, "staging")
    require(report["read_only"] is not True, "RETENTION_READ_ONLY", "Staging is read-only")
    require(
        "ltfs" not in str(report["filesystem"].get("driver") or "").lower(),
        "RETENTION_LTFS",
        "Only ordinary disk staging can be reclaimed",
    )
    return storage_capabilities.capacity_domain(report)


def _mount(path):
    if sys.platform.startswith("linux"):
        return recovery._linux_mount_identity(path)[0]
    return None


def _file_identity(path, kind):
    path = no_links(path)
    value = path.lstat()
    require(
        (kind == "directory" and stat.S_ISDIR(value.st_mode))
        or (kind == "file" and stat.S_ISREG(value.st_mode) and value.st_nlink == 1),
        "RETENTION_OBJECT",
        "Retirement requires ordinary directories and single-link files",
        path=str(path),
    )
    return root_identity(path), value.st_size


def _windows_change_time(descriptor):
    import ctypes
    import msvcrt

    class FileBasicInfo(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_int64)
            for name in ("CreationTime", "LastAccessTime", "LastWriteTime", "ChangeTime")
        ] + [("FileAttributes", ctypes.c_uint32)]

    query = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    query.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    query.restype = ctypes.c_int
    information = FileBasicInfo()
    # FileBasicInfo = 0. Keep native 100-nanosecond ticks for equality checks.
    if not query(
        msvcrt.get_osfhandle(descriptor), 0, ctypes.byref(information), ctypes.sizeof(information)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return information.ChangeTime


def _hash_observation(path):
    value = no_links(path).stat()
    require(stat.S_ISREG(value.st_mode), "RETENTION_OBJECT", "Expected an ordinary retention file")
    # Legacy Windows fstat and newer pathname st_ctime can expose birth time.
    # Observe native ChangeTime too, and close before any progress callback.
    with recovery.native_owner(path) as descriptor:
        value = os.fstat(descriptor)
        require(
            stat.S_ISREG(value.st_mode) and value.st_nlink == 1,
            "RETENTION_OBJECT",
            "Retention hashing requires an ordinary single-link file",
        )
        observed = {"bytes": value.st_size, "identity": recovery._native_owner_signature(value)}
        if sys.platform == "win32":
            observed["windows_change_time"] = _windows_change_time(descriptor)
        return observed


class _ProofProgress:
    """Expose live counters and shared stop flags without invoking caller hooks.

    Final content verification must not call an observer, a control poller or a
    Progress subclass that could change bytes already read. The coordinator and
    console heartbeat still observe the original state. Durable stop acceptance
    sets its shared events independently of this worker's control poller.
    """

    def __init__(self, progress):
        self.parent = progress.parent if isinstance(progress, _ProofProgress) else progress
        self.job_id = self.parent.job_id
        self.stop = Progress()
        self.stop.cancelled = self.parent.cancelled
        self.stop.paused = self.parent.paused

    def check(self):
        try:
            self.stop.check()
        finally:
            with self.parent.lock:
                self.parent.checked = self.stop.checked

    def phase(self, name, total=None, unit="items", force=False):
        self.check()
        parent = self.parent
        with parent.lock:
            parent.name, parent.done, parent.total, parent.unit = name, 0, total, unit
            parent.path = ""
            parent.phase_started = parent.changed = time.monotonic()
            parent.samples.clear()
            parent.samples.append((parent.changed, 0))
            parent.events.append(
                {
                    "time": now(),
                    "level": "INFO",
                    "code": "PHASE",
                    "phase": name,
                    "total": total,
                    "unit": unit,
                }
            )

    def update(self, done, path=""):
        self.check()
        parent = self.parent
        with parent.lock:
            if done != parent.done:
                parent.changed = time.monotonic()
                parent.samples.append((parent.changed, done))
            parent.done, parent.path = done, path

    def advance(self, amount, path=""):
        with self.parent.lock:
            self.update(self.parent.done + amount, path)


def _verify_hash(path, before, expected, progress, error="RETENTION_CHANGED"):
    # One additional bounded read proves actual bytes, including on filesystems
    # whose timestamps can be restored, coalesce or remain unchanged after writes.
    # Any final caller phase/update hooks run before the path check and read.
    progress.phase("Verify retention file", before["bytes"], "bytes", force=False)
    progress.update(0, str(path))
    message = (
        "Replica control file changed during retirement verification"
        if error == "RETENTION_REPLICA"
        else "Retention file changed during content verification"
    )
    require(_hash_observation(path) == before, error, message, path=str(path))
    actual = hash_file(path, _ProofProgress(progress))
    require(
        _hash_observation(path) == before and actual == expected,
        error,
        message,
        path=str(path),
    )


def _hash_file(path, progress, observations=None):
    # These hashes follow recovery phases with different objects and totals.
    # Reset the live counter even for empty files, without forcing a durable
    # checkpoint for each small metadata object. Progress/control callbacks can
    # replace a path, including with a link or FIFO: recheck before opening it.
    before = _hash_observation(path)
    progress.phase("Hash retention file", before["bytes"], "bytes", force=False)
    progress.update(0, str(path))
    require(
        _hash_observation(path) == before,
        "RETENTION_CHANGED",
        "Retention file changed before hashing",
        path=str(path),
    )
    result = hash_file(path, progress)
    require(
        _hash_observation(path) == before,
        "RETENTION_CHANGED",
        "Retention file changed during hashing",
        path=str(path),
    )
    if observations is not None:
        # A group defers its second pass until every cooperative callback has
        # finished, so a later file cannot invalidate an earlier file's proof.
        observations.append((path, before, result))
    else:
        _verify_hash(path, before, result, progress)
    return result


def _boundaries(store, *paths):
    for path in paths:
        destinations.destination_boundaries(store, path)


def _dependent_jobs(store, build_id, plan_id, paths, progress):
    batches = store.rows(
        "SELECT i.batch_id,i.ordinal,i.state FROM archive_batch_items i "
        "JOIN archive_batches b ON b.id=i.batch_id WHERE i.source_build_id=? "
        "AND i.state IN ('PENDING','RUNNING','WAITING','INTERRUPTED','FAILED') "
        "AND b.local_authority=1 AND b.state NOT IN ('COMPLETE','CANCELLED') "
        "ORDER BY i.batch_id,i.ordinal LIMIT 101",
        (build_id,),
    )
    require(
        not batches,
        "RETENTION_BATCH_PINNED",
        "An unfinished archive batch still needs this staging set; complete or explicitly cancel it first",
        batch_items=batches[:100],
        additional_items_omitted=len(batches) > 100,
    )
    blockers = []
    current = getattr(progress, "job_id", None)
    for job in store.rows(
        "SELECT id,action,arguments,state FROM jobs WHERE state IN "
        "('QUEUED','RUNNING','PAUSED','WAITING','INTERRUPTED')"
    ):
        args = json.loads(job["arguments"])
        if (
            job["id"] == current
            and job["action"] in ("preflight_staging_retire", "staging_retire")
            and args.get("build_id") == build_id
        ):
            continue
        values, relative_paths = [], []
        pending = [("", args)]
        while pending:
            key, item = pending.pop()
            if isinstance(item, dict):
                pending.extend(item.items())
            elif isinstance(item, list):
                pending.extend((key, value) for value in item)
            elif isinstance(item, str):
                values.append(item)
                if key in PATH_ARGUMENTS and item and not os.path.isabs(item):
                    relative_paths.append(item)
        # Older durable jobs do not freeze their execution cwd. A relative path
        # can become this staging set when a later runner starts elsewhere, so
        # unresolved relative path inputs conservatively pin reclamation.
        dependent = bool(relative_paths) or build_id in values or plan_id in values
        for value in values:
            if dependent:
                break
            if os.path.isabs(value):
                dependent = any(not disjoint(Path(value), path) for path in paths)
        if dependent:
            blockers.append(
                {
                    **{key: job[key] for key in ("id", "action", "state")},
                    "relative_paths": relative_paths[:20],
                }
            )
        progress.check()
    require(
        not blockers,
        "RETENTION_BUSY",
        "Queued or resumable work still depends on this staging set",
        jobs=blockers[:100],
    )


def _reservation_pins(store, plan_id, original):
    pins = [
        row["id"]
        for row in store.rows(
            "SELECT id,detail FROM staging_reservations WHERE plan_id=? AND state IN ('RESERVED','BUILDING','FAILED')",
            (plan_id,),
        )
        if json.loads(row["detail"]).get("root") == str(original)
    ]
    require(
        not pins,
        "RETENTION_PINNED",
        "Resolve or explicitly release unfinished staging reservations before retirement",
        reservation_ids=pins[:100],
    )


def _journal_path(row):
    detail = json.loads(row["detail"])
    if detail.get("retirement_journal"):
        return no_links(Path(detail["retirement_journal"]), missing_ok=True)
    root = no_links(Path(row["path"]), missing_ok=True)
    generation = str(detail.get("catalogue_sha256") or "unanchored")[:16]
    return root.with_name("." + root.name + ".archivist-retire-" + row["id"] + "-" + generation)


@contextlib.contextmanager
def _db(folder, read_only=True, create=False):
    from . import write_access

    path = no_links(folder / "inventory.sqlite", missing_ok=create)
    if path.exists():
        _file_identity(path, "file")
    db = (
        write_access.connect_immutable(path, timeout=2)
        if read_only
        else sqlite3.connect(str(path), timeout=2)
    )
    try:
        db.row_factory = sqlite3.Row
        configure_sqlite(db, read_only=read_only)
        if create:
            db.execute("PRAGMA journal_mode=DELETE")
            db.executescript(SCHEMA)
            db.execute("PRAGMA user_version=1")
            db.commit()
        require(
            db.execute("PRAGMA user_version").fetchone()[0] == 1,
            "RETENTION_JOURNAL",
            "Unknown retirement journal schema",
        )
        require(
            not db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('trigger','view') "
                "OR UPPER(sql) LIKE 'CREATE VIRTUAL%'"
            ).fetchone(),
            "RETENTION_JOURNAL",
            "Executable retirement journal schema is not accepted",
        )
        if not read_only:
            db.execute("PRAGMA synchronous=FULL")
            require(
                db.execute("PRAGMA synchronous").fetchone()[0] == 2,
                "RETENTION_DURABILITY",
                "Retirement journal requires FULL synchronization",
            )
        yield db
    finally:
        db.close()


def _state(db):
    return {row["key"]: row["value"] for row in db.execute("SELECT * FROM meta")}


def _set_state(db, **values):
    db.executemany(
        "INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        [(key, str(value)) for key, value in values.items()],
    )
    db.commit()


def _inventory_digest(rows):
    h = hashlib.sha256()
    for row in sorted(rows, key=lambda item: item["name"]):
        h.update(
            canonical({key: row[key] for key in ("name", "kind", "bytes", "sha256", "identity")})
        )
        h.update(b"\n")
    return h.hexdigest()


def _tree(root, rows, identity, mount, progress, *, partial=False, root_state="PRESENT"):
    if not root.exists():
        require(
            partial
            and root_state in ("PENDING_DELETE", "DELETED")
            and all(row["state"] == "DELETED" for row in rows),
            "RETENTION_MISSING",
            "The owned staging tree disappeared without a deletion record",
        )
        return
    require(
        root_identity(no_links(root)) == identity and _mount(root) == mount,
        "RETENTION_IDENTITY",
        "Retired staging identity or mount changed",
    )
    expected = {row["name"]: row for row in rows}
    seen = set()
    pending = [root]
    while pending:
        parent = pending.pop()
        with os.scandir(parent) as entries:
            for entry in entries:
                progress.check()
                path = no_links(Path(entry.path))
                name = path.relative_to(root).as_posix()
                row = expected.get(name)
                require(
                    row is not None and row["state"] != "DELETED",
                    "RETENTION_FOREIGN",
                    "An unknown or recreated object was retained",
                    path=name,
                )
                observed, size = _file_identity(path, row["kind"])
                require(
                    observed == json.loads(row["identity"])
                    and (row["kind"] != "file" or size == row["bytes"]),
                    "RETENTION_CHANGED",
                    "A retirement object changed; it was retained",
                    path=name,
                )
                if row["kind"] == "directory":
                    require(
                        _mount(path) == mount,
                        "RETENTION_MOUNT",
                        "Nested mount cannot be reclaimed",
                        path=name,
                    )
                    pending.append(path)
                seen.add(name)
    for name, row in expected.items():
        require(
            name in seen or (partial and row["state"] in ("PENDING_DELETE", "DELETED")),
            "RETENTION_MISSING",
            "An owned object disappeared without a deletion record",
            path=name,
        )


def _journal_index(index):
    """Keep the complete reference binding after a staged root is moved."""
    if not isinstance(index["packages"], recovery.PackagePages):
        return index
    header = dict(index)
    refs = header.pop("packages")
    header["retained_package_count"] = len(refs)
    header["retained_packages_sha256"] = catalogue_format.selection_digest({"packages": refs})
    return header


def _same_packages(index, expected):
    refs = index["packages"]
    if "packages" in expected:

        def ordered(items):
            return sorted(items, key=lambda item: item["package_id"])

        return ordered(refs) == ordered(expected["packages"])
    return (
        expected.get("catalogue_layout") == recovery.PAGED_CATALOGUE
        and isinstance(refs, recovery.PackagePages)
        and expected.get("retained_package_count") == len(refs)
        and expected.get("retained_packages_sha256")
        == catalogue_format.selection_digest({"packages": refs})
    )


def _initial(store, row, progress):
    root = no_links(Path(row["path"]))
    require(
        row["state"] in ("COMPLETE", "PARTIAL_PLAN"),
        "RETENTION_BUILD",
        "Only a completed owned staging set can be retired",
    )
    build_rebind.require_idle(store, row["id"])
    build_rebind.preflight(store, row["id"], str(root), progress)
    marker = json_read(no_links(root / "BUILD.json"))
    artifacts.check_staging_location(marker["staging_location"])
    kit = recovery.validate_kit(root, progress=progress.recovery_callback())
    index = kit["index"]
    require(
        len(kit["files"]) + 2 <= MAX_OBJECTS,
        "RETENTION_LIMIT",
        "Staging set exceeds the bounded retirement inventory",
    )
    expected = {name: {"sha256": sha, "bytes": None} for name, sha in kit["files"].items()}
    expected.update(
        {
            name: {"sha256": _hash_file(root / name, progress), "bytes": None}
            for name in ("BUILD.json", "SHA256SUMS")
        }
    )
    for ref in index["packages"]:
        receipt, _, _ = recovery.validate_receipt(
            root, ref, progress.recovery_callback(), hash_payload=False
        )
        for item in recovery.package_objects(receipt, ref):
            expected[item["path"]] = item
        require(
            len(expected) <= MAX_OBJECTS,
            "RETENTION_LIMIT",
            "Staging set exceeds the bounded retirement inventory",
        )
    rows = {}
    for name, item in expected.items():
        identity, size = _file_identity(root.joinpath(*recovery.parts(name)), "file")
        require(
            item["bytes"] is None or size == item["bytes"],
            "RETENTION_CHANGED",
            "Package length changed",
        )
        rows[name] = {
            "name": name,
            "kind": "file",
            "bytes": size,
            "sha256": item["sha256"],
            "identity": _json(identity),
            "state": "PRESENT",
        }
        parent = Path(name).parent
        while parent != Path("."):
            rel = parent.as_posix()
            if rel not in rows:
                identity, _ = _file_identity(root / parent, "directory")
                rows[rel] = {
                    "name": rel,
                    "kind": "directory",
                    "bytes": 0,
                    "sha256": None,
                    "identity": _json(identity),
                    "state": "PRESENT",
                }
            parent = parent.parent
    require(
        len(rows) <= MAX_OBJECTS, "RETENTION_LIMIT", "Staging object inventory exceeds its bound"
    )
    rows = list(rows.values())
    identity, mount = root_identity(root), _mount(root)
    _tree(root, rows, identity, mount, progress)
    return {
        "format": FORMAT,
        "build_id": row["id"],
        "plan_id": row["plan_id"],
        "original_path": str(root),
        "parent_identity": root_identity(root.parent),
        "root_identity": identity,
        "mount": mount,
        "catalogue_sha256": kit["catalogue_sha256"],
        "index": _journal_index(index),
        "inventory_digest": _inventory_digest(rows),
        "build_record": row,
        "reservation_records": [
            record
            for record in store.rows(
                "SELECT id,created,detail FROM staging_reservations WHERE plan_id=? AND state='VERIFIED'",
                (row["plan_id"],),
            )
            if json.loads(record["detail"]).get("root") == str(root)
        ],
        "capacity_domain": _domain(root),
    }, rows


def _load(folder, row, progress):
    marker_path = no_links(folder / "RETIREMENT.json")
    _file_identity(marker_path, "file")
    marker = json_read(marker_path, recovery.MAX_JSON)
    require(
        marker.get("format") == FORMAT
        and marker.get("build_id") == row["id"]
        and marker.get("journal_identity") == root_identity(folder),
        "RETENTION_JOURNAL",
        "This is not the bound retirement journal",
    )
    original = no_links(Path(marker["original_path"]), missing_ok=True)
    require(
        original.parent == folder.parent
        and root_identity(original.parent) == marker["parent_identity"],
        "RETENTION_IDENTITY",
        "Retirement parent identity changed",
    )
    with _db(folder) as db:
        rows = [
            dict(item)
            for item in db.execute(
                "SELECT * FROM objects ORDER BY name LIMIT ?", (MAX_OBJECTS + 1,)
            )
        ]
        state = _state(db)
    require(
        len(rows) <= MAX_OBJECTS
        and _inventory_digest(rows) == marker["inventory_digest"]
        and state.get("binding") == digest(marker),
        "RETENTION_JOURNAL",
        "Retirement inventory or owner binding changed",
    )
    for item in rows:
        recovery.parts(item["name"])
    require(
        state.get("state") in ("PREPARED", "QUARANTINED", "RESTORED", "RECLAIMING", "RECLAIMED"),
        "RETENTION_JOURNAL",
        "Unknown retirement state",
    )
    quarantine = no_links(folder / "data", missing_ok=True)
    root = quarantine if quarantine.exists() else original
    if state["state"] in ("RECLAIMING", "RECLAIMED"):
        root = quarantine
    _tree(
        root,
        rows,
        marker["root_identity"],
        marker["mount"],
        progress,
        partial=state["state"] in ("RECLAIMING", "RECLAIMED"),
        root_state=state.get("root_state", "PRESENT"),
    )
    return marker, rows, state


def _replica_medium(store, review):
    destination = store.need("destinations", review["destination_id"])
    if destination["kind"] == "ltfs":
        # A read-only remount is a valid retained copy. Its marker, sealed
        # receipt, native volume UUID and lifecycle evidence bind read access;
        # the stale writable attachment is deliberately not rebound here.
        return no_links(Path(review["path"]).parent.parent), ltfs_lifecycle.retention_evidence(
            store, review
        )
    _, medium = destinations.check_destination(store, review["destination_id"])
    return medium, None


def _replica_domain(medium, durability):
    if durability:
        return digest({"ltfs_volume_uuid": durability["observed"]["volume_uuid"]})
    return storage_capabilities.capacity_domain(
        storage_capabilities.inspect_path(medium, "destination")
    )


def _replica_reviews(store, marker, replica_ids, minimum_copies, progress):
    require(
        type(minimum_copies) is int and minimum_copies >= 1,
        "RETENTION_POLICY",
        "Choose a positive minimum count of distinct observed capacity domains",
    )
    require(
        isinstance(replica_ids, (list, tuple))
        and len(replica_ids) > 0
        and all(isinstance(value, str) for value in replica_ids)
        and len(set(replica_ids)) == len(replica_ids),
        "RETENTION_POLICY",
        "Choose distinct recorded replica IDs",
    )
    reviews, domains = [], set()
    expected = marker["index"]
    for ident in sorted(replica_ids):
        review = replicas.preflight(store, ident, progress=progress)
        row = store.one("SELECT * FROM replicas WHERE id=?", (ident,))
        require(row is not None, "RETENTION_REPLICA", "Recorded replica is missing")
        require(
            row["state"] == "COPY_READBACK",
            "RETENTION_REPLICA",
            "Replica has no completed copy receipt",
        )
        medium, durability = _replica_medium(store, review)
        require(
            Path(review["path"]).parent.parent == medium,
            "RETENTION_REPLICA",
            "Replica is not on its current registered medium",
        )
        _, index, _ = recovery.inspect(review["path"], progress=progress.recovery_callback())
        require(
            all(
                index.get(key) == expected.get(key)
                for key in (
                    "build_id",
                    "collection_id",
                    "plan_id",
                    "plan_fingerprint",
                    "sources",
                    "preservation",
                    "parity_percent",
                )
            )
            and _same_packages(index, expected),
            "RETENTION_REPLICA",
            "Replica does not contain this exact complete staged selection",
        )
        domain = _replica_domain(medium, durability)
        require(
            domain != marker["capacity_domain"],
            "RETENTION_COPIES",
            "A replica on the staging filesystem is not an independent capacity domain",
        )
        domains.add(domain)
        reviews.append(
            {
                **review,
                "capacity_domain": domain,
                "copy_identity": root_identity(Path(review["path"])),
                "ltfs_durability": durability,
            }
        )
    require(
        len(domains) >= minimum_copies,
        "RETENTION_COPIES",
        "Too few distinct observed replica capacity domains",
        required=minimum_copies,
        observed=len(domains),
    )
    return reviews, sorted(domains)


def _prepare(store, build_id, action, replica_ids, minimum_copies, progress):
    require(
        isinstance(build_id, str) and re.fullmatch(r"build-[0-9a-f]{16}", build_id),
        "RETENTION_BUILD",
        "Invalid build ID",
    )
    require(
        action in ("retire", "undo", "reclaim"),
        "RETENTION_ACTION",
        "Choose retire, undo or reclaim",
    )
    row = store.need("builds", build_id)
    folder = _journal_path(row)
    if folder.exists():
        marker, rows, state = _load(folder, row, progress)
    else:
        require(
            action == "retire",
            "RETENTION_JOURNAL",
            "Retire the owned set before undo or reclamation",
        )
        marker, rows = _initial(store, row, progress)
        state = {"state": "NEW", "root_state": "PRESENT"}
    original, quarantine = Path(marker["original_path"]), folder / "data"
    _boundaries(store, original, folder)
    _dependent_jobs(store, build_id, marker["plan_id"], (original, folder), progress)
    _reservation_pins(store, marker["plan_id"], original)
    require(
        root_identity(original.parent) == marker["parent_identity"],
        "RETENTION_IDENTITY",
        "Retirement parent changed",
    )
    if action == "undo" or state["state"] in ("NEW", "PREPARED", "RESTORED"):
        require(
            not (original.exists() and quarantine.exists()),
            "RETENTION_CONFLICT",
            "The original staging path is already occupied; it will not be overwritten",
        )
        if original.exists():
            require(
                root_identity(original) == marker["root_identity"],
                "RETENTION_CONFLICT",
                "Original path is occupied by another object",
            )
    if action == "undo":
        require(
            state["state"] not in ("RECLAIMING", "RECLAIMED")
            and all(item["state"] == "PRESENT" for item in rows),
            "RETENTION_IRREVERSIBLE",
            "Reclamation has begun; undo is unavailable",
        )
        reviews, domains, minimum_copies = (
            [],
            [],
            int(state.get("minimum_copies", marker.get("minimum_copies", 0))),
        )
    else:
        require(
            action != "reclaim" or state["state"] in ("QUARANTINED", "RECLAIMING", "RECLAIMED"),
            "RETENTION_STATE",
            "Finish retirement before reclaiming its contents",
        )
        require(
            action != "retire" or state["state"] not in ("RECLAIMING", "RECLAIMED"),
            "RETENTION_IRREVERSIBLE",
            "This set has entered irreversible reclamation",
        )
        require(
            minimum_copies is None
            or (
                type(minimum_copies) is int
                and minimum_copies
                >= int(state.get("minimum_copies", marker.get("minimum_copies", 0)))
            ),
            "RETENTION_POLICY",
            "A pending retirement cannot lower its recorded copy requirement",
        )
        reviews, domains = _replica_reviews(store, marker, replica_ids, minimum_copies, progress)
    bound = {
        "operation": "staging_retire",
        "action": action,
        "build_id": build_id,
        "original_path": str(original),
        "quarantine_path": str(quarantine),
        "journal_path": str(folder),
        "state": state["state"],
        "inventory_digest": marker["inventory_digest"],
        "journal_state_digest": digest(
            {
                "meta": state,
                "objects": [{"name": item["name"], "state": item["state"]} for item in rows],
            }
        ),
        "root_identity": marker["root_identity"],
        "parent_identity": marker["parent_identity"],
        "minimum_copies": minimum_copies,
        "replica_ids": [item["replica_id"] for item in reviews],
        "replicas": reviews,
        "qualifying_capacity_domains": domains,
        "reclaim_bytes": sum(
            item["bytes"] for item in rows if item["kind"] == "file" and item["state"] != "DELETED"
        ),
        "reversible": action != "reclaim",
        "irreversible": action == "reclaim",
        "payload_verified": False,
        "source_deleted": False,
        "automatic_eviction": False,
        "capacity_basis": "File lengths; capacity-domain diversity is not proof of physical failure-domain independence",
    }
    return {**bound, "approval": digest(bound)}, marker, rows, state


def preflight(
    store, build_id, action="retire", replica_ids=None, minimum_copies=None, progress=None
):
    return _prepare(store, build_id, action, replica_ids, minimum_copies, progress or Progress())[0]


def _verify_replicas(store, report, progress):
    results = []
    for item in report["replicas"]:
        progress.check()
        result = replicas.verify(store, item["replica_id"], progress, item["approval"])
        root, _, refs = recovery.inspect(item["path"], progress=progress.recovery_callback())
        for ref in refs:
            receipt, _, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            recovery.sidecar_status(root, receipt, progress.recovery_callback(), required=True)
        results.append(result)
    return results


def _guard_replicas(store, report, progress):
    # Complete payload/sidecar readback runs once per explicit operation. These
    # small repeated checks bind that evidence to the still-attached immutable
    # copies; they do not promise continuous detection of new hardware faults.
    observations = []
    for item in report["replicas"]:
        medium, durability = _replica_medium(store, item)
        root = no_links(Path(item["path"]))
        require(
            root_identity(root) == item["copy_identity"]
            and _hash_file(no_links(root / "REPLICA.json"), progress, observations)
            == item["replica_receipt_sha256"]
            and _hash_file(no_links(root / "ARCHIVE.json"), progress, observations)
            == item["catalogue_sha256"]
            and _replica_domain(medium, durability) == item["capacity_domain"]
            and durability == item.get("ltfs_durability"),
            "RETENTION_REPLICA",
            "Replica identity changed during retirement",
        )
    # A callback for a later copy can replace an earlier checked root or file.
    # Read the small control bytes after every callback. Metadata stamps alone
    # cannot detect every same-length, timestamp-restored content change.
    for item in report["replicas"]:
        require(
            root_identity(no_links(Path(item["path"]))) == item["copy_identity"],
            "RETENTION_REPLICA",
            "Replica root changed during retirement verification",
        )
    proof = _ProofProgress(progress)
    for path, observed, expected in observations:
        _verify_hash(path, observed, expected, proof, "RETENTION_REPLICA")
    for path, observed, _ in observations:
        require(
            _hash_observation(path) == observed,
            "RETENTION_REPLICA",
            "Replica control file changed during retirement verification",
            path=str(path),
        )


def require_available(store, build_id, path=None):
    """Ordinary build/rebind/registration must not reactivate owned quarantine."""
    row = store.one("SELECT * FROM builds WHERE id=?", (build_id,))
    if row is None:
        return
    folder = _journal_path(row)
    if path is not None:
        # Replica archives retain the original build ID. They may be registered
        # after full verification without reactivating the retired staging tree.
        target = no_links(Path(path))
        protected = [no_links(Path(row["path"]), missing_ok=True), folder]
        if folder.exists():
            marker = json_read(no_links(folder / "RETIREMENT.json"), recovery.MAX_JSON)
            require(
                marker.get("format") == FORMAT and marker.get("build_id") == build_id,
                "RETENTION_JOURNAL",
                "The retirement owner record changed",
            )
            protected.append(no_links(Path(marker["original_path"]), missing_ok=True))
        if all(disjoint(target, root) for root in protected):
            return
    require(
        row["state"] not in ("RETIRED", "RECLAIMED"),
        "RETENTION_PENDING",
        "This staging set is retired; use reviewed undo or reclamation",
    )
    if folder.exists():
        with _db(folder) as db:
            state = _state(db)
        require(
            state.get("state") == "RESTORED",
            "RETENTION_PENDING",
            "Reconcile this staging retirement before continuing ordinary work",
        )


def _create_journal(folder, marker, rows, minimum_copies):
    pending = Path(tempfile.mkdtemp(prefix=folder.name + ".initializing-", dir=folder.parent))
    marker = {
        **marker,
        "created": now(),
        "minimum_copies": minimum_copies,
        "journal_identity": root_identity(pending),
    }
    require(
        len(canonical(marker)) < recovery.MAX_JSON,
        "RETENTION_LIMIT",
        "Retirement owner record exceeds its readback bound",
    )
    atomic_json(pending / "RETIREMENT.json", marker)
    with _db(pending, read_only=False, create=True) as db:
        db.executemany(
            "INSERT INTO objects VALUES(?,?,?,?,?,?)",
            [
                (
                    item["name"],
                    item["kind"],
                    item["bytes"],
                    item["sha256"],
                    item["identity"],
                    "PRESENT",
                )
                for item in rows
            ],
        )
        _set_state(
            db,
            state="PREPARED",
            root_state="PRESENT",
            binding=digest(marker),
            minimum_copies=minimum_copies,
        )
    fsync_dir(pending)
    recovery.publish_new(pending, folder)
    fsync_dir(folder.parent)
    return marker


def _catalogue(store, marker, folder, state):
    original, quarantine = marker["original_path"], str(folder / "data")
    restored = state == "RESTORED"
    detail = json.loads(marker["build_record"]["detail"])
    detail["retirement_journal"] = str(folder)
    detail["retirement_state"] = state
    store.db.execute(
        "UPDATE builds SET path=?,state=?,updated=?,detail=? WHERE id=?",
        (
            original if restored else quarantine,
            marker["build_record"]["state"]
            if restored
            else "RECLAIMED"
            if state == "RECLAIMED"
            else "RETIRED",
            now(),
            _json(detail),
            marker["build_id"],
        ),
    )
    store.db.execute(
        "UPDATE artifact_locations SET root=?,state=? WHERE build_id=? AND root IN (?,?)",
        (
            original if restored else quarantine,
            "HISTORICAL" if restored else "RETIRED",
            marker["build_id"],
            original,
            quarantine,
        ),
    )
    for reservation in marker.get("reservation_records", []):
        # Only the exact claims captured before quarantine are released. A later
        # build may already be using the original pathname with new reservations.
        store.db.execute(
            "UPDATE staging_reservations SET state='RELEASED',updated=? WHERE id=? AND created=? AND detail=? AND state='VERIFIED'",
            (now(), reservation["id"], reservation["created"], reservation["detail"]),
        )
    store.commit()


def _check_file(path, item, progress, observations=None):
    identity, size = _file_identity(path, "file")
    require(
        identity == json.loads(item["identity"]) and size == item["bytes"],
        "RETENTION_CHANGED",
        "Owned file identity changed",
    )
    require(
        _hash_file(path, progress, observations) == item["sha256"],
        "RETENTION_CHANGED",
        "Owned file contents changed; it was retained",
        path=item["name"],
    )
    require(
        _file_identity(path, "file")[0] == identity,
        "RETENTION_CHANGED",
        "Owned file changed during checking",
    )


def _guard_owner(store, folder, marker, progress):
    # Dependency scans can invoke cooperative progress/control callbacks. Finish
    # those before the final owner checks so callback-time replacements cannot
    # outlive the last validation before a publication or deletion boundary.
    _dependent_jobs(
        store,
        marker["build_id"],
        marker["plan_id"],
        (Path(marker["original_path"]), folder),
        progress,
    )
    _boundaries(store, Path(marker["original_path"]), folder)
    require(
        root_identity(no_links(folder)) == marker["journal_identity"]
        and root_identity(no_links(folder.parent)) == marker["parent_identity"]
        and _mount(folder) == marker["mount"],
        "RETENTION_IDENTITY",
        "Retirement journal parent or mount changed",
    )
    owner = folder / "RETIREMENT.json"
    _file_identity(owner, "file")
    require(
        json_read(owner, recovery.MAX_JSON) == marker,
        "RETENTION_JOURNAL",
        "Retirement owner record changed",
    )


def _guard_root(root, marker):
    require(
        root_identity(no_links(root)) == marker["root_identity"]
        and _mount(root) == marker["mount"],
        "RETENTION_IDENTITY",
        "Owned staging root or mount changed",
    )


def _guard_member(root, marker, by_name, item, progress, contents=True):
    _guard_root(root, marker)
    path = no_links(root.joinpath(*recovery.parts(item["name"])))
    parent = path.parent
    while parent != root:
        recorded = by_name[parent.relative_to(root).as_posix()]
        require(
            _file_identity(parent, "directory")[0] == json.loads(recorded["identity"])
            and _mount(parent) == marker["mount"],
            "RETENTION_IDENTITY",
            "Owned member ancestor or mount changed",
        )
        parent = parent.parent
    if item["kind"] == "file":
        if contents:
            _check_file(path, item, progress)
        else:
            identity, size = _file_identity(path, "file")
            require(
                identity == json.loads(item["identity"]) and size == item["bytes"],
                "RETENTION_CHANGED",
                "Owned file changed after readback",
            )
    else:
        require(
            _file_identity(path, "directory")[0] == json.loads(item["identity"])
            and _mount(path) == marker["mount"],
            "RETENTION_CHANGED",
            "Owned directory or mount changed",
        )
    _guard_root(root, marker)
    return path


def _reclaim(store, marker, rows, folder, report, db, progress):
    root = folder / "data"
    deleted_bytes, deleted_files = 0, 0
    by_name = {item["name"]: item for item in rows}
    _set_state(db, state="RECLAIMING")
    progress.set_overall(0, len(rows), "reclaimed owned objects")
    ordered = sorted(
        rows,
        key=lambda item: (
            item["kind"] == "directory",
            -len(recovery.parts(item["name"])),
            item["name"],
        ),
    )
    for position, item in enumerate(ordered):
        progress.check()
        if item["state"] == "DELETED":
            continue
        _guard_replicas(store, report, progress)
        _guard_owner(store, folder, marker, progress)
        _guard_root(root, marker)
        path = no_links(root.joinpath(*recovery.parts(item["name"])), missing_ok=True)
        if path.exists():
            db.execute("UPDATE objects SET state='PENDING_DELETE' WHERE name=?", (item["name"],))
            db.commit()
            # A journal commit is an interruption/replacement boundary. Recheck
            # identity, mounts and content after it, immediately before unlink.
            _guard_owner(store, folder, marker, progress)
            _guard_replicas(store, report, progress)
            path = _guard_member(root, marker, by_name, item, progress)
            # No caller hook may invalidate this member's final byte proof.
            # Member callbacks may have changed replica/owner state, so repeat
            # those small checks without invoking another callback before unlink.
            proof = _ProofProgress(progress)
            _guard_replicas(store, report, proof)
            _guard_owner(store, folder, marker, proof)
            path = _guard_member(root, marker, by_name, item, proof, contents=False)
            if item["kind"] == "file":
                path.unlink()
                deleted_bytes += item["bytes"]
                deleted_files += 1
            else:
                path.rmdir()
        else:
            require(
                item["state"] == "PENDING_DELETE",
                "RETENTION_MISSING",
                "File disappeared without pending deletion evidence",
            )
        fsync_dir(path.parent)
        db.execute("UPDATE objects SET state='DELETED' WHERE name=?", (item["name"],))
        db.commit()
        progress.set_overall(position + 1, len(rows), "reclaimed owned objects")
    _set_state(db, root_state="PENDING_DELETE")
    _guard_owner(store, folder, marker, progress)
    _guard_replicas(store, report, progress)
    _guard_owner(store, folder, marker, _ProofProgress(progress))
    if root.exists():
        _guard_root(root, marker)
        root.rmdir()
    fsync_dir(folder)
    _set_state(db, state="RECLAIMED", root_state="DELETED")
    _catalogue(store, marker, folder, "RECLAIMED")
    return deleted_bytes, deleted_files


def run(
    store, build_id, progress, approval, action="retire", replica_ids=None, minimum_copies=None
):
    report, marker, rows, state = _prepare(
        store, build_id, action, replica_ids, minimum_copies, progress
    )
    require(
        report["approval"] == approval,
        "APPROVAL",
        "Staging retirement requires its current review",
        required=report["approval"],
    )
    folder = Path(report["journal_path"])
    original, quarantine = Path(report["original_path"]), Path(report["quarantine_path"])
    deleted_bytes, deleted_files = 0, 0
    verification = _verify_replicas(store, report, progress) if action != "undo" else []
    observations = [] if action in ("retire", "undo") else None
    if state["state"] not in ("RECLAIMING", "RECLAIMED"):
        present = quarantine if quarantine.exists() else original
        recovery.run(present, progress=progress.recovery_callback())
        for item in rows:
            if item["kind"] == "file":
                _check_file(present / item["name"], item, progress, observations)
    if not folder.exists():
        marker = _create_journal(folder, marker, rows, minimum_copies)
    with locked(folder / "RETIREMENT.lock"), _db(folder, read_only=False) as db:
        _guard_replicas(store, report, progress)
        _dependent_jobs(store, build_id, marker["plan_id"], (original, folder), progress)
        if action != "undo":
            _set_state(db, minimum_copies=minimum_copies)
        _guard_owner(store, folder, marker, progress)
        if action in ("retire", "undo"):
            present = quarantine if quarantine.exists() else original
            _tree(present, rows, marker["root_identity"], marker["mount"], progress)
            _guard_owner(store, folder, marker, progress)
            proof = _ProofProgress(progress)
            for path, observed, expected in observations:
                _verify_hash(path, observed, expected, proof)
            _guard_replicas(store, report, proof)
            _guard_owner(store, folder, marker, proof)
            _tree(present, rows, marker["root_identity"], marker["mount"], proof)
            _guard_root(present, marker)
        if action == "retire":
            if not quarantine.exists() and original.exists():
                require(
                    not quarantine.exists() and root_identity(original) == marker["root_identity"],
                    "RETENTION_CONFLICT",
                    "Staging path changed",
                )
                recovery.publish_new(original, quarantine)
            _guard_root(quarantine, marker)
            fsync_dir(original.parent)
            fsync_dir(folder)
            _set_state(db, state="QUARANTINED")
            _catalogue(store, marker, folder, "QUARANTINED")
            result_state = "RETIRED"
        elif action == "undo":
            if quarantine.exists():
                require(
                    not original.exists(),
                    "RETENTION_CONFLICT",
                    "Original path has been reused; undo will not overwrite it",
                )
                recovery.publish_new(quarantine, original)
            _guard_root(original, marker)
            fsync_dir(original.parent)
            fsync_dir(folder)
            _set_state(db, state="RESTORED")
            _catalogue(store, marker, folder, "RESTORED")
            result_state = "RESTORED_STAGING"
        else:
            deleted_bytes, deleted_files = _reclaim(
                store, marker, rows, folder, report, db, progress
            )
            result_state = "RECLAIMED"
    return {
        **report,
        "state": result_state,
        "payload_verified": True,
        "replica_verifications": verification,
        "files_deleted": deleted_files > 0,
        "deleted_file_count": deleted_files,
        "reclaimed_file_bytes": deleted_bytes,
        "source_deleted": False,
        "automatic_eviction": False,
    }
