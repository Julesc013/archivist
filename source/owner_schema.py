"""Integer ownership keys are workspace-local. Public IDs stay opaque."""

from __future__ import annotations

import hashlib
import struct

from .util import require

# Separate runs bound the work of expanding any single corrupt or fragmented row.
MAX_SPAN = 8192
PAGE_SIZE = 512
MASK = f"""mask BLOB CHECK(mask IS NULL OR
    (typeof(mask)='blob' AND span BETWEEN 2 AND {PAGE_SIZE}
     AND length(mask)=8+((span+7)/8)))"""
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
    {SPAN}, {MASK},
    PRIMARY KEY(plan_key,node_id), FOREIGN KEY(plan_key,package_key) REFERENCES owner_keys(plan_key,id)) WITHOUT ROWID;
CREATE UNIQUE INDEX package_members ON members(plan_key,package_key,node_id);
"""

SCHEMA = DICTIONARIES + MEMBERS

# Use the same text projection in a trusted connection-local view and in
# read-only export validation (query_only connections cannot create temp views).
SINGLETONS = """SELECT k.plan_id, m.node_id, k.package_id
    FROM main.owner_keys k JOIN main.members m ON m.plan_key=k.plan_key AND m.package_key=k.id"""
RANGES_V8 = """SELECT k.plan_id, m.node_id, k.package_id,m.span
    FROM main.owner_keys k JOIN main.members m INDEXED BY package_members ON m.plan_key=k.plan_key AND m.package_key=k.id"""
OWNED_V8 = f"""SELECT r.plan_id, n.id AS node_id,r.package_id FROM ({RANGES_V8}) r
    CROSS JOIN main.nodes n ON n.id BETWEEN r.node_id AND r.node_id+(r.span-1)"""
RANGES = RANGES_V8.replace("m.span", "m.span,m.mask")
OWNED = (
    OWNED_V8.replace(RANGES_V8, RANGES)
    + " AND (r.mask IS NULL OR owner_has(r.mask,n.id-r.node_id))"
)
VIEW = "CREATE TEMP VIEW owned_members AS " + OWNED


def _has(mask, position):
    # A range scan invokes this only for a bitmap and within its span.
    return (
        type(mask) is bytes
        and 0 <= position < PAGE_SIZE
        and position // 8 < len(mask) - 8
        and bool(mask[position // 8] & (1 << (position % 8)))
    )


def _intersects(mask, low, high):
    # The query constrains the outer interval. Clamp before shifting.
    if type(mask) is not bytes or not 8 < len(mask) <= 8 + PAGE_SIZE // 8:
        return False
    start, stop = max(0, low), min(PAGE_SIZE, high + 1)
    return start < stop and bool(
        (int.from_bytes(mask[:-8], "little") >> start) & ((1 << (stop - start)) - 1)
    )


def register(db):
    db.create_function("owner_has", 2, _has, deterministic=True)
    db.create_function("owner_intersects", 3, _intersects, deterministic=True)


def encode(plan, owner, first, span, bits):
    body = bits.to_bytes((span + 7) // 8, "little")
    identity = struct.pack("<QQQH", plan, owner, first, span)
    return body + hashlib.blake2s(identity + body, digest_size=8).digest()


def unpack(plan, owner, first, span, mask):
    require(
        type(mask) is bytes
        and 2 <= span <= PAGE_SIZE
        and len(mask) == 8 + (span + 7) // 8
        and (first - 1) % PAGE_SIZE + span <= PAGE_SIZE,
        "MEMBERSHIP",
        "Invalid ownership bitmap extent",
    )
    bits = int.from_bytes(mask[:-8], "little")
    require(
        bits & 1
        and bits.bit_length() == span
        and plan > 0
        and owner > 0
        and first > 0
        and mask == encode(plan, owner, first, span, bits),
        "MEMBERSHIP",
        "Invalid ownership bitmap or owner identity",
    )
    return bits


def _check_pages(db, where, args, progress):
    # Carry only occupied bits extending past the next start. Two bounding
    # intervals may overlap but a single member must never have two owners.
    previous = tail = 0
    active = None
    for i, (plan, owner, first, span, mask) in enumerate(
        db.execute(
            "SELECT plan_key,package_key,node_id,span,mask FROM main.members m WHERE "
            + where
            + "1 ORDER BY plan_key,node_id",
            args,
        )
    ):
        if progress and i % 512 == 0:
            progress.check()
        require(
            type(span) is int and 1 <= span <= MAX_SPAN and 1 <= first <= 2**63 - span,
            "MEMBERSHIP",
            "Invalid ownership interval",
        )
        tail = tail >> (first - previous) if active == plan else 0
        bits = (1 << span) - 1 if mask is None else unpack(plan, owner, first, span, mask)
        require(not tail & bits, "MEMBERSHIP", "Overlapping ownership assignments")
        tail |= bits
        active, previous = plan, first
        if span > 1:
            count = db.execute(
                """SELECT count(*) FROM main.nodes
               WHERE id BETWEEN ? AND ? AND (? IS NULL OR owner_has(?,id-?))""",
                (first, first + span - 1, mask, mask, first),
            ).fetchone()[0]
            require(count == bin(bits).count("1"), "MEMBERSHIP", "Incomplete ownership assignment")


def upgrade_eight(db):
    require(db.in_transaction, "MIGRATION_STATE", "Membership upgrade requires a transaction")
    db.execute("ALTER TABLE members ADD COLUMN " + MASK)


def check_spans(db, plan_key=None, *, legacy=False, progress=None):
    """Verify disjoint physical runs. No materialisation of the expanded set."""
    where = "" if plan_key is None else "m.plan_key=? AND "
    args = () if plan_key is None else (plan_key,)
    if (
        not legacy
        and db.execute(
            "SELECT 1 FROM main.members m WHERE " + where + "m.mask IS NOT NULL LIMIT 1", args
        ).fetchone()
    ):
        _check_pages(db, where, args, progress)
        return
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
