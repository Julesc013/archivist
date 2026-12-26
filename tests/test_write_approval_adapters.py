"""Operator approval precedes the first workspace or media write."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from test_core import ROOT
from archivist import cli
from archivist.application import Application
from archivist.web import make_server


class WorkspaceApprovalAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-approval-adapters-")
        self.base = Path(self.temporary.name).resolve()
        self.workspace = self.base / "control"

    def tearDown(self):
        self.temporary.cleanup()

    def invoke(self, *arguments):
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                *arguments,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_noninteractive_status_refuses_before_creating_workspace(self):
        result = self.invoke("status")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("WORKSPACE_APPROVAL_REQUIRED", result.stderr)
        self.assertFalse(self.workspace.exists())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_explicit_yes_approves_only_the_chosen_control_workspace(self):
        result = self.invoke("status", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["workspace"], str(self.workspace))
        self.assertTrue((self.workspace / "workspace.sqlite").is_file())
        self.assertEqual([p.name for p in self.base.iterdir()], ["control"])

    def test_declined_workspace_prompt_leaves_no_entries(self):
        with mock.patch("archivist.cli.sys.stdin.isatty", return_value=True), mock.patch(
            "builtins.input", return_value="NO"
        ), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Exception) as caught:
                cli.approve_workspace(self.workspace)
        self.assertEqual(getattr(caught.exception, "code", None), "NOT_APPROVED")
        self.assertFalse(self.workspace.exists())

    def test_job_status_and_stop_paths_do_not_load_archive_writers(self):
        for command in ("show", "cancel"):
            with self.subTest(command=command):
                script = """
from archivist import cli
import sys
from archivist.util import Problem
try:
    cli.execute(["--workspace", sys.argv[1], "jobs", sys.argv[2], "task-0123456789abcdef", "--yes"])
except Problem as exc:
    if exc.code not in ("MISSING_PATH", "WORKSPACE_MISSING"):
        raise
else:
    raise AssertionError("Missing workspace unexpectedly accepted")
for name in ("application", "artifacts", "handoff", "tape_transport"):
    if "archivist." + name in sys.modules:
        raise AssertionError("Unneeded import: " + name)
