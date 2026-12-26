"""Scratch descriptors stay linked to explicit authority on the Python floor."""

import contextvars
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest import mock

from test_core import Fixture
from archivist import recovery, write_access
from archivist.store import Store
from archivist.traversal import DirectoryFrontier
from archivist.util import Problem


class ScratchFileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-scratch-test-")
        self.root = Path(self.temporary.name).resolve()
        self.scratch = self.root / "approved"
        self.other = self.root / "unapproved"
        self.scratch.mkdir()
        self.other.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def scope(self, targets=None):
        targets = (
            targets if targets is not None else [{"path": str(self.scratch), "role": "scratch"}]
        )
        review = write_access.review_targets(targets)
        return write_access.authorized_scope(review, review["approval"])

    def test_database_cache_follows_approved_scope_and_resets_for_independent_reader(self):
        cache = mock.Mock()
        with self.scope():
            with recovery.scratch_scope(self.scratch, cache=cache):
                with recovery.scratch_scope(self.scratch), recovery.temporary_database() as db:
                    cache.assert_called_once_with(db)
                    self.assertEqual(db.execute("PRAGMA temp_store").fetchone()[0], 2)
            with recovery.scratch_scope(self.scratch), recovery.temporary_database() as db:
                self.assertEqual(db.execute("SELECT 1").fetchone(), (1,))
                cache.assert_called_once()
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_database_setup_error_survives_close_failure_and_removes_directory(self):
        primary = recovery.sqlite3.OperationalError("setup failed")
        connection = mock.Mock()
        connection.close.side_effect = OSError("close failed")
        configure = mock.Mock(side_effect=primary)
        with self.scope(), recovery.scratch_scope(self.scratch, cache=configure):
            with mock.patch.object(recovery.sqlite3, "connect", return_value=connection):
                with self.assertRaises(type(primary)) as caught:
                    with recovery.temporary_database():
                        self.fail("setup failed")
                self.assertIs(caught.exception, primary)
                self.assertEqual(primary.scratch_cleanup_errors, ["close failed"])
                connection.close.assert_called_once_with()
                with self.assertRaisesRegex(OSError, "close failed"):
                    with recovery.temporary_database(cache=lambda db: None):
                        pass
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_named_file_keeps_identity_when_wrapping_descriptor_and_removes_after_close(self):
        with self.scope(), recovery.scratch_scope(self.scratch):
            with recovery.temporary_file() as stream:
                path = Path(stream.name)
                self.assertEqual(path.parent, self.scratch)
                self.assertTrue(path.is_file())
                # Python 3.8/3.9 tempfile wrappers open the integer descriptor
                # after creation. This must succeed only while its name and
                # current reviewed directory still identify that open object.
                with os.fdopen(stream.fileno(), "r+b", closefd=False) as wrapped:
                    wrapped.write(b"owned scratch")
                    wrapped.flush()
                stream.seek(0)
                self.assertEqual(stream.read(), b"owned scratch")
                self.assertEqual(path.read_bytes(), b"owned scratch")
            self.assertTrue(stream.closed)
            self.assertFalse(path.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(list(self.other.iterdir()), [])

    def test_single_stream_cleanup_survives_abrupt_exit_under_the_same_write_guard(self):
        with self.scope(), recovery.scratch_scope(self.other):
            with self.assertRaises(Problem) as denied:
                with recovery.temporary_file(discard_on_close=True):
                    self.fail("No write allowance for this location")
            self.assertEqual(denied.exception.code, "WRITE_ACCESS_REQUIRED")
        with self.scope(), recovery.scratch_scope(self.scratch):
            with recovery.temporary_file(discard_on_close=True) as stream:
                if os.name != "nt":
                    self.assertFalse(Path(stream.name).exists())
                    self.assertEqual(os.fstat(stream.fileno()).st_nlink, 0)
                stream.write(b"payload")
                stream.seek(0)
                self.assertEqual(stream.read(), b"payload")
            self.assertTrue(stream.closed)
        program = """
import os
import sys
from pathlib import Path
from archivist import recovery, write_access
root = Path(sys.argv[1])
review = write_access.review_targets([dict(path=str(root), role="scratch")])
with write_access.authorized_scope(review, review["approval"]), recovery.scratch_scope(root):
    with recovery.temporary_file(discard_on_close=True) as stream:
        stream.write(b"payload" * 8192)
        stream.flush()
        os.fsync(stream.fileno())
        os._exit(71)
"""
        result = subprocess.run(
            [sys.executable, "-c", program, str(self.scratch)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 71, result.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(list(self.other.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "Windows requests deletion when opening the handle")
    def test_cannot_cache_payload_if_initial_unlink_is_refused(self):
        with self.scope(), recovery.scratch_scope(self.scratch):
            with mock.patch.object(Path, "unlink", side_effect=OSError("cannot detach")):
                with self.assertRaisesRegex(OSError, "cannot detach"):
                    with recovery.temporary_file(discard_on_close=True):
                        self.fail("Never write decoded bytes to linked scratch")
        self.assertEqual([p.stat().st_size for p in self.scratch.iterdir()], [0])

    def test_missing_scratch_does_not_fall_back_to_environment_temp(self):
        def attempt():
            with self.scope(), recovery.temporary_file():
                self.fail("Missing scratch context was accepted")

        with mock.patch.object(tempfile, "tempdir", str(self.other)):
            with self.assertRaises(recovery.RecoveryError):
                contextvars.Context().run(attempt)
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(list(self.other.iterdir()), [])

    def test_selecting_an_unapproved_scratch_directory_does_not_grant_write_access(self):
        with self.scope(), recovery.scratch_scope(self.other):
            with self.assertRaises(Problem) as caught:
                with recovery.temporary_file():
                    self.fail("Scratch assignment bypassed write approval")
            self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertEqual(list(self.other.iterdir()), [])

    def test_closed_scope_does_not_cache_scratch_or_descriptor_authority(self):
        with self.scope(), recovery.scratch_scope(self.scratch):
            with recovery.temporary_file() as first:
                first.write(b"first scope")
        with self.scope([]), recovery.scratch_scope(self.scratch):
            with self.assertRaises(Problem) as caught:
                with recovery.temporary_file():
                    self.fail("An expired scratch grant was reused")
            self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertTrue(first.closed)
        self.assertEqual(list(self.scratch.iterdir()), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux deleted-descriptor identity")
    def test_deleted_descriptor_remains_unapproved(self):
        path = self.scratch / "unlinked"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        path.unlink()
        try:
            with self.scope(), self.assertRaises(Problem) as caught:
                os.fdopen(descriptor, "w+b", closefd=False)
            self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        finally:
            os.close(descriptor)

    def test_cleanup_failure_preserves_the_primary_failure(self):
        primary = RuntimeError("original operation failure")
        with self.scope(), recovery.scratch_scope(self.scratch):
            with self.assertRaises(RuntimeError) as caught:
                with mock.patch.object(
                    recovery.Path, "unlink", side_effect=OSError("cleanup failed")
                ):
                    with recovery.temporary_file() as stream:
                        path = Path(stream.name)
                        raise primary
            self.assertIs(caught.exception, primary)
            self.assertEqual(primary.scratch_cleanup_errors, ["cleanup failed"])
            self.assertTrue(stream.closed)
            self.assertTrue(path.is_file())
            path.unlink()

    def test_frontier_spills_only_into_its_assigned_workspace(self):
        paths = [self.other / ("directory-" + str(index)) for index in range(10)]
        with self.scope(), recovery.scratch_scope(self.other):
            with DirectoryFrontier(self.scratch, memory_bytes=64) as frontier:
                for path in paths:
                    frontier.append(path)
                self.assertTrue(frontier.spilled)
                temporary = Path(frontier.stream.name)
                self.assertEqual(temporary.parent, self.scratch)
                self.assertTrue(temporary.is_file())
                self.assertEqual([frontier.pop() for _ in paths], list(reversed(paths)))
            self.assertFalse(temporary.exists())
        self.assertEqual(list(self.other.iterdir()), [])


class ScanControlFailureTests(Fixture):
    def test_frontier_authority_failures_do_not_become_source_entry_issues(self):
        self.file("directory/data", b"must remain required membership")
        original = DirectoryFrontier.append
        for code in (
            "WRITE_ACCESS_REQUIRED",
            "WORKSPACE_APPROVAL_REQUIRED",
            "SCAN_FRONTIER",
            "CANCELLED",
        ):
            with self.subTest(code=code):
                failure = Problem(code, "Injected frontier control failure")

                def failing(frontier, path):
                    if Path(path) != self.source:
                        raise failure
                    return original(frontier, path)

                with mock.patch.object(DirectoryFrontier, "append", new=failing):
                    with self.assertRaises(Problem) as caught:
                        self.scan()
                    self.assertIs(caught.exception, failure)
                with Store(self.workspace) as store:
                    self.assertEqual(
                        store.db.execute(
                            "SELECT COUNT(*) FROM snapshots WHERE state != 'FAILED'"
                        ).fetchone()[0],
                        0,
                    )
                    self.assertEqual(
                        store.db.execute(
                            "SELECT COUNT(*) FROM issues WHERE code='ENTRY_ERROR'"
                        ).fetchone()[0],
                        0,
                    )
