"""Repeatable replica verification; immutable copy receipts and separate events.

The operations journal owns verification history. Reconnecting a medium can
change OS device/inode values, so a read-only check binds the destination marker,
original copy receipt and sealed catalogue before reading any payload. It never
silently rebinds a destination for future writes.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import recovery
from .artifacts import recovery_progress
from .destinations import DATA, MARKER
from .util import digest, hash_file, json_read, no_links, require, root_identity

VERIFICATION_KINDS = ("readback", "after_remount", "independent_readback")


def _record(store, replica_id):
    row = store.one("SELECT * FROM replicas WHERE id=?", (replica_id,))
    require(row is not None, "REPLICA_MISSING", "Recorded replica was not found")
    return row


def preflight(store, replica_id, path=None, kind="readback", note="", progress=None):
    require(kind in VERIFICATION_KINDS, "VERIFY_KIND", "Unknown verification context")
    require(isinstance(note, str) and len(note) <= 4096, "VERIFY_NOTE", "Note is too long")
    row = _record(store, replica_id)
    recorded = json.loads(row["detail"])
    location = no_links(Path(path or row["path"]))
    require(location.is_dir(), "REPLICA_OFFLINE", "Replica directory is unavailable")
    require(location.parent.name == DATA, "REPLICA_PATH", "Choose the recorded replica directory")
    medium = location.parent.parent
    marker_path = no_links(medium / MARKER)
    marker = json_read(marker_path, 16384)
    destination = store.need("destinations", row["destination_id"])
    registered = json.loads(destination["identity"])
    require(
        marker.get("format") == "AP20Destination/1"
        and marker.get("id") == row["destination_id"]
        and hash_file(marker_path) == registered["marker_sha256"],
        "REPLICA_MEDIA_CHANGED",
        "Medium marker differs from the registered copy; no destination was rebound",
    )
    receipt_path = no_links(location / "REPLICA.json")
    receipt = json_read(receipt_path)
    require(
        receipt == recorded and receipt.get("id") == replica_id,
        "REPLICA_RECEIPT_CHANGED",
        "Replica receipt differs from the original copy evidence",
    )
    _, index, refs = recovery.inspect(
        location, progress=recovery_progress(progress) if progress else None
    )
    catalogue_hash = hash_file(location / "ARCHIVE.json")
    require(
        index["build_id"] == row["build_id"]
        and catalogue_hash == recorded["verification"]["catalogue_sha256"],
        "REPLICA_CATALOGUE_CHANGED",
        "Replica catalogue differs from the originally verified copy",
    )
    observed = root_identity(medium)
    original = {key: registered[key] for key in observed if key in registered}
    result = {
        "operation": "replica_verify",
        "replica_id": replica_id,
        "destination_id": row["destination_id"],
        "media_id": marker.get("media_id", marker["id"]),
        "path": str(location),
        "kind": kind,
        "note": note,
        "context_basis": "operator_declared" if kind != "readback" else "current_readback",
        "recorded_root_identity": original,
        "observed_root_identity": observed,
        "root_identity_changed": observed != original,
        "marker_sha256": hash_file(marker_path),
        "replica_receipt_sha256": hash_file(receipt_path),
        "catalogue_sha256": catalogue_hash,
        "packages": [ref["package_id"] for ref in refs],
        "physical_tape_qualified": False,
    }
    result["approval"] = digest(result)
    return result


def verify(store, replica_id, progress, approval, path=None, kind="readback", note=""):
    review = preflight(store, replica_id, path, kind, note, progress)
    require(review["approval"] == approval, "APPROVAL", "Replica verification review changed")
    progress.event("INFO", "REPLICA_VERIFICATION_BEGIN", **review)
    result = recovery.run(review["path"], progress=recovery_progress(progress))
    after = preflight(store, replica_id, path, kind, note, progress)
    require(
        after == review, "REPLICA_CHANGED", "Medium or copy identity changed during verification"
    )
    return {
        **review,
        "state": "REPLICA_VERIFIED",
        "verification": result,
        "history": "Separate verification event; original copy receipt remains unchanged",
    }


def history(store, replica_id, limit=100, offset=0):
    _record(store, replica_id)
    require(
        type(limit) is int and 1 <= limit <= 1000 and type(offset) is int and offset >= 0,
        "PAGE",
        "Invalid verification history page",
    )
    # Application serializes arguments canonically. The identifier is generated
    # locally and has no SQL wildcard characters; the SQL value is parameterized.
    needle = '%"replica_id":' + json.dumps(replica_id, ensure_ascii=True) + "%"
    args = (needle,)
    where = "kind='replica_verify' AND arguments LIKE ?"
    total = store.db.execute("SELECT COUNT(*) FROM operations WHERE " + where, args).fetchone()[0]
    rows = store.rows(
        "SELECT id,state,created,updated,arguments,result,error FROM operations WHERE "
        + where
        + " ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset),
    )
    for row in rows:
        for key in ("arguments", "result", "error"):
            row[key] = json.loads(row[key]) if row[key] else None
    return {
        "replica_id": replica_id,
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
