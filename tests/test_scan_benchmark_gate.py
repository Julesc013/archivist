"""Modelled report mutations must not conceal missing real-scan qualification."""

import json
import tempfile
from pathlib import Path
from unittest import TestCase

import test_release_preparation as fixtures
from scripts import prepare_release


class ScanBenchmarkGateTests(TestCase):
    def fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = fixtures.ReleasePreparationTests().fixture(Path(temporary))
            return json.loads((inputs / "extension-scaling/scan-topology.json").read_text())

    def test_complete_model_is_accepted_and_missing_repeat_is_rejected(self):
        row = self.fixture()
        prepare_release.scan_topology_evidence(row)
        row["runs"].pop()
        with self.assertRaisesRegex(ValueError, "coverage"):
            prepare_release.scan_topology_evidence(row)

    def test_claimed_hashing_needs_the_observed_full_fixture_bytes(self):
        row = self.fixture()
        measured = row["runs"][-1]["measurement"]
        measured["invariants"]["requested_hashes_match_independent_fixture"] = False
        with self.assertRaisesRegex(ValueError, "hashes"):
            prepare_release.scan_topology_evidence(row)

    def test_unspilled_wide_frontier_and_unbounded_rss_refuse(self):
        for mutation in ("frontier", "rss"):
            row = self.fixture()
            measured = row["runs"][0]["measurement"]
            if mutation == "frontier":
                measured["traversal"]["frontier_spilled"] = 0
            else:
                measured["memory"]["after_queries"]["peak_rss_bytes"] = 257 * 1024 * 1024
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                prepare_release.scan_topology_evidence(row)
