"""Repeatable replica verification; immutable copy receipts and separate events.

The operations journal owns verification history. Reconnecting a medium can
change OS device/inode values, so a read-only check binds the destination marker,
original copy receipt and sealed catalogue before reading any payload. It never
silently rebinds a destination for future writes.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import recovery, resources
from .compat import sql_bytes
from .artifacts import recovery_progress
from .contracts import Page
from .util import digest, hash_file, json_read, no_links, require, root_identity

MARKER = ".ap20-destination.json"
DATA = "AP20-archives"
VERIFICATION_KINDS = ("readback", "after_remount", "independent_readback")


def describe(row):
    """Distinguish original readback evidence from a recorded location."""
    receipt = json.loads(row["detail"])
    verification = receipt.get("verification") if isinstance(receipt, dict) else None
    checked = (
        isinstance(verification, dict)
        and receipt.get("format") == "AP20Replica/1"
        and receipt.get("state") == row["state"] == "COPY_READBACK"
        and all(receipt.get(key) == row[key] for key in ("id", "build_id", "destination_id"))
        and verification.get("state") == "CONTENTS_VERIFIED"
        and recovery.sha_text(verification.get("catalogue_sha256"))
    )
    return dict(row, detail=receipt, readback_recorded=checked)


def _check_outcome(copy, kind, result):
    """A successful operation can still report lost protection or unrelated evidence."""
    if not copy["readback_recorded"] or not isinstance(result, dict):
        return "REVIEW"
    verified = result.get("verification")
    if kind == "replica_verify":
        matched = (
            result.get("state") == "REPLICA_VERIFIED"
            and result.get("destination_id") == copy["destination_id"]
        )
    else:
        published = (
            result.get("reused") is False and result.get("publication") == "exclusive-copy-v1"
        )
        matched = (
            result.get("state") == "COPY_READBACK"
            and (result.get("reused") is True or published)
            and result.get("path") == copy["path"]
        )
    if (
        not isinstance(verified, dict)
        or not matched
        or result.get("replica_id") != copy["id"]
        or verified.get("state") != "CONTENTS_VERIFIED"
        or verified.get("catalogue_sha256") != copy["detail"]["verification"]["catalogue_sha256"]
    ):
        return "REVIEW"
    return _protection_outcome(verified)


def _protection_outcome(verified):
    parity = verified.get("parity_state")
    if parity == "DEGRADED":
        return "DEGRADED"
    return "VERIFIED" if parity in ("NOT_PRESENT", "VERIFIED") else "REVIEW"


def _last_check(store, copy, allowance):
    # Fetch only one report at a time, after paging the replicas. Finalization
    # and detachment share this journal but say nothing about content integrity.
    check = store.one(
        "SELECT id AS operation_id,kind,state,updated,CASE WHEN state='COMPLETE' AND "
        f"{sql_bytes('result')}<=? THEN result END AS report FROM operations WHERE id=("
        "SELECT e.operation_id FROM replica_verification_events e JOIN operations o "
        "ON o.id=e.operation_id WHERE e.replica_id=? AND o.kind IN ('replica_verify','copy','batch_item') "
        "ORDER BY e.created DESC,e.rowid DESC LIMIT 1)",
        (allowance, copy["id"]),
    )
    if check:
        raw = check.pop("report")
        check["outcome"] = _check_outcome(copy, check.pop("kind"), json.loads(raw) if raw else None)
    return check


def _assess(store, copy, allowance):
    """Apply new evidence first, keeping the original receipt independently readable."""
    check = _last_check(store, copy, allowance)
    copy["last_check"] = check
    if check:
        copy["check_outcome"] = check["outcome"]
    elif not copy["readback_recorded"]:
        copy["check_outcome"] = "REVIEW"
    else:
        # Older publications could succeed despite missing recovery files.
        # A receipt without a protection result needs a fresh check too.
        copy["check_outcome"] = _protection_outcome(copy["detail"]["verification"])
    return copy


def listing(store, filters, limit, offset):
    """Read historical checks alongside original receipts without opening media."""
    keys = [key for key in ("build_id", "destination_id") if filters.get(key)]
    where = " WHERE " + " AND ".join(key + "=?" for key in keys) if keys else ""
    rows = store.db.execute(
        "SELECT replicas.*, (SELECT kind FROM destinations d "
        "WHERE d.id=replicas.destination_id) AS destination_kind FROM replicas"
        + where
        + " ORDER BY created DESC,id LIMIT ? OFFSET ?",
        (*(filters[k] for k in keys), limit, offset),
    )
    allowance = resources.window().queue
    return [_assess(store, describe(row), allowance) for row in rows]


def _record(store, replica_id):
    row = store.one("SELECT * FROM replicas WHERE id=?", (replica_id,))
    require(row is not None, "REPLICA_MISSING", "Recorded replica was not found")
    return row


def inspect_source(store, replica_id, path, progress, *, packages=None, copying=False):
    """Bind a mounted location to a recorded copy without rebinding it for writes."""
    require(isinstance(replica_id, str) and replica_id, "REPLICA_MISSING", "Choose a recorded copy")
    row = describe(_record(store, replica_id))
    require(
        row["readback_recorded"],
        "REPLICA_READBACK_REQUIRED",
        "No matching completed readback receipt. Keep staging and inspect this copy with its matching reader.",
        replica_id=replica_id,
    )
    if copying:
        _assess(store, row, resources.window().queue)
        require(
            row["check_outcome"] == "VERIFIED",
            "REPLICA_CHECK_REQUIRED",
            "Review the last check and verify this copy again before using it as a source",
            replica_id=replica_id,
        )
    recorded = row["detail"]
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
    root, kit, refs = recovery.inspect_kit(
        location, packages, progress=recovery_progress(progress) if progress else None
    )
    index = kit["index"]
    catalogue_hash = kit["catalogue_sha256"]
    require(
        index["build_id"] == row["build_id"]
        and catalogue_hash == recorded["verification"]["catalogue_sha256"],
        "REPLICA_CATALOGUE_CHANGED",
        "Replica catalogue differs from the originally verified copy",
    )
    observed = root_identity(medium)
    original = {key: registered[key] for key in observed if key in registered}
    identity = {
        "replica_id": replica_id,
        "destination_id": row["destination_id"],
        "media_id": marker.get("media_id", marker["id"]),
        "path": str(location),
        "recorded_root_identity": original,
        "observed_root_identity": observed,
        "root_identity_changed": observed != original,
        "marker_sha256": hash_file(marker_path),
        "replica_receipt_sha256": hash_file(receipt_path),
        "catalogue_sha256": catalogue_hash,
    }
    return root, kit, refs, identity, destination["kind"]


def preflight(store, replica_id, path=None, kind="readback", note="", progress=None):
    require(kind in VERIFICATION_KINDS, "VERIFY_KIND", "Unknown verification context")
    require(isinstance(note, str) and len(note) <= 4096, "VERIFY_NOTE", "Note is too long")
    _, _, refs, identity, medium_kind = inspect_source(store, replica_id, path, progress)
    result = {
        **identity,
        "operation": "replica_verify",
        "kind": kind,
        "note": note,
        "context_basis": "operator_declared" if kind != "readback" else "current_readback",
        "packages": [ref["package_id"] for ref in refs],
        "physical_tape_qualified": False,
    }
    if medium_kind == "ltfs":
        if kind == "after_remount":
            from .ltfs_lifecycle import verification_context

            result["durability"] = verification_context(store, result)
            if result["durability"].get("post_remount_candidate") is True:
                result["context_basis"] = "native_mount_and_index_observed"
        else:
            result["durability"] = {"level": "MOUNTED_READBACK", "physical_tape_qualified": False}
    result["approval"] = digest(result)
    return result


def verify(store, replica_id, progress, approval, path=None, kind="readback", note=""):
    review = preflight(store, replica_id, path, kind, note, progress)
    require(review["approval"] == approval, "APPROVAL", "Replica verification review changed")
    progress.event("INFO", "REPLICA_VERIFICATION_BEGIN", **review)
    result = recovery.run(review["path"], progress=recovery_progress(progress))
    if review.get("durability", {}).get("post_remount_candidate") is True:
        root, _, refs = recovery.inspect(review["path"], progress=recovery_progress(progress))
        for ref in refs:
            receipt, _, _ = recovery.validate_receipt(
                root, ref, recovery_progress(progress), hash_payload=False
            )
            recovery.sidecar_status(root, receipt, recovery_progress(progress), required=True)
    after = preflight(store, replica_id, path, kind, note, progress)
    require(
        after == review, "REPLICA_CHANGED", "Medium or copy identity changed during verification"
    )
    verified = {
        **review,
        "state": "REPLICA_VERIFIED",
        "verification": result,
        "history": "Separate verification event; original copy receipt remains unchanged",
    }
    if review.get("durability", {}).get("post_remount_candidate") is True:
        verified["durability"] = {**review["durability"], "level": "POST_REMOUNT_READBACK"}
        from .ltfs_lifecycle import compact_post_remount

        verified = compact_post_remount(verified)
    return verified


def history(store, replica_id, limit=100, offset=0):
    _record(store, replica_id)
    Page(limit, offset)
    rows, total = store.operation_page(limit, offset, replica_id=replica_id)
    return {
        "replica_id": replica_id,
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
