"""Verified external archive catalogues without fabricated local source plans."""

from __future__ import annotations

import hashlib
import json

from . import capacity, catalogue_members, recovery, retention, storage_capabilities
from .util import canonical, digest, now, require, root_identity


def _open(store, bundle, progress):
    root, kit, available = recovery.inspect_kit(bundle, progress=progress.recovery_callback())
    index = kit["index"]
    storage_capabilities.require_role(root, "archive_source")
    retention.require_available(store, index["build_id"], root)
    return root, kit, available


def source_recipe(store, bundle, packages, progress, *, collect=True):
    """Bind sealed package/object closure without reading payload bytes."""
    opened = _open(store, bundle, progress)
    records = []
    descriptor = _measure(opened, packages, progress, records.append if collect else None)
    return descriptor, opened[1]["index"], records


def _group_coverage(ordered, groups, progress):
    """A full adoption needs the directory set, never a list of every payload ID."""
    present = set()

    def ids():
        for ref in ordered:
            progress.check()
            ident = ref["package_id"]
            if ident in groups.metadata:
                present.add(ident)
            yield ident

    # inspect_kit already validated the namespace of each reference.
    required = groups.required(ids())
    require(
        required <= present,
        "ARCHIVE_METADATA_MISSING",
        "Required metadata is absent from source set",
    )


def _selection(root, index, available, packages, progress, summarize):
    """Resolve directory dependencies and retain only the IDs needed by the caller."""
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
    # Paged references are already strictly ordered by ID. Seek to a
    # declared subset after expansion rather than materialising every ID.
    ordered = (
        available
        if isinstance(available, recovery.PackagePages)
        else sorted(available, key=lambda ref: ref["package_id"])
    )
    dependencies, metadata_ids = recovery.directory_dependencies(index)
    selected = None
    receipts = {}
    if packages is not None:
        selected = set(packages)
    elif not summarize or (
        dependencies is not None and not isinstance(dependencies, recovery.DirectoryGroups)
    ):
        selected = {ref["package_id"] for ref in ordered}
    elif isinstance(dependencies, recovery.DirectoryGroups):
        _group_coverage(ordered, dependencies, progress)

    if dependencies is None and packages is not None:
        # Legacy sets have no dependency map. Keep only the requested receipts
        # while inferring directory-only packages from checked manifests.
        directories = {}
        for reference in ordered:
            ident = reference["package_id"]
            record, _, manifest = recovery.validate_receipt(
                root, reference, progress.recovery_callback(), hash_payload=False
            )
            if ident in selected:
                receipts[ident] = record
            if all(row["kind"] == "directory" for row in recovery.manifest_rows(manifest)):
                directories.setdefault(record["source_namespace"], []).append(ident)
        require(
            selected <= receipts.keys(), "PACKAGE", "Selected package is absent from archive set"
        )
        for ident in packages:
            selected.update(directories.get(receipts[ident]["source_namespace"], ()))
        metadata_ids = [ident for members in directories.values() for ident in members]
    elif dependencies is not None and selected is not None:
        evidence = capacity.metadata_plan_selection(
            selected, dependencies, known_metadata_ids=metadata_ids
        )
        if packages is None:
            require(
                not evidence["missing_metadata_package_ids"],
                "ARCHIVE_METADATA_MISSING",
                "Required metadata is absent from source set",
            )
        else:
            selected.update(evidence["required_metadata_package_ids"])

    completeness = (
        "complete"
        if dependencies is not None
        else "legacy_inferred"
        if packages is not None
        else "unknown"
    )
    if packages is not None:
        ordered = _selected_references(ordered, packages, selected)
    return ordered, selected, receipts, metadata_ids, completeness


