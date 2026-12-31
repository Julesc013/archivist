"""One normalized SQLite workspace. No repeated full JSON inventories or trees."""

from __future__ import annotations
import json
from contextlib import contextmanager, closing, suppress
import os
import sqlite3
import sys
from pathlib import Path
from .compat import configure_sqlite, require_runtime, sql_bytes, workspace_journal_mode
from .storage_capabilities import require_role
from .path_cache import PathCache
from .traversal import MAX_PATH_BYTES
from . import (
    issue_schema,
    node_schema,
    owner_schema,
    quantities,
    recovery,
    resources,
    workspace_access,
    write_access,
)
from .schema import (
    EXTRA_SCHEMA,
    MEMBERS_VIEW,
    RANGES_VIEW,
    SCHEMA_VERSION,
    upgrade,
    upgrade_private,
    statements,
)
from .util import APP_ID, Problem, canonical, no_links, now, require, uid, json_read

SCHEMA = (
    """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sources(id TEXT PRIMARY KEY, label TEXT NOT NULL, root TEXT NOT NULL, identity TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE snapshots(id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), state TEXT NOT NULL, backend TEXT NOT NULL, started TEXT NOT NULL, completed TEXT, fingerprint TEXT, provenance TEXT NOT NULL, counts TEXT NOT NULL DEFAULT '{}');
"""
    + node_schema.OBSERVATIONS
    + node_schema.NODES
    + node_schema.INDEXES
    + issue_schema.SCHEMA
    + """
CREATE TABLE plans(id TEXT PRIMARY KEY, label TEXT NOT NULL, created TEXT NOT NULL, policy TEXT NOT NULL, fingerprint TEXT NOT NULL, parent_plan TEXT, state TEXT NOT NULL, counts TEXT NOT NULL, provenance TEXT NOT NULL);
CREATE TABLE plan_sources(plan_id TEXT NOT NULL REFERENCES plans(id), snapshot_id TEXT NOT NULL REFERENCES snapshots(id), namespace TEXT NOT NULL, PRIMARY KEY(plan_id,snapshot_id), UNIQUE(plan_id,namespace));
CREATE TABLE packages(plan_id TEXT NOT NULL REFERENCES plans(id), id TEXT NOT NULL, logical_id TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots(id), kind TEXT NOT NULL, anchor TEXT NOT NULL, reason TEXT NOT NULL, codec TEXT NOT NULL, level INTEGER NOT NULL, logical_bytes INTEGER NOT NULL, estimated_bytes INTEGER NOT NULL, file_count INTEGER NOT NULL, dir_count INTEGER NOT NULL, status TEXT NOT NULL, PRIMARY KEY(plan_id,id));
"""
    + owner_schema.SCHEMA
    + """
CREATE TABLE builds(id TEXT PRIMARY KEY, plan_id TEXT NOT NULL REFERENCES plans(id), path TEXT NOT NULL UNIQUE, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE destinations(id TEXT PRIMARY KEY, label TEXT NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL, identity TEXT NOT NULL, capacity INTEGER, max_file INTEGER, reserve INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE replicas(id TEXT PRIMARY KEY, build_id TEXT, destination_id TEXT, path TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE operations(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, arguments TEXT NOT NULL, result TEXT, error TEXT);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE measurements(id TEXT PRIMARY KEY,plan_id TEXT NOT NULL,package_id TEXT NOT NULL,created TEXT NOT NULL,report TEXT NOT NULL);
CREATE TABLE legacy_refs(kind TEXT NOT NULL, legacy_id TEXT NOT NULL, new_id TEXT NOT NULL, fingerprint TEXT, PRIMARY KEY(kind,legacy_id));
"""
    + EXTRA_SCHEMA
)


def config_directory() -> Path:
    if os.environ.get("ARCHIVIST_CONFIG_HOME"):
        return Path(os.environ["ARCHIVIST_CONFIG_HOME"]).expanduser()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Archivist"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Archivist"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "archivist"


def default_workspace() -> Path:
    if os.environ.get("ARCHIVIST_WORKSPACE"):
        return Path(os.environ["ARCHIVIST_WORKSPACE"]).expanduser()
    config = config_directory() / "launcher.json"
    if config.is_file():
        data = json_read(config, 16384)
        chosen = data.get("workspace")
        require(
            isinstance(chosen, str) and Path(chosen).is_absolute(),
            "WORKSPACE_CONFIG",
            "Invalid remembered workspace; use --workspace to override",
        )
        require(
            (Path(chosen) / "workspace.sqlite").is_file(),
            "WORKSPACE_OFFLINE",
            "The remembered workspace is unavailable; reconnect it or use --workspace PATH",
            path=chosen,
        )
        return Path(chosen)
    return platform_workspace()


