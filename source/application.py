"""One application boundary used by CLI and HTTP. No presentation code lives here."""

from __future__ import annotations
import json
import copy
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from . import membership
from . import __commit__, __version__
from . import (
    acquisition,
    allocation_freeze,
    analytics,
    artifact_locations,
    archive_catalogues,
    artifacts,
    build_service,
    batches,
    build_rebind,
    catalogue,
    compression,
    collection_restore,
    destination_repair,
    destinations,
    quantities,
    diagnostics,
    evidence,
    health,
    foreign_archive,
    forecast,
    handoff,
    history_maintenance,
    inventory,
    intent_files,
    ltfs_lifecycle,
    ltfs_publication,
    media_profiles,
    tape_transport,
    native_transport,
    linux_tape,
    transport_reader,
    observation_diff,
    source_compare,
    operations,
    ordinary,
    operation_explanation,
    planning,
    preservation,
    recovery,
    replicas,
    retention,
    review as reviews,
    sampling,
    sealed_copy,
    selections,
    resources,
    settings as configuration,
    snapshots,
    source_media,
    execution_evidence,
    native_command_recipes,
    staging,
    storage_capabilities,
    survey,
    trial,
    workflow_review,
    volumes,
    write_access,
    write_policy,
    workspace_access,
)
from .compat import platform_description, require_runtime, runtime_capabilities
from .progress import Progress
from . import jobs
from .store import Store, default_workspace
from .util import (
    Problem,
    canonical,
    digest,
    disjoint,
    locked,
    no_links,
    require,
    root_identity,
)

READ_ACTIONS = jobs.READ_ACTIONS | frozenset(
    (
        "status",
        "operations",
        "operation_explain",
        "source_media",
        "preflight_source_media_update",
        "sources",
        *(operations.approval_action(name) for name in operations.SOURCE_WRITES),
        *(operations.approval_action(name) for name in operations.SETTINGS_WRITES),
        "forecast",
        *(operations.approval_action(name) for name in operations.PLAN_CHANGES),
        "scans",
        "survey",
        "ram_plan",
        "ram_current",
        "scan_diff",
        "browse",
        "types",
        "issues",
        "plans",
        "archive_overview",
        "packages",
        "package_selection",
        "package",
        "plan_diff",
        "members",
        "destinations",
        "volumes",
        "volume_history",
        "artifact_locations",
        "catalogues",
        "catalogue",
        "catalogue_packages",
        "catalogue_members",
        "batch_plan",
        "preflight_batch_copy",
        "batches",
        "batch",
        "batch_history",
        "collection_allocate",
        "staging_pools",
        "staging_reservations",
        "staging_allocate",
        "preflight_staging_build",
        "preflight_staging_retire",
        "builds",
        "replicas",
        "replica_history",
        "plan_review",
        "estimates",
        "duplicates",
        "filesystem_snapshots",
        "preflight_snapshot_create",
        "preflight_snapshot_remove",
        "preflight_sample",
        "preflight_replica_verify",
        "preflight_compare_source",
        "preflight_replica_finalize",
        "recovery_find",
        "history",
        "history_review",
        "history_inspect",
        "preflight_history_compact",
        "doctor",
        "diagnostics_report",
        "preflight_build",
        "preflight_copy",
        "preflight_destination_repair",
        "preflight_destination",
        "preflight_export",
        "preflight_export_inventory",
        "preflight_export_review",
        "preflight_export_intent",
        "preflight_handoff_export",
        "preflight_sealed_copy_manifest",
        "preflight_handoff_bind",
        "archive_open",
        "archive_verify",
        "handoff_inspect",
        "preflight_export_diagnostics",
        "preflight_import",
        "preflight_restore",
        "preflight_archive_restore",
        "preflight_collection_restore",
        "allocate",
        "preferences",
        "settings",
        "settings_schema",
        "settings_resolve",
        "settings_check",
        "storage_inspect",
        "media_profiles",
        "media_compatibility",
        "preflight_transport_write",
        "transport_inspect",
        "preflight_transport_read",
        "tape_inspect",
        "preflight_tape_write",
        "preflight_tape_capture",
        "build_resume",
        "preflight_rebind_build",
        "preflight_rebase_rebind",
    )
)
WRITE_ACTIONS = operations.WRITE_ACTIONS
HEAVY_READ_ACTIONS = frozenset(
    (
        "archive_open",
        "archive_verify",
        "handoff_inspect",
        "preflight_handoff_bind",
        "preflight_compare_source",
        "preflight_handoff_export",
        "history_review",
        "history_inspect",
        "preflight_history_compact",
        "batch_plan",
        "preflight_batch_copy",
        "package_selection",
        "survey",
        "ram_plan",
        "scan_diff",
        "staging_allocate",
        "preflight_staging_build",
        "preflight_staging_retire",
        "collection_allocate",
        "plan_review",
        "estimates",
        "duplicates",
        "recovery_find",
        "allocate",
        "preflight_transport_write",
        "transport_inspect",
        "preflight_transport_read",
        "tape_inspect",
        "preflight_tape_write",
        "preflight_tape_capture",
    )
)


def decoded_record(row, keys):
    if row:
        for key in keys:
            if isinstance(row.get(key), str):
                row[key] = json.loads(row[key])
    return row


