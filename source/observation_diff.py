"""Bounded comparisons of immutable observations; never open source payloads."""

from __future__ import annotations

from contextlib import ExitStack, closing
import json

from .recovery import sha_text
from .traversal import MAX_PATH_BYTES
from .util import require

FIELDS = (
    "kind",
    "size",
    "mtime_ns",
    "ctime_ns",
    "mode",
    "device",
    "inode",
    "attributes",
    "eligible",
    "sha256",
    "inferred",
)


def _root(store, snapshot_id):
    root = store.one(
        "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL", (snapshot_id,)
    )
    require(
        root is not None and root["kind"] == "directory",
        "SCAN_DIFF_TREE",
        "Observation does not have a directory root",
        snapshot_id=snapshot_id,
    )
    return root


def _children(db, handles, snapshot, parent, resume):
    if parent is None:
        return iter(())
    sql = "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent=?"
    params = [snapshot, parent]
    if resume is not None:
        sql += " AND name > ? COLLATE BINARY"
        params.append(resume)
    return handles.enter_context(closing(db.execute(sql + " ORDER BY name COLLATE BINARY", params)))


def _siblings(left, right):
    old, new = next(left, None), next(right, None)
    while old is not None or new is not None:
        if new is None or old is not None and old["name"] < new["name"]:
            yield old, None
            old = next(left, None)
        elif old is None or new["name"] < old["name"]:
            yield None, new
            new = next(right, None)
        else:
            yield old, new
            old, new = next(left, None), next(right, None)


def _directory_id(row):
    return row["id"] if row is not None and row["kind"] == "directory" else None


def _walk(store, before, after, progress):
    """Merge siblings in component order. The yielded path is borrowed until next().

    Keep just two open child cursors. On ascent seek past the completed
    directory using node_name(parent,name). A node has one parent, so a
    cycle cannot be reachable from a root. compare() checks coverage.
    """
    old, new = _root(store, before), _root(store, after)
    path = []
    yield path, old, new
    parents = [(old["id"], new["id"], 0)]
    resume = None
    while parents:
        progress.check()
        first, second, prefix_bytes = parents[-1]
        with ExitStack() as handles:
            left = _children(store.db, handles, before, first, resume)
            right = _children(store.db, handles, after, second, resume)
            for old, new in _siblings(left, right):
                progress.check()
                name = (old if old is not None else new)["name"]
                require(
                    isinstance(name, str)
                    and name not in ("", ".", "..")
                    and not any(c in name for c in ("/", "\\", "\0")),
                    "SCAN_DIFF_TREE",
                    "Observation contains an invalid child name",
                )
                length = prefix_bytes + len(name.encode("utf-8"))
                require(
                    length <= MAX_PATH_BYTES,
                    "SCAN_DIFF_TREE",
                    "Observation path exceeds the inventory byte limit",
                )
                path.append(name)
                yield path, old, new
                a, b = _directory_id(old), _directory_id(new)
                if a is not None or b is not None:
                    parents.append((a, b, length + 1))
                    resume = None
                    break
                path.pop()
            else:
                parents.pop()
                resume = path.pop() if path else None


def _content(before, after):
    if before["kind"] != "file" or after["kind"] != "file":
        return "not_comparable_regular_files"
    if before["size"] != after["size"]:
        return "recorded_size_differs"
    if sha_text(before["sha256"]) and sha_text(after["sha256"]):
        return (
            "recorded_hash_equal"
            if before["sha256"] == after["sha256"]
            else "recorded_hash_differs"
        )
    return "contents_not_compared"


def _coverage(scan):
    counts = json.loads(scan["counts"])
    errors = counts.get("errors", 0)
    if errors:
        state = "INCOMPLETE"
    elif scan["backend"] != "filesystem":
        state = "UNPROVEN"
    elif scan["state"] == "REVIEW" or counts.get("excluded"):
        state = "REVIEW"
    else:
        state = "ENUMERATED"
    return {
        "state": state,
        "backend": scan["backend"],
        "issues": counts.get("issues", 0),
        "errors": errors,
        "excluded": counts.get("excluded", 0),
    }


