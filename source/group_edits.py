"""Review immutable group boundaries and locks against the saved plan."""

from __future__ import annotations

from dataclasses import replace

from . import capacity, membership, quantities
from .path_cache import PathCache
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


def _selected_parent(store, ident, selected, cache, progress, *, kept=()):
    """Return the nearest selected ancestor, or zero outside the selection.

    The ancestry iterator validates each edge. Memoize the answer for the
    first parent only, so siblings share the walk without retaining a deep
    path. An eviction just repeats the checked walk. Never share answers
    between different selections.
    """
    first = None
    found = 0
    for node in store.ancestry(ident):
        progress.check()
        parent = node["parent"]
        if parent is None:
            break
        if parent in selected or parent in kept:
            found = parent
            break
        known = cache.get(parent)
        if known is not None:
            found = known
            break
        if first is None:
            first = parent
    if first is not None:
        cache[first] = found
    return found


def check_disjoint(store, rows, folders, progress):
    cache = PathCache()
    for row in rows:
        require(
            not _selected_parent(store, row["id"], folders, cache, progress),
            "MOVE_OVERLAP",
            "A chosen folder already includes another selection",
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
    cache = PathCache()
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
        parent = _selected_parent(store, ident, folders, cache, progress, kept=kept)
        require(
            parent not in kept,
            "MOVE_OVERLAP",
            "Another retained folder already includes this entry",
        )
        folder = folders.get(parent)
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
