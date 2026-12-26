"""Verified artifact locations and measured allocation across independent sets."""

from __future__ import annotations

import json
from pathlib import Path

from . import capacity, recovery
from .util import Problem, canonical, hash_file, no_links, now, require, root_identity, uid


def record_verified(store, bundle, verified_ids, progress, *, volume_id=None):
    """Record only packages just read back by the caller's checked execution path."""
    root, index, refs = recovery.inspect(bundle, progress=progress.recovery_callback())
    plan = store.need("plans", index["plan_id"])
    require(
        index["plan_fingerprint"] == plan["fingerprint"], "ARTIFACT_PLAN", "Artifact plan differs"
    )
    verified = set(verified_ids)
    require(
        verified <= {r["package_id"] for r in refs}, "ARTIFACT_SCOPE", "Verified package is absent"
    )
    build = store.one("SELECT id FROM builds WHERE id=?", (index.get("build_id"),))
    binding = root_identity(root)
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
            if ref["package_id"] not in verified:
                continue
            progress.check()
            receipt, artifact, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            objects = recovery.package_objects(receipt, ref)
            total = sum(recovery.located(root, obj["path"]).stat().st_size for obj in objects)
            receipt_hash = hash_file(recovery.located(root, ref["receipt"]), progress)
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
                    receipt_hash,
                    total,
                    now(),
                    "VERIFIED",
                    canonical(detail).decode(),
                ),
            )
            updated.append(ref["package_id"])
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


def register(store, bundle, progress, packages=None):
    """Explicitly verify an external or historical set before adding locations."""
    from . import retention

    root, index, refs = recovery.inspect(bundle, packages, progress.recovery_callback())
    if store.one("SELECT id FROM builds WHERE id=?", (index.get("build_id"),)):
        retention.require_available(store, index["build_id"], root)
    recovery.run(root, packages=packages, progress=progress.recovery_callback())
    return record_verified(store, root, [r["package_id"] for r in refs], progress)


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


def measured_sets(store, plan_id, progress, preservation=None):
    """Inspect all known roots once; keep offline measurements historical only."""
    from .planning import allocation_packages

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
            packages, measurement = allocation_packages(
                store, plan_id, str(path), progress, preservation=preservation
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
                "packages": {p["id"]: p for p in packages if p["footprint"]["basis"] == "measured"},
            }
        )
    return available, unavailable


def allocate(store, plan_id, media, progress, *, preservation=None, package_ids=None):
    """Fit complete independently recoverable copy groups from many staging roots."""
    from . import planning

    plan = store.need("plans", plan_id)
    from .selections import filter_packages

    all_packages = filter_packages(
        store.rows("SELECT * FROM packages WHERE plan_id=? ORDER BY id", (plan_id,)), package_ids
    )
    dependencies, metadata_ids = capacity.package_metadata_dependencies(all_packages)
    roots, unavailable = measured_sets(store, plan_id, progress, preservation)
    # Reuse the established strict capacity validation, including LTFS kind.
    validated = planning.allocate([], media)["media"]
    bins = [{**m, "copy_groups": []} for m in validated]
    chosen = {}
    for package in all_packages:
        group = {package["id"], *dependencies.get(package["id"], [])}
        for source in roots:
            if group <= source["packages"].keys():
                chosen[package["id"]] = (source, group)
                break
    placed = set()

    def try_place(ident):
        source, group = chosen[ident]
        for medium in bins:
            progress.check()
            if medium["usable"] <= 0:
                continue
            previous = next(
                (g for g in medium["copy_groups"] if g["bundle"] == source["root"]), None
            )
            ids = group | (set(previous["packages"]) if previous else set())
            packages = [source["packages"][p] for p in sorted(ids)]
            kit = source["measurement"].get("recovery_kit", {})
            candidate = planning.allocate(
                packages,
                [
                    {
                        "id": medium.get("id"),
                        "capacity": medium["usable"],
                        "kind": medium["kind"],
                        "max_file": medium["max_file"],
                    }
                ],
                set_allowance_bytes=capacity.COPY_SET_ALLOWANCE_BYTES,
                recovery_kit_bytes=kit.get("recovery_kit_bytes", 0),
                set_largest_file_bytes=kit.get("largest_file_bytes", 0),
                paged_kit=kit.get("paged"),
                dependencies={key: value for key, value in dependencies.items() if key in ids},
                metadata_package_ids=set(metadata_ids) & ids,
                progress=progress,
            )
            if candidate["unallocated"]:
                continue
            group_bytes = candidate["media"][0]["used"]
            total = medium["used"] - (previous["required_bytes"] if previous else 0) + group_bytes
            if total > medium["usable"]:
                continue
            if previous:
                medium["copy_groups"].remove(previous)
            medium["copy_groups"].append(
                {
                    "bundle": source["root"],
                    "plan_id": plan_id,
                    "packages": sorted(ids),
                    "required_bytes": group_bytes,
                    "metadata_completeness": "complete",
                }
            )
            medium["used"] = total
            placed.update(ids)
            medium["packages"] = sorted(set(medium["packages"]) | ids)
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
    missing = sorted({p["id"] for p in all_packages} - placed)
    return {
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "media": bins,
        "unallocated": missing,
        "unbuilt_or_unavailable": sorted({p["id"] for p in all_packages} - chosen.keys()),
        "unavailable_roots": unavailable,
        "source_roots": [r["root"] for r in roots],
        "basis": "Measured available sets; each source-set copy group includes its metadata closure, recovery kit, sidecars and publication allowance. Copy requires a fresh destination review.",
        "globally_optimal": False,
    }
