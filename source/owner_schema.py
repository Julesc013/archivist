"""Integer ownership keys are workspace-local. Public IDs stay opaque."""

from __future__ import annotations

from .util import require

SCHEMA = """
CREATE TABLE plan_keys(
    id INTEGER PRIMARY KEY,
    plan_id TEXT NOT NULL UNIQUE REFERENCES plans(id),
    UNIQUE(id,plan_id)
);
CREATE TABLE owner_keys(
    id INTEGER PRIMARY KEY,
    plan_key INTEGER NOT NULL,
    plan_id TEXT NOT NULL,
    package_id TEXT NOT NULL,
    UNIQUE(plan_id,package_id),
    UNIQUE(plan_key,id),
    FOREIGN KEY(plan_key,plan_id) REFERENCES plan_keys(id,plan_id),
    FOREIGN KEY(plan_id,package_id) REFERENCES packages(plan_id,id) ON DELETE CASCADE
);
CREATE TABLE members(plan_key INTEGER NOT NULL, node_id INTEGER NOT NULL REFERENCES nodes(id), package_key INTEGER NOT NULL,
    PRIMARY KEY(plan_key,node_id), FOREIGN KEY(plan_key,package_key) REFERENCES owner_keys(plan_key,id)) WITHOUT ROWID;
CREATE INDEX package_members ON members(plan_key,package_key,node_id);
"""

# Use the same text projection in a trusted connection-local view and in
# read-only export validation (query_only connections cannot create temp views).
OWNED = """SELECT k.plan_id, m.node_id, k.package_id
    FROM main.owner_keys k JOIN main.members m ON m.plan_key=k.plan_key AND m.package_key=k.id"""
VIEW = "CREATE TEMP VIEW owned_members AS " + OWNED


def compact(db):
    """Retain the original assignment or fail the entire upgrade."""
    require(db.in_transaction, "MIGRATION_STATE", "Membership conversion requires a transaction")
    db.execute("ALTER TABLE members RENAME TO prior_members")
    db.execute("DROP INDEX IF EXISTS package_members")
    for statement in SCHEMA.strip().split(";"):
        if statement.strip():
            db.execute(statement)
    db.execute("INSERT INTO plan_keys(plan_id) SELECT id FROM plans")
    db.execute("""
        INSERT INTO owner_keys(plan_key,plan_id,package_id)
        SELECT pk.id,p.plan_id,p.id FROM packages p
        JOIN plan_keys pk ON pk.plan_id=p.plan_id
        WHERE NOT EXISTS(SELECT 1 FROM shared_packages s
                         WHERE s.plan_id=p.plan_id AND s.package_id=p.id)
    """)
    # A missing owner yields NULL and violates the new constraint. Never
    # drop a damaged row via an inner join or repair it by guessing.
    db.execute("""
        INSERT INTO members SELECT k.plan_key,m.node_id,k.id FROM prior_members m
        LEFT JOIN owner_keys k ON k.plan_id=m.plan_id AND k.package_id=m.package_id
    """)
    db.execute("DROP TABLE prior_members")
