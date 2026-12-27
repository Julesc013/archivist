"""Explicitly retain exact allocation groups for bounded CLI/GUI handoffs.

Ordinary allocation is read-only. This operation records immutable membership
references in the workspace, without writing an archive or granting approval.
Copy preflight still checks current source objects and destination identity.
"""

from __future__ import annotations

from . import artifact_locations, intent_files, placement, planning, selections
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


def _batch_copies(report):
    """Offer one review only for the entire requested, measured selection."""
    if report["unallocated_count"] or report["unbuilt_or_unavailable_count"]:
        return []
    copies = []
    for medium in report["media"]:
        target = medium.get("destination_id")
        if not target:
            return []
        for group in medium["copy_groups"]:
            if not group["copy_ready"]:
                return []
            bundle = group["bundle"]
            copies.append(
                dict(
                    bundle=bundle,
                    destination=target,
                    selection=group["selection"],
                    expected_archive=report["source_selections"][bundle],
                    expected_attachment=medium["attachment_id"],
                )
            )
    return copies


def batch_input(value):
    """Keep plain copy lists and check saved proposals against every displayed group."""
    if not isinstance(value, dict) or value.get("format") != "ArchivistFrozenAllocation/1":
        return value
    try:
        copies = _batch_copies(value) if value.get("collection") is True else []
    except (KeyError, TypeError, AttributeError):
        copies = []
    require(
        copies and copies == value.get("batch_copies"),
        "BATCH_ITEMS",
        "Recalculate fit with all selected archives and registered destinations online",
    )
    return copies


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
    expected_attachments=None,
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
            store,
            plan_id,
            media,
            progress,
            preservation=preservation,
            package_ids=packages,
            expected_attachments=expected_attachments,
        )
        sources = allocated["source_selections"]
    else:
        require(
            expected_attachments is None
            and isinstance(media, list)
            and media
            and all(isinstance(item, dict) and "destination_id" not in item for item in media),
            "MEDIA",
            "Use collection allocation to resolve registered destinations",
        )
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
    if collection:
        placement.recheck_attachments(store, result["media"], progress)
        result["batch_copies"] = _batch_copies(result)
    # Application commits the group rows together with this operation receipt.
    # Cancellation or any later group failure rolls all new references back.
    progress.check()
    result["selection_basis"] = (
        "Exact immutable package memberships are retained in the workspace. Displayed package lists are bounded previews; use each complete selection receipt for current copy preflight. Estimated or mixed allocations do not authorize a measured copy handoff."
    )
    return result
