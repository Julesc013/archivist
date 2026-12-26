"""Controls for release proof, independent of the large disposable jobs."""

from __future__ import annotations

import unittest

from scripts.scale_evidence import check_catalogue, check_tree


def tree_fixture(sparse):
    count, folders = (1000, 100) if sparse else (1_000_000, 1000)
    runs = []
    for total in [5, 10, 20, 50, 100] if sparse else [0]:
        size = total * 10**11
        runs.append(
            dict(
                status="COMPLETE",
                fixture=dict(
                    mode="filesystem",
                    groups=folders,
                    members=count // folders,
                    file_bytes=size // count,
                    expected_files=count,
                    expected_directories=folders + 1,
                    expected_bytes=size,
                    sparse=sparse,
                    source_file_allocated_bytes=0 if sparse else None,
                ),
                measurement=dict(
                    counts=dict(files=count, directories=folders + 1, logical_bytes=size),
                    recorded_members=count + folders + 1,
                    acquisition_state="REVIEW" if sparse else "COMPLETE",
                    acquisition_issues=[dict(severity="info", code="SPARSE_EXPANDED", count=count)]
                    if sparse
                    else [],
                    plan_state="READY",
                    invariants=dict(
                        counts_match_fixture=True,
                        membership_covers_each_file_and_directory=True,
                        exact_once_reported=True,
                        requested_hashes_match_independent_fixture=True,
                        acquisition_state_matches_fixture=True,
                        plan_ready=True,
                        **({} if sparse else {"acquisition_complete": True}),
                    ),
                    acquisition_seconds=1.0,
                    plan_seconds=2.0,
                    memory=dict(after_queries=dict(peak_rss_bytes=50 * 1024**2)),
                    progress=dict(callbacks=1),
                ),
            )
        )
    return dict(
        runs=runs,
        state="PASS",
        filesystem_million=not sparse,
        sparse_sweep=sparse,
        million_only=False,
        repetitions=1,
        implementation_frozen=True,
        source_unchanged_during_run=True,
        working_tree_still_matches_tested_snapshot=True,
        temporary_root_exists_after_cleanup=False,
        tested_source_sha256={"model": "a" * 64},
    )


def catalogue_fixture():
    size = 100 * 10**12
    exact = size + 12800
    reader_limit = 1 << 48

    def trial(width, counts, maxima):
        files = sum(counts)
        return dict(
            rows=files,
            size=width,
            closed_bytes=8192,
            plans=[
                dict(
                    files=files,
                    reconciled_files=files,
                    size=width,
                    package_counts=counts,
                    reader_count_exceeded=False,
                    physical_rows=2443 if width == 0 else 2,
                    maximum=limit,
                    memory=dict(peak_rss_bytes=40960),
                    wall_s=1.0,
                    state="BLOCKED" if width and limit < exact else "READY",
                    data_estimate=exact if width else 51200023040,
                )
                for limit in maxima
            ],
        )

    return dict(
        cleanup_complete=True,
        reader_members=20_000_000,
        refused_count=20_000_001,
        refusal="Too many members",
        python="3.12",
        system="Linux",
        sqlite="3.55.0",
        single=trial(size, [1], [reader_limit, size, exact - 1, exact, exact + 1, size + 2**20]),
        large=trial(0, [10_000_000, 10_000_001], [reader_limit]),
    )


class ScaleEvidenceTests(unittest.TestCase):
    def test_real_million_and_index_import_are_not_interchangeable(self):
        check_tree(tree_fixture(False), sparse=False)
        for key, bad in (
            ("mode", "efu"),
            ("members", 999),
            ("expected_files", 999999),
            ("sparse", True),
        ):
            row = tree_fixture(False)
            row["runs"][0]["fixture"][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_tree(row, sparse=False)

    def test_sparse_size_allocation_and_expansion_notice_are_required(self):
        check_tree(tree_fixture(True), sparse=True)
        for mutate in (
            lambda r: r["runs"].pop(),
            lambda r: r["runs"].__setitem__(3, r["runs"][0]),
            lambda r: r["runs"][1]["fixture"].update(source_file_allocated_bytes=10**12),
            lambda r: r["runs"][0]["measurement"].update(acquisition_issues=[]),
            lambda r: r["runs"][-1]["measurement"]["invariants"].update(exact_once_reported=False),
            lambda r: r.update(temporary_root_exists_after_cleanup=True),
        ):
            row = tree_fixture(True)
            mutate(row)
            with self.assertRaises(ValueError):
                check_tree(row, sparse=True)

    def test_one_byte_refusal_and_legal_exact_coverage_are_required(self):
        check_catalogue(catalogue_fixture())
        for mutate in (
            lambda r: r["single"]["plans"][2].update(state="READY"),
            lambda r: r["single"]["plans"][3].update(maximum=100_000_000_012_801),
            lambda r: r["large"]["plans"][0].update(package_counts=[20_000_001]),
            lambda r: r["large"]["plans"][0].update(reconciled_files=20_000_000),
            lambda r: r.update(refusal="unknown"),
            lambda r: r.update(cleanup_complete=False),
        ):
            row = catalogue_fixture()
            mutate(row)
            with self.assertRaises(ValueError):
                check_catalogue(row)
