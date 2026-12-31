"""Exercise opt-in stall reports in owned child interpreters, without hanging CI."""

from collections import Counter
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from scripts import run_tests


ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run_tests.py"
EVIDENCE_BYTES = 4096


def bounded_evidence(value, total=None):
    raw = value.encode("utf-8", "replace") if isinstance(value, str) else value or b""
    total = len(raw) if total is None else total
    if total > EVIDENCE_BYTES:
        half = EVIDENCE_BYTES // 2
        omitted = total - min(len(raw), EVIDENCE_BYTES)
        marker = ("\n... %d bytes omitted ...\n" % omitted).encode("ascii")
        raw = raw[:half] + marker + raw[-half:]
    return "%d bytes\n%s" % (total, raw.decode("utf-8", "replace"))


def file_evidence(path):
    if path is None:
        return "[not requested]"
    try:
        with path.open("rb") as stream:
            total = stream.seek(0, os.SEEK_END)
            stream.seek(0)
            raw = stream.read(EVIDENCE_BYTES)
            if total > EVIDENCE_BYTES:
                half = EVIDENCE_BYTES // 2
                stream.seek(-half, os.SEEK_END)
                raw = raw[:half] + stream.read(half)
        return bounded_evidence(raw, total)
    except FileNotFoundError:
        return "[not created]"
    except OSError as error:
        return "[unavailable: %s, errno=%s]" % (type(error).__name__, error.errno)


def run_diagnostic_child(command, *, report=None, stages=None, timeout=15):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        # subprocess.run kills and waits for the owned child before raising.
        # Snapshot bounded evidence now, before TemporaryDirectory removes it.
        evidence = [
            "Owned diagnostics child exceeded %ss; child killed and reaped." % timeout,
            "Captured stdout:\n" + bounded_evidence(error.stdout),
            "Captured stderr:\n" + bounded_evidence(error.stderr),
            "Child stages:\n" + file_evidence(stages),
            "Partial JSON report:\n" + file_evidence(report),
        ]
        raise AssertionError("\n\n".join(evidence)) from error


class ModuleScheduleTests(unittest.TestCase):
    def test_timed_modules_finish_before_concurrent_batches(self):
        sizes = Counter(
            test_jobs=2, bulk=16, short=3, medium=4, test_gui_v2=1, test_retention_application=5
        )
        first, second = run_tests._module_rounds(sizes, 2)
        self.assertEqual(first, [["test_gui_v2", "test_jobs", "test_retention_application"]])
        self.assertEqual(second, [["bulk"], ["medium", "short"]])
        self.assertCountEqual([m for group in first + second for m in group], sizes.keys())

    def test_subsets_do_not_start_empty_workers(self):
        timed = Counter(test_collection_restore=1, test_jobs=4)
        self.assertEqual(list(run_tests._module_rounds(timed, 6)), [[list(timed)]])
        ordinary = Counter(one=3, two=1)
        self.assertEqual(list(run_tests._module_rounds(ordinary, 6)), [[["one"], ["two"]]])


