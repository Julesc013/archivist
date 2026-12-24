"""Shared operation policies used by direct, queued and browser clients.

Review requirements describe existing authorization boundaries, not every
operation that writes a workspace row. A descriptor conveys no approval itself.
Execution still validates the current evidence through the operation service.
"""

from __future__ import annotations
from .util import require


SETTINGS_WRITES = ("settings_update", "settings_reset")
SOURCE_WRITES = ("scan", "bind", "import_efu")
PLAN_CHANGES = ("plan", "revise", "revert")


PLAN_PREFIX = "ram:"


def temporary_ref(value):
    return isinstance(value, str) and value.startswith(PLAN_PREFIX)


APPROVALS = {
    name: "preflight_" + name
    for name in (
        *SOURCE_WRITES,
        *SETTINGS_WRITES,
        *PLAN_CHANGES,
        "destination",
        "export",
        "export_inventory",
        "export_review",
        "export_intent",
        "handoff_export",
        "sealed_copy_manifest",
        "handoff_bind",
        "export_diagnostics",
        "import",
        "build",
        "staging_build",
        "staging_retire",
        "copy",
        "batch_copy",
        "history_compact",
        "destination_repair",
        "restore",
        "archive_restore",
        "collection_restore",
        "rebind_build",
        "rebase_rebind",
        "replica_verify",
        "compare_source",
        "sample",
        "replica_finalize",
        "snapshot_create",
        "snapshot_remove",
        "transport_write",
        "transport_read",
        "tape_write",
        "tape_capture",
        "source_media_update",
    )
}


# Every mutating entry point has exactly one admission policy. These actions
# stay within the approved control workspace, job inbox or live session.
# Their individual handlers still enforce the state checks described here.
DIRECT = {
    "job_submit": (
        "job",
        "Freeze the request in the local queue. The requested operation keeps its own review requirements.",
    ),
    "job_cancel": (
        "job",
        "Request cancellation for this job generation. Check the final state before detaching media.",
    ),
    "job_pause": (
        "job",
        "Request a cooperative pause of this attempt. An existing cancellation takes priority.",
    ),
    "job_reconcile": (
        "job",
        "Check whether this stopped job can be retried and record the decision. No work is restarted.",
    ),
    "job_resume": (
        "job",
        "Recheck local authority, attempt and approval before queuing the unchanged request again.",
    ),
    "batch_cancel": (
        "record",
        "Cancel unfinished items of this local batch. Completed copies stay in place.",
    ),
    "set_preferences": (
        "preference",
        "Save only validated appearance, view and selection preferences.",
    ),
    "migrate": (
        "record",
        "Verify legacy seals and record supported observations and plans. Old approvals are excluded.",
    ),
    "catalogue_adopt": (
        "readback",
        "Verify the sealed set and record its catalogue. A failed verification can mark an earlier record historical.",
    ),
    "register_artifacts": (
        "readback",
        "Verify the requested packages before recording their current locations.",
    ),
    "drive_health": (
        "observation",
        "Query the named device and record its response. The query can wake a drive.",
    ),
    "replica_detached": (
        "observation",
        "Record absence of the finalized mount. This does not eject media or prove a physical reload.",
    ),
    "staging_pool_save": (
        "record",
        "Check the registered disks and update the placement pool at the expected revision.",
    ),
    "staging_release": (
        "record",
        "Release the selected inactive space claims. All archive files stay in place.",
    ),
    "freeze_allocation": (
        "record",
        "Record the selected package assignments. Copying still needs its own review.",
    ),
    "verify": (
        "readback",
        "Read and verify the selected archive contents. Record the result without restoring files.",
    ),
    "calibrate": (
        "readback",
        "Recheck the accepted build and record compression measurements. Existing plans stay unchanged.",
    ),
    "ram_discard": (
        "session",
        "Discard only the current in-memory proposal chain. Any previously saved copy stays on disk.",
    ),
}
JOB_CONTROLS = frozenset(name for name, (scope, _) in DIRECT.items() if scope == "job")
WRITE_ACTIONS = frozenset(APPROVALS) | frozenset(DIRECT)


def admission(action):
    if action in DIRECT:
        basis, detail = DIRECT[action]
    elif action in APPROVALS:
        basis, detail = (
            "review",
            "Check the current review against this exact operation before execution.",
        )
    else:
        basis, detail = (
            "inspect",
            "Use the selected scope for this query. Its result grants no write approval.",
        )
    return {"basis": basis, "detail": detail}


def approval_action(action):
    return APPROVALS.get(action)


def require_approval(action, arguments):
    if approval_action(action):
        approval = arguments.get("approval")
        require(
            isinstance(approval, str) and 0 < len(approval) <= 1024 and "\0" not in approval,
            "APPROVAL_REQUIRED",
            "This operation requires its current reviewed approval before acceptance or execution",
            action=action,
            preflight_action=approval_action(action),
        )


def device_reconciliation_required(action):
    # These prefixes remain fail-closed for future raw/robot adapters too.
    return action.startswith(("tape_", "raw_", "robot_"))


def queueable(action, reads, writes, heavy_reads, controls):
    return action not in controls and (
        action in writes | heavy_reads or (action in reads and action.startswith("preflight_"))
    )


def describe(reads, writes, heavy_reads, controls, name=None):
    from . import operation_explanation

    operation_explanation.assert_registry(reads, writes)
    known = reads | writes
    require(name is None or name in known, "ACTION", "Unknown operation", action=name)
    rows = []
    for action in sorted(known if name is None else (name,)):
        preparation = approval_action(action)
        rows.append(
            {
                "name": action,
                "read_only": action in reads,
                "heavy": action in heavy_reads,
                "queueable": queueable(action, reads, writes, heavy_reads, controls),
                "approval_required": preparation is not None,
                "admission": admission(action),
                "preflight_action": preparation,
                "retry_class": "device_reconciliation"
                if device_reconciliation_required(action)
                else "current_approval"
                if preparation
                else "explicit_reconcile",
                "automatic_replay_after_interruption": False,
                "explanation_format": operation_explanation.FORMAT,
                "effects": operation_explanation._effects(action, {}),
            }
        )
    return {
        "format": "ArchivistOperationContracts/2",
        "operations": rows,
        "default_media_access": "READ_ONLY",
        "write_authority": "CURRENT_REVIEW_PER_OPERATION",
        "workspace_authority": "EXPLICIT_CURRENT_PROCESS",
        "os_read_only_changed": False,
        "description_action": "operation_explain",
        "passive_description_io": "NONE",
        "lifecycle_descriptions": sorted(operation_explanation.LIFECYCLES),
    }
