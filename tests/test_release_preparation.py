"""Release preparation rejects failed/stale evidence and changed qualified bytes."""

import ast
from collections import Counter
import copy
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts import build_tutorial, portable_desktop, prepare_ltfs_fixture, prepare_release
from scripts.field_evidence import CASES, check_field
from test_scale_evidence import catalogue_fixture, tree_fixture
from test_patch_release_support import write_adversarial_evidence, write_cross_host_evidence
from test_tutorial_builder import (
    synthetic_operation_details,
    synthetic_tutorial_images,
    synthetic_usability,
)


FIXTURE_VERSION = "3.0.0-beta.1"
FIXTURE_COMMIT = "a" * 40
PORTABLE = "archivist-" + FIXTURE_VERSION
PACKAGE = "archivist_archive-3.0.0b1"
READER = (prepare_release.ROOT / "source/recovery.py").read_bytes()


def synthetic_recovery(**changes):
    return {
        "state": "RESTORED_VERIFIED",
        "copy_readbacks": 2,
        "files": 3,
        "logical_bytes": 2118,
        "empty_directories": 1,
        "selected_files": 1,
        "selected_bytes": 34,
        "helper_sha256": hashlib.sha256(READER).hexdigest(),
        "interpreter_flags": ["-I", "-S"],
        "scratch_empty": True,
        **changes,
    }


def synthetic_installation(**changes):
    return {
        "active": "1" * 64,
        "synthetic_previous": "2" * 64,
        "interrupted_before_switch": 71,
        "resumed": True,
        "rolled_back": True,
        "reactivated": True,
        "preserved_other_files": True,
        "standalone_restore": synthetic_recovery(),
        **changes,
    }


def synthetic_field(commit):
    events = [dict(event="runtime", source=commit, system="Linux-test", python="3.12", sqlite="3")]
    events.extend(
        dict(
            event="scan",
            field=field,
            value=value,
            observed=observed,
            errors=errors,
            issues=issues,
            state="REVIEW" if issues else "COMPLETE",
        )
        for field, value, observed, errors, issues in CASES
    )
    events.append(
        dict(
            event="plan",
            exact_once=True,
            packages=[
                ["A", "", "READY", 73, 342700000, 342897664],
                ["B", "", "READY", 299, 136620088, 137469952],
                ["C", "", "METADATA", 0, 0, 20480],
            ],
        )
    )
    events.append(
        dict(
            event="transfer",
            build="COMPLETE",
            readback="COPY_READBACK",
            verify="CONTENTS_VERIFIED",
            matched_files=372,
            matched_subdirectories=3,
            logical=479320088,
        )
    )
    return dict(source_dirty=False, events=events)


def synthetic_upgrade(**changes):
    control = synthetic_installation()
    del control["synthetic_previous"]
    control.update(
        previous_install=prepare_release.BETA1_INSTALL,
        previous_version="3.0.0-beta.1",
        previous_sha256=prepare_release.BETA1_ZIP,
        previous_catalogue_sha256="f" * 64,
        previous_restore=synthetic_recovery(helper_sha256=prepare_release.BETA1_READER),
    )
    return dict(control, **changes)


def synthetic_desktop(system, commit):
    return dict(
        status="PASS",
        launcher={"Windows": "GUI.cmd", "Darwin": "GUI.command", "Linux": "GUI.sh"}[system],
        sha256="3" * 64,
        sealed_files=450,
        resource_trial=dict(
            samples=200,
            max_tree_rss_bytes=50000000,
            max_process_rss_bytes=36000000,
            max_trial_file_bytes=1500000,
            desktop_after_review_rss_bytes=44000000,
            extracted_file_bytes=12000000,
            recovery=synthetic_recovery(
                version=FIXTURE_VERSION,
                source_commit=commit,
                available_cpus=1,
                headroom_bytes=None,
                temporary_directory_removed=True,
            ),
        ),
        version=FIXTURE_VERSION,
        source_commit=commit,
        display=dict(locale="de-DE", ratio=2, width=320, scroll=320, touch=1, root_px=32),
        keyboard_tabs=dict(review=3, approve=2, scan=7, cancel=3),
        native_zoom=dict(
            initial=1,
            actual=2,
            pinch=1,
            before=dict(width=1366, ratio=1.25),
            after=dict(width=683, ratio=2.5, scroll=683),
            keyboard=dict(scan=10, cancel=3),
            focus_returned=True,
            accessible_review=True,
        ),
        project_tabs=dict(
            stale_close_retired=True,
            same_plan=True,
            current_closed=True,
            jobs=["ram_plan", "sample", "ram_discard"],
            persisted_plans=0,
        ),
        pending_until_approval=True,
        focus_returned=True,
        accessible_review=True,
        cancelled_without_scan=True,
        clean_exit=True,
        installer_lifecycle=synthetic_installation(),
        beta1_upgrade=synthetic_upgrade(),
    )


def synthetic_additional_filesystems(commit, core):
    """Schema fixtures only: these records never claim an actual native run."""
    report = {
        "format": "ArchivistAdditionalFilesystems/1",
        "source_commit": commit,
        "source_head_sha": commit,
        "source_tree_sha": "c" * 40,
        "source_dirty": False,
        "source_unchanged_during_run": True,
        "product_version": FIXTURE_VERSION,
        "required_core_formats_unchanged": ["fat32", "exfat", "ntfs", "ext4", "xfs", "btrfs"],
        "physical_media_qualification": "NOT_PERFORMED",
        "native_aix_solaris_qualification": "NOT_PERFORMED",
        "state": "PASS",
        "success": True,
        "qualified_formats": list(prepare_release.ADDITIONAL_FILESYSTEMS),
        "unavailable_formats": [],
        "failed_formats": [],
        "cells": [],
    }
    template = next(row for row in core["filesystems"] if row["format"] == "ext4")
    for name in prepare_release.ADDITIONAL_FILESYSTEMS:
        item = copy.deepcopy(template)
        driver = "ext4" if name == "ext3" else name
        roles = (
            ["source"]
            if name == "hfs"
            else ["source", "staging", "destination", "restore", "archive_source"]
        )
        item.update(
            format=name,
            driver=driver,
            on_disk_format=name,
            roles=roles,
            format_observation={"returncode": 0},
        )
        item["initial_inspection"]["filesystem"]["driver"] = driver
        if name == "hfs":
            item.pop("readonly_inspection")
            item.pop("codecs")
            item["initial_inspection"]["read_only"] = True
            item["formatter_state"] = {"created_exclusively": True, "cleanup_complete": True}
            item["checks"] = [
                {"name": check, "status": "PASS"}
                for check in sorted(prepare_release.HFS_SOURCE_CHECKS)
            ]
            by_name = {check["name"]: check for check in item["checks"]}
            by_name["read-only-source-observed"].update(
                baseline="logical-files-v1",
                native_resource_forks="NOT_QUALIFIED",
                output_roles="NOT_QUALIFIED",
            )
            by_name["host-staging-and-copy-readback"]["state"] = "COPY_READBACK"
        else:
            by_name = {check["name"]: check for check in item["checks"]}
            by_name["native-restore-output"]["destination_filesystem"]["driver"] = driver
        by_name["independent-cleanroom-restore"].update(
            isolated_python=True,
            sources_at_recorded_paths=False,
            workspace_exists=False,
            restored_tree={"files": 3, "directories": 2},
            command={"returncode": 0},
        )
        report["cells"].append(
            {
                "format": name,
                "state": "PASS",
                "availability": {"state": "AVAILABLE", "driver": driver},
                "qualification": {
                    "format": "ArchivistFilesystemQualification/1",
                    "source_commit": commit,
                    "product_version": FIXTURE_VERSION,
                    "state": "PASS",
                    "success": True,
                    "cleanup_complete": True,
                    "cleanup_errors": [],
                    "physical_media_qualification": "NOT_PERFORMED",
                    "requested_formats": [name],
                    "uid": 1000,
                    "effective_uid": 1000,
                    "checks": [
                        {
                            "name": "mounted-sources-one-staging-set",
                            "status": "PASS",
                            "source_count": 1,
                            "namespaces": {name: "synthetic-namespace"},
                        }
                    ],
                    "filesystems": [item],
                },
            }
        )
    return report


def unavailable_additional_cells(report, names):
    for cell in report["cells"]:
        if cell["format"] in names:
            name = cell["format"]
            cell.clear()
            cell.update(
                format=name,
                state="UNAVAILABLE",
                availability={
                    "state": "UNAVAILABLE",
                    "reason": "Synthetic unavailable driver fixture",
                },
            )
    report["qualified_formats"] = [
        cell["format"] for cell in report["cells"] if cell["state"] == "PASS"
    ]
    report["unavailable_formats"] = [
        cell["format"] for cell in report["cells"] if cell["state"] == "UNAVAILABLE"
    ]
    report["state"] = "PARTIAL" if report["qualified_formats"] else "NOT_QUALIFIED"
    report["success"] = False


class BrowserCoverageTests(unittest.TestCase):
    def test_every_required_check_has_a_matching_browser_observation(self):
        # The release fixtures below synthesize reports from the gate itself.
        # Check the independent emitter before provisioning native runners.
        source = prepare_release.ROOT / "scripts" / "check_gui.py"
        calls = ast.walk(ast.parse(source.read_text(encoding="utf-8")))
        labels = Counter(
            call.args[0].value
            for call in calls
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "passed"
            and call.args
            and isinstance(call.args[0], ast.Constant)
        )
        required = prepare_release.REQUIRED_BROWSER_CHECKS
        self.assertEqual({label: labels[label] for label in required if labels[label] != 1}, {})


