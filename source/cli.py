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
from . import operations, source_media, storage_capabilities, workspace_access
from .progress import ConsoleProgress
from .util import (
    Problem,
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
    from .cli_arguments import add_commands

    add_commands(sub)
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
        from . import media_profiles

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
