"""Conventional, scriptable CLI plus a small optional prompt. No separate planner."""

from __future__ import annotations
import argparse
import contextlib
import json
import os
import shlex
import sys
import time
from pathlib import Path
from . import (
    compression,
    media_profiles,
    operations,
    preservation,
    recovery,
    source_media,
    storage_capabilities,
    workspace_access,
)
from .progress import ConsoleProgress
from .util import (
    Problem,
    aggregate_bytes,
    bytes_value,
    digest,
    json_read,
    parse_json,
    require,
    sizes,
)


class JobOutcome(Problem):
    """A requested foreground job stopped without successful completion."""

    def __init__(self, row):
        state = row.get("state")
        self.exit_status, code = {
            "FAILED": (2, "JOB_FAILED"),
            "INTERRUPTED": (2, "JOB_FAILED"),
            "WAITING": (3, "JOB_WAITING"),
            "PAUSED": (3, "JOB_PAUSED"),
            "CANCELLED": (130, "JOB_CANCELLED"),
        }.get(state, (3, "JOB_INCOMPLETE"))
        super().__init__(
            code,
            "Requested job did not complete",
            job_id=row["id"],
            state=state,
            outcome=row.get("error"),
            exit_status=self.exit_status,
        )


class BatchOutcome(Problem):
    """A foreground batch retained useful copies but still needs an operator."""

    exit_status = 3

    def __init__(self, result):
        super().__init__(
            "BATCH_WAITING",
            "Requested replication batch is incomplete; inspect its per-target state",
            batch_id=result["id"],
            state=result["state"],
            exit_status=self.exit_status,
        )


def index_options(parser):
    for flag, description in (
        (
            "hash-files",
            "Read eligible contents now and record SHA-256. Builds still hash their inputs.",
        ),
        (
            "cache-fingerprints",
            "Keep 32-byte leaf metadata fingerprints for repeated offline plans.",
        ),
        ("cache-extensions", "Keep extensions for repeated file type reports (built-in default)."),
    ):
        group = parser.add_mutually_exclusive_group()
        key = flag.replace("-", "_")
        group.add_argument(
            "--" + flag, dest=key, action="store_true", default=None, help=description
        )
        group.add_argument(
            "--no-" + flag,
            dest=key,
            action="store_false",
            help="Override a saved --" + flag + " default.",
        )


def plan_options(s):
    from . import planning

    s.add_argument("--minimum", type=bytes_value)
    s.add_argument("--target", type=bytes_value)
    s.add_argument("--maximum", type=bytes_value)
    s.add_argument(
        "--codec",
        choices=list(compression.PROFILES),
        help="New workspace default is PAX + Zstandard. Choose none for plain TAR.",
    )
    s.add_argument(
        "--level",
        type=int,
        help="0 stores uncompressed. Zstandard 1–22 (default 3, 20–22 use extra memory), gzip, XZ, 7z LZMA2 and ZIP Deflate 1–9 (default 6), bzip2 1–9 (default 9).",
    )
    s.add_argument(
        "--tar-format",
        choices=("pax", "ustar", "gnu"),
        help="Header format of TAR file payloads (default pax). GNU and USTAR store seconds, with nanoseconds in the recovery manifest. Directory metadata stays PAX.",
    )
    s.add_argument(
        "--outer-depth",
        type=int,
        help="Original folder levels outside packages (0 = flat, default 4). Actual paths must fit the medium.",
    )
    s.add_argument(
        "--group-depth",
        type=lambda value: 0 if value.lower() == "auto" else int(value),
        help="Prefer intact subtrees this many folders below the root (auto or 0 = automatic)",
    )
    flex = s.add_mutually_exclusive_group()
    flex.add_argument(
        "--flexibility",
        metavar="auto|PERCENT",
        type=lambda value: planning.AUTO_FLEXIBILITY if value.lower() == "auto" else int(value),
        help="Allow 0–100%% below minimum and above target, capped by maximum. Auto uses 10%%.",
    )
    flex.add_argument(
        "--target-slack",
        type=int,
        metavar="PERCENT",
        help="Change only the upper preference (0–100%% above target).",
    )
    s.add_argument(
        "--no-cache-mix",
        dest="cache_mix",
        action="store_false",
        default=None,
        help="Skip storing reusable file type totals for this plan",
    )
    s.add_argument("--keep-whole", type=aggregate_bytes)
    s.add_argument("--merge-below", type=aggregate_bytes)
    s.add_argument(
        "--text-minimum", type=aggregate_bytes, help="Minimum text bytes for automatic compression"
    )


def detail_depth(value):
    return "all" if value.lower() == "all" else int(value)


def _job_commands(sub):
    s = sub.add_parser("jobs", help="Submit, follow and control persistent local jobs")
    job_commands = s.add_subparsers(dest="job_command", required=True)
    command = job_commands.add_parser("list", help="List durable job history")
    command.add_argument(
        "--job-id",
        dest="job_ids",
        action="append",
        default=argparse.SUPPRESS,
        help="Select an exact ID instead of a history offset (repeat within the page limit)",
    )
    command.add_argument("--limit", type=int, default=100)
    command.add_argument("--offset", type=int, default=0)
    for name in ("show", "follow", "cancel", "pause", "resume", "retry", "reconcile"):
        command = job_commands.add_parser(name)
        command.add_argument("job_id")
        if name not in ("show", "follow"):
            command.add_argument(
                "--expected-generation",
                type=int,
                default=argparse.SUPPRESS,
                help="Require the control_generation shown for this job",
            )
            command.add_argument(
                "--expected-state",
                default=argparse.SUPPRESS,
                help="Require the observed state. QUEUED may already have started.",
            )
    command = job_commands.add_parser("events", help="Read a bounded lifecycle event page")
    command.add_argument("job_id")
    command.add_argument("--after", type=int, default=0)
    command.add_argument("--limit", type=int, default=100)
    command = job_commands.add_parser("submit", help="Persist an operation with frozen arguments")
    command.add_argument("action")
    command.add_argument("--arguments", required=True, help="JSON file with operation arguments")
    command.add_argument("--idempotency-key")
    command.add_argument("--yes", action="store_true", help="Approve fresh write preflight")
    command.add_argument("--run", action="store_true", help="Own and drain this workspace queue")
    command = job_commands.add_parser("run", help="Run the queue with one local coordinator")
    command.add_argument(
        "--watch", action="store_true", help="Stay available for newly queued jobs"
    )


