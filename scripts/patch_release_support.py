"""Strict publication receipts for bounded cross-host and invariant evidence."""

from __future__ import annotations

import hashlib
from itertools import permutations
import json
import math
from pathlib import Path
import re

from archivist.recovery import normalize_system_path
from scripts.mutation_evidence import FORMAT, classify_result

HOSTS = ("linux", "win32", "darwin")
CORPUS_BUDGET = 256 * 1024 * 1024
REPORT_BUDGET = 8 * 1024 * 1024
MUTANTS = {
    "approval-admission": (
        "source/operations.py",
        "test_operation_contract_v24.OperationContractTests.test_approval_argument_policy_is_independent_of_operation_execution",
        "16e54eff31343924baf72a7b577218e368e96ea275d179984641da7e6ec56d06",
    ),
    "protected-source-volume": (
        "source/source_media.py",
        "test_source_media_policy.SourceMediaPolicyTests.test_every_write_role_refuses_a_sibling_on_the_source_volume",
        "6e72d947b89d4030b49004cf8785bbf375dae560fee8c29bb0c5411823885128",
    ),
    "nested-source-policy": (
        "source/write_access.py",
        "test_source_media_policy.SourceMediaPolicyTests.test_nested_grant_cannot_discard_a_parent_protected_volume",
        "c399a4d319bb179407bfc8cf692b1f894fb4e100de87f0659c08d64761ff9d5d",
    ),
    "destination-readback-checksum": (
        "source/recovery.py",
        "test_restore_readback.RestoreReadbackTests.test_destination_mutation_at_flush_is_refused_and_partial_retained",
        "9b2165f625d54b59df5856d489dd5aa66f8a32cf14f71816ad0d4b7e74ae2512",
    ),
    "explicit-false-option": (
        "source/settings.py",
        "test_operation_explanation_v242.PassiveExplanationTests.test_false_zero_empty_and_cached_origins_use_shared_resolution",
        "22a60ff22eb10423ba9e624d2cc4848b90ce4c513817a3c4c241d00b6625cd1d",
    ),
    "share-path-redaction": (
        "source/operation_explanation.py",
        "test_operation_explanation_v242.PassiveExplanationTests.test_source_and_control_equal_paths_keep_same_redacted_alias",
        "edbdc5b6c1779c1c37678682e12000028e90af98ad0996eba43c03c4165d3435",
    ),
    "passive-description-stat": (
        "source/operation_explanation.py",
        "test_operation_explanation_v242.PassiveExplanationTests.test_app_explanation_entry_does_not_enter_workspace_or_scratch_scope",
        "9ef40377ed421fde46170bd1245ee133a0f31c8decde7ab83b1019b39c15a2ea",
    ),
}
ORACLE_MARKERS = {
    "approval-admission": "[oracle:approval-admission]",
    "protected-source-volume": "[oracle:protected-source-volume]",
    "nested-source-policy": "[oracle:nested-source-policy]",
    "destination-readback-checksum": "[oracle:destination-readback-checksum]",
    "explicit-false-option": "[oracle:explicit-false-option]",
    "share-path-redaction": "[oracle:share-path-redaction]",
    "passive-description-stat": "Passive description attempted os.stat",
}
GUARD_CASES = (
    "test_recovery_v2.RecoveryV2Tests.test_concatenated_tar_rejected_inside_and_beyond_parser_buffer",
    "test_recovery_v2.RecoveryV2Tests.test_missing_or_single_end_marker_refused",
    "test_recovery_v2.RecoveryV2Tests.test_invalid_late_tar_header_is_not_treated_as_end",
    "test_recovery_v2.RecoveryV2Tests.test_tar_metadata_must_match_manifest",
    "test_history_maintenance.HistoryMaintenanceTests.test_changed_export_after_publish_never_deletes_history",
    "test_retention_v23.RetentionTests.test_unknown_staging_object_is_never_adopted_or_deleted",
)
GRAMMAR_MODES = {
    "valid": None,
    "version": "INTENT_VERSION",
    "host": "INTENT_HOST",
    "digest": "INTENT_DIGEST",
    "missing-effective": "INTENT_INCOMPLETE",
    "wrong-type": "ARGUMENTS",
    "authority": "INTENT_AUTHORITY",
    "internal": "ARGUMENTS",
    "unknown": "ARGUMENTS",
    "duplicate-json": "INTENT_FORMAT",
    "relative-path": "INTENT_INCOMPLETE",
    "invisible": "INTENT_WORKSPACE",
    "missing-root": "INTENT_INCOMPLETE",
}
CAMPAIGN_LIMITS = {
    "aggregate_scratch_bytes": 2 * 1024**3,
    "source_copy_bytes": 64 * 1024**2,
    "files": 20000,
    "child_seconds": 45,
    "campaign_seconds": 300,
    "child_log_bytes": 1024**2,
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _sha(value, length=64):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def _count(value, maximum, minimum=0):
    return type(value) is int and minimum <= value <= maximum


def _seconds(value, maximum):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= maximum


def _dict(value, label):
    require(isinstance(value, dict), label + " must be an object")
    return value


def _rows(value, size, label):
    require(
        isinstance(value, list)
        and len(value) == size
        and all(isinstance(row, dict) for row in value),
        label + " has missing, duplicate, or malformed rows",
    )
    return value


def _pairs(values):
    result = {}
    for key, value in values:
        require(key not in result, "Duplicate evidence JSON key")
        result[key] = value
    return result


def _single(inputs, artifact, filename):
    # macOS /var and /tmp may be verified root-owned aliases. Keep arbitrary
    # input/descendant links forbidden rather than resolving the evidence tree.
    root = normalize_system_path(Path(inputs) / artifact)
    require(
        not any(path.is_symlink() for path in (root, *root.parents)),
        "Evidence directory may not follow links",
    )
    paths = list(root.rglob(filename))
    require(len(paths) == 1, "Expected exactly one " + artifact + "/" + filename)
    path = paths[0]
    require(
        path.is_file() and not any(parent.is_symlink() for parent in (path, *path.parents)),
        "Evidence files must be ordinary local files",
    )
    return path


def _bytes(path, limit):
    before = path.stat()
    require(0 < before.st_size <= limit, "Evidence file is empty or oversized")
    digest, total = hashlib.sha256(), 0
    with path.open("rb") as stream:
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            require(total <= limit, "Evidence grew beyond its size budget")
            digest.update(block)
    after = path.stat()
    require(
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        and total == before.st_size,
        "Evidence changed while being measured",
    )
    return total, digest.hexdigest()


def _read(path):
    size, expected = _bytes(path, REPORT_BUDGET)
    data = path.read_bytes()
    require(
        len(data) == size and hashlib.sha256(data).hexdigest() == expected,
        "Evidence changed before JSON parsing",
    )

    def invalid(_value):
        raise ValueError("Non-finite evidence JSON number")

    value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=invalid)
    return _dict(value, "Evidence"), expected