def diagnose_runtime(workspace=None):
    """Read-only environment diagnostics, usable before creating a workspace."""
    runtime = runtime_capabilities()
    modules = compression.optional_modules()
    lzma_available = modules["lzma"]
    version = None
    exe = shutil.which("zstd")
    if exe:
        try:
            version = execution_evidence.run(
                native_command_recipes.version(exe), capture_output=True, text=True, timeout=5
            ).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    es = shutil.which("es.exe") if os.name == "nt" else None
    snapshot_support = snapshots.capabilities()
    health_tools = health.capabilities()
    par2 = shutil.which("par2")
    xattrs = os.name == "posix" and all(
        hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr")
    )
    checks = [
        {
            "id": "python",
            "label": "Python",
            "state": "ready" if runtime["python_supported"] else "unsupported",
            "detail": runtime["python_version"],
            "action": "Python 3.8 or newer is required; use a maintained interpreter where available.",
        },
        {
            "id": "sqlite",
            "label": "Evidence database",
            "state": "ready" if runtime["compatible"] else "unsupported",
            "detail": runtime["sqlite_version"],
            "action": "SQLite 3.31+ with working UPSERT, backup and verified safety pragmas is required. "
            + (
                runtime["error"]["message"]
                if runtime["error"]
                else "Use export to transfer a checked workspace."
            ),
        },
        {
            "id": "zstd",
            "label": "Zstandard (optional)",
            "state": "ready" if version else ("unverified" if exe else "missing"),
            "detail": version or exe or "Not on PATH",
            "action": "Install zstd for .tar.zst; uncompressed TAR and gzip are available without it.",
        },
        {
            "id": "everything",
            "label": "Everything acquisition",
            "state": ("unverified" if es else "missing") if os.name == "nt" else "not_applicable",
            "detail": es
            or (
                "es.exe was not found on PATH"
                if os.name == "nt"
                else "Windows-only optional acquisition adapter"
            ),
            "action": "On Windows run Everything 1.5 and configure es.exe. Presence does not prove live IPC; a scan checks it. Choose filesystem scanning explicitly if desired.",
        },
        {
            "id": "ltfs",
            "label": "Mounted LTFS",
            "state": "unverified",
            "detail": "Experimental Linux adapter; no physical hardware qualification in this release",
            "action": "Use the documented mount, flush, reload and readback procedure before relying on a cartridge.",
        },
        {
            "id": "par2",
            "label": "PAR2 repair sidecars (optional)",
            "state": "unverified" if par2 else "missing",
            "detail": par2 or "par2 is not on PATH",
            "action": "Install par2cmdline to create repair sidecars. Archive verification and restore work without it; repair is explicit.",
        },
        {
            "id": "snapshots",
            "label": "Btrfs snapshots (optional)",
            "state": "unverified"
            if snapshot_support["platform_supported"]
            and snapshot_support["safe_cleanup"]["available"]
            and all(snapshot_support["tools"].values())
            else "unavailable",
            "detail": snapshot_support["safe_cleanup"].get("reason") or snapshot_support["scope"],
            "action": "The first adapter requires Linux x86-64 with kernel 5.7+, btrfs and findmnt, a native subvolume, and suitable permissions. Each operation checks the actual filesystem and ownership.",
        },
        {
            "id": "xattrs",
            "label": "User extended attributes (optional)",
            "state": "unverified" if xattrs else "unavailable",
            "detail": "POSIX xattr APIs present; filesystem support checked during use"
            if xattrs
            else "Required xattr APIs unavailable",
            "action": "Choose posix-user-xattrs-v1 explicitly. Unsupported metadata is reported; no silent downgrade occurs.",
        },
        {
            "id": "health",
            "label": "Drive health observation (optional)",
            "state": "ready"
            if any(item["status"] == "AVAILABLE" for item in health_tools.values())
            else "unavailable",
            "detail": "; ".join(
                name + ": " + item["status"] for name, item in health_tools.items()
            ),
            "action": "Name a device explicitly to query smartctl 7.3+ or sg_logs. Diagnostics never probe devices or clear TapeAlert flags.",
        },
    ]
    selected_workspace = None
    workspace_error = None
    try:
        selected_workspace = str(Path(workspace or default_workspace()).expanduser().absolute())
    except Exception as exc:
        # Diagnostics must remain available when remembered configuration cannot
        # resolve. This block performs no workspace creation or state repair.
        workspace_error = (
            exc.record()
            if isinstance(exc, Problem)
            else {"code": type(exc).__name__, "message": str(exc)}
        )
        candidate = (
            workspace_error.get("detail", {}).get("path")
            if workspace_error["code"] == "WORKSPACE_OFFLINE"
            else None
        )
        if isinstance(candidate, str):
            selected_workspace = candidate
        checks.append(
            {
                "id": "workspace",
                "label": "Workspace selection",
                "state": "unavailable",
                "detail": workspace_error["message"],
                "action": "Reconnect the remembered workspace or use --workspace PATH to select another location.",
            }
        )
    return {
        "version": __version__,
        "source_commit": __commit__,
        "python": sys.version,
        "platform": platform_description(),
        "sqlite": sqlite3.sqlite_version,
        "workspace": selected_workspace,
        "workspace_error": workspace_error,
        "runtime": runtime,
        "resources": resources.report(),
        "zstd": {"path": exe, "version": version},
        "everything_cli": es,
        "optional_tools": {"par2": par2, "health": health_tools},
        "checks": checks,
        "capabilities": {
            "pax_tar": True,
            "seven_zip": {
                "copy": True,
                "lzma2": lzma_available,
                "solid": False,
                "encoded_headers": lzma_available,
                "encoded_header_scope": "Ordinary input only, one local LZMA1 stream",
                "writes_encoded_headers": False,
                "max_header_bytes": recovery.MAX_SEVEN_HEADER,
                "max_files": recovery.payload_member_limit("7z-copy"),
            },
            "gzip": True,
            "xz": lzma_available,
            "bzip2": modules["bz2"],
            "zstd": bool(version),
            "disk": True,
            "ltfs_linux": "experimental, mounted only",
            "ltfs_publication": ltfs_publication.capabilities(),
            "filesystem_snapshots": snapshot_support,
            "preservation_profiles": list(preservation.PROFILES),
            "user_xattrs_api": xattrs,
            "par2": bool(par2),
            "raw_tape": linux_tape.abi_supported(),
            "raw_tape_state": "experimental; explicit observed attachment and per-operation enablement required",
            "native_tape": linux_tape.capabilities(),
            "optical_burning": False,
            "full_filesystem_image": False,
        },
        "running_as_root": bool(hasattr(os, "geteuid") and os.geteuid() == 0),
    }


