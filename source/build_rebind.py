"""Explicit, verified reconnection of an existing sealed staging set.

The workspace journal joins two separately durable changes: the mutable BUILD
marker and the catalogue location. It never changes sealed archive bytes. An
interruption is completed only by a fresh reviewed request and full readback.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import (
    artifacts,
    build_history,
    kit_publication,
    preservation,
    recovery,
    storage_capabilities,
    storage_probe,
    write_access,
)
from .util import (
    atomic_json,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    hash_file,
    json_read,
    no_links,
    now,
    require,
    root_identity,
    uid,
)

FORMAT = "AP20BuildRebind/1"
MARKER_LIMIT = 65536


def journal_path(store, build_id):
    require(
        isinstance(build_id, str) and re.fullmatch(r"build-[0-9a-f]{16}", build_id),
        "BUILD_IDENTITY",
        "Invalid recorded build identity",
    )
    return no_links(store.root / ("rebind-" + build_id + ".json"), missing_ok=True)


def require_idle(store, build_id):
    from . import retention

    retention.require_available(store, build_id)
    require(
        not journal_path(store, build_id).exists(),
        "BUILD_REBIND_PENDING",
        "Complete the reviewed staging reconnect before continuing this build",
        build_id=build_id,
    )


def _record(row):
    return {key: row[key] for key in ("path", "state", "updated", "detail")}


def _marker_bytes(marker):
    return canonical(marker) + b"\n"


def _read_marker(root):
    path = no_links(root / "BUILD.json")
    marker = json_read(path, MARKER_LIMIT)
    require(isinstance(marker, dict), "BUILD_IDENTITY", "Invalid build ownership marker")
    return marker, hash_file(path)


def _candidate(root, journal):
    name = journal["candidate_file"]
    require(
        name == ".BUILD.rebind-" + journal["id"] + ".json",
        "BUILD_REBIND_JOURNAL",
        "Invalid reconnect marker candidate name",
    )
    path = no_links(root / name, missing_ok=True)
    if path.exists():
        expected = _marker_bytes(journal["new_marker"])
        observed = path.lstat()
        require(
            stat.S_ISREG(observed.st_mode)
            and observed.st_nlink == 1
            and observed.st_size <= len(expected),
            "BUILD_REBIND_CONFLICT",
            "Reconnect marker candidate is not an owned bounded file",
        )
        current = path.read_bytes()
        require(
            expected.startswith(current),
            "BUILD_REBIND_CONFLICT",
            "Reconnect marker candidate differs from the journal; retained for review",
        )
    return path


def _pending(store, row, root, marker_sha, *, relocated=False):
    path = journal_path(store, row["id"])
    if not path.exists():
        return None
    journal = json_read(path, 8 * MARKER_LIMIT)
    require(
        isinstance(journal, dict)
        and set(journal)
        == {
            "format",
            "id",
            "build_id",
            "plan_id",
            "path",
            "old_record",
            "new_record",
            "old_marker",
            "old_marker_sha256",
            "new_marker",
            "new_marker_digest",
            "new_marker_sha256",
            "candidate_file",
            "previous_staging_location",
            "root_identity",
            "staging_location",
            "storage_binding",
            "catalogue_sha256",
            "seal_sha256",
        }
        and journal.get("format") == FORMAT
        and journal.get("build_id") == row["id"]
        and journal.get("plan_id") == row["plan_id"]
        and isinstance(journal.get("path"), str)
        and (relocated or journal.get("path") == str(root))
        and isinstance(journal.get("id"), str)
        and re.fullmatch(r"rebind-[0-9a-f]{16}", journal["id"])
        and all(
            isinstance(journal.get(key), dict)
            for key in ("old_record", "new_record", "old_marker", "new_marker", "storage_binding")
        )
        and recovery.sha_text(journal.get("old_marker_sha256"))
        and recovery.sha_text(journal.get("new_marker_sha256")),
        "BUILD_REBIND_JOURNAL",
        "Reconnect journal does not belong to this build and requested directory",
    )
    require(
        digest(journal["new_marker"]) == journal["new_marker_digest"]
        and hashlib.sha256(_marker_bytes(journal["new_marker"])).hexdigest()
        == journal["new_marker_sha256"]
        and len(_marker_bytes(journal["new_marker"])) <= MARKER_LIMIT
        and journal["old_marker"].get("format") == "AP20Build/1"
        and journal["old_marker"].get("id") == row["id"]
        and journal["old_marker"].get("plan_id") == row["plan_id"]
        and journal["new_marker"]
        == {
            **journal["old_marker"],
            "staging_location": journal["staging_location"],
            "staging_rebind_id": journal["id"],
        }
        and set(journal["old_record"])
        == set(journal["new_record"])
        == {"path", "state", "updated", "detail"}
        and all(
            isinstance(value, str)
            for record in (journal["old_record"], journal["new_record"])
            for value in record.values()
        )
        and journal["old_record"]["state"] == journal["new_record"]["state"]
        and journal["new_marker"]["id"] == row["id"]
        and journal["new_marker"]["plan_id"] == row["plan_id"]
        and journal["new_marker"]["staging_rebind_id"] == journal["id"]
        and journal["new_record"]["path"] == journal["path"],
        "BUILD_REBIND_JOURNAL",
        "Reconnect journal has inconsistent candidate identities",
    )
    old_marker = marker_sha == journal["old_marker_sha256"]
    new_marker = marker_sha == journal["new_marker_sha256"]
    old_record = _record(row) == journal["old_record"]
    new_record = _record(row) == journal["new_record"]
    require(
        (old_marker and old_record) or (new_marker and (old_record or new_record)),
        "BUILD_REBIND_CONFLICT",
        "Build marker or catalogue changed outside the recorded reconnect transition",
    )
    current_marker, current_sha = _read_marker(root)
    require(
        current_sha == marker_sha
        and current_marker == journal["old_marker" if old_marker else "new_marker"],
        "BUILD_REBIND_CONFLICT",
        "Reconnect marker snapshot differs from its recorded bytes",
    )
    old_detail = json.loads(journal["old_record"]["detail"])
    new_detail = json.loads(journal["new_record"]["detail"])
    require(
        isinstance(old_detail, dict)
        and isinstance(new_detail, dict)
        and isinstance(new_detail.get("staging_rebind"), dict),
        "BUILD_REBIND_JOURNAL",
        "Invalid reconnect catalogue evidence",
    )
    evidence = new_detail["staging_rebind"]
    require(
        new_detail == {**old_detail, "staging_rebind": evidence}
        and set(evidence)
        == {
            "id",
            "at",
            "old_path",
            "path",
            "approval",
            "catalogue_sha256",
            "packages_verified",
            "encoded_bytes_verified",
        }
        and evidence["id"] == journal["id"]
        and evidence["at"] == journal["new_record"]["updated"]
        and evidence["old_path"] == journal["old_record"]["path"]
        and evidence["path"] == journal["path"]
        and recovery.sha_text(evidence["approval"])
        and evidence["catalogue_sha256"] == journal["catalogue_sha256"]
        and type(evidence["packages_verified"]) is int
        and evidence["packages_verified"] > 0
        and type(evidence["encoded_bytes_verified"]) is int
        and evidence["encoded_bytes_verified"] >= 0,
        "BUILD_REBIND_JOURNAL",
        "Reconnect catalogue evidence is inconsistent",
    )
    _candidate(root, journal)
    return journal


def _inventory(root, expected, progress):
    """Reject unsealed data rather than adopting it as completed work."""
    directories = set()
    for name in expected:
        parent = Path(name).parent
        while parent != Path("."):
            directories.add(parent.as_posix())
            parent = parent.parent
    seen = set()
    pending = [root]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                progress.check()
                path = no_links(Path(entry.path))
                relative = path.relative_to(root).as_posix()
                if entry.is_dir(follow_symlinks=False):
                    require(
                        relative in directories,
                        "BUILD_REBIND_UNSEALED",
                        "Unsealed directory remains in this set; review it before reconnecting",
                        path=relative,
                    )
                    pending.append(path)
                else:
                    require(
                        entry.is_file(follow_symlinks=False) and relative in expected,
                        "BUILD_REBIND_UNSEALED",
                        "Unknown or unsealed object remains in this set; review it before reconnecting",
                        path=relative,
                    )
                    seen.add(relative)
    require(
        seen == expected,
        "BUILD_REBIND_MISSING",
        "A sealed or owned object is missing from the staging set",
        missing=sorted(expected - seen)[:20],
    )


def _check_pending_storage(journal, root, location, binding):
    """Explain each different identity without treating missing evidence as a match."""
    changes = []
    if root != journal["root_identity"]:
        changes.append("archive folder")
    if location != journal["staging_location"]:
        changes.append("staging parent")
    previous, current = dict(journal["storage_binding"]), dict(binding)
    missing = object()
    old, new = previous.pop("allocation_pool", missing), current.pop("allocation_pool", missing)
    if old != new:
        if new is missing or not new:
            changes.append("allocation pool now unknown")
        elif old is missing or not old:
            changes.append("allocation pool now identified")
        else:
            changes.append("different allocation pool")
    if previous != current:
        changes.append("storage identity")
    require(
        not changes,
        "BUILD_REBIND_CHANGED",
        "The pending reconnect no longer matches this storage ("
        + ", ".join(changes)
        + "). Check the attachment and review the reconnect again.",
        changed=changes,
    )


@dataclass(frozen=True)
class StagedSet:
    marker: dict
    marker_sha256: str
    kit: dict
    recorded_catalogue: Optional[str]
    journal: Optional[dict]
    objects: list
    encoded_bytes: int


def inspect_set(store, row, root, progress, *, relocated=False):
    """Check one sealed inventory for reconnection or retirement, without payload readback."""
    build_id = row["id"]
    require(root.is_dir(), "BUILD_PATH", "Requested staging set is not a directory")
    require(
        disjoint(store.root, root),
        "OUTPUT_WORKSPACE",
        "Staging must be disjoint from the workspace",
    )
    for recorded in store.source_roots(distinct=True):
        progress.check()
        source_path = no_links(Path(recorded), missing_ok=True)
        require(
            disjoint(source_path, root),
            "OUTPUT_OVERLAP",
            "Staging must be disjoint from every registered source",
            root=recorded,
        )
    conflict = store.one("SELECT id FROM builds WHERE path=? AND id<>?", (str(root), build_id))
    require(conflict is None, "BUILD_REBIND_CONFLICT", "Another recorded build occupies this path")
    marker, marker_sha = _read_marker(root)
    plan, _, _ = artifacts.validate_plan(store, row["plan_id"], progress)
    require(
        marker.get("format") == "AP20Build/1"
        and marker.get("id") == build_id
        and marker.get("plan_id") == row["plan_id"]
        and marker.get("plan_fingerprint") == plan["fingerprint"],
        "BUILD_IDENTITY",
        "The requested set does not match the recorded build and immutable plan",
    )
    require(
        not no_links(root / kit_publication.TRANSACTION, missing_ok=True).exists(),
        "BUILD_REBIND_UNSEALED",
        "Resolve the retained recovery-kit publication before reconnecting staging",
    )
    callback = artifacts.recovery_progress(progress)
    kit = recovery.validate_kit(root, progress=callback)
    index = kit["index"]
    collection = store.collection_id
    profile = marker.get("preservation", preservation.BASE)
    parity = marker.get("parity_percent", 0)
    require(
        index.get("build_id") == build_id
        and index.get("plan_id") == row["plan_id"]
        and index.get("plan_fingerprint") == plan["fingerprint"]
        and index.get("collection_id") == collection
        and index.get("preservation", preservation.BASE) == profile
        and index.get("parity_percent", 0) == parity
        and index.get("publication") is None,
        "BUILD_IDENTITY",
        "The sealed catalogue differs from the recorded staging build",
    )
    detail = json.loads(row["detail"])
    require(isinstance(detail, dict), "BUILD_IDENTITY", "Invalid recorded build evidence")
    generation = build_history.validate(store, index, kit["catalogue_sha256"])
    recorded_catalogue = (
        generation["catalogue_sha256"] if generation else detail.get("catalogue_sha256")
    )
    require(
        recorded_catalogue is None or recorded_catalogue == kit["catalogue_sha256"],
        "BUILD_REBIND_GENERATION",
        "This sealed set differs from the generation recorded by the workspace; an older copy cannot replace the current staging record",
        recorded_catalogue_sha256=recorded_catalogue,
        observed_catalogue_sha256=kit["catalogue_sha256"],
    )
    planned_packages = json.loads(plan["counts"])["packages"]
    expected_scope = (
        "COMPLETE_PLAN" if len(index["packages"]) == planned_packages else "PARTIAL_PLAN"
    )
    require(
        index["planned_packages"] == planned_packages
        and index["scope"] == expected_scope
        and (row["state"] != "COMPLETE" or expected_scope == "COMPLETE_PLAN")
        and (detail.get("packages") is None or detail["packages"] == len(index["packages"])),
        "BUILD_REBIND_GENERATION",
        "Available package coverage differs from the recorded build generation",
    )
    journal = _pending(store, row, root, marker_sha, relocated=relocated)
    require(
        not relocated or journal is not None,
        "BUILD_REBIND_JOURNAL",
        "Only an existing recorded reconnect transaction can be rebased",
    )
    expected = set(kit["files"]) | {"SHA256SUMS", "BUILD.json"}
    objects = []
    encoded_bytes = 0
    for reference in index["packages"]:
        receipt, _, _ = recovery.validate_receipt(root, reference, callback, hash_payload=False)
        package = store.one(
            "SELECT * FROM packages WHERE plan_id=? AND id=?",
            (row["plan_id"], reference["package_id"]),
        )
        require(
            package is not None
            and receipt.get("plan_id") == row["plan_id"]
            and receipt.get("logical_package_id") == package["logical_id"]
            and receipt.get("codec") == package["codec"]
            and receipt.get("level") == package["level"],
            "BUILD_REBIND_PACKAGE",
            "A sealed package does not match the recorded immutable plan",
        )
        encoded_bytes += receipt["artifact_bytes"]
        for item in recovery.package_objects(receipt, reference):
            require(
                item["path"] not in {"BUILD.json", "SHA256SUMS"},
                "BUILD_REBIND_PACKAGE",
                "Package uses a reserved staging path",
            )
            expected.add(item["path"])
            objects.append(item)
    require(
        index["packages"],
        "BUILD_REBIND_UNSEALED",
        "No sealed completed packages are available to verify",
    )
    if journal and _candidate(root, journal).exists():
        expected.add(journal["candidate_file"])
    _inventory(root, expected, progress)
    return StagedSet(marker, marker_sha, kit, recorded_catalogue, journal, objects, encoded_bytes)


def _preflight(store, build_id, path, progress, *, _rebase=False):
    """Read-only ownership/receipt review. Payload readback happens after approval."""
    from . import retention

    retention.require_available(store, build_id)
    row = store.need("builds", build_id)
    root = no_links(Path(path))
    checked = inspect_set(store, row, root, progress, relocated=_rebase)
    kit, journal = checked.kit, checked.journal
    index = kit["index"]
    location = artifacts.staging_location(root.parent)
    storage = storage_capabilities.inspect_path(root, "staging")
    require(storage["read_only"] is not True, "STAGING_READ_ONLY", "Staging volume is read-only")
    require(
        "ltfs" not in str(storage["filesystem"]["driver"]).lower(),
        "STAGING_LTFS",
        "Reconnect a staging disk; LTFS uses its separate copy protocol",
    )
    if journal:
        recorded_verification = json.loads(journal["new_record"]["detail"])["staging_rebind"]
        require(
            recorded_verification["packages_verified"] == len(index["packages"])
            and recorded_verification["encoded_bytes_verified"] == checked.encoded_bytes,
            "BUILD_REBIND_CONFLICT",
            "Reconnect verification totals differ from the sealed catalogue",
        )
        if not _rebase:
            _check_pending_storage(journal, root_identity(root), location, storage["binding"])
        require(
            kit["catalogue_sha256"] == journal["catalogue_sha256"]
            and kit["seal_sha256"] == journal["seal_sha256"],
            "BUILD_REBIND_CONFLICT",
            "The sealed archive changed during a pending reconnect",
        )
    review = {
        "operation": "rebase_rebind" if _rebase else "rebind_build",
        "build_id": build_id,
        "plan_id": row["plan_id"],
        "plan_fingerprint": index["plan_fingerprint"],
        "old_path": journal["old_record"]["path"] if journal else row["path"],
        "path": str(root),
        "root_identity": root_identity(root),
        "workspace_identity": root_identity(store.root),
        "previous_staging_location": journal.get("previous_staging_location")
        if journal
        else checked.marker.get("staging_location"),
        "staging_location": location,
        "storage_inspection": storage,
        "storage_binding": storage["binding"],
        "catalogue_sha256": kit["catalogue_sha256"],
        "recorded_catalogue_sha256": checked.recorded_catalogue,
        "catalogue_anchor_state": "WORKSPACE_MATCHED"
        if checked.recorded_catalogue
        else "WORKSPACE_DIGEST_NOT_RECORDED",
        "seal_sha256": kit["seal_sha256"],
        "marker_sha256": checked.marker_sha256,
        "record_digest": digest(_record(row)),
        "objects_digest": digest(checked.objects),
        "completed_package_ids": [reference["package_id"] for reference in index["packages"]],
        "package_count": len(index["packages"]),
        "encoded_bytes_to_verify": checked.encoded_bytes,
        "scope": index["scope"],
        "pending_rebind": {"id": journal["id"], "journal_digest": digest(journal)}
        if journal
        else None,
        "payload_verified": False,
        "verification_basis": "Owned marker and sealed catalogue/receipts only. Approval starts full payload, member and parity readback before rebinding.",
    }
    if _rebase:
        review["superseded_binding"] = {
            key: journal[key]
            for key in ("path", "root_identity", "staging_location", "storage_binding")
        }
        candidate = _candidate(root, journal)
        review["candidate_sha256"] = hash_file(candidate) if candidate.exists() else None
        review["recovery_effect"] = (
            "Read back the sealed archive, retain the previous journal and owned candidate "
            "bytes in the workspace, then complete a new reconnect to this reviewed location."
        )
    review["approval"] = digest(
        {key: value for key, value in review.items() if key != "storage_inspection"}
    )
    return review


def preflight_rebase(store, build_id, path, progress):
    """Review a changed attachment without granting ordinary reconnect a bypass."""
    return _preflight(store, build_id, path, progress, _rebase=True)


def preflight(store, build_id, path, progress):
    return _preflight(store, build_id, path, progress)


def _check_target(store, review):
    root = no_links(Path(review["path"]))
    require(
        root_identity(root) == review["root_identity"]
        and root_identity(store.root) == review["workspace_identity"],
        "BUILD_REBIND_CHANGED",
        "Staging or workspace directory changed during reconnect",
    )
    artifacts.check_staging_location(review["staging_location"])
    require(
        storage_capabilities.inspect_path(root, "staging")["binding"] == review["storage_binding"],
        "BUILD_REBIND_CHANGED",
        "Staging filesystem changed during reconnect",
    )
    return root


def _replace_marker(store, review, journal):
    root = _check_target(store, review)
    _, current = _read_marker(root)
    require(
        current in (journal["old_marker_sha256"], journal["new_marker_sha256"]),
        "BUILD_REBIND_CONFLICT",
        "Build marker changed before reconnect commit",
    )
    if current == journal["new_marker_sha256"]:
        # The prior process may have stopped after rename but before this
        # durability fence. Do not retire the journal until it has succeeded.
        fsync_dir(root)
        return
    candidate = _candidate(root, journal)
    data = _marker_bytes(journal["new_marker"])
    observed = candidate.lstat() if candidate.exists() else None
    flags = os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= os.O_APPEND if observed is not None else os.O_CREAT | os.O_EXCL
    fd = os.open(candidate, flags, 0o600)
    try:
        opened = os.fstat(fd)
        require(
            stat.S_ISREG(opened.st_mode)
            and opened.st_nlink == 1
            and (
                observed is None
                or (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
                == (observed.st_dev, observed.st_ino, observed.st_size, observed.st_mtime_ns)
            ),
            "BUILD_REBIND_CONFLICT",
            "Reconnect candidate changed before its owned write",
        )
        present = opened.st_size
        while present < len(data):
            if write_access.active():
                write_access.require_write(fd)
            written_bytes = os.write(fd, data[present:])
            require(
                written_bytes > 0, "BUILD_REBIND_WRITE", "Reconnect marker write made no progress"
            )
            present += written_bytes
        os.fsync(fd)
        written = os.fstat(fd)
    except BaseException as exc:
        try:
            os.close(fd)
        except BaseException as secondary:
            exc.rebind_cleanup_errors = ["Reconnect candidate close: " + str(secondary)]
        raise
    else:
        os.close(fd)
    _check_target(store, review)
    linked = no_links(candidate).lstat()
    require(
        linked.st_nlink == 1
        and written.st_nlink == 1
        and (linked.st_dev, linked.st_ino) == (written.st_dev, written.st_ino),
        "BUILD_REBIND_CONFLICT",
        "Reconnect candidate identity changed before publication",
    )
    require(
        _read_marker(root)[1] == journal["old_marker_sha256"],
        "BUILD_REBIND_CONFLICT",
        "Build marker changed while preparing reconnect",
    )
    require(
        hash_file(candidate) == journal["new_marker_sha256"],
        "BUILD_REBIND_CONFLICT",
        "Reconnect candidate write did not match its journal",
    )
    os.replace(candidate, root / "BUILD.json")
    fsync_dir(root)


def _update_record(store, journal):
    row = store.need("builds", journal["build_id"])
    require(
        _record(row) in (journal["old_record"], journal["new_record"]),
        "BUILD_REBIND_CONFLICT",
        "Build catalogue changed before reconnect commit",
    )
    target = journal["new_record"]
    store.db.execute(
        "UPDATE builds SET path=?,state=?,updated=?,detail=? WHERE id=?",
        (target["path"], target["state"], target["updated"], target["detail"], journal["build_id"]),
    )
    store.commit()


def _retain_previous(store, review, journal):
    """Durably retain the full superseded intent before removing any owned bytes."""
    root = _check_target(store, review)
    candidate = _candidate(root, journal)
    candidate_bytes = candidate.read_bytes() if candidate.exists() else None
    require(
        (hashlib.sha256(candidate_bytes).hexdigest() if candidate_bytes is not None else None)
        == review["candidate_sha256"],
        "BUILD_REBIND_CHANGED",
        "Reconnect candidate changed after its recovery review",
    )
    evidence = {
        "format": "ArchivistRebindHistory/1",
        "journal": journal,
        "candidate_hex": candidate_bytes.hex() if candidate_bytes is not None else None,
    }
    data = canonical(evidence) + b"\n"
    path = no_links(
        store.root / ("rebind-history-" + journal["id"] + "-" + digest(evidence) + ".json"),
        missing_ok=True,
    )
    if path.exists():
        observed = path.lstat()
        require(
            stat.S_ISREG(observed.st_mode)
            and observed.st_nlink == 1
            and observed.st_size == len(data)
            and path.read_bytes() == data,
            "BUILD_REBIND_HISTORY",
            "Retained reconnect history differs from the original transaction",
        )
    else:
        temporary = path.with_name(path.name + ".partial-" + uid("history"))
        with temporary.open("xb") as stream:
            require(
                stream.write(data) == len(data),
                "BUILD_REBIND_WRITE",
                "Reconnect history write was incomplete",
            )
            stream.flush()
            os.fsync(stream.fileno())
        require(
            no_links(temporary).read_bytes() == data,
            "BUILD_REBIND_HISTORY",
            "Reconnect history did not survive readback",
        )
        _check_target(store, review)
        recovery.publish_new(temporary, path)
    # Repeat the fence on retry, including a prior rename whose flush failed.
    fsync_dir(store.root)
    if candidate_bytes is not None:
        _check_target(store, review)
        require(
            _candidate(root, journal).read_bytes() == candidate_bytes,
            "BUILD_REBIND_CHANGED",
            "Reconnect candidate changed before its retained retirement",
        )
        candidate.unlink()
        fsync_dir(root)
    return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}


def _run(store, build_id, path, progress, approval, *, _rebase=False):
    review = _preflight(store, build_id, path, progress, _rebase=_rebase)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Reconnect requires confirmation of the current preflight",
        required=review["approval"],
    )
    root = _check_target(store, review)
    storage_check = storage_probe.probe(root, "staging", progress)
    _check_target(store, review)
    verified = recovery.run(root, progress=artifacts.recovery_progress(progress))
    require(
        all(item["parity"]["state"] != "DEGRADED" for item in verified["results"]),
        "BUILD_REBIND_PARITY",
        "Required parity sidecars are damaged or missing; reconnect was not accepted",
    )
    refreshed = _preflight(store, build_id, path, progress, _rebase=_rebase)
    require(
        refreshed["approval"] == review["approval"],
        "BUILD_REBIND_CHANGED",
        "Staging evidence changed during payload readback; no reconnect was accepted",
    )
    progress.check()
    _check_target(store, review)
    row = store.need("builds", build_id)
    marker, marker_sha = _read_marker(root)
    journal = _pending(store, row, root, marker_sha, relocated=_rebase)
    record_path = journal_path(store, build_id)
    retained = None
    if _rebase:
        retained = _retain_previous(store, review, journal)
        _check_target(store, review)
        require(
            _pending(
                store, store.need("builds", build_id), root, _read_marker(root)[1], relocated=True
            )
            == journal,
            "BUILD_REBIND_CONFLICT",
            "Previous reconnect changed before its replacement",
        )
    if journal is None or _rebase:
        ident = uid("rebind")
        stamp = now()
        new_marker = {
            **marker,
            "staging_location": review["staging_location"],
            "staging_rebind_id": ident,
        }
        detail = json.loads(row["detail"])
        detail["staging_rebind"] = {
            "id": ident,
            "at": stamp,
            "old_path": row["path"],
            "path": str(root),
            "approval": approval,
            "catalogue_sha256": review["catalogue_sha256"],
            "packages_verified": review["package_count"],
            "encoded_bytes_verified": review["encoded_bytes_to_verify"],
        }
        journal = {
            "format": FORMAT,
            "id": ident,
            "build_id": build_id,
            "plan_id": row["plan_id"],
            "path": str(root),
            "old_record": _record(row),
            "old_marker": marker,
            "new_record": {
                **_record(row),
                "path": str(root),
                "updated": stamp,
                "detail": canonical(detail).decode(),
            },
            "old_marker_sha256": marker_sha,
            "new_marker": new_marker,
            "new_marker_digest": digest(new_marker),
            "new_marker_sha256": hashlib.sha256(_marker_bytes(new_marker)).hexdigest(),
            "candidate_file": ".BUILD.rebind-" + ident + ".json",
            "previous_staging_location": review["previous_staging_location"],
            **{
                key: review[key]
                for key in (
                    "root_identity",
                    "staging_location",
                    "storage_binding",
                    "catalogue_sha256",
                    "seal_sha256",
                )
            },
        }
        atomic_json(record_path, journal)
    try:
        # A previous attempt may have written the journal but failed its
        # directory flush. Repeat the ordering fence before either commit.
        fsync_dir(store.root)
        _replace_marker(store, review, journal)
        _check_target(store, review)
        require(
            _read_marker(root)[1] == journal["new_marker_sha256"],
            "BUILD_REBIND_CONFLICT",
            "Reconnect marker was not committed",
        )
        _update_record(store, journal)
        _check_target(store, review)
        require(
            _pending(store, store.need("builds", build_id), root, _read_marker(root)[1]) == journal,
            "BUILD_REBIND_CONFLICT",
            "Reconnect journal changed before retirement",
        )
        record_path.unlink()
        fsync_dir(store.root)
    except BaseException as exc:
        try:
            store.db.rollback()
        except BaseException as secondary:
            exc.rebind_cleanup_errors = ["Workspace rollback: " + str(secondary)]
        raise
    result = {
        "state": "STAGING_REBOUND",
        "build_id": build_id,
        "plan_id": row["plan_id"],
        "old_path": review["old_path"],
        "path": str(root),
        "packages_verified": review["package_count"],
        "encoded_bytes_verified": review["encoded_bytes_to_verify"],
        "catalogue_sha256": review["catalogue_sha256"],
        "storage_check": storage_check,
    }
    if retained:
        result["superseded_transaction"] = retained
    return result


def rebase(store, build_id, path, progress, approval):
    return _run(store, build_id, path, progress, approval, _rebase=True)


def run(store, build_id, path, progress, approval):
    return _run(store, build_id, path, progress, approval)
