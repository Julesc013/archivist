"""Keep native JSON results complete when unittest emits several case outcomes."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from scripts import run_tests


class TestRunnerReportTests(unittest.TestCase):
    def report(self, *cases, verify_checkout=False):
        suite = unittest.TestSuite(
            unittest.defaultTestLoader.loadTestsFromTestCase(case) for case in cases
        )
        with tempfile.TemporaryDirectory(prefix="archivist-runner-report-") as temporary:
            path = Path(temporary) / "result.json"
            stream = io.StringIO()
            arguments = ["run_tests.py", "--quiet", "--json-out", str(path)]
            with mock.patch.object(unittest.defaultTestLoader, "discover", return_value=suite):
                with mock.patch.object(sys, "argv", arguments):
                    with mock.patch.object(sys, "stderr", stream):
                        code = run_tests.main(verify_checkout=verify_checkout)
            return code, json.loads(path.read_text(encoding="utf-8")), stream.getvalue()

    def counts(self, data):
        return {key: data[key] for key in ("run", "passed", "failed", "errors", "skipped")}

    def test_report_uses_observed_source_and_checks_both_ends_in_ci(self):
        commit = "b" * 40
        with mock.patch.dict(os.environ, {"GITHUB_SHA": ""}), mock.patch.object(
            run_tests, "REVISION", commit
        ), mock.patch.object(run_tests, "revision", return_value=commit) as final:
            _, embedded, _ = self.report()
            final.assert_not_called()
            self.assertFalse(embedded["source_unchanged_during_run"])
            _, local, _ = self.report(verify_checkout=True)
            self.assertEqual(local["source_commit"], commit)
            self.assertFalse(local["source_dirty"])
            self.assertTrue(local["source_unchanged_during_run"])
            final.return_value = commit + ".dirty"
            _, changed, _ = self.report(verify_checkout=True)
            self.assertFalse(changed["source_unchanged_during_run"])
            os.environ["GITHUB_SHA"] = commit
            with self.assertRaises(ValueError):
                self.report(verify_checkout=True)
            final.return_value = commit
            with mock.patch.object(run_tests, "REVISION", "a" * 40), self.assertRaises(ValueError):
                self.report(verify_checkout=True)

    def test_subtest_outcomes_aggregate_once_and_retain_each_failure(self):
        class Cases(unittest.TestCase):
            def test_1_failures(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertEqual(value, 0, "owned subtest failure")

            def test_2_error_and_failure(self):
                with self.subTest(kind="failure"):
                    self.fail("owned mixed failure")
                with self.subTest(kind="error"):
                    raise RuntimeError("owned mixed error")

            def test_3_partial_skip(self):
                with self.subTest(kind="skip"):
                    self.skipTest("owned partial skip")
                with self.subTest(kind="pass"):
                    self.assertEqual(1, 1)

            def test_4_all_skipped(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.skipTest("owned skipped choice " + str(value))

            def test_5_successful_subtests(self):
                for value in (1, 2):
                    with self.subTest(value=value):
                        self.assertGreater(value, 0)

        code, data, output = self.report(Cases)
        self.assertEqual(code, 1, output)
        self.assertEqual(
            self.counts(data), {"run": 5, "passed": 1, "failed": 1, "errors": 1, "skipped": 2}
        )
        self.assertEqual(data["unittest_tests_run"], 5)
        self.assertEqual(data["unittest_outcomes"]["failures"], 3)
        self.assertEqual(data["unittest_outcomes"]["skipped"], 3)
        records = data["tests"]
        self.assertEqual(len(records), 5)
        self.assertEqual(len({item["test"] for item in records}), 5)
        self.assertEqual(
            [item["status"] for item in records], ["FAIL", "ERROR", "SKIP", "SKIP", "PASS"]
        )
        failures = records[0]["subtests"]
        self.assertEqual([item["status"] for item in failures], ["FAIL", "FAIL"])
        for value, item in zip((1, 2), failures):
            self.assertIn("value=" + str(value), item["test"])
            self.assertIn("owned subtest failure", item["traceback"])
        mixed = records[1]["subtests"]
        self.assertEqual([item["status"] for item in mixed], ["FAIL", "ERROR"])
        self.assertIn("RuntimeError: owned mixed error", mixed[1]["traceback"])
        self.assertEqual(records[2]["subtests"][0]["reason"], "owned partial skip")
        self.assertEqual(
            [item["reason"] for item in records[3]["subtests"]],
            ["owned skipped choice 1", "owned skipped choice 2"],
        )
        self.assertNotIn("subtests", records[4])

    def test_parent_failure_and_teardown_error_are_one_error_record(self):
        class Case(unittest.TestCase):
            def test_owned_failure(self):
                self.fail("owned parent failure")

            def tearDown(self):
                raise RuntimeError("owned teardown error")

        code, data, output = self.report(Case)
        self.assertEqual(code, 1, output)
        self.assertEqual(
            self.counts(data), {"run": 1, "passed": 0, "failed": 0, "errors": 1, "skipped": 0}
        )
        (record,) = data["tests"]
        self.assertEqual(record["status"], "ERROR")
        self.assertEqual([item["status"] for item in record["outcomes"]], ["FAIL", "ERROR"])
        self.assertIn("owned parent failure", record["outcomes"][0]["traceback"])
        self.assertIn("owned teardown error", record["outcomes"][1]["traceback"])

    def test_expected_failure_and_unexpected_success_cannot_qualify(self):
        class Expected(unittest.TestCase):
            @unittest.expectedFailure
            def test_known_failure(self):
                self.fail("owned expected failure")

        code, data, output = self.report(Expected)
        self.assertEqual(code, 1, output)
        self.assertEqual(
            self.counts(data), {"run": 1, "passed": 0, "failed": 1, "errors": 0, "skipped": 0}
        )
        (record,) = data["tests"]
        self.assertEqual(record["status"], "XFAIL")
        self.assertIn("owned expected failure", record["outcomes"][0]["traceback"])

        class Unexpected(unittest.TestCase):
            @unittest.expectedFailure
            def test_unexpected_success(self):
                pass

        code, data, output = self.report(Unexpected)
        self.assertEqual(code, 1, output)
        self.assertEqual(
            self.counts(data), {"run": 1, "passed": 0, "failed": 1, "errors": 0, "skipped": 0}
        )
        (record,) = data["tests"]
        self.assertEqual(record["status"], "FAIL")
        self.assertTrue(record["outcomes"][0]["unexpected_success"])

    def test_fixture_errors_and_skips_remain_visible_without_parent_tests(self):
        for skipped in (False, True):
            with self.subTest(skipped=skipped):

                class Case(unittest.TestCase):
                    @classmethod
                    def setUpClass(cls):
                        if skipped:
                            raise unittest.SkipTest("owned fixture skip")
                        raise RuntimeError("owned fixture error")

                    def test_unreachable(self):
                        raise AssertionError("fixture did not stop execution")

                code, data, output = self.report(Case)
                self.assertEqual(code, 1, output)
                self.assertEqual(data["unittest_tests_run"], 0)
                self.assertEqual(
                    self.counts(data),
                    {"run": 1, "passed": 0, "failed": 0, "errors": 1, "skipped": 0},
                )
                (record,) = data["tests"]
                self.assertEqual(record["status"], "ERROR")
                self.assertTrue(record["fixture"])
                if skipped:
                    self.assertEqual(record["outcomes"][0]["reason"], "owned fixture skip")
                    self.assertEqual(data["unittest_outcomes"]["skipped"], 1)
                else:
                    self.assertIn("owned fixture error", record["outcomes"][0]["traceback"])
                    self.assertEqual(data["unittest_outcomes"]["errors"], 1)


class ParallelReports(unittest.TestCase):
    def test_parallel_keeps_module_fixtures_and_discovery_order(self):
        names = ["test_platform_description", "test_release_v2"]
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        ids = [test.id() for test in run_tests._tests(suite)]
        rows, run, ok, outcomes = run_tests._parallel(suite, 2, True, None)
        self.assertTrue(ok, outcomes)
        self.assertEqual([r["test"] for r in rows], ids)
        self.assertEqual(run, len(ids))
        self.assertEqual(outcomes["errors"], 0)

    def test_missing_worker_result_is_not_a_pass(self):
        suite = unittest.defaultTestLoader.loadTestsFromNames(
            ["test_platform_description", "test_release_v2"]
        )
        with mock.patch.object(run_tests, "ProcessPoolExecutor") as pool, mock.patch.object(
            sys, "stderr", io.StringIO()
        ):
            pool.return_value.__enter__.return_value.submit.return_value.result.return_value = (
                [],
                0,
                True,
                {},
            )
            _, _, passed, _ = run_tests._parallel(suite, 2, True, None)
        self.assertFalse(passed)
