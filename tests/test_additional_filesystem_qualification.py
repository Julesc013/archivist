"""Availability gaps cannot be mistaken for successful native qualification."""

from __future__ import annotations

import copy
import unittest
from unittest import mock

import test_core  # noqa: F401 -- portable package bootstrap
from scripts import qualify_additional_filesystems as additional


class AdditionalFilesystemQualificationTests(unittest.TestCase):
    def test_missing_formatter_does_not_attempt_native_work(self):
        with mock.patch.object(additional.sys, "platform", "linux"), mock.patch.object(
            additional.os, "geteuid", return_value=1000, create=True
        ), mock.patch.object(
            additional.os, "getuid", return_value=1000, create=True
        ), mock.patch.object(additional.shutil, "which", return_value=None), mock.patch.object(
            additional.fixture, "elevated"
        ) as native:
            result = additional.availability("jfs")
        self.assertEqual(result["state"], "UNAVAILABLE")
        self.assertIn("mkfs.jfs", result["reason"])
        native.assert_not_called()

    def test_unavailable_cells_are_not_passing_native_tests(self):
        with mock.patch.object(
            additional, "availability", return_value={"state": "UNAVAILABLE", "reason": "no driver"}
        ), mock.patch.object(additional.fixture, "qualify") as run:
            result = additional.qualify("unused-parent")
        run.assert_not_called()
        self.assertEqual(result["state"], "NOT_QUALIFIED")
        self.assertFalse(result["success"])
        self.assertEqual(result["qualified_formats"], [])
        self.assertEqual(result["unavailable_formats"], list(additional.fixture.ADDITIONAL_FORMATS))
        self.assertEqual(result["failed_formats"], [])

    def test_actual_native_failure_is_not_relabelled_unavailable(self):
        failure = {
            "state": "FAIL",
            "success": False,
            "cleanup_complete": True,
            "error": {"message": "readback mismatch"},
        }
        with mock.patch.object(
            additional, "availability", return_value={"state": "AVAILABLE"}
        ), mock.patch.object(additional.fixture, "qualify", return_value=failure):
            result = additional.qualify("unused-parent")
        self.assertEqual(result["state"], "FAIL")
        self.assertEqual(result["failed_formats"], list(additional.fixture.ADDITIONAL_FORMATS))
        self.assertEqual(result["unavailable_formats"], [])

    def test_cleanup_failure_cannot_count_as_qualified_and_core_six_are_retained(self):
        complete = {"state": "PASS", "success": True, "cleanup_complete": True}
        incomplete = copy.deepcopy(complete)
        incomplete["cleanup_complete"] = False
        with mock.patch.object(
            additional, "availability", return_value={"state": "AVAILABLE"}
        ), mock.patch.object(
            additional.fixture,
            "qualify",
            side_effect=lambda parent, formats: incomplete if formats == ("jfs",) else complete,
        ) as run:
            result = additional.qualify("unused-parent")
        self.assertEqual(result["failed_formats"], ["jfs"])
        self.assertNotIn("jfs", result["qualified_formats"])
        self.assertEqual(
            next(row["state"] for row in result["cells"] if row["format"] == "jfs"), "FAIL"
        )
        self.assertEqual(
            result["required_core_formats_unchanged"],
            ["fat32", "exfat", "ntfs", "ext4", "xfs", "btrfs"],
        )
        self.assertEqual(run.call_count, 5)
        self.assertEqual(additional.fixture.SOURCE_ONLY_FORMATS, frozenset(("hfs",)))


if __name__ == "__main__":
    unittest.main()
