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
