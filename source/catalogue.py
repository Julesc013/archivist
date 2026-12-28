"""Bounded catalogue queries shared by the command line and browser interface.

Searching verified manifests does not read or verify archive payload contents.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from typing import Any

from . import recovery
from .contracts import Page
from .owner_schema import MAX_SPAN
from .progress import Progress
from .store import Store
from .util import digest, require


def metadata_selection(
    index: dict[str, Any],
    matched: set[str],
    package_namespaces: dict[str, set[str]],
    metadata: dict[str, set[str]],
) -> dict[str, Any]:
    """Describe a recoverable metadata closure without inventing absent objects.

    New catalogues declare all plan dependencies, including IDs absent from a
    partial replica. A legacy partial set cannot establish that no additional
    directory-metadata packages exist elsewhere. Completeness here covers the
    matched packages' directory metadata, never all payloads in a subtree.
    """
    present = set(package_namespaces)
    directory_packages = set().union(*metadata.values()) if metadata else set()
    namespaces = set().union(*(package_namespaces[p] for p in matched)) if matched else set()
    required = set().union(*(metadata.get(ns, set()) for ns in namespaces)) if namespaces else set()
    unknown = not matched
    declarations, _ = recovery.directory_dependencies(index)
    grouped = isinstance(declarations, recovery.DirectoryGroups)
    declared = grouped or "directory_metadata_dependencies" in index
    if declared and not grouped:
        recovery.check(isinstance(declarations, dict), "Invalid directory-metadata dependencies")
        recovery.check(
            len(declarations) <= index["planned_packages"],
            "Too many directory-metadata dependency declarations",
        )
        for package, dependencies in declarations.items():
            recovery.check(
                isinstance(package, str) and re.fullmatch(r"P\d{6,}", package) is not None,
                "Invalid package ID in directory-metadata dependencies",
            )
            recovery.check(
                isinstance(dependencies, list)
                and len(dependencies) <= index["planned_packages"]
                and all(
                    isinstance(item, str) and re.fullmatch(r"P\d{6,}", item) is not None
                    for item in dependencies
                ),
                "Invalid directory-metadata dependency list",
            )
            recovery.check(
                len(dependencies) == len(set(dependencies)) and package not in dependencies,
                "Duplicate or self-referencing directory-metadata dependency",
            )
    if declared:
        payloads = matched - directory_packages
        for package in payloads:
            related = declarations.get(package)
            if related is None:
                unknown = True
                continue
            for dependency in related:
                if dependency in present:
                    recovery.check(
                        dependency in directory_packages,
                        "Required dependency is not a directory-metadata package",
                    )
                    recovery.check(
                        package_namespaces[dependency] <= package_namespaces[package],
                        "Directory-metadata dependency belongs to a different source namespace",
                    )
                required.add(dependency)
        # A partial set containing only matching directory objects may omit more
        # metadata packages. Without a present payload declaration, their full
        # source closure is not knowable from this format's namespace mapping.
        if matched and not payloads and index["scope"] != "COMPLETE_PLAN":
            unknown = True
    elif index["scope"] != "COMPLETE_PLAN":
        unknown = True
    missing = required - present
    completeness = "missing" if missing else "unknown" if unknown else "complete"
    scope = {
        "complete": "Whole selected packages; all identified directory metadata dependencies are available",
        "missing": "Whole available selected packages; required directory metadata packages are missing from this archive set",
        "unknown": "Whole available selected packages; complete directory metadata coverage is unverified",
    }[completeness]
    return {
        "package_ids": sorted(matched | (required & present)),
        "metadata_package_ids": sorted((required & present) - matched),
        "required_metadata_package_ids": sorted(required),
        "missing_metadata_package_ids": sorted(missing),
        "metadata_completeness": completeness,
        "metadata_dependency_basis": "Declared plan dependencies"
        if declared
        else "Inferred within the logical-files-v1 profile from available manifests and archive-set scope",
        "restore_scope": scope,
    }


def find_members(
    bundle: str | Path,
    query: str,
    *,
    limit: int = 100,
    offset: int = 0,
    mode: str = "substring",
    kind: str | None = None,
    min_bytes: int | None = None,
    max_bytes: int | None = None,
    package_ids: list[str] | None = None,
    expect_catalogue_sha256: str | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Search sealed manifests, retaining only the requested result page in RAM.

    package_ids includes directory-only packages for matching source namespaces.
    Selecting those packages restores whole packages, not only matching members.
    """
    require(
        isinstance(query, str)
        and len(query) <= 4096
        and (
            query
            or kind is not None
            or min_bytes is not None
            or max_bytes is not None
            or package_ids is not None
        ),
        "QUERY",
        "Enter a path/name or choose a filter",
    )
    require(mode in ("substring", "subtree"), "QUERY_MODE", "Use substring or subtree")
    Page(limit, offset)
    require(kind in (None, "file", "directory"), "QUERY_KIND", "Choose files or directories")
    require(
        all(
            value is None or (type(value) is int and 0 <= value <= recovery.MAX_BYTES)
            for value in (min_bytes, max_bytes)
        )
        and (min_bytes is None or max_bytes is None or min_bytes <= max_bytes),
        "QUERY_SIZE",
        "Use nonnegative byte limits with minimum <= maximum",
    )
    require(
        package_ids is None
        or (
            isinstance(package_ids, list)
            and len(package_ids) <= recovery.MAX_PACKAGES
            and all(
                isinstance(value, str) and re.fullmatch(r"P\d{6,}", value) for value in package_ids
            )
            and len(package_ids) == len(set(package_ids))
        ),
        "QUERY_PACKAGES",
        "Choose distinct package IDs",
    )
    p = progress or Progress()
    p.check()
    root, kit, refs = recovery.inspect_kit(bundle, progress=p.recovery_callback())
    recovery.check_catalogue(kit, expect_catalogue_sha256)
    index = kit["index"]
    available = {ref["package_id"] for ref in refs}
    require(
        package_ids is None or set(package_ids) <= available,
        "QUERY_PACKAGES",
        "Filtered package is absent from this archive set",
    )
    package_filter = set(package_ids) if package_ids is not None else None
    needle = query.casefold() if mode == "substring" else query.rstrip("/")
    if mode == "subtree":
        recovery.parts(needle)
    p.phase("Search archive manifests", len(refs), "packages")
    p.set_overall(0, len(refs), "searched packages")
    rows: list[dict[str, Any]] = []
    matched: set[str] = set()
    metadata: dict[str, set[str]] = {}
    namespaces_by_package: dict[str, set[str]] = {}
    package_totals: dict[str, dict[str, Any]] = {}
    total = 0
    matched_bytes = matched_files = 0
    for ordinal, ref in enumerate(refs, 1):
        p.check()
        p.set_package(ref["package_id"], ordinal, len(refs))
        receipt, _, manifest = recovery.validate_receipt(
            root, ref, progress=p.recovery_callback(), hash_payload=False
        )
        p.phase("Search archive manifest", receipt["member_count"], "members")
        count = amount = 0
        directories_only = True
        package_namespaces: set[str] = set()
        for row in recovery.manifest_rows(manifest):
            count += 1
            amount += row["size"]
            directories_only = directories_only and row["kind"] == "directory"
            namespace = row["name"].split("/", 1)[0]
            package_namespaces.add(namespace)
            name = row["name"]
            match = (
                needle in name.casefold()
                if mode == "substring"
                else name == needle or name.startswith(needle + "/")
            )
            match = (
                match
                and (kind is None or row["kind"] == kind)
                and (min_bytes is None or row["size"] >= min_bytes)
                and (max_bytes is None or row["size"] <= max_bytes)
                and (package_filter is None or ref["package_id"] in package_filter)
            )
            if match:
                if offset <= total < offset + limit:
                    rows.append(
                        {
                            "path": name,
                            "kind": row["kind"],
                            "size": row["size"],
                            "package_id": ref["package_id"],
                        }
                    )
                total += 1
                matched_bytes += row["size"]
                matched_files += row["kind"] == "file"
                matched.add(ref["package_id"])
            if count % 1000 == 0:
                p.update(count, row["name"])
        recovery.check(
            count == receipt["member_count"] and amount == receipt["logical_bytes"],
            "Manifest counts differ from receipt",
        )
        if directories_only:
            for namespace in package_namespaces:
                metadata.setdefault(namespace, set()).add(ref["package_id"])
        namespaces_by_package[ref["package_id"]] = package_namespaces
        package_totals[ref["package_id"]] = {
            "members": count,
            "logical_bytes": amount,
            "encoded_bytes": receipt["artifact_bytes"],
            "codec": receipt["codec"],
        }
        p.update(count)
        p.set_overall(ordinal, len(refs), "searched packages")
    selection = metadata_selection(index, matched, namespaces_by_package, metadata)
    selected = [package_totals[ident] for ident in selection["package_ids"]]
    required_tools = ["zstd"] if any(row["codec"] == "zstd" for row in selected) else []
    p.set_package(None)
    return {
        "catalogue_sha256": kit["catalogue_sha256"],
        "query": query,
        "mode": mode,
        "filters": {
            "kind": kind,
            "min_bytes": min_bytes,
            "max_bytes": max_bytes,
            "package_ids": package_ids,
        },
        "total": total,
        "offset": offset,
        "limit": limit,
        "rows": rows,
        "matched_package_ids": sorted(matched),
        "scope": "CATALOGUE_SEARCH",
        "archive_set_scope": index.get("scope"),
        "payload_verified": False,
        "selection_summary": {
            "matched_files": matched_files,
            "matched_members": total,
            "matched_logical_bytes": matched_bytes,
            "whole_package_members": sum(row["members"] for row in selected),
            "whole_package_logical_bytes": sum(row["logical_bytes"] for row in selected),
            "encoded_payload_bytes": sum(row["encoded_bytes"] for row in selected),
            "additional_members": sum(row["members"] for row in selected) - total,
            "required_tools": required_tools,
            "missing_tools": [name for name in required_tools if shutil.which(name) is None],
            "extraction": "Whole selected packages, including members outside the search/filter match",
        },
        **selection,
    }


