"""Cooperative control-volume floor and sampled SQLite high-water measurements."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import math
import sqlite3
import shutil
import stat
import time

from . import storage_capabilities
from .compat import configure_sqlite
from .resources import Capacity, SQLITE_PAGE_SIZE
from .util import Problem, add_allocated_bytes

CATALOGUE_FILES = (
    "workspace.sqlite",
    "workspace.sqlite-wal",
    "workspace.sqlite-shm",
    "workspace.sqlite-journal",
)


def available(root):
    return shutil.disk_usage(root).free


disk_claims = Capacity("storage")


def _accounting_pool(report):
    try:
        return storage_capabilities.capacity_domain(report)
    except Problem as exc:
        if exc.code != "STORAGE_POOL_UNKNOWN":
            raise
        # An ordinary single-path operation remains usable without native
        # pool inspection. Never treat two unknown pools as independent.
        return "unresolved"


def staging_claims(store, progress, *, excluding=None):
    """Scan unfinished work once per review. Totals can exceed SQLite SUM's range."""
    query = (
        "SELECT m.capacity_domain,r.bytes FROM staging_reservations r "
        "JOIN staging_members m ON m.pool_id=r.pool_id AND m.volume_id=r.volume_id "
        "WHERE r.state IN ('RESERVED','BUILDING','FAILED')"
    )
    if excluding is not None:
        query += " AND (r.pool_id!=? OR r.plan_id!=?)"
    amounts = {}
    for domain, amount in store.db.execute(query, excluding or ()):
        progress.check()
        amounts[domain] = amounts.get(domain, 0) + amount
    return amounts


def copy_space(report, reserve, claims):
    """Charge future work once to the pool, separately from a folder's quota."""
    domain = _accounting_pool(report)
    pending = disk_claims.pending(domain)
    held = claims.get(domain, 0)
    free = min(report["free_bytes"], available(report["requested_path"]))
    return {
        "observed_free_bytes": max(0, free - reserve - pending - held),
        "pending_write_bytes": pending,
        "staging_reserved_bytes": held,
    }


@contextmanager
def pending_write(root, *, role="workspace", reserve=0, code="IMPORT_SPACE"):
    """Budget future growth only. The filesystem already charges written bytes."""
    report = storage_capabilities.inspect_path(root, role)
    pool = report.get("allocation_pool") or {}
    with disk_claims.claim(_accounting_pool(report)) as claim:

        def update(remaining):
            free = available(root)
            if pool.get("available_bytes") is not None:
                free = min(free, pool["available_bytes"])
            if not claim.resize(remaining + reserve, free):
                raise Problem(
                    code,
                    "Insufficient space for concurrent writes on this volume",
                    remaining=remaining,
                    reserve=reserve,
                    free_bytes=free,
                    path=str(root),
                )

        yield update


def bookkeeping(length):
    """Growing headroom for journal pages and receipts, never a preallocation."""
    return math.isqrt(length * SQLITE_PAGE_SIZE) + SQLITE_PAGE_SIZE


def copy_pages(db, dbpath, check, progress=None):
    """Populate an owned, empty SQLite image and update its outstanding demand."""
    page = db.execute("PRAGMA page_size").fetchone()[0]

    def copied(status, left, total):
        if progress is not None:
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


class WorkspaceBudget:
    """Observe the selected control path only. This is not a storage reservation."""

    def __init__(self, root, reserve):
        self.root = root
        self.reserve = reserve
        self.started = time.monotonic()
        self.next_check = 0.0
        self.failed = False
        self.summary = {
            "reserve_bytes": reserve,
            "samples": 0,
            "minimum_free_bytes": None,
            "peak_catalogue_logical_bytes": 0,
            "peak_catalogue_allocated_bytes": 0,
        }

    def after_commit(self):
        """Sample any final WAL growth. Already committed work stays committed."""
        try:
            self.check(force=True)
        except Problem as stop:
            self.summary["post_commit_warning"] = str(stop)
        return dict(self.summary)

    def check(self, *, force=False):
        now = time.monotonic()
        if self.failed or (not force and now < self.next_check):
            return
        self.next_check = now + 0.5
        try:
            free = available(self.root)
            logical = allocated = 0
            for name in CATALOGUE_FILES:
                try:
                    found = (self.root / name).lstat()
                except FileNotFoundError:
                    # Transient SQLite files can disappear during sampling.
                    continue
                if not stat.S_ISREG(found.st_mode):
                    continue
                logical += found.st_size
                allocated = add_allocated_bytes(allocated, found)
        except OSError as exc:
            self.failed = True
            raise Problem(
                "WORKSPACE_SPACE",
                "Cannot inspect free space on the control volume",
                reason=str(exc),
            ) from exc
        data = self.summary
        if not data["samples"]:
            data["initial_catalogue_logical_bytes"] = logical
        data["last_catalogue_logical_bytes"] = logical
        data["elapsed_ms"] = int((now - self.started) * 1000)
        data["samples"] += 1
        data["minimum_free_bytes"] = (
            free if data["minimum_free_bytes"] is None else min(data["minimum_free_bytes"], free)
        )
        data["peak_catalogue_logical_bytes"] = max(data["peak_catalogue_logical_bytes"], logical)
        data["peak_growth_bytes"] = (
            data["peak_catalogue_logical_bytes"] - data["initial_catalogue_logical_bytes"]
        )
        prior = data["peak_catalogue_allocated_bytes"]
        data["peak_catalogue_allocated_bytes"] = (
            None if allocated is None or prior is None else max(prior, allocated)
        )
        if free <= self.reserve:
            self.failed = True
            raise Problem(
                "WORKSPACE_SPACE",
                "Control volume reached the free-space threshold. Free space before starting a new attempt.",
                free_bytes=free,
                control_space=dict(data),
            )