def _selected_references(ordered, requested, selected):
    missing = selected.copy()
    candidates = ordered.select(selected) if isinstance(ordered, recovery.PackagePages) else ordered
    for ref in candidates:
        ident = ref["package_id"]
        if ident in missing:
            missing.remove(ident)
            yield ref
    require(missing.isdisjoint(requested), "PACKAGE", "Selected package is absent from archive set")
    require(not missing, "ARCHIVE_METADATA_MISSING", "Required metadata is absent from source set")


def _measure(opened, packages, progress, record_sink, *, summarize=False):
    root, kit, available = opened
    index = kit["index"]
    checksum = kit["catalogue_sha256"]
    ordered, selected, receipts, metadata_ids, completeness = _selection(
        root, index, available, packages, progress, summarize
    )
    hasher = hashlib.sha256(b"ArchivistArchiveObjects/1\n")
    object_count = byte_count = 0
    for reference in ordered:
        progress.check()
        ident = reference["package_id"]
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
        if record_sink is not None:
            record_sink(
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
    require(
        recovery.same_generation(root, kit, progress.recovery_callback()),
        "CATALOGUE_CHANGED",
        "Sealed catalogue changed while measuring package objects",
    )
    descriptor = {
        "bundle": str(root),
        "root_identity": root_identity(root),
        "catalogue_sha256": checksum,
        "build_id": index["build_id"],
        "plan_id": index["plan_id"],
        "plan_fingerprint": index["plan_fingerprint"],
        "archive_scope": index["scope"],
        "package_count": len(ordered) if selected is None else len(selected),
        "objects_digest": hasher.hexdigest(),
        "object_count": object_count,
        "package_object_bytes": byte_count,
        "metadata_completeness": completeness,
    }
    if not summarize:
        descriptor["packages"] = sorted(selected)
        descriptor["metadata_package_ids"] = sorted(set(metadata_ids) & selected)
    return descriptor


def _package_text(record):
    """Private SQLite text need not use the escaped ASCII of canonical hashes."""
    text = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # SQLite TEXT must be UTF-8. Keep escaped surrogate code points lossless.
    return text.encode("utf-8", "backslashreplace").decode("utf-8") if not text.isascii() else text


def adopt(
    store,
    bundle,
    progress,
    label="",
    index_members=True,
    catalogue_id=None,
    *,
    expected_archive=None,
):
    from .intent_files import checked_archive

    require(type(index_members) is bool, "CATALOGUE_INDEX", "Choose whether to index member names")
    require(
        isinstance(label, str) and len(label) <= 256,
        "CATALOGUE_LABEL",
        "Catalogue label is too long",
    )
    expected = get(store, catalogue_id) if catalogue_id is not None else None
    with checked_archive(bundle, expected_archive):
        opened = _open(store, bundle, progress)
    if expected is not None:
        # Refuse a replacement at a reused mount point before updating either
        # catalogue. A matching replica may have a different directory identity.
        require(
            expected["catalogue_sha256"] == opened[1]["catalogue_sha256"],
            "CATALOGUE_MISMATCH",
            "The attached archive differs from the selected catalogue. Check the media or catalogue it separately.",
        )
        label = label or expected["detail"]["label"]
    try:
        return _adopt_verified(store, opened, progress, label, index_members)
    except BaseException as exc:
        try:
            store.db.execute(
                "UPDATE archive_catalogues SET state='HISTORICAL' WHERE catalogue_sha256=?",
                (opened[1]["catalogue_sha256"],),
            )
            store.commit()
        except Exception as secondary:
            exc.catalogue_journal_error = str(secondary)
        raise


def _adopt_verified(store, opened, progress, label, index_members):
    root, kit, _ = opened
    index = kit["index"]
    checksum = kit["catalogue_sha256"]
    identity = kit["archive_identity"]
    result = recovery.run(root, progress=progress.recovery_callback(), _summary=True)
    require(
        result["state"] == "CONTENTS_VERIFIED" and result["parity_state"] != "DEGRADED",
        "CATALOGUE_INCOMPLETE",
        "Archive adoption requires complete package and declared object verification",
    )
    require(
        root_identity(root) == identity and result["catalogue_sha256"] == checksum,
        "CATALOGUE_CHANGED",
        "Archive changed during verification",
    )
    ident = "catalogue-" + checksum[:24]
    stamp = now()
    previous = store.one(
        "SELECT id,catalogue_sha256 FROM archive_catalogues WHERE id=? OR catalogue_sha256=?",
        (ident, checksum),
    )
    if previous:
        require(
            previous["id"] == ident and previous["catalogue_sha256"] == checksum,
            "CATALOGUE_CONFLICT",
            "Catalogue identifier belongs to different sealed evidence",
        )

    # Only take the write transaction after independent verification. A failed
    # refresh rolls both header and rows back to the prior complete generation.
    count = members = 0
    cache = None

    def append(record):
        nonlocal count, members, cache
        store.db.execute(
            "INSERT INTO archive_catalogue_packages(catalogue_id,position,package_id,record) VALUES(?,?,?,?)",
            (ident, count, record["package_id"], _package_text(record)),
        )
        if index_members:
            if cache is None:
                cache = catalogue_members.begin(store.db, ident)
            members += catalogue_members.append(store.db, cache, count, root, record, progress)
        count += 1

    with store.db:
        if previous:
            store.db.execute(
                "DELETE FROM archive_catalogue_packages WHERE catalogue_id=?", (ident,)
            )
        else:
            store.db.execute(
                "INSERT INTO archive_catalogues VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    checksum,
                    index["build_id"],
                    index["plan_id"],
                    index["plan_fingerprint"],
                    str(root),
                    canonical(identity).decode(),
                    "VERIFIED",
                    stamp,
                    stamp,
                    "{}",
                ),
            )
        measured = _measure(opened, None, progress, append, summarize=True)
        require(
            measured["root_identity"] == identity
            and measured["catalogue_sha256"] == checksum
            and count == result["packages"] == measured["package_count"],
            "CATALOGUE_CHANGED",
            "Catalogue or package coverage changed during adoption",
        )
        detail = {
            "label": label or root.name,
            "catalogue": {k: v for k, v in index.items() if k != "packages"},
            "catalogue_header_only": True,
            "package_count": count,
            "indexed_members": members if index_members else None,
            "object_closure": {
                key: measured[key]
                for key in ("objects_digest", "object_count", "package_object_bytes")
            },
            "verification": result,
            "local_source_plan_created": False,
        }
        progress.check()
        store.db.execute(
            "UPDATE archive_catalogues SET root=?,root_identity=?,state='VERIFIED',verified=?,detail=? WHERE id=?",
            (
                str(root),
                canonical(identity).decode(),
                stamp,
                canonical(detail).decode("ascii"),
                ident,
            ),
        )
    return {
        "catalogue_id": ident,
        "state": "CATALOGUE_VERIFIED",
        "catalogue_sha256": checksum,
        "root": str(root),
        "packages": count,
        "indexed_members": detail["indexed_members"],
        "object_count": measured["object_count"],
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


def check_restore_sources(store, catalogue_ids, collection):
    """Allow separate sets and replicas of the same plan, never trust a cached location."""
    require(
        isinstance(catalogue_ids, list)
        and catalogue_ids
        and all(isinstance(item, str) and item for item in catalogue_ids),
        "CATALOGUE_SELECTION",
        "Select recorded catalogue IDs",
    )
    bindings = []
    for ident in sorted(set(catalogue_ids)):
        record = get(store, ident)
        header = record["detail"]["catalogue"]
        require(
            all(
                header.get(key) == collection[key]
                for key in ("collection_id", "plan_id", "plan_fingerprint", "planned_packages")
            ),
            "CATALOGUE_SELECTION",
            "The attached collection differs from the plan selected in the offline catalogue",
            catalogue_id=ident,
        )
        bindings.append({"catalogue_id": ident, "catalogue_sha256": record["catalogue_sha256"]})
    return bindings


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


def package_ids(store, row):
    detail = row["detail"]
    if "packages" in detail:  # AP2/11 and earlier
        return {record["package_id"] for record in detail["packages"]}
    ids = {
        item[0]
        for item in store.db.execute(
            "SELECT package_id FROM archive_catalogue_packages WHERE catalogue_id=?", (row["id"],)
        )
    }
    require(
        len(ids) == detail["package_count"],
        "CATALOGUE_REFRESH_REQUIRED",
        "Incomplete offline package index",
    )
    return ids


def _decode(ident, raw):
    record = json.loads(raw)
    require(
        record["package_id"] == ident,
        "CATALOGUE_REFRESH_REQUIRED",
        "Offline package identity changed",
    )
    return record


def selected_records(store, row, selected):
    """Read only selected object lists in the catalogue's canonical ID order."""
    if "packages" in row["detail"]:
        for record in row["detail"]["packages"]:
            if record["package_id"] in selected:
                yield record
        return
    for ident in sorted(selected):
        record = store.db.execute(
            "SELECT record FROM archive_catalogue_packages WHERE catalogue_id=? AND package_id=?",
            (row["id"], ident),
        ).fetchone()
        require(record is not None, "CATALOGUE_REFRESH_REQUIRED", "Missing offline package")
        yield _decode(ident, record[0])


def package_page(store, catalogue_id, limit=100, offset=0):
    row = get(store, catalogue_id)
    detail = row["detail"]
    if "packages" in detail:
        total = len(detail["packages"])
        rows = detail["packages"][offset : offset + limit]
    else:
        total = detail["package_count"]
        rows = []
        for position, ident, record in store.db.execute(
            "SELECT position,package_id,record FROM archive_catalogue_packages "
            "WHERE catalogue_id=? AND position>=? ORDER BY position LIMIT ?",
            (catalogue_id, offset, limit),
        ):
            require(
                position == offset + len(rows),
                "CATALOGUE_REFRESH_REQUIRED",
                "Offline catalogue page has a gap",
            )
            rows.append(_decode(ident, record))
        require(
            len(rows) == min(limit, max(0, total - offset)),
            "CATALOGUE_REFRESH_REQUIRED",
            "Incomplete offline catalogue page",
        )
    return {
        "catalogue_id": catalogue_id,
        "catalogue_sha256": row["catalogue_sha256"],
        "state": row["state"],
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
        "source_accessed": False,
    }


def member_page(store, catalogue_id, progress, *, prefix="", after="", limit=100, criteria=None):
    """Report recorded placement and full sealed package cost without probing a root."""
    catalogue = store.one(
        "SELECT catalogue_sha256,build_id,plan_id,root,state,verified "
        "FROM archive_catalogues WHERE id=?",
        (catalogue_id,),
    )
    require(catalogue is not None, "CATALOGUE", "Archive catalogue not found")
    names, following, examined = catalogue_members.page(
        store, catalogue_id, prefix, after, limit, {} if criteria is None else criteria, progress
    )
    rows = []
    packages = {}
    for position, member in names:
        if position not in packages:
            entry = store.one(
                "SELECT package_id,record FROM archive_catalogue_packages "
                "WHERE catalogue_id=? AND position=?",
                (catalogue_id, position),
            )
            require(entry, "CATALOGUE_REFRESH_REQUIRED", "Missing indexed package")
            package = _decode(entry["package_id"], entry["record"])
            packages[position] = {
                "package_id": package["package_id"],
                "codec": package["codec"],
                "package_object_bytes": sum(obj["bytes"] for obj in package["objects"]),
            }
        rows.append({**member, **packages[position]})
    return {
        **catalogue,
        "catalogue_id": catalogue_id,
        "source_accessed": False,
        "prefix": prefix,
        "rows": rows,
        "next_after": following,
        "examined": examined,
        "observation": "Recorded location only. Recheck the current media before restoring.",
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
