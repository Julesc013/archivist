"""A saved scan is a reviewed control-store write, not media-write permission."""

import contextlib
import io
import json
import threading
import time
import urllib.parse
from unittest import mock

from approval_helpers import approved_call, reviewed_app
from test_core import Fixture
import test_gui_v2 as gui
from archivist.web import make_server
from archivist import cli, inventory
from archivist.jobs import Coordinator
from archivist.util import Problem


class ScanReviewTests(Fixture):
    def test_preflight_is_metadata_only_and_cancellation_never_creates_an_observation(self):
        self.file("data", b"fixture payload")
        args = {"root": str(self.source), "hash_files": True}
        before = self.app.call("history")
        with mock.patch.object(
            inventory, "scan_filesystem", side_effect=AssertionError("scan")
        ), mock.patch.object(inventory, "scan_everything", side_effect=AssertionError("index")):
            first = self.app.call("preflight_scan", args)
            second = self.app.call("preflight_scan", args)
        self.assertEqual(first, second)
        self.assertTrue(first["arguments"]["hash_files"])
        self.assertEqual(first["write_targets"], [])
        self.assertEqual(first["source"], str(self.source))
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.app.call("sources"), [])
        self.assertEqual(self.app.call("jobs"), [])
        self.assertEqual(self.app.call("history"), before)

    def test_missing_wrong_cross_workspace_or_changed_source_does_not_scan(self):
        args = {"root": str(self.source)}
        review = self.app.call("preflight_scan", args)
        other = reviewed_app(self.base / "other-control")
        with mock.patch.object(inventory, "scan_filesystem") as scanner:
            self.assert_problem("APPROVAL_REQUIRED", "scan", args)
            self.assert_problem("APPROVAL", "scan", {**args, "approval": "wrong"})
            self.assert_problem(
                "APPROVAL", "scan", {**args, "hash_files": True, "approval": review["approval"]}
            )
            with self.assertRaises(Problem) as failure:
                other.call("scan", {**args, "approval": review["approval"]})
            self.assertEqual(failure.exception.code, "APPROVAL")
            self.source.rename(self.base / "old-source")
            self.source.mkdir()
            self.assert_problem("APPROVAL", "scan", {**args, "approval": review["approval"]})
            scanner.assert_not_called()
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(other.call("scans"), [])

    def test_queue_freezes_exact_review_and_rechecks_at_execution(self):
        self.file("original", b"fixture payload")
        args = {"root": str(self.source)}
        review = self.app.call("preflight_scan", args)
        job = self.app.call(
            "job_submit", {"action": "scan", "arguments": {**args, "approval": review["approval"]}}
        )
        self.source.rename(self.base / "old-source")
        self.source.mkdir()
        with mock.patch.object(inventory, "scan_filesystem", side_effect=AssertionError("scan")):
            coordinator = Coordinator(self.app)
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    if self.app.call("job", {"job_id": job["id"]})["state"] == "FAILED":
                        break
                    time.sleep(0.02)
            finally:
                coordinator.close()
        saved = self.app.call("job", {"job_id": job["id"]})
        self.assertEqual(saved["state"], "FAILED")
        self.assertEqual(saved["error"]["code"], "APPROVAL")
        self.assertEqual(self.app.call("scans"), [])

    def test_resolved_request_changes_when_defaults_change_but_frozen_options_do_not(self):
        args = {"root": str(self.source)}
        old = self.app.call("preflight_scan", args)
        approved_call(
            self.app,
            "settings_update",
            {"changes": {"defaults.scan.hash_files": True}, "expected_revision": 0},
        )
        current = self.app.call("preflight_scan", args)
        self.assertNotEqual(old["approval"], current["approval"])
        self.assertEqual(
            self.app.call("preflight_scan", old["arguments"])["approval"], old["approval"]
        )

    def test_cli_existing_workspace_requires_separate_scan_confirmation(self):
        args = ["--workspace", str(self.workspace), "--quiet", "--json", "scan", str(self.source)]
        with mock.patch.object(cli.sys.stdin, "isatty", return_value=True), mock.patch.object(
            cli, "_prompt", return_value="NO"
        ) as prompt, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            with self.assertRaises(Problem) as failure:
                cli.execute(args, session_app=self.app)
            self.assertEqual(failure.exception.code, "NOT_APPROVED")
            prompt.assert_called_once()
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.app.call("jobs"), [])
        with mock.patch.object(cli.sys.stdin, "isatty", return_value=True), mock.patch.object(
            cli, "_prompt", return_value="YES"
        ) as prompt, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            result = cli.execute(args, session_app=self.app)
            self.assertEqual(result["state"], "COMPLETE")
            prompt.assert_called_once()
        self.assertEqual(len(self.app.call("scans")), 1)


class ScanHttpReviewTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = make_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.tasks.close()
        self.thread.join(timeout=3)
        super().tearDown()

    request = gui.GuiServiceContractTests.request

    def test_http_live_review_without_task_then_reviewed_submission(self):
        args = {"root": str(self.source), "hash_files": False}
        review = self.request(
            "/api/read?action=preflight_scan&args=" + urllib.parse.quote(json.dumps(args))
        )
        self.assertEqual(review["write_targets"], [])
        self.assertEqual(self.app.call("jobs"), [])
        reply = self.request(
            "/api/task", {"action": "scan", "args": {**args, "approval": review["approval"]}}
        )
        self.assertIn("task_id", reply)
        self.server.tasks.items[reply["task_id"]]["future"].result(timeout=10)
        record = self.request("/api/task/" + reply["task_id"])
        self.assertEqual(record["state"], "COMPLETE", record)
