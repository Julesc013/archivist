"""Chooser does not approve storage or submit a job."""

import json
import subprocess
import unittest
from unittest.mock import patch

import test_write_approval_adapters as adapters
from archivist.folder_picker import choose_folder
from archivist.util import Problem


class FolderPicker(unittest.TestCase):
    setUp = adapters.PendingWorkspaceHttpTests.setUp
    tearDown = adapters.PendingWorkspaceHttpTests.tearDown
    request = adapters.PendingWorkspaceHttpTests.request

    def test_choose_or_cancel_without_workspace(self):
        for value in (None, str(self.base / "A & B's 資料")):
            with patch("archivist.folder_picker.subprocess.run") as run:
                run.return_value.stdout = json.dumps(value).encode()
                self.assertEqual(self.request("/api/choose-folder", {}), (200, {"path": value}))
                self.assertNotIn(value, run.call_args.args[0])
                self.assertFalse(run.call_args.kwargs.get("shell"))
        self.assertFalse(self.workspace.exists())

    def test_archive_file_picker_has_no_path_input_or_workspace_side_effect(self):
        with patch("archivist.folder_picker.subprocess.run") as run:
            selected = str(self.base / "A & B file.zip")
            run.return_value.stdout = json.dumps(selected).encode()
            self.assertEqual(self.request("/api/choose-archive", {}), (200, {"path": selected}))
            self.assertEqual(run.call_args.args[0][-1], "archive")
            self.assertNotIn(selected, run.call_args.args[0])
            self.assertEqual(self.request("/api/choose-archive", {"input": selected})[0], 400)
            self.assertEqual(self.request("/api/choose-archive", {}, "stale")[0], 400)
            self.assertEqual(run.call_count, 1)
        self.assertFalse(self.workspace.exists())

    def test_stale_or_invalid_requests_cannot_open_a_dialog(self):
        with patch("archivist.web.choose_folder") as picker:
            for args, generation in (({}, "stale"), ({"path": "ignored"}, None)):
                status, _ = self.request("/api/choose-folder", args, generation)
                self.assertEqual(status, 400)
            picker.assert_not_called()

    def test_workspace_change_during_selection_discards_result(self):
        def changed():
            self.server.tasks.workspace_generation = "rotated"
            return str(self.base)

        with patch("archivist.web.choose_folder", side_effect=changed):
            status, response = self.request("/api/choose-folder", {})
        self.assertEqual(status, 400)
        self.assertEqual(response["error"]["code"], "WORKSPACE_CHANGED")
        self.assertNotIn("path", response)

    def test_timeout_bad_response_and_missing_desktop_leave_manual_entry(self):
        with patch("archivist.folder_picker.subprocess.run") as run:
            for value in (b'"relative"', b"invalid"):
                run.return_value.stdout = value
                with self.assertRaises(Problem):
                    choose_folder()
            for error in (OSError(), subprocess.TimeoutExpired("chooser", 120)):
                run.side_effect = error
                with self.assertRaises(Problem) as caught:
                    choose_folder()
                self.assertEqual(caught.exception.code, "FOLDER_PICKER")
