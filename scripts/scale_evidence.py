"""Independent release checks for actual trees and synthetic planning boundaries."""

from __future__ import annotations

import math


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _positive(value):
    return type(value) is int and value > 0


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def filesystem_runs(report, mode, repetitions):
    """Validate the common benchmark envelope before testing a specific workload."""
    _require(
        report.get("state") == "PASS"
        and report.get(mode) is True
        and report.get("repetitions") == repetitions
        and report.get("million_only") is False
        and report.get("implementation_frozen") is True
        and report.get("source_unchanged_during_run") is True
        and report.get("working_tree_still_matches_tested_snapshot") is True
        and report.get("temporary_root_exists_after_cleanup") is False
        and bool(report.get("tested_source_sha256"))
        and "setup_or_cleanup_error" not in report,
        "Filesystem scaling source identity, repetitions or cleanup evidence is incomplete",
    )
    runs = report.get("runs")
    _require(isinstance(runs, list) and runs, "Missing filesystem runs")
    for run in runs:
        fixture, measured = run.get("fixture", {}), run.get("measurement", {})
        invariants, counts = measured.get("invariants", {}), measured.get("counts", {})
        _require(
            run.get("status") == "COMPLETE"
            and fixture.get("mode") == "filesystem"
            and counts.get("files") == fixture.get("expected_files")
            and _positive(counts.get("files"))
            and counts.get("directories") == fixture.get("expected_directories")
            and counts.get("logical_bytes") == fixture.get("expected_bytes")
            and measured.get("recorded_members") == counts["files"] + counts["directories"]
            and {
                "counts_match_fixture",
                "membership_covers_each_file_and_directory",
                "exact_once_reported",
                "requested_hashes_match_independent_fixture",
                "acquisition_state_matches_fixture"
                if mode == "sparse_sweep"
                else "acquisition_complete",
                "plan_ready",
            }
            <= set(invariants)
            and all(value is True for value in invariants.values())
            and measured.get("progress", {}).get("callbacks", 0) > 0
            and _seconds(measured.get("acquisition_seconds"))
            and _seconds(measured.get("plan_seconds"))
            and _positive(
                measured.get("memory", {}).get("after_queries", {}).get("peak_rss_bytes")
            ),
            "Filesystem scaling observed membership, hashes or progress is incomplete",
        )
    return runs


def check_tree(report, *, sparse):
    mode = "sparse_sweep" if sparse else "filesystem_million"
    runs = filesystem_runs(report, mode, 1)
    expected = [500_000_000_000, 10**12, 2 * 10**12, 5 * 10**12, 10**13] if sparse else [0]
    _require(len(runs) == len(expected), "Missing or extra filesystem workloads")
    for run, logical in zip(runs, expected):
        fixture, measured = run["fixture"], run["measurement"]
        files, groups = (1000, 100) if sparse else (1_000_000, 1000)
        _require(
            fixture.get("groups") == groups
            and fixture.get("members") == files // groups
            and fixture.get("file_bytes") == logical // files
            and fixture.get("sparse", False) is sparse
            and measured["counts"].get("files") == files
            and measured["counts"].get("directories") == groups + 1
            and measured["counts"].get("logical_bytes") == logical
            and measured.get("plan_state") == "READY"
            and measured.get("acquisition_state") == ("REVIEW" if sparse else "COMPLETE")
            and measured.get("acquisition_issues")
            == (
                [{"severity": "info", "code": "SPARSE_EXPANDED", "count": files}] if sparse else []
            ),
            "Filesystem shape, logical size, plan or scan status differs from the fixture",
        )
        if sparse:
            allocated = fixture.get("source_file_allocated_bytes")
            _require(
                type(allocated) is int and 0 <= allocated <= 4096 * files,
                "Missing or excessive sparse allocation",
            )


def check_catalogue(report):
    """Check independent span reconciliation and the separate reader refusal."""
    many = 20_000_001
    size = 100_000_000_000_000
    exact = size + 12_800
    _require(
        report.get("cleanup_complete") is True
        and report.get("reader_members") == many - 1
        and report.get("refused_count") == many
        and report.get("refusal") == "Too many members"
        and all(report.get(k) for k in ("python", "system", "sqlite")),
        "Missing large-catalogue reader refusal or cleanup",
    )
    for key, rows, width, counts in (
        ("single", 1, size, [1]),
        ("large", many, 0, [10_000_000, 10_000_001]),
    ):
        trial = report.get(key, {})
        plans = trial.get("plans", [])
        _require(
            trial.get("rows") == rows
            and trial.get("size") == width
            and _positive(trial.get("closed_bytes"))
            and isinstance(plans, list)
            and len(plans) == (6 if width else 1),
            "Incomplete catalogue workloads",
        )
        for plan in plans:
            _require(
                plan.get("files") == plan.get("reconciled_files") == rows
                and plan.get("size") == width
                and plan.get("package_counts") == counts
                and plan.get("reader_count_exceeded") is False
                and _positive(plan.get("physical_rows"))
                and _positive(plan.get("maximum"))
                and _positive(plan.get("memory", {}).get("peak_rss_bytes"))
                and _seconds(plan.get("wall_s"))
                and plan.get("state")
                == ("BLOCKED" if width and plan["maximum"] < exact else "READY")
                and (not width or plan.get("data_estimate") == exact),
                "Wrong catalogue membership, reader split or file-size decision",
            )
        if width:
            _require(
                {size, exact - 1, exact, exact + 1} <= {plan["maximum"] for plan in plans},
                "Missing one-byte file-fit boundary",
            )
