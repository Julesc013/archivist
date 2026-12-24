"""Unpublished workspace ownership, cleanup and retention boundaries."""

import os
from pathlib import Path
import stat
import tempfile
from unittest import TestCase, mock, skipIf

from archivist import evidence
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class WorkspaceDraftTests(TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.base = Path(home.name).resolve()
        self.target = self.base / "copy"

    def pending(self):
        return list(self.base.glob(".copy.partial-*"))

    def test_no_space_or_cancel_after_backup_leaves_no_expanded_copy(self):
        with Store.in_memory(8 * 1024**2) as store:
            with mock.patch.object(evidence.shutil, "disk_usage") as usage:
                usage.return_value.free = 0
                with self.assertRaises(Problem) as raised:
                    evidence.import_workspace(None, self.target, Progress(), retained=store)
                self.assertEqual(raised.exception.code, "IMPORT_SPACE")
                self.assertEqual(self.pending(), [])
            progress = Progress()

            def cancel():
                if self.pending() and (self.pending()[0] / "IMPORT.json").is_file():
                    progress.cancelled.set()

            progress.control_poll = cancel
            with self.assertRaises(Problem) as raised:
                evidence.import_workspace(None, self.target, progress, retained=store)
            self.assertEqual(raised.exception.code, "CANCELLED")
            self.assertEqual(self.pending(), [])
            self.assertFalse(self.target.exists())
            evidence.import_workspace(None, self.target, Progress(), retained=store)
        self.assertTrue((self.target / "IMPORT.json").is_file())

    def test_new_backup_needs_no_rollback_sidecar_and_preserves_existing_files(self):
        target = self.base / "empty.sqlite"
        with Store.in_memory(16 * 1024**2) as store:
            store.db.execute("CREATE TABLE fixture AS SELECT zeroblob(3145728) AS payload")
            store.db.commit()
            progress = Progress()
            updates = []

            def check_snapshot(done, path):
                self.assertEqual(path, "SQLite snapshot")
                self.assertEqual(list(self.base.iterdir()), [target])
                updates.append(done)

            progress.update = check_snapshot
            evidence._snapshot(store.db, target, progress)
            self.assertGreater(len(updates), 1)
            before = target.read_bytes()
            with self.assertRaises(Problem):
                evidence._snapshot(store.db, target, progress)
            self.assertEqual(target.read_bytes(), before)

    def test_bad_import_does_not_sweep_existing_partials(self):
        old = self.base / ".copy.partial-earlier"
        old.mkdir()
        data = old / "workspace.sqlite"
        data.write_bytes(b"keep me")
        bad = self.base / "project"
        bad.write_bytes(b"incomplete")
        with self.assertRaises(evidence.zipfile.BadZipFile):
            evidence.import_workspace(bad, self.target, Progress())
        self.assertEqual(self.pending(), [old])
        self.assertEqual(data.read_bytes(), b"keep me")

    def test_an_extra_file_prevents_publication_and_cleanup(self):
        with self.assertRaises(Problem) as raised:
            with evidence._import_draft(self.target) as (root, create, _):
                create("workspace.sqlite")
                if os.name != "nt":
                    self.assertFalse(stat.S_IMODE(root.stat().st_mode) & 0o077)
                (root / "unrelated").write_bytes(b"keep")
        self.assertEqual(raised.exception.code, "IMPORT_CHANGED")
        self.assertTrue((root / "workspace.sqlite").exists())
        self.assertEqual((root / "unrelated").read_bytes(), b"keep")

    @skipIf(os.name == "nt", "Windows locks an open file against rename")
    def test_replaced_file_or_directory_cannot_be_reclaimed(self):
        for directory in (False, True):
            with self.subTest(directory=directory), self.assertRaisesRegex(OSError, "primary"):
                with evidence._import_draft(self.target) as (root, create, _):
                    create("workspace.sqlite")
                    db = root / "workspace.sqlite"
                    if directory:
                        root.rename(self.base / "moved")
                        root.mkdir()
                    else:
                        db.rename(self.base / "old")
                    db.write_bytes(b"replacement")
                    raise OSError("primary")
            self.assertEqual(db.read_bytes(), b"replacement")

    def test_cleanup_failure_preserves_the_primary_error(self):
        with mock.patch.object(Path, "unlink", side_effect=OSError("secondary")):
            with self.assertRaisesRegex(OSError, "primary"):
                with evidence._import_draft(self.target) as (root, create, _):
                    create("workspace.sqlite")
                    raise OSError("primary")
        self.assertTrue((root / "workspace.sqlite").is_file())

    def test_uncertain_publication_never_removes_published_data(self):
        def after(source, target):
            source.rename(target)
            raise OSError("lost acknowledgement")

        with Store.in_memory(8 * 1024**2) as store, mock.patch.object(
            evidence, "publish_new", after
        ):
            with self.assertRaisesRegex(OSError, "lost acknowledgement"):
                evidence.import_workspace(None, self.target, Progress(), retained=store)
        self.assertTrue((self.target / "workspace.sqlite").is_file())
        self.assertTrue((self.target / "IMPORT.json").is_file())
        self.assertEqual(self.pending(), [])
