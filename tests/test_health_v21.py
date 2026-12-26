"""Health evidence never becomes a guessed physical-media qualification."""

import hashlib
import json
import unittest
from unittest import mock

import test_core  # noqa: F401 -- Initializes the portable package import path.
from archivist import health
from archivist.progress import Progress
from archivist.tooling import ToolResult
from archivist.util import Problem


def result(stdout="", status=0, stderr=""):
    return ToolResult(
        ("fixture",),
        status,
        stdout,
        stderr,
        hashlib.sha256(stdout.encode()).hexdigest(),
        hashlib.sha256(stderr.encode()).hexdigest(),
        0,
    )


class HealthTests(unittest.TestCase):
    def test_missing_tool_is_unavailable_and_no_device_is_opened(self):
        with mock.patch.object(health.shutil, "which", return_value=None), mock.patch.object(
            health, "run_tool"
        ) as run:
            value = health.inspect("/dev/example")
        self.assertEqual(value["status"], "UNAVAILABLE")
        self.assertIsNone(value["health_passed"])
        run.assert_not_called()

    def test_older_smartctl_is_refused_before_implicit_tapealert_clear(self):
        with mock.patch.object(health.shutil, "which", return_value="smartctl"), mock.patch.object(
            health, "run_tool", return_value=result("smartctl 7.2")
        ) as run:
            value = health.inspect("/dev/nst0")
        self.assertEqual(value["status"], "UNSUPPORTED")
        self.assertEqual(run.call_count, 1)
        self.assertFalse(value["tape_alert_read"])

    def test_warning_bitmask_keeps_valid_json_and_raw_evidence(self):
        data = {
            "smartctl": {"exit_status": 8},
            "smart_status": {"passed": False},
            "serial_number": "fixture-only",
        }
        with mock.patch.object(health.shutil, "which", return_value="smartctl"), mock.patch.object(
            health, "run_tool", side_effect=[result("smartctl 7.4"), result(json.dumps(data), 8)]
        ) as run:
            value = health.inspect("/dev/example")
        self.assertEqual(value["status"], "WARNING")
        self.assertEqual(value["status_bits"], [3])
        self.assertFalse(value["health_passed"])
        self.assertEqual(value["identity"]["serial_number"], "fixture-only")
        self.assertEqual(
            run.call_args[0][0], ["smartctl", "--json", "--info", "--health", "--", "/dev/example"]
        )

    def test_tape_query_avoids_tapealert_and_health_flags(self):
        with mock.patch.object(health.shutil, "which", return_value="smartctl"), mock.patch.object(
            health,
            "run_tool",
            side_effect=[result("smartctl 7.5"), result('{"smartctl":{"exit_status":0}}')],
        ) as run:
            value = health.inspect("/dev/nst0", tape=True)
        argv = run.call_args[0][0]
        self.assertIn("--log=tapedevstat", argv)
        self.assertNotIn("--health", argv)
        self.assertNotIn("--log=tapealert", argv)
        self.assertEqual(value["status"], "OBSERVED")
        self.assertIsNone(value["health_passed"])

    def test_sg_logs_queries_one_nonclearing_page_readonly(self):
        with mock.patch.object(health.shutil, "which", return_value="sg_logs"), mock.patch.object(
            health,
            "run_tool",
            side_effect=[result("sg_logs version1.48"), result("device statistics fixture")],
        ) as run:
            value = health.inspect("/dev/sg3", tool="sg_logs", tape=True)
        self.assertEqual(
            run.call_args[0][0],
            ["sg_logs", "--readonly", "--page=0x14", "--maxlen=65532", "--", "/dev/sg3"],
        )
        self.assertIsNone(value["health_passed"])

    def test_malformed_or_contradictory_evidence_fails(self):
        for payload, code in (
            ("not JSON", 0),
            ('{"smartctl":{"exit_status":0}}', 8),
            ('{"smart_status":{"passed":"yes"}}', 0),
        ):
            with self.subTest(payload=payload), mock.patch.object(
                health.shutil, "which", return_value="smartctl"
            ), mock.patch.object(
                health, "run_tool", side_effect=[result("smartctl 7.4"), result(payload, code)]
            ):
                value = health.inspect("/dev/example")
                self.assertEqual(value["status"], "ERROR")
                self.assertIn("evidence", value)

    def test_command_error_bits_cannot_become_healthy(self):
        with mock.patch.object(health.shutil, "which", return_value="smartctl"), mock.patch.object(
            health,
            "run_tool",
            side_effect=[result("smartctl 7.4"), result('{"smart_status":{"passed":true}}', 2)],
        ):
            value = health.inspect("/dev/example")
        self.assertEqual(value["status"], "ERROR")

    def test_observation_stop_is_never_downgraded_to_a_tool_error(self):
        for code in ("CANCELLED", "PAUSED"):
            for probe in (True, False):
                outcomes = [] if probe else [result("smartctl 7.3")]
                outcomes.append(Problem(code, "fixture stop"))
                with self.subTest(code=code, probe=probe), mock.patch.object(
                    health.shutil, "which", return_value="smartctl"
                ), mock.patch.object(health, "run_tool", side_effect=outcomes):
                    with self.assertRaises(Problem) as caught:
                        health.inspect("/dev/example")
                    self.assertEqual(caught.exception.code, code)

    def test_stopped_probe_cannot_report_an_absent_tool(self):
        progress = Progress()
        progress.paused.set()
        with mock.patch.object(health.shutil, "which", return_value=None), self.assertRaises(
            Problem
        ) as caught:
            health.inspect("/dev/example", progress=progress)
        self.assertEqual(caught.exception.code, "PAUSED")

    def test_boolean_timeout_is_not_a_duration(self):
        with mock.patch.object(health.shutil, "which", return_value=None), self.assertRaises(
            Problem
        ) as caught:
            health.inspect("/dev/example", timeout=True)
        self.assertEqual(caught.exception.code, "HEALTH_TIMEOUT")

    def test_option_injection_is_rejected(self):
        for device in ("--all", "/dev/sda\n--test=long", ""):
            with self.subTest(device=device), self.assertRaises(Problem):
                health.inspect(device)
