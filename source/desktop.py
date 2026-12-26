"""Portable desktop bootstrap. Automatic authority is limited to owned control data."""

from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat

from . import recovery, resources, source_media, workspace_access, workspace_budget, write_access
from .application import Application
from .schema import SCHEMA_VERSION, database_bytes
from .store import Store, config_directory, platform_workspace
from .util import (
    APP_ID,
    Problem,
    canonical,
    disjoint,
    fsync_dir,
    is_link,
    json_read,
    locked,
    no_links,
    require,
    root_identity,
)

MARKER = ".desktop-workspace.json"
FORMAT = "ArchivistDesktopWorkspace/1"
LOCAL_DRIVERS = frozenset({"ext4", "ext3", "ext2", "xfs", "btrfs", "apfs", "zfs", "tmpfs"})


def candidate(explicit=None):
    """Path provenance matters even when two candidates have the same spelling."""
    if explicit is not None:
        return Path(explicit).expanduser(), "explicit"
    if os.environ.get("ARCHIVIST_WORKSPACE"):
        return Path(os.environ["ARCHIVIST_WORKSPACE"]).expanduser(), "environment"
    config = config_directory() / "launcher.json"
    if os.path.lexists(config):
        try:
            config = no_links(config)
            info = config.lstat()
            require(
                stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                "WORKSPACE_CONFIG",
                "Invalid launcher preference file",
            )
            data = json_read(config, 16384)
            require(isinstance(data, dict), "WORKSPACE_CONFIG", "Invalid launcher preference")
            path = data.get("workspace")
            require(
                isinstance(path, str) and Path(path).is_absolute(),
                "WORKSPACE_CONFIG",
                "Invalid remembered workspace",
            )
            return Path(path), "remembered"
        except (Problem, OSError, ValueError):
            return platform_workspace(), "invalid remembered preference"
    return platform_workspace(), "platform default"


def _private_chain(root):
    # Windows ACLs cannot be established from st_mode. Keep explicit review
    # there until a native ownership/ACL implementation has been qualified.
    require(
        os.name == "posix",
        "DESKTOP_PRIVACY",
        "Automatic control storage requires verified private-directory permissions on this host",
    )
    require(root.is_absolute(), "DESKTOP_LOCATION", "The platform data path must be absolute")
    root = no_links(root, missing_ok=True)
    uid = os.geteuid()
    for path in reversed([root, *root.parents]):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        require(
            stat.S_ISDIR(info.st_mode) and info.st_uid in (0, uid),
            "DESKTOP_PRIVACY",
            "Control path parentage is not owned by this account or system",
            path=str(path),
        )
        shared = info.st_mode & 0o022
        sticky = info.st_mode & stat.S_ISVTX and info.st_uid == 0 and path != root
        require(
            not shared or sticky,
            "DESKTOP_PRIVACY",
            "Control location has a writable shared ancestor",
            path=str(path),
        )
        if path == root:
            require(
                info.st_uid == uid and not info.st_mode & 0o077,
                "DESKTOP_PRIVACY",
                "Control directory is not private to this account",
                path=str(path),
            )
    return root


def _regular(path):
    value = path.lstat()
    require(
        not is_link(value)
        and stat.S_ISREG(value.st_mode)
        and value.st_nlink == 1
        and value.st_uid == os.geteuid(),
        "DESKTOP_OWNERSHIP",
        "Unexpected control file type or owner",
        path=str(path),
    )
    return value


def _collection(root):
    path = root / "workspace.sqlite"
    before = _regular(path)
    # No WAL or hot rollback journal can be ignored to establish identity.
    # immutable mode never creates a SQLite journal or shared-memory file.
    for suffix in ("-wal", "-journal", "-shm"):
        sidecar = root / ("workspace.sqlite" + suffix)
        if os.path.lexists(sidecar):
            _regular(sidecar)
            require(
                False,
                "DESKTOP_RECONCILE",
                "Existing database sidecars need explicit workspace review",
                path=str(sidecar),
            )
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        require(
            db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
            and db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION,
            "WORKSPACE_VERSION",
            "The default workspace needs explicit version review",
        )
        row = db.execute("SELECT value FROM meta WHERE key='collection_id'").fetchone()
        require(
            row and isinstance(row[0], str) and row[0],
            "DESKTOP_OWNERSHIP",
            "The default workspace has no collection identity",
        )
        require(
            db.execute("SELECT 1 FROM jobs WHERE state IN ('QUEUED','RUNNING') LIMIT 1").fetchone()
            is None,
            "DESKTOP_RECONCILE",
            "Outstanding jobs need explicit reconciliation; startup will not adopt them",
        )
    after = _regular(path)
    require(
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
        "DESKTOP_CHANGED",
        "The workspace changed during read-only inspection",
    )
    return row[0]


def _identity(root, collection):
    return {"format": FORMAT, "root": root_identity(root), "collection": collection}