class Application:
    review_workspace = staticmethod(workspace_access.review_workspace)

    def __init__(
        self,
        workspace=None,
        *,
        workspace_approval=None,
        protected_sources=None,
        allow_migration=True,
    ):
        require_runtime()
        sys.dont_write_bytecode = True
        self.trials = trial.Session()
        self.workspace = no_links(Path(workspace or default_workspace()), missing_ok=True)
        storage_capabilities.require_role(self.workspace, "workspace")
        workspace_access.approve(
            self.workspace, workspace_approval, protected_sources=protected_sources
        )
        # A new whole-media designation must be durable before any database
        # or lock creation. If policy publication is interrupted, its required
        # marker fails closed rather than permitting an unprotected reopen.
        with workspace_access.scope(self.workspace) as access:
            pending = access["source_media_policy"]["pending_initial"]
            if pending:
                self.workspace.mkdir(parents=True, exist_ok=True)
        if pending:
            workspace_access.rebind_created(self.workspace)
        with workspace_access.scope(self.workspace):
            self._initialize(allow_migration=allow_migration)
            self._control = workspace_access.rebind_created(self.workspace)
            # Cache during the already approved bootstrap. Merely opening an
            # Operation details panel must never open a Store or source path.
            with Store(self.workspace, create=False) as store:
                self._explanation_settings = configuration.read(store)
            self._explanation_source_policy = source_media.read(self.workspace)

    @staticmethod
    def describe_unopened(
        action,
        arguments=None,
        *,
        workspace=None,
        previous_digest=None,
        draft=None,
        protected_sources=None,
    ):
        return operation_explanation.describe(
            action,
            arguments,
            workspace=str(workspace) if workspace is not None else None,
            previous_digest=previous_digest,
            draft=draft,
            protected_sources=protected_sources,
        )

    def describe_operation(self, action, arguments=None, *, previous_digest=None, draft=None):
        return operation_explanation.describe(
            action,
            arguments,
            workspace=str(self.workspace),
            settings_document=copy.deepcopy(self._explanation_settings),
            previous_digest=previous_digest,
            draft=draft,
            source_policy=copy.deepcopy(self._explanation_source_policy),
        )

    def _initialize(self, *, allow_migration=True):
        with locked(self.workspace / ".initialise.lock"):
            if (self.workspace / "workspace.sqlite").exists():
                try:
                    with Store(self.workspace, create=False):
                        pass
                    return
                except Problem as exc:
                    if exc.code != "WORKSPACE_MIGRATION" or not allow_migration:
                        raise
            with locked(self.workspace / ".writer.lock"):
                with Store(self.workspace, migrate=allow_migration):
                    pass

    request_job_control = staticmethod(jobs.request_job_control)

    def call(self, action, arguments=None, progress=None):
        if action == "operation_explain":
            args = arguments if arguments is not None else {}
            require(isinstance(args, dict), "ARGUMENTS", "Operation arguments must be an object")
            require(
                set(args) <= {"action", "arguments", "previous_digest", "draft"},
                "ARGUMENTS",
                "Unknown explanation option",
            )
            return self.describe_operation(
                args.get("action"),
                args.get("arguments"),
                previous_digest=args.get("previous_digest"),
                draft=args.get("draft"),
            )
        p = progress or Progress()
        with execution_evidence.scope(p, action):
            with workspace_access.scope(self.workspace), recovery.scratch_scope(self.workspace):
                with recovery.native_write_scope(
                    write_access.require_write
                ), recovery.native_command_scope(execution_evidence.start):
                    result = self._call(action, arguments, p)
                    if action in ("settings", "settings_update", "settings_reset"):
                        self._explanation_settings = copy.deepcopy(result)
                    elif action == "status":
                        self._explanation_settings = copy.deepcopy(result["operational_settings"])
                    elif action == "set_preferences":
                        with Store(self.workspace, create=False) as store:
                            self._explanation_settings = configuration.read(store)
                    if action in ("source_media", "source_media_update"):
                        self._explanation_source_policy = copy.deepcopy(result)
                    execution_evidence.returned(result)
                    return result

    def _call(self, action, arguments=None, progress=None):
        require(
            action in READ_ACTIONS | WRITE_ACTIONS, "ACTION", "Unknown operation", action=action
        )
        args = arguments or {}
        require(isinstance(args, dict), "ARGUMENTS", "Operation arguments must be an object")
        operation = action[10:] if action.startswith("preflight_") else action
        if operation in operations.SOURCE_WRITES and isinstance(args.get("root"), str):
            if operation != "import_efu" or os.name == "nt":
                source_root = no_links(Path(args["root"]), missing_ok=True)
                require(
                    disjoint(source_root, self.workspace),
                    "SOURCE_WORKSPACE",
                    "Source media must be separate from the approved control workspace; choose another control location",
                )
        operations.require_approval(action, args)
        if action in jobs.READ_ACTIONS | jobs.CONTROL_ACTIONS:
            execution_evidence.bind_intent(action, args)
            return jobs.dispatch(self, action, args)
        p = progress or Progress()
        if action in READ_ACTIONS:
            with Store(self.workspace) as s:
                effective = (
                    configuration.resolve(s, action, args)["arguments"]
                    if action in configuration.CONFIGURABLE_ACTIONS
                    else args
                )
                with p.sqlite(s.db):
                    call_args, selection = selections.arguments(s, action, effective, p)
                    execution_evidence.bind_intent(action, call_args)
                    result = self._read(s, action, call_args, p)
                    if action.startswith("preflight_") and action[10:] in operations.APPROVALS:
                        result = write_policy.public_review(s, action[10:], call_args, result)
                    return selections.result(action, result, selection)
        with locked(self.workspace / ".writer.lock"):
            with Store(self.workspace) as s:
                if action in configuration.CONFIGURABLE_ACTIONS:
                    args = configuration.resolve(s, action, args)["arguments"]
                op = s.operation(action, args)
                p.operation_id = op
                try:
                    with p.sqlite(s.db):
                        call_args, selection = selections.arguments(s, action, args, p)
                        execution_evidence.bind_intent(action, call_args)
                        execution = dict(call_args)
                        approval_action = operations.approval_action(action)
                        if approval_action:
                            review_args = {
                                key: value for key, value in call_args.items() if key != "approval"
                            }
                            if action == "archive_restore":
                                raw = ordinary.review(
                                    s, review_args, p, existing=call_args["approval"]
                                )
                            else:
                                raw = self._read(s, approval_action, review_args, p)
                            access = write_policy.access_review(s, action, review_args, raw)
                            expected = write_policy.approval(raw, access)
                            require(
                                call_args.get("approval") == expected,
                                "APPROVAL",
                                "Write target or operation changed; review and approve again",
                                current_approval_components=raw.get("approval_components"),
                            )
                            execution_evidence.stage("current_approval_validated")
                            if action in write_policy.NEW_APPROVALS:
                                execution.pop("approval", None)
                                if action in operations.SOURCE_WRITES:
                                    execution = dict(raw["arguments"])
                                    execution["_checked_source"] = raw["source_identity"]
                                if action == "import" and "input" in execution:
                                    execution["_checked_source"] = raw["source_identity"]
                                    execution["_reviewed_bytes"] = raw["database_bytes"]
                                if action == "sample":
                                    execution["max_bytes"] = raw["read_allowance_bytes"]
                                if action == "compare_source":
                                    execution = {"review": raw}
                                if action in ("export_inventory", "export") and "root" in execution:
                                    execution["_checked_source"] = raw["source_identity"]
                                if action == "sealed_copy_manifest":
                                    execution["_checked_closure"] = raw["closure"]
                                if action == "handoff_export":
                                    execution["_checked_header"] = raw["handoff"]
                            else:
                                execution["approval"] = raw["approval"]
                        else:
                            access = write_access.review_targets([])
                        protected = write_policy.protected_paths(
                            s, action, execution, raw if approval_action else None
                        )
                        with write_access.authorized_scope(
                            access,
                            access["approval"],
                            control=workspace_access.authority(self.workspace),
                            protected=protected,
                        ):
                            execution_evidence.stage("scoped_write_authority_entered")
                            if action in ("scan", "plan"):
                                with p.monitor_workspace(
                                    s.root, execution["workspace_reserve"]
                                ) as budget:
                                    result = self._write(s, action, execution, p)
                                    result = {**result, "control_space": budget.after_commit()}
                            else:
                                result = self._write(s, action, execution, p)
                        result = selections.result(action, result, selection)
                    s.finish(op, result=result)
                    return result
                except BaseException as exc:
                    secondary = []
                    try:
                        s.db.rollback()
                    except Exception as cleanup:
                        secondary.append({"step": "rollback", "error": str(cleanup)})
                    error = (
                        exc.record()
                        if isinstance(exc, Problem)
                        else {"code": type(exc).__name__, "message": str(exc)}
                    )
                    if hasattr(exc, "scan_record_error"):
                        error["scan_record_error"] = exc.scan_record_error
                    if hasattr(exc, "kit_recovery_error"):
                        error["kit_recovery_error"] = exc.kit_recovery_error
                    error["events"] = list(p.events)[-50:]
                    try:
                        s.finish(
                            op, result=getattr(exc, "comparison_checkpoint", None), error=error
                        )
                    except Exception as journal:
                        secondary.append({"step": "journal", "error": str(journal)})
                    if secondary:
                        exc.operation_journal_errors = secondary
                        if isinstance(exc, Problem):
                            exc.detail["operation_journal_errors"] = secondary
                        p.event("WARN", "OPERATION_JOURNAL_INCOMPLETE", errors=secondary)
                    raise

    def resolve_arguments(self, action, arguments):
        """Freeze effective options before enqueue or preflight; never mutate input."""
        with Store(self.workspace) as s:
            return configuration.resolve(s, action, arguments)["arguments"]

    @staticmethod
    def archive_open(args, progress):
        require(
            isinstance(args, dict)
            and "input" in args
            and not set(args) - {"input", "format", "limit", "cursor"},
            "ARGUMENTS",
            "Specify an archive path, format and optional page position",
        )
        return foreign_archive.open_page(
            args["input"],
            container=args.get("format", "auto"),
            limit=args.get("limit", 100),
            cursor=args.get("cursor"),
            progress=progress.recovery_callback(),
        )

    @staticmethod
    def survey_source(args, progress):
        return survey.run(None, args, progress)

    @staticmethod
    def trial_plan(args, progress):
        return trial.run(None, args, progress)

    def _read(self, s, action, a, p):
        key = "target_plan_id" if action == "plan_diff" else "plan_id"
        if trial.temporary_ref(a.get(key)):
            require(
                action
                in (
                    "packages",
                    "package",
                    "members",
                    "browse",
                    "estimates",
                    "plan_diff",
                    "preflight_revise",
                    "preflight_revert",
                    "preflight_sample",
                ),
                "RAM_SCOPE",
                "Continue on disk before running this operation.",
            )
            with self.trials.access_plan(a[key], p) as (store, plan):
                args = {**a, key: plan["id"]}
                if action in ("preflight_revert", "plan_diff"):
                    other = args.get(
                        "target_plan_id" if action == "preflight_revert" else "plan_id"
                    )
                    require(
                        other and other == plan["parent_plan"],
                        "REVERT_SCOPE",
                        "Choose the previous revision of the current temporary plan.",
                    )
                if action == "preflight_sample":
                    return sampling.review(
                        store, args, p, session=(s, a[key], self.trials.latest["project"])
                    )
                if action.startswith("preflight_"):
                    return planning.review_change(store, action[10:], args, p, session=(s, a[key]))
                view = self._read(store, action, args, p)
                if action == "estimates":
                    view["plan_ref"] = a[key]
                return view
        if action == "ram_plan":
            return self.trials.plan(s, a, p)
        if action == "ram_current":
            if "recoveries" in a:
                from . import ram_recovery

                return ram_recovery.discover(s, a)
            require(not a, "RAM_OPTIONS", "No arguments are needed")
            return self.trials.current(s)
        if action == "survey":
            require("output" not in a, "SUMMARY_OPTIONS", "Use a reviewed export for file output")
            if "project" in a:
                return self.trials.summary(a, p)
            return survey.run(s, a, p)
        if action == "archive_open":
            return self.archive_open(a, p)
        if action == "preflight_archive_restore":
            return ordinary.review(s, a, p)
        if action == "archive_verify":
            return ordinary.verify(a, p)
        limit = int(a.get("limit", 100))
        offset = int(a.get("offset", 0))
        require(1 <= limit <= 1000 and offset >= 0, "PAGE", "Invalid page range")
        if action == "source_media":
            return source_media.read(self.workspace)
        if action == "preflight_source_media_update":
            return source_media.review_update(
                self.workspace, a.get("roots"), a.get("expected_revision")
            )
        if action == "handoff_inspect":
            return handoff.inspect(a["input"], p)
        if action == "preflight_handoff_bind":
            return handoff.review_bind(s, progress=p, **a)
        if action.startswith("preflight_") and action[10:] in operations.PLAN_CHANGES:
            return planning.review_change(s, action[10:], a, p)
        if action == "forecast":
            if "project" in a:
                return self.trials.forecast(a, p)
            return forecast.evaluate(s, a, p)
        if action.startswith("preflight_") and action[10:] in operations.SETTINGS_WRITES:
            return configuration.review_change(s, action[10:], a)
        if action == "preflight_scan":
            return self._scan_review(s, a, p)
        if action in ("preflight_bind", "preflight_import_efu"):
            return self._source_update_review(s, action[10:], a)
        if action == "preflight_sample":
            return sampling.review(s, a, p)
        if action == "preflight_compare_source":
            return source_compare.review(s, p, **a)
        if action == "preflight_destination":
            return destinations.preflight_register(s, **a)
        if action.startswith("preflight_") and action[10:] in write_policy.NEW_APPROVALS:
            # Review the same host paths the journal will store. Keep the caller's
            # arguments unchanged and repeat path and identity checks on execution.
            a = jobs._freeze_paths(action, dict(a))
            if (
                action in ("preflight_export", "preflight_export_inventory", "preflight_import")
                and "project" in a
            ):
                return write_policy.output_review(
                    s, action[10:], a, p, retained=self.trials.binding(a["project"])
                )
            return write_policy.output_review(s, action[10:], a, p)
        if action == "operations":
            return operations.describe(
                READ_ACTIONS,
                WRITE_ACTIONS,
                HEAVY_READ_ACTIONS,
                jobs.CONTROL_ACTIONS,
                name=a.get("name"),
            )
        if action == "package_selection":
            return selections.create(s, a["plan_id"], a.get("criteria", {}), p)
        if action == "volumes":
            return volumes.records(s, limit=limit, offset=offset, progress=p)
        if action == "volume_history":
            return volumes.history(s, a["volume_id"], limit=limit, offset=offset)
        if action == "batch_plan":
            return batches.plan(s, progress=p, **a)
        if action in ("history_review", "preflight_history_compact"):
            if action == "preflight_history_compact":
                require(
                    isinstance(a.get("output"), str),
                    "HISTORY_OUTPUT",
                    "Choose the history export output",
                )
            return history_maintenance.review(s, progress=p, **a)
        if action == "history_inspect":
            return history_maintenance.inspect(a["path"], progress=p)
        if action == "preflight_batch_copy":
            return batches.preflight(s, progress=p, **a)
        if action == "batches":
            return batches.listing(s, limit=limit, offset=offset)
        if action == "batch":
            return batches.get(s, a["batch_id"])
        if action == "batch_history":
            return batches.history(s, a["batch_id"], limit=limit, offset=offset)
        if action == "catalogues":
            return archive_catalogues.listing(s, limit=limit, offset=offset)
        if action == "catalogue":
            return archive_catalogues.get(s, a["catalogue_id"])
        if action == "catalogue_members":
            return archive_catalogues.member_page(
                s,
                a["catalogue_id"],
                p,
                prefix=a.get("prefix", ""),
                after=a.get("after", ""),
                limit=limit,
                criteria=a.get("criteria"),
            )
        if action == "catalogue_packages":
            return archive_catalogues.package_page(s, a["catalogue_id"], limit=limit, offset=offset)
        if action == "artifact_locations":
            return artifact_locations.listing(s, a.get("plan_id"), limit=limit, offset=offset)
        if action == "staging_pools":
            return staging.pools(s, limit=limit, offset=offset)
        if action == "staging_reservations":
            return staging.reservations(s, a.get("pool_id"), limit=limit, offset=offset)
        if action == "staging_allocate":
            return staging.allocate(s, progress=p, **a)
        if action == "preflight_staging_build":
            return staging.preflight(s, progress=p, **a)
        if action == "preflight_staging_retire":
            return retention.preflight(s, progress=p, **a)
        if action == "collection_allocate":
            return artifact_locations.allocate(
                s,
                a["plan_id"],
                a["media"],
                p,
                preservation=a.get("preservation"),
                package_ids=a.get("packages"),
            )
        if action == "status":
            counts = {
                name: s.db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
                for name in ("sources", "snapshots", "plans", "builds", "destinations", "replicas")
            }
            return {
                "version": __version__,
                "source_commit": __commit__,
                "workspace": str(s.root),
                "collection_id": s.db.execute(
                    "SELECT value FROM meta WHERE key='collection_id'"
                ).fetchone()[0],
                "counts": counts,
                "storage_bytes": sum(f.stat().st_size for f in s.root.iterdir() if f.is_file()),
                "preferences": configuration.preferences(s),
                "operational_settings": configuration.read(s),
                "default_flexibility": planning.AUTO_FLEXIBILITY,
                "max_folder_depth": planning.MAX_GROUP_DEPTH,
                "compression_profiles": compression.PROFILES,
                "preservation": "logical-files-v1",
                "hardware_qualified": False,
            }
        if action == "storage_inspect":
            return storage_capabilities.inspect_path(a["path"], role=a.get("role", "source"))
        if action == "media_profiles":
            return media_profiles.profiles()
        if action == "tape_inspect":
            return native_transport.call("inspect", s, p, **a)
        if action == "preflight_tape_write":
            return native_transport.call("preflight_write", s, p, **a)
        if action == "preflight_tape_capture":
            return native_transport.call("preflight_capture", s, p, **a)
        if action == "media_compatibility":
            return media_profiles.compatibility(**a)
        if action == "preflight_transport_write":
            return tape_transport.preflight(s, progress=p, **a)
        if action == "transport_inspect":
            return transport_reader.inspect_volume(
                a["image"], a.get("expected_volume"), progress=p.recovery_callback()
            )
        if action == "preflight_transport_read":
            return tape_transport.preflight_read(s, progress=p, **a)
        if action == "build_resume":
            return workflow_review.build_resume(s, a["build_id"], p)
        if action == "preflight_rebind_build":
            return build_rebind.preflight(s, progress=p, **a)
        if action == "preflight_rebase_rebind":
            return build_rebind.preflight_rebase(s, progress=p, **a)
        if action == "sources":
            return [
                decoded_record(r, ["identity"])
                for r in s.rows("SELECT * FROM sources ORDER BY created DESC")
            ]
        if action == "scans":
            return [
                decoded_record(r, ["provenance", "counts"])
                for r in s.rows(
                    "SELECT sn.*,so.label,so.root FROM snapshots sn JOIN sources so ON so.id=sn.source_id ORDER BY started DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]
        if action == "scan_diff":
            return observation_diff.compare(
                s, a["snapshot_id"], a["target_snapshot_id"], p, limit=limit, offset=offset
            )
        if action == "browse":
            scan = s.need("snapshots", a["snapshot_id"])
            parent = a.get("node_id")
            if parent is None:
                parent = s.one(
                    "SELECT id FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL",
                    (scan["id"],),
                )["id"]
            node = s.one(
                "SELECT id,parent,name,kind,total_bytes,total_files FROM observed_nodes WHERE id=? AND snapshot_id=?",
                (int(parent), scan["id"]),
            )
            require(node is not None, "NODE", "Directory not found")
            rows = s.rows(
                "SELECT id,parent,name,kind,size,mtime_ns,mode,eligible,extension,class,total_bytes,total_files,sha256 FROM observed_nodes WHERE parent=? ORDER BY CASE kind WHEN 'directory' THEN 0 ELSE 1 END,name LIMIT ? OFFSET ?",
                (parent, limit, offset),
            )
            node["total_bytes"] = quantities.decode(node["total_bytes"])
            for r in rows:
                r["total_bytes"] = quantities.decode(r["total_bytes"])
                r["path"] = s.path(r["id"])
                r["extension"] = r["extension"] or inventory.classify(r["name"])[0]
            return {
                "directory": {**node, "path": s.path(node["id"])},
                "rows": rows,
                "total": s.db.execute(
                    "SELECT COUNT(*) FROM nodes WHERE parent=?", (parent,)
                ).fetchone()[0],
                "offset": offset,
                "limit": limit,
                "scan": decoded_record(scan, ["counts", "provenance"]),
            }
        if action == "types":
            return analytics.file_types(s, a["snapshot_id"], p, limit, offset)
        if action == "issues":
            return s.rows(
                "SELECT * FROM issues WHERE snapshot_id=? ORDER BY CASE severity WHEN 'error' THEN 0 ELSE 1 END,id LIMIT ? OFFSET ?",
                (a["snapshot_id"], limit, offset),
            )
        if action == "archive_overview":
            plan = s.need("plans", a["plan_id"])
            ident = plan["id"]

            def count(query):
                return s.db.execute(query, (ident,)).fetchone()[0]

            planned = count("SELECT COUNT(*) FROM packages WHERE plan_id=?")
            verified = count(
                "SELECT COUNT(DISTINCT package_id) FROM artifact_locations WHERE plan_id=? AND state='VERIFIED'"
            )
            builds = count("SELECT COUNT(*) FROM builds WHERE plan_id=?")
            copies = count(
                "SELECT COUNT(*) FROM replicas r JOIN builds b ON b.id=r.build_id WHERE b.plan_id=?"
            )
            return {
                "plan_id": ident,
                "label": plan["label"],
                "state": plan["state"],
                "observations": count("SELECT COUNT(*) FROM plan_sources WHERE plan_id=?"),
                "planned_packages": planned,
                "verified_groups": verified,
                "staging_sets": builds,
                "copies": copies,
                "availability_checked": False,
                "next": (
                    "Review blocked observations or groups"
                    if plan["state"] == "BLOCKED"
                    else "Review staging or continuation for outstanding groups"
                    if verified < planned
                    else "Review a copy from checked staging"
                    if not copies
                    else "Inspect recorded copies and perform an independent recovery test"
                ),
            }
        if action == "plans":
            return [
                decoded_record(r, ["policy", "counts", "provenance"])
                for r in s.rows(
                    "SELECT * FROM plans ORDER BY created DESC LIMIT ? OFFSET ?", (limit, offset)
                )
            ]
        if action == "packages":
            plan = decoded_record(s.need("plans", a["plan_id"]), ["policy", "counts", "provenance"])
            clauses = ["plan_id=?"]
            values = [plan["id"]]
            if a.get("query"):
                require(
                    isinstance(a["query"], str) and len(a["query"]) <= 4096,
                    "QUERY",
                    "Invalid package search",
                )
                clauses.append("(INSTR(LOWER(id),LOWER(?))>0 OR INSTR(LOWER(anchor),LOWER(?))>0)")
                values.extend([a["query"], a["query"]])
            if a.get("kind"):
                require(
                    a["kind"] in ("data", "directories"), "PACKAGE_KIND", "Unknown package kind"
                )
                clauses.append("kind=?")
                values.append(a["kind"])
            if a.get("snapshot_id"):
                clauses.append("snapshot_id=?")
                values.append(a["snapshot_id"])
            if a.get("exclude_package_id"):
                clauses.append("id!=?")
                values.append(a["exclude_package_id"])
            where = " AND ".join(clauses)
            packages = s.rows(
                "SELECT * FROM packages WHERE " + where + " ORDER BY id LIMIT ? OFFSET ?",
                (*values, limit, offset),
            )
            total = s.db.execute("SELECT COUNT(*) FROM packages WHERE " + where, values).fetchone()[
                0
            ]
            sources = s.rows(
                "SELECT ps.*,so.label,so.root FROM plan_sources ps JOIN snapshots sn ON sn.id=ps.snapshot_id JOIN sources so ON so.id=sn.source_id WHERE plan_id=?",
                (plan["id"],),
            )
            namespaces = {row["snapshot_id"]: row["namespace"] for row in sources}
            return {
                "plan": plan,
                "packages": packages,
                "grouping": planning.Policy(**plan["policy"]).validate().describe_groups(packages),
                "layout": {
                    row["id"]: planning.package_path(
                        namespaces[row["snapshot_id"]], row, plan["policy"]["outer_depth"]
                    )
                    for row in packages
                },
                "total": total,
                "offset": offset,
                "limit": limit,
                "sources": sources,
            }
        if action == "package":
            plan = s.need("plans", a["plan_id"])
            row = s.one(
                "SELECT * FROM packages WHERE plan_id=? AND id=?", (a["plan_id"], a["package_id"])
            )
            require(row is not None, "NOT_FOUND", "Package not found", package_id=a["package_id"])
            planning.Policy(**json.loads(plan["policy"])).validate().describe_groups([row])
            return row
        if action == "plan_diff":
            return catalogue.diff_plans(
                s,
                a["plan_id"],
                a["target_plan_id"],
                limit=limit,
                offset=offset,
                cursor=a.get("cursor"),
                exact_total=a.get("exact_total", False),
                progress=p,
            )
        if action == "members":
            pid = a["plan_id"]
            package = a["package_id"]
            total = membership.count(s, pid, package)
            rows = membership.page(s, pid, package, limit, offset, total=total)
            for r in rows:
                r["path"] = s.path(r["id"])
                r["extension"] = r["extension"] or inventory.classify(r["name"])[0]
            return {
                "rows": rows,
                "total": total,
            }
        if action == "destinations":
            rows = [
                decoded_record(quantities.media(r), ["identity"])
                for r in s.rows("SELECT * FROM destinations ORDER BY label")
            ]
            for row in rows:
                row["media_id"] = row["identity"].get("media_id")
            return rows
        if action == "builds":
            return [
                decoded_record(r, ["detail"])
                for r in s.rows(
                    "SELECT * FROM builds ORDER BY created DESC LIMIT ? OFFSET ?", (limit, offset)
                )
            ]
        if action == "replicas":
            clauses = []
            values = []
            for key in ("build_id", "destination_id"):
                if a.get(key):
                    clauses.append(key + "=?")
                    values.append(a[key])
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            return [
                decoded_record(r, ["detail"])
                for r in s.rows(
                    "SELECT * FROM replicas" + where + " ORDER BY created DESC,id LIMIT ? OFFSET ?",
                    (*values, limit, offset),
                )
            ]
        if action == "recovery_find":
            return catalogue.find_members(
                a["bundle"],
                a["query"],
                limit=limit,
                offset=offset,
                mode=a.get("mode", "substring"),
                kind=a.get("kind"),
                min_bytes=a.get("min_bytes"),
                max_bytes=a.get("max_bytes"),
                package_ids=a.get("package_ids"),
                progress=p,
            )
        if action == "plan_review":
            return reviews.plan_review(s, progress=p, **a)
        if action == "estimates":
            return analytics.estimates(s, progress=p, **a)
        if action == "duplicates":
            return analytics.duplicates(s, progress=p, **a)
        if action == "filesystem_snapshots":
            return snapshots.list_snapshots(s, limit=limit, offset=offset)
        if action == "preflight_snapshot_create":
            return snapshots.preflight_create(s, progress=p, **a)
        if action == "preflight_snapshot_remove":
            return snapshots.preflight_remove(s, progress=p, **a)
        if action == "replica_history":
            return replicas.history(s, a["replica_id"], limit=limit, offset=offset)
        if action == "preflight_replica_verify":
            return replicas.preflight(s, progress=p, **a)
        if action == "preflight_replica_finalize":
            return ltfs_lifecycle.preflight(s, progress=p, **a)
        if action == "history":
            return [
                decoded_record(r, ["arguments", "result", "error"])
                for r in s.rows(
                    "SELECT * FROM operations ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]
        if action == "doctor":
            return diagnose_runtime(self.workspace)
        if action == "diagnostics_report":
            return diagnostics.report(s, progress=p, **a)
        if action == "preflight_build":
            return artifacts.preflight_build(s, progress=p, **a)
        if action == "preflight_copy":
            return destinations.preflight_copy(s, progress=p, **a)
        if action == "preflight_destination_repair":
            return destination_repair.preflight(s, progress=p, **a)
        if action == "preflight_restore":
            review = self.restore_review(progress=p, **a)
            self.restore_boundaries(s, Path(review["output"]))
            return review
        if action == "preflight_collection_restore":
            args = dict(a)
            catalogues = args.pop("catalogue_ids", None)
            review = collection_restore.preflight(progress=p, **args)
            if catalogues is not None:
                review["catalogue_bindings"] = archive_catalogues.check_restore_sources(
                    s, catalogues, review["intent"]["collection"]
                )
            self.restore_boundaries(s, Path(review["output"]))
            self.restore_boundaries(s, Path(review["session"]))
            return review
        if action == "allocate":
            return planning.allocate_plan(
                s,
                a["plan_id"],
                a["media"],
                bundle=a.get("bundle"),
                preservation=a.get("preservation"),
                progress=p,
                package_ids=a.get("packages"),
            )
        if action == "preferences":
            return configuration.preferences(s)
        if action == "settings":
            return configuration.read(s)
        if action == "settings_schema":
            return configuration.schema()
        if action == "settings_resolve":
            require(a.get("action") in READ_ACTIONS | WRITE_ACTIONS, "ACTION", "Unknown operation")
            return configuration.resolve(s, a["action"], a.get("arguments", {}))
        if action == "settings_check":
            require(
                a.get("tool", "everything") == "everything",
                "SETTINGS_TOOL",
                "Unknown optional tool",
            )
            options = configuration.resolve(s, "scan", a)["arguments"]
            return acquisition.everything(
                options["es"], options["instance"], a.get("root"), min(options["timeout"], 5), p
            )
        raise Problem("ACTION", "Unknown read operation")

    def _scan_source(self, store, arguments, progress):
        """Resolve only the selected root; do not enumerate or read payloads."""
        frozen = None
        root = arguments.get("root")
        if arguments.get("filesystem_snapshot_id"):
            frozen = snapshots.inspect(store, arguments["filesystem_snapshot_id"], progress)
            require(
                not root or no_links(Path(root)) == Path(frozen["path"]),
                "SNAPSHOT_ROOT",
                "Source must be the owned read-only snapshot path",
            )
            root = frozen["path"]
        require(
            isinstance(root, str) and root,
            "SOURCE_REQUIRED",
            "Choose a source directory or filesystem snapshot",
        )
        root = no_links(Path(root))
        require(root.is_dir(), "SOURCE_DIR", "Source must be a directory")
        require(
            disjoint(root, store.root),
            "SOURCE_WORKSPACE",
            "Source media must be separate from the approved control workspace",
        )
        require(
            frozen is None or arguments["backend"] == "filesystem",
            "SNAPSHOT_BACKEND",
            "Owned snapshot acquisition uses the filesystem backend",
        )
        return str(root), frozen

    def _source_update_review(self, store, action, arguments):
        args = jobs._freeze_paths(action, dict(arguments))
        require(
            isinstance(args.get("root"), str) and args["root"] and "\0" not in args["root"],
            "ARGUMENTS",
            "A source root is required",
        )
        if action == "bind":
            require(
                set(args) == {"source_id", "root"} and isinstance(args["source_id"], str),
                "ARGUMENTS",
                "Expected a recorded source ID and its current location",
            )
            prior = store.need("sources", args["source_id"])
            path = no_links(Path(args["root"]))
            require(path.is_dir(), "SOURCE_DIR", "Binding needs an existing directory")
            identity = root_identity(path)
            effect = "Change the recorded source location without verifying its contents"
        else:
            require(
                set(args) <= {"root", "input", "label"}
                and args.get("input")
                and (args.get("label") is None or isinstance(args["label"], str)),
                "ARGUMENTS",
                "Expected an Everything listing, original Windows root and optional label",
            )
            inventory.windows_relative(args["root"], args["root"])
            prior = None
            path = no_links(Path(args["input"]))
            identity = inventory.listing_identity(path.lstat())
            effect = "Read and hash this listing once and record an observation of unknown coverage"
        value = {
            "operation": action,
            "workspace": str(store.root),
            "workspace_identity": root_identity(store.root),
            "collection_id": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
            "arguments": args,
            "source": str(path),
            "source_identity": identity,
            "source_binding": prior,
            "effect": effect,
        }
        return {**value, "approval": digest(value)}

    def _scan_review(self, store, arguments, progress):
        args = jobs._freeze_paths("scan", copy.deepcopy(arguments))
        require(
            set(args)
            <= {
                "root",
                "filesystem_snapshot_id",
                "source_id",
                "label",
                "backend",
                "index_policy",
                "es",
                "instance",
                "timeout",
                *configuration.INDEX_OPTIONS,
                "cross_mounts",
                "workspace_reserve",
                "queue_bytes",
            },
            "ARGUMENTS",
            "Unknown scan option",
        )
        if "queue_bytes" in args:
            require(
                resources.fits_queue(args["queue_bytes"]),
                "SCAN_FRONTIER",
                "Specify a positive path queue allowance",
            )
        root, frozen = self._scan_source(store, args, progress)
        source = store.need("sources", args["source_id"]) if args.get("source_id") else None
        if source:
            require(
                os.path.normcase(os.path.abspath(source["root"])) == os.path.normcase(root),
                "SOURCE_BINDING",
                "Source ID is registered to a different root; explicitly bind it first",
            )
        value = {
            "operation": "scan",
            "workspace": str(store.root),
            "workspace_identity": root_identity(store.root),
            "collection_id": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
            "source": root,
            "source_identity": root_identity(Path(root)),
            "source_binding": source,
            "filesystem_snapshot": frozen,
            "arguments": args,
            "effect": "Read the selected source and save a new observation in the control workspace",
        }
        return {
            **value,
            "settings_revision": configuration.read(store)["revision"],
            "approval": digest(value),
        }

    def _write(self, s, action, a, p):
        if action == "ram_discard":
            return self.trials.discard(a)
        if action == "source_media_update":
            return source_media.update(
                self.workspace, a.get("roots"), a.get("expected_revision"), a.get("approval")
            )
        if action == "freeze_allocation":
            return allocation_freeze.run(s, progress=p, **a)
        if action == "settings_update":
            return configuration.update(s, a.get("changes"), a.get("expected_revision"))
        if action == "settings_reset":
            return configuration.update(
                s, {}, a.get("expected_revision"), reset=a.get("keys", list(configuration.BY_KEY))
            )
        if action == "rebind_build":
            return build_rebind.run(s, progress=p, **a)
        if action == "rebase_rebind":
            return build_rebind.rebase(s, progress=p, **a)
        if action == "scan":
            root, frozen = self._scan_source(s, a, p)
            require(
                root_identity(Path(root)) == a["_checked_source"],
                "SOURCE_CHANGED",
                "Source identity changed after approval; review it again",
            )
            backend = a["backend"]
            label = a.get("label")
            source_id = a.get("source_id")
            caches = {key: a[key] for key in ("cache_fingerprints", "cache_extensions")}
            requested_backend = backend
            index_reconciled = (
                backend in ("everything", "auto") and a["index_policy"] == "reconcile"
            )
            if index_reconciled:
                backend = "filesystem"
                p.event(
                    "INFO",
                    "INDEX_RECONCILE",
                    requested=requested_backend,
                    reason="Explicit coverage policy requires filesystem enumeration",
                )
            if backend == "everything" or (backend == "auto" and os.name == "nt"):
                require(
                    not a.get("hash_files"),
                    "INDEX_HASH_MODE",
                    "Indexed acquisition does not read file contents. Choose the filesystem backend with --hash-files for a content-hashed inventory; every build hashes the actual archived bytes.",
                )
                require(
                    not a.get("cross_mounts"),
                    "INDEX_MOUNT_MODE",
                    "Cross-mount policy applies to filesystem scanning, not Everything indexing.",
                )
                try:
                    require(
                        a["index_policy"] != "require-complete",
                        "INDEX_COVERAGE_UNPROVEN",
                        "Everything cannot prove selected-root completeness and freshness; choose report or explicit filesystem reconciliation",
                    )
                    return inventory.scan_everything(
                        s,
                        root,
                        label,
                        p,
                        es=a.get("es"),
                        instance=a.get("instance", "1.5a"),
                        timeout=a.get("timeout", 1800),
                        source_id=source_id,
                        **caches,
                    )
                except (OSError, Problem) as exc:
                    if backend != "auto" or (
                        isinstance(exc, Problem)
                        and exc.code in ("WORKSPACE_SPACE", "CANCELLED", "PAUSED", "SCAN_FRONTIER")
                    ):
                        raise
                    p.event("WARN", "EVERYTHING_FALLBACK", reason=str(exc))
                    result = inventory.scan_filesystem(
                        s,
                        root,
                        label,
                        p,
                        queue_bytes=a.get("queue_bytes"),
                        hash_files=bool(a.get("hash_files")),
                        source_id=source_id,
                        **caches,
                    )
                    scan = s.need("snapshots", result["snapshot_id"])
                    provenance = json.loads(scan["provenance"])
                    provenance.update(backend_requested="auto", fallback_reason=str(exc))
                    s.db.execute(
                        "UPDATE snapshots SET provenance=? WHERE id=?",
                        (canonical(provenance).decode(), result["snapshot_id"]),
                    )
                    s.commit()
                    result["fallback_reason"] = str(exc)
                    return result
            result = inventory.scan_filesystem(
                s,
                root,
                label,
                p,
                queue_bytes=a.get("queue_bytes"),
                hash_files=bool(a.get("hash_files")),
                source_id=source_id,
                cross_mounts=bool(a.get("cross_mounts")),
                **caches,
            )
            if index_reconciled:
                observation = s.need("snapshots", result["snapshot_id"])
                provenance = json.loads(observation["provenance"])
                provenance.update(
                    backend_requested=requested_backend,
                    acquisition_policy="reconcile",
                    reconciliation_reason="Index coverage and freshness are unproven; explicit filesystem enumeration selected",
                )
                s.db.execute(
                    "UPDATE snapshots SET provenance=? WHERE id=?",
                    (canonical(provenance).decode(), result["snapshot_id"]),
                )
                s.commit()
                result["acquisition_policy"] = "reconcile"
            if frozen is not None:
                try:
                    require(
                        snapshots.inspect(s, frozen["id"], p) == frozen,
                        "SNAPSHOT_CHANGED",
                        "Snapshot identity changed during acquisition",
                    )
                except BaseException:
                    s.db.execute(
                        "UPDATE snapshots SET state='FAILED' WHERE id=?", (result["snapshot_id"],)
                    )
                    s.commit()
                    raise
                observation = s.need("snapshots", result["snapshot_id"])
                provenance = json.loads(observation["provenance"])
                provenance["filesystem_snapshot"] = {
                    key: frozen[key]
                    for key in (
                        "id",
                        "path",
                        "source",
                        "source_identity",
                        "snapshot_identity",
                        "filesystem_uuid",
                        "created_at",
                        "consistency",
                    )
                }
                s.db.execute(
                    "UPDATE snapshots SET provenance=? WHERE id=?",
                    (canonical(provenance).decode(), result["snapshot_id"]),
                )
                s.commit()
                result["filesystem_snapshot"] = provenance["filesystem_snapshot"]
            return result
        if action == "import_efu":
            return inventory.import_efu(
                s, a["input"], a["root"], a.get("label"), p, expected=a["_checked_source"]
            )
        if action == "plan":
            return planning.create_plan(
                s, a["snapshots"], p, label=a.get("label", "Archive plan"), policy=a.get("policy")
            )
        if action in ("revise", "revert"):
            if trial.temporary_ref(a.get("plan_id")):
                return self.trials.revise(s, action, a, p)
            return planning.apply_revision(s, action, a, p)
        if action == "bind":
            src = s.need("sources", a["source_id"])
            root = no_links(Path(a["root"]))
            require(root.is_dir(), "SOURCE_DIR", "Binding needs an existing directory")
            require(
                disjoint(root, s.root),
                "BIND_WORKSPACE",
                "Bound root must be separate from the working evidence",
            )
            require(
                root_identity(root) == a["_checked_source"],
                "SOURCE_CHANGED",
                "Source identity changed after review",
            )
            identity = {**a["_checked_source"], "rebound": True, "binding_only": True}
            s.db.execute(
                "UPDATE sources SET root=?,identity=? WHERE id=?",
                (str(root), canonical(identity).decode(), src["id"]),
            )
            s.commit()
            return {
                "source_id": src["id"],
                "root": str(root),
                "state": "BOUND",
                "warning": "Binding is not a content verification. Build still checks each recorded file and any scan hashes.",
            }
        if action == "destination":
            return destinations.register(s, **a)
        if action == "destination_repair":
            return destination_repair.execute(s, progress=p, **a)
        if action == "register_artifacts":
            return artifact_locations.register(s, progress=p, **a)
        if action == "batch_copy":
            return batches.run(s, progress=p, **a)
        if action == "batch_cancel":
            return batches.cancel(s, a["batch_id"])
        if action == "catalogue_adopt":
            return archive_catalogues.adopt(s, progress=p, **a)
        if action == "staging_pool_save":
            return staging.save_pool(s, **a)
        if action == "staging_release":
            return staging.release_reservations(s, a["reservation_ids"])
        if action == "staging_build":
            return staging.build(s, progress=p, **a)
        if action == "staging_retire":
            return retention.run(s, progress=p, **a)
        if action == "build":
            return build_service.build(s, progress=p, **a)
        if action == "copy":
            return destinations.copy(s, progress=p, **a)
        if action == "tape_write":
            return native_transport.call("write", s, p, **a)
        if action == "tape_capture":
            return native_transport.call("capture", s, p, **a)
        if action == "transport_write":
            return tape_transport.write(s, progress=p, **a)
        if action == "transport_read":
            return tape_transport.read(s, progress=p, **a)
        if action == "verify":
            return recovery.run(
                a["bundle"], packages=a.get("packages"), progress=artifacts.recovery_progress(p)
            )
        if action == "compare_source":
            return source_compare.execute(s, a["review"], p)
        if action == "replica_verify":
            return replicas.verify(s, progress=p, **a)
        if action == "replica_finalize":
            return ltfs_lifecycle.finalize(s, progress=p, **a)
        if action == "replica_detached":
            return ltfs_lifecycle.detached(s, progress=p, **a)
        if action == "sealed_copy_manifest":
            return sealed_copy.export(a["bundle"], a["output"], p, expected=a["_checked_closure"])
        if action == "handoff_export":
            return handoff.export(s, progress=p, **a)
        if action == "handoff_bind":
            return handoff.bind(s, progress=p, **a)
        if action == "export_intent":
            return intent_files.publish(s, a["output"], a["intent"], p)
        if action == "export_review":
            return reviews.export_review(s, progress=p, **a)
        if action == "export_diagnostics":
            return diagnostics.export(s, progress=p, **a)
        if action == "history_compact":
            return history_maintenance.compact(s, progress=p, **a)
        if action == "calibrate":
            return analytics.record_build_measurements(s, a["bundle"], p)
        if action == "drive_health":
            return health.inspect(progress=p, **a)
        if action == "snapshot_create":
            return snapshots.create(s, progress=p, **a)
        if action == "snapshot_remove":
            return snapshots.remove(s, progress=p, **a)
        if action == "archive_restore":
            return ordinary.restore(s, a, p)
        if action == "restore":
            review = self.restore_review(
                a["bundle"],
                a["output"],
                a.get("packages"),
                a.get("permissions", False),
                a.get("discard_xattrs", False),
                member_paths=a.get("member_paths"),
                native_metadata=a.get("native_metadata", "native"),
                progress=p,
            )
            require(
                a.get("approval") == review["approval"],
                "APPROVAL",
                "Restore requires current destination confirmation",
                required=review["approval"],
            )
            self.restore_boundaries(s, Path(review["output"]))
            result = recovery.run(
                a["bundle"],
                a["output"],
                a.get("packages"),
                artifacts.recovery_progress(p),
                bool(a.get("permissions")),
                discard_xattrs=bool(a.get("discard_xattrs")),
                native_metadata=a.get("native_metadata", "native"),
                _output_parent_identity=review["output_parent_identity"],
                _max_file_bytes=review["storage_inspection"]["max_file_bytes"],
                member_paths=a.get("member_paths"),
                write_approval=review["reader_approval"],
            )
            if result.get("storage_check"):
                p.event("INFO", "STORAGE_CAPABILITY_CHECK", **result["storage_check"])
            return result
        if action == "collection_restore":
            # _read checked both boundaries for the current write approval.
            # restore binds the execution state to that same reviewed intent.
            args = dict(a)
            args.pop("catalogue_ids", None)
            return collection_restore.restore(progress=p, **args)
        if action == "export":
            if "project" in a:
                return self.trials.save(s, a, p)
            if "root" in a:
                return self.trials.scan_save(s, a, p)
            return evidence.export_workspace(s, a["output"], p)
        if action == "import":
            if "project" in a:
                return self.trials.copy_to_workspace(s, a, p)
            return evidence.import_workspace(
                a["input"],
                a["output"],
                p,
                expected=a["_checked_source"],
                reviewed_bytes=a["_reviewed_bytes"],
            )
        if action == "migrate":
            return evidence.migrate_legacy(s, a["input"], p)
        if action == "sample":
            if trial.temporary_ref(a.get("plan_id")):
                return self.trials.measure(s, a, p)
            return sampling.apply(s, a, p)
        if action == "export_inventory":
            if "project" in a:
                return self.trials.summary(a, p)
            if "depth" in a:
                return survey.export(
                    s,
                    {k: v for k, v in a.items() if k not in ("output", "_checked_source")},
                    a["output"],
                    p,
                    a.get("_checked_source"),
                )
            return evidence.export_inventory(s, a["snapshot_id"], a["output"], p)
        if action == "set_preferences":
            # Validate the complete update before touching the settings table.
            # Store.set_setting commits one value and cannot make a batch atomic.
            for key, value in a.items():
                require(
                    key in ("appearance", "view", "selected_plan", "selected_snapshot"),
                    "SETTING",
                    "Unsupported preference",
                )
                if key == "appearance":
                    require(
                        value in ("system", "light", "dark"),
                        "APPEARANCE",
                        "Choose system, light or dark",
                    )
                elif key == "view":
                    require(
                        value
                        in ("sources", "plan", "archive", "restore", "media", "settings", "jobs"),
                        "VIEW",
                        "Unknown view",
                    )
                else:
                    require(
                        value is None or (isinstance(value, str) and len(value) < 128),
                        "PREFERENCE",
                        "Invalid selection",
                    )
            values = [(key, canonical(value).decode()) for key, value in a.items()]
            if "appearance" in a:
                current = configuration.read(s)
                if current["values"]["interface.appearance"] != a["appearance"]:
                    configuration.update(
                        s,
                        {"interface.appearance": a["appearance"]},
                        current["revision"],
                        commit=False,
                    )
            s.db.executemany(
                "INSERT INTO settings VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                values,
            )
            s.commit()
            return configuration.preferences(s)
        raise Problem("ACTION", "Unknown write operation")

    @staticmethod
    def restore_boundaries(store, output):
        require(
            disjoint(store.root, output),
            "RESTORE_WORKSPACE",
            "Restore output must be separate from the evidence workspace",
        )
        for source in store.rows("SELECT root FROM sources"):
            require(
                disjoint(Path(source["root"]), output),
                "RESTORE_SOURCE",
                "Restore output must not overlap a recorded source, including an offline source",
            )

    @staticmethod
    def restore_review(
        bundle,
        output,
        packages=None,
        permissions=False,
        discard_xattrs=False,
        *,
        member_paths=None,
        native_metadata="native",
        progress=None,
    ):
        progress = progress or Progress()
        progress.check()
        require(
            type(permissions) is bool and type(discard_xattrs) is bool,
            "RESTORE_OPTIONS",
            "Restore permission and metadata-loss choices must be booleans",
        )
        callback = artifacts.recovery_progress(progress)
        selection = recovery.MemberSelection(member_paths) if member_paths is not None else None
        root, kit, refs = recovery.inspect_kit(bundle, packages, callback)
        index = kit["index"]
        if index.get("preservation") == "posix-user-xattrs-v1" and not discard_xattrs:
            require(
                os.name == "posix"
                and all(
                    hasattr(os, name)
                    for name in ("listxattr", "getxattr", "setxattr", "removexattr")
                ),
                "XATTR_UNSUPPORTED",
                "This host cannot restore user xattrs; explicitly accept metadata loss to continue",
            )
        output = no_links(Path(output), missing_ok=True)
        require(
            not output.exists() and output.parent.is_dir(),
            "RESTORE_OUTPUT",
            "Choose a new directory under an existing parent",
        )
        require(
            disjoint(root, output),
            "RESTORE_OVERLAP",
            "Restore output must not overlap the archive set",
        )
        storage = storage_capabilities.inspect_path(output.parent, role="restore")
        recovery.native_policy_check(
            native_metadata,
            (index.get("preservation", recovery.BASE_PROFILE),),
            output=True,
            filesystem=storage["filesystem"],
        )
        require(
            "ltfs" not in str(storage["filesystem"].get("driver") or "").lower(),
            "RESTORE_LTFS",
            "Restore needs a disk filesystem; use the explicit LTFS copy workflow for tape replicas",
        )
        require(
            storage["read_only"] is not True,
            "RESTORE_READ_ONLY",
            "Restore destination is mounted read-only",
        )
        with recovery.temporary_database() as paths, progress.sqlite(paths):
            paths.execute("PRAGMA cache_size=-4096")
            allocation = recovery.RestoreAllocation(output, native_metadata)
            profiles, total, members = recovery.prepare_paths(
                root, refs, paths, callback, allocation=allocation, selection=selection
            )
            native_requirements, budget = recovery.restore_budget(paths, allocation, callback)
            destination_names = recovery.check_destination_paths(
                paths,
                storage_capabilities.restore_path_facts(storage),
                output,
                callback,
                alternate_outputs=(output.with_name("." + output.name + ".partial-00000000"),),
                member_profiles=profiles,
                portable_native=native_metadata == "portable"
                and native_requirements["members"] > 0,
            )
            largest_member = budget["largest_file_bytes"]
        require(
            total <= recovery.MAX_SELECTION_BYTES,
            "RESTORE_SIZE",
            "Selected output exceeds the catalogue",
        )
        require(
            storage["max_file_bytes"] is None or largest_member <= storage["max_file_bytes"],
            "RESTORE_FILE_LIMIT",
            "An archived file exceeds this restore filesystem's file-size limit; choose another destination. Files are not split.",
            largest_member_bytes=largest_member,
            max_file_bytes=storage["max_file_bytes"],
        )
        capacity = recovery.restore_space(budget, output.parent)
        require(
            capacity["capacity_ready"],
            "RESTORE_SPACE",
            "Insufficient expanded restore space",
            capacity=capacity,
        )
        reader = recovery.write_review(
            root, output, member_paths=member_paths, _catalogue_sha256=kit["catalogue_sha256"]
        )
        require(
            reader["archive_identity"] == kit["archive_identity"],
            "RESTORE_CHANGED",
            "Archive directory changed during restore review",
        )
        value = {
            "operation": "restore",
            "archive_set": str(root),
            "reader_approval": reader["approval"],
            "catalogue_sha256": kit["catalogue_sha256"],
            "output": str(output),
            "output_parent_identity": root_identity(output.parent),
            "storage_binding": storage["binding"],
            "packages": [r["package_id"] for r in refs],
            "logical_bytes": total,
            "members": members,
            "permissions": bool(permissions),
            "discard_xattrs": bool(discard_xattrs),
            "native_metadata": native_metadata,
            "native_metadata_requirements": native_requirements,
            "destination_names": destination_names,
            "preservation": index.get("preservation", "logical-files-v1"),
            **recovery.selection_evidence(index, refs),
            **(selection.evidence() if selection else {}),
        }
        progress.check()
        value["approval"] = digest(value)
        # Changing free space or the time of an observation does not authorize a
        # different output. Fresh review/execution still recheck both constraints.
        value["storage_inspection"] = storage
        value["capacity"] = capacity
        return value
