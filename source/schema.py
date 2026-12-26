"""Versioned workspace schema and backed-up, transactional upgrades.

Archive payload formats are independent from this local execution database.
Migration runs only while Application holds the workspace initialization and
writer locks. A verified original-schema backup remains available after upgrade.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3

from . import issue_schema, node_schema, owner_schema, quantities
from .job_schema import JOB_SCHEMA
from .workspace_budget import bookkeeping, copy_pages, pending_write
from .util import (
    APP_ID,
    atomic_json,
    draft_file,
    fsync_dir,
    hash_file,
    json_read,
    no_links,
    now,
    require,
    uid,
)

SCHEMA_VERSION = 12

VOLUME_SCHEMA = """
CREATE TABLE volumes (
 id TEXT PRIMARY KEY REFERENCES destinations(id),
 kind TEXT NOT NULL,
 label TEXT NOT NULL,
 media_id TEXT,
 recording_format TEXT NOT NULL,
 marker_sha256 TEXT NOT NULL,
 created TEXT NOT NULL
);
CREATE TABLE volume_attachments (
 id TEXT PRIMARY KEY,
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 path TEXT NOT NULL,
 identity TEXT NOT NULL,
 attached TEXT NOT NULL,
 detached TEXT
);
CREATE UNIQUE INDEX active_volume_path ON volume_attachments(path) WHERE detached IS NULL;
CREATE UNIQUE INDEX active_volume_id ON volume_attachments(volume_id) WHERE detached IS NULL;
CREATE INDEX attachment_history ON volume_attachments(volume_id,attached);
CREATE TABLE artifact_locations (
 id TEXT PRIMARY KEY,
 plan_id TEXT NOT NULL REFERENCES plans(id),
 package_id TEXT NOT NULL,
 build_id TEXT REFERENCES builds(id),
 volume_id TEXT REFERENCES volumes(id),
 root TEXT NOT NULL,
 artifact_sha256 TEXT NOT NULL,
 artifact_bytes INTEGER NOT NULL CHECK(artifact_bytes>=0),
 receipt_sha256 TEXT NOT NULL,
 footprint_bytes INTEGER NOT NULL CHECK(footprint_bytes>=0),
 observed TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('VERIFIED','HISTORICAL','RETIRED')),
 detail TEXT NOT NULL,
 UNIQUE(root,plan_id,package_id),
 FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id)
);
CREATE INDEX artifact_lookup ON artifact_locations(plan_id,package_id,state);
CREATE TABLE staging_pools (
 id TEXT PRIMARY KEY,
 label TEXT NOT NULL,
 policy TEXT NOT NULL,
 created TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE staging_members (
 pool_id TEXT NOT NULL REFERENCES staging_pools(id),
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 root TEXT NOT NULL,
 capacity_domain TEXT NOT NULL,
 reserve INTEGER NOT NULL CHECK(reserve>=0),
 enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
 PRIMARY KEY(pool_id,volume_id),
 UNIQUE(root)
);
CREATE TABLE staging_reservations (
 id TEXT PRIMARY KEY,
 pool_id TEXT NOT NULL REFERENCES staging_pools(id),
 volume_id TEXT NOT NULL REFERENCES volumes(id),
 plan_id TEXT NOT NULL REFERENCES plans(id),
 package_id TEXT NOT NULL,
 bytes INTEGER NOT NULL CHECK(bytes>=0),
 state TEXT NOT NULL CHECK(state IN ('RESERVED','BUILDING','VERIFIED','RELEASED','FAILED')),
 created TEXT NOT NULL,
 updated TEXT NOT NULL,
 detail TEXT NOT NULL,
 FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id)
);
CREATE UNIQUE INDEX active_package_reservation ON staging_reservations(pool_id,plan_id,package_id,volume_id)
 WHERE state IN ('RESERVED','BUILDING');