class TimeoutEvidenceTests(unittest.TestCase):
    def test_timeout_retains_bounded_output_and_partial_files_after_cleanup(self):
        command = [sys.executable, "owned-fixture.py"]
        with tempfile.TemporaryDirectory(prefix="archivist-timeout-evidence-") as temporary:
            root = Path(temporary)
            report = root / "partial.json"
            stages = root / "stages.log"
            report.write_bytes(b'{"partial": "' + b"r" * 20000 + b"REPORT_TAIL")
            stages.write_bytes(b"IMPORT_START\n" + b"s" * 20000 + b"REPORT_WRITE_START\n")
            error = subprocess.TimeoutExpired(
                command,
                15,
                output=b"STDOUT_HEAD\n" + b"o" * 20000 + b"STDOUT_TAIL\xff",
                stderr=b"STDERR_HEAD\n" + b"e" * 20000 + b"STDERR_TAIL",
            )
            with mock.patch.object(subprocess, "run", side_effect=error) as run:
                with self.assertRaises(AssertionError) as raised:
                    run_diagnostic_child(command, report=report, stages=stages)
            run.assert_called_once_with(command, capture_output=True, text=True, timeout=15)
            message = str(raised.exception)
            self.assertIs(raised.exception.__cause__, error)
        self.assertFalse(root.exists())
        for marker in (
            "STDOUT_HEAD",
            "STDOUT_TAIL",
            "STDERR_HEAD",
            "STDERR_TAIL",
            "IMPORT_START",
            "REPORT_WRITE_START",
            '{"partial": "',
            "REPORT_TAIL",
        ):
            self.assertIn(marker, message)
        self.assertEqual(message.count("bytes omitted"), 4)
        self.assertLess(len(message), 4 * EVIDENCE_BYTES + 2048)
        missing_error = subprocess.TimeoutExpired(command, 15, stderr="IMPORT_STARTED")
        with mock.patch.object(subprocess, "run", side_effect=missing_error):
            with self.assertRaises(AssertionError) as missing:
                run_diagnostic_child(command, report=report, stages=stages)
        self.assertIs(missing.exception.__cause__, missing_error)
        self.assertEqual(str(missing.exception).count("[not created]"), 2)
        self.assertIn("IMPORT_STARTED", str(missing.exception))

    def test_real_timed_out_child_is_reaped_and_evidence_survives_cleanup(self):
        with tempfile.TemporaryDirectory(prefix="archivist-timeout-child-") as temporary:
            root = Path(temporary)
            ready, report, stages = (root / name for name in ("ready", "report.json", "stages.log"))
            code = textwrap.dedent(
                """
                import sys
                import time
                from pathlib import Path
                ready, report, stages = map(Path, sys.argv[1:])
                print("OWNED_STDOUT", flush=True)
                print("OWNED_STDERR", file=sys.stderr, flush=True)
                report.write_text('{"partial": "owned child"')
                stages.write_text("REPORT_WRITE_START\\n")
                ready.write_text("ready")
                time.sleep(60)  # Parent deliberately times out and kills this owned child.
                """
            )
            command = [sys.executable, "-u", "-c", code, str(ready), str(report), str(stages)]
            original_popen = subprocess.Popen
            children = []

            def launch_ready(*args, **kwargs):
                child = original_popen(*args, **kwargs)
                children.append(child)
                try:
                    deadline = time.monotonic() + 5
                    while not ready.exists():
                        self.assertIsNone(
                            child.poll(), "Owned child exited before its ready marker"
                        )
                        self.assertLess(
                            time.monotonic(), deadline, "Owned child did not become ready"
                        )
                        time.sleep(0.01)
                    return child
                except BaseException:
                    child.kill()
                    child.communicate(timeout=5)
                    raise

            with mock.patch.object(subprocess, "Popen", side_effect=launch_ready):
                with self.assertRaises(AssertionError) as raised:
                    run_diagnostic_child(command, report=report, stages=stages, timeout=0.02)
            message = str(raised.exception)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)
            if os.name == "posix":
                with self.assertRaises(ChildProcessError):
                    os.waitpid(children[0].pid, os.WNOHANG)
        self.assertFalse(root.exists())
        for marker in ("OWNED_STDOUT", "OWNED_STDERR", "REPORT_WRITE_START", "owned child"):
            self.assertIn(marker, message)


