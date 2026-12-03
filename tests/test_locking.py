"""Lock ownership must not mutate links, special objects or substituted files."""

import os
from pathlib import Path
from unittest import mock

from test_core import Fixture
from archivist import util
from archivist.util import Problem, locked


class LockBoundaryTests(Fixture):
    def test_live_lock_refuses_second_owner_and_reopens_after_release(self):
        path = self.base / "ownership.lock"
        path.write_bytes(b"0-preserve-existing-lock-contents")
        before, identity = path.read_bytes(), util.root_identity(path)
        with locked(path):
            with self.assertRaises(Problem) as error:
                with locked(path):
                    self.fail("A second owner acquired the live lock")
            self.assertEqual(error.exception.code, "BUSY")
            self.assertEqual(util.root_identity(path), identity)
        # Windows enforces its byte-range lock against reads by a second handle.
        # Inspect contents after release while still proving live exclusion.
        self.assertEqual(path.read_bytes(), before)
        with locked(path):
            self.assertEqual(util.root_identity(path), identity)
        self.assertEqual(path.read_bytes(), before)

    def test_hardlinked_lock_is_rejected_before_modification(self):
        original = self.base / "unrelated"
        original.write_bytes(b"")
        path = self.base / "ownership.lock"
        try:
            os.link(original, path)
        except OSError as error:
            self.skipTest("Fixture hard links unavailable: " + str(error))
        with self.assertRaises(Problem) as error:
            with locked(path):
                self.fail("A hardlinked file became a lock")
        self.assertEqual(error.exception.code, "LOCK_TYPE")
        self.assertEqual(original.read_bytes(), b"")
        self.assertEqual(path.stat().st_ino, original.stat().st_ino)

    def test_symlinked_lock_parent_does_not_create_an_external_directory(self):
        external = self.base / "outside"
        external.mkdir()
        alias = self.base / "alias"
        try:
            alias.symlink_to(external, target_is_directory=True)
        except OSError as error:
            self.skipTest("Fixture symlinks unavailable: " + str(error))
        with self.assertRaises(Problem) as error:
            with locked(alias / "must-not-create" / "ownership.lock"):
                self.fail("A symlinked ancestor was accepted")
        self.assertEqual(error.exception.code, "LINK_PATH")
        self.assertFalse((external / "must-not-create").exists())

    def test_special_lock_is_refused_without_opening_it(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("This native host has no POSIX FIFO API")
        path = self.base / "ownership.lock"
        os.mkfifo(path)
        with mock.patch.object(util.os, "open", wraps=os.open) as opened:
            with self.assertRaises(Problem) as error:
                with locked(path):
                    self.fail("A FIFO became a lock")
        self.assertEqual(error.exception.code, "LOCK_TYPE")
        opened.assert_not_called()

    def test_replacement_between_open_and_acquisition_is_not_mutated(self):
        if os.name == "nt":
            self.skipTest("Windows open handles prohibit this POSIX unlink race fixture")
        paths = (
            self.base / "ownership.lock",
            Path(os.path.relpath(self.base)) / "relative-ownership.lock",
        )
        for path in paths:
            with self.subTest(path=path):
                path.touch()
                # Production expands protected macOS /var to /private/var and
                # makes relative paths absolute. The controlled fault injector
                # must match that same fixture, independent of its spelling.
                expected = path.resolve()
                original = os.open
                replacements = []

                def replace_after_open(candidate, flags, *args):
                    fd = original(candidate, flags, *args)
                    if Path(candidate).resolve() == expected:
                        path.unlink()
                        path.write_bytes(b"replacement must be preserved")
                        replacements.append(expected)
                    return fd

                with mock.patch.object(util.os, "open", side_effect=replace_after_open):
                    with self.assertRaises(Problem) as error:
                        with locked(path):
                            self.assertTrue(replacements, "The fault injector did not run")
                            self.fail("A substituted path was locked")
                self.assertEqual(replacements, [expected])
                self.assertIn(error.exception.code, ("LOCK_TYPE", "LOCK_CHANGED"))
                self.assertEqual(path.read_bytes(), b"replacement must be preserved")

    def test_unlock_failure_preserves_the_primary_body_failure(self):
        path = self.base / "ownership.lock"
        if os.name == "nt":
            import msvcrt

            module, name, release = msvcrt, "locking", msvcrt.LK_UNLCK
        else:
            import fcntl

            module, name, release = fcntl, "flock", fcntl.LOCK_UN
        original = getattr(module, name)

        def failed_release(fd, operation, *args):
            if operation == release:
                raise OSError("injected unlock failure")
            return original(fd, operation, *args)

        with mock.patch.object(module, name, side_effect=failed_release):
            with self.assertRaises(Problem) as error:
                with locked(path):
                    raise Problem("PRIMARY", "Original operation failure")
        self.assertEqual(error.exception.code, "PRIMARY")
        self.assertEqual(error.exception.detail["lock_cleanup_errors"][0]["step"], "unlock")
        with locked(path):
            pass

    def test_close_failure_is_reported_without_masking_the_body_failure(self):
        path = self.base / "ownership.lock"
        original = os.close

        def failed_close(fd):
            original(fd)
            raise OSError("injected close failure after the handle closed")

        with mock.patch.object(util.os, "close", side_effect=failed_close):
            with self.assertRaises(RuntimeError) as error:
                with locked(path):
                    raise RuntimeError("original body failure")
        self.assertEqual(str(error.exception), "original body failure")
        self.assertEqual(error.exception.lock_cleanup_errors[0]["step"], "close")

    def test_clean_body_with_cleanup_failure_does_not_claim_clean_release(self):
        path = self.base / "ownership.lock"
        original = os.close

        def failed_close(fd):
            original(fd)
            raise OSError("injected close failure after the handle closed")

        with mock.patch.object(util.os, "close", side_effect=failed_close):
            with self.assertRaises(Problem) as error:
                with locked(path):
                    pass
        self.assertEqual(error.exception.code, "LOCK_CLEANUP")
        self.assertEqual(error.exception.detail["errors"][0]["step"], "close")
        with locked(path):
            pass
