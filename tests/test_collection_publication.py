"""Modeled FAT publication identities; native image gates test the real driver."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
import test_collection_restore
from archivist import collection_restore, recovery
from archivist.util import Problem


class CollectionPublicationTests(Fixture):
    prepare_sets = test_collection_restore.CollectionRestoreTests.prepare_sets
    run_restore = test_collection_restore.CollectionRestoreTests.run_restore

    @contextlib.contextmanager
    def moving_ids(self):
        original = collection_restore.root_identity

        def observed(path):
            value = original(path)
            if path.name in ("data", "restored") or ".archivist-restore-" in path.name:
                value = {**value, "inode": value["inode"] + ":" + path.name}
            return value

        with mock.patch.object(collection_restore, "root_identity", observed), mock.patch.object(
            collection_restore,
            "_publication_identity_mode",
            return_value="windows-fat-anchors-v1",
            create=True,
        ):
            yield

    def test_directory_identifier_changes_across_both_publications(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore([self.sets[0]])
            self.assertEqual(first["state"], "WAITING_MEDIA")
            marker = (Path(first["session"]) / "SESSION.json").read_bytes()
            completed, _ = self.run_restore([self.sets[1]], session=first["session"])
            self.assertEqual(completed["state"], "RESTORED_VERIFIED")
            repeated, _ = self.run_restore([], session=first["session"])
            self.assertEqual(repeated["state"], "RESTORED_VERIFIED")
            self.assertEqual((Path(first["session"]) / "SESSION.json").read_bytes(), marker)

    def test_changed_session_anchor_cannot_rebind_a_copied_session(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore([self.sets[0]])
            session = Path(first["session"])
            original = session.with_name(session.name + "-original")
            session.rename(original)
            shutil.copytree(original, session)
            with self.assertRaises(Problem) as error:
                self.run_restore([self.sets[1]], session=session)
            self.assertEqual(error.exception.code, "RESTORE_SESSION")
            self.assertFalse(self.output.exists())

    def test_changed_published_anchor_does_not_adopt_same_bytes(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore()
            original = self.output.with_name("original-output")
            self.output.rename(original)
            shutil.copytree(original, self.output)
            with self.assertRaises(Problem) as error:
                self.run_restore([], session=first["session"])
            self.assertEqual(error.exception.code, "RESTORE_OUTPUT")
            self.assertEqual(
                sorted(path.read_bytes() for path in self.output.rglob("*.txt")),
                sorted(path.read_bytes() for path in original.rglob("*.txt")),
            )

    def test_foreign_publication_record_is_retained_and_refused(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore([self.sets[0]])
            record = Path(first["session"]) / "PUBLICATION.json"
            record.write_text('{"format":"foreign"}\n')
            with self.assertRaises(recovery.RecoveryError):
                self.run_restore([self.sets[1]], session=first["session"])
            self.assertEqual(record.read_text(), '{"format":"foreign"}\n')
            self.assertFalse(self.output.exists())

    def test_unrelated_filesystem_cannot_use_fat_identity_exception(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore([self.sets[0]])
        with mock.patch.object(collection_restore, "_publication_identity_mode", return_value=None):
            with self.assertRaises(Problem) as error:
                self.run_restore([self.sets[1]], session=first["session"])
            self.assertEqual(error.exception.code, "RESTORE_SESSION")

    def test_missing_session_anchor_is_not_recreated(self):
        self.prepare_sets()
        with self.moving_ids():
            first, _ = self.run_restore([self.sets[0]])
            work = Path(first["session"]) / "work"
            work.rename(work.with_name("retained-work"))
            with self.assertRaises(Problem) as error:
                self.run_restore([self.sets[1]], session=first["session"])
            self.assertEqual(error.exception.code, "RESTORE_SESSION")
            self.assertFalse(work.exists())

    def test_empty_source_uses_its_explicit_source_directory_anchor(self):
        self.sets = [Path(self.build()["path"])]
        self.output = self.base / "restored"
        with self.moving_ids():
            first, _ = self.run_restore()
            self.assertEqual(first["state"], "RESTORED_VERIFIED")
            children = list(self.output.iterdir())
            self.assertEqual(len(children), 1)
            self.assertTrue(children[0].is_dir())
            self.assertEqual(list(children[0].iterdir()), [])

    def test_truly_empty_tree_cannot_claim_a_publication_anchor(self):
        empty = self.base / "empty"
        empty.mkdir()
        with self.assertRaises(Problem) as error:
            collection_restore._child_anchors(empty, ())
        self.assertEqual(error.exception.code, "RESTORE_PUBLICATION_IDENTITY")

    def crash_publication(self, final):
        self.prepare_sets()
        with self.moving_ids():
            args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
            review = self.app.call("preflight_collection_restore", args)
            arguments = self.base / "publication-args.json"
            arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
            script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import collection_restore, recovery
original_id = collection_restore.root_identity
def moving_id(path):
    value = original_id(path)
    if path.name in ('data', 'restored') or '.archivist-restore-' in path.name:
        value = dict(value, inode=value['inode'] + ':' + path.name)
    return value
collection_restore.root_identity = moving_id
collection_restore._publication_identity_mode = lambda path: 'windows-fat-anchors-v1'
original = recovery.publish_new
def crash(source, destination):
    original(source, destination)
    if Path(destination).resolve() == Path(sys.argv[3]).resolve():
        os._exit(53)
recovery.publish_new = crash
app = Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
            process = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    script,
                    str(self.workspace),
                    str(arguments),
                    str(self.output) if final else review["session"],
                ],
                cwd=str(ROOT),
                env=dict(os.environ, PYTHONPATH=str(ROOT)),
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(process.returncode, 53, process.stderr)
            result, _ = self.run_restore(session=review["session"])
            self.assertEqual(result["state"], "RESTORED_VERIFIED")

    def test_process_death_after_session_rename_reconciles_changed_id(self):
        self.crash_publication(False)

    def test_process_death_after_output_rename_reconciles_changed_id(self):
        self.crash_publication(True)
