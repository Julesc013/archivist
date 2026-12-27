"""Qualification tools keep their helper and acquired footprint independently auditable."""

import json
import runpy
import tempfile
import sys
import unittest
from unittest import mock
from pathlib import Path

from scripts import benchmark_v2 as benchmark


class BenchmarkScanTests(unittest.TestCase):
    def test_million_layouts_use_real_writes_and_count_only_sparse_members(self):
        with tempfile.TemporaryDirectory(prefix="archivist-layouts-") as temporary:
            base = Path(temporary).resolve()
            implementation = base / "implementation"
            benchmark.snapshot_implementation(implementation)
            holes = sys.platform.startswith("linux") and benchmark.filesystem_facts(base).get(
                "filesystem_type"
            ) in ("ext4", "xfs", "btrfs", "tmpfs")
            layouts = {"empty": [0] * 4, "written": [1024] * 4}
            if holes:
                layouts.update(sparse=[1048576] * 4, mixed=[0, 256, 4096, 1048576])
            for name, sizes in layouts.items():
                with self.subTest(name=name):
                    case = benchmark.million_case(name)
                    self.assertEqual(case["groups"] * case["members"], 1000000)
                    directory = base / name
                    directory.mkdir()
                    spec = benchmark.fixture(dict(case, groups=4, members=2), directory)
                    files = sorted(Path(spec["input"]).glob("*/*.bin"))
                    self.assertEqual([p.stat().st_size for p in files], sorted(sizes * 2))
                    if name == "written":
                        self.assertEqual(files[0].read_bytes(), b"0123456789abcdef" * 64)
                    spec.update(
                        workspace=str(directory / "workspace"),
                        implementation_root=str(implementation),
                    )
                    descriptor = directory / "case.json"
                    descriptor.write_text(json.dumps(spec))
                    report = benchmark.execute_worker("application", descriptor, timeout=30)
                    self.assertTrue(all(report["invariants"].values()))
                    self.assertEqual(report["counts"]["logical_bytes"], 2 * sum(sizes))
                    issues = report["acquisition_issues"]
                    self.assertEqual(sum(i["count"] for i in issues), sizes.count(1048576) * 2)

    def test_the_wide_fixture_spills_with_only_relative_directory_bytes(self):
        from archivist.traversal import DirectoryFrontier

        with tempfile.TemporaryDirectory(prefix="archivist-wide-") as temporary:
            base = Path(temporary).resolve()
            # Use generated components without making 20,000 directories in
            # each interpreter job. The full topology job enumerates all of them.
            spec = benchmark.fixture({**benchmark.WIDE, "groups": 1}, base)
            root = Path(spec["input"])
            name = next(root.iterdir()).name
            self.assertEqual(len(name.encode("ascii")), 64)
            self.assertEqual(benchmark.WIDE["groups"], 20000)
            with DirectoryFrontier(base, memory_bytes=1024**2) as frontier:
                frontier.bind_root(root)
                for index in range(benchmark.WIDE["groups"]):
                    frontier.append(root / (str(index).zfill(5) + name[5:]))
                self.assertEqual(frontier.metrics()["frontier_peak_bytes"], 1360000)
                self.assertTrue(frontier.spilled)
                self.assertEqual(frontier.pop(), root / ("19999" + name[5:]))

    def test_owned_small_filesystem_fixture_after_freezing_implementation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-benchmark-test-") as temporary:
            base = Path(temporary).resolve()
            implementation = base / "implementation"
            digest = benchmark.snapshot_implementation(implementation)
            with mock.patch.dict("os.environ", {"GITHUB_SHA": "f" * 40}):
                identity = benchmark.freeze_benchmark_identity(implementation, digest)
            name = "source/_version.py"
            checkout = runpy.run_path(str(benchmark.ROOT / name))
            worker = runpy.run_path(str(implementation / name))
            self.assertEqual(identity["product_version"], checkout["__version__"])
            self.assertEqual(identity["source_commit"], checkout["__commit__"])
            self.assertEqual(worker["REVISION"], checkout["REVISION"])
            self.assertEqual(identity["checkout_version_sha256"], digest[name])
            self.assertEqual(
                identity["tested_source_sha256"][name],
                benchmark.file_hash(implementation / name),
            )
            self.assertIn("scripts/qualified_operations.py", digest)
            self.assertIn("source/recovery.py", digest)
            self.assertTrue(all("\\" not in key for key in digest))
            self.assertEqual(
                benchmark.file_hash(implementation / "scripts/qualified_operations.py"),
                digest["scripts/qualified_operations.py"],
            )
            fixture = base / "fixture"
            fixture.mkdir()
            spec = benchmark.fixture(
                {"name": "small", "mode": "filesystem", "groups": 2, "members": 3, "file_bytes": 0},
                fixture,
            )
            spec.update(
                workspace=str(fixture / "workspace"), implementation_root=str(implementation)
            )
            descriptor = fixture / "case.json"
            descriptor.write_text(json.dumps(spec))
            report = benchmark.execute_worker("application", descriptor, timeout=30)
            self.assertEqual(report["counts"], {"files": 6, "directories": 3, "logical_bytes": 0})
            self.assertTrue(all(report["invariants"].values()))
            self.assertGreater(report["acquisition_workspace"]["logical_bytes"], 0)
            self.assertEqual(
                report["workspace_after_plan_and_queries"]["logical_bytes"],
                report["workspace_bytes"],
            )

    def test_sparse_fixture_refuses_unqualified_provider_before_large_truncate(self):
        with tempfile.TemporaryDirectory(prefix="archivist-sparse-refusal-") as temporary:
            base = Path(temporary)
            with mock.patch.object(
                benchmark, "filesystem_facts", return_value={"filesystem_type": "unknown"}
            ):
                with self.assertRaisesRegex(RuntimeError, "hole-capable"):
                    benchmark.fixture(
                        {
                            "mode": "filesystem",
                            "groups": 1,
                            "members": 1,
                            "file_bytes": 10_000_000_000,
                            "sparse": True,
                        },
                        base,
                    )
            self.assertEqual(list((base / "source").iterdir()), [])

    def test_sparse_fixture_reports_expected_review_and_zero_payload_allocation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-sparse-test-") as temporary:
            base = Path(temporary).resolve()
            if not sys.platform.startswith("linux") or benchmark.filesystem_facts(base).get(
                "filesystem_type"
            ) not in ("ext4", "xfs", "btrfs", "tmpfs"):
                self.skipTest("Known Linux sparse fixture filesystem required")
            implementation = base / "implementation"
            benchmark.snapshot_implementation(implementation)
            fixture = base / "fixture"
            fixture.mkdir()
            spec = benchmark.fixture(
                {
                    "name": "small-sparse",
                    "mode": "filesystem",
                    "groups": 2,
                    "members": 3,
                    "file_bytes": 1024 * 1024,
                    "sparse": True,
                },
                fixture,
            )
            self.assertEqual(spec["source_file_allocated_bytes"], 0)
            spec.update(
                workspace=str(fixture / "workspace"), implementation_root=str(implementation)
            )
            descriptor = fixture / "case.json"
            descriptor.write_text(json.dumps(spec))
            report = benchmark.execute_worker("application", descriptor, timeout=30)
            self.assertTrue(all(report["invariants"].values()))
            self.assertEqual(report["acquisition_state"], "REVIEW")
            self.assertEqual(
                report["acquisition_issues"],
                [{"severity": "info", "code": "SPARSE_EXPANDED", "count": 6}],
            )
            self.assertEqual(report["counts"]["logical_bytes"], 6 * 1024 * 1024)