def parser(*, jobs_only=False):
    p = argparse.ArgumentParser(
        prog="archivist",
        description="Scan -> plan -> build -> copy -> verify/restore. Offline by default. No source deletion.",
        epilog="Global options --workspace PATH, --yes, --json and --quiet may appear before or after the command. --yes approves the selected control workspace and current operation write targets.",
    )
    if not jobs_only:
        from . import __version__

        p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")
    if jobs_only:
        _job_commands(sub)
        return p
    s = sub.add_parser("operations", help="Inspect shared approval, queue and retry contracts")
    s.add_argument("name", nargs="?", help="Optional application operation name")
    s = sub.add_parser(
        "explain", help="Describe an operation without opening workspace, source, output or device"
    )
    s.add_argument("action", help="Shared Application action or lifecycle name")
    s.add_argument(
        "--arguments-json",
        default="{}",
        help="Inline JSON inputs; never a shell command or filename",
    )
    s.add_argument("--previous-digest", help="Mark changed material inputs as stale")
    s = sub.add_parser(
        "invoke", help="Run a complete copied intent through fresh ordinary approvals"
    )
    intent = s.add_mutually_exclusive_group(required=True)
    intent.add_argument("--intent-json", help="Versioned complete frozen intent JSON")
    intent.add_argument("--intent-file", help="Read a bounded UTF-8 frozen intent file")
    intent.add_argument(
        "--intent-base64", help="Base64 transport of the same JSON for legacy PowerShell"
    )
    s = sub.add_parser("export-intent", help="Save a fully resolved local operation to a new file")
    s.add_argument("action")
    s.add_argument("--arguments-json", default="{}")
    s.add_argument("--output", required=True)
    s = sub.add_parser(
        "sealed-copy-manifest",
        help="Hash the complete sealed disk-set object closure for manual duplication",
    )
    s.add_argument("bundle")
    s.add_argument("--output", required=True)
    archive = sub.add_parser(
        "archive", help="List, check or restore ordinary TAR, ZIP and non-solid 7z files"
    )
    commands = archive.add_subparsers(dest="archive_command", required=True)
    s = commands.add_parser(
        "open",
        help="List an ordinary plain or compressed TAR, ZIP or non-solid 7z without extracting",
    )
    s.add_argument("input", metavar="FILE")
    s.add_argument("--format", choices=("auto", "tar", "zip", "7z"), default="auto")
    s.add_argument("--limit", type=int, default=100, help="Up to 100 entries per page")
    s.add_argument("--cursor", help="Continue the same listing using its next_cursor")
    s = commands.add_parser(
        "verify", help="Read ordinary members and report observed SHA-256 hashes"
    )
    s.add_argument("input", metavar="FILE")
    s.add_argument("--format", choices=("auto", "tar", "zip", "7z"), default="auto")
    s.add_argument(
        "--member",
        dest="members",
        action="append",
        default=[],
        help="Exact file path from archive open. Repeat to select several. Omit for all.",
    )
    s.add_argument(
        "--expect-sha256", help="Require this previous listing and selected-content digest to match"
    )
    s = commands.add_parser("restore", help="Restore data only to a new folder after readback")
    s.add_argument("input", metavar="FILE")
    s.add_argument("--format", choices=("tar", "zip", "7z"), required=True)
    s.add_argument(
        "--member",
        dest="members",
        action="append",
        default=[],
        help="Exact listed file path. Omit to recover all.",
    )
    s.add_argument("--to", dest="output", required=True, help="New folder with an existing parent")
    s.add_argument(
        "--data-only", action="store_true", required=True, help="Accept loss of original metadata"
    )
    hp = sub.add_parser("handoff", help="Export, inspect and reconcile a complete portable plan")
    hs = hp.add_subparsers(dest="handoff_command", required=True)
    s = hs.add_parser("inspect", help="Read complete control evidence without a workspace")
    s.add_argument("input")
    s = hs.add_parser(
        "export", help="Export the full selected revision and membership, not payloads"
    )
    s.add_argument("plan_id")
    s.add_argument("--output", required=True)
    s.add_argument("--criteria-json", default="{}")
    s.add_argument(
        "--preservation", choices=list(preservation.PROFILES), default="logical-files-v1"
    )
    s.add_argument("--parity-percent", type=int, default=0)
    s.add_argument("--accept-exclusions", action="store_true")
    s = hs.add_parser("bind", help="Reobserve actual local sources and reconcile a new local plan")
    s.add_argument("input")
    s.add_argument("--bindings", required=True, help="Explicit receiving-host mapping JSON file")
    s.add_argument("--expected-digest", required=True, help="Digest reported by handoff inspect")
    s.add_argument("--accept-metadata-differences", action="store_true")
    s.add_argument("--accept-unhashed", action="store_true")
    s.add_argument("--staging", help="Optional explicit new build output")
    s.add_argument("--output", help="Optional new local build intent file (requires --staging)")
    source_policy = sub.add_parser(
        "source-media", help="Review explicit whole-source-media protection assignments"
    )
    source_commands = source_policy.add_subparsers(dest="source_media_command", required=True)
    source_commands.add_parser("show", help="Read the recorded protection policy")
    s = source_commands.add_parser(
        "set", help="Explicitly replace protected source assignments after current review"
    )
    targets = s.add_mutually_exclusive_group(required=True)
    targets.add_argument(
        "--source",
        dest="roots",
        action="append",
        help="Protected existing source directory; repeat for each medium",
    )
    targets.add_argument(
        "--clear",
        action="store_true",
        help="Explicitly remove all designations after current review",
    )
    s.add_argument("--revision", dest="expected_revision", required=True, type=int)
    history = sub.add_parser(
        "history", help="Review and export old progress detail before explicit compaction"
    )
    history_commands = history.add_subparsers(dest="history_command", required=True)
    for operation in ("review", "compact"):
        s = history_commands.add_parser(operation)
        s.add_argument(
            "--job",
            dest="job_ids",
            action="append",
            help="Completed/cancelled job ID; repeat up to 50 times",
        )
        s.add_argument("--keep-steps", type=int, default=100)
        s.add_argument(
            "--output",
            required=operation == "compact",
            help="New private JSONL export outside all working/source/archive roots",
        )
        if operation == "compact":
            s.add_argument("--yes", action="store_true")
    s = history_commands.add_parser("inspect", help="Read and verify a saved progress export")
    s.add_argument("path")
    settings = sub.add_parser("settings", help="Inspect or atomically change workspace defaults")
    setting_commands = settings.add_subparsers(dest="settings_command", required=True)
    setting_commands.add_parser("show", help="Show effective values, origins and revision")
    setting_commands.add_parser("schema", help="Show supported typed fields and defaults")
    s = setting_commands.add_parser("set", help="Save one or more KEY VALUE pairs atomically")
    s.add_argument("values", nargs="+")
    s.add_argument(
        "--revision", type=int, help="Reject a save unless this revision is still current"
    )
    s = setting_commands.add_parser("reset", help="Reset chosen keys or all workspace defaults")
    s.add_argument("keys", nargs="*")
    s.add_argument("--all", action="store_true")
    s.add_argument("--revision", type=int)
    s = setting_commands.add_parser("check", help="Explicit bounded optional-tool readiness check")
    s.add_argument("tool", choices=["everything"])
    s.add_argument("--root", help="Check this source's availability and bounded IPC query")
    s.add_argument("--es")
    s.add_argument("--instance")
    s = sub.add_parser(
        "survey",
        help="Count a mounted tree in RAM or summarise a saved scan. No source content reads.",
    )
    scope = s.add_mutually_exclusive_group(required=True)
    scope.add_argument("root", nargs="?", default=argparse.SUPPRESS)
    scope.add_argument("--snapshot", dest="snapshot_id", default=argparse.SUPPRESS)
    scope.add_argument(
        "--ram-project",
        dest="project",
        default=argparse.SUPPRESS,
        help="Summarise a retained plan in this shell",
    )
    s.add_argument(
        "--depth",
        type=detail_depth,
        default=1,
        help="Retain names this many listings deep, all, or 0 for totals only",
    )
    s.add_argument(
        "--no-mix", dest="mix", action="store_false", help="Skip classification and file mix totals"
    )
    s.add_argument("--cross-mounts", action="store_true")
    s.add_argument("--queue-bytes", type=bytes_value, default=argparse.SUPPRESS)
    s.add_argument(
        "--output",
        default=argparse.SUPPRESS,
        help="Write a new checked gzip report via a reviewed control workspace",
    )
    s = sub.add_parser(
        "scan", help="Record a source; filesystem traversal is the default on every OS"
    )
    s.add_argument("root", nargs="?")
    s.add_argument(
        "--filesystem-snapshot",
        dest="filesystem_snapshot_id",
        help="Scan an owned read-only filesystem snapshot",
    )
    s.add_argument("--label")
    s.add_argument("--source-id")
    s.add_argument("--backend", choices=["everything", "filesystem", "auto"])
    s.add_argument("--es")
    s.add_argument("--instance")
    s.add_argument("--timeout", type=int)
    s.add_argument(
        "--workspace-reserve",
        type=aggregate_bytes,
        help="Stop at this much free control space, e.g. 25GB",
    )
    s.add_argument(
        "--queue-bytes",
        type=bytes_value,
        default=argparse.SUPPRESS,
        help="Override automatic path memory before a filesystem scan spills into the workspace",
    )
    s.add_argument("--index-policy", choices=["report", "require-complete", "reconcile"])
    index_options(s)
    mounts = s.add_mutually_exclusive_group()
    mounts.add_argument("--cross-mounts", dest="cross_mounts", action="store_true", default=None)
    mounts.add_argument("--no-cross-mounts", dest="cross_mounts", action="store_false")
    s = sub.add_parser(
        "forecast",
        help="Estimate local space, output, memory and time without reading the source",
        description="Approximate a new scan by count, use a recorded population, or forecast the remaining steps for a plan or a complete build. Without a workspace, manual counts use built-in defaults.",
    )
    scope = s.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--files", type=int, help="Approximate file count, including zero-byte files"
    )
    scope.add_argument(
        "--snapshot", dest="snapshot_id", help="Model a rescan using recorded counts"
    )
    scope.add_argument("--plan", dest="plan_id", help="Stage, copy and recover this plan")
    scope.add_argument(
        "--ram-project",
        dest="project",
        default=argparse.SUPPRESS,
        help="Forecast the current temporary plan offline in this shell",
    )
    scope.add_argument("--build", dest="build_id", help="Copy and recover this complete build")
    s.add_argument("--directories", type=int, help="Directory count including root")
    s.add_argument(
        "--directory-name-bytes",
        type=int,
        help="Mean folder component length in UTF-8 bytes, excluding the root",
    )
    s.add_argument("--name-bytes", type=int, help="Mean filename component length in UTF-8 bytes")
    s.add_argument(
        "--extension-bytes",
        type=int,
        help="Mean lowercase suffix bytes across all files, counting missing suffixes as zero",
    )
    s.add_argument("--logical-bytes", type=aggregate_bytes, help="Total file data, e.g. 10TB")
    s.add_argument(
        "--archive-bytes", type=aggregate_bytes, help="Known or projected encoded package bytes"
    )
    s.add_argument("--rate", type=bytes_value, help="Effective bytes per second, e.g. 120MB")
    s.add_argument(
        "--ordinary",
        action="store_true",
        help="Check and restore an ordinary TAR/ZIP/7z population",
    )
    index_options(s)
    s = sub.add_parser("import-efu", help="Import a frozen Everything EFU/CSV export")
    s.add_argument("input")
    s.add_argument("--root", required=True)
    s.add_argument("--label")
    s = sub.add_parser("list", help="List recorded objects")
    s.add_argument(
        "kind",
        choices=[
            "sources",
            "scans",
            "plans",
            "destinations",
            "volumes",
            "builds",
            "replicas",
            "history",
        ],
    )
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("browse", help="Inspect direct children of a recorded directory")
    s.add_argument("snapshot_id")
    s.add_argument("--node-id", type=int)
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("types")
    s.add_argument("snapshot_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("scan-diff", help="Compare recorded observations of the same Source ID")
    s.add_argument("snapshot_id", help="Later observation")
    s.add_argument("target_snapshot_id", help="Earlier observation")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("issues")
    s.add_argument("snapshot_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("plan", help="Create an immutable directory-first proposal")
    s.add_argument("snapshots", nargs="+")
    s.add_argument("--label", default="Archive plan")
    s.add_argument(
        "--workspace-reserve",
        type=aggregate_bytes,
        help="Stop at this much free control space, e.g. 25GB",
    )
    plan_options(s)
    s = sub.add_parser(
        "ram-plan", help="Scan and plan once in RAM. Save a compressed project only on request."
    )
    s.add_argument("root")
    s.add_argument("--label", default="Archive plan")
    s.add_argument(
        "--ram-budget",
        type=bytes_value,
        default=argparse.SUPPRESS,
        help="Optional page ceiling for each RAM database. Defaults to current host headroom.",
    )
    s.add_argument(
        "--queue-bytes",
        type=bytes_value,
        default=argparse.SUPPRESS,
        help="Optional path queue ceiling. Automatically sized by default.",
    )
    s.add_argument("--cross-mounts", action="store_true")
    s.add_argument(
        "--output",
        default=argparse.SUPPRESS,
        help="Save this scan and plan to a new AP2 project (.ap2) via a reviewed control workspace",
    )
    plan_options(s)
    s.add_argument(
        "--retain",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Keep the project in the current interactive shell",
    )
    s.add_argument(
        "--no-disk-scratch",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Keep the uncompressed database image in additional memory during --output",
    )
    s.set_defaults(cache_mix=False)
    s = sub.add_parser("ram-current", help="Show this shell's retained proposal and ID")
    s = sub.add_parser(
        "ram-recoveries", help="List recent local saves and recoverable planning decisions"
    )
    s.add_argument("--before", default=argparse.SUPPRESS, help="Cursor from a previous page")
    s.set_defaults(recoveries=True)
    s = sub.add_parser(
        "ram-recover", help="Reopen a local save and reproduce its decisions in this shell"
    )
    s.add_argument("recover_job", metavar="JOB")
    s.add_argument(
        "--ram-budget",
        type=bytes_value,
        default=argparse.SUPPRESS,
        help="Per database page budget. Loading also needs memory for the saved image.",
    )
    s.set_defaults(retain=True)
    s = sub.add_parser(
        "ram-replan",
        help="Replan from the RAM scan with no source reads. Omitted settings carry forward.",
    )
    s.add_argument("project")
    s.add_argument("--label", default="Archive plan")
    plan_options(s)
    s = sub.add_parser(
        "ram-discard", help="Discard the named RAM project including unsaved proposals"
    )
    s.add_argument("project")
    s = sub.add_parser(
        "packages", help="List a saved plan or the temporary plan reference printed in the shell"
    )
    s.add_argument("plan_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("--query")
    s.add_argument("--kind", choices=["data", "directories"])
    s = sub.add_parser(
        "package-selection", help="Freeze exact package scope without client page expansion"
    )
    s.add_argument("plan_id")
    s.add_argument("--snapshot", dest="snapshot_ids", action="append")
    s.add_argument("--package", dest="package_ids", action="append")
    s.add_argument("--query")
    s.add_argument("--kind", choices=["data", "directories"])
    s = sub.add_parser("members")
    s.add_argument("plan_id")
    s.add_argument("package_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("edit", help="Revise compression, locks or group layout from JSON")
    s.add_argument("plan_id")
    s.add_argument(
        "--changes",
        required=True,
        help="JSON file with compression (packages, codec or level), codec_changes, merge and/or move, or a separate split or lock",
    )
    s = sub.add_parser("allocate", help="Read-only first-fit allocation")
    s.add_argument(
        "--freeze-selections",
        action="store_true",
        help="Retain exact group membership in the workspace and return compact copy handoffs",
    )
    s.add_argument("plan_id")
    s.add_argument("--selection", help="JSON file containing a frozen package-selection receipt")
    s.add_argument(
        "--media", required=True, help="JSON file listing id, capacity, reserve, occupied, max_file"
    )
    s.add_argument("--bundle", help="Use this checked build for measured encoded sizes")
    s.add_argument(
        "--preservation",
        choices=preservation.PROFILES,
        help="Estimate this profile; default uses the selected build profile or logical-files-v1",
    )
    s = sub.add_parser("batch", help="Plan and resume exact multi-target archive replication")
    batch_commands = s.add_subparsers(dest="batch_command", required=True)
    command = batch_commands.add_parser("plan")
    command.add_argument(
        "--copies",
        required=True,
        help="Complete connected allocation result or JSON list of copy requests",
    )
    command.add_argument("--label", default="Archive replication")
    command.add_argument("--purpose", choices=["duplicate", "migrate"], default="duplicate")
    for name in ("review", "copy"):
        command = batch_commands.add_parser(name)
        identity = command.add_mutually_exclusive_group(required=True)
        identity.add_argument("--manifest", help="JSON manifest or batch plan output")
        identity.add_argument("--batch-id", help="Continue a recorded immutable batch")
        if name == "copy":
            command.add_argument("--yes", action="store_true")
    for name in ("list", "show", "history", "cancel"):
        command = batch_commands.add_parser(name)
        if name != "list":
            command.add_argument("batch_id")
        if name in ("list", "history"):
            command.add_argument("--limit", type=int, default=100)
            command.add_argument("--offset", type=int, default=0)
    s = sub.add_parser(
        "catalogue", help="Adopt and inspect independently verified external archives"
    )
    catalogue_commands = s.add_subparsers(dest="catalogue_command", required=True)
    command = catalogue_commands.add_parser(
        "adopt", help="Fully read back before recording external archive evidence"
    )
    command.add_argument("bundle")
    command.add_argument("--label", default="")
    command.add_argument(
        "--catalogue-id", help="Reverify only this recorded catalogue, even after moving it"
    )
    command.add_argument(
        "--no-member-index",
        action="store_false",
        dest="index_members",
        help="Skip the offline filename cache, retaining package records only",
    )
    command = catalogue_commands.add_parser(
        "members", help="Find member names with the archive offline"
    )
    command.add_argument("catalogue_id")
    command.add_argument("--prefix", default="", help="Literal case-sensitive stored path prefix")
    command.add_argument("--after", default="", help="Continue from next_after")
    command.add_argument("--limit", type=int, default=100)
    command.add_argument("--query", help="Case-insensitive substring in the stored name or path")
    command.add_argument("--kind", choices=("file", "directory"))
    command.add_argument("--min-bytes", type=bytes_value)
    command.add_argument("--max-bytes", type=bytes_value)
    command.add_argument("--since", help="Modified on or after this UTC date (YYYY-MM-DD)")
    command.add_argument("--before", help="Modified before this UTC date (YYYY-MM-DD)")
    command.add_argument("--sha256", help="Full recorded file SHA-256")
    command = catalogue_commands.add_parser("list")
    command.add_argument("--limit", type=int, default=100)
    command.add_argument("--offset", type=int, default=0)
    command = catalogue_commands.add_parser("show")
    command.add_argument("catalogue_id")
    command = catalogue_commands.add_parser(
        "packages", help="Page cached package/object metadata without accessing media"
    )
    command.add_argument("catalogue_id")
    command.add_argument("--limit", type=int, default=100)
    command.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("artifact-locations", help="List previously verified package locations")
    s.add_argument("--plan-id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser(
        "register-artifacts", help="Verify an existing set before cataloguing its locations"
    )
    s.add_argument("bundle")
    s.add_argument("--packages", nargs="*")
    s = sub.add_parser(
        "allocate-collection", help="Fit measured packages from all available staging sets"
    )
    s.add_argument(
        "--freeze-selections",
        action="store_true",
        help="Retain exact staged-group membership for compact copy handoffs",
    )
    s.add_argument("plan_id")
    s.add_argument("--selection", help="JSON file containing a frozen package-selection receipt")
    s.add_argument(
        "--media",
        required=True,
        help="JSON array of byte budgets. With --freeze-selections, use destination_id alone in a row to measure a registered destination.",
    )
    s.add_argument("--preservation", choices=preservation.PROFILES)
    s = sub.add_parser("diff", help="Compare immutable plan memberships and encoding")
    s.add_argument("plan_id")
    s.add_argument("target_plan_id")
    s.add_argument("--limit", type=int, default=100)
    position = s.add_mutually_exclusive_group()
    position.add_argument(
        "--offset", type=int, default=0, help="Skip this many changes by scanning them"
    )
    position.add_argument(
        "--cursor", help="Continue using next_cursor from this ordered pair of plans"
    )
    s.add_argument(
        "--exact-total", action="store_true", help="Read all remaining changes for an exact total"
    )
    s = sub.add_parser(
        "revert", help="Create a new revision using an earlier plan; never mutate history"
    )
    s.add_argument("plan_id")
    s.add_argument("target_plan_id")
    s = sub.add_parser(
        "find", help="Search sealed archive manifests; outputs whole-package restore selection"
    )
    s.add_argument("bundle")
    s.add_argument("query")
    s.add_argument("--mode", choices=["substring", "subtree"], default="substring")
    s.add_argument("--kind", choices=["file", "directory"])
    s.add_argument("--min-bytes", type=bytes_value)
    s.add_argument("--max-bytes", type=bytes_value)
    s.add_argument(
        "--package", dest="package_ids", action="append", help="Restrict search to these packages"
    )
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser(
        "build", help="Build and decode-verify; resumes at verified package boundaries"
    )
    s.add_argument("plan_id")
    s.add_argument("--output", required=True)
    s.add_argument(
        "--from-archive",
        action="append",
        default=argparse.SUPPRESS,
        metavar="DIRECTORY",
        help="Regroup or re-encode from an accepted set. Repeat for partial sets from the same inventory, in priority order. Use disjoint file groups across plans. Four simultaneous archive decoders. Use --conversion-scratch for wider merges or repeated splits. No original file content reads.",
    )
    s.add_argument(
        "--conversion-scratch",
        type=bytes_value,
        default=argparse.SUPPRESS,
        metavar="SIZE",
        help="Allow this much uncompressed data in the workspace for archive inputs, for example 8GiB. Off by default. Use a private workspace. Released on last close.",
    )
    s.add_argument("--selection", help="JSON file containing a frozen package-selection receipt")
    s.add_argument("--package", dest="packages", action="append")
    s.add_argument("--accept-exclusions", action="store_true")
    s.add_argument(
        "--preservation",
        choices=preservation.PROFILES,
    )
    s.add_argument(
        "--parity-percent",
        type=int,
        help="Optional PAR2 redundancy percentage (0 disables it)",
    )
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("dest", help="Register an explicitly chosen destination directory")
    s.add_argument("path")
    s.add_argument("--label", required=True)
    s.add_argument("--yes", action="store_true", help="Approve this exact destination registration")
    s.add_argument("--kind", choices=["disk", "ltfs"], default="disk")
    s.add_argument("--capacity", type=aggregate_bytes)
    s.add_argument("--max-file", type=aggregate_bytes)
    s.add_argument("--reserve", type=aggregate_bytes, default=0)
    s.add_argument("--experimental", action="store_true")
    s.add_argument(
        "--media-id", help="Cartridge barcode or disk label, recorded in the medium marker"
    )
    s = sub.add_parser(
        "dest-repair", help="Review correction of an empty disk-kind registration on mounted LTFS"
    )
    s.add_argument("--destination", required=True)
    s.add_argument("--kind", choices=["ltfs"], default="ltfs")
    s.add_argument("--experimental", action="store_true")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("copy", help="Copy to a registered destination and read back")
    s.add_argument("bundle")
    s.add_argument(
        "--source-replica",
        dest="source_replica_id",
        help="Bind this input directory to a checked replica ID in this workspace",
    )
    s.add_argument("--selection", help="JSON file containing a frozen package-selection receipt")
    s.add_argument("--destination", required=True)
    s.add_argument("--package", dest="packages", action="append")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("verify", help="Verify receipts, encoded bytes and decoded contents")
    s.add_argument("bundle")
    s.add_argument("--package", dest="packages", action="append")
    s = sub.add_parser(
        "compare-source",
        help="Read current originals against an accepted staged build and save separate evidence",
    )
    s.add_argument("build_id", help="Recorded staging build ID from builds")
    s.add_argument(
        "--package",
        dest="packages",
        action="append",
        help="Limit to these staged packages. Repeat for more than one.",
    )
    s.add_argument(
        "--resume-from",
        help="Continue a stopped comparison using its operation ID and the same package selection",
    )
    s.add_argument(
        "--review-only",
        action="store_true",
        help="Show selected roots, seals and extra read estimates without reading original file contents",
    )
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("restore", help="Restore into a NEW directory; no silent merging/overwrite")
    s.add_argument("bundle")
    s.add_argument("--output", required=True)
    s.add_argument("--package", dest="packages", action="append")
    s.add_argument(
        "--member",
        dest="member_paths",
        action="append",
        help="Exact archive path or subtree including namespace. Repeat for more paths.",
    )
    s.add_argument("--permissions", action="store_true")
    s.add_argument(
        "--discard-xattrs",
        action="store_true",
        help="Explicitly accept loss of recorded user xattrs on this restore",
    )
    s.add_argument("--native-metadata", choices=recovery.NATIVE_POLICIES)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "collection-restore",
        help="Restore one collection across sealed sets into an owned new target",
    )
    s.add_argument("bundles", nargs="*", help="Currently attached archive-set roots")
    s.add_argument("--output")
    s.add_argument("--session", help="Continue this owned restore session")
    s.add_argument(
        "--catalogue-id",
        dest="catalogue_ids",
        action="append",
        help="Require the recorded catalogue's collection and immutable plan. Repeat for more sets.",
    )
    s.add_argument("--package", dest="packages", action="append")
    s.add_argument(
        "--member",
        dest="member_paths",
        action="append",
        help="Exact archive path or subtree including namespace. Repeat for more paths.",
    )
    s.add_argument("--permissions", action="store_true", default=None)
    s.add_argument("--discard-xattrs", action="store_true", default=None)
    s.add_argument("--native-metadata", choices=recovery.NATIVE_POLICIES, default=None)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "verify-replica", help="Record a new readback event, including reconnected media"
    )
    s.add_argument("replica_id")
    s.add_argument("--path", help="Current replica directory if its mount location changed")
    s.add_argument(
        "--kind", choices=["readback", "after_remount", "independent_readback"], default="readback"
    )
    s.add_argument(
        "--note", default="", help="Operator context; not inferred proof of a physical reload"
    )
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "finalize-replica", help="Read back an LTFS replica and explicitly sync its index"
    )
    s.add_argument("replica_id")
    s.add_argument("--path")
    s.add_argument("--adapter", choices=["ltfs-sync-xattr-v1"], default="ltfs-sync-xattr-v1")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "replica-detached", help="Record that the finalized LTFS filesystem is no longer mounted"
    )
    s.add_argument("replica_id")
    s = sub.add_parser(
        "volume-history", help="List attachments of a physical medium across mount changes"
    )
    s.add_argument("volume_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("replica-history", help="List separate replica verification events")
    s.add_argument("replica_id")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser("bind", help="Explicitly bind an imported source to its current root")
    s.add_argument("source_id")
    s.add_argument("root")
    s = sub.add_parser(
        "sample",
        help="Measure the planned setting within a read limit. Use --compare for common settings",
    )
    s.add_argument(
        "--review-only",
        action="store_true",
        help="Show read budget and methods without reading original files",
    )
    s.add_argument("plan_id")
    s.add_argument("package_id")
    s.add_argument(
        "--max-bytes",
        type=bytes_value,
        default=argparse.SUPPRESS,
        help="Override the automatic measurement allowance. The review shows the actual bytes.",
    )
    modes = s.add_mutually_exclusive_group()
    modes.add_argument(
        "--compare",
        action="store_true",
        help="Compare common settings and the planned recipe on the same bytes. Measure the whole package when it fits.",
    )
    modes.add_argument(
        "--planned",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Default. Test the planned setting and any requested trial. Measure the whole package when it fits, otherwise sample within the read and memory budgets.",
    )
    modes.add_argument(
        "--whole",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Measure the complete package with the planned recipe and optional comparison. Requires room for all data, names and headers within the read and memory budgets.",
    )
    s.add_argument(
        "--try-codec",
        choices=[c for c in compression.PROFILES if c != "auto"],
        help="Compare one additional method without changing the plan or reading the sample again",
    )
    s.add_argument(
        "--try-level", type=int, help="Trial level for --try-codec. Omit for that method's default"
    )
    s = sub.add_parser(
        "review", help="Review plan/media decisions and export a bounded JSON or HTML report"
    )
    s.add_argument("plan_id")
    s.add_argument("--media", help="Optional media JSON used by allocation")
    s.add_argument("--bundle")
    s.add_argument("--output", help="New report filename; omit to print the review")
    s.add_argument(
        "--yes", action="store_true", help="Approve workspace and any selected export target"
    )
    s.add_argument("--format", choices=["json", "html"], default="json")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument(
        "--preservation",
        default="logical-files-v1",
        choices=preservation.PROFILES,
    )
    s = sub.add_parser(
        "estimates", help="Show measured-history forecasts and conservative planning bounds"
    )
    s.add_argument("plan_id")
    s.add_argument(
        "--package",
        dest="package_id",
        default=argparse.SUPPRESS,
        help="Estimate only this package from the catalogue, without reading its source",
    )
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument(
        "--preservation",
        default="logical-files-v1",
        choices=preservation.PROFILES,
    )
    s = sub.add_parser(
        "duplicates", help="Report recorded content duplicates without changing archive membership"
    )
    s.add_argument("plan_id")
    s.add_argument(
        "--bundle", help="Use sealed manifests for files that were not hashed during scan"
    )
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("--member-limit", type=int, default=10)
    s = sub.add_parser(
        "calibrate", help="Verify a built set and record measured compression evidence"
    )
    s.add_argument("bundle")
    s = sub.add_parser(
        "health", help="Record a read-only health query for one explicitly named device"
    )
    s.add_argument("device")
    s.add_argument("--tool", choices=["smartctl", "sg_logs"], default="smartctl")
    s.add_argument("--tape", action="store_true")
    s.add_argument("--device-type", help="Optional smartctl device type")
    s.add_argument("--timeout", type=float, default=15)
    s = sub.add_parser("snapshot-create", help="Create one owned read-only Btrfs snapshot")
    s.add_argument("source")
    s.add_argument(
        "--output", required=True, help="New owned snapshot container on the same filesystem"
    )
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "snapshot-list", help="List managed filesystem snapshots and recorded states"
    )
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--offset", type=int, default=0)
    s = sub.add_parser(
        "snapshot-remove", help="Remove only an owned read-only snapshot after identity checks"
    )
    s.add_argument("snapshot_id")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "export", help="Save a checked AP2 project (.ap2) without source or archive payloads"
    )
    s.add_argument(
        "--no-disk-scratch",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Keep the database image in memory during --ram-project export",
    )
    s.add_argument(
        "--ram-project",
        dest="project",
        default=argparse.SUPPRESS,
        help="Save all proposals in this retained RAM project instead",
    )
    s.add_argument("output", help="New AP2 project filename, for example archive.ap2")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("export-inventory", help="Generate an optional full gzip JSONL listing")
    s.add_argument("snapshot_id")
    s.add_argument("output")
    s.add_argument(
        "--depth",
        type=detail_depth,
        default=argparse.SUPPRESS,
        help="Write a minimal summary instead of the full evidence listing",
    )
    s.add_argument("--no-mix", dest="mix", action="store_false", default=argparse.SUPPRESS)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("import", help="Continue a saved or in-memory project in a new workspace")
    scope = s.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "input",
        nargs="?",
        default=argparse.SUPPRESS,
        help="AP2 project (.ap2) or earlier .ap20 file",
    )
    scope.add_argument(
        "--ram-project",
        dest="project",
        default=argparse.SUPPRESS,
        help="Copy an open project from this shell without a separate file or rescan",
    )
    s.add_argument("--output", required=True)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "migrate-v13", help="Read-only migration of old scans and supported plan membership"
    )
    s.add_argument("input")
    for command in ("transport-plan", "transport-write"):
        s = sub.add_parser(
            command,
            help="Plan/write complete archive groups to explicit file-backed sequential volumes",
        )
        s.add_argument("--bundle", dest="bundles", action="append", required=True)
        s.add_argument(
            "--media",
            required=True,
            help="JSON list of id, path, native byte capacity and reserve for each NEW image",
        )
        if command == "transport-write":
            s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "transport-inspect",
        help="Read-only independent transport image verification and tail reconciliation",
    )
    s.add_argument("image")
    s.add_argument("--expected-volume")
    s = sub.add_parser(
        "transport-read",
        help="Extract and verify complete independent archive groups into a NEW directory",
    )
    s.add_argument("image")
    s.add_argument("--output", required=True)
    s.add_argument("--expected-volume")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "tape-inspect",
        help="Explicit native Linux st identity/readiness queries; does not read payloads or move tape",
    )
    s.add_argument("device")
    s = sub.add_parser(
        "tape-write",
        help="Experimental: write a verified image to an explicitly designated empty Linux st medium and read it back",
    )
    s.add_argument("image")
    s.add_argument("--device", required=True)
    s.add_argument("--expected-drive-serial", required=True)
    s.add_argument("--expected-medium-serial", required=True)
    s.add_argument("--blank-medium", action="store_true")
    s.add_argument("--experimental", action="store_true")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "tape-capture",
        help="Experimental: read native tape files into a new independently readable image",
    )
    s.add_argument("device")
    s.add_argument("--expected-drive-serial", required=True)
    s.add_argument("--expected-medium-serial", required=True)
    s.add_argument("--output", required=True)
    s.add_argument("--max-bytes", type=aggregate_bytes, required=True)
    s.add_argument("--expected-volume")
    s.add_argument("--rewind", action="store_true")
    s.add_argument("--experimental", action="store_true")
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "media-compatibility",
        help="Published operation-specific matrix; not attached-device qualification",
    )
    s.add_argument("--drive-generation", type=int, required=True)
    s.add_argument("--media-type", required=True)
    s.add_argument("--operation", default="write")
    s.add_argument("--recording-format", default="ltfs")
    sub.add_parser("doctor", help="Report runtime and actual tool availability")
    s = sub.add_parser("diagnostics", help="Inspect or export a bounded, redacted support report")
    s.add_argument("--yes", action="store_true")
    s.add_argument(
        "--job",
        dest="job_ids",
        action="append",
        help="Select a durable job ID; repeat up to 50 times",
    )
    s.add_argument(
        "--limit", type=int, default=20, help="Recent jobs (1–50), plus bounded active jobs"
    )
    s.add_argument(
        "--include-paths",
        action="store_true",
        help="Explicitly disclose bounded recorded filesystem paths; arguments and tokens stay excluded",
    )
    s.add_argument(
        "--output", help="Export JSON into a new file outside workspace/source/archive roots"
    )
    s = sub.add_parser(
        "inspect-storage",
        help="Read-only filesystem and capacity inspection; does not create a workspace",
    )
    s.add_argument("path")
    s.add_argument(
        "--role",
        choices=sorted(storage_capabilities.ROLES),
        default="source",
    )
    sub.add_parser("media-profiles", help="Show nominal native tape capacities; no device access")
    s = sub.add_parser(
        "build-resume", help="Review recorded build options without reading source disks"
    )
    s.add_argument("build_id")
    s = sub.add_parser(
        "build-rebind", help="Verify and explicitly reconnect a moved or remounted staging set"
    )
    s.add_argument("build_id")
    s.add_argument("--path", required=True)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser(
        "build-rebind-recover", help="Review and recover a pending reconnect after another remount"
    )
    s.add_argument("build_id")
    s.add_argument("--path", required=True)
    s.add_argument("--yes", action="store_true")
    sub.add_parser("status")
    s = sub.add_parser(
        "staging-retire", help="Review retirement, undo, or irreversible owned staging reclamation"
    )
    s.add_argument("build_id")
    s.add_argument("--action", choices=("retire", "undo", "reclaim"), default="retire")
    s.add_argument("--replica", dest="replica_ids", action="append")
    s.add_argument("--minimum-copies", type=int)
    s.add_argument("--yes", action="store_true")
    s = sub.add_parser("staging", help="Configure and execute retained multi-disk staging")
    stage_commands = s.add_subparsers(dest="staging_command", required=True)
    stage_commands.add_parser("list", help="List explicit staging pools")
    command = stage_commands.add_parser("save", help="Atomically save a pool definition JSON")
    command.add_argument("definition")
    command = stage_commands.add_parser("reservations", help="List durable space claims")
    command.add_argument("--pool-id")
    command.add_argument("--limit", type=int, default=100)
    command.add_argument("--offset", type=int, default=0)
    command = stage_commands.add_parser(
        "release", help="Release space claims without deleting archives"
    )
    command.add_argument("reservation_ids", nargs="+")
    for name in ("allocate", "build"):
        command = stage_commands.add_parser(name)
        command.add_argument("pool_id")
        command.add_argument("plan_id")
        command.add_argument(
            "--place",
            dest="assignments",
            nargs=2,
            action="append",
            metavar=("ARCHIVE", "DISK"),
            help="Keep this archive on this staging disk. Repeat for additional archives.",
        )
        command.add_argument("--packages", nargs="+")
        command.add_argument(
            "--selection", help="JSON file containing a frozen package-selection receipt"
        )
        command.add_argument("--preservation", choices=preservation.PROFILES)
        command.add_argument("--parity-percent", type=int)
        if name == "build":
            command.add_argument("--accept-exclusions", action="store_true")
            command.add_argument("--yes", action="store_true")
    _job_commands(sub)
    s = sub.add_parser("gui", help="Start the local browser interface")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument(
        "--yes", action="store_true", help="Approve this control workspace before opening the GUI"
    )
    sub.add_parser("shell", help="Small guided prompt; accepts the normal commands")
    return p