"""

HISTORY_SCHEMA = """
CREATE TABLE build_generations (
 build_id TEXT NOT NULL REFERENCES builds(id),
 generation INTEGER NOT NULL CHECK(generation>0),
 catalogue_sha256 TEXT NOT NULL CHECK(length(catalogue_sha256)=64),
 packages INTEGER NOT NULL CHECK(packages>=0),
 path TEXT NOT NULL,
 observed TEXT NOT NULL,
 basis TEXT NOT NULL,
 PRIMARY KEY(build_id,generation),
 UNIQUE(build_id,catalogue_sha256)
);
CREATE TABLE build_accepted_packages (
 build_id TEXT NOT NULL REFERENCES builds(id),
 package_id TEXT NOT NULL,
 receipt_sha256 TEXT NOT NULL CHECK(length(receipt_sha256)=64),
 artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256)=64),
 PRIMARY KEY(build_id,package_id)
);
CREATE TABLE replica_verification_events (
 operation_id TEXT PRIMARY KEY REFERENCES operations(id),
 replica_id TEXT NOT NULL REFERENCES replicas(id),
 created TEXT NOT NULL
);
CREATE INDEX replica_verification_lookup ON replica_verification_events(replica_id,created,operation_id);
"""

FLEET_SCHEMA = """
CREATE TABLE archive_catalogues (
 id TEXT PRIMARY KEY,
 catalogue_sha256 TEXT NOT NULL UNIQUE CHECK(length(catalogue_sha256)=64),
 build_id TEXT NOT NULL,
 plan_id TEXT NOT NULL,
 plan_fingerprint TEXT NOT NULL,
 root TEXT NOT NULL,
 root_identity TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('VERIFIED','HISTORICAL')),
 created TEXT NOT NULL,
 verified TEXT NOT NULL,
 detail TEXT NOT NULL
);
CREATE INDEX archive_catalogue_plan ON archive_catalogues(plan_id,plan_fingerprint);
CREATE TABLE archive_batches (
 id TEXT PRIMARY KEY,
 created TEXT NOT NULL,
 label TEXT NOT NULL,
 manifest_sha256 TEXT NOT NULL UNIQUE CHECK(length(manifest_sha256)=64),
 manifest TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('PENDING','RUNNING','COMPLETE','PARTIAL','WAITING','INTERRUPTED','CANCELLED','FAILED')),
 updated TEXT NOT NULL,
 local_authority INTEGER NOT NULL DEFAULT 1 CHECK(local_authority IN (0,1)),
 detail TEXT NOT NULL
);
CREATE TABLE archive_batch_items (
 batch_id TEXT NOT NULL REFERENCES archive_batches(id),
 ordinal INTEGER NOT NULL CHECK(ordinal>=0),
 source_build_id TEXT NOT NULL,
 source_catalogue_sha256 TEXT NOT NULL CHECK(length(source_catalogue_sha256)=64),
 destination_id TEXT NOT NULL REFERENCES destinations(id),
 state TEXT NOT NULL CHECK(state IN ('PENDING','RUNNING','COMPLETE','WAITING','INTERRUPTED','CANCELLED','FAILED')),
 attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts>=0),
 updated TEXT NOT NULL,
 result TEXT,
 error TEXT,
 PRIMARY KEY(batch_id,ordinal)
);
CREATE INDEX batch_source_dependency ON archive_batch_items(source_build_id,state,batch_id);
CREATE INDEX batch_target_dependency ON archive_batch_items(destination_id,state,batch_id);
CREATE TABLE archive_lineage (
 id TEXT PRIMARY KEY,
 source_catalogue_id TEXT REFERENCES archive_catalogues(id),
 replica_id TEXT NOT NULL REFERENCES replicas(id),
 batch_id TEXT REFERENCES archive_batches(id),
 operation_id TEXT REFERENCES operations(id),
 operation TEXT NOT NULL CHECK(operation IN ('REPLICATION','TRANSFORMATION')),
 created TEXT NOT NULL,
 detail TEXT NOT NULL,
 UNIQUE(replica_id,operation)
);
CREATE INDEX archive_lineage_source ON archive_lineage(source_catalogue_id,created);
CREATE TABLE replica_lifecycle (
 replica_id TEXT PRIMARY KEY REFERENCES replicas(id),
 finalized_operation_id TEXT REFERENCES operations(id),
 detached_operation_id TEXT REFERENCES operations(id),
 verified_operation_id TEXT REFERENCES operations(id),
 updated TEXT NOT NULL
);
CREATE TABLE frozen_selections (
 id TEXT PRIMARY KEY,
 plan_id TEXT NOT NULL REFERENCES plans(id),
 plan_fingerprint TEXT NOT NULL,
 package_digest TEXT NOT NULL CHECK(length(package_digest)=64),
 package_count INTEGER NOT NULL CHECK(package_count>0),
 created TEXT NOT NULL,
 receipt TEXT NOT NULL,
 UNIQUE(id,plan_id),
 UNIQUE(plan_id,plan_fingerprint,package_digest)
);
CREATE TABLE frozen_selection_members (
 selection_id TEXT NOT NULL,
 plan_id TEXT NOT NULL,
 package_id TEXT NOT NULL,
 PRIMARY KEY(selection_id,package_id),
 FOREIGN KEY(selection_id,plan_id) REFERENCES frozen_selections(id,plan_id),
 FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id)
);
"""

REVISION_SCHEMA = """
CREATE TABLE shared_packages (
    plan_id TEXT NOT NULL,
    package_id TEXT NOT NULL,
    owner_id TEXT NOT NULL CHECK(owner_id<>plan_id),
    PRIMARY KEY(plan_id,package_id),
    FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id),
    FOREIGN KEY(owner_id,package_id) REFERENCES packages(plan_id,id)
) WITHOUT ROWID;
CREATE INDEX shared_owners ON shared_packages(owner_id,package_id);
"""

# The project file contains data only. Install the read projection from trusted
# application code on each control connection. Each reference points directly
# to the immutable physical owner, regardless of the number of recipe edits.
RANGES_VIEW = """
CREATE TEMP VIEW plan_ranges AS
SELECT p.plan_id,m.node_id,m.span,m.mask,p.id AS package_id
FROM main.packages p LEFT JOIN main.shared_packages r
ON r.plan_id=p.plan_id AND r.package_id=p.id
JOIN temp.owned_ranges m ON m.plan_id=COALESCE(r.owner_id,p.plan_id) AND m.package_id=p.id
"""
MEMBERS_VIEW = """
CREATE TEMP VIEW plan_members AS
SELECT p.plan_id, m.node_id, p.id AS package_id
FROM main.packages p LEFT JOIN main.shared_packages r
ON r.plan_id=p.plan_id AND r.package_id=p.id
JOIN temp.owned_members m ON m.plan_id=COALESCE(r.owner_id,p.plan_id) AND m.package_id=p.id
"""

# AP2/12 keeps adoption headers separate from ordered, independently pageable
# package records. Earlier evidence stays intact until an explicit fresh readback.
CATALOGUE_PACKAGES = """
CREATE TABLE IF NOT EXISTS archive_catalogue_packages (
 catalogue_id TEXT NOT NULL REFERENCES archive_catalogues(id) ON DELETE CASCADE,
 position INTEGER NOT NULL CHECK(position>=0),
 package_id TEXT NOT NULL,
 record TEXT NOT NULL,
 PRIMARY KEY(catalogue_id,position),
 UNIQUE(catalogue_id,package_id)
) WITHOUT ROWID;
"""


def check_catalogue_schema(db):
    fields = [row[1] for row in db.execute("PRAGMA table_info(archive_catalogue_packages)")]
    require(
        fields == ["catalogue_id", "position", "package_id", "record"],
        "CATALOGUE_SCHEMA",
        "Missing or incompatible offline catalogue package table",
    )


EXTRA_SCHEMA = (
    VOLUME_SCHEMA
    + JOB_SCHEMA
    + HISTORY_SCHEMA
    + FLEET_SCHEMA
    + REVISION_SCHEMA
    + CATALOGUE_PACKAGES
)


def statements(script):
    """Execute trusted DDL without executescript's implicit transaction commit."""
    current = ""
    for line in script.splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            yield current
            current = ""
    require(not current.strip(), "SCHEMA_SCRIPT", "Incomplete internal schema statement")


