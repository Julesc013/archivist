"""Frozen package-selection receipts with cursor-checked metadata closure.

A receipt is review evidence, not approval or permission to change an archive.
Criteria stay compact; their exact package membership and namespaces are checked
again against the saved immutable plan before an operation receives package IDs.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from .compat import sql_bytes
from .util import Problem, canonical, digest, now, require, uid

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
        set(value) <= {"snapshot_ids", "package_ids", "query", "kind", "selection_id"},
        "SELECTION_CRITERIA",
        "Unknown selection criterion",
    )
    require(
        len(canonical(value)) <= MAX_BYTES, "SELECTION_CRITERIA", "Selection criteria are too large"
    )
    if "selection_id" in value:
        require(
            set(value) == {"selection_id"} and _identifier(value["selection_id"]),
            "SELECTION_CRITERIA",
            "A stored selection reference cannot be combined with other criteria",
        )
        return {"selection_id": value["selection_id"]}
    result = {}
    for key in ("snapshot_ids", "package_ids"):
        if key not in value:
            continue
        items = value[key]
        require(
            isinstance(items, list)
            and len(items) > 0
            and all(_identifier(item) for item in items)
            and len(set(items)) == len(items),
            "SELECTION_CRITERIA",
            "Explicit selection IDs must be a nonempty bounded unique list",
            criterion=key,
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
    if "selection_id" in selected:
        return (
            "WITH chosen AS (SELECT p.*,1 AS direct_match FROM packages p "
            "JOIN frozen_selection_members m ON m.plan_id=p.plan_id AND m.package_id=p.id "
            "WHERE m.selection_id=? AND p.plan_id=?) ",
            (selected["selection_id"], plan_id),
        )
    clauses, values = ["p.plan_id=?"], [plan_id]
    # Old builds have fewer bind slots. Keep values parameterized in both
    # cases, and never truncate a long selection to make a query fit.
    slots = getattr(store.db, "getlimit", None)
    capacity = slots(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) if slots else 999
    needed = sum(len(selected.get(k, ())) for k in ("snapshot_ids", "package_ids")) + 6
    packed = needed > capacity
    if packed:
        try:
            store.db.execute("SELECT 1 FROM json_each('[]')").fetchone()
        except sqlite3.OperationalError as exc:
            raise Problem(
                "SELECTION_CRITERIA",
                "This SQLite build lacks enough parameters and JSON support. Select by query or use a newer build.",
            ) from exc
    for key, column, table in (
        ("snapshot_ids", "snapshot_id", "plan_sources"),
        ("package_ids", "id", "packages"),
    ):
        if key not in selected:
            continue
        items = selected[key]
        marks = "SELECT value FROM json_each(?)" if packed else ",".join("?" for _ in items)
        bindings = [canonical(items).decode()] if packed else items
        found = store.db.execute(
            "SELECT COUNT(*) FROM "
            + table
            + " WHERE plan_id=? AND "
            + column
            + " IN ("
            + marks
            + ")",
            (plan_id, *bindings),
        ).fetchone()[0]
        require(
            found == len(items),
            "SELECTION_CRITERIA",
            "Selection names IDs outside this plan",
            criterion=key,
        )
        clauses.append("p." + column + " IN (" + marks + ")")
        values.extend(bindings)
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
    stored = _stored(store, selected["selection_id"]) if "selection_id" in selected else None
    if stored:
        require(
            stored[0]["plan_id"] == plan_id
            and stored[0]["plan_fingerprint"] == plan["fingerprint"],
            "SELECTION_PLAN",
            "Stored selection belongs to a different immutable plan",
        )
    sql, values = _query(store, plan_id, selected)
    result = _from_query(store, plan, selected, progress, sql, values, collect_ids=collect_ids)
    if "selection_id" in selected:
        header, expected = stored
        current = result[0] if collect_ids else result
        require(
            header["plan_id"] == plan_id
            and header["plan_fingerprint"] == plan["fingerprint"]
            and header["package_digest"] == current["package_digest"]
            and header["package_count"] == current["package_count"]
            and canonical(expected) == canonical(current),
            "SELECTION_CHANGED",
            "Stored selection membership, plan or receipt changed",
        )
    return result


def _from_query(store, plan, selected, progress, sql, values, *, collect_ids=False):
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
        "plan_id": plan["id"],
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
    require(
        len(canonical(receipt)) <= MAX_BYTES,
        "SELECTION_CRITERIA",
        "Frozen receipt exceeds its byte bound; narrow the explicit criteria",
    )
    return (receipt, ids) if collect_ids else receipt


def _stored(store, selection_id):
    row = store.one(
        "SELECT id,plan_id,plan_fingerprint,package_digest,package_count,"
        f"CASE WHEN {sql_bytes('receipt')}<=? THEN receipt END AS receipt "
        "FROM frozen_selections WHERE id=?",
        (MAX_BYTES, selection_id),
    )
    require(
        row is not None and row["receipt"] is not None,
        "SELECTION_REFERENCE",
        "Stored selection is missing or its receipt exceeds the byte bound",
    )
    try:
        receipt = json.loads(row["receipt"])
    except (ValueError, RecursionError) as exc:
        raise Problem("SELECTION_REFERENCE", "Stored selection receipt is invalid") from exc
    require(
        isinstance(receipt, dict),
        "SELECTION_REFERENCE",
        "Stored selection receipt must be an object",
    )
    return row, receipt


def freeze_members(store, plan_id, package_ids, progress):
    """Persist an arbitrary exact closed membership, without putting IDs in JSON.

    The caller owns the workspace writer lock. Acquire write intent before the
    first membership read: concurrent progress journaling must not invalidate a
    deferred read snapshot before its write upgrade. No commit occurs here:
    all groups and the containing operation publish together, or roll back.
    Identical immutable memberships reuse their existing checked reference.
    """
    if not store.db.in_transaction:
        store.db.execute("BEGIN IMMEDIATE")
    plan = store.need("plans", plan_id)
    require(
        isinstance(plan.get("fingerprint"), str)
        and re.fullmatch(r"[0-9a-f]{64}", plan["fingerprint"]),
        "SELECTION_PLAN",
        "Selection requires a finalized immutable plan",
    )
    store.db.execute("CREATE TEMP TABLE IF NOT EXISTS selection_input(id TEXT PRIMARY KEY)")
    store.db.execute("DELETE FROM selection_input")
    count = 0

    def values():
        nonlocal count
        for ident in package_ids:
            progress.check()
            require(_identifier(ident), "SELECTION_MEMBERS", "Invalid package in allocation group")
            count += 1
            yield (ident,)

    try:
        store.db.executemany("INSERT INTO selection_input VALUES(?)", values())
    except sqlite3.IntegrityError as exc:
        raise Problem("SELECTION_MEMBERS", "Allocation group repeats a package") from exc
    require(count > 0, "SELECTION_EMPTY", "Empty allocation groups have no copy selection")
    known = store.db.execute(
        "SELECT COUNT(*) FROM packages p JOIN selection_input i ON i.id=p.id WHERE p.plan_id=?",
        (plan_id,),
    ).fetchone()[0]
    require(known == count, "SELECTION_MEMBERS", "Allocation group names packages outside its plan")
    missing = store.db.execute(
        "SELECT p.id FROM packages p WHERE p.plan_id=? AND p.kind='directories' "
        "AND p.snapshot_id IN (SELECT m.snapshot_id FROM packages m JOIN selection_input i ON i.id=m.id WHERE m.plan_id=?) "
        "AND p.id NOT IN (SELECT id FROM selection_input) LIMIT 1",
        (plan_id, plan_id),
    ).fetchone()
    require(
        missing is None,
        "SELECTION_CLOSURE",
        "Allocation group lacks required directory metadata; it cannot be broadened after capacity planning",
    )
    ident = uid("selection")
    sql = "WITH chosen AS (SELECT p.*,1 AS direct_match FROM packages p JOIN selection_input i ON i.id=p.id WHERE p.plan_id=?) "
    receipt = _from_query(store, plan, {"selection_id": ident}, progress, sql, (plan_id,))
    existing = store.one(
        "SELECT id FROM frozen_selections WHERE plan_id=? AND plan_fingerprint=? AND package_digest=?",
        (plan_id, plan["fingerprint"], receipt["package_digest"]),
    )
    if existing:
        return create(store, plan_id, {"selection_id": existing["id"]}, progress)
    progress.check()
    store.db.execute(
        "INSERT INTO frozen_selections(id,plan_id,plan_fingerprint,package_digest,package_count,created,receipt) VALUES(?,?,?,?,?,?,?)",
        (
            ident,
            plan_id,
            plan["fingerprint"],
            receipt["package_digest"],
            count,
            now(),
            canonical(receipt).decode(),
        ),
    )
    store.db.execute(
        "INSERT INTO frozen_selection_members(selection_id,plan_id,package_id) SELECT ?,?,id FROM selection_input ORDER BY id",
        (ident, plan_id),
    )
    progress.check()
    return receipt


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


ACTIONS = frozenset(
    (
        "build",
        "preflight_build",
        "staging_build",
        "preflight_staging_build",
        "staging_allocate",
        "copy",
        "preflight_copy",
        "allocate",
        "collection_allocate",
        "freeze_allocation",
    )
)


def arguments(store, action, values, progress):
    """Bind compact public intent inside the same store used by its operation."""
    if "selection" not in values:
        return values, None
    args = dict(values)
    receipt = args.pop("selection")
    if receipt is None:
        return args, None
    require(action in ACTIONS, "SELECTION_ACTION", "This operation does not accept plan selections")
    require(
        args.get("packages") is None,
        "SELECTION_CONFLICT",
        "Choose either a frozen selection or explicit package IDs, never both",
    )
    checked, ids = resolve(store, receipt, progress)
    if action in ("copy", "preflight_copy"):
        from . import recovery

        require(
            args.get("expected_plan_id") in (None, checked["plan_id"]),
            "SELECTION_PLAN",
            "Copy plan differs from its frozen selection",
        )
        _, index, refs = recovery.inspect(args["bundle"], ids, progress.recovery_callback())
        require(
            index.get("plan_id") == checked["plan_id"]
            and index.get("plan_fingerprint") == checked["plan_fingerprint"],
            "SELECTION_PLAN",
            "Copy source catalogue does not implement the selected immutable plan",
        )
        require(
            {ref["package_id"] for ref in refs} == set(ids),
            "SELECTION_CHANGED",
            "Archive selection closure differs from the frozen plan selection",
        )
        args["expected_plan_id"] = checked["plan_id"]
    else:
        require(
            args.get("plan_id") == checked["plan_id"],
            "SELECTION_PLAN",
            "Operation plan differs from its frozen selection",
        )
    args["packages"] = ids
    return args, checked


def result(action, value, receipt):
    if receipt is None or not isinstance(value, dict):
        return value

    # Allocation groups remain concrete package-ID lists for the existing copy
    # handoff. Preflight and execution results need counts/digests rather than
    # transferring a huge array back to the browser that submitted a receipt.
    def project(item):
        if isinstance(item, dict):
            out = {}
            for key, child in item.items():
                if (
                    key
                    in {
                        "packages",
                        "selected_package_ids",
                        "verified_package_ids",
                        "reused_package_ids",
                        "payload_package_ids",
                        "directory_metadata_package_ids",
                        "metadata_package_ids",
                        "required_metadata_package_ids",
                        "missing_metadata_package_ids",
                        "build_packages",
                        "reusable",
                    }
                    and isinstance(child, list)
                    and len(child) > 100
                    and all(isinstance(v, str) for v in child)
                ):
                    out[key + "_count"] = len(child)
                    out[key + "_omitted"] = True
                else:
                    out[key] = project(child)
            return out
        if isinstance(item, list):
            return [project(child) for child in item]
        return item

    projected = (
        dict(value)
        if action in ("allocate", "collection_allocate", "staging_allocate")
        else project(value)
    )
    projected["selection"] = receipt
    return projected


def filter_packages(packages, ids):
    """Retain exact selected rows and necessary owner metadata for allocators."""
    if ids is None:
        return packages
    require(
        isinstance(ids, list)
        and bool(ids)
        and all(_identifier(ident) for ident in ids)
        and len(set(ids)) == len(ids),
        "PACKAGES",
        "Package IDs must be a nonempty unique list",
    )
    requested = set(ids)
    known = {row["id"] for row in packages}
    require(requested <= known, "PACKAGES", "Selected package is not part of the allocation plan")
    owners = {row["snapshot_id"] for row in packages if row["id"] in requested}
    return [
        row
        for row in packages
        if row["id"] in requested or (row["kind"] == "directories" and row["snapshot_id"] in owners)
    ]
