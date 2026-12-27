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

    def test_drive_shortcuts_are_explicit_and_workspace_scoped(self):
        with patch("archivist.web.storage_locations", return_value=[{"path": "/media/a"}]) as read:
            self.assertEqual(self.request("/api/drives", {"path": "/media"})[0], 400)
            self.assertEqual(self.request("/api/drives", {}, "stale")[0], 400)
            read.assert_not_called()
            self.assertEqual(
                self.request("/api/drives", {}), (200, {"locations": [{"path": "/media/a"}]})
            )
            read.assert_called_once_with()
        self.assertFalse(self.workspace.exists())

    def test_mount_paths_and_disconnected_devices_are_different(self):
        from archivist.folder_picker import _linux_locations, _drive_letters
        from archivist.recovery import linux_mount_rows

        table = self.base / "mountinfo"
        table.write_bytes(
            b"1 0 8:1 / / rw - ext4 /dev/sda1 rw\n"
            b"2 1 8:2 / /media/A\\040disk ro - exfat /dev/sda2 ro\n"
            b"3 1 0:7 / /mnt/remote rw - nfs host:/share rw\n"
            b"4 1 0:8 / /sys rw - sysfs sysfs rw\n"
        )
        blocks = self.base / "block"
        for name, dev in [("sda1", "8:1"), ("sda2", "8:2"), ("sdb", "8:16"), ("unplugged", None)]:
            (blocks / name).mkdir(parents=True)
            if dev:
                (blocks / name / "dev").write_text(dev, encoding="ascii")
        items = list(_linux_locations(linux_mount_rows(table), blocks))
        self.assertEqual(
            [item["path"] for item in items], ["/", "/media/A disk", "/mnt/remote", None]
        )
        self.assertTrue(items[0]["other"])
        self.assertTrue(items[1]["readonly"])
        self.assertEqual(items[3]["label"], "sdb")
        letters = list(_drive_letters(0b1100, "c:"))
        self.assertEqual([item["path"] for item in letters], ["C:\\", "D:\\"])
        self.assertTrue(letters[0]["other"])
        self.assertFalse(letters[1]["other"])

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
