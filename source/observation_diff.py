"""Bounded comparisons of immutable observations; never open source payloads."""

from __future__ import annotations

from .recovery import sha_text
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
MAX_DEPTH = 1024


def _walk(store, snapshot_id, progress):
    """Yield component-ordered records using indexed child cursors, not a full path map.

    The existing unique (snapshot_id,parent,name) index provides child ordering.
    Python retains one cursor/name per directory depth and one yielded row.
    """
    root = store.one(
        "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL", (snapshot_id,)
    )
    require(
        root is not None and root["kind"] == "directory",
        "SCAN_DIFF_TREE",
        "Observation does not have a directory root",
        snapshot_id=snapshot_id,
    )
    names, cursors, ancestors = [], [], set()

    def enter(row):
        require(
            row["id"] not in ancestors and len(cursors) < MAX_DEPTH,
            "SCAN_DIFF_DEPTH",
            "Observation ancestry is cyclic or exceeds the 1024-level comparison limit",
        )
        ancestors.add(row["id"])
        cursor = store.db.execute(
            "SELECT * FROM observed_nodes WHERE snapshot_id=? AND parent=? ORDER BY name COLLATE BINARY",
            (snapshot_id, row["id"]),
        )
        cursors.append((row["id"], cursor))

    try:
        yield (), root
        enter(root)
        while cursors:
            progress.check()
            ident, cursor = cursors[-1]
            value = cursor.fetchone()
            if value is None:
                cursor.close()
                cursors.pop()
                ancestors.remove(ident)
                if names:
                    names.pop()
                continue
            row = dict(value)
            require(
                row["name"] and "/" not in row["name"] and row["name"] not in (".", ".."),
                "SCAN_DIFF_TREE",
                "Observation contains an invalid child name",
            )
            names.append(row["name"])
            yield tuple(names), row
            if row["kind"] == "directory":
                enter(row)
            else:
                names.pop()
    finally:
        for _, cursor in cursors:
            cursor.close()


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
    left_stream = _walk(store, target_snapshot_id, progress)
    right_stream = _walk(store, snapshot_id, progress)
    try:
        left, right = next(left_stream, None), next(right_stream, None)
        while left is not None or right is not None:
            progress.check()
            if right is None or left is not None and left[0] < right[0]:
                path, old = left
                new = None
                change = "removed"
                fields = []
                evidence = "path_absent_from_later_observation"
                left = next(left_stream, None)
                consumed += 1
            elif left is None or right[0] < left[0]:
                path, new = right
                old = None
                change = "added"
                fields = []
                evidence = "path_absent_from_earlier_observation"
                right = next(right_stream, None)
                consumed += 1
            else:
                path, old, new = left[0], left[1], right[1]
                fields = [field for field in FIELDS if old[field] != new[field]]
                change = "changed" if fields else "unchanged_metadata"
                evidence = _content(old, new)
                if evidence in counts:
                    counts[evidence] += 1
                left, right = next(left_stream, None), next(right_stream, None)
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
                progress.update(consumed, "/".join(path))
        require(
            consumed == expected,
            "SCAN_DIFF_TREE",
            "Observation includes unreachable or inconsistent ancestry",
            expected=expected,
            visited=consumed,
        )
        progress.update(consumed)
    finally:
        left_stream.close()
        right_stream.close()
    return {
        "format": "ArchivistObservationDiff/1",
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
        "basis": "Recorded observations only. Equal size/mtime does not prove equal contents. Added/removed means absent from one observation, not proof about current disks.",
    }