def platform_workspace() -> Path:
    """Version-specific OS user data, independent of the launcher preference."""
    if sys.platform == "win32":
        return (
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Archivist" / "v3"
        )
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Archivist/v3"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "archivist" / "v3"


class Store:
    memory_limit = None
    replay_frames = None

    @classmethod
    def in_memory(cls, limit, *, serialised=False, image=None, progress=None):
        """Private project for one exact planning run. Never acquire a disk role."""
        require_runtime()
        require(
            resources.fits_database(limit),
            "RAM_LIMIT",
            "Specify an addressable SQLite page allowance in bytes",
        )
        store = cls.__new__(cls)
        store.root = None
        store.memory_limit = limit
        store.db = sqlite3.connect(":memory:", check_same_thread=not serialised)
        if image is not None:
            try:
                require(
                    len(image) <= limit, "RAM_LIMIT", "The saved database exceeds the RAM allowance"
                )
                # The deserializing VFS has its own growth limit, independent
                # of max_page_count. Edit a normal private database instead.
                with closing(sqlite3.connect(":memory:")) as reader:
                    load = getattr(reader, "deserialize", None)
                    require(
                        callable(load),
                        "RAM_READER",
                        "This SQLite runtime cannot reopen a project in memory. Import the saved file into a new disk workspace.",
                    )
                    load(image)
                    # A mutable buffer transfers ownership from the loader.
                    # Release its pages before allocating the editable copy.
                    if isinstance(image, bytearray):
                        image.clear()
                    configure_sqlite(reader, read_only=True)
                    page = reader.execute("PRAGMA page_size").fetchone()[0]
                    store.db.execute("PRAGMA page_size=" + str(page))
                    store._bound_memory(store.db)

                    def check(status, remaining, total):
                        if progress is not None:
                            progress.check()

                    reader.backup(store.db, pages=256, progress=check)
            except BaseException:
                store.close()
                raise
        store._configure(image is None, False, 0)
        return store

    def _bound_memory(self, db):
        page = db.execute("PRAGMA page_size").fetchone()[0]
        pages = min(self.memory_limit // page, resources.SQLITE_PAGES)
        require(pages > 0, "RAM_LIMIT", "The RAM allowance is smaller than one SQLite page")
        limit = db.execute("PRAGMA max_page_count=" + str(pages)).fetchone()[0]
        require(
            0 < limit <= pages and not db.execute("PRAGMA database_list").fetchone()[2],
            "RAM_LIMIT",
            "SQLite could not confirm the private page bound",
        )
        if db is self.db:
            self.memory_limit = limit * page

    @contextmanager
    def temporary_database(self, prefix):
        if self.memory_limit is None:
            with recovery.temporary_database(prefix, cache=resources.configure_cache) as db:
                yield db
        else:
            with closing(sqlite3.connect(":memory:")) as db:
                configure_sqlite(db)
                self._bound_memory(db)
                yield db

    def __init__(
        self,
        workspace: str | Path,
        create=True,
        *,
        migrate=False,
        busy_timeout=10000,
        workspace_approval=None,
        expected_collection=None,
    ):
        require_runtime()
        require(
            type(busy_timeout) is int and 0 <= busy_timeout <= 60000,
            "SQLITE_TIMEOUT",
            "Invalid SQLite busy timeout",
        )
        create = create and expected_collection is None
        self.root = no_links(Path(workspace), missing_ok=create)
        if create:
            require_role(self.root, "workspace")
        if workspace_approval is not None:
            workspace_access.approve(self.root, workspace_approval)
        with workspace_access.scope(self.root):
            require_role(self.root, "workspace")
            if create:
                self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / "workspace.sqlite"
            new = not path.exists()
            require(not new or create, "WORKSPACE_MISSING", "Workspace database not found")
            require(not path.is_symlink(), "DATABASE_LINK", "Database cannot be a symbolic link")
            timeout = busy_timeout / 1000
            self.db = (
                sqlite3.connect(path, timeout=timeout) if new else self._existing(path, timeout)
            )
            self._configure(new, migrate, busy_timeout, expected_collection)

    @staticmethod
    def _existing(path, timeout):
        # Never re-create a collection if the file vanishes after inspection.
        uri = path.as_uri()
        if path.drive.startswith("\\\\"):
            # Preserve the UNC share in the path, with an empty URI authority.
            uri = uri.replace("file://", "file:////", 1)
        try:
            return write_access.connect_uri(uri + "?mode=rw", timeout=timeout)
        except sqlite3.OperationalError:
            require(path.exists(), "WORKSPACE_MISSING", "Workspace database not found")
            raise

    def _configure(self, new, migrate, busy_timeout, expected_collection=None):
        try:
            self.db.row_factory = sqlite3.Row
            configure_sqlite(self.db)
            if self.memory_limit is not None:
                self._bound_memory(self.db)
                # A private project is saved as a complete SQLite image, including
                # free space left by compacted draft ranges. Zero deleted records
                # as pages are reused. Do not add writes to disk workspaces.
                self.db.execute("PRAGMA secure_delete=ON")
            self.db.execute("PRAGMA busy_timeout=" + str(busy_timeout))
            self.db.execute("PRAGMA temp_store=MEMORY")
            # SQLite takes a KiB hint per connection and grows on demand.
            self._cache_kib = resources.configure_cache(self.db)
            if new:
                # Publish schema, version and identity in one durable transaction.
                # executescript without BEGIN commits each DDL statement separately.
                self.db.execute("PRAGMA synchronous=FULL")
                require(
                    self.db.execute("PRAGMA synchronous").fetchone()[0] == 2,
                    "SQLITE_DURABILITY",
                    "SQLite did not confirm FULL synchronization",
                )
                self.db.execute("BEGIN IMMEDIATE")
                for statement in statements(SCHEMA):
                    self.db.execute(statement)
                self.db.execute(f"PRAGMA application_id={APP_ID}")
                self.db.execute("PRAGMA user_version=" + str(SCHEMA_VERSION))
                self.db.execute("INSERT INTO meta VALUES ('collection_id',?)", (uid("collection"),))
                self.db.execute("INSERT INTO meta VALUES ('created',?)", (now(),))
                self.db.commit()
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            require(
                self.db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
                and 1 <= version <= SCHEMA_VERSION,
                "WORKSPACE_VERSION",
                "Not a supported workspace; import an evidence bundle or use explicit migration for older evidence",
            )
            row = self.db.execute("SELECT value FROM meta WHERE key='collection_id'").fetchone()
            require(
                row and isinstance(row[0], str) and row[0],
                "WORKSPACE_VERSION",
                "Missing collection identity",
            )
            self.collection_id = row[0]
            require(
                expected_collection is None or expected_collection == self.collection_id,
                "WORKSPACE_CHANGED",
                "This workspace contains a different collection. Check the disk and reopen the intended workspace.",
            )
            if 9 <= version < SCHEMA_VERSION and self.memory_limit is not None:
                upgrade_private(self.db)
            elif version < SCHEMA_VERSION:
                require(
                    migrate,
                    "WORKSPACE_MIGRATION",
                    "This workspace needs a backed-up upgrade; open it through Archivist first",
                )
                upgrade(self.db, self.root, version)
            self.db.create_aggregate("ap2_sum", 1, quantities.ByteSum)
            owner_schema.register(self.db)
            self.db.execute(node_schema.VIEW)
            self.db.execute(issue_schema.VIEW)
            self.db.execute("CREATE TEMP VIEW owned_ranges AS " + owner_schema.RANGES)
            self.db.execute(owner_schema.VIEW)
            self.db.execute(RANGES_VIEW)
            self.db.execute(MEMBERS_VIEW)
            wanted_mode = "memory" if self.memory_limit is not None else workspace_journal_mode()
            mode = self.db.execute("PRAGMA journal_mode").fetchone()
            if not mode or str(mode[0]).lower() != wanted_mode:
                mode = self.db.execute("PRAGMA journal_mode=" + wanted_mode).fetchone()
            require(
                mode and str(mode[0]).lower() == wanted_mode,
                "SQLITE_JOURNAL",
                "Workspace filesystem/runtime did not enable the required safe journal mode",
                expected=wanted_mode,
            )
            self.db.execute("PRAGMA synchronous=FULL")
            require(
                self.db.execute("PRAGMA synchronous").fetchone()[0] == 2,
                "SQLITE_DURABILITY",
                "SQLite did not confirm FULL synchronization",
            )
        except BaseException as exc:
            try:
                self.close()
            except BaseException as cleanup:
                raise exc from cleanup
            raise
        self._paths: PathCache[int, str] = PathCache()

    def release_caches(self):
        """Drop derived paths and ask SQLite to release unpinned pages when idle."""
        self._paths.clear()
        with suppress(sqlite3.Error, MemoryError):
            if not self.db.in_transaction:
                self.db.execute("PRAGMA shrink_memory")

    def close(self):
        if hasattr(self, "_paths"):
            self._paths.clear()
        self.replay_frames = None
        self.db.close()
        if self.memory_limit is not None:
            resources.release_unused_memory()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def commit(self):
        self.db.commit()
        # A scan can run for hours on one connection. Only adjust at idle
        # boundaries, outside SQLite callbacks. A cache hint must never turn a
        # successful commit into a reported failure.
        with suppress(sqlite3.Error, MemoryError, OSError, OverflowError):
            before = self._cache_kib
            self._cache_kib = resources.configure_cache(self.db, before)
            if self._cache_kib < before:
                self.release_caches()

    def issue(self, snapshot, path, code, detail="", severity="warning", node_id=None):
        issue_schema.append(self.db, snapshot, node_id, path, severity, code, str(detail))

    def one(self, sql, args=()):
        r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def rows(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args)]

    @contextmanager
    def read_snapshot(self):
        """Keep stored byte counts and the rows they describe in the same snapshot."""
        self.db.execute("SAVEPOINT read_snapshot")
        try:
            yield
        finally:
            self.db.execute("RELEASE read_snapshot")

    def operation_page(self, limit, offset, *, replica_id=None, batch_bounds=None):
        """Read journal entries in order. Prefer arguments to potentially large reports."""
        source, order, args = "operations o", "o.created DESC,o.rowid DESC", ()
        if replica_id is not None:
            source = (
                "replica_verification_events e JOIN operations o ON o.id=e.operation_id "
                "WHERE e.replica_id=?"
            )
            order, args = "e.created DESC,e.rowid DESC", (replica_id,)
        elif batch_bounds is not None:
            source = "operations o WHERE o.id>=? AND o.id<?"
            order, args = "o.created DESC,o.id DESC", batch_bounds

        remaining = resources.window(fresh=True).queue
        with self.read_snapshot():
            rows = self.rows(
                "SELECT o.id,o.kind,o.state,o.created,o.updated,"
                f"{sql_bytes('o.arguments')} AS arg_bytes,"
                f"COALESCE({sql_bytes('o.result')},0)+COALESCE({sql_bytes('o.error')},0) AS data_bytes "
                f"FROM {source} ORDER BY {order} LIMIT ? OFFSET ?",
                (*args, limit, offset),
            )
            total = None
            if args:
                total = self.db.execute(f"SELECT COUNT(*) FROM {source}", args).fetchone()[0]
            for row in rows:
                size = row.pop("arg_bytes")
                row["arguments"] = row["result"] = row["error"] = None
                if size > remaining:
                    row["details_omitted"] = True
                else:
                    remaining -= size
            for row in rows:
                size = row.pop("data_bytes")
                if row.get("details_omitted"):
                    continue
                columns = "arguments"
                if size <= remaining:
                    remaining -= size
                    columns += ",result,error"
                else:
                    row["details_omitted"] = True
                values = self.one(f"SELECT {columns} FROM operations WHERE id=?", (row["id"],))
                for key, value in values.items():
                    if value is not None:
                        row[key] = json.loads(value)
        return rows, total

    def source_roots(self, *, distinct=False):
        """Walk recorded path reservations, including unavailable media."""
        query = "SELECT DISTINCT root FROM sources" if distinct else "SELECT root FROM sources"
        for row in self.db.execute(query):
            yield row["root"]

    def need(self, table, key):
        require(
            table in ("sources", "snapshots", "plans", "destinations", "builds"),
            "TABLE",
            "Invalid object type",
        )
        row = self.one(f"SELECT * FROM {table} WHERE id=?", (key,))
        require(row is not None, "NOT_FOUND", "Object not found", kind=table, id=key)
        return quantities.media(row) if table == "destinations" else row

    def ordered_nodes(self, snapshot_id, *, descending=False, directories_only=False):
        """Walk a snapshot without sorting full rows into SQLite temporary memory.

        Bounds use a covering snapshot index. Row IDs are stable during the
        reconciliation passes. Keep the snapshot predicate even in the range,
        since IDs from another observation may be interleaved.
        """
        key = self.db.execute(
            "SELECT id FROM observation_keys WHERE snapshot_id=?", (snapshot_id,)
        ).fetchone()
        low, high = node_schema.bounds(self.db, key[0] if key else None)
        return self.db.execute(
            "SELECT "
            + node_schema.FIELDS
            + " FROM nodes n NOT INDEXED JOIN observation_keys k ON k.id=n.snapshot_key "
            "WHERE n.id BETWEEN ? AND ? AND k.snapshot_id=?"
            + (" AND kind='directory'" if directories_only else "")
            + " ORDER BY n.id"
            + (" DESC" if descending else ""),
            (low, high, snapshot_id),
        )

    @staticmethod
    def _check_path_length(path):
        if len(path) > MAX_PATH_BYTES // 4:
            require(
                len(path.encode("utf-8")) <= MAX_PATH_BYTES,
                "PATH_LENGTH",
                "Inventory path exceeds the traversal limit",
            )

    @staticmethod
    def _check_parent(node, parent):
        if parent is not None and parent >= node:
            raise Problem("PARENT_CYCLE", "Cyclic or out-of-order inventory ancestry", node=node)

    def observed_path(self, row):
        """Use a complete nodes row already read from this store, never user input."""
        parent = row["parent"]
        self._check_parent(row["id"], parent)
        prefix = self.path(parent) if parent is not None else ""
        path = prefix + "/" + row["name"] if prefix else row["name"]
        self._check_path_length(path)
        if row["kind"] == "directory":
            self._paths[row["id"]] = path
        return path

    def ancestry(self, node_id, *, stop_at_cache=False):
        """Yield an entry and its parents without building paths or an ID set.

        Observations always insert the parent first, including inferred rows.
        The same strict ordering is required when importing evidence. Each
        parent edge must reduce the ID, so no cycle can evade this check.
        """
        current = node_id
        while current is not None:
            if stop_at_cache and current in self._paths:
                return
            row = self.db.execute(
                "SELECT parent,name,kind FROM nodes WHERE id=?", (current,)
            ).fetchone()
            require(row is not None, "NODE_MISSING", "Inventory parent is missing", node=current)
            parent = row["parent"]
            self._check_parent(current, parent)
            yield row
            current = parent

    def path(self, node_id):
        if node_id is None:
            return ""
        if node_id in self._paths:
            return self._paths[node_id]
        # Resolve a cold deep path in one join. Constructing and caching
        # every prefix copies quadratic bytes and conflates depth with cycles.
        components = []
        cursor = node_id
        characters = 0
        directory = None
        for r in self.ancestry(node_id, stop_at_cache=True):
            if not components:
                directory = cursor if r["kind"] == "directory" else r["parent"]
            name = r["name"]
            # Count separators during descent, even for malformed empty nodes.
            characters += len(name) + 1
            require(
                characters <= MAX_PATH_BYTES + 2,
                "PATH_LENGTH",
                "Inventory path exceeds the traversal limit",
            )
            if name:
                components.append(name)
            cursor = r["parent"]
        prefix = self._paths.get(cursor, "")
        if prefix:
            components.append(prefix)
        path = "/".join(reversed(components))
        self._check_path_length(path)
        if directory == node_id:
            self._paths[directory] = path
        elif directory is not None and directory != cursor:
            self._paths[directory] = path.rpartition("/")[0]
        return path

    def settings(self):
        return {r[0]: json.loads(r[1]) for r in self.db.execute("SELECT key,value FROM settings")}

    def record_replica_check(self, operation_id, replica_id):
        # Persist the link before reading the target. A crash must not leave a
        # previous success looking like the last attempted check.
        self.db.execute(
            "INSERT INTO replica_verification_events VALUES (?,?,?)",
            (operation_id, replica_id, now()),
        )
        self.commit()

    def operation(self, kind, args):
        # Called only while holding the cross-process workspace writer lock.
        self.db.execute(
            "UPDATE operations SET state='INTERRUPTED',updated=? WHERE state='RUNNING'", (now(),)
        )
        op = uid("op")
        self.db.execute(
            "INSERT INTO operations VALUES (?,?,?,?,?,?,NULL,NULL)",
            (op, kind, "RUNNING", now(), now(), canonical(args).decode()),
        )
        if kind in ("replica_verify", "replica_finalize", "replica_detached") and isinstance(
            args.get("replica_id"), str
        ):
            if self.one("SELECT id FROM replicas WHERE id=?", (args["replica_id"],)):
                self.record_replica_check(op, args["replica_id"])
                return op
        self.commit()
        return op

    def finish(self, op, result=None, error=None):
        self.db.execute(
            "UPDATE operations SET state=?,updated=?,result=?,error=? WHERE id=?",
            (
                (
                    error["code"]
                    if error and error.get("code") in ("CANCELLED", "PAUSED")
                    else "FAILED"
                    if error
                    else "WAITING"
                    if isinstance(result, dict) and result.get("execution_state") == "WAITING"
                    else "COMPLETE"
                ),
                now(),
                canonical(result).decode() if result is not None else None,
                canonical(error).decode() if error else None,
                op,
            ),
        )
        if error is None and result is not None:
            from .ltfs_lifecycle import record_completed

            row = self.one("SELECT kind FROM operations WHERE id=?", (op,))
            if row is not None:
                record_completed(self, op, row["kind"], result)
        self.commit()