def _source(row, commit, version, host, format_name):
    require(
        row.get("format") == format_name
        and row.get("state") == "PASS"
        and row.get("source_commit") == row.get("source_head_sha") == commit
        and row.get("product_version") == version
        and row.get("host") == host
        and _sha(row.get("source_tree_sha"), 40)
        and row.get("source_dirty") is False
        and row.get("development_only") is False
        and row.get("cleanup_complete") is True
        and row.get("source_unchanged_during_run") is True
        and row.get("fixture_budget_bytes") == CORPUS_BUDGET
        and not row.get("error"),
        "Cross-host evidence lacks exact clean stable source, completion, or bounded scope",
    )


def _refusals(value, host):
    if host != "linux":
        require(value == [], "Unexpected cross-host source refusal")
        return
    row = _rows(value, 1, "Linux source-collision refusal")[0]
    require(
        row.get("scenario") == "case-collision"
        and row.get("state") == "PASS"
        and row.get("stage") == "source-preflight"
        and row.get("code") == "SOURCE_ERRORS"
        and row.get("reason_code") == "PORTABLE_COLLISION"
        and row.get("output_created") is False
        and row.get("source_payload_unchanged") is True,
        "Linux source-collision refusal or original-byte evidence is absent",
    )


def _metadata(row, expected_fields):
    value = _dict(row.get("ordinary_metadata"), "Ordinary metadata oracle")
    mismatches = value.get("mismatches")
    require(
        value.get("fields_checked") == expected_fields
        and type(value.get("fields_checked")) is int
        and isinstance(value.get("boundary"), str)
        and 20 <= len(value["boundary"]) <= 2000
        and isinstance(mismatches, list)
        and len(mismatches) <= expected_fields,
        "Metadata precision/mode observations or qualification limits are missing",
    )
    require(
        (value.get("state") == "VERIFIED" and not mismatches)
        or (value.get("state") == "DEGRADED" and bool(mismatches)),
        "Metadata degradation is inconsistent with its observed mismatches",
    )
    seen = set()
    for item in mismatches:
        item = _dict(item, "Metadata mismatch")
        require(
            isinstance(item.get("path"), str)
            and item["path"]
            and item.get("field") in ("mode", "mtime_ns")
            and isinstance(item.get("expected"), str)
            and isinstance(item.get("observed"), str)
            and item["expected"] != item["observed"],
            "Invalid metadata difference",
        )
        key = (item["path"], item["field"])
        require(key not in seen, "Duplicate metadata difference")
        seen.add(key)
    return value