# Compare descriptors before opening a membership index. On both sides a
# package is unchanged only if its physical owner and recipe are identical.
_DIFF_SIDES = """
    WITH sides(side, plan, other) AS (VALUES(0, ?1, ?2), (1, ?2, ?1)),
    changed AS (
        SELECT side, coalesce(r.owner_id,p.plan_id) AS owner, p.id AS package,
               p.codec, p.level
        FROM sides s CROSS JOIN packages p ON p.plan_id=s.plan
        LEFT JOIN shared_packages r ON r.plan_id=p.plan_id AND r.package_id=p.id
        LEFT JOIN packages o ON o.plan_id=s.other AND o.id=p.id
        LEFT JOIN shared_packages t ON t.plan_id=o.plan_id AND t.package_id=o.id
        WHERE o.id IS NULL OR coalesce(r.owner_id,p.plan_id)<>coalesce(t.owner_id,o.plan_id)
           OR p.codec<>o.codec OR p.level<>o.level
    )
"""
# Seek each changed package, skipping holes in the global ID space. Only the
# bounded interval below can feed SQLite's grouping and ordering buffers.
_DIFF_FIRST = (
    _DIFF_SIDES
    + f"""
    SELECT min((SELECT max(r.node_id,?3+1) FROM owned_ranges r
                WHERE r.plan_id=c.owner AND r.package_id=c.package
                  AND r.node_id>?3-({MAX_SPAN}-1) AND r.node_id+(r.span-1)>?3
                ORDER BY r.node_id LIMIT 1))
    FROM changed c
"""
)
_DIFF_WINDOW = (
    _DIFF_SIDES
    + f"""
    , delta AS (
        SELECT m.id AS id,
               max(CASE WHEN side=0 THEN package END) AS before_package,
               max(CASE WHEN side=1 THEN package END) AS after_package,
               max(CASE WHEN side=0 THEN codec END) AS before_codec,
               max(CASE WHEN side=1 THEN codec END) AS after_codec,
               max(CASE WHEN side=0 THEN level END) AS before_level,
               max(CASE WHEN side=1 THEN level END) AS after_level
        FROM changed c CROSS JOIN owned_ranges r ON r.plan_id=c.owner AND r.package_id=c.package
        CROSS JOIN nodes m ON m.id BETWEEN max(?3,r.node_id) AND min(?4,r.node_id+(r.span-1))
        WHERE r.node_id BETWEEN ?3-({MAX_SPAN}-1) AND ?4 AND r.node_id+(r.span-1)>=?3
        AND (r.mask IS NULL OR owner_has(r.mask,m.id-r.node_id))
        GROUP BY m.id
    )
    SELECT *, CASE WHEN before_package IS NULL THEN 'ADDED'
                   WHEN after_package IS NULL THEN 'REMOVED'
                   WHEN before_package<>after_package THEN 'MOVED'
                   ELSE 'ENCODING_CHANGED' END AS change
    FROM delta
    WHERE before_package IS NOT after_package OR before_codec IS NOT after_codec
       OR before_level IS NOT after_level
    ORDER BY id
"""
)


