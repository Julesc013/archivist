"""Explicitly retain exact allocation groups for bounded CLI/GUI handoffs.

Ordinary allocation is read-only. This operation records immutable membership
references in the workspace, without writing an archive or granting approval.
Copy preflight still checks current source objects and destination identity.
"""

from __future__ import annotations

from . import artifact_locations, intent_files, planning, selections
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
    expected_archive=None,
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
    require(
        expected_archive is None or bundle is not None,
        "ALLOCATION_SCOPE",
        "A saved archive selection requires its explicit bundle path",
    )
    plan = store.need("plans", plan_id)
    if collection:
        allocated = artifact_locations.allocate(
            store, plan_id, media, progress, preservation=preservation, package_ids=packages
        )
        sources = allocated["source_selections"]
    else:
        if expected_archive is not None:
            intent_files.bind_archive(bundle, expected_archive)
        allocated = planning.allocate_plan(
            store,
            plan_id,
            media,
            bundle=bundle,
            preservation=preservation,
            progress=progress,
            package_ids=packages,
        )
        measurement = allocated["measurement"]
        selected = measurement.get("archive_selection")
        require(
            expected_archive is None or selected == expected_archive,
            "ARCHIVE_SELECTION_CHANGED",
            "The archive changed before allocation. Select the current medium again.",
        )
        sources = {measurement["bundle"]: selected} if selected is not None else {}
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
    # A later group may take long enough for the first medium to be swapped.
    # Recheck once per measured source, including implicitly discovered roots.
    for path, selected in sources.items():
        progress.check()
        intent_files.bind_archive(path, selected)
    # Application commits the group rows together with this operation receipt.
    # Cancellation or any later group failure rolls all new references back.
    progress.check()
    result["selection_basis"] = (
        "Exact immutable package memberships are retained in the workspace. Displayed package lists are bounded previews; use each complete selection receipt for current copy preflight. Estimated or mixed allocations do not authorize a measured copy handoff."
    )
    return result
