"""Exercise opt-in stall reports in owned child interpreters, without hanging CI."""

import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run_tests.py"


class TestRunnerDiagnosticsTests(unittest.TestCase):
    def test_stall_interval_must_be_positive_and_finite(self):
        for value in ("0", "-1", "nan", "inf", "-inf", "invalid"):
            with self.subTest(value=value):
                result = subprocess.run(
                    [sys.executable, str(RUNNER), "--stall-seconds=" + value],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn("stall seconds must be positive and finite", result.stderr)

    def test_real_repeated_stalls_identify_cases_preserve_results_and_cancel(self):
        with tempfile.TemporaryDirectory(prefix="archivist-runner-stall-") as temporary:
            root = Path(temporary)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_owned_stall.py").write_text(
                textwrap.dedent(
                    """
                    import sys
                    import time
                    import unittest

                    class Cases(unittest.TestCase):
                        def test_1_slow_pass(self):
                            time.sleep(0.35)

                        def test_2_slow_failure(self):
                            time.sleep(0.35)
                            self.fail("intentional owned failure")

                        def test_3_error(self):
                            raise RuntimeError("intentional owned error")

                        @unittest.skip("intentional owned skip")
                        def test_4_skip(self):
                            pass

                    class GappedSuite(unittest.TestSuite):
                        def run(self, result, debug=False):
                            for case in self:
                                case(result)
                                print("GAP_START " + case.id(), file=sys.stderr, flush=True)
                                time.sleep(0.12)
                                print("GAP_END", file=sys.stderr, flush=True)
                            return result

                    def load_tests(loader, tests, pattern):
                        return GappedSuite(loader.loadTestsFromTestCase(Cases))
                    """
                ),
                encoding="utf-8",
            )
            driver = root / "driver.py"
            driver.write_text(
                textwrap.dedent(
                    """
                    import importlib.util
                    import sys
                    import time
                    from pathlib import Path

                    runner_path, fixture_path, report_path = sys.argv[1:]
                    spec = importlib.util.spec_from_file_location("owned_runner", runner_path)
                    runner = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(runner)
                    runner.ROOT = Path(fixture_path)
                    sys.argv = [runner_path, "--quiet", "--stall-seconds", "0.05",
                                "--json-out", report_path]
                    code = runner.main()
                    print("RUNNER_RETURNED", file=sys.stderr, flush=True)
                    time.sleep(0.12)
                    raise SystemExit(code)
                    """
                ),
                encoding="utf-8",
            )
            report = root / "result.json"
            child = subprocess.run(
                [sys.executable, "-u", str(driver), str(RUNNER), str(root), str(report)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(child.returncode, 1, child.stderr)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(
                {key: data[key] for key in ("run", "passed", "failed", "errors", "skipped")},
                {"run": 4, "passed": 1, "failed": 1, "errors": 1, "skipped": 1},
            )
            self.assertEqual(
                [item["status"] for item in data["tests"]], ["PASS", "FAIL", "ERROR", "SKIP"]
            )
            for method in ("test_1_slow_pass", "test_2_slow_failure"):
                start = child.stderr.index(method)
                stop = child.stderr.index("GAP_START", start)
                active = child.stderr[start:stop]
                self.assertGreaterEqual(active.count("Timeout ("), 2, active)
                self.assertIn("test_owned_stall.py", active)
                self.assertIn("in " + method, active)
            gaps = child.stderr.split("GAP_START ")[1:]
            self.assertEqual(len(gaps), 4)
            for gap in gaps:
                self.assertNotIn("Timeout (", gap.split("GAP_END", 1)[0])
            self.assertNotIn("Timeout (", child.stderr.split("RUNNER_RETURNED", 1)[1])