def _startup_bytes(root, storage, *, fresh):
    """Estimate new allocation only. Reopening never duplicates the catalogue."""
    ancestor = Path(storage["existing_ancestor"])
    unit, _ = recovery.allocation_unit(ancestor)
    schema = entries = 0
    if fresh:
        # Use the same schema and SQLite build, including automatically created
        # indexes. Close this empty probe before opening the on-disk store.
        try:
            allowance = min(resources.ADDRESSABLE, resources.window(fresh=True).database)
            with Store.in_memory(allowance) as probe:
                schema = database_bytes(probe.db)
        except MemoryError as exc:
            raise Problem(
                "DESKTOP_SPACE", "Cannot measure the initial workspace in memory"
            ) from exc
        # New parent directories, two locks and the ownership record.
        entries = len(root.relative_to(ancestor).parts) + 3
    return (
        recovery.allocated_bytes(schema, unit)
        + recovery.allocated_bytes(workspace_budget.bookkeeping(schema), unit)
        + entries * unit
    )


def open_default_tasks(path):
    """Return one coordinator only after strict, local, version-specific checks.

    A partial creation is deliberately not recognised on the next launch.
    Never erase or repair an unexpected default. A caller can offer review.
    """
    from .jobs import Coordinator

    require(
        path == platform_workspace(),
        "DESKTOP_LOCATION",
        "Only the OS default can be automatically opened",
    )
    root = _private_chain(path)
    require(
        disjoint(root, Path(__file__).resolve().parent.parent),
        "DESKTOP_LOCATION",
        "Keep the control workspace away from the program directory",
    )
    review = workspace_access.review(root)
    storage = review["storage_inspection"]
    require(
        storage["read_only"] is False and storage["filesystem"]["driver"] in LOCAL_DRIVERS,
        "DESKTOP_STORAGE",
        "Default storage is not a verified local random-access filesystem",
    )
    fresh = not root.exists()
    needed = _startup_bytes(root, storage, fresh=fresh)
    require(
        storage["free_bytes"] >= needed,
        "DESKTOP_SPACE",
        f"Starting the default workspace needs about {needed:,} bytes. "
        f"Only {storage['free_bytes']:,} bytes are available.",
        estimated_bytes=needed,
        free_bytes=storage["free_bytes"],
    )
    if not fresh:
        marker = root / MARKER
        _regular(marker)
        require(
            json_read(marker, 4096) == _identity(root, _collection(root)),
            "DESKTOP_OWNERSHIP",
            "Existing default is not the recognised desktop workspace",
        )
        # Source protection, where present, has already been checked in review.
        require(
            source_media.read(root) == review["source_protection"],
            "DESKTOP_CHANGED",
            "Source protection changed during startup",
        )
    else:
        with write_access.authorized_scope(review, review["approval"]):
            root.parent.mkdir(parents=True, exist_ok=True)
            _private_chain(root)
            root.mkdir(mode=0o700, exist_ok=False)
            fsync_dir(root.parent)
        root = _private_chain(root)
        review = workspace_access.review(root)

    # The established job lease spans the whole server lifetime. A competing
    # desktop must not initialise an existing store before discovering it is busy.
    if not fresh:
        for name in (".jobs.lock", ".writer.lock"):
            require(
                _regular(root / name).st_size > 0,
                "DESKTOP_RECONCILE",
                "An existing control lock needs explicit review",
                path=str(root / name),
            )
    ownership = locked(root / ".jobs.lock")
    with write_access.authorized_scope(review, review["approval"]):
        ownership.__enter__()
    try:
        if not fresh:
            with write_access.authorized_scope(review, review["approval"]):
                writer = locked(root / ".writer.lock")
                writer.__enter__()
        try:
            if not fresh:
                require(
                    json_read(root / MARKER, 4096) == _identity(root, _collection(root)),
                    "DESKTOP_CHANGED",
                    "Default workspace changed before opening",
                )
            app = Application(root, workspace_approval=review["approval"], allow_migration=False)
        finally:
            if not fresh:
                writer.__exit__(None, None, None)
        if fresh:
            record = _identity(root, _collection(root))
            with workspace_access.scope(root):
                with (root / MARKER).open("xb") as stream:
                    stream.write(canonical(record) + b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                fsync_dir(root)
        tasks = Coordinator(app, ownership=ownership)
    except BaseException:
        ownership.__exit__(None, None, None)
        raise
    return tasks


def launch(workspace=None, *, protected_sources=None, port=8765, open_browser=True):
    from .web import serve

    if workspace is not None or protected_sources is not None:
        return serve(
            None,
            workspace=workspace,
            port=port,
            open_browser=open_browser,
            **({"protected_sources": protected_sources} if protected_sources is not None else {}),
        )
    path, origin = candidate()
    if origin != "platform default":
        return serve(
            None,
            workspace=path,
            port=port,
            open_browser=open_browser,
            startup_notice="Workspace origin: " + origin + ". Review before opening.",
        )
    return serve(None, workspace=path, port=port, open_browser=open_browser, auto_default=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Open the local Archivist desktop")
    parser.add_argument("--workspace")
    parser.add_argument("--protect-source", action="append", dest="protected_sources")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        launch(
            args.workspace,
            protected_sources=args.protected_sources,
            port=args.port,
            open_browser=not args.no_browser,
        )
    except (Problem, OSError, sqlite3.Error) as exc:
        parser.exit(2, str(exc) + "\n")