"""
                proc = subprocess.run(
                    [sys.executable, "-c", script, str(self.workspace), command],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertFalse(self.workspace.exists())

    def test_gui_launch_defers_application_initialization_to_browser(self):
        # launch imports desktop lazily. Replacing the class at import time
        # would leave a mock bound inside that module after the test ends.
        with mock.patch("archivist.web.serve", return_value="pending") as serve, mock.patch.object(
            Application, "__init__", side_effect=AssertionError("unexpected workspace open")
        ) as initialize, mock.patch.object(Application, "review_workspace") as review:
            result = cli.execute(["--workspace", str(self.workspace), "gui", "--no-browser"])
        self.assertEqual(result, "pending")
        initialize.assert_not_called()
        review.assert_not_called()
        serve.assert_called_once_with(
            None, workspace=str(self.workspace), port=8765, open_browser=False
        )
        self.assertFalse(self.workspace.exists())

    def test_interactive_workspace_summary_and_exact_record_are_read_only(self):
        for responses, machine, expected_json in (
            (["NO"], False, False),
            (["DETAILS", "NO"], False, True),
            (["NO"], True, True),
        ):
            with self.subTest(responses=responses, machine=machine):
                output = io.StringIO()
                with mock.patch("archivist.cli.sys.stdin.isatty", return_value=True), mock.patch(
                    "builtins.input", side_effect=responses
                ), contextlib.redirect_stderr(output):
                    with self.assertRaises(Exception) as caught:
                        cli.approve_workspace(self.workspace, machine=machine)
                self.assertEqual(getattr(caught.exception, "code", None), "NOT_APPROVED")
                self.assertEqual('"approval":' in output.getvalue(), expected_json)
                if not machine:
                    self.assertIn("Protected original media: 0 explicit root(s)", output.getvalue())
                    self.assertIn("Other writes need separate approval", output.getvalue())
                self.assertFalse(self.workspace.exists())

    def test_shell_gui_reuses_only_its_approved_control_workspace(self):
        approval = cli.approve_workspace(self.workspace, yes=True)
        app = Application(self.workspace, workspace_approval=approval)
        with mock.patch("archivist.web.serve", return_value="opened") as serve, mock.patch(
            "archivist.cli.approve_workspace", side_effect=AssertionError("Duplicate approval")
        ):
            result = cli.execute(
                ["--workspace", str(self.workspace), "gui", "--no-browser"], session_app=app
            )
            self.assertEqual(result, "opened")
            serve.assert_called_once_with(app, port=8765, open_browser=False)
            serve.reset_mock()
            other = self.base / "other-control"
            cli.execute(["--workspace", str(other), "gui", "--no-browser"], session_app=app)
            serve.assert_called_once_with(None, workspace=str(other), port=8765, open_browser=False)
            self.assertFalse(other.exists())

    def test_protected_source_cli_argument_reaches_pending_gui(self):
        original = str(self.base / "original")
        with mock.patch("archivist.web.serve", return_value="pending") as serve:
            cli.execute(
                [
                    "--workspace",
                    str(self.workspace),
                    "--protect-source",
                    original,
                    "gui",
                    "--no-browser",
                ]
            )
            serve.assert_called_once_with(
                None,
                workspace=str(self.workspace),
                port=8765,
                open_browser=False,
                protected_sources=[original],
            )
        self.assertFalse(self.workspace.exists())

    def test_destination_registration_yes_uses_current_target_preflight(self):
        destination = self.base / "replica"
        result = self.invoke("dest", str(destination), "--label", "Copy A", "--yes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((destination / ".ap20-destination.json").is_file())
        self.assertEqual(json.loads(result.stdout)["path"], str(destination))


class PendingWorkspaceHttpTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-pending-http-")
        self.base = Path(self.temporary.name).resolve()
        self.workspace = self.base / "control"
        self.server = make_server(None, 0, workspace=self.workspace)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.tasks.close()
        self.thread.join(timeout=10)
        self.temporary.cleanup()

    def test_tab_disconnect_only_ends_response_delivery(self):
        handler = self.server.RequestHandlerClass
        for when in ("headers", "body"):
            with self.subTest(when=when):
                client = mock.Mock(close_connection=False)
                client.finish_reply.side_effect = lambda raw: handler.finish_reply(client, raw)
                if when == "headers":
                    client.end_headers.side_effect = ConnectionResetError()
                else:
                    client.wfile.write.side_effect = BrokenPipeError()
                handler.reply(client, {"ok": True})
                self.assertIs(client.close_connection, True)
                client.send_response.assert_called_once_with(200)
                self.assertEqual(client.wfile.write.call_count, int(when == "body"))
        client = mock.Mock()
        client.wfile.write.side_effect = OSError("different failure")
        with self.assertRaisesRegex(OSError, "different failure"):
            handler.finish_reply(client, b"data")

    def request(self, path, body=None, generation=None):
        headers = {
            "X-AP20-Token": self.server.session_token,
            "X-AP20-Workspace": generation or self.server.tasks.workspace_generation,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def review(self, path=None):
        status, record = self.request(
            "/api/workspace-review?path=" + urllib.parse.quote(str(path or self.workspace))
        )
        self.assertEqual(status, 200, record)
        return record

    def test_passive_review_preserves_large_protection_lists_and_pending_authority(self):
        roots = [str(self.base / ("photos-%04d-" % i + "é" * 54)) for i in range(640)]
        roots[-1] = str(self.base / ("photos/" * 640 + "last"))
        self.assertGreater(len(roots[-1]), 4096)
        body = {"path": str(self.workspace), "protected_sources": roots}
        self.assertGreater(len(json.dumps(roots)), 65536)
        self.server.tasks.protected_sources = roots
        with mock.patch.object(
            Application, "review_workspace", return_value={"ok": True}
        ) as review:
            status, result = self.request("/api/workspace-review", body)
            self.assertEqual(status, 200, result)
            review.assert_called_once_with(body["path"], protected_sources=roots)
            review.reset_mock()
            for change in ({"protected_sources": roots[:-1]}, {"approval": "unexpected"}):
                status, result = self.request("/api/workspace-review", {**body, **change})
                self.assertEqual(status, 400, result)
            self.assertEqual(self.request("/api/workspace-review", body, generation="old")[0], 400)
            review.assert_not_called()
        self.assertFalse(self.workspace.exists())

    def test_pending_launcher_protection_cannot_be_replaced_or_omitted(self):
        # A fresh pending server stores the explicit roots only in memory. This
        # test challenges adapter input binding, not physical separation.
        original = str(self.base / "original")
        self.server.tasks.protected_sources = [original]
        status, record = self.request("/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(record["protected_sources"], [original])
        other = urllib.parse.quote(json.dumps([str(self.base / "other")]))
        status, record = self.request("/api/workspace-review?protected_sources=" + other)
        self.assertEqual(status, 400)
        self.assertEqual(record["error"]["code"], "SOURCE_MEDIA_STALE")
        status, record = self.request(
            "/api/workspace",
            {"path": str(self.workspace), "protected_sources": [], "approval": "not-an-approval"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(record["error"]["code"], "SOURCE_MEDIA_STALE")
        self.assertFalse(self.workspace.exists())
        self.assertEqual(self.server.tasks.checked_protection(), {"protected_sources": [original]})

    def test_startup_session_and_review_do_not_create_workspace_or_jobs(self):
        self.assertIsNone(self.server.tasks.app)
        status, session = self.request("/api/session")
        self.assertEqual(status, 200)
        self.assertFalse(session["workspace_approved"])
        review = self.review()
        self.assertTrue(review["approval"])
        self.assertTrue(review["write_targets"])
        self.assertFalse(self.workspace.exists())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_operations_and_missing_workspace_approval_cannot_initialize(self):
        for path, body in (
            ("/api/read?action=status", None),
            ("/api/tasks", None),
            ("/api/preferences", {"appearance": "dark"}),
            ("/api/task", {"action": "scan", "args": {"root": str(self.base)}}),
            ("/api/workspace", {"path": str(self.workspace)}),
        ):
            with self.subTest(path=path):
                status, record = self.request(path, body)
                self.assertEqual(status, 400, record)
                self.assertIn(
                    record["error"]["code"], ("WORKSPACE_APPROVAL_REQUIRED", "APPROVAL_REQUIRED")
                )
                self.assertFalse(self.workspace.exists())

    def test_approval_initializes_one_workspace_and_rotates_browser_binding(self):
        review = self.review()
        previous = self.server.tasks.workspace_generation
        status, opened = self.request(
            "/api/workspace",
            {
                "path": str(self.workspace),
                "approval": review["approval"],
            },
        )
        self.assertEqual(status, 200, opened)
        self.assertTrue((self.workspace / "workspace.sqlite").is_file())
        self.assertNotEqual(opened["workspace_generation"], previous)
        status, stale = self.request("/api/session", generation=previous)
        self.assertEqual(status, 400)
        self.assertEqual(stale["error"]["code"], "WORKSPACE_CHANGED")
        status, current = self.request("/api/session")
        self.assertEqual(status, 200)
        self.assertTrue(current["workspace_approved"])
        self.assertEqual([p.name for p in self.base.iterdir()], ["control"])

    def test_workspace_approval_cannot_be_retargeted_to_another_directory(self):
        review = self.review()
        other = self.base / "different"
        status, record = self.request(
            "/api/workspace",
            {
                "path": str(other),
                "approval": review["approval"],
            },
        )
        self.assertEqual(status, 400, record)
        self.assertFalse(other.exists())
        self.assertFalse(self.workspace.exists())
        self.assertIsNone(self.server.tasks.app)
