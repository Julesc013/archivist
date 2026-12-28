#!/usr/bin/env python3
"""Prepare a release from this workflow's qualified artifacts; never publish it.

The calling workflow requires every native, browser and build job to succeed.
This second gate checks the evidence and bytes before assembling download assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__
from archivist._version import REVISION
from archivist.util import canonical
from scripts import build_tutorial, check_downloads, prepare_ltfs_fixture, project_replay
from scripts.patch_release_support import (
    adversarial_evidence,
    cross_host_evidence,
    recovery_order_evidence,
)
from scripts.field_evidence import check_field
from scripts.scale_evidence import check_catalogue, check_tree, filesystem_runs
from scripts.qualify_handoff import ARTIFACTS as HANDOFF_ARTIFACTS
from scripts.release_channel import release_channel
from scripts.release_support import (
    BETA1_INSTALL,
    BETA1_READER,
    BETA1_ZIP,
    native_zoom_evidence,
    operation_details_evidence,
    usability_evidence,
    workspace_permission_evidence,
)

REQUIRED_NATIVE_JOBS = frozenset(
    ["tests-ubuntu-22.04-3.8"]
    + ["tests-ubuntu-24.04-3." + str(minor) for minor in range(9, 15)]
    + ["tests-windows-2022-3." + str(minor) for minor in range(8, 15)]
    + ["tests-macos-15-intel-" + version for version in ("3.8", "3.12", "3.14")]
    + ["tests-macos-15-" + version for version in ("3.12", "3.14")]
)

# These are completed native observations emitted by check_gui.py, not API-only
# unit-test claims. Updating the required user flows requires a deliberate gate edit.
REQUIRED_BROWSER_CHECKS = frozenset(
    (
        "Native localhost navigation and capability bootstrap under the server CSP",
        "Passive operation details preserve exact inputs, source bytes, guarded copy, redaction, clipboard fallback, keyboard focus and narrow/zoom layout",
        "Read-only GUI startup and workspace review precede the first explicitly approved database or job-journal write",
        "Rendered theme contrast and constrained-window first-use archive, copy and recovery",
        "Snapshot controls expose the native boundary and list actual workspace records",
        "Task navigation retains unsubmitted draft without submission",
        "Retried filesystem scan via GUI calls the actual acquisition code",
        "Preference saves finish before task submission without retrying user work",
        "Workspace generation rejects stale-tab writes after another tab switches",
        "Directory-first plan created and package table populated",
        "Queued plan review, offline HTML export, duplicate coverage and conservative estimates",
        "Package inspector retrieves actual recorded file members",
        "One dark/light appearance setting; no theme framework",
        "Codec edit saves a separate plan revision",
        "Capacity allocation reconciled through the same planner boundary",
        "Allocation adapter selection charges LTFS publication overhead separately from native capacity",
        "Build preflight, explicit confirmation and real TAR/gzip verification",
        "Explicit GUI calibration decodes the existing build and reports reused measurements",
        "Destination registration, identity review, copy and decoded readback",
        "Reviewed replica readback records declared context and a separate paginated history event",
        "Explicit nonexistent-device health query reports absence/error without inventing a health pass",
        "Filtered queued manifest search proposes explicit whole-package recovery selection",
        "Filter-only recovery search shows matched and whole-package extraction totals",
        "Recovery from copied artifacts through GUI; no original DB required by reader",
        "Independent comparison: original file paths/bytes and empty directory restored",
        "Narrow screen stacks panels without page-level horizontal overflow",
        "Unified File export produces a real portable workspace bundle",
        "No JavaScript runtime errors observed in tested workflow",
        "CSP rejects a deliberately injected inline script",
        "JavaScript-disabled page shows readable recovery and CLI guidance",
        "Missing browser capability blocks the app before API submission",
        "GUI selected PAR2 creation and sealed the actual generated sidecars",
        "GUI preservation and restoration retain actual binary user xattrs",
        "Missing parity stays visible in completion, history and stored copies",
        "Named source storage inspection reports observed filesystem evidence",
        "New staging path inspection distinguishes its existing ancestor",
        "Explicit first-source build succeeds while the other source is offline",
        "Continue build retains metadata options and completes one staging set from another disk",
        "Measured media selection reaches copy with every package and its original plan binding",
        "Explicit staging reconnect verifies a relocated partial set before continuation",
        "Real Settings Save/Cancel, atomic invalid-batch refusal and stale-revision rejection",
        "Actual worker pause through durable control, explicit recovery review and verified second attempt",
        "Rescan keeps one SourceID and an unchanged prior observation",
        "GUI observation diff uses immutable records and exposes content-evidence limits",
        "Mixed-media rows pass distinct adapter and capacity choices to the shared allocator",
        "Actual pool create/edit, shared-domain review, offline-member partial builds and nondestructive reservation release",
        "Existing archive registration performs actual readback and records explicit locations",
        "Actual medium attachment history exposes its historical and physical-qualification boundary",
        "Actual collection restore waits for another set, preserves session intent and verifies all bytes with original sources offline",
        "Actual sequential image creation, inspection and group extraction pass decoded archive verification",
        "Native controls require explicit opt-ins and refuse a nonexistent fixture device before any write",
        "Retention review refuses same-filesystem replica independence without moving or deleting staging",
        "Narrow archive and collection controls preserve page width, readable tables and task focus return",
        "100 real status polls retain focused controls, text selection, open evidence and scroll while an older active job remains beyond 150 synthetic history rows",
        "Dropped accepted POST acknowledgement resolves through read-only lookup; stalled HTTP headers and JSON bodies expire and reconnect without replay",
        "Real diagnostic preview and exported JSON retain selected job scope, redact paths/tokens and match the published digest",
        "Narrow Jobs and diagnostic controls retain keyboard focus and respect the reduced-motion preference",
        "Backend preservation choices and explicit restore policy remain bound through collection continuation",
        "LTFS lifecycle controls expose explicit steps and native observation refuses an incompatible disk registration before index sync",
        "GUI external catalogue, offline lookup and immutable two-target migration preserve partial success and resume through fresh readback",
        "GUI history maintenance reviews and verifies its private export while preserving authoritative job evidence",
        "GUI workspace import retains the outcome and never implicitly activates the new workspace",
        "GUI portable plan export and reconciliation preserves complete membership; saved intent runs only through fresh CLI approval",
        "GUI sealed checksum export matches stored objects and the new handoff set independently restores with original source paths absent",
        "Media observations retain inputs and results; Activity opens durable Jobs without dropping or submitting the current draft",
    )
)

LTFS_RESUME_CHECK = (
    "native FUSE cancellation resumes only a verified owned prefix without replacing its inode"
)

REQUIRED_FILESYSTEMS = frozenset(("fat32", "exfat", "ntfs", "ext4", "xfs", "btrfs"))
ADDITIONAL_FILESYSTEMS = ("ext2", "ext3", "f2fs", "jfs", "hfs")
HFS_SOURCE_CHECKS = frozenset(
    (
        "native-filesystem-observed",
        "read-only-source-observed",
        "mixed-source-scan",
        "host-staging-and-copy-readback",
        "independent-cleanroom-restore",
    )
)
REQUIRED_FILESYSTEM_CHECKS = frozenset(
    (
        "native-filesystem-observed",
        "mixed-source-scan",
        "staging-build-readback",
        "disk-copy-readback",
        "interrupted-copy-resume",
        "existing-output-no-replace",
        "read-only-remount",
        "independent-cleanroom-restore",
        "native-restore-output",
        "read-only-restore-refusal",
    )
)
REQUIRED_NATIVE_FILESYSTEMS = {
    "macos-15-intel": frozenset(
        (
            "apfs",
            "apfs-case",
            "apfs-encrypted",
            "apfs-case-encrypted",
            "hfsplus",
            "hfsplus-journaled",
            "hfsx",
            "hfsx-journaled",
        )
    ),
    "macos-15": frozenset(
        (
            "apfs",
            "apfs-case",
            "apfs-encrypted",
            "apfs-case-encrypted",
            "hfsplus",
            "hfsplus-journaled",
            "hfsx",
            "hfsx-journaled",
        )
    ),
    "windows-2022": frozenset(("ntfs", "exfat", "fat32")),
}


def native_filesystem_evidence(row, host):
    require(
        row.get("format") == "ArchivistNativeFilesystemQualification/1"
        and row.get("state") == "PASS"
        and row.get("success") is True
        and row.get("physical_media_qualification") == "NOT_PERFORMED",
        "Native filesystem qualification is incomplete or claims physical media",
    )
    cells = row.get("filesystems")
    required = REQUIRED_NATIVE_FILESYSTEMS[host]
    require(
        isinstance(cells, list)
        and len(cells) == len(required)
        and all(isinstance(cell, dict) for cell in cells)
        and {cell.get("format") for cell in cells} == required,
        "Native filesystem qualification has missing, duplicate or foreign cells",
    )
    for cell in cells:
        name = cell["format"]
        driver = "apfs" if name.startswith("apfs") else "hfs" if host.startswith("macos") else name
        initial = cell.get("initial_inspection", {})
        checks = cell.get("checks", [])
        require(
            isinstance(checks, list) and all(isinstance(check, dict) for check in checks),
            "Native filesystem checks are malformed",
        )
        names = [check.get("name") for check in checks]
        require(
            cell.get("state") == "PASS"
            and cell.get("cleanup_complete") is True
            and not cell.get("cleanup_error")
            and not cell.get("retained_fixture")
            and cell.get("format_command", {}).get("returncode") == 0
            and str(initial.get("filesystem", {}).get("driver")).lower() == driver
            and cell.get("readonly_inspection", {}).get("read_only") is True
            and len(names) == len(set(names))
            and REQUIRED_FILESYSTEM_CHECKS <= set(names)
            and all(check.get("status") == "PASS" for check in checks),
            "Native filesystem cell lacks completed native workflow or cleanup evidence",
        )
        codecs = cell.get("codecs", {})
        require(
            codecs.get("none") == codecs.get("gzip") == "PASS"
            and codecs.get("zstd") in ("PASS", "NOT_AVAILABLE"),
            "Native filesystem baseline codec evidence is incomplete",
        )
        if host.startswith("macos"):
            require(
                initial.get("case_sensitive") is ("case" in name or name.startswith("hfsx")),
                "Native Apple case behavior is missing or contradictory",
            )
        if name.startswith("apfs"):
            require(
                initial.get("allocation_pool", {}).get("state") == "OBSERVED",
                "Native APFS container observation is missing",
            )
        if "encrypted" in name:
            require(
                cell.get("native_encryption", {}).get("FileVault") is True
                and cell.get("encryption_command", {}).get("returncode") == 0,
                "APFS fixture lacks actual volume encryption evidence",
            )
        metadata = cell.get("native_metadata", {})
        native_policy = "native" if host.startswith("macos") or name == "ntfs" else "portable"
        metadata_checks = metadata.get("checks", [])
        required_metadata = {
            "native-source-capture",
            "disk-copy-readback",
            "interrupted-copy-resume",
            "restore",
            "collection_restore",
            "native-metadata-independent-helper",
            "read-only-remount-native-helper",
        }
        require(
            metadata.get("state") == "PASS"
            and metadata.get("profile")
            == ("apple-forks-v1" if host.startswith("macos") else "windows-ads-v1")
            and metadata.get("destination_policy") == native_policy
            and metadata.get("source_paths_removed") is True
            and metadata.get("workspace_removed") is True
            and bool(re.fullmatch(r"[0-9a-f]{64}", str(metadata.get("sealed_helper_sha256", ""))))
            and metadata.get("readonly_source_inspection", {}).get("read_only") is True
            and isinstance(metadata_checks, list)
            and all(
                isinstance(check, dict) and check.get("status") == "PASS"
                for check in metadata_checks
            )
            and required_metadata <= {check.get("name") for check in metadata_checks}
            and len(metadata_checks) == len({check.get("name") for check in metadata_checks}),
            "Native metadata qualification is missing or incomplete",
        )
        for check in metadata_checks:
            if check["name"] in (
                "restore",
                "collection_restore",
                "native-metadata-independent-helper",
                "read-only-remount-native-helper",
            ):
                expected_policy = (
                    "native"
                    if check["name"] == "read-only-remount-native-helper"
                    else native_policy
                )
                oracle = check.get("oracle", {})
                require(
                    oracle.get("policy") == expected_policy
                    and type(oracle.get("native_streams")) is int
                    and oracle["native_streams"] > 0
                    and type(oracle.get("ordinary_files")) is int
                    and oracle["ordinary_files"] > 0,
                    "Native metadata independent output oracle is incomplete",
                )
            if check["name"].endswith("helper"):
                require(
                    check.get("isolated_python") is True
                    and check.get("command", {}).get("returncode") == 0
                    and check.get("result", {}).get("state") == "RESTORED_VERIFIED",
                    "Native metadata standalone helper evidence is incomplete",
                )
        if name == "apfs":
            pool = cell.get("shared_pool", {})
            first, second = pool.get("first", {}), pool.get("second", {})
            constraints = second.get("allocation_pool", {}).get("constraints", {})
            require(
                pool.get("state") == "PASS"
                and pool.get("create_command", {}).get("returncode") == 0
                and pool.get("distinct_volumes") is True
                and pool.get("shared_capacity_domain") is True
                and first.get("filesystem", {}).get("volume_id")
                != second.get("filesystem", {}).get("volume_id")
                and first.get("allocation_pool", {}).get("id")
                == second.get("allocation_pool", {}).get("id")
                and bool(first.get("allocation_pool", {}).get("id"))
                and type(pool.get("quota_bytes")) is int
                and type(pool.get("reserve_bytes")) is int
                and 0 < pool["reserve_bytes"] <= pool["quota_bytes"]
                and constraints.get("volume_quota_bytes") == pool["quota_bytes"]
                and constraints.get("volume_reserve_bytes") == pool["reserve_bytes"]
                and type(second.get("free_bytes")) is int
                and 0 < second["free_bytes"] <= pool["quota_bytes"],
                "Native APFS shared-container quota/reserve evidence is incomplete",
            )
        restored = next(check for check in checks if check["name"] == "native-restore-output")
        require(
            restored.get("isolated_python") is True
            and restored.get("restored_state") == "RESTORED_VERIFIED"
            and restored.get("command", {}).get("returncode") == 0
            and type(restored.get("metadata_loss")) is bool
            and restored.get("metadata_application", {}).get("state") in ("VERIFIED", "DEGRADED"),
            "Native filesystem restore verification or loss evidence is missing",
        )


def read(path):
    require(path.is_file() and not path.is_symlink(), "Missing or linked evidence: " + str(path))
    require(path.stat().st_size <= 16 * 1024 * 1024, "Evidence exceeds the 16 MiB report limit")

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate evidence field: " + key)
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def provenance(row, commit, label):
    require(isinstance(row, dict), label + " evidence must be an object")
    require(row.get("source_commit") == commit, label + " evidence is for a different commit")
    require(row.get("product_version") == __version__, label + " evidence version mismatch")


def installed_recovery_evidence(row, *, wheel=False):
    """Require verified full and selected reads after the installed program is gone."""
    expected = {
        "copy_readbacks": 2,
        "files": 3,
        "logical_bytes": 2118,
        "empty_directories": 1,
        "selected_files": 1,
        "selected_bytes": 34,
    }
    require(
        isinstance(row, dict)
        and row.get("state") == "RESTORED_VERIFIED"
        and all(type(row.get(k)) is int and row[k] == v for k, v in expected.items())
        and row.get("interpreter_flags") == ["-I", "-S"]
        and row.get("scratch_empty") is True
        and isinstance(row.get("helper_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", row["helper_sha256"])
        and (
            not wheel
            or (
                row.get("source_workspace_and_venv_removed") is True
                and row.get("helper_matches_installed_wheel") is True
            )
        ),
        "Incomplete installed recovery evidence",
    )
    return row


def installer_evidence(row, *, control="synthetic_previous"):
    """Require distinct installed inventories and the complete switch sequence."""
    require(
        isinstance(row, dict)
        and all(
            isinstance(row.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", row[key])
            for key in ("active", control)
        )
        and row["active"] != row[control]
        and type(row.get("interrupted_before_switch")) is int
        and row["interrupted_before_switch"] == 71
        and all(
            row.get(key) is True
            for key in ("resumed", "rolled_back", "reactivated", "preserved_other_files")
        ),
        "Incomplete installer lifecycle evidence",
    )
    installed_recovery_evidence(row.get("standalone_restore"))
    return row


def portable_desktop_evidence(row, system, commit):
    """Require an extracted launcher on each first-use host, separate from the source UI."""
    launcher = {"Windows": "GUI.cmd", "Darwin": "GUI.command", "Linux": "GUI.sh"}[system]
    require(
        isinstance(row, dict)
        and row.get("status") == "PASS"
        and row.get("launcher") == launcher
        and row.get("version") == __version__
        and row.get("source_commit") == commit
        and isinstance(row.get("sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
        and type(row.get("sealed_files")) is int
        and row["sealed_files"] > 0
        and all(
            row.get(key) is True
            for key in (
                "pending_until_approval",
                "focus_returned",
                "accessible_review",
                "cancelled_without_scan",
                "clean_exit",
            )
        ),
        "Incomplete or mismatched portable desktop launch evidence",
    )
    installed = installer_evidence(row.get("installer_lifecycle"))
    upgrade = installer_evidence(row.get("beta1_upgrade"), control="previous_install")
    prior = installed_recovery_evidence(upgrade.get("previous_restore"))
    require(
        upgrade.get("previous_version") == "3.0.0-beta.1"
        and upgrade.get("previous_sha256") == BETA1_ZIP
        and upgrade["previous_install"] == BETA1_INSTALL
        and prior["helper_sha256"] == BETA1_READER
        and isinstance(upgrade.get("previous_catalogue_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", upgrade["previous_catalogue_sha256"])
        and installed["active"] == upgrade["active"]
        and installed["standalone_restore"] == upgrade["standalone_restore"],
        "The first-use ZIP upgrade differs from the Beta 1 baseline or clean installation",
    )
    trial = row.get("resource_trial")
    require(
        isinstance(trial, dict)
        and all(
            type(trial.get(name)) is int and trial[name] > 0
            for name in (
                "samples",
                "max_process_rss_bytes",
                "max_tree_rss_bytes",
                "max_trial_file_bytes",
                "desktop_after_review_rss_bytes",
                "extracted_file_bytes",
            )
        )
        and trial["max_tree_rss_bytes"] >= trial["max_process_rss_bytes"],
        "Missing or inconsistent portable resource observations",
    )
    recovery = installed_recovery_evidence(trial.get("recovery"))
    require(
        recovery.get("source_commit") == commit
        and recovery.get("version") == __version__
        and type(recovery.get("available_cpus")) is int
        and recovery["available_cpus"] > 0
        and "headroom_bytes" in recovery
        and (
            recovery["headroom_bytes"] is None
            or (type(recovery["headroom_bytes"]) is int and recovery["headroom_bytes"] >= 0)
        )
        and recovery.get("temporary_directory_removed") is True,
        "Unrelated or unfinished portable resource trial",
    )
    native_zoom_evidence(row.get("native_zoom"))
    tabs = row.get("project_tabs")
    require(
        isinstance(tabs, dict)
        and all(tabs.get(k) is True for k in ("stale_close_retired", "same_plan", "current_closed"))
        and tabs.get("jobs") == ["ram_plan", "sample", "ram_discard"]
        and type(tabs.get("persisted_plans")) is int
        and tabs["persisted_plans"] == 0,
        "Incomplete portable desktop two-tab project evidence",
    )
    keyboard = row.get("keyboard_tabs")
    require(
        isinstance(keyboard, dict)
        and all(
            type(keyboard.get(name)) is int and keyboard[name] > 0
            for name in ("review", "approve", "scan", "cancel")
        ),
        "Incomplete portable desktop keyboard evidence",
    )
    display = row.get("display")
    require(
        isinstance(display, dict)
        and display.get("root_px") == 32
        and display.get("locale") == "de-DE"
        and display.get("ratio") == 2
        and type(display.get("touch")) is int
        and display["touch"] > 0
        and display.get("width") == 320
        and type(display.get("scroll")) is int
        and 320 <= display["scroll"] <= 321,
        "Invalid portable desktop display or touch evidence",
    )
    return row


def browser_evidence(row, engine, *, fallback=False):
    require(
        row.get("status") == "PASS"
        and row.get("browser") == engine
        and row.get("forced_dialog_fallback") is fallback
        and row.get("failure") is None
        and row.get("javascript_errors") == [],
        "Native browser qualification is incomplete or failed",
    )
    require(
        row.get("source_dirty") is False,
        "Native browser evidence must identify the exact clean qualified source",
    )
    require(
        isinstance(row.get("browser_version"), str)
        and re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)+", row["browser_version"])
        and isinstance(row.get("playwright_version"), str)
        and re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)+", row["playwright_version"]),
        "Native browser evidence must record actual engine/tool versions",
    )
    require(
        row.get("parity_percent") == 5 and row.get("user_xattrs_requested") is True,
        "Native browser extension flows were not exercised",
    )
    workspace_permission_evidence(row)
    usability_evidence(row.get("usability_workflow"))
    operation_details_evidence(row)
    ordering = row.get("preference_ordering")
    require(isinstance(ordering, dict), "Native browser preference ordering evidence is missing")
    delay = ordering.get("delay_seconds")
    require(
        ordering.get("status") == "PASS"
        and ordering.get("held_writer_lock") is True
        and ordering.get("plan_state") == "COMPLETE"
        and all(
            type(ordering.get(key)) is int and ordering[key] == value
            for key, value in (
                ("queued_before_release", 0),
                ("submitted_before_release", 0),
                ("submitted_after_release", 1),
            )
        )
        and type(delay) in (int, float)
        and math.isfinite(delay)
        and delay > 0,
        "Native browser preference ordering or single-submission evidence is incomplete",
    )
    binding = row.get("workspace_binding")
    require(isinstance(binding, dict), "Native browser workspace binding evidence is missing")
    require(
        binding.get("status") == "PASS"
        and binding.get("generation_rotated") is True
        and binding.get("initiating_tab_refreshed") is True
        and binding.get("stale_tab_code") == "WORKSPACE_CHANGED"
        and binding.get("stale_http_status") == 400
        and binding.get("stale_task_queued") is False
        and binding.get("unexpected_destination_created") is False,
        "Native browser stale-tab workspace binding or write-refusal evidence is incomplete",
    )
    staging = row.get("multi_source_staging")
    handoff = row.get("media_copy_handoff")
    require(
        isinstance(staging, dict) and isinstance(handoff, dict),
        "Native browser multi-source handoff evidence is missing",
    )
    initial, final = staging.get("initial_packages"), staging.get("final_packages")
    require(
        staging.get("status") == "PASS"
        and staging.get("sources") == 2
        and staging.get("other_source_offline_each_build") is True
        and staging.get("first_state") == "PARTIAL_PLAN"
        and staging.get("final_state") == "COMPLETE"
        and staging.get("same_archive_set") is True
        and staging.get("same_staging_directory") is False
        and staging.get("staging_relocated_after_first_build") is True
        and staging.get("preservation_retained") is True
        and staging.get("parity_percent_retained") == row["parity_percent"]
        and isinstance(initial, list)
        and isinstance(final, list)
        and bool(initial)
        and all(isinstance(item, str) for item in initial + final)
        and len(initial) == len(set(initial))
        and len(final) == len(set(final))
        and set(initial) < set(final),
        "Native browser multi-source staging evidence is incomplete",
    )
    reconnect = row.get("staging_reconnect")
    require(isinstance(reconnect, dict), "Native browser staging reconnect evidence is missing")
    require(
        reconnect.get("status") == "PASS"
        and reconnect.get("state") == "STAGING_REBOUND"
        and isinstance(reconnect.get("build_id"), str)
        and bool(reconnect["build_id"])
        and reconnect["build_id"] == staging.get("build_id")
        and isinstance(reconnect.get("plan_id"), str)
        and bool(reconnect["plan_id"])
        and reconnect["plan_id"] == handoff.get("expected_plan_id")
        and isinstance(reconnect.get("old_path"), str)
        and bool(reconnect["old_path"])
        and isinstance(reconnect.get("path"), str)
        and bool(reconnect["path"])
        and reconnect["old_path"] != reconnect["path"]
        and reconnect["old_path"] == staging.get("initial_staging_path")
        and reconnect["path"] == staging.get("final_staging_path")
        and all(
            reconnect.get(key) is True
            for key in (
                "source_offline",
                "ordinary_continue_refused",
                "review_read_only",
                "review_started_at_top",
                "explicit_confirmation",
                "build_not_started",
                "catalogue_unchanged",
                "committed_objects_unchanged",
            )
        )
        and type(reconnect.get("packages_verified")) is int
        and reconnect["packages_verified"] == len(initial)
        and type(reconnect.get("encoded_bytes_verified")) is int
        and reconnect["encoded_bytes_verified"] > 0
        and type(reconnect.get("committed_object_count")) is int
        and reconnect["committed_object_count"] >= len(initial)
        and isinstance(reconnect.get("catalogue_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", reconnect["catalogue_sha256"]),
        "Native browser staging reconnect evidence is incomplete or changed committed data",
    )
    ids = handoff.get("package_ids")
    require(
        handoff.get("status") == "PASS"
        and handoff.get("measured_selection") is True
        and handoff.get("stored_selection") is True
        and handoff.get("compact_request") is True
        and handoff.get("selection_count") == len(final)
        and isinstance(handoff.get("selection_digest"), str)
        and re.fullmatch(r"[0-9a-f]{64}", handoff["selection_digest"]) is not None
        and handoff.get("preserved_source_path") is True
        and handoff.get("copy_state") == "COPY_READBACK"
        and isinstance(handoff.get("expected_plan_id"), str)
        and bool(handoff["expected_plan_id"])
        and isinstance(ids, list)
        and all(isinstance(item, str) for item in ids)
        and len(ids) == len(set(ids))
        and set(ids) == set(final),
        "Native browser measured media handoff evidence is incomplete",
    )
    # Completed workflow fields bind the detailed outcomes, not just a PASS
    # caption. False hardware boundaries are requirements, not optional notes.
    workflow_flags = {
        "settings_workflow": {
            "save_cancel": True,
            "atomic_rejection": True,
            "stale_revision_refused": True,
            "filesystem_default": True,
            "scoped_reset": True,
            "per_plan_overrides_preserve_defaults": True,
        },
        "live_jobs_workflow": {
            "same_card": True,
            "same_focused_control": True,
            "accessible_job_controls": True,
            "selection_retained": True,
            "disclosure_open": True,
            "narrow_keyboard_navigation": True,
            "reduced_motion_preference": True,
        },
        "request_recovery_workflow": {
            "lost_acknowledgement_after_durable_acceptance": True,
            "same_job_id": True,
            "headers_deadline_and_reconnect": True,
            "body_deadline_and_reconnect": True,
        },
        "diagnostics_workflow": {
            "default_paths_omitted": True,
            "private_intent_excluded": True,
            "shared_backend_export": True,
        },
        "native_metadata_workflow": {
            "backend_profiles": True,
            "restore_policy_bound": True,
            "continuation_preserves_policy": True,
            "ordinary_fixture_no_native_stream_claim": True,
            "native_stream_fidelity_qualified": False,
        },
        "ltfs_lifecycle_workflow": {
            "explicit_steps_visible": True,
            "native_observation_refused_incompatible_registration": True,
            "finalization_not_submitted": True,
            "archive_and_marker_unchanged": True,
            "native_ltfs_success_qualified": False,
            "physical_tape_qualified": False,
        },
        "archive_fleet_workflow": {
            "offline_package_lookup": True,
            "immutable_selection": True,
            "paged_targets_keyboard": True,
            "successful_replica_reused": True,
            "source_retained": True,
            "physical_disconnect_tested": False,
        },
        "history_maintenance_workflow": {
            "review_before_export": True,
            "independent_export_readback": True,
            "authoritative_job_evidence_retained": True,
            "database_file_shrink_claimed": False,
        },
        "durable_jobs_workflow": {
            "pause_acknowledged": True,
            "reviewed_retry": True,
            "retry_drained_preferences": True,
            "same_frozen_arguments": True,
        },
        "source_observation_workflow": {
            "same_source_id": True,
            "immutable_baseline": True,
            "diff_rendered": True,
            "content_evidence_limit_visible": True,
        },
        "staging_pool_workflow": {
            "revision_checked": True,
            "offline_member_reported": True,
            "reservations_verified": True,
            "release_deleted_files": False,
            "physical_disks_qualified": False,
        },
        "collection_restore_workflow": {
            "source_roots_absent": True,
            "first_set_absent_on_continue": True,
            "owned_session_retained": True,
            "waiting_unpublished": True,
            "exact_file_comparison": True,
        },
        "mixed_media_workflow": {"physical_media_qualified": False},
        "external_artifacts_workflow": {"full_readback": True},
        "media_attachment_workflow": {"historical_evidence_boundary": True},
        "transport_workflow": {
            "creation_readback": True,
            "image_inspection": True,
            "physical_tape_qualified": False,
        },
        "native_controls_workflow": {
            "opt_ins_default_false": True,
            "unchecked_submission_blocked": True,
            "invalid_device_refused": True,
            "native_write_performed": False,
            "physical_tape_qualified": False,
        },
        "retention_workflow": {
            "same_capacity_domain_refused": True,
            "destructive_movement_performed": False,
            "staging_retained": True,
            "physical_independence_qualified": False,
        },
    }
    for key, flags in workflow_flags.items():
        workflow = row.get(key)
        require(
            isinstance(workflow, dict)
            and workflow.get("status") == "PASS"
            and all(workflow.get(field) is expected for field, expected in flags.items()),
            "Native browser " + key + " evidence is incomplete or violates its boundary",
        )
    for key, field, expected in (
        ("durable_jobs_workflow", "attempts", 2),
        ("live_jobs_workflow", "synthetic_history_rows", 150),
        ("live_jobs_workflow", "poll_cycles", 100),
        ("live_jobs_workflow", "active_count", 1),
        ("request_recovery_workflow", "submission_count", 1),
        ("staging_pool_workflow", "members", 2),
        ("staging_pool_workflow", "actual_capacity_domains", 1),
        ("staging_pool_workflow", "separate_sets_built", 2),
        ("collection_restore_workflow", "sets", 2),
        ("archive_fleet_workflow", "target_count", 2),
    ):
        require(
            type(row[key].get(field)) is int and row[key][field] == expected,
            "Native browser " + key + " counter is incomplete: " + field,
        )
    for key, field in (
        ("external_artifacts_workflow", "registered_packages"),
        ("transport_workflow", "decoded_groups_verified"),
    ):
        require(
            type(row[key].get(field)) is int and row[key][field] > 0,
            "Native browser " + key + " counter is incomplete: " + field,
        )
    for key, fields in (
        ("durable_jobs_workflow", ("job_id",)),
        ("live_jobs_workflow", ("actual_active_job", "active_job")),
        ("diagnostics_workflow", ("selected_job_id", "sha256")),
        (
            "source_observation_workflow",
            ("source_id", "baseline_observation", "new_observation"),
        ),
    ):
        require(
            all(isinstance(row[key].get(field), str) and row[key][field] for field in fields),
            "Native browser " + key + " identities are missing",
        )
    live = row["live_jobs_workflow"]
    require(
        live["actual_active_job"] == live["active_job"] == row["durable_jobs_workflow"]["job_id"]
        and type(live.get("duplicate_status_updates")) is int
        and live["duplicate_status_updates"] == 0
        and type(live.get("scroll_change")) in (int, float)
        and 0 <= live["scroll_change"] <= 1,
        "Native browser live_jobs_workflow identity, status or scroll evidence is incomplete",
    )
    diagnostic = row["diagnostics_workflow"]
    require(
        diagnostic["selected_job_id"] == live["actual_active_job"]
        and len(diagnostic["sha256"]) == 64
        and all(char in "0123456789abcdef" for char in diagnostic["sha256"]),
        "Native browser diagnostics_workflow must bind its selected job and output digest",
    )
    fleet = row["archive_fleet_workflow"]
    require(
        type(fleet.get("catalogued_packages")) is int
        and fleet["catalogued_packages"] == len(final)
        and fleet.get("partial_state") == "PARTIAL"
        and fleet.get("resumed_state") == "COMPLETE",
        "Native browser archive_fleet_workflow must bind full package coverage and partial-to-complete continuation",
    )
    maintenance = row["history_maintenance_workflow"]
    require(
        type(maintenance.get("removed_progress_records")) is int
        and 1 <= maintenance["removed_progress_records"] <= 100000
        and isinstance(maintenance.get("export_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", maintenance["export_sha256"]) is not None,
        "Native browser history_maintenance_workflow must bind a bounded nonempty compaction and verified export digest",
    )
    observations = row["source_observation_workflow"]
    require(
        observations["baseline_observation"] != observations["new_observation"],
        "Native browser source_observation_workflow must retain distinct observations",
    )
    media = row["mixed_media_workflow"]
    capacities = media.get("capacities")
    require(
        isinstance(capacities, list)
        and len(capacities) == 2
        and all(type(value) is int and value > 0 for value in capacities)
        and capacities[0] != capacities[1]
        and media.get("adapters") == ["disk", "ltfs"],
        "Native browser mixed_media_workflow must use distinct positive native capacities",
    )
    checks = row.get("checks")
    require(
        isinstance(checks, list) and row.get("count") == len(checks),
        "Native browser completed-check count is inconsistent",
    )
    names = []
    for check in checks:
        require(
            isinstance(check, dict)
            and check.get("result") == "PASS"
            and isinstance(check.get("check"), str),
            "Native browser has an incomplete check",
        )
        names.append(check["check"])
    dialog = "Modal keyboard focus cycle, Escape dismissal and focus return using " + (
        "fallback dialog" if fallback else "native dialog"
    )
    observed = set(names)
    require(len(names) == len(observed), "Native browser check reported more than once")
    missing = (REQUIRED_BROWSER_CHECKS | {dialog}) - observed
    require(
        not missing,
        "Native browser check coverage is incomplete. Missing " + ", ".join(sorted(missing)),
    )


def scan_topology_evidence(row):
    runs = filesystem_runs(row, "filesystem_only", 3)
    expected = {
        (name, repeat)
        for name in ("filesystem-wide", "filesystem-deep", "filesystem-hashed")
        for repeat in (1, 2, 3)
    }
    require(
        isinstance(runs, list)
        and len(runs) == len(expected)
        and {
            (run.get("fixture", {}).get("base_name"), run.get("fixture", {}).get("repetition"))
            for run in runs
        }
        == expected,
        "Filesystem scaling topology/repetition coverage is incomplete",
    )
    for run in runs:
        fixture, measured = run.get("fixture", {}), run.get("measurement", {})
        counts = measured["counts"]
        for key in ("acquisition_seconds", "plan_seconds"):
            require(
                measured[key] <= 300,
                "Filesystem scaling time exceeds the declared qualification envelope",
            )
        peak = measured.get("memory", {}).get("after_queries", {}).get("peak_rss_bytes")
        require(
            peak <= 256 * 1024 * 1024,
            "Filesystem scaling worker RSS exceeds the 256 MiB qualification envelope",
        )
        frontier = measured.get("traversal", {})
        require(
            frontier.get("frontier_memory_budget") == 1024 * 1024,
            "Filesystem scaling frontier budget is missing",
        )
        if fixture["base_name"] == "filesystem-wide":
            require(
                counts["files"] == 20000
                and counts["directories"] == 20001
                and frontier.get("frontier_peak_entries") == 20000
                and frontier.get("frontier_spilled") == 1,
                "Wide filesystem scaling did not exercise the spill boundary",
            )
        elif fixture["base_name"] == "filesystem-deep":
            require(
                fixture.get("depth") == 128 and fixture.get("groups") == 4,
                "Deep filesystem scaling fixture differs",
            )
        else:
            require(
                fixture.get("hash_files") is True and counts["logical_bytes"] == 64 * 1024 * 1024,
                "Hashed filesystem scaling did not read the required source bytes",
            )


def linux_filesystem_cell_evidence(item):
    """Apply the same native codec, copy and recovery requirements to a mounted cell."""
    expected_drivers = {
        "fat32": {"vfat"},
        "ntfs": {"ntfs3", "fuseblk", "fuse.ntfs-3g"},
        "ext2": {"ext2", "ext4"},
        "ext3": {"ext4"},
    }.get(item["format"], {item["format"]})
    native = item.get("initial_inspection", {}).get("filesystem", {})
    tools = item.get("tool_provenance", {})
    require(
        item.get("driver") in expected_drivers
        and native.get("driver") == item.get("driver")
        and native.get("basis") == "/proc/self/mountinfo"
        and isinstance(tools.get("sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", tools["sha256"])
        and tools.get("format_command", {}).get("returncode") == 0
        and tools.get("package_version", {}).get("returncode") == 0,
        "Filesystem formatter or observed driver provenance is incomplete",
    )
    checks = item.get("checks", [])
    require(
        isinstance(checks, list)
        and all(isinstance(check, dict) and isinstance(check.get("name"), str) for check in checks),
        "Filesystem checks are malformed",
    )
    check_names = [check.get("name") for check in checks]
    if item["format"] == "hfs":
        by_name = {check["name"]: check for check in checks}
        source = by_name.get("read-only-source-observed", {})
        require(
            item.get("state") == "PASS"
            and len(check_names) == len(set(check_names))
            and HFS_SOURCE_CHECKS == set(check_names)
            and all(check.get("status") == "PASS" for check in checks)
            and item.get("initial_inspection", {}).get("read_only") is True
            and item.get("roles") == ["source"]
            and source.get("baseline") == "logical-files-v1"
            and source.get("native_resource_forks") == "NOT_QUALIFIED"
            and source.get("output_roles") == "NOT_QUALIFIED"
            and by_name.get("host-staging-and-copy-readback", {}).get("state") == "COPY_READBACK"
            and item.get("formatter_state", {}).get("created_exclusively") is True
            and item.get("formatter_state", {}).get("cleanup_complete") is True
            and not item.get("codecs")
            and "readonly_inspection" not in item,
            "Original HFS qualification must preserve its read-only logical-source boundary",
        )
        return
    required = REQUIRED_FILESYSTEM_CHECKS | (
        {"fat-file-limit-preflight"} if item["format"] == "fat32" else set()
    )
    require(
        item.get("state") == "PASS"
        and isinstance(item.get("driver"), str)
        and bool(item["driver"])
        and len(check_names) == len(set(check_names))
        and required <= set(check_names)
        and all(check.get("status") == "PASS" for check in checks)
        and item.get("readonly_inspection", {}).get("read_only") is True
        and item.get("codecs") == {"none": "PASS", "gzip": "PASS", "zstd": "PASS"}
        and bool(item.get("tool_provenance")),
        "Filesystem "
        + item["format"]
        + " lacks completed codec, copy, remount or recovery evidence",
    )
    by_name = {check["name"]: check for check in checks}
    restored = by_name["native-restore-output"]
    metadata = restored.get("metadata_application", {})
    counts = restored.get("restored_tree", {})
    require(
        restored.get("isolated_python") is True
        and restored.get("permissions_requested") is True
        and restored.get("restored_state") == "RESTORED_VERIFIED"
        and restored.get("destination_filesystem", {}).get("driver") == item["driver"]
        and type(counts.get("files")) is int
        and counts["files"] > 0
        and type(counts.get("directories")) is int
        and counts["directories"] > 0
        and metadata.get("permissions_requested") is True
        and metadata.get("state") in ("VERIFIED", "DEGRADED")
        and type(restored.get("metadata_loss")) is bool
        and restored["metadata_loss"] == (metadata["state"] == "DEGRADED")
        and restored.get("command", {}).get("returncode") == 0,
        "Filesystem restore-output evidence is incomplete or hides metadata loss",
    )
    for checked, mismatches in (
        ("timestamps_checked", "timestamp_mismatches"),
        ("modes_checked", "mode_mismatches"),
    ):
        require(
            type(metadata.get(checked)) is int
            and metadata[checked] == counts["files"] + counts["directories"]
            and type(metadata.get(mismatches)) is int
            and 0 <= metadata[mismatches] <= metadata[checked],
            "Filesystem restore metadata observations do not cover the restored tree",
        )
    require(
        restored["metadata_loss"]
        == bool(metadata["timestamp_mismatches"] or metadata["mode_mismatches"]),
        "Filesystem restore metadata-loss counts contradict their summary",
    )
    refused = by_name["read-only-restore-refusal"]
    require(
        refused.get("isolated_python") is True
        and refused.get("output_created") is False
        and refused.get("directory_entries_unchanged") is True
        and refused.get("command", {}).get("returncode") == 1
        and refused.get("error_message") == "ERROR: Restore destination volume is read-only"
        and refused["error_message"] in refused["command"].get("stderr", ""),
        "Filesystem read-only restore refusal lacks the expected no-write evidence",
    )


def additional_filesystem_evidence(row, commit):
    """Keep capability gaps explicit while refusing any attempted native failure."""
    provenance(row, commit, "Additional filesystems")
    require(
        row.get("format") == "ArchivistAdditionalFilesystems/1"
        and row.get("source_head_sha") == commit
        and isinstance(row.get("source_tree_sha"), str)
        and re.fullmatch(r"[0-9a-f]{40}", row["source_tree_sha"]) is not None
        and row.get("source_dirty") is False
        and row.get("source_unchanged_during_run") is True
        and not row.get("source_error")
        and row.get("physical_media_qualification") == "NOT_PERFORMED"
        and row.get("native_aix_solaris_qualification") == "NOT_PERFORMED"
        and row.get("required_core_formats_unchanged")
        == ["fat32", "exfat", "ntfs", "ext4", "xfs", "btrfs"],
        "Additional filesystems lack exact clean source or exceed their qualification boundary",
    )
    cells = row.get("cells")
    require(
        isinstance(cells, list)
        and all(isinstance(cell, dict) for cell in cells)
        and [cell.get("format") for cell in cells] == list(ADDITIONAL_FILESYSTEMS),
        "Additional filesystems require each exact declared cell without duplicates",
    )
    qualified, unavailable, summary = [], [], []
    for cell in cells:
        name = cell["format"]
        availability = cell.get("availability")
        require(
            isinstance(availability, dict) and not cell.get("error"),
            "Additional filesystem " + name + " contains an attempted qualification failure",
        )
        if cell.get("state") == "UNAVAILABLE":
            reason = availability.get("reason")
            require(
                availability.get("state") == "UNAVAILABLE"
                and isinstance(reason, str)
                and 1 <= len(reason.strip()) <= 2000
                and "qualification" not in cell,
                "Additional filesystem " + name + " has an invalid availability gap",
            )
            unavailable.append(name)
            summary.append({"format": name, "state": "UNAVAILABLE", "reason": reason})
            continue
        require(
            cell.get("state") == "PASS" and availability.get("state") == "AVAILABLE",
            "Additional filesystem " + name + " did not complete available native qualification",
        )
        evidence = cell.get("qualification")
        provenance(evidence, commit, "Additional filesystem " + name)
        require(
            evidence.get("format") == "ArchivistFilesystemQualification/1"
            and evidence.get("state") == "PASS"
            and evidence.get("success") is True
            and evidence.get("cleanup_complete") is True
            and evidence.get("cleanup_errors") == []
            and not evidence.get("retained_fixture")
            and not evidence.get("retain_fixture")
            and not evidence.get("error")
            and evidence.get("physical_media_qualification") == "NOT_PERFORMED"
            and evidence.get("requested_formats") == [name]
            and type(evidence.get("uid")) is int
            and evidence["uid"] > 0
            and type(evidence.get("effective_uid")) is int
            and evidence["effective_uid"] == evidence["uid"],
            "Additional filesystem "
            + name
            + " native work, cleanup or ordinary-user evidence is incomplete",
        )
        filesystems = evidence.get("filesystems")
        require(
            isinstance(filesystems, list)
            and len(filesystems) == 1
            and isinstance(filesystems[0], dict)
            and filesystems[0].get("format") == name,
            "Additional filesystem " + name + " report contains missing or foreign native cells",
        )
        item = filesystems[0]
        expected_roles = (
            ["source"]
            if name == "hfs"
            else ["source", "staging", "destination", "restore", "archive_source"]
        )
        checks = evidence.get("checks")
        require(
            isinstance(checks, list)
            and len(checks) == 1
            and isinstance(checks[0], dict)
            and checks[0].get("name") == "mounted-sources-one-staging-set"
            and checks[0].get("status") == "PASS"
            and type(checks[0].get("source_count")) is int
            and checks[0]["source_count"] == 1
            and isinstance(checks[0].get("namespaces"), dict)
            and set(checks[0]["namespaces"]) == {name}
            and isinstance(checks[0]["namespaces"][name], str)
            and bool(checks[0]["namespaces"][name])
            and item.get("roles") == expected_roles
            and item.get("on_disk_format") == name
            and item.get("format_observation", {}).get("returncode") == 0,
            "Additional filesystem "
            + name
            + " source, role or on-disk format binding is incomplete",
        )
        linux_filesystem_cell_evidence(item)
        independent = next(
            check for check in item["checks"] if check["name"] == "independent-cleanroom-restore"
        )
        require(
            independent.get("isolated_python") is True
            and independent.get("sources_at_recorded_paths") is False
            and independent.get("workspace_exists") is False
            and independent.get("command", {}).get("returncode") == 0
            and all(
                type(independent.get("restored_tree", {}).get(key)) is int
                and independent["restored_tree"][key] > 0
                for key in ("files", "directories")
            ),
            "Additional filesystem " + name + " independent recovery is incomplete",
        )
        qualified.append(name)
        summary.append({"format": name, "state": "PASS", "roles": expected_roles})
    state = "PASS" if not unavailable else "PARTIAL" if qualified else "NOT_QUALIFIED"
    require(
        row.get("state") == state
        and row.get("success") is (state == "PASS")
        and row.get("qualified_formats") == qualified
        and row.get("unavailable_formats") == unavailable
        and row.get("failed_formats") == [],
        "Additional filesystem summary contradicts its completed and unavailable cells",
    )
    return {
        "state": state,
        "source_head_sha": row["source_head_sha"],
        "source_tree_sha": row["source_tree_sha"],
        "source_dirty": False,
        "qualified_formats": qualified,
        "unavailable_formats": unavailable,
        "cells": summary,
        "physical_media_qualification": "NOT_PERFORMED",
        "native_aix_solaris_qualification": "NOT_PERFORMED",
    }


def extension_evidence(inputs, commit):
    """Require native integrations, not fixture tests presented as hardware evidence."""
    result = {}
    for name, minimum_checks in (
        ("everything", 5),
        ("btrfs", 12),
        ("ltfs", 10),
        ("filesystems", 1),
        ("scaling", 0),
    ):
        paths = list((inputs / ("extension-" + name)).rglob(name + ".json"))
        require(len(paths) == 1, "Expected exactly one " + name + " extension report")
        row = read(paths[0])
        provenance(row, commit, name)
        require(row.get("state") == "PASS", name + " extension qualification failed")
        checks = row.get("checks", [])
        names = []
        for check in checks:
            if isinstance(check, dict):
                require(check.get("status") == "PASS", name + " contains an incomplete check")
                check = check.get("name")
            require(isinstance(check, str) and check, name + " contains an unnamed check")
            names.append(check)
        require(
            len(names) >= minimum_checks and len(set(names)) == len(names),
            name + " extension check coverage is incomplete",
        )
        if name == "everything":
            require(
                row.get("qualification") == "native-live-everything" and row.get("version"),
                "Everything evidence does not identify a live native instance",
            )
            executables = row.get("executables", {})
            require(
                set(executables) == {"Everything.exe", "es.exe"}
                and all(
                    isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                    for value in executables.values()
                ),
                "Everything evidence has no exact executable identities",
            )
        elif name == "btrfs":
            require(
                row.get("format") == "ArchivistBtrfsQualification/1"
                and row.get("success") is True
                and row.get("cleanup_complete") is True,
                "Btrfs native qualification or owned-fixture cleanup is incomplete",
            )
            protection = row.get("source_media_protection", {})
            known = protection.get("state") == "PASS"
            require(
                protection.get("format") == "ArchivistSourceMediaNativeCheck/1"
                and protection.get("state") in ("PASS", "SKIP")
                and protection.get("source_payload_unchanged") is True
                and protection.get("output_not_created") is True
                and protection.get("physical_hardware_qualified") is False
                and protection.get("same_volume_control_refusal")
                == ("SOURCE_MEDIA_PROTECTED" if known else "SOURCE_MEDIA_UNKNOWN")
                and (
                    (
                        protection.get("snapshot_write_refusal") == "SOURCE_MEDIA_PROTECTED"
                        and isinstance(protection.get("observation"), dict)
                        and str(protection["observation"].get("volume", "")).startswith("btrfs:")
                    )
                    if known
                    else (
                        isinstance(protection.get("reason"), dict)
                        and protection["reason"].get("code") == "SOURCE_MEDIA_UNKNOWN"
                        and protection.get("snapshot_write_refusal") is None
                    )
                ),
                "Btrfs source-media observation/refusal evidence is missing or unsafe",
            )
        elif name == "ltfs":
            finalization = row.get("index_finalization", {})
            detached = row.get("detachment_observation", {})
            remounted = row.get("post_remount_readback", {})
            require(
                finalization.get("state") == "REPLICA_INDEX_FINALIZED"
                and finalization.get("adapter") == "ltfs-sync-xattr-v1"
                and detached.get("state") == "REPLICA_DETACHED_OBSERVED"
                and remounted.get("level") == "POST_REMOUNT_READBACK"
                and remounted.get("post_remount_candidate") is True
                and remounted.get("finalized_operation_id")
                == detached.get("finalized_operation_id")
                and finalization.get("observed", {}).get("volume_uuid")
                == remounted.get("observed", {}).get("volume_uuid")
                and type(finalization.get("observed", {}).get("index_generation")) is int
                and type(remounted.get("observed", {}).get("index_generation")) is int
                and remounted["observed"]["index_generation"]
                >= finalization["observed"]["index_generation"],
                "LTFS index finalization, observed detachment or post-remount readback evidence is incomplete",
            )
            require(
                row.get("qualification") == "native-ltfs-file-backend"
                and row.get("dummy_io") is False
                and row.get("physical_tape_qualification") == "NOT_PERFORMED",
                "LTFS file-backend evidence must not claim physical tape qualification",
            )
            require(
                row.get("success") is True
                and row.get("cleanup_complete") is True
                and row.get("cleanup_errors") == []
                and not row.get("retain_fixture")
                and not row.get("retained_fixture"),
                "LTFS native qualification or owned-fixture cleanup is incomplete",
            )
            require(
                type(row.get("uid")) is int
                and row["uid"] > 0
                and type(row.get("effective_uid")) is int
                and row["effective_uid"] > 0,
                "LTFS native fixture must run as an ordinary user",
            )
            fixture = row.get("fixture_build", {})
            patches = fixture.get("patches", [])
            expected_patch = {
                "url": "https://github.com/LinearTapeFileSystem/ltfs/pull/612",
                "commit": prepare_ltfs_fixture.PATCH_COMMIT,
                "path": prepare_ltfs_fixture.HEADER,
                "before_sha256": prepare_ltfs_fixture.BEFORE,
                "after_sha256": prepare_ltfs_fixture.AFTER,
            }
            require(
                fixture.get("format") == "ArchivistLTFSFixtureBuild/1"
                and fixture.get("upstream_repository")
                == "https://github.com/LinearTapeFileSystem/ltfs"
                and fixture.get("upstream_commit") == prepare_ltfs_fixture.UPSTREAM_COMMIT
                and fixture.get("pristine_upstream") is False
                and isinstance(patches, list)
                and len(patches) == 1
                and isinstance(patches[0], dict)
                and all(patches[0].get(key) == value for key, value in expected_patch.items()),
                "LTFS fixture dependency provenance differs from the pinned upstream and permission fix",
            )
            resume = row.get("cancellation_resume")
            require(
                LTFS_RESUME_CHECK in names and isinstance(resume, dict),
                "LTFS native cancellation/resume evidence is missing",
            )
            require(
                resume.get("state") == "PASS"
                and isinstance(resume.get("artifact"), str)
                and bool(resume["artifact"])
                and type(resume.get("prefix_bytes")) is int
                and type(resume.get("artifact_bytes")) is int
                and type(resume.get("resumed_bytes")) is int
                and 0 < resume["prefix_bytes"] < resume["artifact_bytes"]
                and resume["resumed_bytes"] == resume["artifact_bytes"] - resume["prefix_bytes"]
                and isinstance(resume.get("inode_before"), str)
                and bool(resume["inode_before"])
                and resume.get("inode_after") == resume["inode_before"]
                and resume.get("public_commit_present_before") is False
                and resume.get("verification_state") == "COPY_READBACK"
                and all(
                    isinstance(resume.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", resume[key])
                    for key in ("prefix_sha256", "copy_approval")
                ),
                "LTFS native cancellation/resume identity or byte accounting is incomplete",
            )
        elif name == "filesystems":
            require(
                row.get("format") == "ArchivistFilesystemQualification/1"
                and row.get("success") is True
                and row.get("cleanup_complete") is True
                and row.get("cleanup_errors") == []
                and row.get("physical_media_qualification") == "NOT_PERFORMED"
                and type(row.get("uid")) is int
                and row["uid"] > 0
                and type(row.get("effective_uid")) is int
                and row["effective_uid"] > 0,
                "Filesystem native qualification, cleanup or ordinary-user boundary is incomplete",
            )
            filesystems = row.get("filesystems")
            require(
                isinstance(filesystems, list)
                and len(filesystems) == len(REQUIRED_FILESYSTEMS)
                and all(isinstance(item, dict) for item in filesystems)
                and {item.get("format") for item in filesystems} == REQUIRED_FILESYSTEMS,
                "Filesystem qualification requires each of the six declared native formats",
            )
            for item in filesystems:
                linux_filesystem_cell_evidence(item)
        else:
            runs = row.get("runs", [])
            require(
                row.get("million_only") is True and len(runs) == 1,
                "Scaling qualification must run the exact million-entry fixture",
            )
            run = runs[0]
            measurement = run.get("measurement", {})
            counts = measurement.get("counts", {})
            invariant_names = {
                "counts_match_fixture",
                "membership_covers_each_file_and_directory",
                "exact_once_reported",
                "package_query_totals_match_plan",
                "expected_last_page_count",
                "acquisition_complete",
                "plan_ready",
            }
            invariants = measurement.get("invariants", {})
            query_names = {
                "first_package_page",
                "last_package_page",
                "package_detail",
                "first_member_page",
                "review_page",
                "estimate_page",
                "duplicate_coverage",
            }
            require(
                run.get("status") == "COMPLETE"
                and run.get("fixture", {}).get("expected_files") == 1_000_000
                and counts.get("files") == 1_000_000
                and counts.get("directories", 0) > 0
                and measurement.get("recorded_members") == counts["files"] + counts["directories"]
                and invariant_names <= set(invariants)
                and all(value is True for value in invariants.values())
                and query_names <= set(measurement.get("queries", {}))
                and bool(run.get("directory_cache_probe")),
                "Scaling counts, query evidence or invariants are incomplete",
            )
            for query in measurement["queries"].values():
                seconds = query.get("seconds")
                returned = query.get("rows_returned")
                require(
                    type(seconds) in (int, float)
                    and math.isfinite(seconds)
                    and seconds >= 0
                    and query.get("response_kind") in ("page", "list", "object")
                    and (
                        returned is None
                        if query.get("response_kind") == "object"
                        else type(returned) is int and 0 <= returned <= 100
                    ),
                    "Scaling query timing or bounded response evidence is incomplete",
                )
            cache = run["directory_cache_probe"]
            limits = cache.get("cache_limits", {})
            require(
                measurement.get("memory", {}).get("after_plan", {}).get("peak_rss_bytes", 0) > 0
                and 0 <= cache.get("entries", -1) <= limits.get("max_entries", -2)
                and 0
                <= limits.get("accounted_key_value_bytes", -1)
                <= limits.get("max_key_value_bytes", -2),
                "Scaling RSS or bounded cache evidence is incomplete",
            )
            require(
                row.get("implementation_frozen") is True
                and row.get("source_unchanged_during_run") is True
                and row.get("working_tree_still_matches_tested_snapshot") is True
                and row.get("temporary_root_exists_after_cleanup") is False
                and bool(row.get("tested_source_sha256"))
                and "setup_or_cleanup_error" not in row,
                "Scaling source identity or owned-fixture cleanup is incomplete",
            )
        result[name] = {
            "state": "PASS",
            "evidence": paths[0].relative_to(inputs).as_posix(),
            "sha256": sha256(paths[0]),
            "checks": len(names) if minimum_checks else len(row["runs"]),
        }
        if name == "btrfs":
            result[name]["source_media_protection"] = {
                key: protection.get(key)
                for key in (
                    "state",
                    "same_volume_control_refusal",
                    "snapshot_write_refusal",
                    "source_payload_unchanged",
                    "output_not_created",
                    "reason",
                    "physical_hardware_qualified",
                )
            }
    additional = list((inputs / "extension-filesystems").rglob("additional-filesystems.json"))
    require(len(additional) == 1, "Expected exactly one additional-filesystems report")
    result["additional-filesystems"] = {
        **additional_filesystem_evidence(read(additional[0]), commit),
        "evidence": additional[0].relative_to(inputs).as_posix(),
        "sha256": sha256(additional[0]),
    }
    for name, validate in (
        ("field", lambda row: check_field(row, commit)),
        ("scan-topology", scan_topology_evidence),
        ("filesystem-million", lambda row: check_tree(row, sparse=False)),
        ("sparse-sweep", lambda row: check_tree(row, sparse=True)),
        ("catalogue-boundaries", check_catalogue),
    ):
        paths = list((inputs / "extension-scaling").rglob(name + ".json"))
        require(len(paths) == 1, f"Expected exactly one {name} report")
        path = paths[0]
        evidence = read(path)
        provenance(evidence, commit, name)
        validate(evidence)
        result[name] = {
            "state": "PASS",
            "evidence": path.relative_to(inputs).as_posix(),
            "sha256": sha256(path),
        }
        if "runs" in evidence:
            result[name]["runs"] = len(evidence["runs"])
    for host in REQUIRED_NATIVE_FILESYSTEMS:
        name = "native-filesystems-" + host
        paths = list((inputs / ("extension-" + name)).rglob("native-filesystems.json"))
        require(len(paths) == 1, "Expected exactly one " + name + " extension report")
        row = read(paths[0])
        provenance(row, commit, name)
        native_filesystem_evidence(row, host)
        result[name] = {
            "state": "PASS",
            "evidence": paths[0].relative_to(inputs).as_posix(),
            "sha256": sha256(paths[0]),
            "cells": len(row["filesystems"]),
        }
    return result


def handoff_evidence(inputs, commit):
    """Admit all ordered native producer/receiver pairs and original control bytes."""
    from archivist import handoff

    def native(row, label, host, classification):
        provenance(row, commit, label)
        require(
            row.get("source_head_sha") == commit
            and re.fullmatch(r"[0-9a-f]{40}", row.get("source_tree_sha", ""))
            and row.get("source_dirty") is False
            and row.get("source_unchanged_during_run") is True
            and row.get("state") == "PASS"
            and row.get("cleanup") == "PASS"
            and row.get("host") == host
            and row.get("qualification") == classification
            and row.get("physical_media") == "NOT_PERFORMED",
            label + " lacks clean successful native evidence (not a local rehearsal)",
        )

    cells, producers, tree = [], {}, None
    for source, artifact in HANDOFF_ARTIFACTS.items():
        producer_path = inputs / artifact / "producer.json"
        stream = producer_path.with_name("plan.handoff.jsonl")
        producer = read(producer_path)
        native(producer, "Handoff producer", source, "native-" + source + "-producer")
        if tree is None:
            tree = producer["source_tree_sha"]
        require(producer["source_tree_sha"] == tree, "Handoff producer trees differ")
        require(
            stream.is_file()
            and not stream.is_symlink()
            and sha256(stream) == producer.get("file_sha256"),
            "Handoff original control bytes are absent or changed",
        )
        require(
            type(producer.get("control_bytes")) is int
            and producer["control_bytes"] == stream.stat().st_size
            and type(producer.get("producer_seconds")) in (int, float)
            and math.isfinite(producer["producer_seconds"])
            and producer["producer_seconds"] > 0,
            "Handoff producer measurement missing",
        )
        observed = handoff.inspect(stream)
        counts = observed["counts"]
        require(
            observed["header"]["producer_host"] == source
            and observed["header"]["producer_version"] == __version__
            and observed["sha256"] == producer.get("handoff_sha256")
            and counts == producer.get("counts")
            and counts["packages"] > 100
            and counts["files"] == 120
            and counts["selected_packages"] == counts["packages"],
            "Handoff selection or original producing identity differs",
        )
        project = producer_path.with_name(project_replay.PROJECT)
        transcript = producer_path.with_name(project_replay.TRANSCRIPT)
        require(
            all(path.is_file() and not path.is_symlink() for path in (project, transcript)),
            "Missing original editable project or command transcript",
        )
        plan = observed["header"]["plan"]
        expected_project = {
            "format": "AP2/12",
            "plan_id": plan["id"],
            "plan_fingerprint": plan["fingerprint"],
            "packages": counts["packages"],
            "project_sha256": sha256(project),
            "transcript_sha256": sha256(transcript),
        }
        require(
            canonical(producer.get("project")) == canonical(expected_project),
            "Handoff project or reference commands differ from the original plan",
        )
        producers[source] = {
            "project": expected_project,
            "producer": producer_path.relative_to(inputs).as_posix(),
            "control_stream": stream.relative_to(inputs).as_posix(),
            "control_sha256": sha256(stream),
            "counts": counts,
        }
        expected_digest = None
        for target in HANDOFF_ARTIFACTS:
            receiver_path = (
                inputs / ("extension-cross-host-" + target) / ("handoff-from-" + source + ".json")
            )
            receiver = read(receiver_path)
            native(receiver, "Handoff receiver", target, "native-" + source + "-to-" + target)
            require(
                receiver.get("producer_host") == source
                and receiver["source_tree_sha"] == tree
                and receiver.get("producer_file_sha256") == producer["file_sha256"]
                and receiver.get("handoff_sha256") == observed["sha256"]
                and receiver.get("counts") == counts
                and receiver.get("local_selection_packages") == counts["selected_packages"],
                "Handoff receiving identity, original control bytes or selection differs",
            )
            require(
                canonical(receiver.get("project_replay"))
                == canonical(
                    {
                        "state": "PASS",
                        "project": expected_project,
                        "commands": 3,
                        "sources_unbound": 2,
                        "membership_sha256": observed["sha256"],
                    }
                ),
                "Handoff editable project replay is missing or differs",
            )
            require(
                receiver.get("files_compared") == 120
                and receiver.get("empty_directories") == 2
                and re.fullmatch(r"[0-9a-f]{64}", receiver.get("expected_content_digest", ""))
                and receiver.get("expected_content_digest") == receiver.get("actual_content_digest")
                and receiver.get("independent_restore") == "PASS"
                and receiver.get("source_workspace_staging_absent") is True
                and receiver.get("overlap_refusal_before_bootstrap") is True
                and receiver.get("build_and_copy_intent_files") == "PASS"
                and receiver.get("protected_volume_independence") == "NOT_PERFORMED"
                and receiver.get("actual_client") == "NOT_PERFORMED",
                "Handoff independent recovery, scope, refusal or qualification boundary is incomplete",
            )
            require(
                receiver.get("refusals")
                == {
                    "changed_content": "HANDOFF_CONTENT_CHANGED",
                    "changed_membership": "HANDOFF_CHANGED",
                    "offline_source": "MISSING_PATH",
                    "no_plan_or_output_published": True,
                    "offline_before_bootstrap": True,
                },
                "Handoff changed or unavailable source refusal evidence is incomplete",
            )
            if expected_digest is None:
                expected_digest = receiver["expected_content_digest"]
            require(
                receiver["expected_content_digest"] == expected_digest,
                "Handoff receiver oracle differs between hosts",
            )
            seconds = receiver.get("seconds")
            require(
                isinstance(seconds, dict)
                and set(seconds)
                == {"reconcile", "build", "register_and_copy", "standalone_restore"}
                and all(
                    type(value) in (int, float) and math.isfinite(value) and value > 0
                    for value in seconds.values()
                ),
                "Handoff phase measurements missing",
            )
            cells.append(
                {
                    "producer_host": source,
                    "receiver_host": target,
                    "state": "PASS",
                    "receiver": receiver_path.relative_to(inputs).as_posix(),
                    "receiver_sha256": sha256(receiver_path),
                    "files_compared": receiver["files_compared"],
                    "seconds": seconds,
                    **producers[source],
                }
            )
    require(len(cells) == 9, "Native handoff matrix is incomplete")
    return {
        "state": "PASS",
        "classification": "native software handoff",
        "matrix": cells,
        "producers": producers,
        "physical_media": "NOT_PERFORMED",
        "actual_client": "NOT_PERFORMED",
        "protected_volume_independence": "NOT_PERFORMED",
    }


def assembly_channel(version, commit):
    """Bind every assembly to its clean checkout, including unversioned alpha rehearsals."""
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "Expected an exact source commit")
    require(REVISION == commit, "Assembly requires the matching clean source revision")
    if re.fullmatch(r"3\.0\.0-alpha\.g[0-9a-f]{12}", version):
        require(
            version.endswith(".g" + commit[:12]),
            "Development build does not match the rehearsal commit",
        )
        return "development"
    return release_channel(version)


def prepare(inputs, output, commit, run_url):
    channel = assembly_channel(__version__, commit)
    require(not output.exists(), "Release output must be new")
    qualified = inputs / "qualified-distributions"
    native = sorted(inputs.glob("tests-*/native-validation.json"))
    jobs = {path.parent.name for path in native}
    require(
        jobs == REQUIRED_NATIVE_JOBS and len(native) == len(REQUIRED_NATIVE_JOBS),
        "Native qualification matrix is incomplete or unexpected: missing="
        + ",".join(sorted(REQUIRED_NATIVE_JOBS - jobs))
        + "; unexpected="
        + ",".join(sorted(jobs - REQUIRED_NATIVE_JOBS)),
    )
    native_results = []
    for path in native:
        row = read(path)
        provenance(row, commit, "Native")
        require(
            row.get("source_dirty") is False
            and row.get("source_unchanged_during_run") is True
            and all(
                type(row.get(key)) is int and row[key] >= 0
                for key in ("run", "passed", "failed", "errors", "skipped")
            )
            and row["run"] > 0
            and row["failed"] == 0
            and row["errors"] == 0
            and row["passed"] + row["skipped"] == row["run"]
            and isinstance(row.get("tests"), list)
            and len(row["tests"]) == row["run"]
            and all(test.get("status") in ("PASS", "SKIP") for test in row["tests"])
            and sum(test["status"] == "PASS" for test in row["tests"]) == row["passed"]
            and isinstance(row.get("python"), str)
            and row["python"].startswith(path.parent.name.rsplit("-", 1)[1] + "."),
            "Native qualification is incomplete or failed",
        )
        native_results.append(
            {
                "job": path.parent.name,
                **{
                    key: row.get(key)
                    for key in (
                        "platform",
                        "python",
                        "sqlite",
                        "run",
                        "passed",
                        "failed",
                        "errors",
                        "skipped",
                    )
                },
            }
        )
    browser, browser_workflows = [], []

    def qualify_browser(path, engine, fallback=False):
        row = read(path)
        provenance(row, commit, "Browser " + engine + (" fallback" if fallback else ""))
        browser_evidence(row, engine, fallback=fallback)
        checked, _, _images = build_tutorial.load_evidence(path.parent, commit)
        require(checked == row, "Browser evidence changed during qualification")
        browser_workflows.append(
            {
                "engine": engine,
                "dialog": "fallback" if fallback else "native",
                "report": path.relative_to(inputs).as_posix(),
                "sha256": sha256(path),
                "source_commit": commit,
                "source_dirty": False,
                "completed_checks": row["count"],
                "screenshots": len(row["screenshots"]),
                "workflows": {key: row[key] for key in build_tutorial.WORKFLOWS},
            }
        )
        return row

    for engine in ("chromium", "firefox", "webkit"):
        path = inputs / ("browser-" + engine) / "native" / "gui-validation.json"
        browser.append(qualify_browser(path, engine))
    qualify_browser(
        inputs / "browser-chromium" / "fallback" / "gui-validation.json",
        "chromium",
        fallback=True,
    )
    usability_hosts = []
    for host, system in (
        ("ubuntu-22.04", "Linux"),
        ("windows-2022", "Windows"),
        ("macos-15-intel", "Darwin"),
    ):
        path = inputs / ("browser-usability-" + host) / "usability.json"
        row = read(path)
        provenance(row, commit, "First-use browser host")
        require(
            row.get("status") == "PASS"
            and row.get("source_dirty") is False
            and row.get("system") == system
            and row.get("browser") == "chromium"
            and isinstance(row.get("browser_version"), str)
            and re.fullmatch(r"[1-9][0-9]*(?:\.[0-9]+)+", row["browser_version"])
            and row.get("javascript_errors") == []
            and row.get("failure") is None,
            "First-use browser host evidence is incomplete or failed",
        )
        usability_evidence(row)
        desktop = portable_desktop_evidence(row.get("portable_desktop"), system, commit)
        usability_hosts.append(
            {
                "host": host,
                "system": system,
                "report": path.relative_to(inputs).as_posix(),
                "sha256": sha256(path),
                "browser_version": row["browser_version"],
                "source_commit": commit,
                "portable_desktop": desktop,
                "status": "PASS",
            }
        )
    package = read(qualified / "python-distribution-check" / "qualification.json")
    floor = read(inputs / "python38-distribution-proof" / "qualification.json")
    for row in (package, floor):
        provenance(row, commit, "Python distribution")
        require(
            row.get("state") == "PASS",
            "Python distribution qualification is incomplete or failed",
        )
    portable = read(qualified / "dist" / "build-receipt.json")
    provenance(portable, commit, "Portable build")
    require(portable.get("version") == __version__, "Portable distribution version mismatch")
    checks = read(qualified / "packaging-validation.json")
    require(
        isinstance(checks, list) and len(checks) == 2,
        "Portable distribution qualification is incomplete or failed",
    )
    installation = None
    for row in checks:
        provenance(row, commit, "Portable check")
        require(row.get("installer") == "PASS", "Portable installer check failed")
        lifecycle = installer_evidence(row.get("installer_lifecycle"))
        require(
            installation is None or installation == lifecycle,
            "Portable installer results differ between distributions",
        )
        installation = lifecycle
        require(row.get("isolated_launcher") == "PASS", "Portable launcher check failed")
    require(len({row.get("archive") for row in checks}) == 2, "Duplicate portable check")
    reader = sha256(ROOT / "source/recovery.py")
    require(
        installation["standalone_restore"]["helper_sha256"] == reader,
        "Portable recovery reader differs from qualified source",
    )
    for report in (package, floor):
        installed = installer_evidence(report.get("sdist_installer_lifecycle"))
        wheel = installed_recovery_evidence(report.get("standalone_restore"), wheel=True)
        require(
            installed == installation and wheel["helper_sha256"] == reader,
            "Python recovery reader or source installation differs from portable qualification",
        )
    extensions = extension_evidence(inputs, commit)
    extensions["adversarial"] = adversarial_evidence(inputs, commit, __version__)
    extensions["cross-host"] = cross_host_evidence(inputs, commit, __version__)
    extensions["recovery-orders"] = recovery_order_evidence(
        inputs, commit, __version__, extensions["cross-host"]["source_tree_sha"]
    )
    extensions["handoff"] = handoff_evidence(inputs, commit)
    assets = {}
    for row in portable["artifacts"]:
        path = qualified / "dist" / row["file"]
        require(
            path.name == row["file"] and not path.is_symlink() and sha256(path) == row["sha256"],
            "Portable distribution checksum mismatch",
        )
        require(
            any(
                check.get("archive") == path.name and check.get("sha256") == row["sha256"]
                for check in checks
            ),
            "Portable qualified bytes do not match the built distribution",
        )
        assets[path] = row["sha256"]
    zips = [row for row in portable["artifacts"] if row["file"].endswith(".zip")]
    require(len(zips) == 1, "Expected exactly one qualified portable ZIP")
    for host in usability_hosts:
        launched = host["portable_desktop"]
        require(
            launched["sha256"] == zips[0]["sha256"]
            and launched["sealed_files"] == portable.get("source_files")
            and launched["installer_lifecycle"] == installation,
            "The first-use ZIP differs from the qualified distribution on " + host["host"],
        )
    for row in package["artifacts"]:
        path = qualified / "python-distribution-check" / Path(row["file"]).name
        require(
            not path.is_symlink() and sha256(path) == row["sha256"],
            "Python distribution checksum mismatch",
        )
        assets[path] = row["sha256"]
    require(
        len(portable["artifacts"]) == len(package["artifacts"]) == 2
        and {path.name for path in assets} == check_downloads.distribution_names(__version__),
        "Expected four distinct, qualified distributions for this version",
    )
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = "Unreleased" if channel == "development" else __version__
    notes = release_notes(changelog, heading, commit, run_url)
    output.mkdir(parents=True)
    tutorial_name = "archivist-" + __version__ + "-tutorial.zip"
    tutorial = build_tutorial.build(
        inputs / "browser-chromium" / "native", output / tutorial_name, commit
    )
    tutorial_report = browser_workflows[0]
    require(
        tutorial["browser_report_sha256"] == tutorial_report["sha256"],
        "Tutorial browser report changed after qualification",
    )
    # A short or damaged copy must not become its own reference digest.
    approved = {path.name: digest for path, digest in assets.items()}
    approved[tutorial_name] = tutorial["sha256"]
    for path in assets:
        shutil.copyfile(path, output / path.name)
    receipt = {
        "version": __version__,
        "product_version": __version__,
        "release_channel": channel,
        "source_commit": commit,
        "workflow_run": run_url,
        "native_jobs": len(native),
        "native_results": native_results,
        "browser_engines": [
            {"engine": row["browser"], "version": row["browser_version"]} for row in browser
        ],
        "browser_workflows": browser_workflows,
        "browser_usability_hosts": usability_hosts,
        "installer_lifecycle": installation,
        "tutorial": {
            "artifact": tutorial_name,
            "sha256": tutorial["sha256"],
            "bytes": tutorial["bytes"],
            "screenshots": tutorial["screenshots"],
            "source_commit": commit,
            "source_dirty": False,
            "browser": "chromium",
            "dialog": "native",
            "browser_report": tutorial_report["report"],
            "browser_report_sha256": tutorial_report["sha256"],
            "physical_hardware_qualified": False,
        },
        "python_floor_build": "PASS",
        "dialog_fallback": "PASS",
        "extension_qualifications": extensions,
        "physical_tape_qualification": "NOT_PERFORMED",
        "authenticity": "Checksums detect changes; this release is not cryptographically signed.",
    }
    receipt_bytes = (json.dumps(receipt, indent=2) + "\n").encode("utf-8")
    approved["release-receipt.json"] = hashlib.sha256(receipt_bytes).hexdigest()
    (output / "release-receipt.json").write_bytes(receipt_bytes)
    handoff_files = {
        inputs / folder / name
        for folder in HANDOFF_ARTIFACTS.values()
        for name in ("plan.handoff.jsonl", project_replay.PROJECT)
    }
    with zipfile.ZipFile(
        output / "qualification-evidence.zip", "x", zipfile.ZIP_DEFLATED
    ) as archive:
        for path in sorted(inputs.rglob("*")):
            corpus_input = path.suffix == ".zip" and path.relative_to(inputs).parts[0].startswith(
                "extension-cross-host-corpus-"
            )
            if path.is_file() and (
                path.suffix in (".json", ".log", ".png") or corpus_input or path in handoff_files
            ):
                require(not path.is_symlink(), "Linked qualification input")
                archive.write(path, path.relative_to(inputs).as_posix())
    approved["qualification-evidence.zip"] = sha256(output / "qualification-evidence.zip")
    seal = "".join(f"{approved[name]}  {name}\n" for name in sorted(approved)).encode("ascii")
    (output / "SHA256SUMS").write_bytes(seal)
    check_downloads.verify_assets(
        output, hashlib.sha256(seal).hexdigest(), commit, run_url, __version__, channel
    )
    (ROOT / "release-notes.md").write_text(notes, encoding="utf-8")
    return receipt


def release_notes(changelog, version, commit, run_url):
    """Use the changelog summary first; let GitHub wrap ordinary Markdown prose."""
    marker = re.compile(r"^## \[" + re.escape(version) + r"\][^\n]*\n", re.MULTILINE)
    section = marker.search(changelog)
    require(section is not None, "Changelog has no entry for this version")
    body = changelog[section.end() :].split("\n## ", 1)[0].strip()
    require(body and not body.startswith("#"), "Release notes need a concise summary first")
    lines = []
    fenced = False
    for line in body.splitlines():
        value = line.rstrip()
        if value.lstrip().startswith(("```", "~~~")):
            lines.append(line)
            fenced = not fenced
            continue
        # Blank lines, headings, list starts, tables, quotes and indented
        # code are structural, not wrapped prose. Preserve intentional blocks.
        structural = not value or re.match(r"^\s*(?:#{1,6} |[-*+] |\d+\. |\| |>| {4}|\t)", line)
        previous = lines[-1] if lines else ""
        previous_structural = not previous or re.match(r"^\s*(?:#{1,6} |\||>| {4}|\t)", previous)
        if fenced or structural or previous_structural:
            lines.append(line)
        else:
            lines[-1] = previous.rstrip() + " " + value.lstrip()
    return "\n".join(lines).strip() + (
        "\n\nQualified source: `" + commit + "`. [Workflow evidence](" + run_url + ").\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-url", required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.inputs, args.output, args.commit, args.run_url), indent=2))


if __name__ == "__main__":
    main()