def _cross_cell(row, target):
    source, scenario, policy = row.get("source_host"), row.get("scenario"), row.get("policy")
    require(
        source in HOSTS and row.get("target_host") == target and row.get("state") == "PASS",
        "Cross-host cell source/target/status mismatch",
    )
    # Keep release expectations independent from the producer and its report.
    mixed = scenario == "mixed"
    methods = ["7z-copy", "7z-lzma2", "none", "zip-deflate", "zip-store"] if mixed else ["none"]
    require(
        row.get("data_codecs") == methods,
        "Cross-host data package methods do not cover the required scenario",
    )
    native = scenario == "native"
    profile = (
        "logical-files-v1"
        if scenario in ("ordinary", "mixed")
        else "posix-user-xattrs-v1"
        if scenario == "xattrs"
        else ("apple-forks-v1" if source == "darwin" else "windows-ads-v1")
    )
    require(row.get("profile") == profile, "Cross-host preservation profile mismatch")
    if native and policy == "native" and source != target:
        reason = (
            "Apple forks require native macOS APIs"
            if source == "darwin"
            else "Windows ADS require native Windows APIs"
        )
        require(
            row.get("outcome") == "EXPLICIT_NATIVE_REFUSAL"
            and type(row.get("returncode")) is int
            and row["returncode"] == 1
            and row.get("output_created") is False
            and row.get("reason") == reason + "; choose portable or discard recovery explicitly",
            "Incompatible native metadata lacks its explicit refusal before publication",
        )
        return None
    require(
        row.get("outcome") == "RESTORED_VERIFIED"
        and type(row.get("returncode")) is int
        and row["returncode"] == 0
        and row.get("xattrs_discarded") is (scenario == "xattrs" and target != "linux")
        and row.get("metadata_policy")
        == (
            {"native": "NATIVE", "portable": "PORTABLE_EXPORT", "discard": "DISCARDED"}[policy]
            if native
            else "NOT_REQUESTED"
        ),
        "Cross-host restore lacks verified bytes or explicit metadata-loss policy",
    )
    oracle = _dict(row.get("oracle"), "Independent restore oracle")
    expected = {
        "ordinary_files": 3 if native else (7 if mixed else 5),
        "directories": 2 if native else (6 if mixed else 3),
        "native_streams": (1 if source == "darwin" else 6) if native and policy != "discard" else 0,
        "selected_attributes": 3 if native and policy != "discard" and source == "darwin" else 0,
    }
    require(
        all(
            type(oracle.get(key)) is int and oracle[key] == value for key, value in expected.items()
        )
        and oracle.get("policy") == ("portable" if native and policy == "portable" else "native"),
        "Independent cross-host file/directory/native-stream coverage is incomplete",
    )
    if scenario in ("ordinary", "mixed"):
        selected = _dict(row.get("selection"), "Independent selective restore")
        extent = {
            "requested": 6 if mixed else 3,
            "ordinary_files": 5 if mixed else 2,
            "directories": 6 if mixed else 3,
            "logical_bytes": 184120 if mixed else 19,
        }
        require(
            selected.get("scope") == "PARTIAL_PLAN"
            and selected.get("state") == "RESTORED_VERIFIED"
            and selected.get("exact_tree") is True
            and all(
                type(selected.get(key)) is int and selected[key] == value
                for key, value in extent.items()
            ),
            "Cross-host partial restore requires the exact selected tree and byte counts",
        )
    return _metadata(row, 2 * expected["ordinary_files"])


