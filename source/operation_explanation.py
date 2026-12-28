"""Passive, bounded operation explanations and frozen CLI intent.

This module does not open paths, databases or devices, launch tools, submit jobs
or grant authority. It describes cached inputs. The ordinary Application path
is the only execution boundary; an explanation and its digest grant nothing.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import os
import shlex
import sys

from . import __version__, forecast, native_command_recipes, operations, settings
from . import recovery, resources
from .planning import MAX_GROUP_DEPTH
from .util import Problem, canonical, require

FORMAT = "ArchivistOperationExplanation/1"
INTENT_FORMAT = "ArchivistOperationIntent/1"
MAX_COMMAND_CHARS = 24000
MAX_DEPTH = 16

# This inventory is deliberately explicit. Adding an Application action without
# a classification fails registry validation, rather than acquiring a generic
# "read-only" explanation from its dispatcher category.
GROUPS = {
    "catalogue": "status forecast sources scans browse types issues plans archive_overview packages package members plan_diff scan_diff destinations volumes volume_history artifact_locations catalogues catalogue catalogue_packages catalogue_members batches batch batch_history staging_pools staging_reservations builds replicas replica_history filesystem_snapshots history preferences settings settings_schema operations source_media".split(),
    "plan": "plan revise revert package_selection allocate collection_allocate staging_allocate plan_review estimates duplicates batch_plan freeze_allocation".split(),
    "control": "ram_discard bind staging_pool_save staging_release batch_cancel replica_detached set_preferences settings_update settings_reset".split(),
    "acquire": "scan import_efu handoff_bind".split(),
    "summary": ["survey", "ram_plan", "ram_current"],
    "build": ["build", "staging_build"],
    "copy": ["copy", "batch_copy"],
    "readback": "verify compare_source replica_verify calibrate register_artifacts catalogue_adopt".split(),
    "restore": ["restore", "collection_restore", "archive_restore"],
    "export": "export export_inventory export_review export_diagnostics export_intent handoff_export sealed_copy_manifest".split(),
    "import": ["import", "migrate"],
    "rebind": ["build_resume", "rebind_build", "rebase_rebind"],
    "destination": ["destination", "destination_repair"],
    "snapshot": ["snapshot_create", "snapshot_remove"],
    "retention": ["staging_retire"],
    "history": ["history_review", "history_compact", "history_inspect"],
    "transport": ["transport_write", "transport_read", "transport_inspect"],
    "tape": ["tape_inspect", "tape_write", "tape_capture"],
    "device": ["drive_health"],
    "tools": ["doctor", "settings_check", "sample", "replica_finalize"],
    "lookup": [
        "recovery_find",
        "storage_inspect",
        "diagnostics_report",
        "handoff_inspect",
        "archive_open",
        "archive_verify",
    ],
    "pure": ["media_profiles", "media_compatibility", "settings_resolve", "operation_explain"],
    "jobs": "jobs job job_events job_lookup job_reconcile job_submit job_pause job_cancel job_resume".split(),
    "protection": ["source_media_update"],
}
GROUP = {action: group for group, actions in GROUPS.items() for action in actions}

PARAMETERS = {}
REQUIRED = {}
DEFAULTS = {}


def _arguments(names, allowed="", required="", **defaults):
    for name in names.split():
        PARAMETERS[name] = set(allowed.split())
        REQUIRED[name] = tuple(required.split())
        DEFAULTS[name] = defaults


_arguments("status sources preferences settings settings_schema doctor media_profiles source_media")
_arguments("operations", "name")
_arguments("forecast", "project " + " ".join(forecast.KEYS))
_arguments("operation_explain", "action arguments previous_digest draft", "action")
_arguments(
    "scans plans destinations volumes catalogues batches staging_pools builds replicas filesystem_snapshots history jobs",
    "limit offset",
    limit=100,
    offset=0,
)
_arguments("replicas", "build_id destination_id limit offset", limit=100, offset=0)
_arguments("browse", "snapshot_id node_id limit offset", "snapshot_id", limit=100, offset=0)
_arguments("types issues", "snapshot_id limit offset", "snapshot_id", limit=100, offset=0)
_arguments(
    "packages",
    "plan_id limit offset query kind snapshot_id exclude_package_id",
    "plan_id",
    limit=100,
    offset=0,
)
_arguments(
    "package members", "plan_id package_id limit offset", "plan_id package_id", limit=100, offset=0
)
_arguments(
    "plan_diff",
    "plan_id target_plan_id limit offset cursor exact_total",
    "plan_id target_plan_id",
    exact_total=False,
    limit=100,
    offset=0,
)
_arguments(
    "scan_diff",
    "snapshot_id target_snapshot_id limit offset",
    "snapshot_id target_snapshot_id",
    limit=100,
    offset=0,
)
_arguments("volume_history", "volume_id limit offset", "volume_id", limit=100, offset=0)
_arguments("artifact_locations", "plan_id limit offset", limit=100, offset=0)
_arguments(
    "catalogue catalogue_packages", "catalogue_id limit offset", "catalogue_id", limit=100, offset=0
)
_arguments("batch batch_history", "batch_id limit offset", "batch_id", limit=100, offset=0)
_arguments("staging_reservations", "pool_id limit offset", limit=100, offset=0)
_arguments("replica_history", "replica_id limit offset", "replica_id", limit=100, offset=0)
_arguments(
    "scan",
    "root label source_id backend es instance timeout index_policy hash_files cache_fingerprints cache_extensions cross_mounts filesystem_snapshot_id workspace_reserve queue_bytes",
)
_arguments("import_efu", "input root label", "input root")
_arguments("plan", "snapshots label policy workspace_reserve", "snapshots", label="Archive plan")
_arguments("revise", "plan_id compression codec_changes merge move lock split", "plan_id")
_arguments("revert", "plan_id target_plan_id", "plan_id target_plan_id")
_arguments("bind", "source_id root", "source_id root")
_arguments("archive_overview", "plan_id", "plan_id")
_arguments("package_selection", "plan_id criteria", "plan_id", criteria={})
_arguments(
    "allocate",
    "plan_id media bundle preservation packages selection",
    "plan_id media",
)
_arguments("collection_allocate", "plan_id media preservation packages selection", "plan_id media")
_arguments(
    "freeze_allocation",
    "plan_id media bundle preservation packages selection collection",
    "plan_id media",
    collection=False,
)
_arguments(
    "plan_review",
    "plan_id media bundle preservation limit offset",
    "plan_id",
    preservation="logical-files-v1",
    limit=100,
    offset=0,
)
_arguments(
    "estimates",
    "plan_id package_id preservation limit offset",
    "plan_id",
    preservation="logical-files-v1",
    limit=100,
    offset=0,
)
_arguments(
    "duplicates",
    "plan_id bundle limit offset member_limit",
    "plan_id",
    limit=100,
    offset=0,
    member_limit=10,
)
_arguments(
    "batch_plan", "copies label purpose", "copies", label="Archive replication", purpose="duplicate"
)
_arguments("batch_copy", "manifest batch_id")
_arguments("batch_cancel", "batch_id", "batch_id")
_arguments("staging_pool_save", "label members pool_id expected_revision", "label members")
_arguments("staging_release", "reservation_ids", "reservation_ids")
_arguments(
    "staging_allocate",
    "pool_id plan_id packages preservation parity_percent selection assignments",
    "pool_id plan_id",
)
_arguments(
    "staging_build",
    "pool_id plan_id packages accept_exclusions preservation parity_percent selection assignments",
    "pool_id plan_id",
    accept_exclusions=False,
)
_arguments(
    "build",
    "plan_id output packages accept_exclusions preservation parity_percent selection from_archive conversion_scratch",
    "plan_id output",
    accept_exclusions=False,
)
_arguments(
    "copy",
    "bundle destination packages expected_plan_id selection source_replica_id",
    "bundle destination",
)
_arguments("verify", "bundle packages expect_catalogue_sha256", "bundle")
_arguments("compare_source", "build_id packages resume_from", "build_id")
_arguments("calibrate", "bundle", "bundle")
_arguments("register_artifacts", "bundle packages", "bundle")
_arguments(
    "catalogue_adopt",
    "bundle label index_members catalogue_id",
    "bundle",
    label="",
    index_members=True,
)
_arguments(
    "catalogue_members",
    "catalogue_id prefix after limit criteria",
    "catalogue_id",
    prefix="",
    after="",
    limit=100,
)
_arguments("replica_verify", "replica_id path kind note", "replica_id", kind="readback", note="")
_arguments(
    "replica_finalize", "replica_id path adapter", "replica_id", adapter="ltfs-sync-xattr-v1"
)
_arguments("replica_detached", "replica_id", "replica_id")
_arguments(
    "restore",
    "bundle output packages member_paths permissions discard_xattrs native_metadata expect_catalogue_sha256",
    "bundle output",
    permissions=False,
    discard_xattrs=False,
)
_arguments(
    "collection_restore",
    "bundles output session packages catalogue_ids member_paths permissions discard_xattrs native_metadata",
    "bundles",
)
_arguments(
    "export",
    "output root ram_budget policy label cross_mounts queue_bytes project no_disk_scratch retain",
    "output",
)
_arguments(
    "ram_plan", "root ram_budget policy label cross_mounts queue_bytes retain project recover_job"
)
_arguments("ram_current", "recoveries before")
_arguments("ram_discard", "project", "project")
_arguments("export_intent", "output intent", "output intent")
_arguments(
    "handoff_export",
    "plan_id output criteria preservation parity_percent accept_exclusions",
    "plan_id output",
    criteria={},
    preservation="logical-files-v1",
    parity_percent=0,
    accept_exclusions=False,
)
_arguments(
    "archive_verify", "input format members expect_sha256", "input", format="auto", members=[]
)
_arguments(
    "archive_restore",
    "input output format members data_only",
    "input output format data_only",
    members=[],
)
_arguments("archive_open", "input format limit cursor", "input", format="auto", limit=100)
_arguments("handoff_inspect", "input", "input")
_arguments("sealed_copy_manifest", "bundle output", "bundle output")
_arguments(
    "handoff_bind",
    "input bindings expected_digest accept_metadata_differences accept_unhashed",
    "input bindings expected_digest",
    accept_metadata_differences=False,
    accept_unhashed=False,
)
_arguments("survey", "root snapshot_id depth mix queue_bytes cross_mounts project")
_arguments(
    "export_inventory",
    "snapshot_id output root depth mix queue_bytes cross_mounts project",
    "output",
)
_arguments(
    "export_review",
    "plan_id output media bundle preservation limit offset format",
    "plan_id output",
    preservation="logical-files-v1",
    limit=100,
    offset=0,
    format="json",
)
_arguments("diagnostics_report", "job_ids include_paths limit", include_paths=False, limit=20)
_arguments(
    "export_diagnostics",
    "output job_ids include_paths limit",
    "output",
    include_paths=False,
    limit=20,
)
_arguments("import", "input project output", "output")
_arguments("migrate", "input", "input")
_arguments("build_resume", "build_id", "build_id")
_arguments("rebind_build rebase_rebind", "build_id path", "build_id path")
_arguments(
    "destination",
    "path label kind capacity max_file reserve experimental media_id",
    "path label",
    kind="disk",
    reserve=0,
    experimental=False,
)
_arguments(
    "destination_repair",
    "destination kind experimental",
    "destination",
    kind="ltfs",
    experimental=False,
)
_arguments("snapshot_create", "source output", "source output")
_arguments("snapshot_remove", "snapshot_id", "snapshot_id")
_arguments(
    "staging_retire", "build_id action replica_ids minimum_copies", "build_id", action="retire"
)
_arguments("history_review", "job_ids keep_steps output", keep_steps=100)
_arguments("history_compact", "output job_ids keep_steps", "output", keep_steps=100)
_arguments("history_inspect", "path", "path")
_arguments("transport_write", "bundles media", "bundles media")
_arguments("transport_read", "image output expected_volume", "image output")
_arguments("transport_inspect", "image expected_volume", "image")
_arguments("tape_inspect", "device", "device")
_arguments(
    "tape_write",
    "image device expected_drive_serial expected_medium_serial blank_medium experimental",
    "image device expected_drive_serial expected_medium_serial",
    blank_medium=False,
    experimental=False,
)
_arguments(
    "tape_capture",
    "device expected_drive_serial expected_medium_serial output max_bytes rewind expected_volume experimental",
    "device expected_drive_serial expected_medium_serial output max_bytes",
    rewind=False,
    experimental=False,
)
_arguments(
    "drive_health",
    "device tool tape timeout device_type",
    "device",
    tool="smartctl",
    tape=False,
    timeout=15,
)
_arguments("settings_check", "tool root es instance timeout", tool="everything")
_arguments(
    "sample",
    "plan_id package_id max_bytes trial whole planned",
    "plan_id package_id",
)
_arguments(
    "recovery_find",
    "bundle query mode kind min_bytes max_bytes package_ids limit offset expect_catalogue_sha256",
    "bundle query",
    mode="substring",
    limit=100,
    offset=0,
)
_arguments("storage_inspect", "path role", "path", role="source")
_arguments(
    "media_compatibility",
    "drive_generation media_type operation recording_format",
    "drive_generation media_type",
    operation="write",
    recording_format="ltfs",
)
_arguments("settings_resolve", "action arguments", "action")
_arguments("settings_update", "changes expected_revision", "changes expected_revision")
_arguments("settings_reset", "keys expected_revision", "expected_revision")
_arguments("set_preferences", "appearance view selected_plan selected_snapshot")
_arguments("job", "job_id", "job_id")
_arguments(
    "job_pause job_cancel job_reconcile job_resume",
    "job_id expected_generation expected_state",
    "job_id",
)
_arguments("job_events", "job_id after limit", "job_id", after=0, limit=100)
_arguments("job_lookup", "idempotency_key", "idempotency_key")
_arguments("job_submit", "action arguments idempotency_key", "action")
_arguments("source_media_update", "roots expected_revision", "roots expected_revision")

LIFECYCLES = {
    "workspace": (
        "Choose and approve control workspace",
        "Review the selected workspace identity without creating it, then obtain explicit approval before database, lock, journal or scratch writes.",
    ),
    "service_start": (
        "Start local browser service",
        "Bind the local HTTP service and display the interface; an unopened workspace stays unopened until its separate permission review is approved.",
    ),
    "service_stop": (
        "Stop local browser service",
        "Request cancellation of owned workers and wait for their actual termination. Closing a tab alone does not cancel work; blocked kernel I/O has no promised shutdown deadline.",
    ),
    "service_activity": (
        "Background interface activity",
        "The interface reads bounded status, recorded inventory and job progress and saves presentation preferences only in the approved control workspace. Previously approved jobs can continue while details are open. Opening or copying details does not submit work, scan media or grant permission.",
    ),
    "standalone_restore": (
        "Independent archive verification and restore",
        "Use the sealed helper interface recorded by the archive. Current helpers require explicitly assigned scratch and current output consent. Historical helpers keep their own interface.",
    ),
    "standalone_transport": (
        "Independent transport image reader",
        "Read and validate framed groups. Extraction requires separately selected output consent; inspection does not write archive output.",
    ),
    "standalone_native_capture": (
        "Independent Linux native tape capture",
        "Explicitly bind drive and medium, review motion and byte bound, then capture through a read-only device descriptor into separately approved output.",
    ),
}
LIFECYCLES["workspace_open"] = LIFECYCLES["workspace"]

EFFECTS = {
    "control_read": (
        "Read control evidence",
        "Read recorded inventory, revisions, settings or job evidence in the approved workspace; cached records do not prove media are currently attached.",
    ),
    "metadata_read": (
        "Read storage metadata",
        "Observe selected directory entries, file identities, manifests or mount facts. No source write authority is granted.",
    ),
    "native_observation": (
        "Read native storage facts",
        "Observe selected volume, pool or backing metadata through supported native APIs; macOS/Linux pool queries can use bounded native helper commands. This is not a payload write probe or physical hardware qualification.",
    ),
    "content_read": (
        "Read file contents",
        "Read selected source/archive/output bytes for the named scan, build, validation or recovery procedure.",
    ),
    "control_write": (
        "Write control evidence",
        "Record results, immutable intent, reservations, settings or job state only in the separately approved control workspace.",
    ),
    "scratch_write": (
        "Use assigned scratch",
        "Use bounded temporary indexes or streams in the explicitly approved workspace/scratch and remove only owned temporary files.",
    ),
    "output_write": (
        "Write selected output",
        "Create only reviewed output and named owned partial/probe paths. Sources and archive inputs remain protected.",
    ),
    "metadata_write": (
        "Change selected metadata",
        "Apply the requested destination metadata, medium marker, snapshot or explicit finalization change only under its current review.",
    ),
    "owned_cleanup": (
        "Clean up owned working files",
        "Remove only operation-owned temporary/probe paths. A failed cleanup never establishes successful publication.",
    ),
    "deletion": (
        "Explicit deletion",
        "The selected lifecycle operation can remove owned data or obsolete progress records. Its separate current review and ownership checks remain required.",
    ),
    "subprocess": (
        "Run a native helper when required",
        "Use the selected existing backend/tool with argument arrays, bounded observation and cancellation where supported. Passive details never launch it.",
    ),
    "device_control": (
        "Query or control selected device",
        "Access only the explicit device. Some read-only tape status queries consume recovered-error counters; read-only descriptors do not make device observation physically inert.",
    ),
    "tape_motion": (
        "Move tape",
        "Reading advances tape position. Capture may reserve the drive, control its door and perform only explicitly reviewed rewind; uncertain operations are not automatically replayed.",
    ),
    "tape_write": (
        "Write tape payload and filemarks",
        "A current explicit tape-write review permits selected payload/filemark writes only after drive/medium binding and new-medium checks. There is no erase, append or automatic replay.",
    ),
    "host_read_effects": (
        "Host read side effects remain possible",
        "Reads on writable mounts can update host access-time or filesystem state. Application protection is not an OS-wide or hardware write blocker.",
    ),
}

GROUP_EFFECTS = {
    "catalogue": {"control_read"},
    "plan": {"control_read"},
    "control": {"control_read", "control_write"},
    "summary": {"control_read", "metadata_read", "host_read_effects"},
    "acquire": {
        "metadata_read",
        "control_write",
        "scratch_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "build": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "output_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "copy": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "output_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "readback": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "restore": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "output_write",
        "metadata_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "export": {"control_read", "control_write", "output_write", "owned_cleanup"},
    "import": {
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "rebind": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "output_write",
        "owned_cleanup",
        "host_read_effects",
    },
    "destination": {
        "control_read",
        "metadata_read",
        "control_write",
        "output_write",
        "metadata_write",
    },
    "snapshot": {
        "control_read",
        "metadata_read",
        "control_write",
        "output_write",
        "metadata_write",
        "subprocess",
    },
    "retention": {
        "control_read",
        "metadata_read",
        "content_read",
        "control_write",
        "scratch_write",
        "output_write",
        "metadata_write",
        "host_read_effects",
    },
    "history": {"control_read"},
    "transport": {"metadata_read", "content_read", "host_read_effects"},
    "tape": {"metadata_read", "device_control"},
    "device": {"device_control", "subprocess", "control_write"},
    "tools": {"control_read", "metadata_read", "subprocess"},
    "lookup": {"control_read", "metadata_read"},
    "pure": set(),
    "jobs": {"control_read"},
    "protection": {"control_read", "metadata_read", "control_write"},
}

PROCEDURES = {
    "catalogue": [
        (
            "Read recorded evidence",
            "Read the requested bounded control-store records; no new source scan or archive verification is implied.",
        ),
        (
            "Return named scope",
            "Report the actual page, counts and recorded state. Offline/cached evidence remains distinct from current media readiness.",
        ),
    ],
    "plan": [
        (
            "Resolve exact recorded scope",
            "Use the selected immutable observations, revision, complete selection or cached measurements.",
        ),
        (
            "Apply shared planning rules",
            "Apply the requested packing, metadata closure, capacity or report rules; estimates remain advisory.",
        ),
        (
            "Return plan evidence",
            "Return the requested result; a new plan/revision/frozen allocation records control evidence and never grants media-write permission.",
        ),
    ],
    "control": [
        (
            "Validate exact change",
            "Check the selected record, settings revision or reservation against its shared operation contract.",
        ),
        (
            "Record control change",
            "Update only approved workspace evidence. This does not move source payloads or permanently unlock a disk.",
        ),
    ],
    "summary": [
        (
            "Count eligible entries",
            "Walk live metadata or read the selected observation offline. No payloads are opened.",
        ),
        (
            "Reduce detail",
            "Keep totals and a bounded preview. Queued work saves job history. The result cannot authorise a build.",
        ),
    ],
    "acquire": [
        (
            "Validate source and acquisition policy",
            "Check the chosen source/snapshot, backend, source separation and current traversal policy.",
        ),
        (
            "Acquire observation",
            "Enumerate eligible metadata or import the chosen catalogue; hash payloads only when explicitly selected and supported.",
        ),
        (
            "Record observation",
            "Retain immutable inventory, coverage and exclusions in the approved workspace; index coverage does not prove current complete source contents.",
        ),
    ],
    "build": [
        (
            "Review selected scope and staging",
            "Revalidate the immutable plan, all selected packages, original or accepted archive identity, preservation recipe and current staging authority/capacity.",
        ),
        (
            "Build owned output",
            "After approval exercise owned output primitives, stream original files or decoded archive members to owned package partials and check each input while encoding.",
        ),
        (
            "Verify and publish",
            "Read back required objects, publish without replacing unrelated output, and record actual sealed coverage. Completed reusable packages remain subject to verification.",
        ),
    ],
    "copy": [
        (
            "Review archive and target identity",
            "Validate complete selected archive groups and current target identity, capacity, ownership and output authority.",
        ),
        (
            "Copy into owned output",
            "Copy declared objects to the reviewed target, retaining owned partial state and the relevant disk/LTFS publication protocol.",
        ),
        (
            "Read back and record",
            "Verify target objects before successful publication. A batch records each target separately and retains partial success.",
        ),
    ],
    "readback": [
        (
            "Identify selected archive evidence",
            "Bind the selected archive or replica to its recorded identities, seals and full chosen package scope.",
        ),
        (
            "Reread declared objects",
            "Check required object sizes, hashes, manifests and recovery consistency using explicitly assigned scratch.",
        ),
        (
            "Record observed verification",
            "Report only the verification actually completed; a prior receipt or current readback does not establish cartridge reload or future readability.",
        ),
    ],
    "restore": [
        (
            "Review recovery scope and output",
            "Validate complete package coverage, target names/limits, preservation policy, scratch and current output authority.",
        ),
        (
            "Extract into owned partials",
            "Decode and check declared objects while creating only the selected recovery output/session.",
        ),
        (
            "Verify restored bytes and publish",
            "Reread restored bytes before restrictive final modes and no-replace publication; incomplete collection coverage remains WAITING.",
        ),
    ],
    "export": [
        (
            "Select bounded evidence",
            "Read the exact requested inventory/workspace/review/diagnostic scope; diagnostic paths are redacted unless explicitly requested.",
        ),
        (
            "Review and publish new file",
            "Check separation and current exact-file approval, write an owned partial and publish without replacing existing output.",
        ),
        (
            "Report exported scope",
            "Return scope and available readback/digest evidence. An exported review carries no execution authority.",
        ),
    ],
    "import": [
        (
            "Validate input evidence",
            "Read and validate the selected evidence format, bounds and identities before accepting records.",
        ),
        (
            "Write approved control/output",
            "Use only approved workspace/output/scratch. Imported job evidence never transfers live execution authority.",
        ),
        (
            "Report imported records",
            "Report actual imported/migrated evidence and explicit failures; imported paths still need current local observation or rebinding.",
        ),
    ],
    "rebind": [
        (
            "Inspect recorded build ownership",
            "Bind the selected build and immutable plan to its marker and sealed catalogue at the explicitly selected path.",
        ),
        (
            "Verify before changing location",
            "For reconnect/rebase, perform full required readback and use the recoverable location journal. Build-resume only reports checked recipe/marker guidance.",
        ),
        (
            "Retain exact evidence",
            "Preserve committed archive bytes and history; a changed location invalidates earlier execution approval.",
        ),
    ],
    "destination": [
        (
            "Review selected medium",
            "Inspect the explicit destination, kind, native identity, capacity and supported role.",
        ),
        (
            "Write the reviewed marker",
            "After separate approval create/update only the narrowly owned marker/state allowed by this registration/repair protocol.",
        ),
        (
            "Keep later copies separate",
            "Registration supplies identity evidence; every subsequent copy still requires a fresh target review.",
        ),
    ],
    "snapshot": [
        (
            "Validate filesystem and ownership",
            "Require the supported Linux Btrfs adapter, correct subvolume/ownership and original-source separation; nested or unsupported cases refuse.",
        ),
        (
            "Review metadata mutation",
            "Creating or removing a snapshot changes its containing filesystem metadata. A strict protected-source-media policy must refuse it on protected storage.",
        ),
        (
            "Perform exact lifecycle action",
            "After approval create an owned read-only snapshot or remove only the verified owned derived snapshot, then record the actual result.",
        ),
    ],
    "retention": [
        (
            "Review exact owned staging set",
            "Validate build ownership, dependent jobs, chosen retire/undo/reclaim action and operator copy policy.",
        ),
        (
            "Verify qualifying replicas",
            "Where required, perform fresh readback and distinct observed storage-domain checks; LTFS needs its stronger lifecycle evidence.",
        ),
        (
            "Apply reviewed transition",
            "Retire to owned quarantine, undo that transition, or explicitly reclaim owned data through the recoverable journal. Reclaim is irreversible.",
        ),
    ],
    "history": [
        (
            "Select bounded history evidence",
            "Select only the requested completed/cancelled jobs and obsolete progress detail; authoritative intent/results/errors remain retained.",
        ),
        (
            "Verify saved evidence",
            "Inspection verifies an existing export. Compaction first publishes and independently verifies a new private export under current approval.",
        ),
        (
            "Compact only after verification",
            "Only compaction deletes the selected obsolete progress records. Reusable SQLite pages do not imply a smaller database file.",
        ),
    ],
    "transport": [
        (
            "Validate complete transport groups",
            "Check explicit whole-group selection, bootstrap/framing, native capacity and selected volume identity.",
        ),
        (
            "Process selected image",
            "Inspection reads framing; reviewed write/extraction creates only the selected owned output and never formats a physical tape.",
        ),
        (
            "Verify completion evidence",
            "Validate required group payloads and terminal framing before success; an incomplete volume is not complete archive coverage.",
        ),
    ],
    "tape": [
        (
            "Bind explicit Linux drive and medium",
            "Require supported native adapter conditions and current observed drive/medium identity; preflight does not reposition tape.",
        ),
        (
            "Perform reviewed device operation",
            "Inspection uses read-only status access. Capture separately reviews motion/output; writing separately reviews new-medium payload/filemark authority.",
        ),
        (
            "Retain uncertainty and readback",
            "Record actual completion/readback. An interrupted device operation needs explicit reconciliation; no generic automatic replay is allowed.",
        ),
    ],
    "device": [
        (
            "Select explicit observation tool",
            "Use only the named device and supported smartctl/sg_logs command, bounded timeout and output capture.",
        ),
        (
            "Record raw observation",
            "Record observed tool status/evidence without predicting reliability. The read-style diagnostic can have device-specific side effects.",
        ),
    ],
    "tools": [
        (
            "Resolve requested capability",
            "Use the selected runtime/backend/tool and its supported fixed argument recipe; capability absence remains an explicit failure/unknown.",
        ),
        (
            "Run the bounded operation",
            "Perform only the named diagnostic, sample or finalization, retaining primary failures and actual result evidence.",
        ),
    ],
    "lookup": [
        (
            "Read selected facts",
            "Use the operation's explicit archive/path/control scope; mounted facts and cached catalogue data are distinct.",
        ),
        (
            "Report limited observation",
            "Report supported facts, bounds and unknowns. Search results, nominal capability and diagnostics do not prove payload validity.",
        ),
    ],
    "pure": [
        (
            "Resolve shared values",
            "Return versioned static capability/contract information or typed settings resolution using the shared backend rules.",
        ),
        (
            "Return without authority",
            "The resulting descriptor is informational and supplies no permission or current media-readiness claim.",
        ),
    ],
    "jobs": [
        (
            "Identify exact durable job",
            "Bind the selected ID or submission to persisted intent; bounded history is distinct from active work.",
        ),
        (
            "Apply named job request",
            "Listing inspects evidence. Submit/control/reconcile/resume writes approved control evidence; accepted pause/cancel is not proof the worker has stopped.",
        ),
        (
            "Observe actual outcome",
            "Use durable attempts, result/error and readback receipts. Unknown acknowledgements or interrupted device work must not be replayed automatically.",
        ),
    ],
    "protection": [
        (
            "Review source media assignments",
            "Observe the explicitly selected source media and bind their storage relationships to the reviewed policy revision.",
        ),
        (
            "Apply explicit protection policy",
            "Record only the approved policy change; every writable role is refused on protected or inseparable media. Unknown required separation fails closed.",
        ),
    ],
}

BOOL_FIELDS = frozenset(
    "ordinary data_only exact_total index_members hash_files cache_fingerprints cache_extensions cross_mounts accept_exclusions permissions discard_xattrs experimental blank_medium rewind tape include_paths collection subtree accept_metadata_differences accept_unhashed mix retain no_disk_scratch recoveries whole planned".split()
)
INT_FIELDS = frozenset(forecast.NUMBERS) | frozenset(
    "workspace_reserve limit offset after node_id timeout parity_percent max_bytes min_bytes member_limit reserve capacity max_file expected_revision expected_generation keep_steps minimum_copies drive_generation queue_bytes ram_budget conversion_scratch".split()
)
LIST_FIELDS = frozenset(
    "assignments packages package_ids catalogue_ids snapshot_ids snapshots reservation_ids replica_ids job_ids bundles copies media members member_paths keys sources roots protected_sources".split()
)
OBJECT_FIELDS = frozenset(
    "policy criteria selection manifest changes compression trial codec_changes move split lock arguments draft intent bindings".split()
)
SECRET_FIELDS = frozenset(
    "approval workspace_approval write_approval token session_token session_id idempotency_key password credential credentials authorization api_key".split()
)
LITERAL_VALUES = frozenset(
    "filesystem everything auto report require-complete reconcile none gzip zstd logical-files-v1 posix-user-xattrs-v1 apple-forks-v1 windows-ads-v1 native portable discard readback reload independent-drive ltfs-sync disk ltfs retire undo reclaim duplicate migrate source staging destination restore workspace json html system light dark".split()
)


def registry_actions():
    return (
        frozenset(GROUP)
        | frozenset("preflight_" + action for action in operations.APPROVALS)
        | {"preflight_source_media_update"}
    )


def assert_registry(reads, writes):
    missing = (reads | writes) - registry_actions()
    require(
        not missing,
        "EXPLANATION_REGISTRY",
        "An operation has no explicit explanation",
        actions=sorted(missing),
    )
    require(
        set(GROUP) <= set(PARAMETERS),
        "EXPLANATION_REGISTRY",
        "Operation argument contract is missing",
    )


def _base(action):
    return action[10:] if action.startswith("preflight_") else action


def _validate_json(value, *, secrets=False):
    window = resources.observed_window()
    remaining = window.working

    def visit(item, depth):
        nonlocal remaining
        remaining -= sys.getsizeof(item, 0)
        require(
            depth <= MAX_DEPTH and remaining >= 0,
            "EXPLANATION_LIMIT",
            "Operation input exceeds structural bounds",
        )
        if isinstance(item, dict):
            for key, child in item.items():
                require(
                    isinstance(key, str) and 0 < len(key) <= 128 and "\0" not in key,
                    "ARGUMENTS",
                    "Invalid operation argument name",
                )
                require(
                    not key.startswith("_"),
                    "ARGUMENTS",
                    "Internal operation parameters are not public input",
                )
                if not secrets:
                    require(
                        key.lower() not in SECRET_FIELDS and not key.lower().endswith("_token"),
                        "INTENT_AUTHORITY",
                        "Execution authority and secrets cannot be copied in an intent",
                    )
                visit(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                visit(child, depth + 1)
        elif isinstance(item, str):
            require("\0" not in item, "ARGUMENTS", "Invalid string")
        else:
            require(
                item is None or type(item) in (bool, int, float),
                "ARGUMENTS",
                "Operation input must contain JSON values",
            )
            require(
                type(item) is not float or math.isfinite(item),
                "ARGUMENTS",
                "Nonfinite numbers are not valid operation input",
            )

    visit(value, 0)
    require(
        len(canonical(value)) <= window.queue,
        "EXPLANATION_LIMIT",
        "Free memory to describe the entire selection",
    )


def _typed_arguments(action, arguments):
    require(isinstance(arguments, dict), "ARGUMENTS", "Operation arguments must be an object")
    _validate_json(arguments, secrets=True)
    action = _base(action)
    unknown = set(arguments) - PARAMETERS[action] - {"approval"}
    require(
        not unknown,
        "ARGUMENTS",
        "Unknown public operation argument",
        action=action,
        arguments=sorted(unknown),
    )
    for key, value in arguments.items():
        if value is None:
            continue
        if key == "depth":
            valid = value == "all" or type(value) is int and 0 <= value <= MAX_GROUP_DEPTH
        elif key == "after" and action == "catalogue_members":
            valid = isinstance(value, str)
        elif key in BOOL_FIELDS:
            valid = type(value) is bool
        elif key in INT_FIELDS:
            valid = type(value) is int or (
                key == "timeout" and type(value) is float and math.isfinite(value)
            )
        elif key == "from_archive" and isinstance(value, list):
            valid = bool(value) and all(isinstance(item, str) and item.strip() for item in value)
        elif key == "member_paths":
            try:
                recovery.MemberSelection(value)
            except recovery.RecoveryError as error:
                raise Problem("ARGUMENTS", str(error), argument=key) from error
            valid = True
        elif key in LIST_FIELDS:
            valid = isinstance(value, list)
        elif key in OBJECT_FIELDS:
            valid = isinstance(value, dict)
        else:
            valid = isinstance(value, str) or key in ("merge", "move")
        require(valid, "ARGUMENTS", "Incorrect operation argument type", argument=key)
        if key in (
            "packages",
            "package_ids",
            "catalogue_ids",
            "snapshots",
            "snapshot_ids",
            "job_ids",
            "replica_ids",
            "reservation_ids",
            "roots",
        ):
            require(
                all(isinstance(item, str) and item for item in value),
                "ARGUMENTS",
                "Selected identifiers and paths must be nonempty strings",
                argument=key,
            )
            require(
                len(set(value)) == len(value),
                "ARGUMENTS",
                "Duplicate explicit selection is ambiguous",
                argument=key,
            )


def default_settings():
    return {
        "format": settings.FORMAT,
        "revision": 0,
        "values": {field.key: copy.deepcopy(field.default) for field in settings.FIELDS},
        "origins": {field.key: "default" for field in settings.FIELDS},
    }


def _path_slots(action, arguments):
    """Yield every mutable host-path slot, including nested transport inputs."""
    from .jobs import PATH_ARGUMENTS

    operation = _base(action)
    fields = set(PATH_ARGUMENTS.get(operation, ()))
    if operation == "storage_inspect":
        fields.add("path")
    if operation == "settings_check":
        fields.add("root")
    for field in fields:
        if field == "from_archive" and isinstance(arguments.get(field), list):
            for index in range(len(arguments[field])):
                yield arguments[field], index
        elif field in arguments:
            yield arguments, field
    if (
        operation in ("collection_restore", "transport_write")
        and arguments.get("bundles") is not None
    ):
        for index in range(len(arguments["bundles"])):
            yield arguments["bundles"], index
    if operation == "transport_write" and arguments.get("media") is not None:
        for item in arguments["media"]:
            require(isinstance(item, dict), "ARGUMENTS", "Transport media must contain objects")
            if "path" in item:
                yield item, "path"
    if operation == "batch_plan" and arguments.get("copies") is not None:
        for item in arguments["copies"]:
            require(isinstance(item, dict), "ARGUMENTS", "Batch copies must contain objects")
            if "bundle" in item:
                yield item, "bundle"
    if operation == "handoff_bind" and isinstance(arguments.get("bindings"), dict):
        for group in ("sources", "protection"):
            for row in arguments["bindings"].get(group, []):
                if isinstance(row, dict) and "root" in row:
                    yield row, "root"
    if operation == "source_media_update" and arguments.get("roots") is not None:
        for index in range(len(arguments["roots"])):
            yield arguments["roots"], index
    if operation in ("scan", "settings_check") and arguments.get("es"):
        value = arguments["es"]
        if os.path.isabs(value) or "/" in value or "\\" in value or value.startswith("~"):
            yield arguments, "es"
    if operation == "drive_health" and arguments.get("device"):
        value = arguments["device"]
        # Tools also accept host-specific device tokens. Never reinterpret a
        # bare token as a filename; unresolved tokens cannot be copied. Explicit
        # path spellings are frozen without opening or discovering any device.
        if os.name == "nt" and not os.path.splitdrive(value)[0] and value.startswith(("/", "\\")):
            # A drive-less device spelling may be a tool-specific identifier,
            # not a filesystem path on the current drive. Keep it unchanged.
            return
        if (
            os.path.isabs(value)
            or "/" in value
            or "\\" in value
            or value in (".", "..")
            or value.startswith("~")
            or (os.name == "nt" and os.path.splitdrive(value)[0])
        ):
            yield arguments, "device"


def _absolute_path(value, cwd):
    if value is None or value == "":
        return value
    require(isinstance(value, str), "ARGUMENTS", "Filesystem argument must be a string")
    if (
        os.name == "nt"
        and value.replace("/", "\\").startswith("\\\\")
        and not _fully_qualified_path(value)
    ):
        # An incomplete UNC/namespace prefix is not a current-drive path.
        # Preserve it for the blocker even when older splitdrive returns no drive.
        return value
    if value.startswith("~") or (
        os.name == "nt" and os.path.splitdrive(value)[0] and not os.path.isabs(value)
    ):
        return value
    if os.name == "nt" and not os.path.splitdrive(value)[0] and value.startswith(("/", "\\")):
        # On older supported Python versions ntpath.isabs('\\source') is true,
        # but Windows still obtains its drive from the process cwd. Freeze that
        # drive lexically now, without GetFullPathName or any path observation.
        return os.path.normpath(os.path.join(cwd, value))
    return os.path.normpath(value if os.path.isabs(value) else os.path.join(cwd, value))


def _fully_qualified_path(value):
    if os.name != "nt":
        return os.path.isabs(value)
    # ntpath.isabs changed across supported Python versions: older versions
    # reject complete UNC/device roots, while newer ones admit incomplete UNC
    # prefixes. Qualify roots lexically without consulting the current drive.
    path = value.replace("/", "\\")
    letters = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        device_namespace = path[2] == "."
        tail = path[4:]
        if tail[:4].upper() == "UNC\\":
            path = "\\\\" + tail[4:]
        else:
            if tail[1:2] == ":":
                return tail[0] in letters and (
                    tail[2:3] == "\\" or (device_namespace and len(tail) == 2)
                )
            root = tail.partition("\\")[0]
            return root not in ("", ".", "..") and root.upper() != "UNC" and ":" not in root
    if path.startswith("\\\\"):
        server, separator, tail = path[2:].partition("\\")
        share = tail.partition("\\")[0]
        return (
            bool(separator) and server not in ("", ".", "..", "?") and share not in ("", ".", "..")
        )
    return len(path) >= 3 and path[0] in letters and path[1:3] == ":\\"


def _freeze_paths(action, arguments, cwd):
    # No link resolution, home-directory query, executable search or stat.
    for container, key in _path_slots(action, arguments):
        if _base(action) == "drive_health" and key == "device":
            value = container[key]
            # The health adapter forwards the exact device spelling. Preserve
            # parent/trailing components: lexical normalization could retarget
            # a path through a symlink or turn a failing directory into a file.
            if (
                not value.startswith("~")
                and not os.path.isabs(value)
                and not (os.name == "nt" and os.path.splitdrive(value)[0])
            ):
                container[key] = os.path.join(cwd, value)
        else:
            container[key] = _absolute_path(container[key], cwd)
    return arguments


def _effects(action, arguments):
    base = _base(action)
    result = set(GROUP_EFFECTS[GROUP[base]])
    if base in ("plan", "revise", "revert", "freeze_allocation"):
        result.add("control_write")
    if (
        base in ("archive_open", "archive_verify", "archive_restore")
        and arguments.get("format") != "zip"
    ):
        result.add("subprocess")
    if base == "archive_restore":
        result -= {"scratch_write", "metadata_write"}
        if action.startswith("preflight_"):
            result.discard("owned_cleanup")
    if base == "compare_source":
        result -= {"owned_cleanup", "scratch_write"}
    if base == "ram_current" or (base in ("survey", "ram_plan") and "project" in arguments):
        result -= {"metadata_read", "host_read_effects"}
    if base == "ram_plan" and "recover_job" in arguments:
        result.add("content_read")
    if base == "export" and "project" in arguments:
        result.add("scratch_write")
    if base == "survey" and "snapshot_id" in arguments:
        result -= {"metadata_read", "host_read_effects"}
    if base == "export" and "root" in arguments:
        result |= {"metadata_read", "host_read_effects", "scratch_write"}
    if base == "export" and arguments.get("no_disk_scratch") is True:
        result.discard("scratch_write")
    if base == "export_inventory" and "root" in arguments:
        result |= {"metadata_read", "host_read_effects"}
    if base == "forecast":
        result.add("metadata_read")
    if base == "settings_resolve":
        result.add("control_read")
    if base == "staging_pool_save":
        result |= {"metadata_read", "native_observation", "host_read_effects"}
    if base in ("duplicates", "recovery_find", "types"):
        result |= {"scratch_write", "owned_cleanup"}
    if base in ("batch_plan", "staging_allocate", "collection_allocate") or (
        base in ("allocate", "plan_review", "duplicates", "freeze_allocation")
        and (arguments.get("bundle") or arguments.get("collection"))
    ):
        result |= {"metadata_read", "host_read_effects"}
    if (
        base
        in ("staging_allocate", "collection_allocate", "storage_inspect", "source_media_update")
        or (base == "freeze_allocation" and arguments.get("collection"))
        or (
            action.startswith("preflight_")
            and base not in (*operations.PLAN_CHANGES, *operations.SETTINGS_WRITES)
        )
    ):
        result.add("native_observation")
    if action in ("preflight_scan", "preflight_bind", "preflight_import_efu"):
        result -= {"scratch_write", "owned_cleanup"}
        result |= {"control_read", "metadata_read", "host_read_effects"}
    if base == "bind":
        result |= {"metadata_read", "host_read_effects"}
    if base == "scan" and action != "preflight_scan":
        if arguments.get("hash_files"):
            result.add("content_read")
        if arguments.get("backend") != "filesystem":
            result.add("subprocess")
    if (base == "import_efu" and action == base) or base in (
        "handoff_bind",
        "handoff_inspect",
        "archive_open",
        "archive_verify",
    ):
        result.add("content_read")
    if base == "sealed_copy_manifest":
        result |= {"metadata_read", "content_read", "host_read_effects"}
    if base in ("handoff_inspect", "archive_open", "archive_verify"):
        result |= {"metadata_read", "host_read_effects"}
    if base in (
        "build",
        "staging_build",
        "copy",
        "batch_copy",
        "verify",
        "restore",
        "collection_restore",
        "replica_verify",
        "calibrate",
        "register_artifacts",
        "catalogue_adopt",
    ):
        result.add("subprocess")  # conditional codec/parity work, not every invocation
    if base == "import":
        if "project" in arguments:
            result -= {"host_read_effects", "content_read", "metadata_read", "scratch_write"}
            result.add("control_read")
        result.add("output_write")
    if base == "build_resume":
        result -= {
            "content_read",
            "control_write",
            "scratch_write",
            "output_write",
            "owned_cleanup",
        }
    if base == "snapshot_remove":
        result.add("deletion")
    if base == "staging_retire" and arguments.get("action", "retire") == "reclaim":
        result.add("deletion")
    if base == "history_compact":
        result |= {"control_write", "output_write", "content_read", "owned_cleanup", "deletion"}
    if base == "history_inspect":
        result |= {"content_read", "metadata_read", "host_read_effects"}
    if base in ("transport_write", "transport_read"):
        result |= {"control_write", "output_write", "scratch_write", "owned_cleanup"}
    if base == "tape_write":
        result |= {"content_read", "control_write", "tape_write", "tape_motion"}
    if base == "tape_capture":
        result |= {"content_read", "control_write", "output_write", "tape_motion"}
    if base == "replica_finalize":
        result |= {"control_write", "output_write", "metadata_write"}
    if action == "preflight_sample":
        result = {"control_read"}
    if action == "sample":
        result |= {"control_write", "content_read", "subprocess"}
    if base in operations.JOB_CONTROLS:
        result.add("control_write")
    if base == "replica_detached":
        result |= {"native_observation", "host_read_effects"}
    if action.startswith("preflight_"):
        result -= {
            "output_write",
            "metadata_write",
            "deletion",
            "tape_write",
            "tape_motion",
            "control_write",
        }
        # Explicit live reviews can verify input bytes/use approved scratch,
        # inspect native capabilities and query tape without target mutation.
    return [
        {
            "code": code,
            "label": EFFECTS[code][0],
            "detail": EFFECTS[code][1],
            "condition": "When the selected codec, preservation, parity or optional backend requires it"
            if code == "subprocess" and GROUP[base] not in ("snapshot", "device", "tools")
            else None,
        }
        for code in EFFECTS
        if code in result
    ]


def _roles(action, arguments, workspace):
    base = _base(action)
    result = []

    def add(role, path=None, reference=None, access="read"):
        require(
            (path is None or isinstance(path, str))
            and (reference is None or isinstance(reference, str)),
            "ARGUMENTS",
            "Storage paths and references must be strings",
        )
        result.append(
            {
                "id": "resource-" + str(len(result) + 1),
                "role": role,
                "path": path,
                "reference": reference,
                "access": access,
                "scope": "Selected path only; live identity and storage relationships are unobserved in passive details",
            }
        )

    if workspace:
        add("workspace", workspace, access="control")
    if any(effect["code"] == "scratch_write" for effect in _effects(action, arguments)):
        add("scratch", workspace, access="temporary-write-after-workspace-approval")
    for field in ("root", "source", "input", "bundle", "image", "from_archive"):
        if field == "from_archive" and isinstance(arguments.get(field), list):
            for path in arguments[field]:
                add("archive_source", path)
        elif arguments.get(field):
            add(
                "source" if field in ("root", "source", "input") else "archive_source",
                arguments[field],
            )
    for path in arguments.get("bundles", ()) or ():
        add("archive_source", path)
    if base == "transport_write":
        for item in arguments.get("media", ()) or ():
            if item.get("path"):
                add(
                    "destination",
                    item["path"],
                    reference=item.get("volume_id") or item.get("id"),
                    access="write-after-current-approval",
                )
    if base == "handoff_bind" and isinstance(arguments.get("bindings"), dict):
        for group in ("sources", "protection"):
            for item in arguments["bindings"].get(group, []):
                if isinstance(item, dict) and item.get("root"):
                    add("protected_source" if group == "protection" else "source", item["root"])
    if base == "source_media_update":
        for path in arguments.get("roots", ()) or ():
            add("protected_source", path, access="excluded-from-writes-after-reviewed-designation")
    if base == "batch_plan":
        for item in arguments.get("copies", ()) or ():
            if item.get("bundle") or item.get("catalogue_id"):
                add("archive_source", item.get("bundle"), reference=item.get("catalogue_id"))
            if item.get("destination"):
                add(
                    "destination",
                    reference=item["destination"],
                    access="resolve-during-current-review",
                )
    if base == "batch_copy" and arguments.get("manifest"):
        items = arguments["manifest"].get("items", [])
        require(isinstance(items, list), "ARGUMENTS", "Batch items must contain objects")
        for item in items:
            require(isinstance(item, dict), "ARGUMENTS", "Batch items must contain objects")
            intent, destination = item.get("intent", {}), item.get("destination", {})
            require(
                isinstance(intent, dict) and isinstance(destination, dict),
                "ARGUMENTS",
                "Batch source and destination bindings must be objects",
            )
            if intent.get("bundle") or intent.get("catalogue_id"):
                add("archive_source", intent.get("bundle"), reference=intent.get("catalogue_id"))
            if destination.get("id"):
                add(
                    "destination",
                    reference=destination["id"],
                    access="resolve-during-current-review",
                )
    if base == "collection_allocate" or (
        base == "freeze_allocation" and arguments.get("collection")
    ):
        for item in arguments.get("media", ()) or ():
            require(isinstance(item, dict), "ARGUMENTS", "Each medium must be an object")
            if item.get("destination_id"):
                add(
                    "destination",
                    reference=item["destination_id"],
                    access="resolve-during-current-review",
                )
    if base == "staging_pool_save":
        for item in arguments.get("members", ()) or ():
            require(isinstance(item, dict), "ARGUMENTS", "Staging members must contain objects")
            if item.get("destination_id"):
                add(
                    "staging",
                    reference=item["destination_id"],
                    access="resolve-during-current-review",
                )
    if arguments.get("output"):
        role = (
            "staging"
            if GROUP[base] == "build"
            else "restore"
            if GROUP[base] == "restore"
            else "export"
            if GROUP[base] in ("export", "history")
            else "snapshot"
            if base == "snapshot_create"
            else "destination"
        )
        add(role, arguments["output"], access="write-after-current-approval")
    if arguments.get("session"):
        add("recovery-state", arguments["session"], access="write-after-current-approval")
    if arguments.get("path"):
        add(
            "source" if base in ("storage_inspect", "history_inspect") else "destination",
            arguments["path"],
            access="read"
            if base in ("storage_inspect", "history_inspect")
            else "reviewed-operation",
        )
    if arguments.get("device"):
        add(
            "tape-write" if base == "tape_write" else "device",
            arguments["device"],
            access="write-after-current-approval"
            if base == "tape_write"
            else "read-and-disclosed-control",
        )
    for field, role in (
        ("destination", "destination"),
        ("pool_id", "staging"),
        ("plan_id", "source-observations"),
        ("replica_id", "replica"),
    ):
        if arguments.get(field):
            add(role, reference=arguments[field], access="resolve-during-current-review")
    return result


def _related_paths(roles):
    """Generate only equal or ancestor candidates, keeping original role positions."""
    paths = []
    for index, role in enumerate(roles):
        path = role.get("path")
        if path and os.path.isabs(path):
            path = os.path.normpath(path)
            drive, tail = os.path.splitdrive(os.path.normcase(path))
            key = (drive, *filter(None, tail.split(os.path.sep)))
            paths.append((key, index, path))
    parents = []
    for key, index, path in sorted(paths):
        while parents and key[: len(parents[-1][0])] != parents[-1][0]:
            parents.pop()
        for _, other, candidate in parents:
            if other < index:
                yield other, index, candidate, path
            else:
                yield index, other, path, candidate
        parents.append((key, index, path))


def _relationships(roles):
    """Keep the original pair order and lexical semantics without probing storage."""
    result = []
    remaining = resources.observed_window().queue
    for i, j, first, second in _related_paths(roles):
        try:
            common = os.path.commonpath((first, second))
        except ValueError:
            continue
        if first == second:
            relation = "same_path"
        elif common == first:
            relation = "contains"
        elif common == second:
            relation = "within"
        else:
            continue
        row = {
            "left": roles[i]["id"],
            "right": roles[j]["id"],
            "relation": relation,
            "basis": "lexical paths only; aliases, volumes and physical backing unobserved",
        }
        remaining -= len(canonical(row)) + 1
        require(
            remaining >= 0,
            "EXPLANATION_LIMIT",
            "Free memory to describe every overlapping storage role",
        )
        result.append((i, j, row))
    result.sort()
    return [row for _, _, row in result]


def _parameters(action, arguments, supplied, resolved):
    result = []
    base = _base(action)
    for key, value in sorted(arguments.items()):
        entries = (
            [("policy." + name, child) for name, child in sorted(value.items())]
            if key == "policy" and isinstance(value, dict)
            else [(key, value)]
        )
        for name, item in entries:
            setting = (
                ("defaults.plan." + name[7:])
                if name.startswith("policy.")
                else ("tools.everything." + {"es": "executable", "instance": "instance"}[name])
                if base in ("scan", "settings_check") and name in ("es", "instance")
                else "defaults."
                + (
                    "build"
                    if base in ("build", "staging_build", "staging_allocate")
                    else "restore"
                    if base in ("restore", "collection_restore")
                    else "scan"
                    if base == "settings_check"
                    else base
                )
                + "."
                + name
            )
            field = settings.BY_KEY.get(setting)
            if setting in resolved["origins"]:
                origin = {"job": "input", "workspace": "cached workspace", "default": "default"}[
                    resolved["origins"][setting]
                ]
                default, reason = copy.deepcopy(field.default), field.description
            else:
                origin = "input" if key in supplied else "version default"
                default = copy.deepcopy(DEFAULTS[base].get(key))
                reason = "Explicit selection is preserved in the frozen invocation; current validation and approval still apply."
            result.append(
                {
                    "name": name,
                    "value": item,
                    "display_value": json.dumps(item, ensure_ascii=True, sort_keys=True),
                    "default": default,
                    "origin": origin,
                    "reason": reason,
                    "changed": item != default,
                }
            )
    return result


SELECTION_ACTIONS = frozenset(
    "build staging_build staging_allocate copy verify compare_source restore collection_restore register_artifacts allocate collection_allocate freeze_allocation plan_review duplicates package_selection".split()
)


def _complete_selection_receipt(receipt, action, arguments):
    """Check immutable receipt structure without resolving any package rows."""
    from . import selections

    fields = {
        "format",
        "plan_id",
        "plan_fingerprint",
        "criteria",
        "matched_count",
        "package_count",
        "metadata_count",
        "source_count",
        "snapshot_count",
        "namespace_count",
        "package_digest",
        "selection_digest",
    }
    if not isinstance(receipt, dict) or set(receipt) != fields:
        return False
    if receipt["format"] != selections.FORMAT or len(canonical(receipt)) > selections.MAX_BYTES:
        return False
    if not isinstance(receipt["plan_id"], str) or not 0 < len(receipt["plan_id"]) <= 128:
        return False
    for key in ("plan_fingerprint", "package_digest", "selection_digest"):
        value = receipt[key]
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(char not in "0123456789abcdef" for char in value)
        ):
            return False
    counts = (
        "matched_count",
        "package_count",
        "metadata_count",
        "source_count",
        "snapshot_count",
        "namespace_count",
    )
    if any(type(receipt[key]) is not int or receipt[key] < 0 for key in counts):
        return False
    total = receipt["package_count"]
    if not (
        0 < receipt["matched_count"] <= total
        and receipt["metadata_count"] <= total
        and 0 < receipt["source_count"] <= receipt["snapshot_count"] <= total
        and 0 < receipt["namespace_count"] <= receipt["snapshot_count"]
    ):
        return False
    try:
        normalized = selections.criteria(receipt["criteria"])
    except Problem:
        return False
    if canonical(normalized) != canonical(receipt["criteria"]):
        return False
    expected_plan = arguments.get("expected_plan_id" if _base(action) == "copy" else "plan_id")
    if expected_plan is not None and expected_plan != receipt["plan_id"]:
        return False
    return (
        receipt["selection_digest"]
        == hashlib.sha256(
            canonical({key: item for key, item in receipt.items() if key != "selection_digest"})
        ).hexdigest()
    )


def _selection(action, arguments, draft):
    if _base(action) not in SELECTION_ACTIONS:
        return None
    receipt = arguments.get("selection")
    if receipt is not None:
        complete = (
            _complete_selection_receipt(receipt, action, arguments)
            and arguments.get("packages") is None
        )
        return {
            "kind": "RECEIPT" if complete else "INCOMPLETE_RECEIPT",
            "digest": receipt.get("selection_digest"),
            "plan_id": receipt.get("plan_id"),
            "count": receipt.get("package_count") if complete else None,
            "complete_input": complete,
            "live_verified": False,
        }
    if draft:
        return {"kind": "UNRESOLVED_DRAFT", "complete_input": False, "live_verified": False}
    if arguments.get("member_paths") is not None:
        names = recovery.MemberSelection(arguments["member_paths"]).paths
        return {
            "kind": "MEMBER_PATHS",
            "count": len(names),
            "digest": hashlib.sha256(canonical([arguments.get("packages"), names])).hexdigest(),
            "complete_input": arguments.get("packages") != [],
            "live_verified": False,
        }
    if "packages" in arguments and arguments["packages"] is not None:
        packages = arguments["packages"]
        if not packages:
            return {
                "kind": "EMPTY_LIST_MEANS_ALL_IN_SERVICE",
                "complete_input": False,
                "live_verified": False,
                "count": None,
            }
        return {
            "kind": "EXPLICIT_PACKAGES",
            "count": len(packages),
            "digest": hashlib.sha256(canonical(packages)).hexdigest(),
            "complete_input": True,
            "live_verified": False,
        }
    return {"kind": "ALL_IN_PLAN_OR_ARCHIVE", "complete_input": True, "live_verified": False}


def _input_blockers(action, arguments):
    base = _base(action)
    allow_empty = (
        {"roots"}
        if base == "source_media_update"
        else {"bundles"}
        if base == "collection_restore"
        else {"query"}
        if base == "recovery_find"
        else set()
    )
    blockers = [
        {
            "code": "MISSING_INPUT",
            "message": "Choose " + key.replace("_", " ") + " before execution.",
        }
        for key in REQUIRED[base]
        if key not in arguments
        or arguments[key] is None
        or (key not in allow_empty and arguments[key] in ("", []))
    ]
    if base == "import" and bool(arguments.get("input")) == bool(arguments.get("project")):
        blockers.append(
            {
                "code": "MISSING_INPUT",
                "message": "Choose either a saved project or the current temporary project.",
            }
        )
    # A fresh CLI process has no access to the desktop or shell's private connection.
    if (
        (base == "ram_current" and not arguments.get("recoveries"))
        or base == "ram_discard"
        or "recover_job" in arguments
        or arguments.get("retain") is True
        or "project" in arguments
    ):
        blockers.append(
            {
                "code": "RAM_SESSION",
                "message": "Keep this operation in the current desktop or interactive shell. A copied command starts a different RAM session.",
            }
        )
    if base == "archive_restore" and arguments.get("data_only") is not True:
        blockers.append(
            {
                "code": "METADATA_POLICY",
                "message": "Decide whether to accept data-only recovery before continuing.",
            }
        )
    if base == "scan" and not (arguments.get("root") or arguments.get("filesystem_snapshot_id")):
        blockers.append(
            {
                "code": "MISSING_INPUT",
                "message": "Choose a source directory or an owned filesystem snapshot.",
            }
        )
    if base == "collection_restore" and not (arguments.get("output") or arguments.get("session")):
        blockers.append(
            {
                "code": "MISSING_INPUT",
                "message": "Choose a new recovery output or an existing owned session.",
            }
        )
    if base == "batch_copy" and (
        (arguments.get("manifest") is None) == (arguments.get("batch_id") is None)
    ):
        blockers.append(
            {
                "code": "MISSING_INPUT",
                "message": "Choose exactly one batch manifest or recorded batch.",
            }
        )
    if arguments.get("packages") == []:
        blockers.append(
            {
                "code": "EMPTY_SELECTION",
                "message": "An empty package list means all eligible packages in the existing service contract. Choose explicit All scope or a nonempty selection before copying.",
            }
        )
    paths = [container[key] for container, key in _path_slots(action, arguments)]
    if any(value and not _fully_qualified_path(value) for value in paths):
        blockers.append(
            {
                "code": "PATH_UNRESOLVED",
                "message": "Expand home or drive-relative shorthand to an explicit absolute path; passive details do not query home-directory records.",
            }
        )
    if (
        base == "drive_health"
        and arguments.get("device")
        and arguments["device"] not in paths
        and not _fully_qualified_path(arguments["device"])
    ):
        blockers.append(
            {
                "code": "DEVICE_UNRESOLVED",
                "message": "The device spelling may be a tool-specific token or a relative filename. Use an explicit absolute device path before copying; passive details do not guess device mappings.",
            }
        )
    receipt = arguments.get("selection")
    if receipt is not None:
        valid = _complete_selection_receipt(receipt, action, arguments)
        if not valid or arguments.get("packages") is not None:
            blockers.append(
                {
                    "code": "SELECTION_INCOMPLETE",
                    "message": "Supply a complete unchanged selection receipt, without a second explicit package list. Live membership is checked only by the ordinary operation.",
                }
            )
    return blockers


def _unsafe_controls(value):
    # Shell text with invisible bidi/control characters must never look like an
    # ordinary runnable command. JSON displays those characters as visible escapes.
    return any(
        ord(char) < 32
        or 0x7F <= ord(char) < 0xA0
        or ord(char) in (0x061C, 0x200E, 0x200F, 0x2028, 0x2029)
        or 0x202A <= ord(char) <= 0x202E
        or 0x2066 <= ord(char) <= 0x2069
        for char in value
    )


def _contains_controls(value):
    if isinstance(value, str):
        return _unsafe_controls(value)
    if isinstance(value, dict):
        return any(
            _contains_controls(key) or _contains_controls(item) for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_controls(item) for item in value)
    return False


def render_posix(argv):
    require(
        isinstance(argv, list)
        and argv
        and all(isinstance(value, str) and "\0" not in value for value in argv),
        "COMMAND_ARGV",
        "Command arguments must be a nonempty string array",
    )
    require(
        not any(_unsafe_controls(value) for value in argv),
        "COMMAND_CONTROL",
        "Invisible control characters cannot be copied as shell text",
    )
    return " ".join(shlex.quote(value) for value in argv)


def render_powershell(argv, *, legacy=False):
    require(
        isinstance(argv, list)
        and argv
        and all(isinstance(value, str) and "\0" not in value for value in argv),
        "COMMAND_ARGV",
        "Command arguments must be a nonempty string array",
    )
    require(
        not any(_unsafe_controls(value) for value in argv),
        "COMMAND_CONTROL",
        "Invisible control characters cannot be copied as shell text",
    )
    # Legacy PowerShell's native binder drops empty arguments and reinterprets
    # double quotes. We only claim the explicitly safe subset there; our frozen
    # intent's base64 transport belongs to it. General argv uses PS >= 7.3.
    if legacy:
        require(
            all(
                value
                and '"' not in value
                and not (value.endswith("\\") and any(char.isspace() for char in value))
                for value in argv
            ),
            "COMMAND_SHELL",
            "This argv requires PowerShell 7.3 Standard argument passing",
        )
    text = "& " + " ".join("'" + value.replace("'", "''") + "'" for value in argv)
    if legacy:
        return text
    return (
        "& { if ($PSVersionTable.PSVersion -lt [version]'7.3') { throw 'PowerShell 7.3 or later is required for this command' }; $PSNativeCommandArgumentPassing = 'Standard'; "
        + text
        + " }"
    )


def _launcher():
    # __file__ and interpreter identity are already loaded values. Do not stat
    # or search PATH merely to display help. Installed and portable entry points
    # import these exact shared modules.
    if __package__ == "archivist" and os.path.basename(os.path.dirname(__file__)) != "source":
        return [sys.executable, "-m", "archivist"]
    return [
        sys.executable,
        os.path.join(os.path.dirname(os.path.dirname(__file__)), "archivist.py"),
    ]


def _intent(action, arguments, workspace, revision, protected_sources, source_policy):
    value = {
        "format": INTENT_FORMAT,
        "version": __version__,
        "host": sys.platform,
        "action": action,
        "workspace": workspace,
        "arguments": arguments,
        "settings_revision": revision,
        "protected_sources": protected_sources or [],
        "source_policy": {
            "revision": source_policy["revision"],
            "digest": hashlib.sha256(canonical(source_policy)).hexdigest(),
        }
        if source_policy is not None
        else None,
    }
    value["digest"] = hashlib.sha256(canonical(value)).hexdigest()
    return value


def parse_intent(text, *, encoded=False):
    """Validate a copied invocation before workspace review or any write.

    The digest detects accidental edits, not author identity or human consent.
    Nothing in this document is accepted as an approval, internal service hook,
    arbitrary Python expression or shell command.
    """
    budget = resources.observed_window().queue
    limit = 4 * ((budget + 2) // 3) if encoded else budget
    require(
        isinstance(text, str) and 0 < len(text) <= limit,
        "INTENT_LIMIT",
        "Frozen intent exceeds the input bound",
    )
    if encoded:
        try:
            text = base64.b64decode(text.encode("ascii"), altchars=b"-_", validate=True).decode(
                "utf-8"
            )
        except (ValueError, UnicodeError):
            raise_problem = "Frozen intent is not valid UTF-8 base64"
            require(False, "INTENT_FORMAT", raise_problem)
    require(
        len(text.encode("utf-8")) <= budget,
        "INTENT_LIMIT",
        "Frozen intent exceeds the decoded input bound",
    )

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "INTENT_FORMAT", "Duplicate JSON field in frozen intent")
            result[key] = value
        return result

    try:
        value = json.loads(text, object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        require(False, "INTENT_FORMAT", "Frozen intent is not a bounded JSON object")
    require(isinstance(value, dict), "INTENT_FORMAT", "Frozen intent must be an object")
    fields = {
        "format",
        "version",
        "host",
        "action",
        "workspace",
        "arguments",
        "settings_revision",
        "protected_sources",
        "source_policy",
        "digest",
    }
    require(set(value) == fields, "INTENT_FORMAT", "Frozen intent has missing or unknown fields")
    _validate_json(value)
    require(value["format"] == INTENT_FORMAT, "INTENT_FORMAT", "Unsupported frozen intent format")
    require(
        value["version"] == __version__,
        "INTENT_VERSION",
        "Frozen intent belongs to another application version; describe it again",
    )
    require(
        value["host"] == sys.platform,
        "INTENT_HOST",
        "Frozen intent belongs to another host platform; reobserve and describe it on this host",
    )
    expected = hashlib.sha256(
        canonical({key: item for key, item in value.items() if key != "digest"})
    ).hexdigest()
    require(
        value["digest"] == expected,
        "INTENT_DIGEST",
        "Frozen intent changed; generate and review it again",
    )
    action = value["action"]
    require(
        isinstance(action, str)
        and action in registry_actions()
        and action
        not in ("job_submit", "job_lookup", "operation_explain", "export_intent", "handoff_bind"),
        "INTENT_ACTION",
        "This action cannot be invoked from copied intent",
    )
    _typed_arguments(action, value["arguments"])
    require(
        not _contains_controls(value["arguments"]),
        "INTENT_INCOMPLETE",
        "Frozen intent contains ambiguous control or direction characters",
    )
    require(
        not _input_blockers(action, value["arguments"]),
        "INTENT_INCOMPLETE",
        "Frozen intent is missing complete inputs or absolute host paths",
    )
    require(
        type(value["settings_revision"]) is int and value["settings_revision"] >= 0,
        "INTENT_FORMAT",
        "Invalid settings revision",
    )
    workspace = value["workspace"]
    require(
        isinstance(workspace, str)
        and _fully_qualified_path(workspace)
        and not _unsafe_controls(workspace),
        "INTENT_WORKSPACE",
        "Frozen intent requires an explicit absolute control workspace",
    )
    protected = value["protected_sources"]
    require(
        isinstance(protected, list)
        and all(
            isinstance(path, str)
            and path
            and _fully_qualified_path(path)
            and not _unsafe_controls(path)
            for path in protected
        ),
        "INTENT_PROTECTION",
        "Invalid protected source assignment",
    )
    policy = value["source_policy"]
    require(
        policy is None
        or (
            isinstance(policy, dict)
            and set(policy) == {"revision", "digest"}
            and type(policy["revision"]) is int
            and policy["revision"] >= 0
            and isinstance(policy["digest"], str)
            and len(policy["digest"]) == 64
        ),
        "INTENT_PROTECTION",
        "Invalid source policy binding",
    )
    # Re-resolving a fully frozen configurable operation against even the
    # built-in defaults must add/change nothing. Otherwise later saved defaults
    # could alter a copied command before its fresh review.
    if action in settings.CONFIGURABLE_ACTIONS:
        resolved = settings.resolve_document(default_settings(), action, value["arguments"])[
            "arguments"
        ]
        require(
            resolved == value["arguments"],
            "INTENT_INCOMPLETE",
            "Frozen intent omits effective configurable values",
        )
    if _base(action) == "settings_check":
        resolved = settings.resolve_document(default_settings(), "scan", value["arguments"])[
            "arguments"
        ]
        require(
            all(
                key in value["arguments"] and value["arguments"][key] == resolved[key]
                for key in ("es", "instance", "timeout")
            ),
            "INTENT_INCOMPLETE",
            "Frozen readiness intent omits effective backend options",
        )
    return value


def parse_arguments(text):
    """Read bounded, unambiguous JSON inputs for the passive CLI adapter."""
    require(
        isinstance(text, str) and len(text.encode("utf-8")) <= resources.observed_window().queue,
        "EXPLANATION_LIMIT",
        "Explanation inputs exceed the byte bound",
    )

    def unique(items):
        value = {}
        for key, item in items:
            require(key not in value, "ARGUMENTS", "Duplicate JSON key in operation input")
            value[key] = item
        return value

    try:
        value = json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        require(False, "ARGUMENTS", "Explanation inputs must be bounded JSON")
    require(isinstance(value, dict), "ARGUMENTS", "Explanation inputs must be an object")
    _validate_json(value, secrets=True)
    return value


def _command(intent, blockers):
    payload = json.dumps(intent, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    file_error = None
    if not blockers:
        try:
            parse_intent(payload)
        except Problem as exc:
            file_error = str(exc)
    if len(payload) + 1 > resources.observed_window().queue:
        file_error = "Free memory before exporting the complete operation file."
    alternatives = {}
    for shell in ("posix", "powershell"):
        argv, text, reason = None, "", None
        # No supported shell transport can be shorter than its ASCII payload.
        # Keep the complete structured intent for the separate file workflow.
        if len(payload) <= MAX_COMMAND_CHARS:
            if shell == "posix":
                argv = _launcher() + ["invoke", "--intent-json", payload]
            else:
                encoded = base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii")
                argv = _launcher() + ["invoke", "--intent-base64", encoded]
            try:
                text = (
                    render_posix(argv) if shell == "posix" else render_powershell(argv, legacy=True)
                )
            except Exception as exc:
                reason = getattr(
                    exc, "message", "Arguments cannot be represented safely in this shell"
                )
        if argv is None or len(text) > MAX_COMMAND_CHARS:
            argv, text = None, ""
            reason = "This selection is too large for a shell command. Review a complete operation file instead."
        if blockers:
            reason = "Resolve the displayed missing or incomplete inputs before copying a runnable invocation."
        elif file_error:
            reason = file_error
        alternatives[shell] = {
            "argv": argv,
            "text": text,
            "copyable": reason is None,
            "reason": reason,
            "shell": "POSIX sh"
            if shell == "posix"
            else "Windows PowerShell 5.1 / PowerShell 7 (base64 intent transport)",
        }
    chosen = alternatives["powershell" if os.name == "nt" else "posix"]
    return {
        **chosen,
        "contains_local_paths": True,
        "alternatives": alternatives,
        "decoded_intent": intent,
        "file_exportable": not blockers and file_error is None,
        "explanation": "This supported Archivist invoke command carries the complete version-bound effective inputs. It requests fresh workspace and operation approval when run; the encoded Windows form prevents native shell argument corruption.",
    }


def _redacted(explanation):
    aliases = {}

    def hide(value):
        if isinstance(value, str):
            if value in LITERAL_VALUES or value == "":
                return value
            if value not in aliases:
                aliases[value] = "[value-" + str(len(aliases) + 1) + "]"
            return aliases[value]
        if isinstance(value, list):
            return [hide(item) for item in value]
        if isinstance(value, dict):
            # Dynamic/user-supplied keys can themselves contain paths, tokens or
            # filenames. A pair list preserves equality without leaking keys.
            return [{"key": hide(key), "value": hide(item)} for key, item in sorted(value.items())]
        return value

    roles = [
        {**role, "path": hide(role["path"]), "reference": hide(role["reference"])}
        for role in explanation["roles"]
    ]
    return {
        "format": FORMAT,
        "version": __version__,
        "action": explanation["action"],
        "title": explanation["title"],
        "status": explanation["status"],
        "digest": explanation["digest"],
        "mode": "redacted-review",
        "executable": False,
        "effects": explanation["effects"],
        "procedure": explanation["procedure"],
        "roles": roles,
        "relationships": explanation["relationships"],
        "parameters": [
            {
                "name": row["name"],
                "value": hide(row["value"]),
                "default": hide(row["default"]),
                "origin": row["origin"],
                "reason": row["reason"],
                "changed": row["changed"],
            }
            for row in explanation["parameters"]
        ],
        "warnings": explanation["warnings"],
        "blockers": explanation["blockers"],
        "authority": explanation["authority"],
        "interruption": explanation["interruption"],
        "outcome": explanation["outcome"],
        "privacy": {
            "redacted": True,
            "bounded": True,
            "command_omitted": True,
            "equal_values_keep_same_alias": True,
            "storage_relationships": "Only explicit lexical path equality and containment are known; aliases and volume/backing relationships were not observed.",
        },
    }


def describe(
    action,
    arguments=None,
    *,
    workspace=None,
    settings_document=None,
    previous_digest=None,
    draft=None,
    cwd=None,
    protected_sources=None,
    source_policy=None,
):
    require(
        isinstance(action, str) and action in registry_actions() | frozenset(LIFECYCLES),
        "ACTION",
        "Unknown operation explanation",
        action=action,
    )
    require(
        previous_digest is None
        or (
            isinstance(previous_digest, str)
            and len(previous_digest) == 64
            and all(char in "0123456789abcdef" for char in previous_digest)
        ),
        "EXPLANATION_DIGEST",
        "Previous explanation digest must be a SHA-256 identifier",
    )
    current_directory = cwd or os.getcwd()
    if workspace is not None:
        require(
            isinstance(workspace, str) and "\0" not in workspace,
            "ARGUMENTS",
            "Choose a bounded workspace path",
        )
        workspace = _absolute_path(workspace, current_directory)
    if protected_sources is not None:
        require(
            isinstance(protected_sources, list),
            "ARGUMENTS",
            "Protected sources must be an explicit list",
        )
        _validate_json(protected_sources)
        protected_sources = [_absolute_path(path, current_directory) for path in protected_sources]
    if action in LIFECYCLES:
        return describe_lifecycle(
            action,
            arguments,
            workspace=workspace,
            protected_sources=protected_sources,
            previous_digest=previous_digest,
            cwd=current_directory,
        )
    supplied = copy.deepcopy(arguments if arguments is not None else {})
    _typed_arguments(action, supplied)
    supplied.pop("approval", None)  # Never expose even an ordinary review digest.
    # Secret-bearing lookup/submission may be described, but cannot carry its
    # secret into copy output or a reusable invocation.
    withheld = {key for key in supplied if key in SECRET_FIELDS}
    for key in withheld:
        supplied.pop(key)
    _validate_json(supplied)
    require(
        draft is None or isinstance(draft, dict), "ARGUMENTS", "Draft context must be an object"
    )
    _validate_json(draft or {})
    require(
        set(draft or {}) <= {"selection_scope", "source_snapshot_ids"},
        "ARGUMENTS",
        "Unknown draft context",
    )
    base = _base(action)
    document = settings_document if settings_document is not None else default_settings()
    effective = copy.deepcopy(DEFAULTS[base])
    effective.update(supplied)
    resolved = settings.resolve_document(document, action, effective)
    if base == "settings_check":
        scan_options = settings.resolve_document(document, "scan", effective)
        for key in ("es", "instance", "timeout"):
            resolved["arguments"][key] = scan_options["arguments"][key]
        resolved["origins"] = scan_options["origins"]
    frozen = _freeze_paths(action, resolved["arguments"], current_directory)
    _validate_json(frozen)
    blockers = _input_blockers(action, frozen)
    if draft:
        blockers.append(
            {
                "code": "SELECTION_UNRESOLVED",
                "message": "This form selection has not been resolved to a complete package list or frozen receipt. Details do not create one.",
            }
        )
    if not workspace:
        blockers.append(
            {
                "code": "WORKSPACE_UNASSIGNED",
                "message": "Choose the control workspace before copying an executable operation.",
            }
        )
    if settings_document is None and action in settings.CONFIGURABLE_ACTIONS:
        blockers.append(
            {
                "code": "SETTINGS_UNOBSERVED",
                "message": "Only built-in defaults are available; workspace settings have not been observed in this session.",
            }
        )
    if withheld or base in (
        "job_submit",
        "job_lookup",
        "operation_explain",
        "export_intent",
        "handoff_bind",
    ):
        blockers.append(
            {
                "code": "NO_COPY_AUTHORITY",
                "message": "This control operation requires a fresh direct request; its secret or nested authority is not copied.",
            }
        )
    if (
        _contains_controls(frozen)
        or _contains_controls(workspace)
        or _contains_controls(protected_sources)
    ):
        blockers.append(
            {
                "code": "INPUT_CONTROLS",
                "message": "An input contains a control or bidirectional character. Inspect its visible escaped value and use an explicit supported input path; runnable shell copy is disabled.",
            }
        )
    if (workspace and not _fully_qualified_path(workspace)) or any(
        not isinstance(path, str) or not path or not _fully_qualified_path(path)
        for path in protected_sources or ()
    ):
        blockers.append(
            {
                "code": "PATH_UNRESOLVED",
                "message": "Workspace and protected-source assignments need explicit absolute paths before copying.",
            }
        )
    effects = _effects(action, frozen)
    warnings = []
    if any(row["code"] == "deletion" for row in effects):
        warnings.append(
            {
                "code": "DELETION_REVIEW",
                "message": "This explicitly reviewed lifecycle operation can delete owned data; inspect the exact scope before approval.",
            }
        )
    if any(row["code"] in ("device_control", "tape_motion", "tape_write") for row in effects):
        warnings.append(
            {
                "code": "DEVICE_EFFECTS",
                "message": "Device access can change counters or tape position. Experimental native support is Linux-only; physical hardware remains separately qualified.",
            }
        )
    if (
        base == "archive_restore"
        or frozen.get("discard_xattrs")
        or frozen.get("native_metadata") == "discard"
    ):
        warnings.append(
            {
                "code": "METADATA_LOSS",
                "message": "The selected recovery policy deliberately discards named native metadata.",
            }
        )
    if base in ("snapshot_create", "snapshot_remove"):
        warnings.append(
            {
                "code": "SOURCE_VOLUME_METADATA",
                "message": "Snapshot creation/removal changes its containing filesystem; strict protected-source-media policy must refuse this on protected storage.",
            }
        )
    selection = _selection(action, frozen, draft)
    if source_policy is not None:
        protected_sources = [item["root"] for item in source_policy["assignments"]]
    intent = _intent(
        action, frozen, workspace, resolved["settings_revision"], protected_sources, source_policy
    )
    digest = hashlib.sha256(canonical({"intent": intent, "draft": draft or {}})).hexdigest()
    title = ("Review " if action.startswith("preflight_") else "") + base.replace(
        "_", " "
    ).capitalize()
    preparation = operations.approval_action(action)
    procedure = [
        {"id": "step-" + str(index + 1), "title": title_, "detail": detail, "condition": None}
        for index, (title_, detail) in enumerate(PROCEDURES[GROUP[base]])
    ]
    if action in operations.DIRECT:
        procedure = [
            dict(
                id="direct",
                title=title,
                detail=operations.admission(action)["detail"],
                condition=None,
            )
        ]
    if base == "ram_current":
        listing = arguments.get("recoveries")
        procedure = [
            dict(
                id="ram-status",
                title="List local recovery records" if listing else "Inspect this RAM session",
                detail="Read completed jobs without opening saved projects or source files."
                if listing
                else "Show the current proposal without reading the original drive.",
                condition=None,
            )
        ]
    if base == "ram_plan" and "recover_job" in arguments:
        title = "Recover RAM project"
        procedure = [
            dict(
                id="ram-save",
                title="Verify the selected save",
                condition=None,
                detail="Read the original compressed project and check both digests against local history. Loading needs RAM for the image and the database.",
            ),
            dict(
                id="ram-replay",
                title="Reproduce later proposals offline",
                condition=None,
                detail="Compare every plan fingerprint before opening the session. Original files stay offline. Save a new copy to include the recovered changes.",
            ),
        ]
    if base == "compare_source":
        procedure = [
            {
                "id": "stage",
                "title": "Check recorded staging evidence",
                "detail": "Check the current generation, seals, selected manifests and source bindings. Review the extra planned reads per source.",
                "condition": None,
            },
            {
                "id": "compare",
                "title": "Read current originals",
                "detail": "Compare current file contents with staged SHA-256 and save coverage in the workspace. No archive payload verification, metadata check or search for additions.",
                "condition": None,
            },
        ]
    if base in ("archive_verify", "archive_restore"):
        procedure = [
            {
                "id": "read-archive",
                "title": "Read ordinary archive",
                "detail": "Check the full listing and hash selected files. Compressed TAR checks decode the full stream. Restoration reads it again after checking the listing.",
                "condition": None,
            },
            {
                "id": "archive-result",
                "title": "Read back a new data-only folder"
                if base == "archive_restore"
                else "Check observed SHA-256",
                "detail": "Confirm metadata loss and destination. Decode the reviewed bytes into a new partial tree and verify the written files before publication."
                if base == "archive_restore"
                else "A supplied reference must match. Otherwise report readability only.",
                "condition": None,
            },
        ]
    if action.startswith("preflight_"):
        procedure = [
            {
                "id": "live-review",
                "title": "Perform explicit live review",
                "detail": "Inspect the selected identities, capabilities, scope and required input evidence for the named operation. This may use approved control/scratch and does not grant target-write permission.",
                "condition": None,
            }
        ]
    command = _command(intent, blockers)
    roles = _roles(action, frozen, workspace)
    result = {
        "format": FORMAT,
        "version": __version__,
        "source": "Installed shared Application operation contract; no source checkout or executable was probed",
        "action": action,
        "title": title,
        "mode": "describe",
        "status": "STALE" if previous_digest and previous_digest != digest else "DRAFT",
        "digest": digest,
        "previous_digest": previous_digest,
        "scope": {
            "workspace": workspace,
            "settings_revision": resolved["settings_revision"],
            "settings_basis": "cached; may have changed in another process"
            if settings_document is not None
            else "built-in defaults only",
            "selection": selection,
            "live_observations": False,
        },
        "arguments": frozen,
        "parameters": _parameters(action, frozen, supplied, resolved),
        "roles": roles,
        "relationships": _relationships(roles),
        "effects": effects,
        "warnings": warnings,
        "blockers": blockers,
        "procedure": procedure,
        "command": command,
        "native_commands": [
            {
                "kind": "internal",
                "title": "Shared Python/SQLite/archive services",
                "argv": None,
                "condition": "The procedure runs through Application; no shell is used by the GUI.",
                "copyable": False,
            }
        ]
        + native_command_recipes.planned(action, frozen),
        "authority": {
            "workspace_required": True,
            "operation_review_required": preparation is not None,
            "admission": operations.admission(action),
            "preflight_action": preparation,
            "grants_authority": False,
            "default_media_access": "READ_ONLY",
            "copied_intent_requires_fresh_review": True,
        },
        "interruption": {
            "summary": "Cancellation is cooperative. Retain owned partial output and actual failure evidence; accepted stop requests do not prove the worker stopped.",
            "retry": "Explicit device reconciliation; no automatic replay"
            if operations.device_reconciliation_required(action)
            else "Resolve current state and obtain a fresh review for continuation; no permanent write grant is retained.",
        },
        "outcome": {
            "completion": "Only the actual operation result and required verification/publication evidence establish completion.",
            "limits": "This passive description executes no procedure and proves no current media availability, hardware reliability or physical write protection.",
        },
        "privacy": {
            "redacted": False,
            "bounded": True,
            "passive_io": "NONE",
            "command_contains_local_paths": True,
        },
    }
    redacted = _redacted(result)
    summary = (
        "# "
        + title
        + "\n\n"
        + FORMAT
        + " · "
        + __version__
        + " · "
        + result["status"]
        + "\n\nThis is a redacted explanation, not execution approval.\n\n## Effects\n\n"
        + "\n".join("- " + row["label"] + ": " + row["detail"] for row in effects)
        + "\n\n## Warnings\n\n"
        + (
            "\n".join("- " + row["code"] + ": " + row["message"] for row in warnings)
            or "No additional operation-specific warning is declared by this draft."
        )
        + "\n\n## Unresolved inputs and blockers\n\n"
        + (
            "\n".join("- " + row["code"] + ": " + row["message"] for row in blockers)
            or "No missing input was identified; this is still not a current media-readiness review."
        )
        + "\n\n## Procedure\n\n"
        + "\n".join(
            str(index + 1) + ". " + row["title"] + ": " + row["detail"]
            for index, row in enumerate(procedure)
        )
        + "\n\n## Selected values (redacted)\n\n"
        + "\n".join(
            "- "
            + row["name"]
            + " = "
            + json.dumps(row["value"], ensure_ascii=True)
            + " ("
            + row["origin"]
            + "). "
            + row["reason"]
            for row in redacted["parameters"]
        )
        + "\n\n"
        + result["outcome"]["limits"]
    )
    result["copy"] = {
        "command": command["text"] if command["copyable"] else None,
        "summary": summary,
        "structured": json.dumps(redacted, ensure_ascii=True, indent=2),
    }
    require(
        len(canonical(result)) <= resources.observed_window().queue,
        "EXPLANATION_LIMIT",
        "Complete explanation exceeds its bounded response; narrow the request without truncating its selection",
    )
    return result


def describe_lifecycle(
    action,
    arguments=None,
    *,
    workspace=None,
    protected_sources=None,
    previous_digest=None,
    cwd=None,
):
    title, detail = LIFECYCLES[action]
    supplied = copy.deepcopy(arguments if arguments is not None else {})
    require(isinstance(supplied, dict), "ARGUMENTS", "Lifecycle inputs must be an object")
    _validate_json(supplied)
    values, roles, parameters, effects, warnings = {}, [], [], [], []
    if action in ("workspace", "workspace_open"):
        require(
            set(supplied) <= {"path", "protected_sources"},
            "ARGUMENTS",
            "Unknown workspace lifecycle input",
        )
        chosen = supplied.get("path", workspace)
        require(
            chosen is None or isinstance(chosen, str),
            "ARGUMENTS",
            "Workspace choice must be a path string",
        )
        workspace = _absolute_path(chosen, cwd or os.getcwd())
        sources = supplied.get("protected_sources", protected_sources or [])
        require(
            isinstance(sources, list)
            and all(isinstance(path, str) and bool(path) for path in sources),
            "ARGUMENTS",
            "Protected source choices must be an explicit path list",
        )
        sources = [_absolute_path(path, cwd or os.getcwd()) for path in sources]
        values = {"path": workspace, "protected_sources": sources}
        for name, value in values.items():
            parameters.append(
                {
                    "name": name,
                    "value": value,
                    "display_value": json.dumps(value, ensure_ascii=True),
                    "default": None if name == "path" else [],
                    "origin": "input" if name in supplied else "current lifecycle context",
                    "reason": "Explicit lifecycle choice; its identity and suitability require the separate current workspace review.",
                    "changed": name in supplied,
                }
            )
        if workspace:
            roles.append(
                {
                    "id": "resource-1",
                    "role": "workspace",
                    "path": workspace,
                    "reference": None,
                    "access": "control-write-after-current-workspace-approval",
                    "scope": "Selected path only; no live identity was observed by these details.",
                }
            )
        for path in sources:
            roles.append(
                {
                    "id": "resource-" + str(len(roles) + 1),
                    "role": "protected_source",
                    "path": path,
                    "reference": None,
                    "access": "excluded-from-writes-after-reviewed-designation",
                    "scope": "Requested protection only. The separate current review must observe volume and backing relationships before designation.",
                }
            )
        effects = [
            {
                "code": code,
                "label": EFFECTS[code][0],
                "detail": EFFECTS[code][1],
                "condition": "During separate workspace review or approved initialization; never while opening these details",
            }
            for code in (
                "metadata_read",
                "native_observation",
                "control_read",
                "control_write",
                "scratch_write",
            )
        ]
        warnings.append(
            {
                "code": "WORKSPACE_REVIEW_REQUIRED",
                "message": "The selected workspace and source designations are draft inputs. Opening these details performs no identity checks, creates no workspace and changes no protection policy.",
            }
        )
        if _contains_controls(values):
            warnings.append(
                {
                    "code": "AMBIGUOUS_DISPLAY",
                    "message": "A selected path contains control or direction characters. Inspect the escaped values and correct the path before its current review.",
                }
            )
    value = {
        "format": FORMAT,
        "version": __version__,
        "action": action,
        "title": title,
        "mode": "describe",
        "status": "DRAFT",
        "scope": {"workspace": workspace, "live_observations": False},
        "arguments": values,
        "parameters": parameters,
        "roles": roles,
        "relationships": _relationships(roles),
        "effects": effects,
        "warnings": warnings,
        "blockers": [
            {
                "code": "LIFECYCLE_INTERFACE",
                "message": "Use this lifecycle interface's own explicit controls; no generic invocation is supplied.",
            }
        ],
        "procedure": [{"id": "lifecycle", "title": title, "detail": detail, "condition": None}],
        "command": {
            "argv": [],
            "text": "",
            "shell": None,
            "copyable": False,
            "reason": "Lifecycle-specific interface",
            "alternatives": {},
        },
        "native_commands": [],
        "authority": {"grants_authority": False},
        "interruption": {"summary": detail, "retry": "Use the named lifecycle's current review."},
        "outcome": {
            "completion": "Observed lifecycle result only.",
            "limits": "No execution or live readiness established.",
        },
        "privacy": {"redacted": True, "bounded": True, "passive_io": "NONE"},
    }
    value["digest"] = hashlib.sha256(
        canonical(
            {"action": action, "version": __version__, "workspace": workspace, "arguments": values}
        )
    ).hexdigest()
    if previous_digest is not None and previous_digest != value["digest"]:
        value["status"] = "STALE"
    redacted = _redacted(value)
    value["copy"] = {
        "command": None,
        "summary": title
        + "\n\n"
        + detail
        + "\n\n"
        + "\n".join(row["message"] for row in warnings)
        + "\n\nSelected values (redacted):\n"
        + "\n".join(
            row["name"] + " = " + json.dumps(row["value"], ensure_ascii=True)
            for row in redacted["parameters"]
        ),
        "structured": json.dumps(redacted, ensure_ascii=True, indent=2),
    }
    require(
        len(canonical(value)) <= resources.observed_window().queue,
        "EXPLANATION_LIMIT",
        "Lifecycle explanation exceeds its bounded response",
    )
    return value