class ReleasePreparationTests(unittest.TestCase):
    def setUp(self):
        version = mock.patch.object(prepare_release, "__version__", FIXTURE_VERSION)
        version.start()
        self.addCleanup(version.stop)
        revision = mock.patch.object(prepare_release, "REVISION", FIXTURE_COMMIT)
        revision.start()
        self.addCleanup(revision.stop)
        # Unit fixture only: actual native cross-host evidence is exercised by
        # qualify_handoff.py and the real release workflow, not by fake receipts.
        gate = mock.patch.object(
            prepare_release, "handoff_evidence", return_value={"state": "SYNTHETIC_TEST_ONLY"}
        )
        gate.start()
        self.addCleanup(gate.stop)

    def fixture(self, root):
        (root / "source").mkdir()
        (root / "source/recovery.py").write_bytes(READER)
        inputs = root / "inputs"
        commit = FIXTURE_COMMIT

        def write(name, value):
            path = inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(value, dict):
                value = {"source_commit": commit, "product_version": FIXTURE_VERSION, **value}
            path.write_text(json.dumps(value), encoding="utf-8")

        # Synthetic gate inputs use actual emitter schemas and declared check
        # names. They are never saved or advertised as native qualification.
        for job in prepare_release.REQUIRED_NATIVE_JOBS:
            write(
                job + "/native-validation.json",
                {
                    "source_dirty": False,
                    "source_unchanged_during_run": True,
                    "run": 1,
                    "passed": 1,
                    "skipped": 0,
                    "failed": 0,
                    "errors": 0,
                    "python": job.rsplit("-", 1)[1] + ".0 synthetic fixture",
                    "platform": "Synthetic gate fixture",
                    "tests": [{"test": "synthetic.release_gate_fixture", "status": "PASS"}],
                },
            )

        def browser(engine, fallback=False):
            names = sorted(prepare_release.REQUIRED_BROWSER_CHECKS) + [
                "Modal keyboard focus cycle, Escape dismissal and focus return using "
                + ("fallback dialog" if fallback else "native dialog")
            ]
            return {
                "status": "PASS",
                "source_dirty": False,
                "browser": engine,
                "browser_version": "100.0.0",
                "playwright_version": "1.65.2",
                "forced_dialog_fallback": fallback,
                "parity_percent": 5,
                "user_xattrs_requested": True,
                "failure": None,
                "javascript_errors": [],
                "operation_details_workflow": synthetic_operation_details(),
                "usability_workflow": synthetic_usability(),
                "screenshots": synthetic_tutorial_images(
                    inputs / ("browser-" + engine) / ("fallback" if fallback else "native")
                ),
                "workspace_permission_workflow": {
                    "status": "PASS",
                    "startup_created_workspace": False,
                    "review_created_workspace": False,
                    "path_edit_revoked_review": True,
                    "explicit_confirmation_created_workspace": True,
                    "unapproved_other_path_created": False,
                },
                "settings_workflow": {
                    "status": "PASS",
                    "save_cancel": True,
                    "atomic_rejection": True,
                    "stale_revision_refused": True,
                    "filesystem_default": True,
                    "scoped_reset": True,
                    "per_plan_overrides_preserve_defaults": True,
                },
                "live_jobs_workflow": {
                    "status": "PASS",
                    "same_card": True,
                    "same_focused_control": True,
                    "accessible_job_controls": True,
                    "duplicate_status_updates": 0,
                    "selection_retained": True,
                    "disclosure_open": True,
                    "narrow_keyboard_navigation": True,
                    "reduced_motion_preference": True,
                    "synthetic_history_rows": 150,
                    "poll_cycles": 100,
                    "active_count": 1,
                    "actual_active_job": "synthetic-paused-job",
                    "active_job": "synthetic-paused-job",
                    "scroll_change": 0,
                },
                "request_recovery_workflow": {
                    "status": "PASS",
                    "lost_acknowledgement_after_durable_acceptance": True,
                    "same_job_id": True,
                    "headers_deadline_and_reconnect": True,
                    "body_deadline_and_reconnect": True,
                    "submission_count": 1,
                },
                "diagnostics_workflow": {
                    "status": "PASS",
                    "default_paths_omitted": True,
                    "private_intent_excluded": True,
                    "shared_backend_export": True,
                    "selected_job_id": "synthetic-paused-job",
                    "sha256": "d" * 64,
                },
                "durable_jobs_workflow": {
                    "status": "PASS",
                    "job_id": "synthetic-paused-job",
                    "pause_acknowledged": True,
                    "reviewed_retry": True,
                    "retry_drained_preferences": True,
                    "attempts": 2,
                    "same_frozen_arguments": True,
                },
                "source_observation_workflow": {
                    "status": "PASS",
                    "source_id": "synthetic-source",
                    "baseline_observation": "synthetic-observation-1",
                    "new_observation": "synthetic-observation-2",
                    "same_source_id": True,
                    "immutable_baseline": True,
                    "diff_rendered": True,
                    "content_evidence_limit_visible": True,
                },
                "staging_pool_workflow": {
                    "status": "PASS",
                    "members": 2,
                    "actual_capacity_domains": 1,
                    "physical_disks_qualified": False,
                    "revision_checked": True,
                    "offline_member_reported": True,
                    "separate_sets_built": 2,
                    "reservations_verified": True,
                    "release_deleted_files": False,
                },
                "collection_restore_workflow": {
                    "status": "PASS",
                    "source_roots_absent": True,
                    "first_set_absent_on_continue": True,
                    "owned_session_retained": True,
                    "waiting_unpublished": True,
                    "exact_file_comparison": True,
                    "sets": 2,
                },
                "mixed_media_workflow": {
                    "status": "PASS",
                    "capacities": [1000000000, 2000000000],
                    "adapters": ["disk", "ltfs"],
                    "physical_media_qualified": False,
                },
                "external_artifacts_workflow": {
                    "status": "PASS",
                    "full_readback": True,
                    "registered_packages": 1,
                },
                "media_attachment_workflow": {
                    "status": "PASS",
                    "historical_evidence_boundary": True,
                },
                "transport_workflow": {
                    "status": "PASS",
                    "creation_readback": True,
                    "image_inspection": True,
                    "decoded_groups_verified": 1,
                    "physical_tape_qualified": False,
                },
                "native_controls_workflow": {
                    "status": "PASS",
                    "opt_ins_default_false": True,
                    "unchecked_submission_blocked": True,
                    "invalid_device_refused": True,
                    "native_write_performed": False,
                    "physical_tape_qualified": False,
                },
                "retention_workflow": {
                    "status": "PASS",
                    "same_capacity_domain_refused": True,
                    "destructive_movement_performed": False,
                    "staging_retained": True,
                    "physical_independence_qualified": False,
                },
                "preference_ordering": {
                    "status": "PASS",
                    "held_writer_lock": True,
                    "queued_before_release": 0,
                    "submitted_before_release": 0,
                    "submitted_after_release": 1,
                    "plan_state": "COMPLETE",
                    "delay_seconds": 0.25,
                },
                "workspace_binding": {
                    "status": "PASS",
                    "generation_rotated": True,
                    "initiating_tab_refreshed": True,
                    "stale_tab_code": "WORKSPACE_CHANGED",
                    "stale_http_status": 400,
                    "stale_task_queued": False,
                    "unexpected_destination_created": False,
                },
                "multi_source_staging": {
                    "status": "PASS",
                    "sources": 2,
                    "other_source_offline_each_build": True,
                    "first_state": "PARTIAL_PLAN",
                    "final_state": "COMPLETE",
                    "initial_packages": ["P000001"],
                    "final_packages": ["P000001", "P000002"],
                    "same_archive_set": True,
                    "same_staging_directory": False,
                    "staging_relocated_after_first_build": True,
                    "build_id": "synthetic-build",
                    "initial_staging_path": "/synthetic/old-staging",
                    "final_staging_path": "/synthetic/new-staging",
                    "preservation_retained": True,
                    "parity_percent_retained": 5,
                },
                "staging_reconnect": {
                    "status": "PASS",
                    "state": "STAGING_REBOUND",
                    "build_id": "synthetic-build",
                    "plan_id": "synthetic-plan",
                    "old_path": "/synthetic/old-staging",
                    "path": "/synthetic/new-staging",
                    "source_offline": True,
                    "ordinary_continue_refused": True,
                    "review_read_only": True,
                    "review_started_at_top": True,
                    "explicit_confirmation": True,
                    "build_not_started": True,
                    "catalogue_unchanged": True,
                    "committed_objects_unchanged": True,
                    "packages_verified": 1,
                    "encoded_bytes_verified": 100,
                    "committed_object_count": 10,
                    "catalogue_sha256": "e" * 64,
                },
                "media_copy_handoff": {
                    "status": "PASS",
                    "measured_selection": True,
                    "stored_selection": True,
                    "compact_request": True,
                    "selection_count": 2,
                    "selection_digest": "a" * 64,
                    "package_ids": ["P000001", "P000002"],
                    "expected_plan_id": "synthetic-plan",
                    "preserved_source_path": True,
                    "copy_state": "COPY_READBACK",
                },
                "native_metadata_workflow": {
                    "status": "PASS",
                    "backend_profiles": True,
                    "restore_policy_bound": True,
                    "continuation_preserves_policy": True,
                    "ordinary_fixture_no_native_stream_claim": True,
                    "native_stream_fidelity_qualified": False,
                },
                "ltfs_lifecycle_workflow": {
                    "status": "PASS",
                    "explicit_steps_visible": True,
                    "native_observation_refused_incompatible_registration": True,
                    "finalization_not_submitted": True,
                    "archive_and_marker_unchanged": True,
                    "native_ltfs_success_qualified": False,
                    "physical_tape_qualified": False,
                },
                "archive_fleet_workflow": {
                    "status": "PASS",
                    "catalogued_packages": 2,
                    "offline_package_lookup": True,
                    "immutable_selection": True,
                    "paged_targets_keyboard": True,
                    "target_count": 2,
                    "partial_state": "PARTIAL",
                    "resumed_state": "COMPLETE",
                    "successful_replica_reused": True,
                    "source_retained": True,
                    "physical_disconnect_tested": False,
                },
                "history_maintenance_workflow": {
                    "status": "PASS",
                    "review_before_export": True,
                    "removed_progress_records": 18,
                    "export_sha256": "f" * 64,
                    "independent_export_readback": True,
                    "authoritative_job_evidence_retained": True,
                    "database_file_shrink_claimed": False,
                },
                "count": len(names),
                "checks": [{"check": name, "result": "PASS"} for name in names],
            }

        for engine in ("chromium", "firefox", "webkit"):
            write(
                "browser-" + engine + "/native/gui-validation.json",
                browser(engine),
            )
        write(
            "browser-chromium/fallback/gui-validation.json",
            browser("chromium", fallback=True),
        )
        qualified = inputs / "qualified-distributions"
        artifacts = []
        for name, directory in (
            (PORTABLE + ".zip", "dist"),
            (PORTABLE + ".tar.gz", "dist"),
            (PACKAGE + "-py3-none-any.whl", "python-distribution-check"),
            (PACKAGE + ".tar.gz", "python-distribution-check"),
        ):
            path = qualified / directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic distribution gate fixture: " + name.encode("ascii"))
            artifacts.append(
                {"file": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            )
        write(
            "qualified-distributions/dist/build-receipt.json",
            {
                "version": FIXTURE_VERSION,
                "artifacts": artifacts[:2],
                "source_files": 450,
            },
        )
        write(
            "qualified-distributions/python-distribution-check/qualification.json",
            {
                "state": "PASS",
                "sdist_installer_lifecycle": synthetic_installation(),
                "standalone_restore": synthetic_recovery(
                    source_workspace_and_venv_removed=True, helper_matches_installed_wheel=True
                ),
                "product_version": FIXTURE_VERSION,
                "artifacts": artifacts[2:],
            },
        )
        write(
            "python38-distribution-proof/qualification.json",
            {
                "state": "PASS",
                "sdist_installer_lifecycle": synthetic_installation(),
                "standalone_restore": synthetic_recovery(
                    source_workspace_and_venv_removed=True, helper_matches_installed_wheel=True
                ),
                "product_version": FIXTURE_VERSION,
            },
        )
        write(
            "qualified-distributions/packaging-validation.json",
            [
                {
                    "isolated_launcher": "PASS",
                    "installer": "PASS",
                    "installer_lifecycle": synthetic_installation(),
                    "source_commit": commit,
                    "product_version": FIXTURE_VERSION,
                    "archive": row["file"],
                    "sha256": row["sha256"],
                }
                for row in artifacts[:2]
            ],
        )
        write(
            "extension-everything/extension-validation/everything.json",
            {
                "state": "PASS",
                "qualification": "native-live-everything",
                "version": "fixture",
                "checks": ["native fixture check " + str(i) for i in range(5)],
                "executables": {"Everything.exe": "a" * 64, "es.exe": "b" * 64},
            },
        )
        write(
            "extension-btrfs/btrfs.json",
            {
                "state": "PASS",
                "format": "ArchivistBtrfsQualification/1",
                "success": True,
                "cleanup_complete": True,
                "source_media_protection": {
                    "format": "ArchivistSourceMediaNativeCheck/1",
                    "state": "PASS",
                    "source_payload_unchanged": True,
                    "output_not_created": True,
                    "physical_hardware_qualified": False,
                    "same_volume_control_refusal": "SOURCE_MEDIA_PROTECTED",
                    "snapshot_write_refusal": "SOURCE_MEDIA_PROTECTED",
                    "observation": {"volume": "btrfs:synthetic-parser-fixture"},
                },
                "checks": [
                    {"name": "native fixture check " + str(i), "status": "PASS"} for i in range(12)
                ],
            },
        )
        write(
            "extension-ltfs/ltfs.json",
            {
                "state": "PASS",
                "qualification": "native-ltfs-file-backend",
                "dummy_io": False,
                "physical_tape_qualification": "NOT_PERFORMED",
                "success": True,
                "cleanup_complete": True,
                "cleanup_errors": [],
                "uid": 1000,
                "effective_uid": 1000,
                "fixture_build": {
                    "format": "ArchivistLTFSFixtureBuild/1",
                    "upstream_repository": "https://github.com/LinearTapeFileSystem/ltfs",
                    "upstream_commit": prepare_ltfs_fixture.UPSTREAM_COMMIT,
                    "pristine_upstream": False,
                    "patches": [
                        {
                            "url": "https://github.com/LinearTapeFileSystem/ltfs/pull/612",
                            "commit": prepare_ltfs_fixture.PATCH_COMMIT,
                            "path": prepare_ltfs_fixture.HEADER,
                            "before_sha256": prepare_ltfs_fixture.BEFORE,
                            "after_sha256": prepare_ltfs_fixture.AFTER,
                        }
                    ],
                },
                "checks": ["native fixture check " + str(i) for i in range(9)]
                + [prepare_release.LTFS_RESUME_CHECK],
                "index_finalization": {
                    "state": "REPLICA_INDEX_FINALIZED",
                    "adapter": "ltfs-sync-xattr-v1",
                    "observed": {"volume_uuid": "model-volume", "index_generation": 2},
                },
                "detachment_observation": {
                    "state": "REPLICA_DETACHED_OBSERVED",
                    "finalized_operation_id": "model-finalization",
                },
                "post_remount_readback": {
                    "level": "POST_REMOUNT_READBACK",
                    "post_remount_candidate": True,
                    "finalized_operation_id": "model-finalization",
                    "observed": {"volume_uuid": "model-volume", "index_generation": 3},
                },
                "cancellation_resume": {
                    "state": "PASS",
                    "artifact": "packages/synthetic.tar",
                    "prefix_bytes": 1024,
                    "artifact_bytes": 4096,
                    "prefix_sha256": "a" * 64,
                    "resumed_bytes": 3072,
                    "inode_before": "123",
                    "inode_after": "123",
                    "copy_approval": "b" * 64,
                    "public_commit_present_before": False,
                    "verification_state": "COPY_READBACK",
                },
            },
        )

        def filesystem_check(name, check):
            value = {"name": check, "status": "PASS"}
            if check == "native-restore-output":
                value.update(
                    isolated_python=True,
                    permissions_requested=True,
                    restored_state="RESTORED_VERIFIED",
                    restored_tree={"files": 1, "directories": 1},
                    destination_filesystem={
                        "driver": {"fat32": "vfat", "ntfs": "ntfs3"}.get(name, name)
                    },
                    metadata_application={
                        "state": "VERIFIED",
                        "permissions_requested": True,
                        "timestamps_checked": 2,
                        "timestamp_mismatches": 0,
                        "modes_checked": 2,
                        "mode_mismatches": 0,
                    },
                    metadata_loss=False,
                    command={"returncode": 0},
                )
            elif check == "read-only-restore-refusal":
                message = "ERROR: Restore destination volume is read-only"
                value.update(
                    isolated_python=True,
                    output_created=False,
                    directory_entries_unchanged=True,
                    error_message=message,
                    command={"returncode": 1, "stderr": message},
                )
            return value

        write(
            "extension-filesystems/filesystems.json",
            {
                "state": "PASS",
                "format": "ArchivistFilesystemQualification/1",
                "success": True,
                "cleanup_complete": True,
                "cleanup_errors": [],
                "physical_media_qualification": "NOT_PERFORMED",
                "uid": 1000,
                "effective_uid": 1000,
                "checks": ["synthetic mixed-source gate fixture"],
                "filesystems": [
                    {
                        "format": name,
                        "state": "PASS",
                        "driver": {"fat32": "vfat", "ntfs": "ntfs3"}.get(name, name),
                        "initial_inspection": {
                            "filesystem": {
                                "driver": {"fat32": "vfat", "ntfs": "ntfs3"}.get(name, name),
                                "basis": "/proc/self/mountinfo",
                            }
                        },
                        "readonly_inspection": {"read_only": True},
                        "tool_provenance": {
                            "fixture": True,
                            "sha256": "d" * 64,
                            "format_command": {"returncode": 0},
                            "package_version": {"returncode": 0},
                        },
                        "codecs": {"none": "PASS", "gzip": "PASS", "zstd": "PASS"},
                        "checks": [
                            filesystem_check(name, check)
                            for check in sorted(
                                prepare_release.REQUIRED_FILESYSTEM_CHECKS
                                | ({"fat-file-limit-preflight"} if name == "fat32" else set())
                            )
                        ],
                    }
                    for name in sorted(prepare_release.REQUIRED_FILESYSTEMS)
                ],
            },
        )
        write(
            "extension-filesystems/additional-filesystems.json",
            synthetic_additional_filesystems(
                commit, json.loads((inputs / "extension-filesystems/filesystems.json").read_text())
            ),
        )
        for host, formats in prepare_release.REQUIRED_NATIVE_FILESYSTEMS.items():
            cells = []
            for name in sorted(formats):
                driver = (
                    "apfs"
                    if name.startswith("apfs")
                    else "hfs"
                    if host.startswith("macos")
                    else name
                )
                cells.append(
                    {
                        "format": name,
                        "state": "PASS",
                        "cleanup_complete": True,
                        "format_command": {"returncode": 0},
                        "encryption_command": {"returncode": 0},
                        "native_encryption": {"FileVault": True},
                        "shared_pool": {
                            "state": "PASS",
                            "create_command": {"returncode": 0},
                            "distinct_volumes": True,
                            "shared_capacity_domain": True,
                            "quota_bytes": 128000000,
                            "reserve_bytes": 64000000,
                            "first": {
                                "filesystem": {"volume_id": "model-volume-1"},
                                "allocation_pool": {"id": "model-container"},
                            },
                            "second": {
                                "filesystem": {"volume_id": "model-volume-2"},
                                "allocation_pool": {
                                    "id": "model-container",
                                    "constraints": {
                                        "volume_quota_bytes": 128000000,
                                        "volume_reserve_bytes": 64000000,
                                    },
                                },
                                "free_bytes": 120000000,
                            },
                        },
                        "native_metadata": {
                            "state": "PASS",
                            "profile": "apple-forks-v1"
                            if host.startswith("macos")
                            else "windows-ads-v1",
                            "destination_policy": "native"
                            if host.startswith("macos") or name == "ntfs"
                            else "portable",
                            "source_paths_removed": True,
                            "workspace_removed": True,
                            "sealed_helper_sha256": "a" * 64,
                            "readonly_source_inspection": {"read_only": True},
                            "checks": [
                                {
                                    "name": item,
                                    "status": "PASS",
                                    "isolated_python": True,
                                    "command": {"returncode": 0},
                                    "result": {"state": "RESTORED_VERIFIED"},
                                    "oracle": {
                                        "native_streams": 2,
                                        "ordinary_files": 2,
                                        "policy": "native"
                                        if item == "read-only-remount-native-helper"
                                        or host.startswith("macos")
                                        or name == "ntfs"
                                        else "portable",
                                    },
                                }
                                for item in (
                                    "native-source-capture",
                                    "disk-copy-readback",
                                    "interrupted-copy-resume",
                                    "restore",
                                    "collection_restore",
                                    "native-metadata-independent-helper",
                                    "read-only-remount-native-helper",
                                )
                            ],
                        },
                        "initial_inspection": {
                            "filesystem": {"driver": driver},
                            "case_sensitive": "case" in name or name.startswith("hfsx"),
                            "allocation_pool": {"state": "OBSERVED"},
                        },
                        "readonly_inspection": {"read_only": True},
                        "codecs": {"none": "PASS", "gzip": "PASS", "zstd": "NOT_AVAILABLE"},
                        "checks": [
                            filesystem_check(name, check)
                            for check in sorted(prepare_release.REQUIRED_FILESYSTEM_CHECKS)
                        ],
                    }
                )
            write(
                "extension-native-filesystems-" + host + "/native-filesystems.json",
                {
                    "format": "ArchivistNativeFilesystemQualification/1",
                    "state": "PASS",
                    "success": True,
                    "physical_media_qualification": "NOT_PERFORMED",
                    "filesystems": cells,
                },
            )
        write("extension-scaling/field.json", synthetic_field(commit))
        write("extension-scaling/filesystem-million.json", tree_fixture(False))
        write("extension-scaling/sparse-sweep.json", tree_fixture(True))
        write("extension-scaling/catalogue-boundaries.json", catalogue_fixture())
        write(
            "extension-scaling/scaling.json",
            {
                "state": "PASS",
                "million_only": True,
                "implementation_frozen": True,
                "source_unchanged_during_run": True,
                "working_tree_still_matches_tested_snapshot": True,
                "temporary_root_exists_after_cleanup": False,
                "tested_source_sha256": {"source/__init__.py": "c" * 64},
                "runs": [
                    {
                        "status": "COMPLETE",
                        "fixture": {"expected_files": 1_000_000},
                        "directory_cache_probe": {
                            "entries": 1126,
                            "cache_limits": {
                                "max_entries": 8192,
                                "max_key_value_bytes": 8388608,
                                "accounted_key_value_bytes": 113094,
                            },
                        },
                        "measurement": {
                            "memory": {"after_plan": {"peak_rss_bytes": 40431616}},
                            "counts": {"files": 1_000_000, "directories": 1126},
                            "recorded_members": 1_001_126,
                            "invariants": {
                                name: True
                                for name in (
                                    "counts_match_fixture",
                                    "membership_covers_each_file_and_directory",
                                    "exact_once_reported",
                                    "package_query_totals_match_plan",
                                    "expected_last_page_count",
                                    "acquisition_complete",
                                    "plan_ready",
                                )
                            },
                            "queries": {
                                name: {
                                    "seconds": 0.01,
                                    "rows_returned": 100,
                                    "response_kind": "page",
                                }
                                for name in (
                                    "first_package_page",
                                    "last_package_page",
                                    "package_detail",
                                    "first_member_page",
                                    "review_page",
                                    "estimate_page",
                                    "duplicate_coverage",
                                )
                            },
                        },
                    }
                ],
            },
        )
        topology_runs = []
        for name, files, directories, byte_count in (
            ("filesystem-wide", 20000, 20001, 2560000),
            ("filesystem-deep", 512, 517, 65536),
            ("filesystem-hashed", 16, 5, 64 * 1024 * 1024),
        ):
            for repetition in (1, 2, 3):
                topology_runs.append(
                    {
                        "status": "COMPLETE",
                        "fixture": {
                            "base_name": name,
                            "repetition": repetition,
                            "mode": "filesystem",
                            "groups": 4,
                            "depth": 128,
                            "hash_files": name == "filesystem-hashed",
                            "expected_files": files,
                            "expected_directories": directories,
                            "expected_bytes": byte_count,
                        },
                        "measurement": {
                            "counts": {
                                "files": files,
                                "directories": directories,
                                "logical_bytes": byte_count,
                            },
                            "recorded_members": files + directories,
                            "invariants": {
                                key: True
                                for key in (
                                    "counts_match_fixture",
                                    "membership_covers_each_file_and_directory",
                                    "exact_once_reported",
                                    "requested_hashes_match_independent_fixture",
                                    "acquisition_complete",
                                    "plan_ready",
                                )
                            },
                            "progress": {"callbacks": 5},
                            "acquisition_seconds": 1.0,
                            "plan_seconds": 1.0,
                            "memory": {"after_queries": {"peak_rss_bytes": 50 * 1024 * 1024}},
                            "traversal": {
                                "frontier_memory_budget": 1024 * 1024,
                                "frontier_peak_entries": 20000 if name == "filesystem-wide" else 4,
                                "frontier_spilled": int(name == "filesystem-wide"),
                            },
                        },
                    }
                )
        write(
            "extension-scaling/scan-topology.json",
            {
                "state": "PASS",
                "filesystem_only": True,
                "million_only": False,
                "repetitions": 3,
                "implementation_frozen": True,
                "source_unchanged_during_run": True,
                "working_tree_still_matches_tested_snapshot": True,
                "temporary_root_exists_after_cleanup": False,
                "tested_source_sha256": {"model": "a" * 64},
                "runs": topology_runs,
            },
        )
        (root / "CHANGELOG.md").write_text("## [" + FIXTURE_VERSION + "]\nFixture release.\n")
        write_adversarial_evidence(inputs, commit, FIXTURE_VERSION)
        write_cross_host_evidence(inputs, commit, FIXTURE_VERSION)
        for host, system in (
            ("ubuntu-22.04", "Linux"),
            ("windows-2022", "Windows"),
            ("macos-15-intel", "Darwin"),
        ):
            write(
                "browser-usability-" + host + "/usability.json",
                {
                    "portable_desktop": dict(
                        synthetic_desktop(system, commit), sha256=artifacts[0]["sha256"]
                    ),
                    **synthetic_usability(),
                    "product_version": FIXTURE_VERSION,
                    "source_commit": commit,
                    "source_dirty": False,
                    "system": system,
                    "browser": "chromium",
                    "browser_version": "100.0.0",
                    "javascript_errors": [],
                },
            )
        return inputs, commit

    def test_launch_requires_exactly_one_zip_from_the_selected_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / f"archivist-{portable_desktop.__version__}.zip"
            path.write_bytes(b"fixture")
            artifact = {"file": path.name, "sha256": hashlib.sha256(b"fixture").hexdigest()}
            record = dict(
                version=portable_desktop.__version__,
                source_commit=portable_desktop.__commit__,
                artifacts=[artifact],
            )
            receipt = directory / "build-receipt.json"
            for change in (
                {"source_commit": "other"},
                {"version": "other"},
                {"artifacts": []},
                {"artifacts": [artifact, artifact]},
                {"artifacts": [dict(artifact, file="other.zip")]},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    receipt.write_text(json.dumps(dict(record, **change)))
                    portable_desktop.qualified_zip(directory)
            receipt.write_text(json.dumps(record))
            self.assertEqual(portable_desktop.qualified_zip(directory), path)
            path.write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "build receipt"):
                portable_desktop.qualified_zip(directory)

    def test_first_use_must_launch_the_qualified_zip_on_each_host(self):
        for host, change in (
            ("ubuntu-22.04", {"sha256": "b" * 64}),
            ("windows-2022", {"sha256": "d" * 64}),
            ("macos-15-intel", {"sealed_files": 449}),
            ("windows-2022", {"installer_lifecycle": synthetic_installation(active="b" * 64)}),
        ):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / ("browser-usability-" + host) / "usability.json"
                report = json.loads(path.read_bytes())
                report["portable_desktop"].update(change)
                path.write_text(json.dumps(report))
                with mock.patch.object(prepare_release, "ROOT", root), self.assertRaisesRegex(
                    ValueError, "first-use ZIP"
                ):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_first_use_requires_independent_upgrade_and_readback_on_each_host(self):
        for system in ("Linux", "Darwin", "Windows"):
            row = synthetic_desktop(system, FIXTURE_COMMIT)
            for change in (
                None,
                synthetic_installation(),
                synthetic_upgrade(previous_install="a" * 64),
                synthetic_upgrade(previous_sha256="c" * 64),
                synthetic_upgrade(previous_version="wrong"),
                synthetic_upgrade(previous_catalogue_sha256=""),
                synthetic_upgrade(previous_restore=None),
                synthetic_upgrade(previous_restore=synthetic_recovery(helper_sha256="a" * 64)),
                synthetic_upgrade(previous_restore=synthetic_recovery(copy_readbacks=1)),
                synthetic_upgrade(active="3" * 64),
                synthetic_upgrade(standalone_restore=synthetic_recovery(helper_sha256="d" * 64)),
                synthetic_upgrade(rolled_back=False),
                synthetic_upgrade(interrupted_before_switch=0),
            ):
                row["beta1_upgrade"] = change
                with self.subTest(system=system, change=change), self.assertRaises(ValueError):
                    prepare_release.portable_desktop_evidence(row, system, FIXTURE_COMMIT)

    def test_qualification_requires_matching_upgrades_from_both_distributions(self):
        for change in (
            {"installer": "FAIL"},
            {"installer_lifecycle": None},
            {"installer_lifecycle": synthetic_installation(interrupted_before_switch=0)},
            {"installer_lifecycle": synthetic_installation(preserved_other_files=False)},
            {"installer_lifecycle": synthetic_installation(rolled_back=False)},
            {"installer_lifecycle": synthetic_installation(active="2" * 64)},
            {"installer_lifecycle": synthetic_installation(active="a" * 64)},
        ):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "qualified-distributions" / "packaging-validation.json"
                records = json.loads(path.read_bytes())
                records[-1].update(change)
                path.write_text(json.dumps(records))
                with mock.patch.object(prepare_release, "ROOT", root), self.assertRaisesRegex(
                    ValueError, "installer"
                ):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_release_binds_copied_reader_and_both_restore_scopes_to_the_source(self):
        for route, field, change in (
            ("python38-distribution-proof", "standalone_restore", {"copy_readbacks": 1}),
            ("python38-distribution-proof", "standalone_restore", {"selected_files": 0}),
            ("python38-distribution-proof", "standalone_restore", {"scratch_empty": False}),
            (
                "qualified-distributions/python-distribution-check",
                "standalone_restore",
                {"source_workspace_and_venv_removed": False},
            ),
            (
                "qualified-distributions/python-distribution-check",
                "standalone_restore",
                {"empty_directories": True},
            ),
            (
                "python38-distribution-proof",
                "sdist_installer_lifecycle",
                {"standalone_restore": synthetic_recovery(files=1)},
            ),
        ):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / route / "qualification.json"
                record = json.loads(path.read_bytes())
                record[field].update(change)
                path.write_text(json.dumps(record))
                with mock.patch.object(prepare_release, "ROOT", root), self.assertRaisesRegex(
                    ValueError, "recovery"
                ):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            (root / "source/recovery.py").write_bytes(b"changed")
            with mock.patch.object(prepare_release, "ROOT", root), self.assertRaisesRegex(
                ValueError, "reader"
            ):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_changed_distribution_is_rejected_before_assets_are_created(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            (inputs / "qualified-distributions/dist" / (PORTABLE + ".zip")).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_duplicate_qualification_cannot_replace_a_missing_distribution(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            report = inputs / "qualified-distributions/python-distribution-check/qualification.json"
            package = json.loads(report.read_text())
            package["artifacts"].append(package["artifacts"][0])
            report.write_text(json.dumps(package))
            with self.assertRaisesRegex(ValueError, "four distinct"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_corrupt_copy_cannot_become_its_own_expected_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            copy = prepare_release.shutil.copyfile

            def damaged(source, target):
                copy(source, target)
                if target.suffix == ".whl":
                    target.write_bytes(b"incomplete")

            with mock.patch.object(prepare_release, "ROOT", root), mock.patch.object(
                prepare_release.shutil, "copyfile", side_effect=damaged
            ):
                with self.assertRaisesRegex(ValueError, "asset mismatch"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
            self.assertFalse((root / "release-notes.md").exists())

    def test_stale_commit_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, _ = self.fixture(root)
            # The checkout matches the requested revision. Only the reports are stale.
            commit = "b" * 40
            with mock.patch.object(prepare_release, "REVISION", commit):
                with self.assertRaisesRegex(ValueError, "different commit"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
            self.assertFalse((root / "out").exists())

    def test_each_native_extension_is_required(self):
        for name in ("everything", "btrfs", "ltfs", "filesystems", "scaling"):
            with self.subTest(extension=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                next((inputs / ("extension-" + name)).rglob(name + ".json")).unlink()
                with self.assertRaisesRegex(ValueError, "exactly one " + name):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_each_declared_native_job_is_required(self):
        for job in prepare_release.REQUIRED_NATIVE_JOBS:
            with self.subTest(job=job), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                (inputs / job / "native-validation.json").unlink()
                with self.assertRaisesRegex(ValueError, "matrix is incomplete"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_new_attack_and_cross_host_evidence_cannot_be_omitted(self):
        for relative in (
            "extension-adversarial/adversarial.json",
            "extension-cross-host-linux/cross-host.json",
            "extension-cross-host-corpus-win32/cross-host-win32.zip",
        ):
            with self.subTest(evidence=relative), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                (inputs / relative).unlink()
                with self.assertRaises(ValueError):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_browser_extension_flow_cannot_be_omitted_from_a_pass_report(self):
        report = "browser-chromium/native/gui-validation.json"
        for field, value, error in (
            ("parity_percent", 0, "extension flows"),
            ("user_xattrs_requested", False, "extension flows"),
            ("browser_version", "unknown", "actual engine/tool versions"),
            ("count", 0, "check count"),
            ("javascript_errors", ["ReferenceError: broken fixture"], "incomplete or failed"),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / report
                row = json.loads(path.read_text())
                row[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, error):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_release_notes_begin_with_changes_and_keep_markdown_structure(self):
        changelog = """# Changelog

## [9.0.1] — date

Fix the unreadable screen and
make review usable.

### Fixed

- Readable buttons
  and input fields.
- Preserve the example.

```sh
echo text
echo second
```

## [9.0.0]

History.
"""
        notes = prepare_release.release_notes(
            changelog, "9.0.1", "a" * 40, "https://example.com/run"
        )
        self.assertEqual(notes.splitlines()[0], "Fix the unreadable screen and make review usable.")
        self.assertIn("- Readable buttons and input fields.", notes)
        self.assertIn("```sh\necho text\necho second\n```", notes)
        self.assertNotIn("## [9.0.1]", notes)
        self.assertNotIn("Downloads include", notes)
        self.assertNotIn("History.", notes)

    def test_rendered_usability_gate_refuses_wrong_colors_geometry_and_restored_bytes(self):
        from scripts.release_support import usability_evidence

        valid = synthetic_usability()
        self.assertIs(usability_evidence(valid), valid)
        for mutation in (
            lambda row: row["startup_cases"].pop(),
            lambda row: row["startup_cases"][1]["initial"][1].update(foreground=[255, 255, 255]),
            lambda row: row["startup_cases"][1].update(scheme="light"),
            lambda row: row["first_use"]["dialog_layout"][1].update(
                confirmation_visible_and_uncovered=False
            ),
            lambda row: row["first_use"]["restored_files"].update({"sample.txt": "0" * 64}),
            lambda row: row["first_use"].update(physical_tape_qualification="PASS"),
        ):
            broken = copy.deepcopy(valid)
            mutation(broken)
            with self.assertRaisesRegex(ValueError, "usability_workflow"):
                usability_evidence(broken)

    def test_failed_windows_launch_reaps_owned_service_only_while_shell_is_live(self):
        child = mock.Mock(pid=4567)
        child.poll.side_effect = [None, 0, 0]
        with mock.patch.object(portable_desktop.sys, "platform", "win32"), mock.patch.dict(
            portable_desktop.os.environ, {"SystemRoot": "Windows"}
        ), mock.patch.object(portable_desktop.subprocess, "run") as command:
            portable_desktop.stop_failed_launch(child)
            portable_desktop.stop_failed_launch(child)
        command.assert_called_once_with(
            [str(Path("Windows/System32/taskkill.exe")), "/PID", "4567", "/T", "/F"],
            check=False,
            timeout=10,
        )
        child.wait.assert_called_once_with(timeout=10)
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_first_archive_samples_belong_to_a_successful_portable_trial(self):
        for invalid in (
            {"samples": False},
            {"max_process_rss_bytes": 50000001},
            {"max_trial_file_bytes": 0},
            {"desktop_after_review_rss_bytes": None},
            {"extracted_file_bytes": "100"},
            {"recovery": {"source_commit": "b" * 40}},
            {"recovery": {"copy_readbacks": 1}},
            {"recovery": {"available_cpus": 0}},
            {"recovery": {"headroom_bytes": -1}},
            {"recovery": {"temporary_directory_removed": False}},
        ):
            row = synthetic_desktop("Linux", FIXTURE_COMMIT)
            trial = row["resource_trial"]
            if "recovery" in invalid:
                trial["recovery"].update(invalid["recovery"])
            else:
                trial.update(invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                prepare_release.portable_desktop_evidence(row, "Linux", FIXTURE_COMMIT)

    def test_native_portable_launcher_evidence_binds_source_and_observed_controls(self):
        check = prepare_release.portable_desktop_evidence
        for system in ("Windows", "Darwin", "Linux"):
            valid = synthetic_desktop(system, "a" * 40)
            self.assertIs(check(valid, system, "a" * 40), valid)
            for invalid in (
                None,
                {**valid, "launcher": "GUI.cmd" if system == "Linux" else "GUI.sh"},
                {**valid, "version": "unexpected"},
                {**valid, "source_commit": "b" * 40},
                {**valid, "sha256": ""},
                {**valid, "clean_exit": False},
                {**valid, "focus_returned": False},
                {**valid, "project_tabs": None},
                {**valid, "project_tabs": {**valid["project_tabs"], "stale_close_retired": False}},
                {**valid, "project_tabs": {**valid["project_tabs"], "current_closed": 1}},
                {**valid, "project_tabs": {**valid["project_tabs"], "same_plan": False}},
                {
                    **valid,
                    "project_tabs": {**valid["project_tabs"], "jobs": ["ram_plan", "ram_discard"]},
                },
                {**valid, "project_tabs": {**valid["project_tabs"], "persisted_plans": 1}},
                {**valid, "project_tabs": {**valid["project_tabs"], "persisted_plans": False}},
                {**valid, "keyboard_tabs": None},
                {**valid, "keyboard_tabs": {**valid["keyboard_tabs"], "cancel": 0}},
                {**valid, "keyboard_tabs": {**valid["keyboard_tabs"], "review": True}},
                {**valid, "display": {**valid["display"], "root_px": 16}},
                {**valid, "cancelled_without_scan": False},
                {**valid, "display": {**valid["display"], "scroll": 500}},
                {**valid, "display": {**valid["display"], "touch": 0}},
            ):
                with self.assertRaisesRegex(ValueError, "portable desktop"):
                    check(invalid, system, "a" * 40)

    def test_native_zoom_cannot_be_substituted_by_density_pinch_or_resizing(self):
        check = prepare_release.portable_desktop_evidence
        valid = synthetic_desktop("Linux", "a" * 40)
        zoom = valid["native_zoom"]
        check(valid, "Linux", "a" * 40)
        for change in (
            {"initial": True},
            {"actual": 1},
            {"pinch": 2},
            {"before": None},
            {"after": {**zoom["after"], "ratio": 1.25}},
            {"after": {**zoom["after"], "width": 1366}},
            {"after": {**zoom["after"], "scroll": 1000}},
            {"keyboard": {"scan": 10, "cancel": 0}},
            {"focus_returned": False},
            {"accessible_review": False},
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "native zoom"):
                check({**valid, "native_zoom": {**zoom, **change}}, "Linux", "a" * 40)
        with self.assertRaisesRegex(ValueError, "native zoom"):
            check({**valid, "native_zoom": None}, "Linux", "a" * 40)

    def test_browser_gate_names_missing_checks_and_rejects_duplicate_observations(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = self.fixture(Path(temporary))
            path = inputs / "browser-chromium" / "native" / "gui-validation.json"
            row = json.loads(path.read_text(encoding="utf-8"))
            removed = row["checks"].pop(0)
            row["count"] -= 1
            with self.assertRaises(ValueError) as missing:
                prepare_release.browser_evidence(row, "chromium")
            self.assertIn(removed["check"], str(missing.exception))
            row["checks"].extend((removed, removed))
            row["count"] += 2
            with self.assertRaisesRegex(ValueError, "more than once"):
                prepare_release.browser_evidence(row, "chromium")

    def test_every_browser_path_requires_each_new_completed_workflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = self.fixture(Path(temporary))
            for engine, mode in (
                ("chromium", "native"),
                ("firefox", "native"),
                ("webkit", "native"),
                ("chromium", "fallback"),
            ):
                path = inputs / ("browser-" + engine) / mode / "gui-validation.json"
                original = path.read_text()
                for key in build_tutorial.WORKFLOWS:
                    with self.subTest(engine=engine, mode=mode, workflow=key):
                        row = json.loads(original)
                        del row[key]
                        with self.assertRaises(ValueError):
                            prepare_release.browser_evidence(
                                row, engine, fallback=mode == "fallback"
                            )

    def test_new_browser_pass_labels_cannot_hide_unsafe_or_incomplete_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = self.fixture(Path(temporary))
            original = (inputs / "browser-chromium/native/gui-validation.json").read_text()
            for section, key, value in (
                ("workspace_permission_workflow", "startup_created_workspace", True),
                ("workspace_permission_workflow", "review_created_workspace", True),
                ("workspace_permission_workflow", "path_edit_revoked_review", False),
                ("workspace_permission_workflow", "explicit_confirmation_created_workspace", False),
                ("workspace_permission_workflow", "unapproved_other_path_created", True),
                ("workspace_permission_workflow", "startup_created_workspace", 0),
                ("workspace_permission_workflow", "path_edit_revoked_review", 1),
                ("settings_workflow", "atomic_rejection", False),
                ("settings_workflow", "stale_revision_refused", 1),
                ("settings_workflow", "filesystem_default", False),
                ("settings_workflow", "scoped_reset", False),
                ("settings_workflow", "per_plan_overrides_preserve_defaults", False),
                ("live_jobs_workflow", "same_focused_control", False),
                ("live_jobs_workflow", "accessible_job_controls", False),
                ("live_jobs_workflow", "duplicate_status_updates", 1),
                ("live_jobs_workflow", "duplicate_status_updates", False),
                ("live_jobs_workflow", "selection_retained", False),
                ("live_jobs_workflow", "poll_cycles", 99),
                ("live_jobs_workflow", "synthetic_history_rows", 100),
                ("live_jobs_workflow", "active_count", 0),
                ("live_jobs_workflow", "active_job", "another-job"),
                ("live_jobs_workflow", "scroll_change", 2),
                ("live_jobs_workflow", "scroll_change", True),
                ("live_jobs_workflow", "narrow_keyboard_navigation", False),
                ("request_recovery_workflow", "submission_count", 2),
                ("request_recovery_workflow", "body_deadline_and_reconnect", False),
                ("request_recovery_workflow", "headers_deadline_and_reconnect", False),
                ("diagnostics_workflow", "default_paths_omitted", False),
                ("diagnostics_workflow", "selected_job_id", "another-job"),
                ("diagnostics_workflow", "sha256", "not-a-digest"),
                ("native_metadata_workflow", "restore_policy_bound", False),
                ("native_metadata_workflow", "continuation_preserves_policy", False),
                ("native_metadata_workflow", "native_stream_fidelity_qualified", True),
                ("ltfs_lifecycle_workflow", "finalization_not_submitted", False),
                ("ltfs_lifecycle_workflow", "archive_and_marker_unchanged", False),
                ("ltfs_lifecycle_workflow", "native_ltfs_success_qualified", True),
                ("archive_fleet_workflow", "offline_package_lookup", False),
                ("archive_fleet_workflow", "immutable_selection", False),
                ("archive_fleet_workflow", "paged_targets_keyboard", False),
                ("archive_fleet_workflow", "successful_replica_reused", False),
                ("archive_fleet_workflow", "source_retained", 1),
                ("archive_fleet_workflow", "physical_disconnect_tested", True),
                ("archive_fleet_workflow", "target_count", 1),
                ("archive_fleet_workflow", "target_count", 2.0),
                ("archive_fleet_workflow", "catalogued_packages", True),
                ("archive_fleet_workflow", "catalogued_packages", 1),
                ("archive_fleet_workflow", "partial_state", "COMPLETE"),
                ("archive_fleet_workflow", "resumed_state", "PARTIAL"),
                ("history_maintenance_workflow", "review_before_export", False),
                ("history_maintenance_workflow", "independent_export_readback", False),
                ("history_maintenance_workflow", "authoritative_job_evidence_retained", False),
                ("history_maintenance_workflow", "database_file_shrink_claimed", True),
                ("history_maintenance_workflow", "removed_progress_records", True),
                ("history_maintenance_workflow", "removed_progress_records", 0),
                ("history_maintenance_workflow", "removed_progress_records", 100001),
                ("history_maintenance_workflow", "export_sha256", "not-a-digest"),
                ("history_maintenance_workflow", "export_sha256", "F" * 64),
                ("durable_jobs_workflow", "attempts", 1),
                ("durable_jobs_workflow", "job_id", ""),
                ("source_observation_workflow", "immutable_baseline", False),
                ("source_observation_workflow", "new_observation", "synthetic-observation-1"),
                ("staging_pool_workflow", "members", True),
                ("staging_pool_workflow", "actual_capacity_domains", 2),
                ("staging_pool_workflow", "release_deleted_files", True),
                ("staging_pool_workflow", "offline_member_reported", False),
                ("staging_pool_workflow", "physical_disks_qualified", True),
                ("collection_restore_workflow", "waiting_unpublished", False),
                ("collection_restore_workflow", "source_roots_absent", False),
                ("collection_restore_workflow", "exact_file_comparison", False),
                ("mixed_media_workflow", "capacities", [100, 100]),
                ("mixed_media_workflow", "capacities", [True, 100]),
                ("mixed_media_workflow", "adapters", ["disk", "disk"]),
                ("external_artifacts_workflow", "registered_packages", 0),
                ("external_artifacts_workflow", "full_readback", False),
                ("media_attachment_workflow", "historical_evidence_boundary", False),
                ("transport_workflow", "decoded_groups_verified", 0),
                ("transport_workflow", "physical_tape_qualified", True),
                ("native_controls_workflow", "native_write_performed", True),
                ("native_controls_workflow", "unchecked_submission_blocked", False),
                ("retention_workflow", "same_capacity_domain_refused", False),
                ("retention_workflow", "destructive_movement_performed", True),
                ("retention_workflow", "physical_independence_qualified", True),
            ):
                with self.subTest(section=section, key=key):
                    row = json.loads(original)
                    row[section][key] = value
                    with self.assertRaisesRegex(ValueError, section):
                        prepare_release.browser_evidence(row, "chromium")

    def test_every_browser_requires_observed_retry_preference_ordering(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = self.fixture(Path(temporary))
            for engine, mode in (
                ("chromium", "native"),
                ("firefox", "native"),
                ("webkit", "native"),
                ("chromium", "fallback"),
            ):
                path = inputs / ("browser-" + engine) / mode / "gui-validation.json"
                original = path.read_text()
                for value in (None, False, 1):
                    with self.subTest(engine=engine, mode=mode, value=value):
                        row = json.loads(original)
                        workflow = row["durable_jobs_workflow"]
                        if value is None:
                            del workflow["retry_drained_preferences"]
                        else:
                            workflow["retry_drained_preferences"] = value
                        with self.assertRaisesRegex(ValueError, "durable_jobs_workflow"):
                            prepare_release.browser_evidence(
                                row, engine, fallback=mode == "fallback"
                            )

    def test_tutorial_inputs_are_checked_for_every_engine_before_output_creation(self):
        for directory in (
            "browser-chromium/native",
            "browser-firefox/native",
            "browser-webkit/native",
            "browser-chromium/fallback",
        ):
            for change, error in (
                ("dirty", "exact clean qualified source"),
                ("missing_inventory", "complete screenshot inventory"),
                ("missing_image", "bounded regular evidence file"),
                ("changed_image", "digest differs"),
            ):
                with self.subTest(
                    directory=directory, change=change
                ), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    inputs, commit = self.fixture(root)
                    path = inputs / directory / "gui-validation.json"
                    row = json.loads(path.read_text())
                    image = path.parent / row["screenshots"][0]["file"]
                    if change == "dirty":
                        row["source_dirty"] = True
                    elif change == "missing_inventory":
                        row["screenshots"].pop()
                    elif change == "missing_image":
                        image.unlink()
                    else:
                        image.write_bytes(b"changed tutorial image")
                    path.write_text(json.dumps(row))
                    with self.assertRaisesRegex(ValueError, error):
                        prepare_release.prepare(
                            inputs, root / "out", commit, "https://example.invalid/run"
                        )
                    self.assertFalse((root / "out").exists())

    def test_browser_requires_completed_extension_and_fallback_observations(self):
        for report, missing in (
            (
                "browser-chromium/native/gui-validation.json",
                "Preference saves finish before task submission without retrying user work",
            ),
            (
                "browser-chromium/native/gui-validation.json",
                "Workspace generation rejects stale-tab writes after another tab switches",
            ),
            (
                "browser-firefox/native/gui-validation.json",
                "GUI selected PAR2 creation and sealed the actual generated sidecars",
            ),
            (
                "browser-webkit/native/gui-validation.json",
                "GUI preservation and restoration retain actual binary user xattrs",
            ),
            (
                "browser-chromium/fallback/gui-validation.json",
                "Modal keyboard focus cycle, Escape dismissal and focus return using fallback dialog",
            ),
        ):
            with self.subTest(report=report), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / report
                row = json.loads(path.read_text())
                row["checks"] = [check for check in row["checks"] if check["check"] != missing]
                row["count"] = len(row["checks"])
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "check coverage"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_browser_preference_ordering_requires_a_real_hold_and_one_submission(self):
        for field, value in (
            (None, None),
            ("status", "FAIL"),
            ("held_writer_lock", False),
            ("queued_before_release", 1),
            ("submitted_before_release", 1),
            ("submitted_after_release", 2),
            ("submitted_after_release", True),
            ("plan_state", "FAILED"),
            ("delay_seconds", 0),
            ("delay_seconds", float("nan")),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "browser-chromium/native/gui-validation.json"
                row = json.loads(path.read_text())
                if field is None:
                    del row["preference_ordering"]
                else:
                    row["preference_ordering"][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "preference ordering"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_browser_workspace_binding_requires_stale_write_refusal_without_side_effects(self):
        for field, value in (
            (None, None),
            ("status", "FAIL"),
            ("generation_rotated", False),
            ("initiating_tab_refreshed", False),
            ("stale_tab_code", "TOKEN"),
            ("stale_http_status", 403),
            ("stale_task_queued", True),
            ("unexpected_destination_created", True),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "browser-chromium/native/gui-validation.json"
                row = json.loads(path.read_text())
                if field is None:
                    del row["workspace_binding"]
                else:
                    row["workspace_binding"][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "workspace binding"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_native_browser_handoff_cannot_hide_omitted_sources_or_copy_packages(self):
        for section, key, value in (
            ("multi_source_staging", "other_source_offline_each_build", False),
            ("multi_source_staging", "parity_percent_retained", 0),
            ("multi_source_staging", "final_packages", ["P000001"]),
            ("media_copy_handoff", "package_ids", ["P000001"]),
            ("media_copy_handoff", "preserved_source_path", False),
            ("media_copy_handoff", "stored_selection", False),
            ("media_copy_handoff", "compact_request", False),
            ("media_copy_handoff", "selection_count", 1),
            ("media_copy_handoff", "selection_digest", "invalid"),
            ("staging_reconnect", "catalogue_unchanged", False),
            ("staging_reconnect", "packages_verified", 0),
            ("staging_reconnect", "review_read_only", False),
        ):
            with self.subTest(section=section, key=key), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "browser-firefox/native/gui-validation.json"
                row = json.loads(path.read_text())
                row[section][key] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(
                    ValueError, "staging evidence|handoff evidence|reconnect evidence"
                ):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_filesystem_pass_cannot_hide_missing_codec_or_remount(self):
        for field, value in (
            ("codecs", {"none": "PASS"}),
            ("readonly_inspection", {"read_only": False}),
            ("checks", []),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-filesystems/filesystems.json"
                row = json.loads(path.read_text())
                row["filesystems"][0][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "lacks completed codec"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_filesystem_restore_must_expose_actual_metadata_and_readonly_refusal(self):
        for name, field, value in (
            ("native-restore-output", "metadata_loss", True),
            ("native-restore-output", "destination_filesystem", {"driver": "unobserved"}),
            ("native-restore-output", "metadata_application", {}),
            ("read-only-restore-refusal", "output_created", True),
            ("read-only-restore-refusal", "command", {"returncode": 1, "stderr": "unrelated"}),
        ):
            with self.subTest(name=name, field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-filesystems/filesystems.json"
                row = json.loads(path.read_text())
                check = next(
                    item for item in row["filesystems"][0]["checks"] if item["name"] == name
                )
                check[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "restore"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_additional_filesystem_report_is_required_and_unique(self):
        for change in ("missing", "duplicate"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                report = inputs / "extension-filesystems/additional-filesystems.json"
                if change == "missing":
                    report.unlink()
                else:
                    repeated = report.parent / "old/additional-filesystems.json"
                    repeated.parent.mkdir()
                    repeated.write_bytes(report.read_bytes())
                with self.assertRaisesRegex(ValueError, "exactly one additional-filesystems"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_additional_filesystem_gaps_are_preserved_without_passing_claims(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "extension-filesystems/additional-filesystems.json"
            report = json.loads(path.read_text())
            unavailable_additional_cells(report, {"hfs"})
            partial = prepare_release.additional_filesystem_evidence(report, commit)
            self.assertEqual(partial["state"], "PARTIAL")
            self.assertEqual(partial["unavailable_formats"], ["hfs"])
            unavailable_additional_cells(report, set(prepare_release.ADDITIONAL_FILESYSTEMS))
            path.write_text(json.dumps(report))
            with mock.patch.object(prepare_release, "ROOT", root):
                receipt = prepare_release.prepare(
                    inputs, root / "out", commit, "https://example.invalid/run"
                )
            summary = receipt["extension_qualifications"]["additional-filesystems"]
            self.assertEqual(summary["state"], "NOT_QUALIFIED")
            self.assertEqual(summary["qualified_formats"], [])
            self.assertEqual(
                summary["unavailable_formats"], list(prepare_release.ADDITIONAL_FILESYSTEMS)
            )
            self.assertTrue(
                all(cell["state"] == "UNAVAILABLE" and cell["reason"] for cell in summary["cells"])
            )
            self.assertEqual(summary["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            with zipfile.ZipFile(root / "out/qualification-evidence.zip") as archive:
                self.assertEqual(archive.read(summary["evidence"]), path.read_bytes())

    def test_additional_native_pass_cannot_hide_changed_source_failure_or_missing_work(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, commit = self.fixture(Path(temporary))
            original = json.loads(
                (inputs / "extension-filesystems/additional-filesystems.json").read_text()
            )
            for fields, value in (
                (("source_dirty",), True),
                (("source_head_sha",), "b" * 40),
                (("source_tree_sha",), "unknown"),
                (("source_unchanged_during_run",), False),
                (("source_error",), {"message": "Git unavailable"}),
                (("native_aix_solaris_qualification",), "PASS"),
                (("physical_media_qualification",), "PASS"),
                (("required_core_formats_unchanged",), ["ext4"]),
                (("qualified_formats",), ["ext2"]),
                (("failed_formats",), ["jfs"]),
                (("state",), "PARTIAL"),
                (("success",), 1),
                (("cells", 0, "state"), "FAIL"),
                (("cells", 0, "availability", "state"), "UNAVAILABLE"),
                (("cells", 0, "qualification", "source_commit"), "b" * 40),
                (("cells", 0, "qualification", "product_version"), "0.0.1"),
                (("cells", 0, "qualification", "state"), "FAIL"),
                (("cells", 0, "qualification", "cleanup_complete"), False),
                (("cells", 0, "qualification", "cleanup_errors"), ["owned image remains mounted"]),
                (("cells", 0, "qualification", "retained_fixture"), "/retained"),
                (("cells", 0, "qualification", "uid"), True),
                (("cells", 0, "qualification", "effective_uid"), 0),
                (("cells", 0, "qualification", "requested_formats"), ["ext4"]),
                (("cells", 0, "qualification", "filesystems", 0, "checks"), []),
                (("cells", 0, "qualification", "filesystems", 0, "roles"), ["source"]),
                (
                    ("cells", 0, "qualification", "filesystems", 0, "tool_provenance", "sha256"),
                    "bad",
                ),
                (("cells", 1, "qualification", "filesystems", 0, "on_disk_format"), "ext4"),
                (("cells", 1, "qualification", "filesystems", 0, "driver"), "ext3"),
                (
                    ("cells", 4, "qualification", "filesystems", 0, "roles"),
                    ["source", "destination"],
                ),
                (
                    (
                        "cells",
                        4,
                        "qualification",
                        "filesystems",
                        0,
                        "initial_inspection",
                        "read_only",
                    ),
                    False,
                ),
                (("cells", 4, "qualification", "filesystems", 0, "codecs"), {"gzip": "PASS"}),
                (
                    (
                        "cells",
                        4,
                        "qualification",
                        "filesystems",
                        0,
                        "formatter_state",
                        "cleanup_complete",
                    ),
                    False,
                ),
            ):
                with self.subTest(fields=fields):
                    report = copy.deepcopy(original)
                    target = report
                    for field in fields[:-1]:
                        target = target[field]
                    target[fields[-1]] = value
                    with self.assertRaises(ValueError):
                        prepare_release.additional_filesystem_evidence(report, commit)

    def test_additional_unavailable_cannot_conceal_a_native_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, commit = self.fixture(Path(temporary))
            original = json.loads(
                (inputs / "extension-filesystems/additional-filesystems.json").read_text()
            )
            for change in ("attempt", "error", "reason", "summary"):
                with self.subTest(change=change):
                    report = copy.deepcopy(original)
                    qualification = report["cells"][-1]["qualification"]
                    unavailable_additional_cells(report, {"hfs"})
                    cell = report["cells"][-1]
                    if change == "attempt":
                        qualification["cleanup_complete"] = False
                        cell["qualification"] = qualification
                    elif change == "error":
                        cell["error"] = {"message": "native readback failed"}
                    elif change == "reason":
                        cell["availability"]["reason"] = ""
                    else:
                        report["state"], report["success"] = "PASS", True
                    with self.assertRaises(ValueError):
                        prepare_release.additional_filesystem_evidence(report, commit)

    def test_native_summary_must_reconcile_with_completed_test_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "tests-ubuntu-22.04-3.8/native-validation.json"
            row = json.loads(path.read_text())
            for invalid in (
                {"tests": []},
                {"source_dirty": True},
                {"source_unchanged_during_run": False},
            ):
                with self.subTest(invalid=invalid):
                    path.write_text(json.dumps({**row, **invalid}))
                    with self.assertRaisesRegex(ValueError, "Native qualification is incomplete"):
                        prepare_release.prepare(
                            inputs, root / "out", commit, "https://example.invalid/run"
                        )
                    self.assertFalse((root / "out").exists())

    def test_all_evidence_classes_are_bound_to_commit_and_product_version(self):
        reports = (
            "browser-chromium/native/gui-validation.json",
            "browser-firefox/native/gui-validation.json",
            "browser-webkit/native/gui-validation.json",
            "browser-chromium/fallback/gui-validation.json",
            "qualified-distributions/dist/build-receipt.json",
            "qualified-distributions/packaging-validation.json",
            "qualified-distributions/python-distribution-check/qualification.json",
            "python38-distribution-proof/qualification.json",
            "extension-everything/extension-validation/everything.json",
            "extension-btrfs/btrfs.json",
            "extension-ltfs/ltfs.json",
            "extension-filesystems/filesystems.json",
            "extension-filesystems/additional-filesystems.json",
            "extension-scaling/scaling.json",
            "extension-scaling/filesystem-million.json",
            "extension-scaling/sparse-sweep.json",
            "extension-scaling/catalogue-boundaries.json",
        )
        for report in reports:
            for field, invalid, error in (
                ("source_commit", "b" * 40, "different commit"),
                ("product_version", "0.0.1", "version mismatch"),
            ):
                with self.subTest(
                    report=report, field=field
                ), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    inputs, commit = self.fixture(root)
                    path = inputs / report
                    row = json.loads(path.read_text())
                    (row[0] if isinstance(row, list) else row)[field] = invalid
                    path.write_text(json.dumps(row))
                    with self.assertRaisesRegex(ValueError, error):
                        prepare_release.prepare(
                            inputs, root / "out", commit, "https://example.invalid/run"
                        )
                    self.assertFalse((root / "out").exists())

    def test_pass_label_cannot_hide_missing_native_work_or_cleanup(self):
        changes = (
            ("everything", "checks", [], "coverage"),
            ("everything", "executables", {}, "identities"),
            ("btrfs", "success", False, "incomplete"),
            ("btrfs", "cleanup_complete", False, "cleanup"),
            ("ltfs", "dummy_io", True, "physical tape"),
            ("ltfs", "physical_tape_qualification", "PASS", "physical tape"),
            ("filesystems", "cleanup_complete", False, "cleanup"),
            ("filesystems", "filesystems", [], "six declared native formats"),
            ("filesystems", "physical_media_qualification", "PASS", "boundary"),
            ("scaling", "million_only", False, "million-entry"),
            ("scaling", "source_unchanged_during_run", False, "source identity"),
            ("scaling", "working_tree_still_matches_tested_snapshot", False, "source identity"),
            ("scaling", "temporary_root_exists_after_cleanup", True, "cleanup"),
        )
        for name, field, value, error in changes:
            with self.subTest(
                extension=name, field=field
            ), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = next((inputs / ("extension-" + name)).rglob(name + ".json"))
                row = json.loads(path.read_text())
                row[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, error):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_million_entry_report_requires_counts_invariants_and_query_evidence(self):
        for field, value in (
            ("counts", {"files": 999_999, "directories": 1126}),
            ("recorded_members", 1_000_000),
            ("invariants", {}),
            ("queries", {}),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-scaling/scaling.json"
                row = json.loads(path.read_text())
                row["runs"][0]["measurement"][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "invariants are incomplete"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_ltfs_pass_requires_ordinary_user_and_complete_cleanup(self):
        for field, value, error in (
            ("success", False, "cleanup is incomplete"),
            ("cleanup_complete", False, "cleanup is incomplete"),
            ("cleanup_errors", ["mount remains"], "cleanup is incomplete"),
            ("retain_fixture", True, "cleanup is incomplete"),
            ("retained_fixture", "/owned/fixture", "cleanup is incomplete"),
            ("uid", 0, "ordinary user"),
            ("effective_uid", 0, "ordinary user"),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-ltfs/ltfs.json"
                row = json.loads(path.read_text())
                row[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, error):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_ltfs_dependency_fix_must_be_explicit_and_exact(self):
        for field, value, patch in (
            ("pristine_upstream", True, False),
            ("upstream_commit", "0" * 40, False),
            ("patches", [], False),
            ("commit", "1" * 40, True),
            ("before_sha256", "2" * 64, True),
            ("after_sha256", "3" * 64, True),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-ltfs/ltfs.json"
                row = json.loads(path.read_text())
                target = row["fixture_build"]["patches"][0] if patch else row["fixture_build"]
                target[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "dependency provenance"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_ltfs_requires_native_partial_copy_resume_not_only_a_clean_copy(self):
        for missing in ("cancellation_resume", "completed_check"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-ltfs/ltfs.json"
                row = json.loads(path.read_text())
                if missing == "completed_check":
                    row["checks"][-1] = "unrelated synthetic gate fixture check"
                else:
                    del row[missing]
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "cancellation/resume evidence is missing"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_ltfs_resume_requires_preserved_identity_and_exact_remaining_bytes(self):
        for field, value in (
            ("state", "FAIL"),
            ("prefix_bytes", 0),
            ("prefix_bytes", 4096),
            ("prefix_bytes", True),
            ("resumed_bytes", 4096),
            ("inode_after", "456"),
            ("prefix_sha256", "invalid"),
            ("copy_approval", None),
            ("public_commit_present_before", True),
            ("verification_state", "COPY_COMPLETE"),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-ltfs/ltfs.json"
                row = json.loads(path.read_text())
                row["cancellation_resume"][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "cancellation/resume identity or byte"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_duplicate_extension_reports_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "extension-btrfs/btrfs.json"
            extra = path.parent / "old/btrfs.json"
            extra.parent.mkdir()
            extra.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError, "exactly one btrfs"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_portable_probe_must_cover_the_actual_built_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "qualified-distributions/packaging-validation.json"
            rows = json.loads(path.read_text())
            rows[0]["sha256"] = "0" * 64
            path.write_text(json.dumps(rows))
            with self.assertRaisesRegex(ValueError, "qualified bytes"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_missing_changelog_refuses_before_output_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            (root / "CHANGELOG.md").write_text("# No current entry\n")
            with mock.patch.object(prepare_release, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "Changelog"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
            self.assertFalse((root / "out").exists())

    def test_field_evidence_requires_every_boundary_and_a_verified_disconnected_restore(self):
        commit = "a" * 40
        valid = synthetic_field(commit)
        check_field(valid, commit)
        for index, change in (
            (0, {"source": "b" * 40}),
            (1, {"observed": 1}),
            (2, {"errors": 0}),
            (2, {"errors": True}),
            (3, {"event": "overflow"}),
            (-2, {"event": "manual_merge"}),
            (-2, {"exact_once": False}),
            (-2, {"packages": []}),
            (-1, {"matched_files": 371}),
            (-1, {"verify": "NOT_VERIFIED"}),
        ):
            altered = copy.deepcopy(valid)
            altered["events"][index].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "field"):
                check_field(altered, commit)
        with self.assertRaisesRegex(ValueError, "field"):
            check_field({**valid, "events": valid["events"][:-1]}, commit)

    def test_duplicate_json_fields_are_not_silently_overridden(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            path.write_text('{"state":"FAIL","state":"PASS"}')
            with self.assertRaisesRegex(ValueError, "Duplicate evidence field"):
                prepare_release.read(path)

    def test_success_seals_all_assets_and_retains_exact_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            project = inputs / "extension-handoff-linux/project.ap2"
            project.parent.mkdir(exist_ok=True)
            project.write_bytes(b"synthetic archived project")
            unrelated = project.parent / "scratch" / "project.ap2"
            unrelated.parent.mkdir()
            unrelated.write_bytes(b"not a producer fixture")
            with mock.patch.object(prepare_release, "ROOT", root):
                receipt = prepare_release.prepare(
                    inputs, root / "out", commit, "https://example.invalid/run"
                )
            self.assertEqual(receipt["source_commit"], commit)
            self.assertEqual(receipt["physical_tape_qualification"], "NOT_PERFORMED")
            self.assertEqual(
                set(receipt["extension_qualifications"]),
                {
                    "everything",
                    "btrfs",
                    "ltfs",
                    "filesystems",
                    "additional-filesystems",
                    "scaling",
                    "field",
                    "scan-topology",
                    "filesystem-million",
                    "sparse-sweep",
                    "catalogue-boundaries",
                    "adversarial",
                    "cross-host",
                    "recovery-orders",
                    "handoff",
                }
                | {
                    "native-filesystems-" + host
                    for host in prepare_release.REQUIRED_NATIVE_FILESYSTEMS
                },
            )
            out = root / "out"
            self.assertEqual(receipt["extension_qualifications"]["cross-host"]["cells"], 39)
            with zipfile.ZipFile(out / "qualification-evidence.zip") as retained:
                self.assertEqual(
                    retained.read(project.relative_to(inputs).as_posix()), project.read_bytes()
                )
                self.assertNotIn(unrelated.relative_to(inputs).as_posix(), retained.namelist())
                for host in ("linux", "win32", "darwin"):
                    name = "extension-cross-host-corpus-" + host + "/cross-host-" + host + ".zip"
                    self.assertEqual(retained.read(name), (inputs / name).read_bytes())
            self.assertEqual(len(list(out.iterdir())), 8)
            tutorial = receipt["tutorial"]
            self.assertEqual(tutorial["source_commit"], commit)
            self.assertFalse(tutorial["source_dirty"])
            self.assertFalse(tutorial["physical_hardware_qualified"])
            self.assertEqual(tutorial["screenshots"], len(build_tutorial.REQUIRED_IMAGES))
            self.assertEqual(
                tutorial["sha256"],
                hashlib.sha256((out / tutorial["artifact"]).read_bytes()).hexdigest(),
            )
            with zipfile.ZipFile(out / tutorial["artifact"]) as archive:
                self.assertEqual(
                    hashlib.sha256(archive.read("gui-validation.json")).hexdigest(),
                    tutorial["browser_report_sha256"],
                )
                evidence = json.loads(archive.read("tutorial-evidence.json"))
                self.assertEqual(evidence["source_commit"], commit)
                self.assertEqual(
                    evidence["browser_report_sha256"], tutorial["browser_report_sha256"]
                )
            self.assertEqual(
                {(row["engine"], row["dialog"]) for row in receipt["browser_workflows"]},
                {
                    ("chromium", "native"),
                    ("firefox", "native"),
                    ("webkit", "native"),
                    ("chromium", "fallback"),
                },
            )
            for row in receipt["browser_workflows"]:
                self.assertEqual(set(row["workflows"]), set(build_tutorial.WORKFLOWS))
                self.assertEqual(
                    row["sha256"], hashlib.sha256((inputs / row["report"]).read_bytes()).hexdigest()
                )
            sealed = set()
            for line in (out / "SHA256SUMS").read_text().splitlines():
                expected, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), expected)
                sealed.add(name)
            self.assertEqual(sealed, {path.name for path in out.iterdir()} - {"SHA256SUMS"})
            self.assertIn(commit, (root / "release-notes.md").read_text())