def _print_recovery(value):
    if value.get("recovery_gap"):
        print("Local recovery is unconfirmed. Save another copy to restart recovery history.")
    elif value.get("checkpoint"):
        print("Local recovery · ram-recover", value["checkpoint"]["job"])
    elif value.get("recovery_limit"):
        print("Recovery limit reached. Save a new copy to include this change.")


def print_result(value, machine=False):
    if machine:
        print(json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False))
        return
    if isinstance(value, dict) and value.get("state") == "WAITING_MEDIA" and "next_media" in value:
        target = value["next_media"]
        print("WAITING_MEDIA · output unpublished ·", value["missing_packages"], "packages needed")
        print("Collection", ascii(target["collection_id"]), "· plan", ascii(target["plan_id"]))
        if value.get("member_paths") or value.get("scope") == "SELECTED_PACKAGES":
            print("Only the requested selection and required metadata will be restored.")
        print(value["next_action"])
        if "through_package_id" in target:
            print("Missing interval", target["package_id"], "through", target["through_package_id"])
        if "source_namespace" in target:
            print("Source namespace", ascii(target["source_namespace"]))
        if "last_seen_root" in target:
            print("Last seen at", ascii(target["last_seen_root"]), "· recheck the attached set")
        print("Continue with --session", ascii(value["session"]))
        return
    if isinstance(value, dict) and isinstance(value.get("recoveries"), list):
        if not value["available"]:
            print("This runtime needs a disk import to reopen saved projects.")
        if value.get("deferred"):
            print("Free memory and retry to inspect deferred recovery jobs.")
            for job in value["deferred"]:
                print("Deferred", ascii(job))
        elif not value["recoveries"]:
            print("No saved RAM projects on this page.")
        for item in value["recoveries"]:
            print(
                item["job"],
                item["completed"],
                ascii(item["label"]),
                "·",
                item["changes"],
                "changes since save ·",
                ascii(item["path"]),
            )
        if value["before"]:
            print("Older entries · ram-recoveries --before", value["before"])
        if value["available"] and value["recoveries"]:
            print("In the interactive shell use ram-recover JOB to open a proposal.")
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistTrial/1":
        counts = value["plan"]["counts"]
        print(
            value["state"],
            "·",
            counts["files"],
            "files ·",
            counts["packages"],
            "packages ·",
            counts["logical_bytes"],
            "logical bytes",
        )
        print(
            "Budgeted archive bytes",
            value["planning_bytes"],
            "· SQLite bytes",
            value["database_bytes"],
        )
        print(
            "Source errors",
            counts["source_errors"],
            "· exclusions",
            counts["excluded_observations"],
            "· blocked packages",
            counts["blocked_packages"],
        )
        if value.get("retained"):
            print(
                "In RAM · current proposal",
                value["project"],
                "·",
                value["proposals"],
                "proposals · save before closing",
            )
            if value.get("plan_ref"):
                print("Use with packages, members, estimates, sample and edit ·", value["plan_ref"])
            _print_recovery(value)
        if value["saved"]:
            print(
                "Checked",
                ascii(value["export"]["path"]),
                "·",
                value["export"]["bytes"],
                "bytes · SHA-256",
                value["export"]["sha256"],
            )
        elif not value.get("retained"):
            print("Preview only. This RAM project has been discarded.")
        for row in value["packages"]:
            print(
                row["kind"],
                ascii(row["anchor"]),
                row["file_count"],
                "files",
                row["estimated_bytes"],
                "budgeted bytes",
            )
        if value["truncated"]:
            print("Showing the largest groups that fit in the preview.")
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistSummary/1":
        totals = value["totals"]
        print(
            value["state"],
            "·",
            totals["files"],
            "files ·",
            totals["directories"],
            "directories ·",
            totals["logical_bytes"],
            "logical bytes",
        )
        print(value["scope"], "Planning requires an exact scan.")
        print(
            "Depth",
            value["depth"],
            "· named files",
            value["named_files"],
            "· grouped files",
            value["summarised_files"],
        )
        if value["issues"]:
            print("Issues", value["issues"])
        for row in value.get("preview", []):
            print(row["record"], ascii(row["path"]), row.get("size", row.get("logical_bytes", "")))
        if value.get("truncated"):
            print("Preview limited. Use --output for every record.")
        if value.get("readback"):
            print(
                "Checked", ascii(value["path"]), value["bytes"], "bytes · SHA-256", value["sha256"]
            )
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistSourceComparison/1":
        print(
            "Current source comparison",
            value["build_id"],
            "generation",
            value["generation"],
            value["scope"],
        )
        print("Staged packages", value["selected_packages"], "of", value["available_packages"])
        if value.get("resume_from"):
            print("Continuation only. Previous observations are separate.", value["resume_from"])
        if "files_by_outcome" not in value:
            print(value["effect"])
            for source in value["sources"]:
                print(
                    ascii(source["root"]),
                    source["remaining_files"],
                    "files, up to",
                    source["remaining_logical_bytes"],
                    "bytes",
                )
            print("Total estimated original reads", value["estimated_source_bytes"], "bytes")
            print("Staged catalogue SHA-256", value["catalogue_sha256"])
        else:
            print(
                value["state"],
                value["operation_id"],
                value["source_bytes_read"],
                "source bytes read",
            )
            print(value["basis"])
            for key, n in value["files_by_outcome"].items():
                print(key, n, "files,", value["bytes_by_outcome"][key], "logical bytes")
            for row in value["examples"]:
                print(row["package_id"], row["node_id"], row["reason"], ascii(row["name"]))
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistOrdinaryContent/1":
        print(f"{value['files_hashed']} files read  {sizes(value['bytes_hashed'])}")
        print(value["integrity"])
        for row in value["hashes"]:
            print(row["observed_sha256"], ascii(row["path"]))
        if value["hashes_omitted"]:
            print("Further hashes omitted from this receipt:", value["hashes_omitted"])
        print("Listing and selected content SHA-256:", value["selection_sha256"])
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistOrdinaryListing/1":
        print(f"{value['dialect']}  {value['total']} entries  {sizes(value['logical_bytes'])}")
        print(value["integrity"])
        for row in value["entries"]:
            print(f"{row['kind']:10}  {row['bytes']:>16}  {ascii(row['path'])}")
        if value["next_cursor"]:
            print("Continue with --cursor " + value["next_cursor"])
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistResourceForecast/1":
        print(
            f"Estimate for {value['inputs']['files']:,} files and {value['inputs']['directories']:,} directories"
        )
        if "compression" in value:
            c = value["compression"]
            print(
                f"Projected archives {sizes(c['archive_projection_bytes'])}  Archive budget {sizes(c['archive_budget_bytes'])}"
            )
            print(
                f"Staging allowance {sizes(c['staging_allowance_bytes'])} before optional metadata, parity and reserves"
            )
            print("  ".join(f"{n} {key}" for key, n in c["evidence"].items()))
            tape = c["drive_scenarios"]
            print("Tape uses native capacity. No drive savings assumed.")
            if tape["text_only"]:
                print(
                    "If drive compression applies only to stored text",
                    sizes(tape["stored_payload_bytes"]["text"]),
                )
                for case in tape["text_only"]:
                    print(
                        f"  {case['ratio']:g}×  {sizes(case['archive_bytes'])} projected archive data"
                    )
                print("Illustrations only. Drive behaviour and tape overhead are unmeasured.")
        if "settled_control_bytes" in value:
            print(
                f"Estimated scan cost per file {value['file_row_budget_bytes']:,} B plus folders and fixed costs"
            )
            for phase, parts in value["index_breakdown"].items():
                print(phase.capitalize() + " estimate")
                for row in parts:
                    print(f"  {row['label']}  {row['bytes']:,} B")
            print("Settled control after one plan", sizes(value["settled_control_bytes"]))
            print("Working allowance", sizes(value["working_allowance_bytes"]))
            print("Illustrative grouping costs with the same file and folder inventory")
            for scenario in value["membership_scenarios"]:
                print(
                    f"  {scenario['assumed_files_per_row']:,} files per row · "
                    f"{scenario['ownership_rows']:,} rows · "
                    f"{sizes(scenario['settled_control_bytes'])} settled · "
                    f"{sizes(scenario['working_allowance_bytes'])} working"
                )
            for scenario in value.get("alternating_scenarios", ()):
                print(
                    f"  {scenario['alternating_owners']} alternating owners · "
                    f"{scenario['bitmap_rows']:,} bitmap rows + {scenario['tail_rows']:,} tail rows · "
                    f"{sizes(scenario['settled_control_bytes'])} settled · "
                    f"{sizes(scenario['working_allowance_bytes'])} working"
                )
            reads = value["source_reads"]
            amount = reads["bytes_through_build"]
            print(
                "Source payload passes through staging",
                reads["payload_passes_through_build"],
                sizes(amount) if amount is not None else "unknown bytes",
            )
            print(
                "Content baseline", reads["baseline"], "· archive verification needs 0 source bytes"
            )
            extra = reads["extra_pass_seconds"]
            print(
                "One extra source pass for scan hashing",
                f"{extra[0]:,.2f}–{extra[1]:,.2f} s" if extra else "unknown duration",
                "(included)" if reads["baseline"] == "scan" else "(off)",
            )
            print(
                "A later source comparison would reread current files. It cannot reconstruct earlier contents."
            )
            if "free_bytes" in value:
                print(
                    "Available",
                    sizes(value["free_bytes"]),
                    "Reserve",
                    sizes(value["reserve_bytes"]),
                )
        for step in value["steps"]:
            times = step["seconds"]
            time_text = f"{times[0]:,.2f}–{times[1]:,.2f} s" if times else "unknown duration"
            ram = step["reference_rss_bytes"]
            print(
                step["title"],
                time_text,
                f"reference RAM {ram[0] // 1000000}–{ram[1] // 1000000} MB"
                if ram
                else "RAM unknown",
            )
            for key, label in (("control_bytes", "control"), ("output_bytes", "output")):
                restore = step["operation"] in ("restore", "archive_restore")
                if step[key] != 0 or (restore and key == "output_bytes"):
                    print("  " + label, sizes(step[key]) if step[key] is not None else "unmodelled")
            print("  " + step["reads"])
        for note in value["notes"]:
            print(note)
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistSample/2":
        print(
            ("Whole package · " if value.get("whole") else "Partial sample · ")
            + f"{sizes(value['sample_bytes'])} of {sizes(value['logical_bytes'])} from {value['sampled_files']} of {value['total_files']} files"
        )
        if value.get("plan_ref"):
            print("In RAM · current project", value["project"], "· plan", value["plan_ref"])
            _print_recovery(value)
            if not (value.get("recovery_limit") or value.get("recovery_gap")):
                print("Save a new copy to keep these measurements with the project.")
        choice = value["recommendation"]
        if choice:
            print(f"Suggested {choice['codec']}:{choice['level']}  {choice['criterion']}")
        for row in sorted(value["results"], key=lambda row: row["forecast_encoded_bytes"]):
            print(
                f"{row['codec']}:{row['level']}  projected={sizes(row['forecast_encoded_bytes'])}  "
                f"no further savings={sizes(row['no_further_savings_bytes'])}  sample={sizes(row['output_bytes'])}  encode={row['encode_seconds']:.4f}s  decode={row['decode_seconds']:.4f}s"
                + ("  planned" if row["planned"] else "")
                + ("  trial" if row["trial"] else "")
            )
            if row.get("shared_history_adjustment_bytes"):
                print(
                    f"  Straight ratio projection {sizes(row['linear_forecast_bytes'])}. Combined and split trials indicate repeated data."
                )
        print(value["basis"])
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistEstimates/1":
        for row in value["rows"]:
            print(
                f"{row['package_id']}  {row['codec']}:{row['level']}  {row['basis']:10}  "
                f"forecast={sizes(row['forecast_encoded_bytes'])}  archive budget={sizes(row['estimated_artifact_bytes'])}  samples={row['sample_count']}"
            )
            if row.get("shared_history_adjustment_bytes"):
                print(
                    f"  Straight ratio projection {sizes(row['linear_forecast_bytes'])}. No further savings {sizes(row['no_further_savings_bytes'])}."
                )
            if "forecast_check" in row:
                check = row["forecast_check"]
                delta = check["actual_minus_projected_bytes"]
                print(
                    f"  Prior {check['basis']} projection {sizes(check['projected_bytes'])}  verified {sizes(check['actual_bytes'])}  difference {delta:+,} B"
                )
            if "observed_projection_bytes" in row:
                low, high = row["observed_projection_bytes"]
                print(f"  Observed projection: {sizes(low)} to {sizes(high)}")
            print("  " + row["reason"])
        print(f"Displayed {len(value['rows'])}; total {value['total']}.")
        print(value["uncertainty"] + ". " + value["allocation_policy"] + ".")
        return
    if isinstance(value, dict) and value.get("format") == "ArchivistDuplicates/1":
        coverage = value["coverage"]
        print(
            f"Recorded hash coverage: {coverage['hashed_files']:,}/{coverage['files']:,} files; {coverage['missing_hashes']:,} missing hashes."
        )
        for row in value["groups"]:
            print(
                f"{row['sha256']}  {sizes(row['size'])}  {row['copies']} copies across {row['package_count']} packages"
            )
            for member in row["members"]:
                print(
                    "  "
                    + member["package_id"]
                    + "  "
                    + json.dumps(member["path"], ensure_ascii=False)
                )
            if row["members_omitted"]:
                print(f"  {row['members_omitted']} more members omitted from this page.")
        print(f"Displayed {len(value['groups'])}; duplicate groups {value['total']}.")
        print(value["interpretation"])
        return
    if isinstance(value, dict) and value.get("scope") == "CATALOGUE_SEARCH":
        for row in value["rows"]:
            print(
                f"{row['package_id']}  {row['kind']:9}  {sizes(row['size']):32}  {json.dumps(row['path'], ensure_ascii=False)}"
            )
        print(f"Displayed {len(value['rows'])}; matching members {value['total']}.")
        print("Whole-package selection:", " ".join(value["package_ids"]) or "(none)")
        print("Directory metadata:", value.get("metadata_completeness", "unknown"))
        summary = value.get("selection_summary")
        if summary:
            print("Selection summary:", json.dumps(summary, ensure_ascii=False, sort_keys=True))
        if value.get("missing_tools"):
            print("Missing recovery tools:", ", ".join(value["missing_tools"]))
        if value.get("missing_metadata_package_ids"):
            print("Missing metadata packages:", " ".join(value["missing_metadata_package_ids"]))
        print("Manifest lookup only; payload contents have not been verified by this search.")
        print(value["restore_scope"])
        return
    if isinstance(value, dict) and "before_plan" in value and "after_plan" in value:
        print("Compare", value["before_plan"], "→", value["after_plan"])
        for change in value.get("lock_changes", []):
            print(
                "Locked" if change["locked"] else "Unlocked",
                change["total"],
                "·",
                ", ".join(change["examples"]),
            )
        for row in value["rows"]:
            before = (
                f"{row['before_package'] or '-'} {row['before_codec'] or '-'}:{row['before_level']}"
            )
            after = (
                f"{row['after_package'] or '-'} {row['after_codec'] or '-'}:{row['after_level']}"
            )
            print(
                f"{row['change']:17} {before} → {after}  {json.dumps(row['path'], ensure_ascii=False)}"
            )
        total = value["total"] if value["total"] is not None else "not counted"
        print(f"Displayed {len(value['rows'])} changes. Total {total}.")
        if value.get("next_cursor"):
            print("Continue with --cursor " + value["next_cursor"])
        return
    if isinstance(value, list):
        if not value:
            print("(none)")
            return
        for row in value:
            fields = []
            for k in ("id", "state", "backend", "label", "name", "path", "root"):
                if row.get(k) is not None:
                    fields.append(f"{k}={json.dumps(row[k], ensure_ascii=False)}")
            counts = row.get("counts")
            if isinstance(counts, dict):
                fields.append(
                    f"files={counts.get('files', counts.get('eligible_files', '?')):,}"
                    if isinstance(counts.get("files", counts.get("eligible_files")), int)
                    else ""
                )
            print("  ".join(fields) if fields else json.dumps(row, ensure_ascii=False))
        return
    if (
        isinstance(value, dict)
        and "rows" in value
        and all(
            isinstance(row, dict) and any(key in row for key in ("path", "name", "extension"))
            for row in value["rows"]
        )
    ):
        for row in value["rows"]:
            n = (
                row.get("total_bytes", 0)
                if row.get("kind") == "directory"
                else row.get("size", row.get("bytes", 0))
            )
            print(
                f"{str(row.get('id', '')):>9}  {row.get('kind', row.get('extension', '')):10}  {sizes(n):32}  {json.dumps(row.get('path', row.get('name', row.get('extension', ''))), ensure_ascii=False)}"
            )
        print(f"Displayed {len(value['rows'])}; total {value.get('total', '?')}.")
        return
    if (
        isinstance(value, dict)
        and isinstance(value.get("packages"), list)
        and value["packages"]
        and all(
            isinstance(row, dict)
            and {"id", "status", "codec", "logical_bytes", "file_count", "reason", "anchor"}
            <= row.keys()
            for row in value["packages"]
        )
    ):
        for row in value["packages"]:
            print(
                f"{row['id']}  {row['status']:9} {row['codec']:5} {sizes(row['logical_bytes']):32} {row['file_count']:8,} files  {row['reason']}  {row['anchor']}"
            )
            if row.get("locked"):
                print("  Locked · membership and encoding")
            if row["id"] in value.get("layout", {}):
                print("  " + value["layout"][row["id"]])
        print(
            "Plan:", value.get("plan", {}).get("id", ""), "total packages:", value.get("total", "?")
        )
        return
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def _workspace_review_summary(review):
    """Read-only summary of the selected storage; exact record remains available."""

    def visible(value):
        # Preserve paths and controls literally in a terminal without executing escapes.
        return json.dumps(value, ensure_ascii=True)

    storage = review.get("storage_inspection", {})
    filesystem = storage.get("filesystem", {})
    free = storage.get("free_bytes")
    print("\nReview control workspace", file=sys.stderr)
    print("  Directory: " + visible(review["workspace"]), file=sys.stderr)
    print("  Scope: " + review["scope"], file=sys.stderr)
    print(
        "  Filesystem: "
        + (filesystem.get("name") or "Unknown")
        + " | Available: "
        + (sizes(free) if free is not None else "Unknown"),
        file=sys.stderr,
    )
    for target in review.get("write_targets", []):
        state = {True: "Read-only", False: "Not mounted read-only"}.get(
            target.get("read_only"), "Unknown"
        )
        print(
            "  Target: "
            + visible(target["path"])
            + " | "
            + state
            + " | Existing anchor: "
            + visible(target.get("anchor")),
            file=sys.stderr,
        )
        print("    " + target["scope"], file=sys.stderr)
    protected = review.get("source_protection", {}).get("assignments", [])
    print(f"  Protected original media: {len(protected)} explicit root(s)", file=sys.stderr)
    for item in protected:
        print("    " + visible(item["root"]), file=sys.stderr)
    for warning in storage.get("warnings", []):
        print("  " + visible(warning["message"]), file=sys.stderr)
    print(
        "  This approves only control storage. Other writes need separate approval.",
        file=sys.stderr,
    )
    print("  Operating-system and hardware write protection are unchanged.", file=sys.stderr)