def compare(store, snapshot_id, target_snapshot_id, progress, limit=100, offset=0):
    """Compare target (before) to snapshot (after), returning a bounded change page."""
    require(
        type(limit) is int and 1 <= limit <= 1000 and type(offset) is int and offset >= 0,
        "PAGE",
        "Invalid comparison page",
    )
    after = store.need("snapshots", snapshot_id)
    before = store.need("snapshots", target_snapshot_id)
    require(
        after["source_id"] == before["source_id"],
        "SCAN_DIFF_SOURCE",
        "Compare observations of the same registered Source ID",
    )
    require(
        after["state"] in ("COMPLETE", "REVIEW") and before["state"] in ("COMPLETE", "REVIEW"),
        "SCAN_DIFF_STATE",
        "Compare completed observations; running/failed scans are incomplete",
    )
    expected = sum(
        store.db.execute(
            "SELECT COUNT(*) FROM observed_nodes WHERE snapshot_id=?", (ident,)
        ).fetchone()[0]
        for ident in (target_snapshot_id, snapshot_id)
    )
    progress.phase("Compare observations", expected, "nodes")
    counts = {
        "added": 0,
        "removed": 0,
        "changed": 0,
        "unchanged_metadata": 0,
        "recorded_hash_equal": 0,
        "recorded_hash_differs": 0,
        "recorded_size_differs": 0,
        "contents_not_compared": 0,
    }
    rows, changed_total, consumed = [], 0, 0
    with closing(_walk(store, target_snapshot_id, snapshot_id, progress)) as pairs:
        for path, old, new in pairs:
            if new is None:
                change = "removed"
                fields = []
                evidence = "path_absent_from_later_observation"
                consumed += 1
            elif old is None:
                change = "added"
                fields = []
                evidence = "path_absent_from_earlier_observation"
                consumed += 1
            else:
                fields = [field for field in FIELDS if old[field] != new[field]]
                change = "changed" if fields else "unchanged_metadata"
                evidence = _content(old, new)
                if evidence in counts:
                    counts[evidence] += 1
                consumed += 2
            counts[change] += 1
            if change != "unchanged_metadata":
                if offset <= changed_total < offset + limit:
                    rows.append(
                        {
                            "path": "/".join(path),
                            "change": change,
                            "fields": fields,
                            "content_evidence": evidence,
                            "before": {key: old[key] for key in FIELDS} if old else None,
                            "after": {key: new[key] for key in FIELDS} if new else None,
                        }
                    )
                changed_total += 1
            if consumed % 128 < 2:
                progress.update(consumed, path[-1] if path else "")
        require(
            consumed == expected,
            "SCAN_DIFF_TREE",
            "Observation includes unreachable or inconsistent ancestry",
            expected=expected,
            visited=consumed,
        )
        progress.update(consumed)
    coverage = {"before": _coverage(before), "after": _coverage(after)}
    reconcile = any(side["state"] != "ENUMERATED" for side in coverage.values())
    basis = (
        "Recorded observations only. Equal size/mtime does not prove equal contents. "
        "A missing entry only establishes that one observation lacks the path."
    )
    if reconcile:
        basis += " Check the scan issues and reconcile coverage before treating a missing path as a deletion."
    return {
        "format": "ArchivistObservationDiff/1",
        "coverage": coverage,
        "requires_reconciliation": reconcile,
        "source_id": after["source_id"],
        "snapshot_id": snapshot_id,
        "target_snapshot_id": target_snapshot_id,
        "before_fingerprint": before["fingerprint"],
        "after_fingerprint": after["fingerprint"],
        "counts": counts,
        "total": changed_total,
        "rows": rows,
        "limit": limit,
        "offset": offset,
        "source_payloads_read": False,
        "comparison_order": "Path components in binary name order",
        "basis": basis,
    }
