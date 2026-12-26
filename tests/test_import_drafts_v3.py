"""Unpublished workspace ownership, cleanup and retention boundaries."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from unittest import TestCase, mock, skipIf

from archivist import evidence, recovery, workspace_budget
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class WorkspaceDraftTests(TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.base = Path(home.name).resolve()
        self.target = self.base / "copy"
        scope = recovery.scratch_scope(self.base)
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)

    def pending(self):
        return list(self.base.glob(".copy.partial-*"))

    def test_cancelled_export_reclaims_only_this_attempt_even_in_final_hash(self):
        old = self.base / ".copy.partial-earlier"
        old.write_bytes(b"unrelated")
        with Store.in_memory(8 * 1024**2) as store:
            for phase in (
                "Compress evidence",
                "Check compressed project",
                "Hash compressed project",
            ):
                progress = Progress()
                progress.control_poll = lambda: "CANCEL" if progress.name == phase else None
                with self.subTest(phase=phase), self.assertRaises(Problem) as stopped:
                    evidence.export_workspace(store, self.target, progress, control_root=self.base)
                self.assertEqual(stopped.exception.code, "CANCELLED")
                self.assertFalse(self.target.exists())
                self.assertEqual(self.pending(), [old])
            self.assertEqual(old.read_bytes(), b"unrelated")
            self.assertTrue(
                evidence.export_workspace(store, self.target, Progress(), control_root=self.base)[
                    "readback"
                ]
            )

    def test_cancelled_scratch_save_reclaims_both_uncompressed_and_compressed_drafts(self):
        # Exercise the backup path even when this interpreter can serialize.
        progress = Progress()
        progress.control_poll = lambda: "CANCEL" if progress.name == "Compress evidence" else None
        with Store.in_memory(8 * 1024**2) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ), self.assertRaises(Problem) as stopped:
            evidence.export_workspace(store, self.target, progress, control_root=self.base)
        self.assertEqual(stopped.exception.code, "CANCELLED")
        self.assertEqual(list(self.base.iterdir()), [])

    @skipIf(os.name != "posix", "POSIX open-file lifetime")
    def test_process_death_during_compression_releases_only_current_snapshot(self):
        if not evidence._can_unlink_open_image(self.base):
            self.skipTest("Scratch uses the named fallback")
        prior = self.base / ".ap20-export-earlier"
        prior.mkdir()
        unrelated = prior / "workspace.sqlite"
        unrelated.write_bytes(b"keep me")
        script = """
