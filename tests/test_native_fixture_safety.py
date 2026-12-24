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

    def test_apple_shared_pool_image_can_hold_two_native_volumes(self):
        for name, requested_mib in (("apfs", 1024), ("apfs-case", 512), ("hfsplus", 512)):
            with self.subTest(name=name):
                base = self.base / name
                base.mkdir()
                row = {}
                image = native.AppleImage(base, name, row)
                with mock.patch.object(
                    native, "command", side_effect=RuntimeError("stop before native provisioning")
                ) as command:
                    with self.assertRaisesRegex(RuntimeError, "before native provisioning"):
                        image.create()
                arguments = command.call_args.args[0]
                self.assertEqual(arguments[arguments.index("-size") + 1], str(requested_mib) + "m")
                self.assertEqual(row["image_bytes"], requested_mib * 1024 * 1024)
                self.assertEqual(arguments[-1], str(image.image))
                self.assertFalse(image.image.exists())

    @staticmethod
    def busy_create_error(**overrides):
        evidence = {
            "returncode": 1,
            "stderr": "hdiutil: create failed - Resource busy\n",
            "truncated": False,
            **overrides,
        }
        return Problem("FILESYSTEM_FIXTURE_COMMAND", "create failed", evidence=evidence)

    def test_apple_busy_create_recovers_only_on_absent_image_and_records_attempts(self):
        image = native.AppleImage(self.base, "hfsx-journaled", {})
        success = SimpleNamespace(record=lambda: {"returncode": 0})
        with mock.patch.object(image, "_matching_images", return_value=[]), mock.patch.object(
            native, "command", side_effect=[self.busy_create_error(), success]
        ) as cmd, mock.patch.object(native.time, "sleep") as delay:
            result = image._create_unattached(["hdiutil", "create", str(image.image)])
        self.assertIs(result, success)
        self.assertEqual(cmd.call_count, 2)
        self.assertEqual(cmd.call_args_list[0], cmd.call_args_list[1])
        delay.assert_called_once_with(1)
        self.assertEqual(image.row["create_attempts"][0]["detail"]["evidence"]["returncode"], 1)
        self.assertEqual(image.row["create_attempts"][1]["returncode"], 0)

    def test_apple_create_retry_is_bounded_and_specific(self):
        image = native.AppleImage(self.base, "apfs", {})
        for fields, attempts in [
            ({}, 4),
            ({"returncode": 2}, 1),
            ({"stderr": "permission denied"}, 1),
            ({"truncated": True}, 1),
        ]:
            error = self.busy_create_error(**fields)
            with self.subTest(fields=fields), mock.patch.object(
                image, "_matching_images", return_value=[]
            ), mock.patch.object(native, "command", side_effect=error) as cmd, mock.patch.object(
                native.time, "sleep"
            ) as delay, self.assertRaises(Problem) as caught:
                image.create()
            self.assertIs(caught.exception, error)
            self.assertEqual(cmd.call_count, attempts)
            self.assertEqual(delay.call_count, attempts - 1)

    def test_apple_create_retry_refuses_pending_association_or_path(self):
        image = native.AppleImage(self.base, "apfs", {})
        for condition in ("attached", "late-attachment", "late-path", "partial"):

            def fail(*args, **kwargs):
                if condition == "partial":
                    image.image.write_bytes(b"partial")
                raise self.busy_create_error()

            def pause(seconds):
                if condition == "late-path":
                    image.image.write_bytes(b"appeared")

            replies = {"attached": [[{}]], "late-attachment": [[], [{}]]}.get(condition, [[], []])
            with self.subTest(condition=condition), mock.patch.object(
                image, "_matching_images", side_effect=replies
            ), mock.patch.object(native, "command", side_effect=fail) as cmd, mock.patch.object(
                native.time, "sleep", side_effect=pause
            ), self.assertRaises(Problem):
                image.create()
            self.assertEqual(cmd.call_count, 1)
            if condition in ("late-path", "partial"):
                self.assertIn(image.image.read_bytes(), (b"appeared", b"partial"))
                image.image.unlink()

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

    def test_apple_pool_custom_mount_is_elevated_only_after_owned_container_check(self):
        image = native.AppleImage(self.base, "apfs", {})
        with mock.patch.object(
            image, "volume_info", return_value={"APFSContainerReference": "disk9"}
        ), mock.patch.object(
            image, "associated", return_value=[{"dev-entry": "/dev/disk9"}]
        ), mock.patch.object(
            native, "elevated", side_effect=RuntimeError("stop after reviewed fixture command")
        ) as elevated:
            with self.assertRaisesRegex(RuntimeError, "reviewed fixture command"):
                image.shared_pool_check()
        arguments = elevated.call_args.args[0]
        self.assertEqual(arguments[:5], ["diskutil", "apfs", "addVolume", "disk9", "APFS"])
        self.assertEqual(
            arguments[arguments.index("-mountpoint") + 1], str(self.base / "quota-volume")
        )
        self.assertEqual(arguments[arguments.index("-quota") + 1], str(128 * 1024 * 1024))

    def test_apple_detach_can_outlast_transient_native_service_busy_period(self):
        image = native.AppleImage(self.base, "apfs", {})
        mounted = [True]
        attempted = []

        def command(arguments, **options):
            attempted.append(arguments)
            result = 16 if len(attempted) <= 6 else 0
            if result == 0:
                mounted[0] = False
            return SimpleNamespace(returncode=result, record=lambda: {"returncode": result})

        with mock.patch.object(
            image,
            "associated",
            side_effect=lambda: [{"dev-entry": "/dev/disk9"}] if mounted[0] else [],
        ), mock.patch.object(native, "command", command), mock.patch.object(
            native.time, "sleep"
        ) as delay:
            image.detach()
        self.assertEqual(attempted, [["hdiutil", "detach", "/dev/disk9"]] * 7)
        self.assertLessEqual(sum(call.args[0] for call in delay.call_args_list), 30)

    def test_apple_encrypted_retry_stays_bounded_and_rechecks_after_thirty_seconds(self):
        image = native.AppleImage(self.base, "apfs-case-encrypted", {})
        result = SimpleNamespace(returncode=16, record=lambda: {"returncode": 16})
        for changed in (False, True):
            with self.subTest(changed=changed), mock.patch.object(
                native, "command", return_value=result
            ) as command, mock.patch.object(native.time, "sleep") as delay:

                def attached():
                    other = changed and command.call_count == native.DETACH_ATTEMPTS
                    return [{"dev-entry": "/dev/disk8" if other else "/dev/disk9"}]

                with mock.patch.object(
                    image, "associated", side_effect=attached
                ), self.assertRaises(Problem) as caught:
                    image.detach()
                self.assertEqual(
                    caught.exception.code, "FIXTURE_DEVICE" if changed else "FIXTURE_UNMOUNT"
                )
                self.assertEqual(
                    sum(c.args[0] for c in delay.call_args_list), 35 if changed else 60
                )
                self.assertEqual(
                    command.call_count,
                    native.DETACH_ATTEMPTS if changed else native.ENCRYPTED_DETACH_ATTEMPTS,
                )
                self.assertTrue(
                    all(
                        c.args[0] == ["hdiutil", "detach", "/dev/disk9"]
                        for c in command.call_args_list
                    )
                )

    def test_apple_permanently_busy_detach_remains_a_failed_gate(self):
        image = native.AppleImage(self.base, "apfs", {})
        result = SimpleNamespace(returncode=16, record=lambda: {"returncode": 16})
        with mock.patch.object(
            image, "associated", return_value=[{"dev-entry": "/dev/disk9"}]
        ), mock.patch.object(native, "command", return_value=result) as command, mock.patch.object(
            native.time, "sleep"
        ) as delay:
            with self.assertRaises(Problem) as caught:
                image.detach()
        self.assertEqual(caught.exception.code, "FIXTURE_UNMOUNT")
        self.assertEqual(command.call_count, native.DETACH_ATTEMPTS)
        self.assertLessEqual(sum(call.args[0] for call in delay.call_args_list), 30)
        self.assertTrue(all("-force" not in call.args[0] for call in command.call_args_list))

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
