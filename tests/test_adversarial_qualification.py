"""The qualification gate must fail honestly and mutate only its private copy."""

import importlib.util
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

    def test_survivor_and_unresolved_never_pass_or_modify_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            checkout, scratch = root / "checkout", root / "scratch"
            for path in (checkout / "source", checkout / "tests", scratch):
                path.mkdir(parents=True)
            guard = checkout / "source" / "guard.py"
            original = "enabled = True\n"
            guard.write_text(original, encoding="utf-8")
            (checkout / "archivist.py").write_text("", encoding="utf-8")
            (checkout / "tests" / "test_mutation_guard.py").write_text(
                "import unittest\nfrom source import guard\n"
                "class GuardTests(unittest.TestCase):\n"
                "    def test_original_guard(self):\n"
                "        self.assertIs(guard.enabled, True, msg='[oracle:self-check]')\n",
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
