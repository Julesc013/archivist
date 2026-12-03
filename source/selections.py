"""Frozen package-selection receipts with cursor-checked metadata closure.

A receipt is review evidence, not approval or permission to change an archive.
Criteria stay compact; their exact package membership and namespaces are checked
again against the saved immutable plan before an operation receives package IDs.
"""

from __future__ import annotations

import hashlib
import re

from .util import canonical, digest, require

FORMAT = "ArchivistPackageSelection/1"
MAX_BYTES = 64 * 1024
FIELDS = (
    "id",
    "logical_id",
    "snapshot_id",
    "kind",
    "anchor",
    "reason",
    "codec",
    "level",
    "logical_bytes",
    "estimated_bytes",
    "file_count",
    "dir_count",
    "status",
    "namespace",
)


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 128 and "\0" not in value


def criteria(value):
    require(isinstance(value, dict), "SELECTION_CRITERIA", "Selection criteria must be an object")
    require(
        set(value) <= {"snapshot_ids", "package_ids", "query", "kind"},
        "SELECTION_CRITERIA",
        "Unknown selection criterion",
    )
    require(
        len(canonical(value)) <= MAX_BYTES, "SELECTION_CRITERIA", "Selection criteria are too large"
    )
    result = {}
    for key, maximum in (("snapshot_ids", 256), ("package_ids", 512)):
        if key not in value:
            continue
        items = value[key]
        require(
            isinstance(items, list)
            and 0 < len(items) <= maximum
            and all(_identifier(item) for item in items)
            and len(set(items)) == len(items),
            "SELECTION_CRITERIA",
            "Explicit selection IDs must be a nonempty bounded unique list",
            criterion=key,
            maximum=maximum,
        )
        result[key] = sorted(items)
    if "query" in value:
        query = value["query"]
        require(
            isinstance(query, str) and len(query) <= 4096 and "\0" not in query,
            "SELECTION_CRITERIA",
            "Invalid literal package search",
        )
        if query:
            result["query"] = query
    if "kind" in value:
        require(
            value["kind"] in ("data", "directories"), "SELECTION_CRITERIA", "Unknown package kind"
        )
        result["kind"] = value["kind"]
    return result


def _query(store, plan_id, selected):
    clauses, values = ["p.plan_id=?"], [plan_id]
    for key, column, table in (
        ("snapshot_ids", "snapshot_id", "plan_sources"),
        ("package_ids", "id", "packages"),
    ):
        if key not in selected:
            continue
        items = selected[key]
        marks = ",".join("?" for _ in items)
        found = store.db.execute(
            "SELECT COUNT(*) FROM "
            + table
            + " WHERE plan_id=? AND "
            + column
            + " IN ("
            + marks
            + ")",
            (plan_id, *items),
        ).fetchone()[0]
        require(
            found == len(items),
            "SELECTION_CRITERIA",
            "Selection names IDs outside this plan",
            criterion=key,
        )
        clauses.append("p." + column + " IN (" + marks + ")")
        values.extend(items)
    if selected.get("kind"):
        clauses.append("p.kind=?")
        values.append(selected["kind"])
    if selected.get("query"):
        # Literal substring semantics match the paginated packages operation.
        # '%' and '_' are ordinary characters, never wildcard expansion.
        clauses.append("(INSTR(LOWER(p.id),LOWER(?))>0 OR INSTR(LOWER(p.anchor),LOWER(?))>0)")
        values.extend([selected["query"], selected["query"]])
    sql = (
        "WITH matched AS (SELECT p.* FROM packages p WHERE " + " AND ".join(clauses) + "), "
        "chosen AS (SELECT m.*,1 AS direct_match FROM matched m UNION ALL "
        "SELECT p.*,0 AS direct_match FROM packages p WHERE p.plan_id=? AND p.kind='directories' "
        "AND p.snapshot_id IN (SELECT snapshot_id FROM matched) "
        "AND p.id NOT IN (SELECT id FROM matched)) "
    )
    return sql, (*values, plan_id)


def create(store, plan_id, selected, progress, *, collect_ids=False):
    """Freeze exact closure in deterministic order without retaining package rows."""
    require(_identifier(plan_id), "SELECTION_PLAN", "Invalid selection plan")
    plan = store.need("plans", plan_id)
    require(
        isinstance(plan.get("fingerprint"), str)
        and re.fullmatch(r"[0-9a-f]{64}", plan["fingerprint"]) is not None,
        "SELECTION_PLAN",
        "Selection requires a finalized immutable plan",
    )
    selected = criteria(selected)
    sql, values = _query(store, plan_id, selected)
    summary = store.db.execute(
        sql + "SELECT COUNT(DISTINCT sn.source_id),COUNT(DISTINCT c.snapshot_id),"
        "COUNT(DISTINCT ps.namespace) FROM chosen c "
        "JOIN plan_sources ps ON ps.plan_id=c.plan_id AND ps.snapshot_id=c.snapshot_id "
        "JOIN snapshots sn ON sn.id=c.snapshot_id",
        values,
    ).fetchone()
    progress.phase("Freeze package selection", None, "packages")
    hasher = hashlib.sha256(b"ArchivistPackageSelectionMembers/1\n")
    count = matched = metadata = 0
    ids = [] if collect_ids else None
    for row in store.db.execute(
        sql + "SELECT c.*,ps.namespace FROM chosen c "
        "JOIN plan_sources ps ON ps.plan_id=c.plan_id AND ps.snapshot_id=c.snapshot_id ORDER BY c.id",
        values,
    ):
        progress.check()
        hasher.update(canonical([row[key] for key in FIELDS]))
        hasher.update(b"\n")
        count += 1
        matched += row["direct_match"]
        metadata += row["kind"] == "directories"
        if ids is not None:
            ids.append(row["id"])
        if count % 1024 == 0:
            progress.update(count, row["id"])
    require(matched > 0 and count > 0, "SELECTION_EMPTY", "No packages match the frozen criteria")
    progress.update(count)
    receipt = {
        "format": FORMAT,
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "criteria": selected,
        "matched_count": matched,
        "package_count": count,
        "metadata_count": metadata,
        "source_count": summary[0],
        "snapshot_count": summary[1],
        "namespace_count": summary[2],
        "package_digest": hasher.hexdigest(),
    }
    receipt["selection_digest"] = digest(receipt)
    return (receipt, ids) if collect_ids else receipt


def resolve(store, receipt, progress):
    """Validate compact intent, then adapt to existing service package-ID inputs."""
    require(
        isinstance(receipt, dict) and receipt.get("format") == FORMAT,
        "SELECTION_FORMAT",
        "Unsupported frozen package selection",
    )
    require(
        len(canonical(receipt)) <= MAX_BYTES, "SELECTION_FORMAT", "Selection receipt is too large"
    )
    checked, ids = create(
        store, receipt.get("plan_id"), receipt.get("criteria"), progress, collect_ids=True
    )
    require(
        canonical(receipt) == canonical(checked),
        "SELECTION_CHANGED",
        "Frozen package selection no longer matches its exact plan membership and namespaces",
    )
    return checked, ids
