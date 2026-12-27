"""Verified artifact locations and measured allocation across independent sets."""

from __future__ import annotations

import json
from pathlib import Path

from . import capacity, placement, recovery
from .util import Problem, canonical, no_links, now, require, root_identity, uid


def record_verified(
    store, bundle, verified_ids, progress, *, catalogue_sha256, binding, volume_id=None
):
    """Record only packages just read back by the caller's checked execution path."""
    root, kit, refs = recovery.inspect_kit(bundle, progress=progress.recovery_callback())
    require(
        kit["catalogue_sha256"] == catalogue_sha256 and root_identity(root) == binding,
        "ARTIFACT_CHANGED",
        "Archive root or catalogue changed after package readback",
    )
    index = kit["index"]
    plan = store.need("plans", index["plan_id"])
    require(
        index["plan_fingerprint"] == plan["fingerprint"], "ARTIFACT_PLAN", "Artifact plan differs"
    )
    remaining = set(verified_ids)
    build = store.one("SELECT id FROM builds WHERE id=?", (index.get("build_id"),))
    if volume_id is None:
        from .destinations import check_destination
        from .util import within

        for row in store.rows("SELECT id,path FROM destinations WHERE enabled=1"):
            if within(root, Path(row["path"])):
                check_destination(store, row["id"])
                volume_id = row["id"]
                break
    updated = []
    store.db.execute("SAVEPOINT artifact_locations")
    try:
        # Acquire writer intent before the first package read. A concurrent
        # journal commit must not invalidate a deferred snapshot before INSERT.
        # This changes no rows and keeps nested savepoint rollback unchanged.
        store.db.execute("UPDATE artifact_locations SET id=id WHERE 0")
        for ref in refs:
            if not remaining:
                break
            if ref["package_id"] not in remaining:
                continue
            remaining.remove(ref["package_id"])
            progress.check()
            receipt, artifact, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            objects = recovery.package_objects(receipt, ref)
            total = sum(recovery.located(root, obj["path"]).stat().st_size for obj in objects)
            logical = store.one(
                "SELECT logical_id,codec,level FROM packages WHERE plan_id=? AND id=?",
                (plan["id"], ref["package_id"]),
            )
            require(
                logical
                and logical["logical_id"] == receipt["logical_package_id"]
                and logical["codec"] == receipt["codec"]
                and logical["level"] == receipt["level"],
                "ARTIFACT_PACKAGE",
                "Artifact does not implement the saved package",
            )
            detail = {
                "root_identity": binding,
                "catalogue_sha256": catalogue_sha256,
                "preservation": receipt.get("preservation", recovery.BASE_PROFILE),
                "parity_percent": receipt.get("parity_percent", 0),
                "reference": ref,
                "verification": "Full encoded and decoded readback completed before recording; later availability is not a new readback",
            }
            store.db.execute(
                "INSERT INTO artifact_locations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(root,plan_id,package_id) DO UPDATE SET "
                "build_id=excluded.build_id,volume_id=excluded.volume_id,artifact_sha256=excluded.artifact_sha256,"
                "artifact_bytes=excluded.artifact_bytes,receipt_sha256=excluded.receipt_sha256,"
                "footprint_bytes=excluded.footprint_bytes,observed=excluded.observed,state=excluded.state,detail=excluded.detail",
                (
                    uid("location"),
                    plan["id"],
                    ref["package_id"],
                    build["id"] if build else None,
                    volume_id,
                    str(root),
                    receipt["artifact_sha256"],
                    artifact.stat().st_size,
                    ref["receipt_sha256"],
                    total,
                    now(),
                    "VERIFIED",
                    canonical(detail).decode(),
                ),
            )
            updated.append(ref["package_id"])
        require(not remaining, "ARTIFACT_SCOPE", "Verified package is absent")
        require(
            recovery.same_generation(root, kit, progress.recovery_callback())
            and root_identity(root) == binding,
            "ARTIFACT_CHANGED",
            "Archive changed while recording package locations",
        )
        store.db.execute("RELEASE artifact_locations")
        store.commit()
    except BaseException as exc:
        try:
            store.db.execute("ROLLBACK TO artifact_locations")
            store.db.execute("RELEASE artifact_locations")
        except Exception as cleanup:
            exc.location_cleanup_error = str(cleanup)
        raise
    return {"root": str(root), "registered_packages": updated, "volume_id": volume_id}


def register(store, bundle, progress, packages=None, *, expected_archive=None):
    """Explicitly verify an external or historical set before adding locations."""
    from . import retention
    from .intent_files import checked_archive

    with checked_archive(bundle, expected_archive):
        root, kit, _ = recovery.inspect_kit(bundle, packages, progress.recovery_callback())
    index = kit["index"]
    if store.one("SELECT id FROM builds WHERE id=?", (index.get("build_id"),)):
        retention.require_available(store, index["build_id"], root)
    return verify_existing(
        store, root, packages, progress, kit["catalogue_sha256"], binding=kit["archive_identity"]
    )


def verify_existing(
    store, root, packages, progress, catalogue_sha256, *, volume_id=None, binding=None
):
    """Keep the reviewed catalogue, decoded packages and recorded locations together."""
    if binding is None:
        binding = recovery.directory_identity(root)
    report = recovery.run(root, packages=packages, progress=progress.recovery_callback())
    require(
        report["catalogue_sha256"] == catalogue_sha256,
        "ARTIFACT_CHANGED",
        "Archive catalogue differs from the reviewed set",
    )
    require(
        report["parity_state"] != "DEGRADED",
        "ARTIFACT_PARITY",
        "Cannot register a complete location with missing or damaged recovery sidecars",
    )
    return record_verified(
        store,
        root,
        report["selected_package_ids"],
        progress,
        catalogue_sha256=catalogue_sha256,
        binding=binding,
        volume_id=volume_id,
    )