def _prompt(message):
    """Keep machine-result stdout clean even with a terminal on stdin."""
    print(message, end="", file=sys.stderr, flush=True)
    return input().strip()


def _print_review(review, machine=False):
    if machine:
        print(json.dumps(review, ensure_ascii=True, indent=2, allow_nan=False), file=sys.stderr)
    else:
        with contextlib.redirect_stdout(sys.stderr):
            print_result(review)


def approve_workspace(workspace, yes=False, protected_sources=None, *, machine=False):
    """Review without creating files; the constructor validates the accepted identity."""
    review = workspace_access.review_workspace(
        workspace,
        **({"protected_sources": protected_sources} if protected_sources is not None else {}),
    )
    if not yes:
        interactive = sys.stdin.isatty()
        if machine or not interactive:
            print(json.dumps(review, ensure_ascii=True, indent=2), file=sys.stderr)
        else:
            _workspace_review_summary(review)
        require(
            interactive,
            "WORKSPACE_APPROVAL_REQUIRED",
            "Opening the control workspace can write its database, locks and job evidence. "
            "Choose --workspace PATH and use --yes after reviewing that path, or launch gui to review it in the browser.",
        )
        prompt = "Approve writes to this control workspace for this session? Type YES"
        if not machine:
            prompt += ", DETAILS for the exact record, or anything else to cancel"
        answer = _prompt(prompt + ": ")
        while not machine and answer == "DETAILS":
            print(json.dumps(review, ensure_ascii=True, indent=2), file=sys.stderr)
            answer = _prompt(prompt + ": ")
        require(
            answer == "YES",
            "NOT_APPROVED",
            "Control workspace was not opened; no write performed",
        )
    return review["approval"]