class TestRunnerDiagnosticsTests(unittest.TestCase):
    def test_watchdog_monitors_reporting_and_remaining_case_work_without_restarting(self):
        for stall_seconds in (None, 0.05):
            with self.subTest(stall_seconds=stall_seconds):
                owners = []
                workers = []
                observed = []
                formatted = []
                stream = io.StringIO()

                original_thread = threading.Thread

                def worker_thread(*args, **kwargs):
                    worker = original_thread(*args, **kwargs)
                    workers.append(worker)
                    return worker

                def result_class(*args, **kwargs):
                    result = run_tests.Result(*args, stall_seconds=stall_seconds, **kwargs)
                    owners.append(result)
                    return result

                def remaining_work(stage):
                    watchdog = owners[0]._stall_watchdog
                    self.assertEqual(watchdog is not None, stall_seconds is not None, stage)
                    if watchdog is not None:
                        self.assertTrue(watchdog[1].is_alive(), stage)
                    observed.append(stage)

                class Cases(unittest.TestCase):
                    def test_1_subtest_failure(self):
                        self.addCleanup(remaining_work, "cleanup")
                        with self.subTest(kind="failure"):
                            self.fail("owned subtest failure")
                        remaining_work("subtest continuation")

                    def test_2_error(self):
                        self.addCleanup(remaining_work, "cleanup")
                        raise RuntimeError("owned case error")

                    def test_3_next_case(self):
                        remaining_work("next case")

                    def tearDown(self):
                        remaining_work("teardown")

                original = unittest.TextTestResult._exc_info_to_string

                def format_error(result, error, test):
                    remaining_work("formatting")
                    formatted.append(test.id())
                    return original(result, error, test)

                runner = unittest.TextTestRunner(stream=stream, resultclass=result_class)
                with mock.patch.object(
                    run_tests.threading, "Thread", side_effect=worker_thread
                ), mock.patch.object(run_tests.faulthandler, "dump_traceback"), mock.patch.object(
                    run_tests.faulthandler,
                    "dump_traceback_later",
                    side_effect=AssertionError("Unsafe native timer used"),
                ), mock.patch.object(
                    unittest.TextTestResult, "_exc_info_to_string", new=format_error
                ):
                    result = runner.run(unittest.defaultTestLoader.loadTestsFromTestCase(Cases))
                self.assertEqual(
                    [item["status"] for item in result.records], ["FAIL", "ERROR", "PASS"]
                )
                self.assertEqual(result.testsRun, 3)
                self.assertIn("owned subtest failure", stream.getvalue())
                self.assertIn("owned case error", stream.getvalue())
                self.assertGreaterEqual(len(formatted), 2)
                self.assertEqual(observed.count("teardown"), 3)
                self.assertEqual(observed.count("cleanup"), 2)
                self.assertIn("subtest continuation", observed)
                self.assertIn("next case", observed)
                self.assertIsNone(result._stall_watchdog)
                self.assertEqual(len(workers), 0 if stall_seconds is None else 3)
                self.assertTrue(all(not worker.is_alive() for worker in workers))

    def test_diagnostic_lifecycle_preserves_errors_and_joins_owned_workers(self):
        for ending in ("formatter", "case", "run"):
            with self.subTest(ending=ending):
                result = unittest.TextTestRunner(
                    stream=io.StringIO(),
                    resultclass=lambda *args, **kwargs: run_tests.Result(
                        *args, stall_seconds=0.05, **kwargs
                    ),
                )._makeResult()
                case = unittest.FunctionTestCase(lambda: None)
                error = RuntimeError("owned formatter error")

                def fail_format(*args):
                    self.assertIs(result._stall_watchdog[1], worker)
                    if ending == "formatter":
                        result.stopTest(case)
                    raise error

                with mock.patch.object(run_tests.faulthandler, "dump_traceback"):
                    result.startTest(case)
                    worker = result._stall_watchdog[1]
                    with mock.patch.object(
                        unittest.TextTestResult, "_exc_info_to_string", new=fail_format
                    ):
                        with self.assertRaises(RuntimeError) as raised:
                            result._exc_info_to_string((RuntimeError, error, None), case)
                    self.assertIs(raised.exception, error)
                    if ending != "formatter":
                        self.assertIs(result._stall_watchdog[1], worker)
                        self.assertTrue(worker.is_alive())
                        if ending == "run":
                            result.stopTestRun()
                        result.stopTest(case)
                    result.stopTestRun()
                    self.assertIsNone(result._stall_watchdog)
                    self.assertFalse(worker.is_alive())

        startup_error = RuntimeError("owned watchdog startup failure")
        with mock.patch.object(threading.Thread, "start", side_effect=startup_error):
            with self.assertRaises(RuntimeError) as raised:
                result.startTest(case)
        self.assertIs(raised.exception, startup_error)
        self.assertIsNone(result._stall_watchdog)
        result.stopTestRun()

    def test_diagnostic_thread_failure_fails_owning_case_and_json_report(self):
        for original_failure in (False, True):
            with self.subTest(original_failure=original_failure):
                sampled = threading.Event()
                workers = []
                stream = io.StringIO()

                class Case(unittest.TestCase):
                    def test_owned_case(self):
                        self.assertTrue(sampled.wait(5), "Diagnostic worker did not run")
                        if original_failure:
                            self.fail("original owned case failure")

                def broken_dump(*, file, all_threads):
                    workers.append(threading.current_thread())
                    self.assertTrue(all_threads)
                    sampled.set()
                    raise RuntimeError("owned diagnostic emission failure")

                with tempfile.TemporaryDirectory(prefix="archivist-watchdog-report-") as temporary:
                    report = Path(temporary) / "result.json"
                    arguments = [
                        str(RUNNER),
                        "--quiet",
                        "--stall-seconds",
                        "0.01",
                        "--json-out",
                        str(report),
                    ]
                    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Case)
                    with mock.patch.object(
                        unittest.defaultTestLoader, "discover", return_value=suite
                    ), mock.patch.object(sys, "argv", arguments), mock.patch.object(
                        sys, "stderr", stream
                    ), mock.patch.object(
                        run_tests.faulthandler, "dump_traceback", side_effect=broken_dump
                    ), mock.patch.object(
                        run_tests.faulthandler,
                        "dump_traceback_later",
                        side_effect=AssertionError("Unsafe native timer used"),
                    ) as native_timer:
                        code = run_tests.main()
                    data = json.loads(report.read_text(encoding="utf-8"))
                self.assertEqual(code, 1)
                self.assertEqual(
                    {key: data[key] for key in ("run", "passed", "failed", "errors", "skipped")},
                    {"run": 1, "passed": 0, "failed": 0, "errors": 1, "skipped": 0},
                )
                self.assertEqual(data["unittest_outcomes"]["errors"], 1)
                self.assertEqual(data["unittest_outcomes"]["failures"], int(original_failure))
                (record,) = data["tests"]
                self.assertEqual(record["status"], "ERROR")
                self.assertIn(
                    "owned diagnostic emission failure", record["outcomes"][-1]["traceback"]
                )
                if original_failure:
                    self.assertIn("original owned case failure", record["outcomes"][0]["traceback"])
                native_timer.assert_not_called()
                self.assertEqual(len(workers), 1)
                self.assertIsNot(workers[0], threading.current_thread())
                self.assertFalse(workers[0].is_alive())

    def test_stall_interval_must_be_positive_and_finite(self):
        invalid = dict.fromkeys(
            ("0", "-1", "nan", "inf", "-inf", "invalid"),
            "stall seconds must be positive and finite",
        )
        self.assertEqual(
            run_tests.positive_seconds(str(threading.TIMEOUT_MAX)), threading.TIMEOUT_MAX
        )
        invalid[str(threading.TIMEOUT_MAX + 1)] = "stall seconds exceed this platform's maximum"
        for value, diagnostic in invalid.items():
            with self.subTest(value=value):
                result = subprocess.run(
                    [sys.executable, str(RUNNER), "--stall-seconds=" + value, "--help"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(diagnostic, result.stderr)

    def test_real_repeated_stalls_identify_cases_preserve_results_and_cancel(self):
        for sample_delay in (0, 0.4):
            with self.subTest(sample_delay=sample_delay):
                self._assert_real_repeated_stalls(sample_delay)

    def _assert_real_repeated_stalls(self, sample_delay):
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
                    from __main__ import wait_for_samples

                    class Cases(unittest.TestCase):
                        def test_1_slow_pass(self):
                            wait_for_samples(self.id())

                        def test_2_slow_failure(self):
                            wait_for_samples(self.id())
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
                    import atexit
                    import importlib.util
                    import sys
                    import threading
                    import time
                    from pathlib import Path

                    runner_path, fixture_path, report_path, stages_path, sample_delay = sys.argv[1:]
                    sample_delay = float(sample_delay)
                    samples = threading.Condition()
                    completed_samples = 0

                    def wait_for_samples(label):
                        with samples:
                            baseline = completed_samples
                            ready = samples.wait_for(
                                lambda: completed_samples - baseline >= 2, timeout=5)
                            count = completed_samples - baseline
                        if not ready:
                            raise AssertionError(
                                "Timed out waiting for two completed real stack dumps: " + label)
                        sys.stderr.write("COMPLETED_REAL_DUMPS " + label + " " + str(count) + "\\n")
                        sys.stderr.flush()

                    def stage(name):
                        with open(stages_path, "a", encoding="utf-8") as output:
                            output.write("%.6f %s\\n" % (time.monotonic(), name))
                        print("CHILD_STAGE " + name, file=sys.stderr, flush=True)

                    def observed(name, operation):
                        def invoke(*args, **kwargs):
                            stage(name + "-start")
                            value = operation(*args, **kwargs)
                            stage(name + "-complete")
                            return value
                        return invoke

                    stage("driver-start")
                    atexit.register(stage, "shutdown-hook")
                    stage("runner-import-start")
                    spec = importlib.util.spec_from_file_location("owned_runner", runner_path)
                    runner = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(runner)
                    stage("runner-import-complete")
                    original_dump = runner.faulthandler.dump_traceback

                    def completed_dump(*args, **kwargs):
                        global completed_samples
                        # Model scheduling/output delay after the Timeout header.
                        if sample_delay:
                            time.sleep(sample_delay)
                        original_dump(*args, **kwargs)
                        # A header is not a completed sample. Acknowledge only
                        # after the actual synchronous stack traversal returns.
                        with samples:
                            completed_samples += 1
                            samples.notify_all()

                    runner.faulthandler.dump_traceback = completed_dump
                    runner.ROOT = Path(fixture_path)
                    runner.unittest.defaultTestLoader.discover = observed(
                        "suite-discovery", runner.unittest.defaultTestLoader.discover)
                    runner.unittest.TextTestRunner.run = observed(
                        "suite-run", runner.unittest.TextTestRunner.run)
                    runner.platform_description = observed(
                        "report-platform", runner.platform_description)
                    runner.json.dumps = observed("report-serialize", runner.json.dumps)
                    original_write = Path.write_text

                    def write_report(path, *args, **kwargs):
                        if path == Path(report_path):
                            return observed("report-write", original_write)(path, *args, **kwargs)
                        return original_write(path, *args, **kwargs)

                    Path.write_text = write_report
                    sys.argv = [runner_path, "--quiet", "--stall-seconds", "0.05",
                                "--json-out", report_path]
                    stage("runner-call-start")
                    code = runner.main()
                    stage("runner-returned")
                    print("RUNNER_RETURNED", file=sys.stderr, flush=True)
                    time.sleep(0.12)
                    stage("shutdown-start")
                    raise SystemExit(code)
                    """
                ),
                encoding="utf-8",
            )
            report = root / "result.json"
            stages = root / "stages.log"
            child = run_diagnostic_child(
                [
                    sys.executable,
                    "-u",
                    str(driver),
                    str(RUNNER),
                    str(root),
                    str(report),
                    str(stages),
                    str(sample_delay),
                ],
                report=report,
                stages=stages,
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
            self.assertEqual(
                data["unittest_outcomes"],
                {
                    "failures": 1,
                    "errors": 1,
                    "skipped": 1,
                    "expected_failures": 0,
                    "unexpected_successes": 0,
                },
            )
            for index, message in (
                (1, "intentional owned failure"),
                (2, "intentional owned error"),
            ):
                self.assertIn(message, data["tests"][index]["outcomes"][0]["traceback"])
            for method in ("test_1_slow_pass", "test_2_slow_failure"):
                start = child.stderr.index(method)
                stop = child.stderr.index("GAP_START", start)
                active = child.stderr[start:stop]
                self.assertGreaterEqual(active.count("Timeout ("), 2, active)
                self.assertIn("test_owned_stall.py", active)
                self.assertGreaterEqual(active.count("in " + method), 2, active)
                completion = "COMPLETED_REAL_DUMPS test_owned_stall.Cases." + method + " "
                acknowledgments = [
                    line for line in active.splitlines() if line.startswith(completion)
                ]
                self.assertEqual(len(acknowledgments), 1, active)
                self.assertGreaterEqual(int(acknowledgments[0][len(completion) :]), 2)
            gaps = child.stderr.split("GAP_START ")[1:]
            self.assertEqual(len(gaps), 4)
            for gap in gaps:
                self.assertNotIn("Timeout (", gap.split("GAP_END", 1)[0])
            self.assertNotIn("Timeout (", child.stderr.split("RUNNER_RETURNED", 1)[1])
            expected_stages = [
                "driver-start",
                "runner-import-start",
                "runner-import-complete",
                "runner-call-start",
                "suite-discovery-start",
                "suite-discovery-complete",
                "suite-run-start",
                "suite-run-complete",
                "report-platform-start",
                "report-platform-complete",
                "report-serialize-start",
                "report-serialize-complete",
                "report-write-start",
                "report-write-complete",
                "runner-returned",
                "shutdown-start",
                "shutdown-hook",
            ]
            self.assertEqual(
                [line.split(" ", 1)[1] for line in stages.read_text().splitlines()],
                expected_stages,
            )
            for stage in expected_stages:
                self.assertIn("CHILD_STAGE " + stage, child.stderr)
