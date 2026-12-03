"""Owned-image qualification must never broaden to an unrelated device."""

import os
from types import SimpleNamespace
from unittest import mock

from test_core import Fixture
from archivist.util import Problem
from scripts import qualify_native_filesystems as native


class NativeFixtureSafetyTests(Fixture):
    def test_apple_existing_image_is_never_formatted(self):
        image = native.AppleImage(self.base, "apfs", {})
        image.image.write_bytes(b"existing")
        with mock.patch.object(native, "command") as command, self.assertRaises(Problem):
            image.create()
        command.assert_not_called()
        self.assertEqual(image.image.read_bytes(), b"existing")

    def test_apple_foreign_device_is_not_detached(self):
        image = native.AppleImage(self.base, "apfs", {})
        with mock.patch.object(image, "associated", return_value=[{"dev-entry": "/dev/disk9"}]):
            with self.assertRaises(Problem) as caught:
                image.guard("/dev/disk1")
        self.assertEqual(caught.exception.code, "FIXTURE_DEVICE")

    def test_apple_missing_whole_device_retains_image(self):
        image = native.AppleImage(self.base, "apfs", {})
        with mock.patch.object(image, "associated", return_value=[{"dev-entry": "/dev/disk9s1"}]):
            with mock.patch.object(native, "command") as command, self.assertRaises(Problem):
                image.detach()
        command.assert_not_called()

    def test_apple_busy_detach_retries_cleanly_without_force_or_foreign_device(self):
        image = native.AppleImage(self.base, "apfs", {})
        mounted = [True]
        attempted = []

        def command(arguments, **options):
            attempted.append(arguments)
            result = 16 if len(attempted) == 1 else 0
            if result == 0:
                mounted[0] = False
            return SimpleNamespace(returncode=result, record=lambda: {"returncode": result})

        with mock.patch.object(
            image,
            "associated",
            side_effect=lambda: [{"dev-entry": "/dev/disk9"}] if mounted[0] else [],
        ), mock.patch.object(native, "command", command), mock.patch.object(native.time, "sleep"):
            image.detach()
        self.assertEqual(attempted, [["hdiutil", "detach", "/dev/disk9"]] * 2)
        self.assertEqual([row["returncode"] for row in image.row["detach_attempts"]], [16, 0])

    def test_apple_pool_fixture_refuses_a_foreign_container_before_creation(self):
        image = native.AppleImage(self.base, "apfs", {})
        with mock.patch.object(
            image, "volume_info", return_value={"APFSContainerReference": "disk1"}
        ), mock.patch.object(
            image, "associated", return_value=[{"dev-entry": "/dev/disk9"}]
        ), mock.patch.object(native, "command") as command:
            with self.assertRaises(Problem) as caught:
                image.shared_pool_check()
        self.assertEqual(caught.exception.code, "FIXTURE_DEVICE")
        command.assert_not_called()

    def test_windows_replaced_image_refuses_before_native_command(self):
        image = native.WindowsImage(self.base, "ntfs", {})
        image.image.write_bytes(b"owned image")
        stat = image.image.stat()
        image.image_identity = (stat.st_dev, stat.st_ino)
        os.rename(image.image, self.base / "original-image")
        image.image.write_bytes(b"replacement")
        with mock.patch.object(native, "command") as command, self.assertRaises(Problem) as caught:
            image.powershell("throw 'must not run'")
        command.assert_not_called()
        self.assertEqual(caught.exception.code, "FIXTURE_IMAGE")

    def test_non_native_host_refuses_before_provisioning(self):
        with mock.patch.object(native.sys, "platform", "linux"):
            with mock.patch.object(native.tempfile, "mkdtemp") as create, self.assertRaises(
                Problem
            ):
                native.qualify(self.base)
        create.assert_not_called()