def listing(store, plan_id=None, *, limit=100, offset=0):
    where = " WHERE plan_id=?" if plan_id else ""
    args = (plan_id,) if plan_id else ()
    rows = store.rows(
        "SELECT * FROM artifact_locations" + where + " ORDER BY observed DESC,id LIMIT ? OFFSET ?",
        args + (limit, offset),
    )
    for row in rows:
        row["detail"] = json.loads(row["detail"])
    return rows


def measured_sets(store, plan, by_id, progress, preservation=None):
    """Inspect all known roots once; keep offline measurements historical only."""
    from .planning import check_preservation, measured_packages

    check_preservation(preservation)
    plan_id = plan["id"]
    roots = store.rows(
        "SELECT path AS root FROM builds WHERE plan_id=? AND state IN ('COMPLETE','PARTIAL_PLAN') "
        "UNION SELECT root FROM artifact_locations WHERE plan_id=? AND state='VERIFIED' ORDER BY root",
        (plan_id, plan_id),
    )
    available, unavailable = [], []
    for row in roots:
        progress.check()
        path = no_links(Path(row["root"]), missing_ok=True)
        if not (path / "ARCHIVE.json").is_file():
            unavailable.append({"root": str(path), "reason": "OFFLINE_OR_UNSEALED"})
            continue
        try:
            packages, measurement = measured_packages(
                plan, by_id, str(path), progress, preservation=preservation
            )
        except Problem as exc:
            if exc.code != "ALLOCATION_PROFILE":
                raise
            unavailable.append({"root": str(path), "reason": exc.code})
            continue
        available.append(
            {
                "root": str(path),
                "measurement": measurement,
                "packages": packages,
            }
        )
    return available, unavailable


def allocate(
    store,
    plan_id,
    media,
    progress,
    *,
    preservation=None,
    package_ids=None,
    expected_attachments=None,
):
    """Fit complete independently recoverable copy groups from many staging roots."""
    plan = store.need("plans", plan_id)
    from .selections import filter_packages

    bins = placement.collection_bins(store, media, progress, expected_attachments)
    recorded = store.rows("SELECT * FROM packages WHERE plan_id=? ORDER BY id", (plan_id,))
    all_packages = filter_packages(recorded, package_ids)
    dependencies, metadata_ids = capacity.package_metadata_dependencies(all_packages)
    roots, unavailable = measured_sets(
        store, plan, {p["id"]: p for p in recorded}, progress, preservation
    )
    copies = [{} for _ in bins]
    prices = {}
    requested = {p["id"] for p in all_packages}
    chosen = {}
    # Visit the memberships that actually exist. The first complete set
    # in recorded root order wins, as in the single-package lookup.
    for source in roots:
        available = source["packages"].keys()
        for ident in available:
            progress.check()
            if ident not in requested or ident in chosen:
                continue
            group = {ident, *dependencies.get(ident, ())}
            if group <= available:
                chosen[ident] = (source, group)
        if len(chosen) == len(requested):
            break
    placed = set()

    def try_place(ident):
        source, group = chosen[ident]
        root = source["root"]
        if root not in prices:
            kit = source["measurement"].get("recovery_kit", {})
            prices[root] = placement.PackageCosts(
                source["packages"],
                capacity.COPY_SET_ALLOWANCE_BYTES,
                kit.get("recovery_kit_bytes", 0),
                kit.get("largest_file_bytes", 0),
                kit.get("paged"),
            )
        for medium, sets in zip(bins, copies):
            progress.check()
            if not medium["usable"]:
                continue
            copy = sets.get(root) or placement.CopySet(prices[root])
            if copy.try_add(medium, group):
                # Keep the existing last-updated group order. Sort member
                # lists once, after placement of all payload and metadata.
                sets.pop(root, None)
                sets[root] = copy
                placed.update(group)
                return

    payload = [p["id"] for p in all_packages if p["kind"] == "data" and p["id"] in chosen]
    for ident in sorted(
        payload,
        key=lambda key: (
            -sum(chosen[key][0]["packages"][i]["allocation_bytes"] for i in chosen[key][1]),
            key,
        ),
    ):
        try_place(ident)
    for ident in sorted(set(metadata_ids) - placed):
        if ident in chosen:
            try_place(ident)
    placement.summarize(bins, [sets.values() for sets in copies], set(metadata_ids))
    for medium, sets in zip(bins, copies):
        medium["copy_groups"] = [
            {
                "bundle": root,
                "plan_id": plan_id,
                "packages": sorted(copy.selected),
                "required_bytes": copy.used,
                "metadata_completeness": "complete",
            }
            for root, copy in sets.items()
        ]
    placement.recheck_attachments(store, bins, progress)
    missing = sorted(requested - placed)
    return {
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "media": bins,
        "unallocated": missing,
        "unbuilt_or_unavailable": sorted(requested - chosen.keys()),
        "unavailable_roots": unavailable,
        "source_roots": [r["root"] for r in roots],
        "source_selections": {r["root"]: r["measurement"]["archive_selection"] for r in roots},
        "basis": "Measured available sets; each source-set copy group includes its metadata closure, recovery kit, sidecars and publication allowance. Copy requires a fresh destination review.",
        "globally_optimal": False,
    }
