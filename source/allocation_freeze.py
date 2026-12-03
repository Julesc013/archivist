"""Explicitly retain exact allocation groups for bounded CLI/GUI handoffs.

Ordinary allocation is read-only. This operation records immutable membership
references in the workspace, without writing an archive or granting approval.
Copy preflight still checks current source objects and destination identity.
"""

from __future__ import annotations

from . import artifact_locations, planning, selections
from .util import digest, now, require

PREVIEW = 100


def _preview(value, fields):
    result = dict(value)
    for name in fields:
        rows = result.get(name)
        if isinstance(rows, list):
            result[name + "_count"] = len(rows)
            result[name + "_omitted"] = max(0, len(rows) - PREVIEW)
            result[name] = rows[:PREVIEW]
    return result


def _group(store, plan, group, medium, basis, source, progress):
    ids = group["packages"]
    result = _preview(
        group,
        (
            "packages",
            "payload_package_ids",
            "directory_metadata_package_ids",
            "required_metadata_package_ids",
            "replicated_metadata_package_ids",
            "missing_metadata_package_ids",
        ),
    )
    complete = group.get("metadata_completeness") == "complete"
    result["copy_ready"] = False
    if not ids or not complete:
        result["selection_state"] = "EMPTY" if not ids else "INCOMPLETE_METADATA"
        return result
    receipt = selections.freeze_members(store, plan["id"], ids, progress)
    binding = {
        "format": "ArchivistAllocatedGroup/1",
        "plan_id": plan["id"],
        "plan_fingerprint": plan["fingerprint"],
        "selection_digest": receipt["selection_digest"],
        "medium_label": medium["id"],
        "source_bundle": source,
        "measurement_basis": basis,
        "allocated_bytes": group.get("required_bytes", group.get("used")),
        "payload_verified": False,
        "execution_approved": False,
    }
    binding["binding_sha256"] = digest(binding)
    result.update(
        selection=receipt,
        selection_state="FROZEN",
        allocation_binding=binding,
        copy_ready=basis == "measured" and bool(source),
    )
    return result


def run(
    store,
    plan_id,
    media,
    *,
    collection=False,
    bundle=None,
    preservation=None,
    packages=None,
    progress,
):
    require(
        type(collection) is bool,
        "ALLOCATION_SCOPE",
        "Collection allocation must be explicitly true or false",
    )
    require(
        not collection or bundle is None,
        "ALLOCATION_SCOPE",
        "Collection allocation discovers its registered staged roots; do not also provide one bundle",
    )
    plan = store.need("plans", plan_id)
    if collection:
        allocated = artifact_locations.allocate(
            store, plan_id, media, progress, preservation=preservation, package_ids=packages
        )
    else:
        allocated = planning.allocate_plan(
            store,
            plan_id,
            media,
            bundle=bundle,
            preservation=preservation,
            progress=progress,
            package_ids=packages,
        )
    result = _preview(allocated, ("unallocated", "unbuilt_or_unavailable", "package_footprints"))
    result.update(
        format="ArchivistFrozenAllocation/1",
        plan_id=plan_id,
        plan_fingerprint=plan["fingerprint"],
        created=now(),
        collection=collection,
        preview_limit=PREVIEW,
    )
    result["media"] = []
    for medium in allocated["media"]:
        progress.check()
        if collection:
            frozen = _preview(medium, ("packages",))
            frozen["copy_groups"] = [
                _group(store, plan, group, medium, "measured", group["bundle"], progress)
                for group in medium["copy_groups"]
            ]
        else:
            measurement = allocated["measurement"]
            frozen = _group(
                store,
                plan,
                medium,
                medium,
                measurement["basis"],
                measurement.get("bundle"),
                progress,
            )
        result["media"].append(frozen)
    # Application commits the group rows together with this operation receipt.
    # Cancellation or any later group failure rolls all new references back.
    progress.check()
    result["selection_basis"] = (
        "Exact immutable package memberships are retained in the workspace. Displayed package lists are bounded previews; use each complete selection receipt for current copy preflight. Estimated or mixed allocations do not authorize a measured copy handoff."
    )
    return result
