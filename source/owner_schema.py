"""Integer ownership keys are workspace-local. Public IDs stay opaque."""

from __future__ import annotations

from .util import require

# Separate runs bound the work of expanding any single corrupt or fragmented row.
MAX_SPAN = 8192
SPAN = f"""span INTEGER NOT NULL DEFAULT 1 CHECK(typeof(span)='integer'
    AND span BETWEEN 1 AND {MAX_SPAN} AND node_id BETWEEN 1 AND (9223372036854775807-(span-1)))"""

DICTIONARIES = """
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
"""
# An explicit unique order lets SQLite stream a nested rowid range without
# sorting all observed fields inside each run.
MEMBERS = f"""
CREATE TABLE members(plan_key INTEGER NOT NULL, node_id INTEGER NOT NULL REFERENCES nodes(id), package_key INTEGER NOT NULL,
    {SPAN},
    PRIMARY KEY(plan_key,node_id), FOREIGN KEY(plan_key,package_key) REFERENCES owner_keys(plan_key,id)) WITHOUT ROWID;
CREATE UNIQUE INDEX package_members ON members(plan_key,package_key,node_id);
"""

SCHEMA = DICTIONARIES + MEMBERS

# Use the same text projection in a trusted connection-local view and in
# read-only export validation (query_only connections cannot create temp views).
SINGLETONS = """SELECT k.plan_id, m.node_id, k.package_id
    FROM main.owner_keys k JOIN main.members m ON m.plan_key=k.plan_key AND m.package_key=k.id"""
RANGES = """SELECT k.plan_id, m.node_id, k.package_id,m.span
    FROM main.owner_keys k JOIN main.members m INDEXED BY package_members ON m.plan_key=k.plan_key AND m.package_key=k.id"""
OWNED = f"""SELECT r.plan_id, n.id AS node_id,r.package_id FROM ({RANGES}) r
    CROSS JOIN main.nodes n ON n.id BETWEEN r.node_id AND r.node_id+(r.span-1)"""
VIEW = "CREATE TEMP VIEW owned_members AS " + OWNED


def check_spans(db, plan_key=None):
    """Verify disjoint physical runs. No materialisation of the expanded set."""
    where = "" if plan_key is None else "m.plan_key=? AND "
    args = () if plan_key is None else (plan_key,)
    # Seek only the next start. A window over the whole table can retain
    # every row in temp storage on the oldest supported SQLite versions.
    require(
        not db.execute(
            f"""
            SELECT 1 FROM main.members m WHERE {where}(
                typeof(m.span)<>'integer' OR m.span NOT BETWEEN 1 AND {MAX_SPAN}
                OR m.node_id<1 OR m.node_id>9223372036854775807-(m.span-1)
                OR (m.span>1 AND (EXISTS (
                    SELECT 1 FROM main.members x WHERE x.plan_key=m.plan_key
                    AND x.node_id>m.node_id AND x.node_id<=m.node_id+(m.span-1)
                ) OR m.span<>(
                    SELECT count(*) FROM main.nodes n WHERE n.id BETWEEN m.node_id AND m.node_id+(m.span-1)
                )))
            ) LIMIT 1""",
            args,
        ).fetchone(),
        "MEMBERSHIP",
        "Invalid, incomplete or overlapping ownership ranges",
    )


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
        INSERT INTO members(plan_key,node_id,package_key) SELECT k.plan_key,m.node_id,k.id FROM prior_members m
        LEFT JOIN owner_keys k ON k.plan_id=m.plan_id AND k.package_id=m.package_id
    """)
    db.execute("DROP TABLE prior_members")


def upgrade_seven(db):
    """Keep all old rows and build the new index incrementally without a sort."""
    require(db.in_transaction, "MIGRATION_STATE", "Membership upgrade requires a transaction")
    db.execute("ALTER TABLE members RENAME TO prior_members")
    db.execute("DROP INDEX package_members")
    for statement in MEMBERS.strip().split(";"):
        if statement.strip():
            db.execute(statement)
    db.execute(
        "INSERT INTO members(plan_key,node_id,package_key) SELECT plan_key,node_id,package_key FROM prior_members"
    )
    db.execute("DROP TABLE prior_members")
