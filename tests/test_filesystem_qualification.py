"""The native mount harness cannot format devices or clean through live mounts."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_core  # noqa: F401 -- portable package bootstrap
from archivist.util import Problem


path = Path(__file__).resolve().parents[1] / "scripts" / "qualify_filesystems.py"
spec = importlib.util.spec_from_file_location("qualify_filesystems", path)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class NativeBuildDiagnostics(unittest.TestCase):
    def test_approval_change_records_field_digests_without_retry(self):
        prior = {"scope": "a", "path": "b", "lost": "c"}
        actual = {"scope": "a", "path": "d", "new": "e"}
        failure = Problem("APPROVAL", "drift", current_approval_components=actual)
        app = mock.Mock()
        app.call.side_effect = [
            {"approval": "plan-only"},
            {"id": "plan"},
            {"approval": "review-only", "approval_components": prior},
            failure,
        ]
        with self.assertRaises(Problem) as raised:
            fixture.build(app, ["source"], "out", "none")
        self.assertIs(raised.exception, failure)
        self.assertEqual(failure.detail["reviewed_approval_components"], prior)
        self.assertEqual(failure.detail["current_approval_components"], actual)
        self.assertEqual(failure.detail["changed_approval_components"], ["lost", "new", "path"])
        self.assertNotIn("review-only", json.dumps(failure.record()))
        self.assertEqual(app.call.call_count, 4)

    def test_missing_comparison_or_other_failure_keeps_original_detail(self):
        for code, current in (("APPROVAL", None), ("CAPACITY", {"x": "changed"})):
            app = mock.Mock()
            failure = Problem(code, "original", current_approval_components=current)
            before = failure.detail.copy()
            app.call.side_effect = [
                {"approval": "plan-only"},
                {"id": "plan"},
                {"approval": "first", "approval_components": {}},
                failure,
            ]
            with self.assertRaises(Problem) as raised:
                fixture.build(app, [], "out", "none")
            self.assertIs(raised.exception, failure)
            self.assertEqual(failure.detail, before)
            self.assertEqual(app.call.call_count, 4)


@unittest.skipUnless(hasattr(os, "getuid"), "POSIX image ownership requires POSIX")
class FilesystemQualificationTests(unittest.TestCase):
    def _restored_fixture(self, root):
        (root / "disk" / "Project").mkdir(parents=True)
        (root / "disk" / "Empty").mkdir()
        (root / "disk" / "Project" / "note.txt").write_bytes(b"retained bytes")
        expected = {"source": {"Project/note.txt": hashlib.sha256(b"retained bytes").hexdigest()}}
        return expected, {"source": "disk"}

    def _command_result(self, *, stdout="", stderr="", returncode=0):
        record = {"stdout": stdout, "stderr": stderr, "returncode": returncode}
        return mock.Mock(**record, record=mock.Mock(return_value=record))

    def test_standalone_restore_selects_separate_existing_scratch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, output = root / "bundle", root / "restored"
            with mock.patch.object(fixture, "command") as command:
                fixture.restore_command(archive, output)
            arguments = command.call_args.args[0]
            scratch = Path(arguments[arguments.index("--scratch") + 1])
            self.assertIn("--yes", arguments)
            self.assertTrue(scratch.is_dir())
            self.assertEqual(scratch, root / "recovery-scratch")
            for protected in (archive, output):
                self.assertNotEqual(scratch, protected)
                self.assertNotIn(scratch, protected.parents)
                self.assertNotIn(protected, scratch.parents)

    def test_native_restore_retains_observed_metadata_loss(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "restored"
            expected, namespaces = self._restored_fixture(destination)
            metadata = {
                "state": "DEGRADED",
                "permissions_requested": True,
                "timestamps_checked": 4,
                "timestamp_mismatches": 1,
                "modes_checked": 4,
                "mode_mismatches": 1,
                "examples": [{"field": "mode", "expected": 0o644, "observed": 0o600}],
            }
            result = self._command_result(
                stdout=json.dumps(
                    {
                        "state": "RESTORED_VERIFIED",
                        "metadata_application": metadata,
                        "metadata_loss": True,
                        "destination_filesystem": {"name": "fixture-fat", "driver": "fixture"},
                    }
                )
            )
            row = {}
            with mock.patch.object(fixture, "restore_command", return_value=result) as command:
                fixture.native_restore_output(
                    root / "bundle", destination, expected, namespaces, row
                )
            command.assert_called_once_with(root / "bundle", destination, permissions=True)
            check = row["checks"][0]
            self.assertEqual(check["name"], "native-restore-output")
            self.assertEqual(check["metadata_application"], metadata)
            self.assertTrue(check["metadata_loss"])
            self.assertEqual(check["restored_tree"], {"files": 1, "directories": 3})

    def test_restore_tree_rejects_missing_empty_directory_and_unexpected_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            expected, namespaces = self._restored_fixture(root)
            empty = root / "disk" / "Empty"
            empty.rmdir()
            with self.assertRaises(Problem) as error:
                fixture.verify_restored_tree(root, expected, namespaces)
            self.assertEqual(error.exception.code, "FIXTURE_RESTORE")
            empty.mkdir()
            (empty / "unexpected").write_bytes(b"not in the archive")
            with self.assertRaises(Problem):
                fixture.verify_restored_tree(root, expected, namespaces)

    def test_readonly_restore_requires_preflight_refusal_without_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            mounted, scratch = root / "mounted", root / "scratch"
            mounted.mkdir()
            result = self._command_result(
                returncode=1, stderr="ERROR: Restore destination volume is read-only\n"
            )
            row = {}
            with mock.patch.object(fixture, "restore_command", return_value=result) as command:
                fixture.readonly_restore_refusal(mounted / "bundle", mounted, row, scratch=scratch)
            command.assert_called_once_with(
                mounted / "bundle",
                mounted / "read-only-restore-refused",
                permissions=True,
                allow_failure=True,
                scratch=scratch,
            )
            self.assertEqual(row["checks"][0]["name"], "read-only-restore-refusal")
            self.assertFalse(row["checks"][0]["output_created"])

            def changed_entries(*args, **kwargs):
                (mounted / ".unexpected-partial").mkdir()
                return result

            with mock.patch.object(fixture, "restore_command", side_effect=changed_entries):
                with self.assertRaises(Problem) as error:
                    fixture.readonly_restore_refusal(
                        mounted / "bundle", mounted, {}, scratch=scratch
                    )
            self.assertIn("created or changed", str(error.exception))

    def test_readonly_restore_unrelated_failure_is_not_qualification(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            mounted, scratch = root / "mounted", root / "scratch"
            mounted.mkdir()
            result = self._command_result(returncode=1, stderr="ERROR: archive is missing\n")
            with mock.patch.object(fixture, "restore_command", return_value=result):
                with self.assertRaises(Problem) as error:
                    fixture.readonly_restore_refusal(
                        mounted / "bundle", mounted, {}, scratch=scratch
                    )
            self.assertIn("preflight boundary", str(error.exception))

    def test_formatter_target_refuses_directory_wrong_size_and_symlink(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(Problem):
                fixture.image_identity(root)
            image = root / "owned.image"
            image.write_bytes(b"not a fixture image")
            with self.assertRaises(Problem):
                fixture.image_identity(image)
            with image.open("r+b") as stream:
                stream.truncate(fixture.IMAGE_BYTES)
            identity = fixture.image_identity(image)
            self.assertEqual(identity, (image.stat().st_dev, image.stat().st_ino))
            link = root / "link.image"
            link.symlink_to(image)
            with self.assertRaises(Problem):
                fixture.image_identity(link)

    def test_remount_refuses_replaced_image_before_running_mount(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "owned.image"
            with image.open("xb") as stream:
                stream.truncate(fixture.IMAGE_BYTES)
            original = fixture.image_identity(image)
            image.rename(root / "original-retained.image")
            with image.open("xb") as stream:
                stream.truncate(fixture.IMAGE_BYTES)
            target = root / "mount"
            with mock.patch.object(fixture, "elevated") as mount:
                with self.assertRaises(Problem) as error:
                    fixture.mount_image(image, original, target, "ext4", {}, readonly=True)
            self.assertEqual(error.exception.code, "FIXTURE_IMAGE")
            mount.assert_not_called()
            self.assertFalse(target.exists())

    def test_on_disk_format_must_match_even_when_driver_can_mount_both(self):
        result = self._command_result(stdout="TYPE=ext4\n")
        with mock.patch.object(fixture, "command", return_value=result):
            with self.assertRaises(Problem) as error:
                fixture.observe_image_format(Path("owned.image"), "ext3", {})
        self.assertEqual(error.exception.code, "FIXTURE_FORMAT")
        self.assertEqual(error.exception.detail["observed"], "ext4")

    def test_legacy_formatter_preserves_preexisting_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = root / ".hcwd"
            state.write_bytes(b"existing user state")
            with mock.patch.object(fixture.Path, "home", return_value=root):
                with self.assertRaises(FileExistsError):
                    with fixture.formatter_state("hfs", {}):
                        self.fail("Existing state allowed the formatter to run")
            self.assertEqual(state.read_bytes(), b"existing user state")

    def test_legacy_formatter_cleans_only_owned_state_after_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {}
            with mock.patch.object(fixture.Path, "home", return_value=root):
                with self.assertRaisesRegex(RuntimeError, "format failed"):
                    with fixture.formatter_state("hfs", row):
                        (root / ".hcwd").write_bytes(b"fixture state")
                        raise RuntimeError("format failed")
            self.assertFalse((root / ".hcwd").exists())
            self.assertTrue(row["formatter_state"]["cleanup_complete"])

    def test_legacy_formatter_replaced_state_is_retained(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {}
            with mock.patch.object(fixture.Path, "home", return_value=root):
                with self.assertRaises(Problem) as error:
                    with fixture.formatter_state("hfs", row):
                        (root / ".hcwd").rename(root / "retained-original")
                        (root / ".hcwd").write_bytes(b"unrelated replacement")
            self.assertEqual(error.exception.code, "FIXTURE_FORMATTER_STATE")
            self.assertEqual((root / ".hcwd").read_bytes(), b"unrelated replacement")
            self.assertFalse(row["formatter_state"]["cleanup_complete"])

    def test_legacy_formatter_primary_failure_survives_cleanup_identity_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            row = {}
            with mock.patch.object(fixture.Path, "home", return_value=root):
                with self.assertRaisesRegex(RuntimeError, "primary formatter failure"):
                    with fixture.formatter_state("hfs", row):
                        (root / ".hcwd").rename(root / "retained-original")
                        (root / ".hcwd").write_bytes(b"unrelated replacement")
                        raise RuntimeError("primary formatter failure")
            self.assertFalse(row["formatter_state"]["cleanup_complete"])
            self.assertIn("changed identity", row["formatter_state"]["cleanup_error"])
            self.assertEqual((root / ".hcwd").read_bytes(), b"unrelated replacement")

    def test_legacy_hfs_uses_only_bounded_short_fixture_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            expected = fixture.write_source(source, "hfs")
            self.assertEqual(len(expected), 3)
            self.assertTrue(all(len(path.name.encode("ascii")) <= 31 for path in source.rglob("*")))

    def test_cleanroom_refuses_available_original_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            with mock.patch.object(fixture, "command") as command:
                with self.assertRaises(Problem) as error:
                    fixture.cleanroom_restore(
                        root / "bundle",
                        root / "restore",
                        {},
                        {},
                        {},
                        workspace=root / "absent-workspace",
                        sources=[source],
                    )
            self.assertEqual(error.exception.code, "FIXTURE_CLEANROOM")
            command.assert_not_called()

    @unittest.skipUnless(fixture.sys.platform.startswith("linux"), "Linux mount harness")
    def test_failed_format_retains_primary_error_and_cleans_owned_directory(self):
        with tempfile.TemporaryDirectory() as parent:
            with mock.patch.object(
                fixture.os, "geteuid", return_value=os.getuid()
            ), mock.patch.object(
                fixture, "make_image", side_effect=RuntimeError("injected format failure")
            ), mock.patch.object(fixture.shutil, "which", return_value="/fixture/zstd"):
                result = fixture.qualify(parent)
            self.assertEqual(result["state"], "FAIL")
            self.assertEqual(result["error"]["message"], "injected format failure")
            self.assertTrue(result["cleanup_complete"])
            self.assertEqual(result["cleanup_errors"], [])
            self.assertEqual(list(Path(parent).iterdir()), [])

    @unittest.skipUnless(fixture.sys.platform.startswith("linux"), "Linux mount harness")
    def test_external_formatter_cleanup_failure_prevents_cleanup_success(self):
        def fail_format(base, name, row):
            row["formatter_state"] = {
                "cleanup_complete": False,
                "cleanup_error": "controlled formatter-state cleanup failure",
            }
            raise RuntimeError("primary format failure")

        with tempfile.TemporaryDirectory() as parent:
            with mock.patch.object(
                fixture, "make_image", side_effect=fail_format
            ), mock.patch.object(fixture.shutil, "which", return_value="/fixture/zstd"):
                result = fixture.qualify(parent, formats=("hfs",))
            self.assertEqual(result["error"]["message"], "primary format failure")
            self.assertFalse(result["cleanup_complete"])
            self.assertFalse(result["success"])
            self.assertEqual(
                result["cleanup_errors"], ["controlled formatter-state cleanup failure"]
            )
            self.assertEqual(list(Path(parent).iterdir()), [])

    @unittest.skipUnless(fixture.sys.platform.startswith("linux"), "Linux mount harness")
    def test_failed_unmount_never_recursively_deletes_active_mount(self):
        with tempfile.TemporaryDirectory() as parent:
            image = Path(parent) / "dummy"
            image.write_bytes(b"owned fake image")
            with mock.patch.object(
                fixture.os, "geteuid", return_value=os.getuid()
            ), mock.patch.object(
                fixture, "make_image", return_value=(image, (1, 2))
            ), mock.patch.object(fixture, "mount_type", return_value="vfat"), mock.patch.object(
                fixture, "mount_image", side_effect=RuntimeError("primary mount failure")
            ), mock.patch.object(fixture, "mounted_at", return_value=True), mock.patch.object(
                fixture, "elevated", side_effect=RuntimeError("unmount unavailable")
            ), mock.patch.object(fixture.shutil, "which", return_value="/fixture/zstd"):
                result = fixture.qualify(parent)
            self.assertEqual(result["error"]["message"], "primary mount failure")
            self.assertFalse(result["cleanup_complete"])
            self.assertTrue(Path(result["retained_fixture"]).is_dir())
            self.assertTrue(
                any("Refusing recursive cleanup" in item for item in result["cleanup_errors"])
            )
            # The mount observation above is a test double, not an actual mount.
            fixture.shutil.rmtree(result["retained_fixture"])

    @unittest.skipUnless(fixture.sys.platform.startswith("linux"), "Linux mount harness")
    def test_unmounted_but_attached_image_is_retained(self):
        def make_image(base, name, record):
            image = base / (name + ".image")
            with image.open("xb") as stream:
                stream.truncate(fixture.IMAGE_BYTES)
            return image, fixture.image_identity(image)

        with tempfile.TemporaryDirectory() as parent:
            attached = mock.Mock(stdout='{"loopdevices":[{"name":"owned-test-loop"}]}')
            with mock.patch.object(
                fixture.os, "geteuid", return_value=os.getuid()
            ), mock.patch.object(fixture, "make_image", side_effect=make_image), mock.patch.object(
                fixture, "mount_type", return_value="vfat"
            ), mock.patch.object(
                fixture, "mount_image", side_effect=RuntimeError("primary mount failure")
            ), mock.patch.object(fixture, "mounted_at", return_value=False), mock.patch.object(
                fixture, "elevated", return_value=attached
            ), mock.patch.object(fixture.shutil, "which", return_value="/fixture/zstd"):
                result = fixture.qualify(parent)
            self.assertEqual(result["error"]["message"], "primary mount failure")
            self.assertFalse(result["cleanup_complete"])
            self.assertTrue(Path(result["retained_fixture"]).is_dir())
            self.assertTrue(any("loop association" in item for item in result["cleanup_errors"]))
            # No real mount or loop device was created by this guard regression.
            fixture.shutil.rmtree(result["retained_fixture"])


if __name__ == "__main__":
    unittest.main()