def logical_digest(db):
    """Stream a stable snapshot identity; never hold the inventory dump in RAM."""
    result = hashlib.sha256()
    for line in db.iterdump():
        result.update(line.encode("utf-8", "surrogatepass"))
        result.update(b"\n")
    return result.hexdigest()


def _check_backup(path, expected, version=1):
    from . import write_access

    path = no_links(path)
    require(path.is_file(), "MIGRATION_BACKUP", "Migration backup is unavailable")
    db = write_access.connect_immutable(path)
    try:
        require(
            db.execute("PRAGMA application_id").fetchone()[0] == APP_ID
            and db.execute("PRAGMA user_version").fetchone()[0] == version
            and db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and db.execute("PRAGMA foreign_key_check").fetchone() is None
            and logical_digest(db) == expected,
            "MIGRATION_BACKUP",
            "Migration backup does not reproduce the pre-upgrade database",
        )
    finally:
        db.close()


def database_bytes(db):
    """Include free pages. A consistent backup carries the whole logical image."""
    return (
        db.execute("PRAGMA page_size").fetchone()[0] * db.execute("PRAGMA page_count").fetchone()[0]
    )


def backup_v1(db, root, version=1):
    """Publish a checked backup once; a retry must match its original evidence."""
    folder = no_links(root / "migrations", missing_ok=True)
    folder.mkdir(exist_ok=True)
    stem = "workspace-v" + str(version)
    backup = no_links(folder / (stem + ".sqlite"), missing_ok=True)
    receipt = no_links(folder / (stem + ".json"), missing_ok=True)
    fingerprint = logical_digest(db)
    if backup.exists():
        _check_backup(backup, fingerprint, version)
        if receipt.exists():
            record = json_read(receipt)
            require(
                record.get("format") == "ArchivistMigrationBackup/1"
                and record.get("logical_sha256") == fingerprint
                and record.get("sha256") == hash_file(backup),
                "MIGRATION_BACKUP",
                "Existing migration backup receipt differs; nothing was replaced",
            )
            return backup
    else:
        required = database_bytes(db)
        # Schema ten needs a checked backup and a version change. Older
        # migrations also rebuild tables, so allow another image for them.
        reserve = bookkeeping(required) + (required if version < 10 else 0)
        with pending_write(root, reserve=reserve, code="MIGRATION_SPACE") as check:
            check(required)
            partial = folder / ("." + stem + "-" + uid("backup") + ".partial")
            # A crash leaves an explicitly named partial. Never adopt or
            # delete a file from a previous attempt.
            with draft_file(partial, changed="MIGRATION_CHANGED") as stream:
                copy_pages(db, partial, check)
                os.fsync(stream.fileno())
                _check_backup(partial, fingerprint, version)
        from .recovery import publish_new

        publish_new(partial, backup)
        fsync_dir(folder)
    atomic_json(
        receipt,
        {
            "format": "ArchivistMigrationBackup/1",
            "from_schema": version,
            "to_schema": SCHEMA_VERSION,
            "created": now(),
            "sha256": hash_file(backup),
            "logical_sha256": fingerprint,
            "bytes": backup.stat().st_size,
            "restore": "With Archivist stopped, copy this backup to a NEW workspace directory as workspace.sqlite.",
        },
    )
    fsync_dir(folder)
    return backup