import os, sys
from pathlib import Path
from archivist import evidence, recovery
from archivist.progress import Progress
from archivist.store import Store
evidence.AUTO_RAM_IMAGE_BYTES = 0
with recovery.scratch_scope(Path(sys.argv[1])), Store.in_memory(8 << 20) as store:
    with evidence._export_image(store, Progress()) as (_, chunks, kind):
        if kind == 'scratch' and next(iter(chunks)).startswith(b'SQLite format 3'):
            os._exit(57)
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.base)], timeout=60)
        self.assertEqual(result.returncode, 57)
        self.assertEqual(list(self.base.iterdir()), [prior])
        self.assertEqual(unrelated.read_bytes(), b"keep me")

    @skipIf(os.name != "posix", "POSIX open-file lifetime")
    def test_detached_snapshot_still_rejects_a_change_to_the_open_file(self):
        if not evidence._can_unlink_open_image(self.base):
            self.skipTest("Scratch uses the named fallback")
        snapshot = evidence._snapshot
        writers = []

        def retain_writer(db, path, *args, **kwargs):
            snapshot(db, path, *args, **kwargs)
            writers.append(path.open("r+b"))
            self.addCleanup(writers[-1].close)

        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ), mock.patch.object(evidence, "_snapshot", retain_writer), self.assertRaises(
            Problem
        ) as stopped:
            with evidence._export_image(store, Progress()) as (length, chunks, kind):
                self.assertFalse(list(self.base.iterdir()))
                self.assertEqual(sum(map(len, chunks)), length)
                writers[0].truncate(length - 1)
        self.assertEqual(stopped.exception.code, "EXPORT_IMAGE")

    def test_refused_early_unlink_falls_back_to_checked_named_image(self):
        unlink = Path.unlink
        attempts = []

        def deny_once(path, *args, **kwargs):
            if path.name == "workspace.sqlite":
                attempts.append(path)
                if len(attempts) == 1:
                    raise PermissionError("busy")
            return unlink(path, *args, **kwargs)

        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ), mock.patch.object(
            evidence, "_can_unlink_open_image", return_value=True
        ), mock.patch.object(Path, "unlink", deny_once):
            with evidence._export_image(store, Progress()) as (length, chunks, kind):
                self.assertEqual(kind, "scratch")
                self.assertTrue(attempts[0].exists())
                self.assertEqual(sum(map(len, chunks)), length)
        self.assertEqual(len(attempts), 2)
        self.assertFalse(list(self.base.iterdir()))

    def test_do_not_detach_a_snapshot_with_unexpected_neighbour(self):
        def interfere(root):
            (root / "foreign").write_bytes(b"unrelated")
            return True

        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ), mock.patch.object(evidence, "_can_unlink_open_image", interfere), self.assertRaises(
            Problem
        ) as stopped, evidence._export_image(store, Progress()):
            self.fail("An altered scratch directory cannot be detached")
        self.assertEqual(stopped.exception.code, "EXPORT_IMAGE")
        (draft,) = self.base.iterdir()
        self.assertTrue((draft / "workspace.sqlite").exists())
        self.assertEqual((draft / "foreign").read_bytes(), b"unrelated")

    @mock.patch.object(evidence, "_can_unlink_open_image", return_value=False)
    def test_unexpected_scratch_content_is_retained_on_success_or_cancellation(self, _):
        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ):
            for cancel in (False, True):
                with self.subTest(cancel=cancel), self.assertRaises(Problem) as stopped:
                    with evidence._export_image(store, Progress()) as (_, chunks, kind):
                        self.assertEqual(kind, "scratch")
                        directory = next(
                            d
                            for d in self.base.glob(".ap20-export-*")
                            if not (d / "foreign").exists()
                        )
                        other = directory / "foreign"
                        other.write_bytes(b"not owned")
                        if cancel:
                            raise Problem("CANCELLED", "stop")
                        self.assertGreater(sum(map(len, chunks)), 0)
                self.assertEqual(stopped.exception.code, "CANCELLED" if cancel else "EXPORT_IMAGE")
                self.assertEqual(other.read_bytes(), b"not owned")
                self.assertTrue((directory / "workspace.sqlite").exists())

    def test_export_checks_transfer_ceiling_before_snapshot_and_delayed_flush_before_publish(self):
        with Store.in_memory(8 * 1024**2) as store:
            with mock.patch.object(evidence, "MAX_DATABASE", 1), mock.patch.object(
                evidence, "_snapshot", side_effect=AssertionError
            ), mock.patch.object(evidence, "_try_image", side_effect=AssertionError):
                with self.assertRaises(Problem) as refused:
                    evidence.export_workspace(
                        store, self.target, Progress(), control_root=self.base
                    )
                self.assertEqual(refused.exception.code, "BUNDLE_SIZE")
            with mock.patch.object(evidence.os, "fsync", side_effect=OSError("delayed failure")):
                with self.assertRaisesRegex(OSError, "delayed failure"):
                    evidence.export_workspace(
                        store, self.target, Progress(), control_root=self.base
                    )
        self.assertFalse(self.target.exists())
        self.assertEqual(self.pending(), [])

    @skipIf(os.name == "nt", "Windows locks an open file against rename")
    def test_replaced_and_linked_exports_are_never_published_or_reclaimed(self):
        for kind in ("replaced", "linked"):
            draft = self.base / kind
            other = self.base / (kind + ".other")
            with self.subTest(kind=kind), self.assertRaises(Problem) as refused:
                with evidence.draft_file(draft, changed="EXPORT_CHANGED") as stream:
                    stream.write(b"original")
                    if kind == "replaced":
                        draft.rename(other)
                        draft.write_bytes(b"other")
                    else:
                        os.link(draft, other)
            self.assertEqual(refused.exception.code, "EXPORT_CHANGED")
            self.assertEqual(other.read_bytes(), b"original")
            self.assertEqual(draft.read_bytes(), b"other" if kind == "replaced" else b"original")

    def test_second_flush_error_still_reclaims_a_closed_draft(self):
        path = self.base / "draft"
        stream = path.open("x+b")
        wrapper = mock.Mock(wraps=stream)

        def close():
            stream.close()
            wrapper.closed = stream.closed
            raise OSError("flush failed again")

        wrapper.close.side_effect = close
        with mock.patch.object(Path, "open", return_value=wrapper):
            with self.assertRaisesRegex(OSError, "primary"):
                with evidence.draft_file(path, changed="EXPORT_CHANGED"):
                    raise OSError("primary")
        self.assertTrue(stream.closed)
        self.assertFalse(path.exists())

    def test_uncertain_export_and_cleanup_failures_preserve_the_primary_outcome(self):
        with mock.patch.object(Path, "unlink", side_effect=OSError("secondary")):
            with self.assertRaisesRegex(OSError, "primary"):
                with evidence.draft_file(self.base / "failed", changed="EXPORT_CHANGED"):
                    raise OSError("primary")
        self.assertTrue((self.base / "failed").exists())

        def after(source, target):
            source.rename(target)
            raise OSError("lost acknowledgement")

        with Store.in_memory(8 * 1024**2) as store, mock.patch.object(
            evidence, "publish_new", after
        ):
            with self.assertRaisesRegex(OSError, "lost acknowledgement"):
                evidence.export_workspace(store, self.target, Progress(), control_root=self.base)
        with evidence.zipfile.ZipFile(self.target) as archive:
            self.assertEqual(evidence.project_header(archive)["format"], "AP2/12")
        self.assertEqual(self.pending(), [])

    @mock.patch("archivist.claim_ledger.host", None)
    def test_scratch_and_workspace_share_capacity_before_sqlite_backup(self):
        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ):
            size = evidence.database_bytes(store.db)
            with mock.patch.object(
                workspace_budget, "available", return_value=2 * size - 1
            ), workspace_budget.pending_write(self.base) as competing:
                competing(size)
                with self.assertRaises(Problem) as caught:
                    evidence.export_workspace(
                        store, self.target, Progress(), control_root=self.base
                    )
                self.assertEqual(caught.exception.code, "EXPORT_SPACE")
                self.assertFalse(list(self.base.iterdir()))
            self.assertFalse(workspace_budget.disk_claims._totals)
            self.assertTrue(
                evidence.export_workspace(store, self.target, Progress(), control_root=self.base)[
                    "readback"
                ]
            )

    @staticmethod
    def many_sources(store):
        store.db.executemany(
            "INSERT INTO sources VALUES(?,?,?,?,?)",
            (
                (f"s{i}", "Data", f"offline-{i}", json.dumps({"volume": i}), "2026")
                for i in range(2053)
            ),
        )
        store.db.commit()

    def test_cancel_while_checking_offline_sources_precedes_output_creation(self):
        with Store.in_memory(8 << 20) as store:
            self.many_sources(store)
            progress = Progress()
            checks = 0

            def stop():
                nonlocal checks
                checks += 1
                if checks == 4:
                    return "CANCEL"

            progress.control_poll = stop
            target = self.base / "new" / "save.ap2"
            with self.assertRaises(Problem) as caught:
                evidence.export_workspace(store, target, progress, control_root=self.base)
            self.assertEqual(caught.exception.code, "CANCELLED")
            self.assertFalse(target.parent.exists())

    def test_cancel_inside_import_validation_and_unbinding_discards_only_own_copy(self):
        previous = self.base / ".copy.partial-earlier"
        previous.mkdir()
        with Store.in_memory(8 << 20) as store:
            self.many_sources(store)
            for phase in ("Check imported workspace", "Detach imported devices"):
                progress = Progress()
                progress.control_poll = lambda: "CANCEL" if progress.name == phase else None
                with self.subTest(phase=phase):
                    with self.assertRaises(Problem) as stopped:
                        evidence.import_workspace(None, self.target, progress, retained=store)
                    self.assertEqual(stopped.exception.code, "CANCELLED")
                    self.assertFalse(self.target.exists())
                    self.assertEqual(self.pending(), [previous])
            evidence.import_workspace(None, self.target, Progress(), retained=store)
            db = evidence.readonly(self.target / "workspace.sqlite")
            try:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sources").fetchone()[0], 2053)
                for ident, raw in db.execute("SELECT id,identity FROM sources"):
                    self.assertEqual(json.loads(raw), {"volume": int(ident[1:]), "unbound": True})
            finally:
                db.close()
            for ident, raw in store.db.execute("SELECT id,identity FROM sources"):
                self.assertEqual(json.loads(raw), {"volume": int(ident[1:])})

    def test_output_exhaustion_after_snapshot_preserves_prior_files_and_frees_claims(self):
        old = self.base / "old.ap2"
        old.write_bytes(b"keep")
        original = workspace_budget.available

        def free(root):
            return 10 if root == self.base else original(root)

        with Store.in_memory(8 << 20) as store, mock.patch.object(
            evidence, "AUTO_RAM_IMAGE_BYTES", 0
        ), mock.patch.object(workspace_budget, "available", free), self.assertRaises(
            Problem
        ) as caught:
            evidence.export_workspace(store, self.target, Progress(), control_root=self.base)
        self.assertEqual(caught.exception.code, "EXPORT_SPACE")
        self.assertFalse(workspace_budget.disk_claims._totals)
        self.assertEqual(list(self.base.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b"keep")

    def test_no_space_or_cancel_after_backup_leaves_no_expanded_copy(self):
        with Store.in_memory(8 * 1024**2) as store:
            with mock.patch("archivist.workspace_budget.available", return_value=0):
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