def _diff_windows(store, pair, after, window, progress):
    while True:
        if progress:
            progress.check()
        first = store.db.execute(_DIFF_FIRST, (*pair, after)).fetchone()[0]
        if first is None:
            return
        after = min(first + window - 1, 2**63 - 1)
        yield after, store.db.execute(_DIFF_WINDOW, (*pair, first, after))


def diff_plans(
    store: Store,
    plan_id: str,
    target_plan_id: str,
    *,
    limit: int = 100,
    cursor=None,
    exact_total=False,
    offset: int = 0,
    progress=None,
) -> dict[str, Any]:
    """Page changes by ID. A cursor detects stale navigation, never grants authority."""
    pair = (plan_id, target_plan_id)
    plans = [store.need("plans", key) for key in pair]
    Page(limit, offset)
    require(type(exact_total) is bool, "PAGE", "Choose whether to count all changes")
    scope = [
        "plan-diff/node-id/1",
        store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        [[plan["id"], plan["fingerprint"]] for plan in plans],
    ]

    def token(last, count):
        return f"{last}.{count}." + digest([scope, last, count])

    after = seen = 0
    if cursor is not None:
        require(
            not offset
            and isinstance(cursor, str)
            and re.fullmatch(r"[1-9][0-9]{0,18}\.(?:0|[1-9][0-9]{0,18})\.[0-9a-f]{64}", cursor),
            "PAGE_CURSOR",
            "Invalid plan comparison cursor",
        )
        after, seen = map(int, cursor.split(".")[:2])
        require(
            seen <= after < 2**63 and token(after, seen) == cursor,
            "PAGE_CURSOR",
            "Comparison changed. Start again from the first page.",
        )

    rows = []
    # Explicit offsets retain the older, linear skip cost. Normal navigation
    # starts strictly after the last returned ID and asks for one extra match.
    skip = offset
    start = seen + skip
    continuation = None
    window = 4096 if exact_total else max(128, 2 * limit)
    for index, (high, changes) in enumerate(_diff_windows(store, pair, after, window, progress)):
        for candidate in changes:
            if len(rows) == limit and continuation is None:
                continuation = token(rows[-1]["id"], seen)
                if not exact_total:
                    break
            seen += 1
            if skip:
                skip -= 1
            elif len(rows) < limit:
                row = dict(candidate)
                node = store.one("SELECT kind,size FROM nodes WHERE id=?", (row["id"],))
                require(node is not None, "NODE_MISSING", "Comparison member is missing")
                row.update(node)
                row["path"] = store.path(row["id"])
                rows.append(row)
        if continuation and not exact_total:
            break
        # A one-file move can leave a large unchanged prefix in both
        # materialised groups. Bound the default page even without matches.
        if index >= 15 and not exact_total and not skip:
            continuation = token(high, seen)
            break

    before, after_locks = (
        set(json.loads(plan["policy"]).get("locked_packages", [])) for plan in plans
    )
    lock_changes = [
        {"locked": locked, "total": len(delta), "examples": sorted(delta)[:20]}
        for locked, delta in [(True, after_locks - before), (False, before - after_locks)]
        if delta
    ]
    return {
        **({"lock_changes": lock_changes} if lock_changes else {}),
        "before_plan": plan_id,
        "after_plan": target_plan_id,
        "rows": rows,
        "total": seen if exact_total or continuation is None else None,
        "offset": start,
        "next_cursor": continuation,
        "limit": limit,
        "comparison": "Observation node membership and encoding; not a filesystem rescan",
    }
