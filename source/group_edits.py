"""Review immutable group boundaries and locks against the saved plan."""

from __future__ import annotations

from dataclasses import replace

from . import capacity, membership, quantities
from .util import require


def check_shape(changes):
    # Lock and split each need one unambiguous parent. A merge may use a
    # simultaneous encoding edit to reconcile its input groups.
    if "lock" in changes or "split" in changes:
        require(len(changes) == 1, "ARGUMENTS", "Save a lock change or split as its own revision")


def editable(locked, packages):
    for pid in packages:
        require(
            pid not in locked,
            "PACKAGE_LOCKED",
            f"Unlock {pid} in a separate revision before changing it.",
            package=pid,
        )


def move_exceptions(store, plan_id, roots, ids, progress):
    """Subtract disjoint descendants from the reviewed totals without walking their payloads."""
    require(
        isinstance(ids, list)
        and ids
        and all(type(i) is int and 0 < i < 2**63 for i in ids)
        and len(ids) == len(set(ids)),
        "MOVE_KEEP",
        "Choose distinct files or folders to keep in place",
    )
    folders = {row["id"]: row for row in roots if row["kind"] == "directory"}
    kept = set(ids)
    files = size = text = 0
    examples = []
    for ident in ids:
        progress.check()
        item = membership.member(store, plan_id, ident)
        require(
            item
            and item["eligible"]
            and item["kind"] in ("file", "directory")
            and item["total_files"] > 0,
            "MOVE_KEEP",
            "Only recorded entries with payload files can stay in place",
        )
        folder = None
        for node in store.ancestry(ident):
            parent = node["parent"]
            require(
                parent not in kept,
                "MOVE_OVERLAP",
                "Another retained folder already includes this entry",
            )
            if parent in folders:
                folder = folders[parent]
                break
        require(folder is not None, "MOVE_SCOPE", "Keep only entries below a selected folder")
        folder.setdefault("keep", set()).add(ident)
        folder["moving_files"] = (
            folder.get("moving_files", folder["total_files"]) - item["total_files"]
        )
        require(
            folder["moving_files"] >= 0,
            "PLAN_CHANGED",
            "Retained entries exceed their recorded folder",
        )
        files += item["total_files"]
        size += quantities.decode(item["total_bytes"])
        text += quantities.decode(item["text_bytes"])
        if len(examples) < 5:
            examples.append(store.observed_path(item))
    return {"node_ids": ids, "files": files, "logical_bytes": size, "examples": examples}, text


def _payloads(store, plan, packages, action, minimum=1):
    require(
        isinstance(packages, list)
        and len(packages) >= minimum
        and all(isinstance(pid, str) and pid for pid in packages)
        and len(set(packages)) == len(packages),
        action,
        f"Select at least {minimum} distinct payload package(s)",
    )
    for pid in packages:
        row = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan, pid))
        require(row, "PACKAGE", "Unknown package", package=pid)
        require(
            row["kind"] == "data", action + "_SCOPE", "Select only payload packages", package=pid
        )
        yield row


def change_locks(store, plan, policy, request):
    require(
        isinstance(request, dict)
        and set(request) == {"packages", "locked"}
        and type(request["locked"]) is bool,
        "LOCK",
        "Select packages and choose lock or unlock",
    )
    locked = set(policy.locked_packages)
    before = len(locked)
    for row in _payloads(store, plan, request["packages"], "LOCK"):
        if request["locked"]:
            locked.add(row["id"])
        else:
            locked.discard(row["id"])
    count = abs(len(locked) - before)
    require(count, "LOCK", "All selected packages already have this setting")
    return replace(policy, locked_packages=tuple(sorted(locked))), {
        "changed": count,
        "total": len(locked),
    }


def split_point(store, plan, policy, request):
    require(
        isinstance(request, dict) and set(request) == {"package_id", "after"},
        "SPLIT",
        "Choose a package and the number of files to keep in the first group",
    )
    (row,) = _payloads(store, plan, [request["package_id"]], "SPLIT")
    editable(policy.locked_packages, [row["id"]])
    first, total = request["after"], row["file_count"]
    require(
        type(first) is int and 0 < first < total, "SPLIT", "Each group must keep at least one file"
    )
    left, right = membership.page(store, plan, row["id"], 2, first - 1, total=total)
    return {
        "package_id": row["id"],
        "files": [first, total - first],
        "last_kept": store.observed_path(left),
        "first_moved": store.observed_path(right),
        "codec": row["codec"],
        "level": row["level"],
    }, right["id"]


def merge_summary(store, plan, policy, packages, settings=None):
    rows = _payloads(store, plan, packages, "MERGE", 2)
    first = next(rows)
    editable(set(policy.locked_packages), packages)
    settings = settings or {}

    def recipe(row):
        return settings.get(row["id"], (row["codec"], row["level"]))

    codec, level = recipe(first)
    count, size = first["file_count"], first["logical_bytes"]
    for row in rows:
        require(
            row["snapshot_id"] == first["snapshot_id"] and recipe(row) == (codec, level),
            "MERGE_SCOPE",
            "Merge requires payload packages from one scan with the same codec settings",
        )
        count += row["file_count"]
        size += row["logical_bytes"]
    capacity.require_readable_count(count)
    return {
        "target": first["id"],
        "files": count,
        "logical_bytes": size,
        "codec": codec,
        "level": level,
        "over_maximum": size > policy.maximum,
    }
