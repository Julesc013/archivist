"""Rebase only known reconnect states, preserving every superseded intent."""

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import test_build_rebind as fixtures
from test_core import Fixture, ROOT
from archivist import build_rebind
from archivist.util import Problem, hash_file, json_read


class RebindRecoveryTests(Fixture):
    setup_set = fixtures.BuildRebindTests.setup_set
    contents = fixtures.BuildRebindTests.contents
    review = fixtures.BuildRebindTests.review
    reconnect = fixtures.BuildRebindTests.reconnect
    pending = fixtures.BuildRebindTests.pending

    def moved_pending(self, before_marker=False):
        _, result, root = self.setup_set()
        path, journal = self.pending(result, root, before_marker=before_marker)
        moved = self.base / "third-attachment" / "set"
        moved.parent.mkdir()
        root.rename(moved)
        return result, moved, path, journal

    def recovery_review(self, result, root):
        return self.app.call(
            "preflight_rebase_rebind", {"build_id": result["build_id"], "path": str(root)}
        )

    def recover(self, result, root, review=None):
        review = review or self.recovery_review(result, root)
        return self.app.call(
            "rebase_rebind",
            {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]},
        )

    def test_changed_location_requires_recovery_and_preserves_full_previous_journal(self):
        result, root, path, journal = self.moved_pending()
        before = self.contents(root)
        with self.assertRaises(Problem):
            self.review(result, root)
        with mock.patch.object(build_rebind.recovery, "run") as readback:
            review = self.recovery_review(result, root)
        readback.assert_not_called()
        self.assertEqual(self.contents(root), before)
        completed = self.recover(result, root, review)
        retained = completed["superseded_transaction"]
        self.assertEqual(hash_file(Path(retained["path"])), retained["sha256"])
        self.assertEqual(json_read(Path(retained["path"]))["journal"], journal)
        self.assertFalse(path.exists())
        after = self.contents(root)
        before.pop("BUILD.json")
        after.pop("BUILD.json")
        self.assertEqual(after, before)
        self.assertEqual(Path(self.app.call("builds")[0]["path"]), root)

    def test_owned_partial_candidate_is_retained_before_removal(self):
        result, root, _, journal = self.moved_pending(before_marker=True)
        candidate = root / journal["candidate_file"]
        data = build_rebind._marker_bytes(journal["new_marker"])[:37]
        candidate.write_bytes(data)
        completed = self.recover(result, root)
        history = json_read(Path(completed["superseded_transaction"]["path"]))
        self.assertEqual(bytes.fromhex(history["candidate_hex"]), data)
        self.assertFalse(candidate.exists())

    def test_rebase_has_no_authority_for_foreign_candidate_or_changed_record(self):
        result, root, path, journal = self.moved_pending(before_marker=True)
        candidate = root / journal["candidate_file"]
        candidate.write_bytes(b"foreign")
        with self.assertRaises(Problem):
            self.recovery_review(result, root)
        self.assertEqual(candidate.read_bytes(), b"foreign")
        self.assertEqual(json_read(path), journal)

    def test_stale_approval_cannot_write_or_retire_evidence(self):
        result, root, path, journal = self.moved_pending(before_marker=True)
        review = self.recovery_review(result, root)
        candidate = root / journal["candidate_file"]
        candidate.write_bytes(build_rebind._marker_bytes(journal["new_marker"])[:13])
        self.assert_problem(
            "APPROVAL",
            "rebase_rebind",
            {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]},
        )
        self.assertEqual(json_read(path), journal)
        self.assertEqual(list(self.workspace.glob("rebind-history-*")), [])

    def test_history_flush_failure_preserves_old_journal_and_candidate(self):
        result, root, path, journal = self.moved_pending(before_marker=True)
        candidate = root / journal["candidate_file"]
        candidate.write_bytes(build_rebind._marker_bytes(journal["new_marker"])[:19])
        original = build_rebind.fsync_dir
        failure = OSError("injected retained-history fence failure")

        def fail_history(folder):
            if folder == self.workspace and list(folder.glob("rebind-history-*.json")):
                raise failure
            return original(folder)

        with mock.patch.object(build_rebind, "fsync_dir", fail_history):
            with self.assertRaises(OSError) as caught:
                self.recover(result, root)
        self.assertIs(caught.exception, failure)
        self.assertTrue(candidate.exists())
        self.assertEqual(json_read(path), journal)
        self.assertEqual(self.recover(result, root)["state"], "STAGING_REBOUND")

    def test_new_journal_interruption_continues_with_ordinary_review(self):
        result, root, path, old = self.moved_pending()
        with mock.patch.object(build_rebind, "_replace_marker", side_effect=OSError("stop")):
            with self.assertRaises(OSError):
                self.recover(result, root)
        new = json_read(path)
        self.assertNotEqual(new["id"], old["id"])
        self.assertEqual(new["path"], str(root))
        self.assertEqual(self.reconnect(result, root)["state"], "STAGING_REBOUND")
        self.assertFalse(path.exists())

    def test_process_death_after_rebased_marker_has_explicit_safe_retry(self):
        result, root, path, _ = self.moved_pending()
        review = self.recovery_review(result, root)
        script = """
import json,os,sys
sys.path.insert(0, sys.argv[1])
import archivist
from archivist.application import Application
from archivist import build_rebind
build_rebind._update_record = lambda *a, **k: os._exit(74)
Application(sys.argv[2], workspace_approval=Application.review_workspace(sys.argv[2])["approval"]).call('rebase_rebind', json.loads(sys.argv[3]))
"""
        args = {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]}
        child = subprocess.run(
            [sys.executable, "-c", script, str(ROOT), str(self.workspace), json.dumps(args)],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 74, child.stderr.decode(errors="replace"))
        self.assertTrue(path.exists())
        self.assertEqual(self.reconnect(result, root)["state"], "STAGING_REBOUND")

    def test_cli_recovers_same_backend_transition(self):
        result, root, _, _ = self.moved_pending()
        child = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--quiet",
                "build-rebind-recover",
                result["build_id"],
                "--path",
                str(root),
                "--yes",
            ],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 0, child.stderr.decode(errors="replace"))
        self.assertEqual(json.loads(child.stdout)["state"], "STAGING_REBOUND")

    def test_recovery_requires_a_real_pending_transaction(self):
        _, result, root = self.setup_set()
        self.assert_problem(
            "BUILD_REBIND_JOURNAL",
            "preflight_rebase_rebind",
            {"build_id": result["build_id"], "path": str(root)},
        )
