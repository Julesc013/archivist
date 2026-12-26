"""Explicit LTFS index, detached-mount and post-remount readback evidence.

Ordinary fsync is not the LTFS index protocol. The Linux adapter writes the
standard sync virtual xattr, records the observed index generation and retains
separate durable events. Nothing here ejects media or establishes physical tape
qualification. A lost completion record remains uncertain and never eligible.
"""

from __future__ import annotations

import json
import hashlib
import os
import re
import sys
from pathlib import Path

from . import ltfs_publication, recovery
from .compat import sql_bytes
from .util import Problem, digest, locked, no_links, now, require, root_identity

ADAPTER = "ltfs-sync-xattr-v1"


def _stream_digest(value):
    hashed = hashlib.sha256()
    encoder = json.JSONEncoder(
        ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    for fragment in encoder.iterencode(value):
        hashed.update(fragment.encode("ascii"))
    return hashed.hexdigest()


def compact_verification(result):
    """Bound durable lifecycle receipts while retaining exact readback identity."""
    fields = (
        "state",
        "catalogue_sha256",
        "packages",
        "members",
        "logical_bytes",
        "recovery_kit",
        "publication_state",
        "parity_state",
    )
    return {
        "format": "ArchivistReadbackSummary/1",
        **{key: result[key] for key in fields if key in result},
        "complete_result_sha256": _stream_digest(result),
        "package_results_omitted": True,
    }


def compact_post_remount(result):
    value = {**result, "verification": compact_verification(result["verification"])}
    selected = result.get("packages", [])
    value.update(package_count=len(selected), package_selection_sha256=_stream_digest(selected))
    if len(selected) > 100:
        value.update(packages=selected[:100], packages_omitted=True)
    return value


def _host():
    require(
        sys.platform.startswith("linux"),
        "LTFS_PLATFORM",
        "Index finalization currently requires the Linux mounted-LTFS adapter",
    )
    with open("/proc/sys/kernel/random/boot_id", "r", encoding="ascii") as stream:
        boot = stream.read(80).strip()
    require(
        re.fullmatch(r"[0-9a-f-]{36}", boot) is not None,
        "LTFS_HOST",
        "Boot identity was not observed",
    )
    return {"boot_id": boot, "mount_namespace": str(os.stat("/proc/self/ns/mnt").st_ino)}


def _attribute(descriptor, name):
    raw = os.getxattr(descriptor, "user.ltfs." + name)
    require(
        0 < len(raw) <= 4096,
        "LTFS_ATTRIBUTE",
        "LTFS virtual attribute is empty or oversized",
        attribute=name,
    )
    return raw.decode("utf-8", "strict").strip()


def observe(medium):
    medium = no_links(Path(medium))
    identity = root_identity(medium)
    facts = recovery.filesystem_facts(medium)
    require(
        sys.platform.startswith("linux")
        and "ltfs" in str(facts.get("driver") or "").lower()
        and facts.get("mount_id") is not None,
        "LTFS_OBSERVATION",
        "A native Linux LTFS mount identity is required",
    )
    mount = no_links(Path(facts["mount_path"]))
    descriptor = ltfs_publication._open_directory(mount)
    try:
        volume = _attribute(descriptor, "volumeUUID")
        generation = _attribute(descriptor, "indexGeneration")
        require(
            re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", volume)
            is not None,
            "LTFS_VOLUME",
            "LTFS volume UUID is malformed",
        )
        require(
            generation.isdecimal() and len(generation) <= 19 and 0 < int(generation) < 2**63,
            "LTFS_INDEX",
            "LTFS index generation is malformed",
        )
        opened = os.fstat(descriptor)
        require(
            str(opened.st_dev) == identity["device"],
            "LTFS_CHANGED",
            "LTFS root and selected medium are on different filesystems",
        )
    finally:
        os.close(descriptor)
    after = recovery.filesystem_facts(medium)
    require(
        root_identity(medium) == identity
        and all(
            after.get(key) == facts.get(key)
            for key in ("mount_id", "volume_id", "mount_path", "driver")
        ),
        "LTFS_CHANGED",
        "LTFS mount changed during observation",
    )
    return {
        "volume_uuid": volume.lower(),
        "index_generation": int(generation),
        "read_only": facts.get("read_only"),
        "mount_path": str(mount),
        "mount_instance": {
            **_host(),
            "mount_id": str(facts["mount_id"]),
            "device": str(facts["volume_id"]),
        },
    }


def _mount_absent(instance):
    host = _host()
    if host["boot_id"] != instance["boot_id"]:
        return True
    require(
        host["mount_namespace"] == instance["mount_namespace"],
        "LTFS_NAMESPACE",
        "Cannot establish mount absence from a different namespace",
    )
    consumed = 0
    with open("/proc/self/mountinfo", "r", encoding="utf-8", errors="surrogateescape") as stream:
        while True:
            line = stream.readline(65537)
            if not line:
                break
            consumed += len(line)
            require(
                len(line) <= 65536 and consumed <= 8 * 1024 * 1024,
                "LTFS_MOUNTS",
                "Mount observations exceed their bound",
            )
            fields = line.split()
            require(len(fields) >= 6, "LTFS_MOUNTS", "Malformed mount observation")
            if fields[0] == instance["mount_id"] or fields[2] == instance["device"]:
                return False
    return True


def _pointers(store, replica_id):
    return store.one("SELECT * FROM replica_lifecycle WHERE replica_id=?", (replica_id,)) or {}


def _event(store, operation_id, kind):
    if not operation_id:
        return None
    # Validate and fetch one event from the same snapshot. A character
    # count could admit an oversized multibyte receipt.
    row = store.one(
        "SELECT result FROM operations WHERE id=? AND kind=? AND state='COMPLETE' "
        f"AND {sql_bytes('result')}<=?",
        (operation_id, kind, 256 * 1024),
    )
    require(row is not None, "LTFS_EVIDENCE", "Lifecycle event is missing, incomplete or oversized")
    try:
        result = json.loads(row["result"])
    except (TypeError, ValueError, RecursionError) as exc:
        raise Problem("LTFS_EVIDENCE", "Invalid lifecycle event") from exc
    require(isinstance(result, dict), "LTFS_EVIDENCE", "Invalid lifecycle event")
    return {"operation_id": operation_id, "result_sha256": digest(result), "result": result}


def _finalization(store, replica_id):
    event = _event(
        store, _pointers(store, replica_id).get("finalized_operation_id"), "replica_finalize"
    )
    if event:
        require(
            event["result"].get("replica_id") == replica_id
            and event["result"].get("state") == "REPLICA_INDEX_FINALIZED",
            "LTFS_EVIDENCE",
            "Finalization event does not identify this replica",
        )
    return event


def preflight(store, replica_id, path=None, adapter=ADAPTER, progress=None):
    from . import replicas

    require(adapter == ADAPTER, "LTFS_ADAPTER", "Unknown LTFS finalization adapter")
    review = replicas.preflight(store, replica_id, path=path, progress=progress)
    dest = store.need("destinations", review["destination_id"])
    require(dest["kind"] == "ltfs", "LTFS_KIND", "Index finalization requires an LTFS replica")
    observed = observe(Path(review["path"]).parent.parent)
    require(
        observed["read_only"] is False,
        "LTFS_READ_ONLY",
        "Finalize the index on the writable mounted volume before remounting read-only",
    )
    result = {
        "operation": "replica_finalize",
        "replica_id": replica_id,
        "path": review["path"],
        "adapter": adapter,
        "replica": review,
        "observed": observed,
        "effect": "Full archive readback, then LTFS index sync; no unmount, eject or file deletion",
        "physical_tape_qualified": False,
    }
    # An automatic index flush may advance generation without changing intent.
    result["approval"] = digest(
        {
            **result,
            "observed": {
                key: value for key, value in observed.items() if key != "index_generation"
            },
        }
    )
    return result


def finalize(store, replica_id, progress, approval, path=None, adapter=ADAPTER):
    from . import replicas

    review = preflight(store, replica_id, path, adapter, progress)
    require(review["approval"] == approval, "APPROVAL", "LTFS finalization review changed")
    medium = Path(review["path"]).parent.parent
    with locked(medium / ".ap20-write.lock"):
        require(
            preflight(store, replica_id, path, adapter, progress)["approval"] == approval,
            "APPROVAL",
            "LTFS finalization identity changed while acquiring the medium lock",
        )
        verified = replicas.verify(
            store, replica_id, progress, review["replica"]["approval"], path=path
        )
        root, _, refs = recovery.inspect(review["path"], progress=progress.recovery_callback())
        for ref in refs:
            receipt, _, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            recovery.sidecar_status(root, receipt, progress.recovery_callback(), required=True)
        before = observe(medium)
        progress.phase("Finalize LTFS index", None, "operation")
        progress.check()
        descriptor = ltfs_publication._open_directory(before["mount_path"])
        try:
            require(
                str(os.fstat(descriptor).st_dev) == root_identity(medium)["device"],
                "LTFS_CHANGED",
                "LTFS mount changed before index sync",
            )
            os.setxattr(descriptor, "user.ltfs.sync", b"1")
        finally:
            os.close(descriptor)
        after = observe(medium)
        require(
            after["volume_uuid"] == before["volume_uuid"]
            and after["mount_instance"] == before["mount_instance"]
            and after["index_generation"] >= before["index_generation"],
            "LTFS_CHANGED",
            "Index sync did not retain the reviewed volume and generation",
        )
        progress.check()
    return {
        "state": "REPLICA_INDEX_FINALIZED",
        "replica_id": replica_id,
        "adapter": adapter,
        "catalogue_sha256": review["replica"]["catalogue_sha256"],
        "replica_receipt_sha256": review["replica"]["replica_receipt_sha256"],
        "observed": after,
        "mounted_readback": compact_verification(verified["verification"]),
        "physical_tape_qualified": False,
        "next": "Unmount, record observed detachment, remount and perform a separate after-remount readback",
    }


def bind_finalization(store, replica_id, expected_finalization=None):
    """Keep a delayed observation tied to the exact finalized index receipt."""
    event = _finalization(store, replica_id)
    require(
        event is not None,
        "LTFS_FINALIZATION_REQUIRED",
        "Record successful index finalization before detachment evidence",
    )
    selection = {
        "finalized_operation_id": event["operation_id"],
        "finalized_result_sha256": event["result_sha256"],
    }
    require(
        expected_finalization is None or selection == expected_finalization,
        "LTFS_FINALIZATION_CHANGED",
        "Index finalization changed. Check the current mount before recording detachment.",
    )
    return selection, event["result"]["observed"]["mount_instance"]


def detached(store, replica_id, progress=None, expected_finalization=None):
    if progress:
        progress.check()
    selection, instance = bind_finalization(store, replica_id, expected_finalization)
    absent = _mount_absent(instance)
    if progress:
        progress.check()
    require(
        absent,
        "LTFS_STILL_MOUNTED",
        "The finalized mount or another attachment of its filesystem is still present",
    )
    return {
        "state": "REPLICA_DETACHED_OBSERVED",
        "replica_id": replica_id,
        **selection,
        "observed_host": _host(),
        "physical_reload_observed": False,
    }


def verification_context(store, review):
    event = _finalization(store, review["replica_id"])
    base = {
        "level": "MOUNTED_READBACK",
        "post_remount_candidate": False,
        "physical_tape_qualified": False,
    }
    if event is None:
        return {**base, "reason": "No completed index-finalization event"}
    final = event["result"]
    require(
        final["catalogue_sha256"] == review["catalogue_sha256"]
        and final["replica_receipt_sha256"] == review["replica_receipt_sha256"],
        "LTFS_EVIDENCE",
        "Finalization was for a different sealed replica",
    )
    observed = observe(Path(review["path"]).parent.parent)
    require(
        observed["volume_uuid"] == final["observed"]["volume_uuid"]
        and observed["index_generation"] >= final["observed"]["index_generation"],
        "LTFS_INDEX",
        "Mounted LTFS volume/index predates or differs from finalized evidence",
    )
    old, new = final["observed"]["mount_instance"], observed["mount_instance"]
    detachment = _event(
        store,
        _pointers(store, review["replica_id"]).get("detached_operation_id"),
        "replica_detached",
    )
    absent = bool(
        detachment
        and detachment["result"].get("finalized_operation_id") == event["operation_id"]
        and detachment["result"].get("finalized_result_sha256") == event["result_sha256"]
    )
    changed = old["boot_id"] != new["boot_id"] or (
        old["mount_namespace"] == new["mount_namespace"]
        and (absent or (old["mount_id"] != new["mount_id"] and old["device"] != new["device"]))
    )
    return {
        **base,
        "post_remount_candidate": changed,
        "reason": None
        if changed
        else "No independently observed mount transition after index finalization",
        "finalized_operation_id": event["operation_id"],
        "finalized_result_sha256": event["result_sha256"],
        "detached_operation_id": detachment["operation_id"] if absent else None,
        "observed": observed,
    }


def retention_evidence(store, review):
    pointers = _pointers(store, review["replica_id"])
    event = _event(store, pointers.get("verified_operation_id"), "replica_verify")
    require(
        event is not None,
        "RETENTION_LTFS_DURABILITY",
        "LTFS retention requires index finalization, an observed remount and completed full readback",
    )
    result = event["result"]
    evidence = result.get("durability", {})
    current = verification_context(store, review)
    require(
        result.get("replica_id") == review["replica_id"]
        and result.get("catalogue_sha256") == review["catalogue_sha256"]
        and evidence.get("level") == "POST_REMOUNT_READBACK"
        and evidence.get("finalized_operation_id") == pointers.get("finalized_operation_id")
        and current.get("post_remount_candidate") is True
        and evidence.get("observed") == current.get("observed"),
        "RETENTION_LTFS_DURABILITY",
        "LTFS lifecycle evidence does not match the current replica, index and mount; perform a new reviewed after-remount verification",
    )
    return {
        "level": "POST_REMOUNT_READBACK",
        "verification_operation_id": event["operation_id"],
        "verification_result_sha256": event["result_sha256"],
        "observed": current["observed"],
    }


def record_completed(store, operation_id, kind, result):
    if not isinstance(result, dict) or kind not in (
        "replica_finalize",
        "replica_detached",
        "replica_verify",
    ):
        return
    replica_id = result.get("replica_id")
    if kind == "replica_finalize" and result.get("state") == "REPLICA_INDEX_FINALIZED":
        store.db.execute(
            "INSERT INTO replica_lifecycle VALUES (?,?,NULL,NULL,?) ON CONFLICT(replica_id) DO UPDATE SET finalized_operation_id=excluded.finalized_operation_id,detached_operation_id=NULL,verified_operation_id=NULL,updated=excluded.updated",
            (replica_id, operation_id, now()),
        )
    elif kind == "replica_detached" and result.get("state") == "REPLICA_DETACHED_OBSERVED":
        store.db.execute(
            "UPDATE replica_lifecycle SET detached_operation_id=?,verified_operation_id=NULL,updated=? WHERE replica_id=? AND finalized_operation_id=?",
            (operation_id, now(), replica_id, result["finalized_operation_id"]),
        )
    elif (
        kind == "replica_verify"
        and result.get("durability", {}).get("level") == "POST_REMOUNT_READBACK"
    ):
        store.db.execute(
            "UPDATE replica_lifecycle SET verified_operation_id=?,updated=? WHERE replica_id=? AND finalized_operation_id=?",
            (operation_id, now(), replica_id, result["durability"]["finalized_operation_id"]),
        )
