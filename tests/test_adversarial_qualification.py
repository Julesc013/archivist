"""The qualification gate must fail honestly and mutate only its private copy."""

import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from test_core import ROOT


SPEC = importlib.util.spec_from_file_location(
    "archivist_adversarial_gate", ROOT / "scripts" / "check_adversarial.py"
)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class AdversarialQualificationTests(unittest.TestCase):
    def test_all_qualification_sites_are_unique_and_match_the_release_receipt(self):
        from scripts import patch_release_support as release

        self.assertCountEqual([case["id"] for case in gate.MUTANTS], release.MUTANTS.keys())
        for case in gate.MUTANTS:
            with self.subTest(case=case["id"]):
                source = (ROOT / case["path"]).read_text(encoding="utf-8")
                self.assertEqual(source.count(case["before"]), 1)
                site = hashlib.sha256(case["before"].encode()).hexdigest()
                self.assertEqual(release.MUTANTS[case["id"]], (case["path"], case["test"], site))
                self.assertEqual(release.ORACLE_MARKERS[case["id"]], case["marker"])

    def test_seed_replays_same_corpus_despite_random_owned_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            a = gate.grammar_campaign(2422026, 26, first)
            b = gate.grammar_campaign(2422026, 26, second)
            self.assertEqual(a["corpus_sha256"], b["corpus_sha256"])
            self.assertEqual(a["records"], b["records"])
            self.assertTrue(a["sentinel"]["unchanged"])
            self.assertTrue(b["unopened_paths_remain_absent"])
            different = list(gate.generate_cases(123, 26, first, first))
            matching = list(gate.generate_cases(2422026, 26, first, first))
            self.assertNotEqual(different[0]["corpus_text"], matching[0]["corpus_text"])

    # An imported checkout on the parent's search path must not shadow the fixture.
    @mock.patch.dict(os.environ, {"PYTHONPATH": str(ROOT)})
    def test_survivor_and_unresolved_never_pass_or_modify_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, scratch = root / "checkout", root / "scratch"
            for path in (checkout / "source", checkout / "tests", checkout / "scripts", scratch):
                path.mkdir(parents=True)
            guard = checkout / "source" / "guard.py"
            original = "enabled = True\n"
            guard.write_text(original, encoding="utf-8")
            (checkout / "archivist.py").write_text("", encoding="utf-8")
            (checkout / "scripts" / "qualified_operations.py").write_text(
                "expected = True\n", encoding="utf-8"
            )
            (checkout / "tests" / "test_mutation_guard.py").write_text(
                "import unittest\nfrom source import guard\n"
                "from scripts.qualified_operations import expected\n"
                "class GuardTests(unittest.TestCase):\n"
                "    def test_original_guard(self):\n"
                "        self.assertIs(guard.enabled, expected, msg='[oracle:self-check]')\n",
                encoding="utf-8",
            )
            cases = (
                ("enabled = True", "enabled = False", "KILLED", "PASS", False),
                ("enabled = True", "enabled = True # equivalent", "SURVIVED", "FAIL", False),
                ("missing site", "enabled = False", "UNRESOLVED", "FAIL", False),
                ("enabled = True", "enabled = ???", "UNRESOLVED", "FAIL", False),
                (
                    "enabled = True",
                    "raise AssertionError('unrelated setup failure')",
                    "UNRESOLVED",
                    "FAIL",
                    False,
                ),
                ("enabled = True", "enabled = False", "KILLED", "FAIL", True),
            )
            for before, after, expected_mutant, expected_gate, source_changed in cases:
                mutant = {
                    "id": "self-check",
                    "path": "source/guard.py",
                    "before": before,
                    "after": after,
                    "test": "test_mutation_guard.GuardTests.test_original_guard",
                    "oracle": "A known guard assertion observes the mutated value.",
                    "marker": "[oracle:self-check]",
                }
                with self.subTest(expected=expected_mutant, replacement=after), mock.patch.object(
                    gate, "ROOT", checkout
                ), mock.patch.object(gate, "MUTANTS", (mutant,)), mock.patch.object(
                    gate, "GUARD_CASES", ()
                ), mock.patch.object(
                    gate,
                    "_source",
                    side_effect=[
                        {"commit": "fixture", "tree": "fixture", "clean": True},
                        {
                            "commit": "changed" if source_changed else "fixture",
                            "tree": "fixture",
                            "clean": True,
                        },
                    ],
                ):
                    report = gate.run_campaign(cases=13, scratch_parent=scratch)
                    self.assertEqual(report["state"], expected_gate, report)
                    self.assertEqual(report["mutants"][0]["state"], expected_mutant, report)
                    self.assertTrue(report["owned_scratch_removed"], report)
                    self.assertEqual(report["source_unchanged_during_run"], not source_changed)
                    self.assertEqual(guard.read_text(encoding="utf-8"), original)
                    self.assertEqual(list(scratch.iterdir()), [])

    def test_live_scratch_sampling_tolerates_only_disappearing_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            retained = root / "retained"
            retained.write_bytes(b"abc")
            journal = root / "temporary-journal"
            journal.write_bytes(b"transient")
            original = Path.lstat

            def vanished(path, *args, **kwargs):
                if path == journal:
                    raise FileNotFoundError(str(path))
                return original(path, *args, **kwargs)

            with mock.patch.object(Path, "lstat", vanished):
                self.assertEqual(gate._tree_size(root, live=True), (3, 1))
                with self.assertRaises(FileNotFoundError):
                    gate._tree_size(root)

            def inaccessible(path, *args, **kwargs):
                if path == journal:
                    raise PermissionError(str(path))
                return original(path, *args, **kwargs)

            with mock.patch.object(Path, "lstat", inaccessible), self.assertRaises(PermissionError):
                gate._tree_size(root, live=True)

    def test_cleanup_refuses_a_substituted_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            moved = parent / "moved-owned-directory"
            with self.assertRaisesRegex(RuntimeError, "refuse recursive cleanup"):
                with gate._owned_scratch(parent) as owned:
                    owned.rename(moved)
                    owned.mkdir()
                    sentinel = owned / "foreign-marker"
                    sentinel.write_bytes(b"do not remove")
            self.assertEqual(sentinel.read_bytes(), b"do not remove")
            self.assertTrue(moved.is_dir())


if __name__ == "__main__":
    unittest.main()
