"""Immutable reviewed replication batches with durable per-target readback."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import (
    archive_catalogues,
    destinations,
    intent_files,
    recovery,
    replicas,
    resources,
    selections,
    storage_capabilities,
    workspace_budget,
)
from .compat import sql_bytes
from .util import Problem, canonical, digest, no_links, now, require, uid

FORMAT = "ArchivistReplicationBatch/1"
WAIT_CODES = frozenset(
    (
        "MISSING_PATH",
        "DEST_OFFLINE",
        "REPLICA_OFFLINE",
        "DEST_UNBOUND",
        "DEST_CHANGED",
        "SOURCE_OFFLINE",
        "DEST_SPACE",
        "DEST_CAPACITY",
        "BATCH_CAPACITY",
        "BUSY",
        "STORAGE_IO",
    )
)


def _manifest_limit(store):
    """An intent may use the normal queue allowance and must fit a SQLite value."""
    room = resources.window(fresh=True).queue
    if hasattr(store.db, "getlimit"):
        return min(room, store.db.getlimit(sqlite3.SQLITE_LIMIT_LENGTH))
    # The Python 3.8 floor exposes only the compile-time SQLite limit.
    for (setting,) in store.db.execute("PRAGMA compile_options"):
        if setting.startswith("MAX_LENGTH="):
            return min(room, int(setting.partition("=")[2]))
    return min(room, (1 << 31) - 1)


def _check_size(size, allowance):
    require(
        size <= allowance,
        "BATCH_LIMIT",
        "The batch exceeds current working space. Free memory or use a smaller selection.",
        requested_bytes=size,
        available_bytes=allowance,
    )


def _summary(store, ident):
    return store.one(
        "SELECT id,created,label,manifest_sha256,state,updated,local_authority,detail,"
        f"{sql_bytes('manifest')} AS manifest_bytes FROM archive_batches WHERE id=?",
        (ident,),
    )


def _stored(store, header):
    row = store.one(
        "SELECT * FROM archive_batches WHERE id=? AND manifest_sha256=? "
        f"AND {sql_bytes('manifest')}=?",
        (header["id"], header["manifest_sha256"], header["manifest_bytes"]),
    )
    require(row is not None, "BATCH_CHANGED", "Recorded batch changed while opening")
    return row


def error_record(exc):
    return (
        exc.record()
        if isinstance(exc, Problem)
        else {"code": type(exc).__name__, "message": str(exc)}
    )


def _destination(store, ident):
    row = store.need("destinations", ident)
    require(
        row["kind"] in ("disk", "ltfs"),
        "BATCH_DESTINATION",
        "Batch replication requires an ordinary disk or explicit mounted-LTFS destination",
    )
    identity = json.loads(row["identity"])
    return {
        "id": row["id"],
        "kind": row["kind"],
        "marker_sha256": identity["marker_sha256"],
        "media_id": identity.get("media_id"),
    }


def _source_binding(value):
    # Root attachment identity is reviewed afresh; the immutable batch binds
    # the source catalogue/objects, while an explicit current review binds I/O.
    return {
        key: item
        for key, item in value.items()
        if key not in ("packages", "root_identity", "metadata_package_ids")
    }


def _cached_source(store, intent, progress):
    row = archive_catalogues.get(store, intent["catalogue_id"])
    index = row["detail"]["catalogue"]
    known = archive_catalogues.package_ids(store, row)
    require(
        not intent.get("selection"),
        "BATCH_CACHED_SELECTION",
        "Use explicit package IDs or the complete cached set when planning an offline external catalogue",
    )
    packages = intent.get("packages")
    selected = known.copy() if packages is None else set(packages)
    require(
        selected and selected <= known,
        "PACKAGE",
        "Cached archive selection is empty or unknown",
    )
    dependencies, metadata_ids = recovery.directory_dependencies(index)
    if dependencies is None:
        require(
            packages is None,
            "BATCH_CACHED_METADATA",
            "A legacy subset needs an attached source to inspect directory metadata",
        )
    else:
        if isinstance(dependencies, recovery.DirectoryGroups):
            selected.update(dependencies.required(selected))
        else:
            for ident in tuple(selected):
                selected.update(dependencies.get(ident, ()))
        require(
            selected <= known,
            "ARCHIVE_METADATA_MISSING",
            "Required metadata is absent from the cached set",
        )
    hasher = hashlib.sha256(b"ArchivistArchiveObjects/1\n")
    objects = byte_count = 0
    for record in archive_catalogues.selected_records(store, row, selected):
        progress.check()
        ident = record["package_id"]
        for item in sorted(record["objects"], key=lambda entry: entry["path"]):
            require(
                type(item.get("bytes")) is int and item["bytes"] >= 0,
                "CATALOGUE_REFRESH_REQUIRED",
                "Cached object lengths need a fresh catalogue adoption",
            )
            hasher.update(
                canonical([ident, item["role"], item["path"], item["bytes"], item["sha256"]])
            )
            hasher.update(b"\n")
            objects += 1
            byte_count += item["bytes"]
    return (
        {
            "bundle": intent["bundle"],
            "catalogue_sha256": row["catalogue_sha256"],
            "build_id": row["build_id"],
            "plan_id": row["plan_id"],
            "plan_fingerprint": row["plan_fingerprint"],
            "archive_scope": index["scope"],
            "package_count": len(selected),
            "objects_digest": hasher.hexdigest(),
            "object_count": objects,
            "package_object_bytes": byte_count,
            "metadata_completeness": "complete" if dependencies is not None else "unknown",
        },
        sorted(selected),
        set(metadata_ids),
    )


def _intent(store, value):
    require(
        isinstance(value, dict)
        and set(value)
        <= {
            "bundle",
            "catalogue_id",
            "destination",
            "packages",
            "selection",
            "expected_archive",
            "expected_attachment",
        },
        "BATCH_ITEM",
        "Unknown batch copy argument",
    )
    require(
        isinstance(value.get("destination"), str),
        "BATCH_ITEM",
        "Each copy needs a registered destination ID",
    )
    intent = {
        key: value[key]
        for key in ("bundle", "catalogue_id", "packages", "selection")
        if value.get(key) is not None
    }
    if "catalogue_id" in intent:
        require(isinstance(intent["catalogue_id"], str), "CATALOGUE", "Invalid catalogue ID")
        known = archive_catalogues.get(store, intent["catalogue_id"])
        intent.setdefault("bundle", known["root"])
    require(
        isinstance(intent.get("bundle"), str) and intent["bundle"],
        "BATCH_SOURCE",
        "Each copy needs an archive root or adopted catalogue ID",
    )
    intent["bundle"] = str(no_links(Path(intent["bundle"]), missing_ok=True))
    require(
        not ("selection" in intent and "packages" in intent),
        "SELECTION_CONFLICT",
        "Choose a selection receipt or explicit package IDs",
    )
    if "packages" in intent:
        ids = intent["packages"]
        require(
            isinstance(ids, list)
            and bool(ids)
            and all(isinstance(ident, str) for ident in ids)
            and len(set(ids)) == len(ids),
            "PACKAGES",
            "Explicit package IDs must be nonempty and unique",
        )
        intent["packages"] = sorted(ids)
    return intent


def _current_source(store, intent, progress):
    root = no_links(Path(intent["bundle"]))
    require(root.is_dir(), "SOURCE_OFFLINE", "Archive source directory is unavailable")
    args = {key: value for key, value in intent.items() if key != "catalogue_id"}
    args, _ = selections.arguments(store, "preflight_copy", args, progress)
    return archive_catalogues.source_recipe(
        store, args["bundle"], args.get("packages"), progress, collect=False
    )[0]


def _check_fit(store, value, intent):
    # These checks bridge a measured allocation to a new plan only. A saved
    # manifest can still be reviewed after a later, explicit reattachment.
    if "expected_archive" not in value and "expected_attachment" not in value:
        return
    require(
        isinstance(value.get("expected_archive"), str)
        and isinstance(value.get("expected_attachment"), str)
        and set(intent) == {"bundle", "selection"},
        "BATCH_ITEM",
        "Choose a complete measured copy group or calculate fit again",
    )
    disk, _ = destinations.check_destination(store, value["destination"])
    require(
        disk["attachment_id"] == value["expected_attachment"],
        "DEST_CHANGED",
        "The destination moved after allocation. Recalculate fit before planning the copy.",
    )
    intent_files.bind_archive(intent["bundle"], value["expected_archive"])


def plan(store, copies, progress, label="Archive replication", purpose="duplicate"):
    require(
        isinstance(label, str) and 0 < len(label) <= 256,
        "BATCH_LABEL",
        "Supply a bounded batch label",
    )
    require(
        purpose in ("duplicate", "migrate"),
        "BATCH_PURPOSE",
        "Choose duplicate or byte-preserving migrate",
    )
    require(
        isinstance(copies, list) and len(copies) > 0,
        "BATCH_ITEMS",
        "Choose at least one copy item",
    )
    items, seen, logical, closures = [], set(), {}, {}
    source_cache = {}
    allowance = _manifest_limit(store)
    item_bytes = 0
    for value in copies:
        progress.check()
        intent = _intent(store, value)
        _check_fit(store, value, intent)
        key = digest(intent)
        if key not in source_cache:
            if intent.get("catalogue_id"):
                binding, selected, metadata = _cached_source(store, intent, progress)
            else:
                source = _current_source(store, intent, progress)
                binding, selected = _source_binding(source), source["packages"]
                metadata = set(source["metadata_package_ids"])
            source_cache[key] = binding, selected, metadata
        source, selected, metadata = source_cache[key]
        destination = _destination(store, value["destination"])
        item = {"intent": intent, "source": source, "destination": destination}
        item["id"] = "item-" + digest(item)[:24]
        require(
            item["id"] not in seen, "BATCH_DUPLICATE", "Identical copy appears twice in the batch"
        )
        seen.add(item["id"])
        # Different partial sets may intentionally repeat directory metadata.
        # Payload duplication is refused when the source catalogues declare it.
        payload_key = (source["catalogue_sha256"], destination["id"])
        payloads = logical.setdefault(payload_key, set())
        requested_payloads = set(selected) - metadata
        require(
            not (payloads & requested_payloads),
            "BATCH_DUPLICATE",
            "Payload packages overlap for one source catalogue and target",
        )
        payloads.update(requested_payloads)
        accepted_closures = closures.setdefault(payload_key, set())
        # Exact same closure is always duplicate logical work, independent of
        # equivalent source-selection criteria or aliases in the input list.
        closure = digest(sorted(selected))
        require(
            closure not in accepted_closures,
            "BATCH_DUPLICATE",
            "Equivalent source closure is repeated for one target",
        )
        accepted_closures.add(closure)
        item_bytes += len(canonical(item)) + 1
        _check_size(item_bytes, allowance)
        items.append(item)
    # Measuring later groups can take long enough to change earlier media.
    for value, item in zip(copies, items):
        progress.check()
        _check_fit(store, value, item["intent"])
    manifest = {
        "format": FORMAT,
        "id": uid("batch"),
        "created": now(),
        "label": label,
        "purpose": purpose,
        "items": items,
    }
    _check_size(len(canonical(manifest)), _manifest_limit(store))
    return {
        "batch_id": manifest["id"],
        "manifest_sha256": digest(manifest),
        "manifest": manifest,
        "item_count": len(items),
        "mode": "SEQUENTIAL",
        "source_deletion": False,
        "transformation": "none; package objects retain their original encoding and preservation",
    }


def _manifest(store, manifest=None, batch_id=None):
    require(
        (manifest is None) != (batch_id is None),
        "BATCH_ARGUMENTS",
        "Provide one manifest or recorded batch ID",
    )
    row = header = None
    allowance = _manifest_limit(store)
    if batch_id is not None:
        header = _summary(store, batch_id)
        require(header is not None, "BATCH", "Batch not found")
        _check_size(header["manifest_bytes"], allowance)
        row = _stored(store, header)
        manifest = json.loads(row["manifest"])
    require(
        isinstance(manifest, dict)
        and set(manifest) == {"format", "id", "created", "label", "purpose", "items"}
        and manifest.get("format") == FORMAT
        and isinstance(manifest.get("id"), str)
        and re.fullmatch(r"batch-[0-9a-f]{16}", manifest["id"]) is not None
        and isinstance(manifest.get("created"), str)
        and len(manifest["created"]) <= 128
        and isinstance(manifest.get("label"), str)
        and 0 < len(manifest["label"]) <= 256
        and manifest.get("purpose") in ("duplicate", "migrate")
        and isinstance(manifest.get("items"), list)
        and len(manifest["items"]) > 0,
        "BATCH_FORMAT",
        "Invalid immutable batch manifest",
    )
    _check_size(len(canonical(manifest)), allowance)
    seen, closures = set(), set()
    for item in manifest["items"]:
        require(
            isinstance(item, dict)
            and set(item) == {"id", "intent", "source", "destination"}
            and all(isinstance(item.get(key), dict) for key in ("intent", "source", "destination")),
            "BATCH_FORMAT",
            "Invalid batch item",
        )
        expected = "item-" + digest({key: value for key, value in item.items() if key != "id"})[:24]
        require(
            item["id"] == expected and item["id"] not in seen,
            "BATCH_FORMAT",
            "Changed or duplicate batch item",
        )
        seen.add(item["id"])
        require(
            isinstance(item["intent"].get("bundle"), str)
            and Path(item["intent"]["bundle"]).is_absolute()
            and set(item["intent"]) <= {"bundle", "catalogue_id", "packages", "selection"},
            "BATCH_FORMAT",
            "Batch source paths must be frozen absolute paths",
        )
        require(
            isinstance(item["source"].get("build_id"), str)
            and isinstance(item["source"].get("catalogue_sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["source"]["catalogue_sha256"]) is not None
            and isinstance(item["destination"].get("id"), str),
            "BATCH_FORMAT",
            "Incomplete source/target binding",
        )
        closure = (
            item["source"]["catalogue_sha256"],
            item["destination"]["id"],
            item["source"].get("objects_digest"),
        )
        require(
            isinstance(closure[2], str) and re.fullmatch(r"[0-9a-f]{64}", closure[2]) is not None,
            "BATCH_FORMAT",
            "Source object closure must be sealed",
        )
        require(
            closure not in closures,
            "BATCH_DUPLICATE",
            "Equivalent source closure is repeated for one target",
        )
        closures.add(closure)
    if row is None:
        header = _summary(store, manifest["id"])
        if header is not None:
            _check_size(header["manifest_bytes"], allowance)
            row = _stored(store, header)
    if row:
        require(
            row["manifest_sha256"] == digest(manifest)
            and row["manifest"] == canonical(manifest).decode(),
            "BATCH_CHANGED",
            "Recorded batch intent is immutable",
        )
        require(
            row["local_authority"] == 1,
            "BATCH_IMPORTED",
            "Imported batch evidence cannot execute; create a newly reviewed local batch",
        )
    return manifest, header


def _step_prefix(batch_id, ordinal):
    return "batchstep-" + batch_id[6:] + "-%04d-" % ordinal


def _accepted_result(store, batch_id, item, recorded):
    """Match a retained readback to the successful attempt for this exact item."""
    # Different subsets of the same source can go to the same disk. Checking
    # just the build and destination would let them borrow each other's result.
    prefix = _step_prefix(batch_id, recorded["ordinal"])
    result = json.loads(recorded["result"])
    source, destination = item["source"], item["destination"]["id"]
    require(
        isinstance(result, dict)
        and result.get("state") == "COPY_READBACK"
        and isinstance(result.get("replica_id"), str)
        and store.one(
            "SELECT 1 FROM archive_batch_items i JOIN replicas r "
            "ON r.id=? AND r.destination_id=i.destination_id AND r.build_id=i.source_build_id "
            "WHERE i.batch_id=? AND i.ordinal=? AND i.destination_id=? "
            "AND i.source_build_id=? AND i.source_catalogue_sha256=? AND i.result=? "
            "AND i.result=(SELECT result FROM operations WHERE id>=? AND id<? "
            "AND kind='batch_item' AND state='COMPLETE' ORDER BY id DESC LIMIT 1)",
            (
                result["replica_id"],
                batch_id,
                recorded["ordinal"],
                destination,
                source["build_id"],
                source["catalogue_sha256"],
                recorded["result"],
                prefix,
                prefix + "~",
            ),
        ),
        "BATCH_RESULT_CHANGED",
        "The saved readback does not match this target's last successful attempt. "
        "Keep the copies and inspect this batch's history before trying again.",
    )
    return result


def _item_review(store, item, recorded, progress, claims, *, batch_id):
    require(
        _destination(store, item["destination"]["id"]) == item["destination"],
        "BATCH_DESTINATION_CHANGED",
        "Target marker, medium kind or identity differs from the immutable manifest",
    )
    if recorded and recorded.get("result"):
        result = _accepted_result(store, batch_id, item, recorded)
        review = replicas.preflight(store, result["replica_id"], progress=progress)
        return {"mode": "verify", "review": review, "required_bytes": 0, "result": result}
    source = _current_source(store, item["intent"], progress)
    require(
        _source_binding(source) == item["source"],
        "BATCH_SOURCE_CHANGED",
        "Source catalogue or selected object closure differs from the immutable manifest",
    )
    review = destinations.preflight_copy(
        store,
        source["bundle"],
        item["destination"]["id"],
        progress,
        packages=source["packages"],
        expected_plan_id=source["plan_id"],
        claims=claims,
    )
    required = review["estimated_additional_bytes"]
    if review["publication"] == "atomic-no-replace" and Path(review["target"]).exists():
        required = 0
    return {
        "mode": "copy",
        "review": review,
        "required_bytes": required,
        "packages": source["packages"],
        "payload_packages": set(source["packages"]) - set(source["metadata_package_ids"]),
        "source_identity": source["root_identity"],
    }


@contextmanager
def _read_snapshot(store):
    """Keep the byte count and the rows it covers together, even during a retry."""
    store.db.execute("SAVEPOINT batch_read")
    try:
        yield
    finally:
        store.db.execute("RELEASE batch_read")


def _saved_bytes(store, header, *, include_errors):
    totals = f"COALESCE(SUM({sql_bytes('result')}), 0)"
    if include_errors:
        totals += f" + COALESCE(SUM({sql_bytes('error')}), 0)"
    (size,) = store.db.execute(
        f"SELECT {totals} FROM archive_batch_items WHERE batch_id=?", (header["id"],)
    ).fetchone()
    return header["manifest_bytes"] + size


def _previous_results(store, header):
    if header is None:
        return {}
    with _read_snapshot(store):
        _check_size(
            _saved_bytes(store, header, include_errors=False), resources.window(fresh=True).queue
        )
        return {
            row["ordinal"]: dict(row)
            for row in store.db.execute(
                "SELECT ordinal,result FROM archive_batch_items WHERE batch_id=? AND result IS NOT NULL",
                (header["id"],),
            )
        }


def _prepare(store, progress, manifest, header):
    recorded = _previous_results(store, header)
    claims = workspace_budget.staging_claims(store, progress)
    rows, domains, targets, payloads = [], {}, {}, {}
    for ordinal, item in enumerate(manifest["items"]):
        progress.check()
        entry = {
            "ordinal": ordinal,
            "item_id": item["id"],
            "destination_id": item["destination"]["id"],
            "source_evidence": item["source"],
        }
        try:
            ready = _item_review(
                store, item, recorded.pop(ordinal, None), progress, claims, batch_id=manifest["id"]
            )
            requested = ready.pop("payload_packages", set())
            key = (item["source"]["catalogue_sha256"], item["destination"]["id"])
            previous = payloads.setdefault(key, set())
            require(
                not requested.intersection(previous),
                "BATCH_DUPLICATE",
                "Payload packages overlap for one source catalogue and target",
            )
            previous.update(requested)
            entry.update(state="READY", **ready)
            if ready["mode"] == "copy":
                review = ready["review"]
                domain = storage_capabilities.capacity_domain(review["storage_inspection"])
                dest = store.need("destinations", entry["destination_id"])
                free = max(
                    0,
                    min(
                        review["observed_free_bytes"],
                        review["storage_inspection"]["free_bytes"] - dest["reserve"],
                    ),
                )
                domains[domain] = min(domains.get(domain, free), free)
                target_free = review["configured_remaining_bytes"]
                if target_free is not None:
                    targets[dest["id"]] = min(targets.get(dest["id"], target_free), target_free)
                entry["capacity_domain"] = domain
        except Exception as exc:
            if isinstance(exc, Problem) and exc.code in ("CANCELLED", "PAUSED"):
                raise
            error = error_record(exc)
            entry.update(state="WAITING" if error["code"] in WAIT_CODES else "FAILED", error=error)
        rows.append(entry)
    for row in rows:
        if row["state"] != "READY" or row["mode"] != "copy":
            continue
        domain, target, required = (
            row["capacity_domain"],
            row["destination_id"],
            row["required_bytes"],
        )
        if required > domains[domain] or required > targets.get(target, required):
            row.update(
                state="WAITING",
                error={
                    "code": "BATCH_CAPACITY",
                    "message": "Earlier reviewed batch items consume the shared filesystem or medium budget",
                    "required_bytes": required,
                },
            )
        else:
            domains[domain] -= required
            if target in targets:
                targets[target] -= required
    binding = {
        "manifest_sha256": digest(manifest),
        "items": [
            {
                "item_id": row["item_id"],
                "state": row["state"],
                "mode": row.get("mode"),
                "approval": row.get("review", {}).get("approval"),
                "source_identity": row.get("source_identity"),
                "error_code": row.get("error", {}).get("code"),
            }
            for row in rows
        ],
    }
    return {
        "operation": "batch_copy",
        "batch_id": manifest["id"],
        "manifest_sha256": digest(manifest),
        "label": manifest["label"],
        "purpose": manifest["purpose"],
        "items": rows,
        "ready": sum(row["state"] == "READY" for row in rows),
        "waiting": sum(row["state"] == "WAITING" for row in rows),
        "failed": sum(row["state"] == "FAILED" for row in rows),
        "approval": digest(binding),
        "mode": "SEQUENTIAL",
        "source_deletion": False,
        "remaining_by_capacity_domain": domains,
    }


def _result_view(result):
    if result is None:
        return None
    value = {
        key: result[key]
        for key in ("state", "path", "replica_id", "reused", "lineage_id")
        if key in result
    }
    verified = result.get("verification") or {}
    value["verification"] = {
        key: verified[key]
        for key in (
            "state",
            "packages",
            "members",
            "logical_bytes",
            "catalogue_sha256",
            "parity_state",
        )
        if key in verified
    }
    return value


def preflight(store, progress, manifest=None, batch_id=None):
    manifest, header = _manifest(store, manifest, batch_id)
    report = _prepare(store, progress, manifest, header)
    for row in report["items"]:
        if "packages" in row:
            row["package_count"] = len(row.pop("packages"))
        if "result" in row:
            row["result"] = _result_view(row["result"])
        review = row.get("review", {})
        for key in (
            "packages",
            "selected_package_ids",
            "payload_package_ids",
            "required_metadata_package_ids",
            "missing_metadata_package_ids",
            "directory_metadata_package_ids",
        ):
            if isinstance(review.get(key), list) and len(review[key]) > 100:
                review[key + "_count"] = len(review.pop(key))
                review[key + "_omitted"] = True
    return report


def _ensure(store, manifest):
    row = store.one("SELECT id FROM archive_batches WHERE id=?", (manifest["id"],))
    if row:
        return
    stamp = now()
    store.db.execute(
        "INSERT INTO archive_batches VALUES (?,?,?,?,?,'PENDING',?,1,'{}')",
        (
            manifest["id"],
            manifest["created"],
            manifest["label"],
            digest(manifest),
            canonical(manifest).decode(),
            stamp,
        ),
    )
    for ordinal, item in enumerate(manifest["items"]):
        store.db.execute(
            "INSERT INTO archive_batch_items VALUES (?,?,?,?,?,'PENDING',0,?,NULL,NULL)",
            (
                manifest["id"],
                ordinal,
                item["source"]["build_id"],
                item["source"]["catalogue_sha256"],
                item["destination"]["id"],
                stamp,
            ),
        )
    store.commit()


def _start_item(store, batch_id, ordinal):
    row = store.one(
        "SELECT attempts FROM archive_batch_items WHERE batch_id=? AND ordinal=?",
        (batch_id, ordinal),
    )
    require(row is not None, "BATCH_ITEM", "Recorded batch item is absent")
    attempt = row["attempts"] + 1
    operation_id = _step_prefix(batch_id, ordinal) + "%012d" % attempt
    stamp = now()
    store.db.execute(
        "INSERT INTO operations VALUES (?,'batch_item','RUNNING',?,?,?,NULL,NULL)",
        (
            operation_id,
            stamp,
            stamp,
            canonical({"batch_id": batch_id, "ordinal": ordinal, "attempt": attempt}).decode(),
        ),
    )
    store.db.execute(
        "UPDATE archive_batch_items SET state='RUNNING',updated=?,attempts=?,error=NULL WHERE batch_id=? AND ordinal=?",
        (stamp, attempt, batch_id, ordinal),
    )
    store.commit()
    return operation_id


def _item_state(store, batch_id, ordinal, state, *, result=None, error=None, operation_id=None):
    encoded = canonical(result).decode() if result is not None else None
    failure = canonical(error).decode() if error is not None else None
    stamp = now()
    store.db.execute(
        "UPDATE archive_batch_items SET state=?,updated=?,result=COALESCE(?,result),error=? WHERE batch_id=? AND ordinal=?",
        (
            state,
            stamp,
            encoded,
            failure,
            batch_id,
            ordinal,
        ),
    )
    if operation_id is not None:
        store.db.execute(
            "UPDATE operations SET state=?,updated=?,result=?,error=? WHERE id=? AND kind='batch_item'",
            (
                state,
                stamp,
                encoded,
                failure,
                operation_id,
            ),
        )
    store.commit()


def run(store, progress, approval, manifest=None, batch_id=None):
    manifest, header = _manifest(store, manifest, batch_id)
    review = _prepare(store, progress, manifest, header)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Batch requires its current source, target and partial-success review",
        required=review["approval"],
    )
    _ensure(store, manifest)
    ident = manifest["id"]
    store.db.execute(
        "UPDATE archive_batches SET state='RUNNING',updated=? WHERE id=?", (now(), ident)
    )
    store.commit()
    complete = 0
    active = active_operation = None
    try:
        for item, viewed in zip(manifest["items"], review["items"]):
            progress.check()
            ordinal = viewed["ordinal"]
            progress.set_batch(
                ident, ordinal + 1, len(manifest["items"]), complete, viewed["destination_id"]
            )
            if viewed["state"] != "READY":
                _item_state(store, ident, ordinal, viewed["state"], error=viewed["error"])
                continue
            active = ordinal
            active_operation = _start_item(store, ident, ordinal)
            try:
                if viewed["mode"] == "verify":
                    result = dict(viewed["result"])
                    verified = replicas.verify(
                        store, result["replica_id"], progress, viewed["review"]["approval"]
                    )
                    require(
                        verified["verification"].get("parity_state") in ("VERIFIED", "NOT_PRESENT"),
                        "BATCH_REPLICA_DEGRADED",
                        "A completed target no longer contains every declared recovery sidecar; retained copies need review",
                        replica_id=result["replica_id"],
                        parity_state=verified["verification"].get("parity_state"),
                    )
                    result.update(reused=True, verification=verified["verification"])
                else:
                    result = destinations.copy(
                        store,
                        item["intent"]["bundle"],
                        viewed["destination_id"],
                        progress,
                        viewed["review"]["approval"],
                        packages=viewed["packages"],
                        expected_plan_id=item["source"]["plan_id"],
                    )
                result["lineage_id"] = archive_catalogues.record_lineage(
                    store,
                    item["source"]["catalogue_sha256"],
                    result,
                    batch_id=ident,
                    operation_id=getattr(progress, "operation_id", None),
                )
                _item_state(
                    store, ident, ordinal, "COMPLETE", result=result, operation_id=active_operation
                )
                complete += 1
                progress.set_batch(
                    ident,
                    ordinal + 1,
                    len(manifest["items"]),
                    complete,
                    viewed["destination_id"],
                )
            except Exception as exc:
                if isinstance(exc, Problem) and exc.code in ("CANCELLED", "PAUSED"):
                    raise
                error = error_record(exc)
                try:
                    _item_state(
                        store,
                        ident,
                        ordinal,
                        "WAITING" if error["code"] in WAIT_CODES else "FAILED",
                        error=error,
                        operation_id=active_operation,
                    )
                except Exception as secondary:
                    exc.batch_journal_error = str(secondary)
                    if isinstance(exc, Problem):
                        exc.detail["batch_journal_error"] = str(secondary)
                    raise exc from secondary
            active = active_operation = None
        counts = dict(
            store.db.execute(
                "SELECT state,COUNT(*) FROM archive_batch_items WHERE batch_id=? GROUP BY state",
                (ident,),
            )
        )
        total = sum(counts.values())
        require(total == len(review["items"]), "BATCH_CHANGED", "Recorded batch membership changed")
        detail = {
            "complete": counts.get("COMPLETE", 0),
            "waiting": counts.get("WAITING", 0),
            "failed": counts.get("FAILED", 0),
            "items": total,
        }
        state = (
            "COMPLETE"
            if detail["complete"] == total
            else "PARTIAL"
            if detail["complete"]
            else "FAILED"
            if detail["failed"]
            else "WAITING"
        )
        store.db.execute(
            "UPDATE archive_batches SET state=?,updated=?,detail=? WHERE id=?",
            (state, now(), canonical(detail).decode(), ident),
        )
        store.commit()
        progress.set_batch(
            ident,
            total,
            total,
            detail["complete"],
            review["items"][-1]["destination_id"],
        )
        summary = get(store, ident)
        if detail["failed"]:
            raise Problem(
                "BATCH_FAILED",
                "Some replication items failed; completed copies and exact retry evidence remain",
                batch_id=ident,
                counts=detail,
                items=[
                    {key: item[key] for key in ("ordinal", "state", "error")}
                    for item in summary["items"]
                ],
            )
        if state != "COMPLETE":
            summary["execution_state"] = "WAITING"
            summary["next_action"] = (
                "Inspect each waiting target, attach or free the required resource, then review "
                "this batch ID again. Completed copies are read back before reuse."
            )
        return summary
    except BaseException as exc:
        if isinstance(exc, Problem) and exc.code == "BATCH_FAILED":
            raise
        error = error_record(exc)
        state = (
            "CANCELLED"
            if error["code"] == "CANCELLED"
            else "WAITING"
            if error["code"] == "PAUSED"
            else "INTERRUPTED"
        )
        try:
            if active is not None:
                _item_state(store, ident, active, state, error=error, operation_id=active_operation)
            if state == "CANCELLED":
                store.db.execute(
                    "UPDATE archive_batch_items SET state='CANCELLED',updated=? WHERE batch_id=? AND state!='COMPLETE'",
                    (now(), ident),
                )
            store.db.execute(
                "UPDATE archive_batches SET state=?,updated=? WHERE id=?", (state, now(), ident)
            )
            store.commit()
        except Exception as secondary:
            exc.batch_journal_error = str(secondary)
            if isinstance(exc, Problem):
                exc.detail["batch_journal_error"] = str(secondary)
        raise


def get(store, batch_id):
    with _read_snapshot(store):
        header = _summary(store, batch_id)
        require(header is not None, "BATCH", "Batch not found")
        allowance = resources.window(fresh=True).queue
        if (
            header["manifest_bytes"] > allowance
            or _saved_bytes(store, header, include_errors=True) > allowance
        ):
            header["detail"] = json.loads(header["detail"])
            running = store.one(
                "SELECT 1 FROM archive_batch_items WHERE batch_id=? AND state='RUNNING' LIMIT 1",
                (batch_id,),
            )
            return dict(
                header,
                details_omitted=True,
                manifest=None,
                items=[],
                needs_reconciliation=bool(running),
                next_action="Free memory and reopen this batch to inspect the saved targets.",
            )
        row = _stored(store, header)
        row["items"] = store.rows(
            "SELECT * FROM archive_batch_items WHERE batch_id=? ORDER BY ordinal", (batch_id,)
        )
    for key in ("manifest", "detail"):
        row[key] = json.loads(row[key])
    for item in row["items"]:
        for key in ("result", "error"):
            item[key] = json.loads(item[key]) if item[key] else None
        item["result"] = _result_view(item["result"])
    row["needs_reconciliation"] = any(item["state"] == "RUNNING" for item in row["items"])
    return row


def listing(store, limit=100, offset=0):
    rows = store.rows(
        "SELECT id,created,label,manifest_sha256,state,updated,local_authority,detail FROM archive_batches ORDER BY created DESC,id LIMIT ? OFFSET ?",
        (limit, offset),
    )
    for row in rows:
        row["detail"] = json.loads(row["detail"])
    return {
        "rows": rows,
        "total": store.db.execute("SELECT COUNT(*) FROM archive_batches").fetchone()[0],
        "limit": limit,
        "offset": offset,
    }


def cancel(store, batch_id):
    row = _summary(store, batch_id)
    require(row is not None, "BATCH", "Batch not found")
    require(
        row["local_authority"] == 1,
        "BATCH_IMPORTED",
        "Imported evidence cannot change local execution state",
    )
    if row["state"] != "COMPLETE":
        store.db.execute(
            "UPDATE archive_batches SET state='CANCELLED',updated=? WHERE id=?", (now(), batch_id)
        )
        store.db.execute(
            "UPDATE archive_batch_items SET state='CANCELLED',updated=? WHERE batch_id=? AND state!='COMPLETE'",
            (now(), batch_id),
        )
        store.commit()
    return get(store, batch_id)


def history(store, batch_id, limit=100, offset=0):
    require(
        store.one("SELECT id FROM archive_batches WHERE id=?", (batch_id,)) is not None,
        "BATCH",
        "Batch not found",
    )
    prefix = "batchstep-" + batch_id[6:] + "-"
    bounds = (prefix, prefix + "~")
    # Sort only identifiers and byte counts. A previous attempt can contain
    # a larger result than the current batch, even after successful recovery.
    with _read_snapshot(store):
        rows = store.rows(
            "SELECT id,kind,state,created,updated,"
            f"{sql_bytes('arguments')} AS arg_bytes,"
            f"COALESCE({sql_bytes('result')},0)+COALESCE({sql_bytes('error')},0) AS data_bytes "
            "FROM operations WHERE id>=? AND id<? ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
            (*bounds, limit, offset),
        )
        total = store.db.execute(
            "SELECT COUNT(*) FROM operations WHERE id>=? AND id<?", bounds
        ).fetchone()[0]
        remaining = resources.window(fresh=True).queue
        for row in rows:
            size = row.pop("arg_bytes")
            row["arguments"] = row["result"] = row["error"] = None
            if size > remaining:
                row["details_omitted"] = True
            else:
                remaining -= size
        for row in rows:
            size = row.pop("data_bytes")
            if row.get("details_omitted"):
                continue
            columns = "arguments"
            if size <= remaining:
                remaining -= size
                columns += ",result,error"
            else:
                row["details_omitted"] = True
            values = store.one(f"SELECT {columns} FROM operations WHERE id=?", (row["id"],))
            for key, value in values.items():
                if value is not None:
                    row[key] = json.loads(value)
    return {
        "batch_id": batch_id,
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
