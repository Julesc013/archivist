"""Exact AP2/11 byte totals beyond SQLite's signed INTEGER range.

Only aggregate fields may use the extension. INTEGER affinity would convert
decimal text to REAL, so store larger values as fixed-width big-endian BLOBs.
Identifiers, counts, offsets and individual file lengths remain native integers.
"""

from __future__ import annotations

from .util import MAX_AGGREGATE, require

SIGNED_MAX = (1 << 63) - 1


def encode(value):
    require(
        type(value) is int and 0 <= value <= MAX_AGGREGATE,
        "SIZE_RANGE",
        "Expected a representable nonnegative byte count",
    )
    return value if value <= SIGNED_MAX else value.to_bytes(16, "big")


def decode(value):
    if type(value) is int and 0 <= value <= SIGNED_MAX:
        return value
    if isinstance(value, bytes) and len(value) == 16:
        number = int.from_bytes(value, "big")
        if SIGNED_MAX < number <= MAX_AGGREGATE:
            return number
    require(False, "QUANTITY", "Noncanonical AP2 byte count")


def add(left, right):
    """SQLite scalar addition without automatic conversion to floating point."""
    return encode(decode(left) + decode(right))


def check(db, version):
    """Validate stored types before importing or upgrading a schema 10+ image."""
    for table, fields in (
        ("destinations", ("capacity", "max_file", "reserve")),
        ("staging_members", ("reserve",)),
        ("nodes", ("total_bytes", "total_cost", "text_bytes")),
    ):
        conditions = []
        for field in fields:
            allowed = [f"(typeof({field})='integer' AND {field}>=0)"]
            if field in ("capacity", "max_file"):
                allowed.append(f"{field} IS NULL")
            if version >= 11:
                scope = "kind='directory' AND " if table == "nodes" else ""
                allowed.append(
                    f"({scope}typeof({field})='blob' AND length({field})=16 AND {field} BETWEEN ?1 AND ?2)"
                )
            conditions.append("(" + " OR ".join(allowed) + ")")
        limits = (encode(SIGNED_MAX + 1), encode(MAX_AGGREGATE)) if version >= 11 else ()
        row = db.execute(
            f"SELECT 1 FROM {table} WHERE NOT (" + " AND ".join(conditions) + ") LIMIT 1",
            limits,
        ).fetchone()
        require(row is None, "QUANTITY", "Invalid byte count in project", table=table)


def media(row):
    """Decode a destination, volume or staging member at the query boundary."""
    for field in ("capacity", "max_file", "reserve"):
        if field in row and (field == "reserve" or row[field] is not None):
            row[field] = decode(row[field])
    return row


class ByteSum:
    """Exact SQL aggregate for inventories which can exceed native SUM."""

    def __init__(self):
        self.total = 0

    def step(self, value):
        self.total += decode(value)

    def finalize(self):
        return encode(self.total)
