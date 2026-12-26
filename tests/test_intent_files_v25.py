"""File/inline equivalence, fresh review, bounded reads and clean CLI streams."""

import contextlib
import io
import json
import os
import unittest
import subprocess
import sys
from unittest import mock

from archivist import cli, intent_files, resources
from archivist.util import canonical, Problem
from approval_helpers import approved_call
from test_core import Fixture, ROOT


class IntentFilesTests(Fixture):
    def make_intent(self, action, args):
        return self.app.describe_operation(action, args)["command"]["decoded_intent"]

    def test_file_invokes_same_typed_operation_and_needs_fresh_current_review(self):
        self.file("manual.txt", b"preserved")
        scan = self.scan()
        plan = approved_call(
            self.app, "plan", {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
        )
        bundle = self.base / "staged"
        value = self.make_intent("build", {"plan_id": plan["id"], "output": str(bundle)})
        target = self.base / "build.intent.json"
        result = approved_call(self.app, "export_intent", {"intent": value, "output": str(target)})
        self.assertFalse(result["execution_approved"])
        self.assertEqual(intent_files.read(target), value)
        self.assertEqual(target.read_bytes(), canonical(value) + b"\n")
        self.assertFalse(bundle.exists())
        # Actual subprocess invocation, with an explicit new CLI review.
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--json",
                "--yes",
                "--quiet",
                "invoke",
                "--intent-file",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((bundle / "ARCHIVE.json").is_file(), proc.stdout)
        self.assertIsInstance(json.loads(proc.stdout), dict)
        original = target.read_bytes()
        with self.assertRaises(Problem):
            approved_call(self.app, "export_intent", {"intent": value, "output": str(target)})
        self.assertEqual(original, target.read_bytes())

    def test_large_package_selection_round_trips_in_a_file_without_approval(self):
        packages = ["group-%012d" % i for i in range(13000)]
        args = {"plan_id": "plan-test", "output": str(self.base / "archive"), "packages": packages}
        target = self.base / "all.intent.json"
        with mock.patch.object(resources, "_last", resources.Window(1024**3)):
            command = self.app.describe_operation("build", args)["command"]
            intent = command["decoded_intent"]
            self.assertTrue(command["file_exportable"])
            self.assertFalse(command["copyable"])
            for alternative in command["alternatives"].values():
                self.assertFalse(alternative["copyable"])
                self.assertIsNone(alternative["argv"])
                self.assertFalse(alternative["text"])
                self.assertIn("file", alternative["reason"])
            self.assertGreater(len(canonical(intent)), 192 * 1024)
            receipt = approved_call(
                self.app, "export_intent", {"intent": intent, "output": str(target)}
            )
            self.assertFalse(receipt["execution_approved"])
            self.assertEqual(intent_files.read(target)["arguments"]["packages"], packages)
        with mock.patch.object(resources, "window", return_value=resources.Window(64 * 1024)):
            with self.assertRaises(Problem):
                intent_files.read(target)
        self.assertEqual(intent_files.read(target), intent)
        self.assertFalse((self.base / "archive").exists())

    def test_rejects_invalid_file_before_opening_workspace(self):
        path = self.base / "invalid.json"
        destination = self.base / "absent"
        for data in (
            b'{"format":"bad","format":"other"}',
            b"\xff",
            b"x" * (192 * 1024 + 1),
        ):
            path.write_bytes(data)
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "archivist.py"),
                    "--workspace",
                    str(destination),
                    "--yes",
                    "invoke",
                    "--intent-file",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(destination.exists())
        path.write_bytes(canonical(self.make_intent("status", {})))
        self.assertEqual(intent_files.read(path)["action"], "status")

    def test_unregistered_scan_input_is_protected_from_intent_export(self):
        other = self.base / "new-source"
        other.mkdir()
        intent = self.make_intent("scan", {"root": str(other)})
        with self.assertRaises(Problem):
            approved_call(
                self.app, "export_intent", {"intent": intent, "output": str(other / "intent.json")}
            )
        self.assertEqual(list(other.iterdir()), [])

    def test_interactive_json_reviews_and_prompts_do_not_pollute_stdout(self):
        target = self.base / "approved-output"
        out, err = io.StringIO(), io.StringIO()
        # Simulate an interactive operator on stdin with redirected stdout.
        with mock.patch("archivist.cli.sys.stdin.isatty", return_value=True), mock.patch(
            "builtins.input", side_effect=["YES", "YES"]
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            cli.execute(
                [
                    "--workspace",
                    str(self.app.workspace),
                    "--json",
                    "--quiet",
                    "dest",
                    str(target),
                    "--label",
                    "Reviewed",
                ]
            )
        self.assertIsInstance(json.loads(out.getvalue()), dict)
        self.assertIn("Type YES", err.getvalue())

    @unittest.skipUnless(os.name == "posix", "POSIX terminal fixture")
    def test_real_terminal_stdin_redirected_machine_stdout(self):
        import pty

        master, slave = pty.openpty()
        try:
            cmd = [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.app.workspace),
                "--json",
                "--quiet",
                "dest",
                str(self.base / "terminal-approved"),
                "--label",
                "TTY",
            ]
            child = subprocess.Popen(
                cmd, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            os.close(slave)
            slave = None
            os.write(master, b"YES\nYES\n")
            try:
                out, err = child.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise
            self.assertEqual(child.returncode, 0, err.decode())
            self.assertIsInstance(json.loads(out), dict)
            self.assertIn(b"Type YES", err)
        finally:
            if slave is not None:
                os.close(slave)
            os.close(master)
