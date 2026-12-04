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

    def test_gui_launch_defers_application_initialization_to_browser(self):
        with mock.patch("archivist.web.serve", return_value="pending") as serve, mock.patch(
            "archivist.cli.Application"
        ) as application:
            result = cli.execute(["--workspace", str(self.workspace), "gui", "--no-browser"])
        self.assertEqual(result, "pending")
        application.assert_not_called()
        application.review_workspace.assert_not_called()
        serve.assert_called_once_with(
            None, workspace=str(self.workspace), port=8765, open_browser=False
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