def _require_intent_policy(intent, workspace):
    expected = intent["source_policy"]
    if expected is not None:
        current = source_media.read(workspace)
        require(
            current["revision"] == expected["revision"] and digest(current) == expected["digest"],
            "INTENT_PROTECTION",
            "Source protection policy changed; generate and review a fresh invocation",
        )


def _batch_input(path):
    from . import intent_files, resources

    raw = intent_files.read_regular(
        Path(path), resources.window(fresh=True).queue, code="BATCH_LIMIT"
    )
    return parse_json(raw.decode("utf-8-sig"))


def execute(argv, *, session_app=None):
    global_parser = argparse.ArgumentParser(add_help=False)
    global_parser.add_argument("--workspace")
    global_parser.add_argument(
        "--protect-source",
        dest="protected_sources",
        action="append",
        help="Explicit source-media designation before first control write; repeat for each source",
    )
    global_parser.add_argument("--json", action="store_true")
    global_parser.add_argument("--quiet", action="store_true")
    global_parser.add_argument("--yes", action="store_true")
    global_parser.add_argument(
        "--progress-jsonl",
        action="store_true",
        help="Write bounded JSONL progress to stderr; final result uses stdout",
    )
    global_args, remaining = global_parser.parse_known_args(argv)
    # After global options, only a literal jobs command can use this subset.
    # Help and every other command still use the complete parser.
    p = parser(jobs_only=remaining[:1] == ["jobs"])
    args = vars(p.parse_args(remaining))
    command = args.pop("command")
    if command == "build" and len(args.get("from_archive", ())) == 1:
        args["from_archive"] = args["from_archive"][0]
    explicit_yes = bool(global_args.yes or args.get("yes", False))
    if "yes" in args:
        args["yes"] = explicit_yes
    if command is None:
        if sys.stdin.isatty():
            command = "shell"
        else:
            p.print_help()
            return
    # Keep observer and stop commands independent of the archive writer and
    # transport modules. They must stay usable while a worker holds SQLite.
    if command in ("explain", "invoke", "handoff", "export-intent"):
        from . import operation_explanation
    if command == "explain":
        from .application import Application

        arguments = operation_explanation.parse_arguments(args["arguments_json"])
        result = Application.describe_unopened(
            args["action"],
            arguments,
            workspace=global_args.workspace,
            previous_digest=args.get("previous_digest"),
            protected_sources=global_args.protected_sources,
        )
        print_result(result, global_args.json)
        return result
    frozen_intent = None
    if command == "invoke":
        from . import intent_files

        frozen_intent = (
            intent_files.read(args["intent_file"])
            if args["intent_file"] is not None
            else operation_explanation.parse_intent(
                args["intent_base64"] if args["intent_base64"] is not None else args["intent_json"],
                encoded=args["intent_base64"] is not None,
            )
        )
        require(
            global_args.workspace is None
            or os.path.abspath(global_args.workspace) == frozen_intent["workspace"],
            "INTENT_WORKSPACE",
            "The selected workspace differs from the copied intent",
        )
        global_args.workspace = frozen_intent["workspace"]
        protected = frozen_intent["protected_sources"]
        require(
            global_args.protected_sources is None or global_args.protected_sources == protected,
            "INTENT_PROTECTION",
            "Explicit source assignments differ from the copied intent",
        )
        global_args.protected_sources = (
            protected if protected or frozen_intent["source_policy"] is not None else None
        )
        # A policy mismatch already known here must not create control files.
        _require_intent_policy(frozen_intent, global_args.workspace)
    if command == "archive":
        from .application import Application
        from . import ordinary

        method = args.pop("archive_command")
        if method == "restore":
            command = "archive_restore"
        else:
            with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
                result = (
                    Application.archive_open(args, progress)
                    if method == "open"
                    else ordinary.verify(args, progress)
                )
            print_result(result, global_args.json)
            return result
    if command == "handoff":
        from . import handoff, intent_files

        method = args.pop("handoff_command")
        if method == "inspect":
            with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
                result = handoff.inspect(args["input"], progress)
            print_result(result, global_args.json)
            return result
        if method == "export":
            args["criteria"] = operation_explanation.parse_arguments(args.pop("criteria_json"))
            command = "handoff_export"
        else:
            require(
                global_args.workspace,
                "HANDOFF_WORKSPACE",
                "Choose an explicit receiving control workspace",
            )
            require(
                bool(args["staging"]) == bool(args["output"]),
                "HANDOFF_ARGUMENTS",
                "Choose both an explicit staging output and new intent file, or neither",
            )
            require(
                global_args.protected_sources is None,
                "HANDOFF_PROTECTION",
                "Declare receiving source designations in the reviewed bindings, not a second CLI flag",
            )
            raw = intent_files.read_regular(args["bindings"], 128 * 1024, code="HANDOFF_BINDINGS")
            args["bindings"] = operation_explanation.parse_arguments(raw.decode("utf-8"))
            with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
                inspected, mapped, roots = handoff.prepare_bind(
                    args["input"],
                    args["bindings"],
                    global_args.workspace,
                    progress,
                    args["expected_digest"],
                )
            require(
                inspected["header"]["plan"]["state"] != "BLOCKED"
                and inspected["header"]["options"]["preservation"] == "logical-files-v1",
                "HANDOFF_BLOCKED",
                "Resolve blocked plan or unsupported cross-host profile before opening control storage",
            )
            if roots and source_media.read(global_args.workspace) == source_media.empty():
                global_args.protected_sources = roots
            if args["staging"]:
                # All potential output roles must pass current separation before
                # this receiving operation opens or creates control storage.
                from .util import disjoint, no_links

                workspace = no_links(Path(global_args.workspace), missing_ok=True)
                chosen = no_links(Path(args["staging"]), missing_ok=True)
                target = no_links(Path(args["output"]), missing_ok=True)
                require(
                    chosen != target
                    and disjoint(chosen, target)
                    and not chosen.exists()
                    and not target.exists()
                    and target.parent.is_dir(),
                    "HANDOFF_TARGET",
                    "Choose distinct new build and intent outputs under reviewed storage",
                )
                for root in list(mapped.values()) + roots + [inspected["path"], str(workspace)]:
                    require(
                        disjoint(chosen, Path(root)) and disjoint(target, Path(root)),
                        "HANDOFF_PROTECTION",
                        "Outputs must not overlap any input or control storage",
                        input=root,
                    )
                bound = source_media.bootstrap(workspace, global_args.protected_sources)
                source_media.require_targets(
                    [
                        {"path": str(chosen), "role": "staging"},
                        {"path": str(target), "role": "export"},
                    ],
                    bound["policy"],
                )
            command = "handoff_bind"
    if (
        command == "forecast"
        and args.get("files") is not None
        and session_app is None
        and global_args.workspace is None
    ):
        from . import forecast

        result = forecast.evaluate(None, args)
        print_result(result, global_args.json)
        return result
    if (
        command in ("ram-current", "ram-replan", "ram-discard")
        or operations.temporary_ref(args.get("plan_id"))
        or operations.temporary_ref(args.get("target_plan_id"))
        or "project" in args
        or args.get("retain")
    ):
        require(
            session_app is not None,
            "RAM_SESSION",
            "Use these RAM project options inside the interactive shell",
        )
    if command in ("plan", "ram-plan", "ram-replan"):
        names = (
            "minimum",
            "target",
            "maximum",
            "codec",
            "level",
            "tar_format",
            "outer_depth",
            "group_depth",
            "target_slack",
            "cache_mix",
            "keep_whole",
            "merge_below",
            "text_minimum",
        )
        flex = args.pop("flexibility")
        policy = {}
        policy.update(
            (key, value) for key, value in ((k, args.pop(k)) for k in names) if value is not None
        )
        if flex is not None:
            policy.update(target_slack=flex, minimum_slack=flex)
        args["policy"] = policy
    if command in ("survey", "ram-plan"):
        is_trial = command == "ram-plan"
        if "root" in args and global_args.workspace is not None:
            from .util import disjoint, no_links

            require(
                disjoint(
                    no_links(Path(args["root"])),
                    no_links(Path(global_args.workspace), missing_ok=True),
                ),
                "SOURCE_WORKSPACE",
                "Choose a control workspace outside the source",
            )
        if "output" in args:
            command = "export" if is_trial else "export_inventory"
        elif "root" in args and session_app is None and global_args.workspace is None:
            from .application import Application

            with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
                run = Application.trial_plan if is_trial else Application.survey_source
                result = run(args, progress)
            print_result(result, global_args.json)
            return result
        elif is_trial:
            command = "ram_plan"
    if command == "doctor":
        from .application import diagnose_runtime

        result = diagnose_runtime(global_args.workspace)
        print_result(result, global_args.json)
        return result
    if command in ("inspect-storage", "media-profiles"):
        result = (
            storage_capabilities.inspect_path(args["path"], role=args["role"])
            if command == "inspect-storage"
            else media_profiles.profiles()
        )
        print_result(result, global_args.json)
        return result
    if session_app is not None and (
        global_args.workspace is None
        or os.path.abspath(global_args.workspace) != str(session_app.workspace)
        or global_args.protected_sources is not None
    ):
        session_app = None
    if command == "gui" and not explicit_yes and session_app is None:
        from .desktop import launch

        return launch(
            global_args.workspace,
            protected_sources=global_args.protected_sources,
            port=args["port"],
            open_browser=not args["no_browser"],
        )
    if command == "jobs" and args["job_command"] in ("pause", "cancel"):
        approval = approve_workspace(
            global_args.workspace,
            explicit_yes,
            global_args.protected_sources,
            machine=global_args.json,
        )
        from .jobs import control_options, request_job_control

        result = request_job_control(
            global_args.workspace,
            args["job_id"],
            args["job_command"],
            workspace_approval=approval,
            **control_options(args),
        )
        print_result(result, global_args.json)
        return result
    if command == "jobs" and args["job_command"] in ("show", "follow", "events"):
        from .jobs import JobObserver

        approval = approve_workspace(
            global_args.workspace,
            explicit_yes,
            global_args.protected_sources,
            machine=global_args.json,
        )
        app = JobObserver(global_args.workspace, workspace_approval=approval)
    elif session_app is not None:
        app = session_app
    else:
        approval = approve_workspace(
            global_args.workspace,
            explicit_yes,
            global_args.protected_sources,
            machine=global_args.json,
        )
        from .application import Application

        app = Application(
            global_args.workspace,
            workspace_approval=approval,
            **(
                {"protected_sources": global_args.protected_sources}
                if global_args.protected_sources is not None
                else {}
            ),
        )
    if command == "invoke":
        command, arguments = frozen_intent["action"], frozen_intent["arguments"]
        _require_intent_policy(frozen_intent, app.workspace)
        # No presentation text is evaluated, and no approval comes from the
        # copied document. This is the same reviewed Application dispatch used
        # by ordinary CLI commands and HTTP, with every effective value frozen.
        with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
            preparation = operations.approval_action(command)
            if preparation:
                review = app.call(preparation, arguments, progress)
                if not explicit_yes:
                    _print_review(review, global_args.json)
                    require(
                        sys.stdin.isatty(),
                        "CONFIRMATION",
                        "Review the copied operation and approve its current write targets",
                    )
                    require(
                        _prompt("Type YES to execute this exact operation: ") == "YES",
                        "NOT_APPROVED",
                        "No write performed",
                    )
                arguments = {**arguments, "approval": review["approval"]}
            result = app.call(command, arguments, progress)
        print_result(result, global_args.json)
        if command == "batch_copy" and result.get("execution_state") == "WAITING":
            raise BatchOutcome(result)
        return result
    if command == "handoff_bind":
        staging = args.pop("staging")
        intent_output = args.pop("output")
        args = app.resolve_arguments(command, args)
        with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
            review = app.call("preflight_handoff_bind", args, progress)
            if not explicit_yes:
                _print_review(review, global_args.json)
                require(
                    sys.stdin.isatty()
                    and _prompt("Type YES to reconcile and scan current sources: ") == "YES",
                    "NOT_APPROVED",
                    "No receiving scan was started",
                )
            result = app.call("handoff_bind", {**args, "approval": review["approval"]}, progress)
            if staging:
                build_args = {**result["build_arguments"], "output": str(Path(staging).absolute())}
                app.call("preflight_build", build_args, progress)
                explanation = app.describe_operation("build", build_args)
                require(
                    explanation["command"]["file_exportable"],
                    "INTENT_INCOMPLETE",
                    "The new local build is not fully resolved",
                )
                exp = {"output": intent_output, "intent": explanation["command"]["decoded_intent"]}
                exp_review = app.call("preflight_export_intent", exp, progress)
                if not explicit_yes:
                    _print_review(exp_review, global_args.json)
                    require(
                        sys.stdin.isatty()
                        and _prompt("Type YES to save the new local build intent: ") == "YES",
                        "NOT_APPROVED",
                        "The local plan remains saved; no operation file was exported",
                    )
                result["build_intent"] = app.call(
                    "export_intent", {**exp, "approval": exp_review["approval"]}, progress
                )
        print_result(result, global_args.json)
        return result
    if command == "export-intent":
        report = app.describe_operation(
            args["action"], operation_explanation.parse_arguments(args["arguments_json"])
        )
        require(
            report["command"]["file_exportable"],
            "INTENT_INCOMPLETE",
            "Resolve all inputs before saving the operation",
            blockers=report["blockers"],
        )
        command, args = (
            "export_intent",
            {"output": args["output"], "intent": report["command"]["decoded_intent"]},
        )
    if command == "source-media":
        if args.pop("source_media_command") == "show":
            command, args = "source_media", {}
        else:
            command = "source_media_update"
            if args.pop("clear", False):
                args["roots"] = []
    if command == "jobs":
        observed_command = args["job_command"]
        completion_required = observed_command == "follow" or (
            observed_command == "submit" and args.get("run", False)
        )
        result = execute_jobs(app, args, global_args)
        print_result(result, global_args.json)
        if completion_required and isinstance(result, dict) and result.get("state") != "COMPLETE":
            raise JobOutcome(result)
        return result
    if command == "shell":
        return shell(app, global_args.quiet)
    if command == "gui":
        from .web import serve

        return serve(app, port=args["port"], open_browser=not args["no_browser"])
    if command == "settings":
        method = args.pop("settings_command")
        if method in ("show", "schema", "check"):
            command = {"show": "settings", "schema": "settings_schema", "check": "settings_check"}[
                method
            ]
        else:
            revision = args.pop("revision")
            if revision is None:
                revision = app.call("settings")["revision"]
            if method == "set":
                values = args.pop("values")
                require(len(values) % 2 == 0, "SETTINGS_ARGUMENTS", "Provide KEY VALUE pairs")
                changes = {}
                for index in range(0, len(values), 2):
                    key, value = values[index : index + 2]
                    require(
                        key not in changes,
                        "SETTINGS_ARGUMENTS",
                        "A setting may occur only once",
                        key=key,
                    )
                    try:
                        changes[key] = json.loads(value)
                    except ValueError:
                        changes[key] = value
                args = {"changes": changes, "expected_revision": revision}
                command = "settings_update"
            else:
                reset_all = args.pop("all")
                require(
                    bool(args["keys"]) != reset_all,
                    "SETTINGS_ARGUMENTS",
                    "Choose explicit keys or --all",
                )
                args = {
                    "expected_revision": revision,
                    **({} if reset_all else {"keys": args["keys"]}),
                }
                command = "settings_reset"
    if command == "package-selection":
        args["criteria"] = {
            key: value
            for key, value in (
                (name, args.pop(name)) for name in ("snapshot_ids", "package_ids", "query", "kind")
            )
            if value is not None
        }
        command = "package_selection"
    elif command == "list":
        command = args.pop("kind")
    elif command == "edit":
        changes = json_read(Path(args.pop("changes")))
        require(isinstance(changes, dict), "CHANGES", "Changes must be a JSON object")
        require(
            set(changes) <= {"compression", "codec_changes", "merge", "move", "split", "lock"},
            "CHANGES",
            "Unknown edit field",
        )
        args.update(changes)
        command = "revise"
    elif command in ("allocate", "allocate-collection"):
        args["media"] = json_read(Path(args["media"]))
        if args.pop("freeze_selections", False):
            args["collection"] = command == "allocate-collection"
            command = "freeze_allocation"
    elif command == "review":
        if args.get("media"):
            args["media"] = json_read(Path(args["media"]))
        if args.get("output"):
            command = "export_review"
        else:
            args.pop("output")
            args.pop("format")
            command = "plan_review"
    elif command == "diagnostics":
        if args.get("output"):
            command = "export_diagnostics"
        else:
            args.pop("output")
            command = "diagnostics_report"
    if command in ("transport-plan", "transport-write"):
        args["media"] = json_read(Path(args["media"]))
    if command == "batch":
        operation = args.pop("batch_command")
        if operation == "plan":
            from .allocation_freeze import batch_input

            args["copies"] = batch_input(_batch_input(args["copies"]))
        elif operation in ("review", "copy"):
            if args.get("manifest"):
                supplied = _batch_input(args["manifest"])
                args["manifest"] = (
                    supplied.get("manifest", supplied) if isinstance(supplied, dict) else supplied
                )
                args.pop("batch_id", None)
            else:
                args.pop("manifest", None)
        command = {
            "plan": "batch_plan",
            "review": "preflight_batch_copy",
            "copy": "batch_copy",
            "list": "batches",
            "show": "batch",
            "history": "batch_history",
            "cancel": "batch_cancel",
        }[operation]
    if command == "catalogue":
        command = {
            "adopt": "catalogue_adopt",
            "list": "catalogues",
            "show": "catalogue",
            "packages": "catalogue_packages",
            "members": "catalogue_members",
        }[args.pop("catalogue_command")]
    if command == "catalogue_members":
        from .catalogue_members import FILTERS

        filters = {key: args.pop(key, None) for key in FILTERS}
        args["criteria"] = {key: value for key, value in filters.items() if value is not None}
    if command == "history":
        command = {
            "review": "history_review",
            "compact": "history_compact",
            "inspect": "history_inspect",
        }[args.pop("history_command")]
    if command == "staging":
        operation = args.pop("staging_command")
        if operation == "save":
            args = json_read(Path(args["definition"]))
            require(isinstance(args, dict), "STAGING_POOL", "Pool definition must be an object")
        command = {
            "list": "staging_pools",
            "save": "staging_pool_save",
            "allocate": "staging_allocate",
            "build": "staging_build",
            "reservations": "staging_reservations",
            "release": "staging_release",
        }[operation]
    if command == "sample":
        # Preserve the existing service request for explicit comparisons.
        if not args.pop("compare") and not args.get("whole"):
            args["planned"] = True
        trial, level = args.pop("try_codec"), args.pop("try_level")
        require(trial or level is None, "SAMPLE_TRIAL", "--try-level requires --try-codec")
        if trial:
            args["trial"] = {"codec": trial, **({"level": level} if level is not None else {})}
        if args.pop("review_only", False):
            command = "preflight_sample"
    if command == "compare-source":
        command = "preflight_compare_source" if args.pop("review_only", False) else "compare_source"
    command = {
        "tape-inspect": "tape_inspect",
        "tape-write": "tape_write",
        "tape-capture": "tape_capture",
        "transport-plan": "preflight_transport_write",
        "transport-write": "transport_write",
        "transport-inspect": "transport_inspect",
        "transport-read": "transport_read",
        "media-compatibility": "media_compatibility",
        "collection-restore": "collection_restore",
        "staging-retire": "staging_retire",
        "build-resume": "build_resume",
        "artifact-locations": "artifact_locations",
        "register-artifacts": "register_artifacts",
        "allocate-collection": "collection_allocate",
        "build-rebind": "rebind_build",
        "build-rebind-recover": "rebase_rebind",
        "dest": "destination",
        "dest-repair": "destination_repair",
        "import-efu": "import_efu",
        "migrate-v13": "migrate",
        "export-inventory": "export_inventory",
        "ram-current": "ram_current",
        "ram-recoveries": "ram_current",
        "ram-recover": "ram_plan",
        "ram-replan": "ram_plan",
        "ram-discard": "ram_discard",
        "sealed-copy-manifest": "sealed_copy_manifest",
        "diff": "plan_diff",
        "scan-diff": "scan_diff",
        "find": "recovery_find",
        "verify-replica": "replica_verify",
        "finalize-replica": "replica_finalize",
        "replica-detached": "replica_detached",
        "replica-history": "replica_history",
        "volume-history": "volume_history",
        "health": "drive_health",
        "snapshot-create": "snapshot_create",
        "snapshot-list": "filesystem_snapshots",
        "snapshot-remove": "snapshot_remove",
    }.get(command, command)
    if args.get("selection"):
        args["selection"] = json_read(Path(args["selection"]), limit=64 * 1024)
    else:
        args.pop("selection", None)
    yes = bool(args.pop("yes", False) or explicit_yes)
    args = app.resolve_arguments(command, args)
    with ConsoleProgress(global_args.quiet, global_args.progress_jsonl) as progress:
        preparation = operations.approval_action(command)
        if preparation:
            review = app.call(preparation, args, progress)
            if not yes:
                _print_review(review, global_args.json)
                require(
                    sys.stdin.isatty(),
                    "CONFIRMATION",
                    "Noninteractive writes require --yes after reviewing the requested paths",
                )
                require(
                    _prompt("Type YES to execute this exact operation: ") == "YES",
                    "NOT_APPROVED",
                    "No write performed",
                )
            args["approval"] = review["approval"]
        if session_app is not None and (
            (command == "export" and ("project" in args or args.get("retain")))
            or (command == "ram_plan" and "project" in args and app.trials.has_checkpoint())
            or (
                command in ("revise", "revert", "sample")
                and operations.temporary_ref(args.get("plan_id"))
                and app.trials.has_checkpoint()
            )
        ):
            from .jobs import Journal

            result = Journal(app.workspace).run_session(app, command, args, progress)
        else:
            result = app.call(command, args, progress)
    print_result(result, global_args.json)
    if command == "batch_copy" and result.get("execution_state") == "WAITING":
        raise BatchOutcome(result)
    return result


