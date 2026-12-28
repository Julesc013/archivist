"""Arguments for archive workflows. Job control never needs to load this module."""

from __future__ import annotations

import argparse

from . import compression, preservation, recovery, storage_capabilities
from .util import aggregate_bytes, bytes_value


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


def _catalogue_check(parser):
    parser.add_argument(
        "--expect-catalogue-sha256",
        help="Require the selected ARCHIVE.json digest, even if another valid set occupies this path",
    )


def add_commands(sub):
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
    _catalogue_check(s)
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
    _catalogue_check(s)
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
    _catalogue_check(s)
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