def _recovery_turn(turn, order, commit, version, expected):
    require(
        turn.get("commit") == commit
        and turn.get("version") == version
        and turn.get("state") == "PASS"
        and turn.get("order") == list(order)
        and all(type(n) is int for n in turn["order"])
        and turn.get("encodings") == ["zip-deflate", "7z-lzma2", "none"]
        and turn.get("offline_project") == "AP2/12"
        and turn.get("standalone_restores") == turn.get("volumes") == 3
        and turn.get("media_unchanged") is True
        and turn.get("staging_removed") is True
        and turn.get("empty_directories") == 3
        and turn.get("output_partials") == 0
        and turn.get("sha256") == expected,
        "Recovery order lacks the original independent restores or exact fixture",
    )
    # Attachment index, observation, process status and published tree visibility.
    timeline = (
        (0, "wait", 0, False),
        (1, "member", 61, False),
        (1, "verified", 62, False),
        (1, "wait", 0, False),
        (2, "member", 61, False),
        (2, "verified", 62, False),
        (2, "before", 63, False),
        (2, "after", 64, True),
        (2, "finish", 0, True),
    )
    previous = partials = retained = 0
    steps = _rows(turn.get("steps"), len(timeline), "Recovery order steps")
    for event, (position, name, status, visible) in zip(steps, timeline):
        files = event.get("intact_files")
        amount = event.get("work_partial_bytes")
        allocated = event.get("work_allocated_bytes")
        complete = 3 * (position + 1)
        if name == "member":
            partials += 1
        require(
            event.get("step") == name
            and type(event.get("exit")) is int
            and type(event.get("volume")) is int
            and event.get("volume") == order[position]
            and event.get("exit") == status
            and event.get("output_visible") is visible
            and event.get("preserved_inodes") == previous
            and _count(files, complete, previous if name == "member" else complete)
            and event.get("work_partials") == partials
            and _count(amount, 9 * 1024**2)
            and "work_allocated_bytes" in event
            and (allocated is None or (type(allocated) is int and allocated >= 0))
            and (amount - retained > 131072 if name == "member" else amount == retained),
            "Recovery order has inconsistent media, retained files or publication",
        )
        previous, retained = files, amount
        if status:
            continue
        result = _dict(event.get("result"), "Recovery result")
        review = _dict(event.get("review"), "Recovery review")
        missing = result.get("missing_package_ids")
        packages = 2 * (position + 1)
        require(
            result.get("state") == ("RESTORED_VERIFIED" if visible else "WAITING_MEDIA")
            and result.get("published") is visible
            and result.get("expected_packages") == 6
            and result.get("packages") == packages
            and result.get("missing_packages") == 6 - packages
            and isinstance(missing, list)
            and all(isinstance(item, str) for item in missing)
            and len(missing) == len(set(missing)) == 6 - packages
            and event.get("previously_checked") == (0, 2, 6)[position]
            and event.get("metadata_loss") is False
            and review.get("enough_media") is visible
            and review.get("can_finish") is visible
            and review.get("partials")
            == event.get("retained_partials")
            == dict(files=partials, logical_bytes=amount, allocated_bytes=allocated, complete=True),
            "Recovery order has incomplete results or inconsistent resume evidence",
        )
    require(
        turn.get("work_partials") == partials and turn.get("work_partial_bytes") == retained,
        "Recovery session partial counts differ",
    )
    return retained