def _finish_upgrade(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version < 10:
        issue_schema.compact(db, statements)
    else:
        # AP2/11 extends the representation of existing aggregate columns.
        # Every valid schema-ten row is already canonical. No table rewrite.
        issue_schema.check(db)
        quantities.check(db, version)
    db.execute(CATALOGUE_PACKAGES)
    check_catalogue_schema(db)
    require(
        db.execute("PRAGMA foreign_key_check").fetchone() is None,
        "MIGRATION_REFERENCES",
        "Upgrade produced inconsistent references",
    )
    db.execute("PRAGMA user_version=" + str(SCHEMA_VERSION))
    db.commit()


def upgrade_private(db):
    """Only touch the disposable copy of a verified earlier RAM save."""
    from . import evidence

    evidence.check_schema(db)
    evidence.check_database(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        _finish_upgrade(db)


def migrate_v1(db, root):
    """Upgrade local execution records, leaving observations and archives intact."""
    backup_v1(db, root)
    db.execute("BEGIN IMMEDIATE")
    try:
        # Media identities outlive their current mount path. Multiple offline
        # cartridges may legitimately have used the same drive-letter/mount.
        db.execute("ALTER TABLE destinations RENAME TO destinations_v1")
        db.execute(
            "CREATE TABLE destinations(id TEXT PRIMARY KEY,label TEXT NOT NULL,path TEXT NOT NULL,"
            "kind TEXT NOT NULL,identity TEXT NOT NULL,capacity INTEGER,max_file INTEGER,"
            "reserve INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 1)"
        )
        db.execute("INSERT INTO destinations SELECT * FROM destinations_v1")
        db.execute("DROP TABLE destinations_v1")
        for statement in statements(EXTRA_SCHEMA):
            db.execute(statement)
        stamp = now()
        for row in db.execute("SELECT * FROM destinations").fetchall():
            identity = json.loads(row["identity"])
            db.execute(
                "INSERT INTO volumes VALUES (?,?,?,?,?,?,?)",
                (
                    row["id"],
                    row["kind"],
                    row["label"],
                    identity.get("media_id"),
                    "ltfs" if row["kind"] == "ltfs" else "filesystem",
                    identity.get("marker_sha256", ""),
                    stamp,
                ),
            )
            if row["enabled"]:
                db.execute(
                    "INSERT INTO volume_attachments VALUES (?,?,?,?,?,NULL)",
                    (uid("attach"), row["id"], row["path"], row["identity"], stamp),
                )
        seed_history(db)
        node_schema.compact(db)
        owner_schema.compact(db)
        _finish_upgrade(db)
    except BaseException:
        db.rollback()
        raise


def seed_history(db):
    """Index recorded evidence only; never open media or invent a fresh readback."""
    for row in db.execute("SELECT id,path,updated,detail FROM builds"):
        detail = json.loads(row["detail"])
        anchor = detail.get("catalogue_sha256")
        count = detail.get("packages")
        if isinstance(anchor, str) and len(anchor) == 64 and type(count) is int and count >= 0:
            db.execute(
                "INSERT INTO build_generations VALUES (?,?,?,?,?,?,?)",
                (
                    row["id"],
                    1,
                    anchor,
                    count,
                    row["path"],
                    row["updated"],
                    "legacy_recorded_digest",
                ),
            )
    for row in db.execute(
        "SELECT id,created,arguments FROM operations WHERE kind='replica_verify'"
    ):
        arguments = json.loads(row["arguments"])
        ident = arguments.get("replica_id")
        if (
            isinstance(ident, str)
            and db.execute("SELECT 1 FROM replicas WHERE id=?", (ident,)).fetchone()
        ):
            db.execute(
                "INSERT INTO replica_verification_events VALUES (?,?,?)",
                (row["id"], ident, row["created"]),
            )


def migrate_v2(db, root):
    """Upgrade the preserved development schema with the same backup protocol."""
    backup_v1(db, root, version=2)
    db.execute("BEGIN IMMEDIATE")
    try:
        for statement in statements(HISTORY_SCHEMA + FLEET_SCHEMA + REVISION_SCHEMA):
            db.execute(statement)
        seed_history(db)
        node_schema.compact(db)
        owner_schema.compact(db)
        _finish_upgrade(db)
    except BaseException:
        db.rollback()
        raise


def migrate_v3(db, root):
    """Add fleet evidence after a verified unchanged schema-three backup."""
    _extend(db, root, 3, FLEET_SCHEMA + REVISION_SCHEMA)


def migrate_v4(db, root):
    """Existing revisions keep all their physical member rows."""
    _extend(db, root, 4, REVISION_SCHEMA)


def _extend(db, root, version, script):
    backup_v1(db, root, version=version)
    db.execute("BEGIN IMMEDIATE")
    try:
        for statement in statements(script):
            db.execute(statement)
        if version < 6:
            node_schema.compact(db)
        if version < 7:
            owner_schema.compact(db)
        elif version == 7:
            # Existing assignments remain singleton runs. Do not rewrite saved plans.
            owner_schema.upgrade_seven(db)
        elif version == 8:
            owner_schema.upgrade_eight(db)
        _finish_upgrade(db)
    except BaseException:
        db.rollback()
        raise


def upgrade(db, root, version):
    """Replace a referenced table in one transaction, then restore enforcement."""
    # Each upgrade first saves and verifies the original database and runs
    # foreign_key_check inside the transaction before publishing its version.
    db.execute("PRAGMA foreign_keys=OFF")
    try:
        if 5 <= version < SCHEMA_VERSION:
            _extend(db, root, version, "")
        else:
            {1: migrate_v1, 2: migrate_v2, 3: migrate_v3, 4: migrate_v4}[version](db, root)
    finally:
        db.execute("PRAGMA foreign_keys=ON")
    require(
        db.execute("PRAGMA foreign_keys").fetchone()[0] == 1,
        "MIGRATION_REFERENCES",
        "SQLite reference checks are unavailable",
    )
