"""Observed launch evidence has independent argv/status/privacy and size oracles."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from test_core import ROOT
from archivist import execution_evidence as evidence, native_command_recipes as recipes, recovery
from archivist.progress import Progress
from archivist.util import Problem, canonical


class ExecutionEvidenceTests(unittest.TestCase):
    def test_actual_process_roundtrip_and_nonzero_are_observations_not_verification(self):
        args = ["plain", "a b", "quote'\"", "$(`x`);&|<>%!^", "Δ\\路径\\", "", "--leading"]
        p = Progress()
        with evidence.scope(p, "sample"):
            process = evidence.start(
                [sys.executable, "-c", "import sys,json;print(json.dumps(sys.argv[1:]))"] + args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            stdout, stderr = process.communicate(timeout=10)
            self.assertEqual(json.loads(stdout), args, stderr)
            evidence.run([sys.executable, "-c", "raise SystemExit(7)"], timeout=10)
        trace = p.state()["execution_trace"]
        self.assertTrue(trace["closed"])
        self.assertEqual([x["state"] for x in trace["native_commands"]], ["exit_observed"] * 2)
        self.assertEqual([x["returncode"] for x in trace["native_commands"]], [0, 7])
        self.assertNotIn("verified", json.dumps(trace).lower())
        self.assertFalse(trace["native_commands"][0]["copyable"])

    def test_launch_failure_is_distinct_from_started_or_completed(self):
        p = Progress()
        with tempfile.TemporaryDirectory(prefix="archivist-launch-") as td:
            with self.assertRaises(OSError):
                with evidence.scope(p, "sample"):
                    evidence.start([str(Path(td) / "missing-executable")])
        trace = p.state()["execution_trace"]
        self.assertEqual(trace["native_commands"][0]["state"], "launch_failed")
        self.assertIsNone(trace["native_commands"][0]["returncode"])
        self.assertEqual(trace["stages"][-1]["state"], "failed")

    def test_trace_does_not_retain_environment_input_or_captured_output(self):
        secret = "private-contents-must-stay-out-of-evidence"
        p = Progress()
        with evidence.scope(p, "sample"):
            result = evidence.run(
                [sys.executable, "-c", "import sys;print(sys.stdin.read())"],
                input=secret,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.stdout.strip(), secret)
            evidence.bind_intent("sample", {"approval": secret, "path": "chosen", "enabled": False})
        trace = p.state()["execution_trace"]
        self.assertNotIn(secret, json.dumps(trace))
        self.assertEqual(
            trace["native_commands"][0]["routing"],
            {"stdin": "pipe", "stdout": "pipe", "stderr": "pipe"},
        )
        self.assertIsNotNone(trace["intent_digest"])

    def test_child_poll_failure_cannot_replace_original_worker_failure(self):
        process = mock.Mock()
        process.poll.side_effect = OSError("poll failed")
        p = Progress()
        with mock.patch.object(evidence.subprocess, "Popen", return_value=process):
            with self.assertRaisesRegex(Problem, "primary failure"):
                with evidence.scope(p, "build"):
                    evidence.start(["owned child"])
                    raise Problem("PRIMARY", "primary failure")
        self.assertEqual(
            p.state()["execution_trace"]["native_commands"][0]["state"], "completion_unobserved"
        )

    def test_trace_limits_are_explicit_and_do_not_silently_claim_complete_argv(self):
        trace = evidence.Trace("build")
        for _ in range(evidence.MAX_COMMANDS + 10):
            trace.requested(["tool", "x" * 100000], {"cwd": "p" * 100000})
        for _ in range(100):
            trace.stage("recorded_boundary")
        record = trace.snapshot()
        self.assertEqual(record["commands_omitted"], 10)
        self.assertGreater(record["stages_omitted"], 0)
        self.assertTrue(all(not row["arguments_complete"] for row in record["native_commands"]))
        self.assertLess(len(canonical(record)), 160 * 1024)

    def test_missing_trace_and_interrupted_job_cannot_imply_skipped_or_successful_steps(self):
        row = {
            "action": "tape_write",
            "state": "INTERRUPTED",
            "intent_digest": "bound-intent",
            "progress": {},
            "result": None,
        }
        result = evidence.outcome(row)
        self.assertTrue(result["unobserved_procedure_steps"])
        self.assertTrue(result["completion"]["uncertain"])
        self.assertFalse(result["completion"]["result_evidence_available"])
        self.assertEqual(result["steps"], [])
        self.assertEqual(result["intent_digest"], "bound-intent")

    def test_planned_recipes_preserve_literal_device_and_source_values(self):
        path = "chosen name;$(not-a-command)"
        self.assertEqual(
            recipes.device_observation("/tool", "smartctl", path, False),
            ["/tool", "--json", "--info", "--health", "--", path],
        )
        self.assertEqual(
            recipes.device_observation("/sg_logs", "sg_logs", path, True),
            ["/sg_logs", "--readonly", "--page=0x14", "--maxlen=65532", "--", path],
        )
        self.assertEqual(
            recipes.snapshot_create("/btrfs", path, "target"),
            ["/btrfs", "subvolume", "snapshot", "-r", "--", path, "target"],
        )
        self.assertEqual(recipes.zstd_decode("/zstd"), recovery.decoder_arguments("/zstd"))
        rows = recipes.planned("tape_write", {"device": path})
        self.assertTrue(all(row["argv"] is None for row in rows))
        self.assertTrue(all(not row["copyable"] for row in recipes.planned("build", {})))

    def test_recording_failure_preserves_primary_failure_and_is_visible_in_outcome(self):
        p = Progress()
        with mock.patch.object(evidence.Trace, "bind", side_effect=ValueError("observer failure")):
            with self.assertRaisesRegex(Problem, "primary archive failure"):
                with evidence.scope(p, "build"):
                    evidence.bind_intent("build", {"plan": "selected"})
                    raise Problem("PRIMARY", "primary archive failure")
        outcome = evidence.outcome({"progress": p.state(), "state": "FAILED"})
        self.assertEqual(outcome["recording_errors"], 1)
        self.assertTrue(outcome["trace_available"])
        self.assertTrue(outcome["trace_closed"])
        self.assertEqual(outcome["steps"][-1]["state"], "failed")

    def test_malformed_or_oversized_retained_trace_stays_unobserved(self):
        trace = evidence.Trace("build").snapshot()
        for progress in (
            "old incompatible progress",
            {"execution_trace": {"format": "ArchivistExecutionTrace/1"}},
            {"execution_trace": dict(trace, stages="invalid")},
            {"execution_trace": dict(trace, commands_omitted=-1)},
            {"execution_trace": dict(trace, recording_errors=True)},
            {"execution_trace": dict(trace, evidence_basis="x" * (192 * 1024))},
        ):
            with self.subTest(progress_type=type(progress).__name__):
                result = evidence.outcome({"progress": progress, "state": "INTERRUPTED"})
                self.assertFalse(result["trace_available"])
                self.assertIsNone(result["trace_closed"])
                self.assertEqual(result["steps"], [])
                self.assertTrue(result["completion"]["uncertain"])

    def test_standalone_decoder_stays_free_of_application_imports(self):
        source = (ROOT / "source/recovery.py").read_text()
        self.assertNotIn("from .", source)
        self.assertNotIn("import archivist", source)