def recovery_order_evidence(inputs, commit, version, tree):
    """Reconstruct three native sets of six orders from the observed transitions."""
    expected = {}
    for n in range(3):
        data = hashlib.shake_256(bytes([n])).digest(3 * 1024**2 + n)
        expected[f"raw{n}.dat"] = hashlib.sha256(data).hexdigest()
        expected[f"empty{n}.dat"] = hashlib.sha256(b"").hexdigest()
        expected[f"notes{n}.txt"] = hashlib.sha256(("Île,2026,\n" * 1056).encode()).hexdigest()
    hosts = {}
    for host in HOSTS:
        path = _single(inputs, "extension-cross-host-" + host, "recovery-orders.json")
        row, digest = _read(path)
        require(
            row.get("format") == "ArchivistRecoveryOrders/1"
            and row.get("state") == "PASS"
            and row.get("source_commit") == row.get("source_head_sha") == commit
            and row.get("source_tree_sha") == tree
            and row.get("product_version") == version
            and row.get("host") == host
            and row.get("source_dirty") is False
            and row.get("cleanup_complete") is True,
            "Recovery order evidence differs from the checked source or host",
        )
        turns = _rows(row.get("orders"), 6, "Native recovery orders")
        retained = [
            _recovery_turn(turn, order, commit, version, expected)
            for turn, order in zip(turns, permutations(range(3)))
        ]
        hosts[host] = dict(sha256=digest, retained_session_bytes=retained)
    orders = sum(len(value["retained_session_bytes"]) for value in hosts.values())
    return dict(
        state="PASS",
        hosts=hosts,
        orders=orders,
        independent_restores=3 * orders,
        interruptions=6 * orders,
    )


def cross_host_evidence(inputs, commit, version):
    """Bind three producer ZIPs to three exact-source complete consumer matrices."""
    require(_sha(commit, 40) and isinstance(version, str), "Invalid expected release identity")
    corpus, reports, trees, degraded = {}, [], set(), []
    for host in HOSTS:
        artifact = "extension-cross-host-corpus-" + host
        creation_path = _single(inputs, artifact, "cross-host-" + host + ".json")
        archive_path = _single(inputs, artifact, "cross-host-" + host + ".zip")
        creation, receipt_sha = _read(creation_path)
        _source(creation, commit, version, host, "ArchivistCrossHostCreation/2")
        size, digest = _bytes(archive_path, CORPUS_BUDGET)
        require(
            creation.get("archive") == archive_path.name
            and creation.get("archive_sha256") == digest
            and type(creation.get("bytes")) is int
            and creation["bytes"] == size
            and type(creation.get("entries")) is int
            and creation["entries"] == 3,
            "Cross-host corpus bytes, hash, or scenario count differs from creation receipt",
        )
        trees.add(creation["source_tree_sha"])
        corpus[host] = {
            "host": host,
            "bytes": size,
            "sha256": digest,
            "receipt_sha256": receipt_sha,
        }
    restorations = refusals = 0
    for target in HOSTS:
        report_path = _single(inputs, "extension-cross-host-" + target, "cross-host.json")
        row, digest = _read(report_path)
        _source(row, commit, version, target, "ArchivistCrossHostQualification/2")
        trees.add(row["source_tree_sha"])
        require(
            row.get("hardware_qualified") is False
            and row.get("expected_hosts") == list(HOSTS)
            and isinstance(row.get("qualification_boundary"), str)
            and len(row["qualification_boundary"]) >= 30,
            "Cross-host qualification exceeds its native/physical boundary",
        )
        corpora = _rows(row.get("corpora"), 3, "Consumer corpus inventory")
        require(
            all(isinstance(item.get("host"), str) for item in corpora)
            and {item["host"] for item in corpora} == set(HOSTS),
            "Missing or duplicate consumed corpus host",
        )
        for item in corpora:
            host = item["host"]
            require(
                item.get("sha256") == corpus[host]["sha256"]
                and type(item.get("bytes")) is int
                and item["bytes"] == corpus[host]["bytes"]
                and item.get("source_commit") == commit
                and item.get("source_tree_sha") == row["source_tree_sha"]
                and item.get("source_dirty") is False
                and item.get("development_only") is False,
                "Consumer did not use the exact clean published producer corpus",
            )
            _refusals(item.get("source_refusals"), host)
        cells = _rows(row.get("cells"), 13, "Cross-host scenario matrix")
        wanted = (
            {(host, scenario, "native") for host in HOSTS for scenario in ("ordinary", "mixed")}
            | {("linux", "xattrs", "native")}
            | {
                (host, "native", policy)
                for host in ("win32", "darwin")
                for policy in ("native", "portable", "discard")
            }
        )
        observed = []
        for cell in cells:
            require(
                all(
                    isinstance(cell.get(field), str)
                    for field in ("source_host", "scenario", "policy")
                ),
                "Malformed cross-host matrix key",
            )
            observed.append((cell["source_host"], cell["scenario"], cell["policy"]))
        require(
            set(observed) == wanted and len(set(observed)) == len(observed),
            "Missing, duplicate, or foreign cross-host scenario/policy cell",
        )
        for cell in cells:
            metadata = _cross_cell(cell, target)
            if metadata is None:
                refusals += 1
            else:
                restorations += 1
                if metadata["state"] == "DEGRADED":
                    degraded.append(
                        {
                            "source_host": cell["source_host"],
                            "target_host": target,
                            "scenario": cell["scenario"],
                            "policy": cell["policy"],
                            **metadata,
                        }
                    )
        reports.append({"host": target, "sha256": digest, "cells": len(cells)})
    require(
        len(trees) == 1 and restorations == 35 and refusals == 4,
        "Cross-host source tree or required restoration/refusal count differs",
    )
    return {
        "state": "PASS",
        "source_commit": commit,
        "source_tree_sha": next(iter(trees)),
        "product_version": version,
        "source_target_pairs": 9,
        "cells": 39,
        "restorations": restorations,
        "native_refusals": refusals,
        "degraded_metadata": degraded,
        "corpora": list(corpus.values()),
        "reports": reports,
        "hardware_qualified": False,
        "qualification_boundary": "Owned cross-host logical archives and declared metadata policies; recorded mode/time loss remains degraded. No physical hardware, arbitrary driver, ACL or ownership qualification.",
    }


