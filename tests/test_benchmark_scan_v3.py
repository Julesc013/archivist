"""Qualification tools keep their helper and acquired footprint independently auditable."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import benchmark_v2 as benchmark


class BenchmarkScanTests(unittest.TestCase):
    def test_owned_small_filesystem_fixture_after_freezing_implementation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-benchmark-test-") as temporary:
            base = Path(temporary).resolve()
            implementation = base / "implementation"
            digest = benchmark.snapshot_implementation(implementation)
            self.assertIn("scripts/qualified_operations.py", digest)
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
