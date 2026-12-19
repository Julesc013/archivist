"""The authenticated passive HTTP route never initializes or dispatches work."""

import json
import urllib.error
import urllib.request
from pathlib import Path
import subprocess
import unittest
from unittest import mock

import test_write_approval_adapters as adapters
from archivist.application import Application
from archivist import storage_capabilities, workspace_access


class OperationDetailsHttpTests(unittest.TestCase):
    setUp = adapters.PendingWorkspaceHttpTests.setUp
    tearDown = adapters.PendingWorkspaceHttpTests.tearDown
    request = adapters.PendingWorkspaceHttpTests.request

    def test_unapproved_missing_sources_can_be_described_without_any_operational_io(self):
        traps = [
            mock.patch.object(Application, "__init__", side_effect=AssertionError("initialized")),
            mock.patch.object(Application, "call", side_effect=AssertionError("dispatched")),
            mock.patch.object(workspace_access, "scope", side_effect=AssertionError("scope")),
            mock.patch.object(
                storage_capabilities, "inspect_path", side_effect=AssertionError("storage probe")
            ),
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("native process")),
            mock.patch.object(Path, "open", side_effect=AssertionError("opened a path")),
        ]
        from contextlib import ExitStack

        with ExitStack() as stack:
            for trap in traps:
                stack.enter_context(trap)
            status, result = self.request(
                "/api/describe",
                {
                    "action": "restore",
                    "arguments": {
                        "bundle": str(self.base / "missing-archive"),
                        "output": str(self.base / "missing-output"),
                    },
                    "draft": {},
                },
            )
        self.assertEqual(status, 200, result)
        self.assertEqual(result["format"], "ArchivistOperationExplanation/1")
        self.assertFalse(result["authority"]["grants_authority"])
        self.assertEqual(result["privacy"]["passive_io"], "NONE")
        self.assertEqual(list(self.base.iterdir()), [])
        self.assertIsNone(self.server.tasks.app)

    def test_stale_workspace_unknown_fields_and_nested_authority_refuse(self):
        for body, generation in (
            ({"action": "scan", "arguments": {}}, "stale-generation"),
            ({"action": "scan", "arguments": {}, "approval": "not-permission"}, None),
            ({"action": "unknown-operation", "arguments": {}}, None),
            ({"action": "scan", "arguments": {"root": {"nested": "not-a-path"}}}, None),
        ):
            with self.subTest(body=body):
                status, result = self.request("/api/describe", body, generation=generation)
                self.assertEqual(status, 400, result)
                self.assertIn("error", result)
                self.assertEqual(list(self.base.iterdir()), [])

    def test_description_requires_same_session_and_origin_controls_as_execution(self):
        token = self.server.session_token
        self.server.session_token = "not-the-handler-token"
        try:
            status, result = self.request("/api/describe", {"action": "scan", "arguments": {}})
        finally:
            self.server.session_token = token
        self.assertEqual(status, 403, result)
        self.assertEqual(result["error"]["code"], "TOKEN")
        self.assertFalse(self.workspace.exists())

    def test_invalid_session_body_is_not_parsed_or_dispatched(self):
        request = urllib.request.Request(
            self.url + "/api/describe",
            data=b"not valid JSON",
            headers={"X-AP20-Token": "wrong", "Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        with caught.exception as response:
            self.assertEqual(response.code, 403)
            self.assertEqual(json.loads(response.read())["error"]["code"], "TOKEN")
        self.assertFalse(self.workspace.exists())

    def test_copy_projections_carry_no_supplied_approval(self):
        secret = "do-not-copy-this-approval"
        status, result = self.request(
            "/api/describe",
            {
                "action": "build",
                "arguments": {
                    "plan_id": "chosen-plan",
                    "output": "chosen-output",
                    "approval": secret,
                },
            },
        )
        self.assertEqual(status, 200, result)
        self.assertNotIn(secret, json.dumps(result))
        self.assertFalse(self.workspace.exists())
