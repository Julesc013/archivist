"""Successful bytes recovery discloses actual destination metadata limitations."""

import os
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_restore
from archivist import recovery


class RestoreMetadataApplicationTests(Fixture):
    def set_file(self, name):
        path = self.file(name, b"unchanged archive contents")
        os.utime(path, ns=(1234567890123456789, 1234567890123456789))
        return path

    def coarse_utime(self):
        original = os.utime

        def rounded(path, *args, **kwargs):
            values = kwargs.get("ns")
            if values is not None:
                kwargs["ns"] = tuple(value // 2_000_000_000 * 2_000_000_000 for value in values)
            return original(path, *args, **kwargs)

        return mock.patch.object(recovery.os, "utime", rounded)

    def test_successful_coarse_timestamp_application_is_visible_for_files_and_directories(self):
        source = self.set_file("nested/file.txt")
        original_time = source.stat().st_mtime_ns
        os.utime(source.parent, ns=(original_time, original_time))
        root = Path(self.build()["path"])
        output = self.base / "restored"
        with self.coarse_utime():
            result = reviewed_restore(root, output)
        report = result["metadata_application"]
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertTrue(result["metadata_loss"])
        self.assertFalse(result["xattrs_discarded"])
        self.assertEqual(report["state"], "DEGRADED")
        self.assertGreater(report["timestamp_mismatches"], 0)
        self.assertEqual({item["kind"] for item in report["examples"]}, {"file", "directory"})
        self.assertFalse(report["permissions_requested"])
        self.assertEqual(report["modes_checked"], 0)
        self.assertEqual(report["mode_mismatches"], 0)
        for item in report["examples"]:
            self.assertIsInstance(item["expected"], str)
            self.assertIsInstance(item["observed"], str)
            self.assertNotEqual(int(item["expected"]), int(item["observed"]))
        restored = next(output.rglob("file.txt"))
        self.assertEqual(restored.read_bytes(), source.read_bytes())
        self.assertEqual(source.stat().st_mtime_ns, original_time)
        self.assertNotEqual(restored.stat().st_mtime_ns, original_time)

    def test_mismatch_examples_have_one_global_bound_and_exact_omission_count(self):
        for number in range(35):
            self.set_file("file-%02d" % number)
        root = Path(self.build()["path"])
        with self.coarse_utime():
            result = reviewed_restore(root, self.base / "restored")
        report = result["metadata_application"]
        self.assertEqual(len(report["examples"]), 20)
        self.assertGreater(report["examples_omitted"], 0)
        self.assertEqual(
            report["timestamp_mismatches"], len(report["examples"]) + report["examples_omitted"]
        )

    @unittest.skipIf(os.name == "nt", "Mode refusal fixture needs POSIX permission semantics")
    def test_requested_permission_bits_are_compared_but_bytes_only_does_not_claim_them(self):
        source = self.set_file("private.txt")
        source.chmod(0o600)
        root = Path(self.build()["path"])
        original = os.chmod

        def ignores_requested_mode(path, mode, *args, **kwargs):
            return original(path, 0o777, *args, **kwargs)

        with mock.patch.object(recovery.os, "chmod", ignores_requested_mode):
            result = reviewed_restore(root, self.base / "with-permissions", permissions=True)
        report = result["metadata_application"]
        self.assertTrue(result["metadata_loss"])
        self.assertTrue(report["permissions_requested"])
        self.assertGreater(report["mode_mismatches"], 0)
        self.assertTrue(any(item["field"] == "mode" for item in report["examples"]))
        for item in report["examples"]:
            if item["field"] == "mode":
                self.assertIsInstance(item["expected"], int)
                self.assertIsInstance(item["observed"], int)
        with mock.patch.object(
            recovery.os, "chmod", side_effect=AssertionError("permissions not requested")
        ):
            plain = reviewed_restore(root, self.base / "bytes-only", permissions=False)
        self.assertEqual(plain["metadata_application"]["modes_checked"], 0)
        self.assertEqual(plain["metadata_application"]["mode_mismatches"], 0)

    def test_metadata_application_error_still_prevents_publication(self):
        self.set_file("x")
        root = Path(self.build()["path"])
        output = self.base / "restored"
        with mock.patch.object(recovery.os, "utime", side_effect=OSError("metadata write refused")):
            with self.assertRaisesRegex(OSError, "metadata write refused"):
                reviewed_restore(root, output)
        self.assertFalse(output.exists())
        self.assertTrue(list(self.base.glob(".restored.partial-*")))

    def test_verify_without_restore_does_not_claim_destination_metadata_check(self):
        self.set_file("x")
        result = recovery.run(self.build()["path"])
        self.assertEqual(result["metadata_application"], {"state": "NOT_REQUESTED"})
        self.assertFalse(result["metadata_loss"])