def _child_result(value, count):
    value = _dict(value, "Adversarial child result")
    require(
        type(value.get("ran")) is int
        and value["ran"] == count
        and value.get("skipped") == []
        and type(value.get("returncode")) is int
        and value["returncode"] == 0
        and _seconds(value.get("seconds"), CAMPAIGN_LIMITS["child_seconds"])
        and _count(
            value.get("scratch_peak_observed_bytes"), CAMPAIGN_LIMITS["aggregate_scratch_bytes"]
        )
        and isinstance(value.get("failures"), list)
        and isinstance(value.get("errors"), list),
        "Adversarial child was incomplete, skipped, timed out, or exceeded its bounds",
    )
    return value


def adversarial_evidence(inputs, commit, version):
    """Reject green summaries without every named behavioral oracle and bounded run."""
    require(_sha(commit, 40) and isinstance(version, str), "Invalid expected release identity")
    path = _single(inputs, "extension-adversarial", "adversarial.json")
    row, digest = _read(path)
    source = _dict(row.get("source"), "Adversarial source")
    require(
        row.get("format") == FORMAT
        and row.get("state") == "PASS"
        and row.get("version") == version
        and row.get("source_sha") == source.get("commit") == commit
        and _sha(source.get("tree"), 40)
        and source.get("clean") is True
        and row.get("source_after") == source
        and row.get("source_unchanged_during_run") is True
        and row.get("development_only") is False
        and row.get("physical_hardware") == "NOT_PERFORMED"
        and row.get("platform") == "linux"
        and row.get("owned_scratch_removed") is True
        and row.get("scratch_identity_checked") is True
        and not row.get("failure")
        and not row.get("leftover_resources"),
        "Adversarial source, completion or cleanup evidence is invalid",
    )
    require(
        row.get("limits") == CAMPAIGN_LIMITS
        and all(type(value) is int for value in row["limits"].values())
        and _seconds(row.get("seconds"), CAMPAIGN_LIMITS["campaign_seconds"])
        and _count(
            row.get("scratch_final_observed_bytes"), CAMPAIGN_LIMITS["aggregate_scratch_bytes"]
        )
        and _count(row.get("scratch_files"), CAMPAIGN_LIMITS["files"]),
        "Adversarial resource bounds differ",
    )
    copied = _dict(row.get("source_copy"), "Disposable source copy")
    require(
        _count(copied.get("bytes"), CAMPAIGN_LIMITS["source_copy_bytes"], 1)
        and _count(copied.get("files"), CAMPAIGN_LIMITS["files"], 1),
        "Disposable source copy is missing or oversized",
    )
    baseline = _child_result(row.get("baseline"), 13)
    required_tests = {value[1] for value in MUTANTS.values()} | set(GUARD_CASES)
    require(
        baseline.get("success") is True
        and baseline["failures"] == baseline["errors"] == []
        and isinstance(baseline.get("tests"), list)
        and len(baseline["tests"]) == 13
        and all(isinstance(test, str) for test in baseline["tests"])
        and set(baseline["tests"]) == required_tests,
        "Unmodified adversarial baseline lacks all 13 passing oracles",
    )
    selected = row.get("selected_mutants")
    require(
        isinstance(selected, list)
        and len(selected) == len(MUTANTS)
        and all(isinstance(name, str) for name in selected)
        and set(selected) == set(MUTANTS)
        and row.get("all_critical_mutants_selected") is True,
        "Critical mutant coverage is incomplete",
    )
    mutants = _rows(row.get("mutants"), len(MUTANTS), "Critical mutant results")
    require(
        all(isinstance(item.get("id"), str) for item in mutants)
        and {item["id"] for item in mutants} == set(MUTANTS),
        "Duplicate or missing critical mutant result",
    )
    summary = []
    for mutant in mutants:
        name = mutant["id"]
        source_path, test, site = MUTANTS[name]
        result = _child_result(mutant.get("result"), 1)
        require(
            mutant.get("state") == "KILLED"
            and mutant.get("path") == source_path
            and mutant.get("site_sha256") == site
            and isinstance(mutant.get("oracle"), str)
            and mutant["oracle"]
            and mutant.get("marker") == ORACLE_MARKERS[name]
            and classify_result(result, test, ORACLE_MARKERS[name]) == "KILLED",
            "Critical mutant survived or lacks an independent behavioral assertion failure",
        )
        for failure in result["failures"] + result["errors"]:
            failure = _dict(failure, "Mutant failure")
            require(
                isinstance(failure.get("test"), str)
                and (failure["test"] == test or failure["test"].startswith(test + " ("))
                and isinstance(failure.get("traceback"), str)
                and 0 < len(failure["traceback"]) <= 12000
                and not any(
                    term in failure["traceback"]
                    for term in ("SyntaxError:", "ImportError:", "ModuleNotFoundError:")
                ),
                "Mutant failed to import/collect its intended behavioral oracle",
            )
        summary.append(
            {"id": name, "site_sha256": site, "behavioral_failures": len(result["failures"])}
        )
    grammar = _dict(row.get("grammar"), "Seeded parser campaign")
    require(
        type(grammar.get("seed")) is int
        and grammar["seed"] == 2422026
        and type(grammar.get("cases")) is int
        and grammar["cases"] == 128
        and _sha(grammar.get("corpus_sha256"))
        and isinstance(grammar.get("corpus_normalization"), str)
        and grammar["corpus_normalization"]
        and grammar.get("unopened_paths_remain_absent") is True,
        "Seeded corpus identity, size, or unopened-path protection is missing",
    )
    for index, record in enumerate(_rows(grammar.get("records"), 128, "Seeded corpus results")):
        mode = tuple(GRAMMAR_MODES)[index % len(GRAMMAR_MODES)]
        accepted = mode == "valid"
        require(
            type(record.get("index")) is int
            and record["index"] == index
            and record.get("mode") == mode
            and record.get("expected_acceptance") is accepted
            and record.get("observed_acceptance") is accepted
            and record.get("refusal") == GRAMMAR_MODES[mode],
            "Seeded grammar acceptance/refusal oracle differs",
        )
    sentinel = _dict(grammar.get("sentinel"), "Protected original sentinel")
    original = b"archival original: seeded parser/preview campaign must not touch this\n"
    require(
        sentinel.get("unchanged") is True
        and type(sentinel.get("bytes")) is int
        and sentinel["bytes"] == len(original)
        and sentinel.get("sha256") == hashlib.sha256(original).hexdigest()
        and type(sentinel.get("mtime_ns")) is int
        and _count(sentinel.get("inode"), 2**64, 1),
        "Protected original bytes or identity were not preserved",
    )
    return {
        "state": "PASS",
        "source_commit": commit,
        "source_tree_sha": source["tree"],
        "product_version": version,
        "report_sha256": digest,
        "seed": grammar["seed"],
        "cases": grammar["cases"],
        "corpus_sha256": grammar["corpus_sha256"],
        "baseline_tests": 13,
        "mutants": summary,
        "limits": dict(CAMPAIGN_LIMITS),
        "physical_hardware": "NOT_PERFORMED",
        "cleanup_complete": True,
    }