def execute_jobs(app, args, options):
    """Transport only: queue intent, reconciliation and controls live in jobs."""
    from .jobs import ACTIVE

    command = args.pop("job_command")
    if command == "submit":
        from . import intent_files, resources

        action = args["action"]
        raw = intent_files.read_regular(
            Path(args["arguments"]), resources.window(fresh=True).queue, code="REQUEST_SIZE"
        )
        arguments = parse_json(raw.decode("utf-8-sig"))
        del raw
        require(isinstance(arguments, dict), "ARGUMENTS", "Job arguments must be a JSON object")
        if hasattr(app, "resolve_arguments"):
            arguments = app.resolve_arguments(action, arguments)
        preparation = operations.approval_action(action)
        if preparation:
            # This review uses effective values. Enqueue preserves those explicit
            # values even if the user changes workspace defaults immediately after.
            approval_args = dict(arguments)
            approval_args.pop("approval", None)
            review = app.call(preparation, approval_args)
            if not args["yes"]:
                print(json.dumps(review, ensure_ascii=True, indent=2), file=sys.stderr)
                require(
                    sys.stdin.isatty(),
                    "CONFIRMATION",
                    "Noninteractive job writes require --yes after reviewing the paths",
                )
                require(
                    _prompt("Type YES to queue this exact operation: ") == "YES",
                    "NOT_APPROVED",
                    "No job queued",
                )
            arguments["approval"] = review["approval"]
        result = app.call(
            "job_submit",
            {
                "action": action,
                "arguments": arguments,
                "idempotency_key": args.get("idempotency_key"),
            },
        )
        if args["run"]:
            _run_jobs(app, options, watch=False)
            result = app.call("job", {"job_id": result["id"]})
        return result
    if command == "run":
        return _run_jobs(app, options, args["watch"])
    if command == "follow":
        output = ConsoleProgress(options.quiet, options.progress_jsonl)
        cursor = 0
        while True:
            page = app.call("job_events", {"job_id": args["job_id"], "after": cursor})
            cursor = page["next_cursor"]
            if options.progress_jsonl and not options.quiet:
                for event in page["events"]:
                    print(
                        json.dumps(
                            {"type": "job_event", "event": event},
                            ensure_ascii=True,
                            separators=(",", ":"),
                        ),
                        file=sys.stderr,
                        flush=True,
                    )
            row = app.call("job", {"job_id": args["job_id"]})
            if row["progress"]:
                output.output(row["progress"])
            if row["state"] not in ACTIVE and not page["has_more"]:
                return row
            if not page["has_more"]:
                time.sleep(0.25)
    action = {"list": "jobs", "show": "job", "events": "job_events", "retry": "job_resume"}.get(
        command, "job_" + command
    )
    return app.call(action, args)


