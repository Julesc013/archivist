"""Native setters and descriptor loops obey the active write boundary."""

import os
import sys
import unittest
from unittest import mock

from test_core import Fixture
import test_build_rebind as rebind_fixtures
from approval_helpers import external_change
from archivist import build_rebind, recovery, tooling, write_access
from archivist.util import Problem


class NativeSetterWriteScopeTests(Fixture):
    def test_native_child_cannot_start_with_an_unapproved_output(self):
        access = write_access.review_targets([])
        with mock.patch.object(tooling.subprocess, "Popen") as launch:
            with write_access.authorized_scope(access, access["approval"]):
                with self.assertRaises(Problem) as caught:
                    tooling.run_tool([sys.executable, "--version"], write_targets=(self.source,))
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        launch.assert_not_called()

    def test_native_child_rechecks_output_after_progress_callback(self):
        target = self.base / "native-child-output"
        target.mkdir()
        access = write_access.review_targets([{"path": str(target), "role": "staging"}])

        def replace():
            target.rename(self.base / "original-child-output")
            target.mkdir()

        progress = mock.Mock()
        progress.check.side_effect = lambda: external_change(replace)
        with mock.patch.object(tooling.subprocess, "Popen") as launch:
            with write_access.authorized_scope(access, access["approval"]):
                with self.assertRaises(Problem) as caught:
                    tooling.run_tool(
                        [sys.executable, "--version"], progress=progress, write_targets=(target,)
                    )
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        launch.assert_not_called()
        self.assertEqual(list(target.iterdir()), [])

    def test_native_attribute_setter_refuses_unapproved_readonly_descriptor(self):
        source = self.file("native-owner", b"source bytes")
        access = write_access.review_targets([])
        native = mock.Mock()
        native.fsetxattr.return_value = 0
        with source.open("rb") as descriptor, mock.patch("ctypes.CDLL", return_value=native):
            with write_access.authorized_scope(access, access["approval"]):
                with recovery.native_write_scope(write_access.require_write):
                    with self.assertRaises(Problem) as caught:
                        recovery._set_apple_attribute(descriptor.fileno(), "user.fixture", b"no")
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        native.fsetxattr.assert_not_called()
        self.assertEqual(source.read_bytes(), b"source bytes")

    def test_native_attribute_setter_accepts_only_reviewed_owner(self):
        target = self.base / "restored-owner"
        target.write_bytes(b"restored bytes")
        access = write_access.review_targets(
            [{"path": str(target), "kind": "file", "role": "restore"}]
        )
        native = mock.Mock()
        native.fsetxattr.return_value = 0
        with target.open("rb") as descriptor, mock.patch("ctypes.CDLL", return_value=native):
            with write_access.authorized_scope(access, access["approval"]):
                with recovery.native_write_scope(write_access.require_write):
                    recovery._set_apple_attribute(descriptor.fileno(), "user.fixture", b"yes")
        native.fsetxattr.assert_called_once()

    def test_native_publication_checks_both_endpoints_before_calling_libc(self):
        source = self.workspace / "owned-partial"
        source.write_bytes(b"owned bytes")
        destination = self.source / "unapproved-output"
        access = write_access.review_targets([{"path": str(self.workspace), "role": "workspace"}])
        with mock.patch("ctypes.CDLL") as native:
            with write_access.authorized_scope(access, access["approval"]):
                with recovery.native_write_scope(write_access.require_write):
                    with self.assertRaises(Problem) as caught:
                        recovery.publish_new(source, destination)
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        native.assert_not_called()
        self.assertEqual(source.read_bytes(), b"owned bytes")
        self.assertFalse(destination.exists())


class RebindDescriptorWriteScopeTests(Fixture):
    setup_set = rebind_fixtures.BuildRebindTests.setup_set
    review = rebind_fixtures.BuildRebindTests.review
    reconnect = rebind_fixtures.BuildRebindTests.reconnect
    pending = rebind_fixtures.BuildRebindTests.pending

    @unittest.skipUnless(os.name == "posix", "POSIX permits moving an open owned file")
    def test_relocated_open_candidate_is_not_written_outside_approved_staging(self):
        _, result, root = self.setup_set()
        _, journal = self.pending(result, root, before_marker=True)
        candidate = root / journal["candidate_file"]
        relocated = self.source / "relocated-open-candidate"
        original = os.fstat
        changed = []

        def observe(descriptor):
            value = original(descriptor)
            if not changed and candidate.exists():
                current = candidate.stat()
                if (current.st_dev, current.st_ino) == (value.st_dev, value.st_ino):
                    changed.append(True)

                    def replace():
                        candidate.rename(relocated)
                        candidate.write_bytes(b"replacement retained")

                    external_change(replace)
            return value

        with mock.patch.object(build_rebind.os, "fstat", side_effect=observe):
            with self.assertRaises(Problem) as caught:
                self.reconnect(result, root)
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertTrue(changed)
        self.assertEqual(relocated.read_bytes(), b"")
        self.assertEqual(candidate.read_bytes(), b"replacement retained")
