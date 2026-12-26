"""Verified external archive catalogues without fabricated local source plans."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import capacity, catalogue_format, recovery, retention, storage_capabilities
from .util import canonical, digest, hash_file, now, require, root_identity


def source_recipe(store, bundle, packages, progress):
    """Bind sealed package/object closure; this is not a payload readback."""
    root, index, available = recovery.inspect(bundle, progress=progress.recovery_callback())
    storage_capabilities.require_role(root, "archive_source")
    retention.require_available(store, index["build_id"], root)
    require(
        packages is None
        or (
            isinstance(packages, list)
            and bool(packages)
            and all(isinstance(item, str) for item in packages)
            and len(set(packages)) == len(packages)
        ),
        "PACKAGES",
        "Archive package selection must be nonempty and unique when specified",
    )
    # Paged references are already strictly ordered by ID. Keep the IDs
    # needed for dependency closure, then stream the selected rows in order.
    ordered = (
        available
        if isinstance(available, recovery.PackagePages)
        else sorted(available, key=lambda ref: ref["package_id"])
    )
    known = {ref["package_id"] for ref in ordered}
    selected = known.copy() if packages is None else set(packages)
    require(selected <= known, "PACKAGE", "Selected package is absent from archive set")
    dependencies = index.get("directory_metadata_dependencies")
    metadata_ids = index.get("directory_metadata_packages", [])
    receipts = {}
    if dependencies is None and packages is not None:
        # Legacy sets have no dependency map. Infer only directory-only package
        # ownership from their checked manifests; never assume an absent map
        # establishes complete metadata on a selected target.
        directories = {}
        for reference in ordered:
            ident = reference["package_id"]
            record, _, manifest = recovery.validate_receipt(
                root, reference, progress.recovery_callback(), hash_payload=False
            )
            receipts[ident] = record
            if all(row["kind"] == "directory" for row in recovery.manifest_rows(manifest)):
                directories.setdefault(record["source_namespace"], []).append(ident)
        for ident in tuple(selected):
            selected.update(directories.get(receipts[ident]["source_namespace"], ()))
        metadata_ids = [ident for members in directories.values() for ident in members]
    elif dependencies is not None:
        evidence = capacity.metadata_plan_selection(
            selected, dependencies, known_metadata_ids=metadata_ids
        )
        selected.update(evidence["required_metadata_package_ids"])
        require(
            selected <= known,
            "ARCHIVE_METADATA_MISSING",
            "Required metadata is absent from source set",
        )
    hasher = hashlib.sha256(b"ArchivistArchiveObjects/1\n")
    object_count = byte_count = 0
    package_records = []
    for reference in ordered:
        progress.check()
        ident = reference["package_id"]
        if ident not in selected:
            continue
        record = receipts.get(ident)
        if record is None:
            record, _, _ = recovery.validate_receipt(
                root, reference, progress.recovery_callback(), hash_payload=False
            )
        objects = recovery.package_objects(record, reference)
        measured_objects = []
        for item in sorted(objects, key=lambda obj: obj["path"]):
            path = recovery.located(root, item["path"])
            size = path.stat().st_size
            require(
                item["bytes"] is None or size == item["bytes"],
                "ARCHIVE_OBJECT_CHANGED",
                "Sealed package object length differs",
                path=item["path"],
            )
            hasher.update(canonical([ident, item["role"], item["path"], size, item["sha256"]]))
            hasher.update(b"\n")
            object_count += 1
            byte_count += size
            measured_objects.append({**item, "bytes": size})
        package_records.append(
            {
                "package_id": ident,
                "logical_package_id": record["logical_package_id"],
                "source_namespace": record["source_namespace"],
                "codec": record["codec"],
                "level": record["level"],
                "preservation": record.get("preservation", recovery.BASE_PROFILE),
                "logical_bytes": record["logical_bytes"],
                "members": record["member_count"],
                "receipt_sha256": reference["receipt_sha256"],
                "objects": measured_objects,
            }
        )
    descriptor = {
        "bundle": str(root),
        "root_identity": root_identity(root),
        "catalogue_sha256": hash_file(root / "ARCHIVE.json", progress),
        "build_id": index["build_id"],
        "plan_id": index["plan_id"],
        "plan_fingerprint": index["plan_fingerprint"],
        "archive_scope": index["scope"],
        "packages": sorted(selected),
        "package_count": len(selected),
        "objects_digest": hasher.hexdigest(),
        "object_count": object_count,
        "package_object_bytes": byte_count,
        "metadata_package_ids": sorted(set(metadata_ids) & selected),
        "metadata_completeness": (
            "complete"
            if dependencies is not None
            else "legacy_inferred"
            if packages is not None
            else "unknown"
        ),
    }
    return descriptor, index, package_records


def adopt(store, bundle, progress, label=""):
    require(
        isinstance(label, str) and len(label) <= 256,
        "CATALOGUE_LABEL",
        "Catalogue label is too long",
    )
    before, index, packages = source_recipe(store, bundle, None, progress)
    try:
        result = recovery.run(before["bundle"], progress=progress.recovery_callback())
        require(
            result["state"] == "CONTENTS_VERIFIED" and result["parity_state"] != "DEGRADED",
            "CATALOGUE_INCOMPLETE",
            "Archive adoption requires complete package and declared object verification",
        )
    except BaseException as exc:
        try:
            store.db.execute(
                "UPDATE archive_catalogues SET state='HISTORICAL' WHERE catalogue_sha256=?",
                (before["catalogue_sha256"],),
            )
            store.commit()
        except Exception as secondary:
            exc.catalogue_journal_error = str(secondary)
        raise
    root = Path(before["bundle"])
    require(
        root_identity(root) == before["root_identity"]
        and hash_file(root / "ARCHIVE.json", progress) == before["catalogue_sha256"]
        and result["catalogue_sha256"] == before["catalogue_sha256"],
        "CATALOGUE_CHANGED",
        "Archive root or sealed catalogue changed during adoption",
    )
    ident = "catalogue-" + before["catalogue_sha256"][:24]
    stamp = now()
    detail = {
        "label": label or root.name,
        "catalogue": index,
        "packages": packages,
        "object_closure": {
            key: before[key] for key in ("objects_digest", "object_count", "package_object_bytes")
        },
        "verification": result,
        "local_source_plan_created": False,
    }
    if isinstance(index["packages"], recovery.PackagePages):
        # Offline package rows already have the checked object closure.
        # Keep the header separately from those rows and the exact wire hash.
        detail["catalogue"] = {key: value for key, value in index.items() if key != "packages"}
        detail["catalogue_header_only"] = True
        detail["verification"] = catalogue_format.verification_record(result)
    encoded = canonical(detail)
    require(
        len(encoded) <= 64 * 1024 * 1024,
        "CATALOGUE_LIMIT",
        "Local catalogue evidence exceeds its 64 MiB metadata bound; archive remains unchanged",
    )
    encoded = encoded.decode("ascii")
    previous = store.one(
        "SELECT * FROM archive_catalogues WHERE id=? OR catalogue_sha256=?",
        (ident, before["catalogue_sha256"]),
    )
    if previous:
        require(
            previous["id"] == ident and previous["catalogue_sha256"] == before["catalogue_sha256"],
            "CATALOGUE_CONFLICT",
            "Catalogue identifier belongs to different sealed evidence",
        )
        store.db.execute(
            "UPDATE archive_catalogues SET root=?,root_identity=?,state='VERIFIED',verified=?,detail=? WHERE id=?",
            (
                str(root),
                canonical(before["root_identity"]).decode(),
                stamp,
                encoded,
                ident,
            ),
        )
    else:
        store.db.execute(
            "INSERT INTO archive_catalogues VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                ident,
                before["catalogue_sha256"],
                before["build_id"],
                before["plan_id"],
                before["plan_fingerprint"],
                str(root),
                canonical(before["root_identity"]).decode(),
                "VERIFIED",
                stamp,
                stamp,
                encoded,
            ),
        )
    store.commit()
    return {
        "catalogue_id": ident,
        "state": "CATALOGUE_VERIFIED",
        "catalogue_sha256": before["catalogue_sha256"],
        "root": str(root),
        "packages": len(packages),
        "object_count": before["object_count"],
        "verification": result,
        "reused": previous is not None,
        "source_modified": False,
        "local_source_plan_created": False,
    }


def get(store, catalogue_id):
    row = store.one("SELECT * FROM archive_catalogues WHERE id=?", (catalogue_id,))
    require(row is not None, "CATALOGUE", "Archive catalogue not found")
    row["root_identity"] = json.loads(row["root_identity"])
    row["detail"] = json.loads(row["detail"])
    return row


def listing(store, limit=100, offset=0):
    rows = store.rows(
        "SELECT id,catalogue_sha256,build_id,plan_id,plan_fingerprint,root,state,created,verified FROM archive_catalogues ORDER BY verified DESC,id LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return {
        "rows": rows,
        "total": store.db.execute("SELECT COUNT(*) FROM archive_catalogues").fetchone()[0],
        "limit": limit,
        "offset": offset,
        "observation": "Recorded verification history; availability and freshness require a new check",
    }


def package_page(store, catalogue_id, limit=100, offset=0):
    row = get(store, catalogue_id)
    packages = row["detail"]["packages"]
    return {
        "catalogue_id": catalogue_id,
        "catalogue_sha256": row["catalogue_sha256"],
        "state": row["state"],
        "rows": packages[offset : offset + limit],
        "total": len(packages),
        "limit": limit,
        "offset": offset,
        "source_accessed": False,
    }


def record_lineage(store, source_catalogue_sha256, result, *, batch_id=None, operation_id=None):
    catalogue = store.one(
        "SELECT id FROM archive_catalogues WHERE catalogue_sha256=?", (source_catalogue_sha256,)
    )
    replica = store.one("SELECT * FROM replicas WHERE id=?", (result["replica_id"],))
    require(replica is not None, "REPLICA_MISSING", "Verified copy has no recorded replica")
    detail = {
        "source_catalogue_sha256": source_catalogue_sha256,
        "target_catalogue_sha256": result["verification"]["catalogue_sha256"],
        "package_objects_byte_preserved": True,
        "transformation": "none",
        "catalogue_envelope": "A separate selected-set catalogue and copy receipt may be published",
    }
    ident = "lineage-" + digest([replica["id"], "REPLICATION"])[:24]
    previous = store.one(
        "SELECT * FROM archive_lineage WHERE replica_id=? AND operation='REPLICATION'",
        (replica["id"],),
    )
    if previous:
        require(
            json.loads(previous["detail"]) == detail,
            "LINEAGE_CONFLICT",
            "Replica lineage differs from the verified copy",
        )
        return previous["id"]
    store.db.execute(
        "INSERT INTO archive_lineage VALUES (?,?,?,?,?,?,?,?)",
        (
            ident,
            catalogue["id"] if catalogue else None,
            replica["id"],
            batch_id,
            operation_id,
            "REPLICATION",
            now(),
            canonical(detail).decode(),
        ),
    )
    store.commit()
    return ident