def _run_jobs(app, options, watch=False):
    from .jobs import Coordinator

    coordinator = Coordinator(app)
    output = ConsoleProgress(options.quiet, options.progress_jsonl)
    try:
        while True:
            rows = coordinator.list()
            for row in rows:
                if row["state"] == "RUNNING" and row["progress"]:
                    output.output(row["progress"])
            if not watch and not coordinator.busy():
                return {"workspace": str(app.workspace), "state": "IDLE", "jobs": rows}
            time.sleep(0.25)
    finally:
        coordinator.close()


def _shell_can_close(app):
    state = app.trials.status()
    if state["state"] == "busy":
        print("Wait for the current RAM operation to finish before quitting.", file=sys.stderr)
        return False
    if state["state"] == "unsaved":
        ident = state["project"]
        print(
            "This RAM project has unsaved changes. Use ram-current to inspect it.\n"
            f"  Save with export FILE.ap2 --ram-project {ident}\n"
            f"  Discard with ram-discard {ident}",
            file=sys.stderr,
        )
        return False
    return True


def shell(app, quiet=False):
    from . import __version__

    print(f"Archivist {__version__}  |  {app.workspace}")
    print("scan -> plan -> build -> copy -> verify / restore")
    print("Start: gui (browser interface), scan --help (CLI acquisition), or help (all commands).")
    print("Control workspace is approved for this session; media writes still require review.")
    print("Other commands: status, list scans, quit.")
    while True:
        try:
            line = input("archivist> ").strip()
        except EOFError:
            print()
            if sys.stdin.isatty():
                if _shell_can_close(app):
                    return
                continue
            if app.trials.status()["state"] == "unsaved":
                print("Input closed. Unsaved RAM changes may be lost.", file=sys.stderr)
            return
        except KeyboardInterrupt:
            print()
            line = "quit"
        if line in ("quit", "exit", "q"):
            if _shell_can_close(app):
                return
            continue
        if not line:
            continue
        if line == "help":
            parser().print_help()
            continue
        try:
            parts = shlex.split(line, posix=os.name != "nt")
            if os.name == "nt":
                parts = [
                    s[1:-1] if len(s) > 1 and s[0] == s[-1] and s[0] in ("'", '"') else s
                    for s in parts
                ]
            # The interactive process already has a reviewed control workspace.
            # Reuse that binding, never propagate --yes to media operations.
            execute(
                ["--workspace", str(app.workspace)] + (["--quiet"] if quiet else []) + parts,
                session_app=app,
            )
        except KeyboardInterrupt:
            print(
                "Interrupted. Check Jobs and any partial output before retrying.", file=sys.stderr
            )
        except SystemExit:
            pass
        except Exception as exc:
            print(f"{getattr(exc, 'code', type(exc).__name__)}: {exc}", file=sys.stderr)


def main(argv=None):
    try:
        # Older Windows consoles and redirected ASCII streams can still display
        # every result using reversible escapes for unrepresentable characters.
        # Machine JSON already escapes Unicode independently of terminal settings.
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(errors="backslashreplace")
        result = execute(sys.argv[1:] if argv is None else argv)
        if isinstance(result, dict) and result.get("format") == "ArchivistSourceComparison/1":
            if result.get("state") == "SOURCE_DIFFERENCES":
                raise SystemExit(1)
            if result.get("state") == "SOURCE_INDETERMINATE":
                raise SystemExit(3)
    except KeyboardInterrupt:
        print(
            "CANCELLED: operation interrupted; committed packages and partial evidence are retained.",
            file=sys.stderr,
        )
        raise SystemExit(130)
    except Exception as exc:
        data = (
            exc.record()
            if isinstance(exc, Problem)
            else {"code": type(exc).__name__, "message": str(exc)}
        )
        print(json.dumps({"error": data}, ensure_ascii=True), file=sys.stderr)
        raise SystemExit(exc.exit_status if isinstance(exc, (JobOutcome, BatchOutcome)) else 2)
