"""Owned multi-set restore, missing media and actual interruption boundaries."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from archivist.application import Application
from archivist import recovery
from archivist.progress import Progress
from archivist.jobs import Coordinator
from archivist.util import Problem, hash_file


class CollectionRestoreTests(Fixture):
    def prepare_sets(self):
        self.file("A/one.txt", b"source one")
        self.second = self.base / "second-source"
        self.second.mkdir()
        (self.second / "two.txt").write_bytes(b"source two")
        first_scan = self.scan()
        second_scan = self.app.call("scan", {"root": str(self.second), "backend": "filesystem"})
        plan = self.app.call(
            "plan",
            {
                "snapshots": [first_scan["snapshot_id"], second_scan["snapshot_id"]],
                "policy": {
                    "minimum": 0,
                    "target": 2_000_000,
                    "maximum": 4_000_000,
                    "codec": "none",
                },
            },
        )
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        self.sets = []
        for number, snapshot in enumerate((first_scan, second_scan)):
            output = self.base / ("set-" + str(number))
            chosen = [
                row["id"] for row in packages if row["snapshot_id"] == snapshot["snapshot_id"]
            ]
            args = {"plan_id": plan["id"], "output": str(output), "packages": chosen}
            args["approval"] = self.app.call("preflight_build", args)["approval"]
            self.app.call("build", args)
            self.sets.append(output)
        self.output = self.base / "restored"
        self.plan_record = plan
        return self.sets

    def run_restore(self, roots=None, session=None, app=None, progress=None, **options):
        app = app or self.app
        args = {
            "bundles": [str(root) for root in (self.sets if roots is None else roots)],
            "output": str(self.output),
            **options,
        }
        if session:
            args["session"] = str(session)
        review = app.call("preflight_collection_restore", args)
        result = app.call("collection_restore", {**args, "approval": review["approval"]}, progress)
        return result, review

    def test_two_disks_two_archive_sets_restore_without_source_or_old_workspace(self):
        self.prepare_sets()
        self.source.rename(self.base / "offline-source")
        self.second.rename(self.base / "offline-second")
        new_app = Application(self.base / "clean-workspace")
        result, review = self.run_restore(app=new_app)
        self.assertTrue(review["can_complete"])
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(result["scope"], "COMPLETE_PLAN")
        files = {path.name: path.read_bytes() for path in self.output.rglob("*") if path.is_file()}
        self.assertEqual(files, {"one.txt": b"source one", "two.txt": b"source two"})
        self.assertEqual(result["packages"], review["expected_packages"])

    def test_one_cartridge_at_a_time_keeps_verified_bytes_and_applies_directories_last(self):
        self.prepare_sets()
        waiting, first_review = self.run_restore([self.sets[0]])
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.assertFalse(self.output.exists())
        self.assertGreater(waiting["missing_packages"], 0)
        self.assertTrue(first_review["missing_package_ids"])
        session = Path(waiting["session"])
        file = next((session / "data").rglob("one.txt"))
        inode = file.stat().st_ino
        self.sets[0].rename(self.base / "detached-set")
        phases = []
        progress = Progress(lambda state: phases.append(state["phase"]))
        result, _ = self.run_restore([self.sets[1]], session, progress=progress)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        restored = next(self.output.rglob("one.txt"))
        self.assertEqual(restored.stat().st_ino, inode)
        self.assertEqual(restored.read_bytes(), b"source one")
        self.assertIn("Apply directory metadata last", phases)
        self.assertTrue(any(row.get("reused") for row in result["results"]))

    def test_mismatching_existing_owned_file_is_retained_and_never_overwritten(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        file = next((Path(waiting["session"]) / "data").rglob("one.txt"))
        file.write_bytes(b"manually changed")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_MEMBER_CHANGED")
        self.assertEqual(file.read_bytes(), b"manually changed")
        self.assertFalse(self.output.exists())

    def test_foreign_entry_in_private_session_is_retained_and_blocks_publication(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        foreign = Path(waiting["session"]) / "data" / "foreign.txt"
        foreign.write_bytes(b"keep")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_FOREIGN_ENTRY")
        self.assertEqual(foreign.read_bytes(), b"keep")
        self.assertFalse(self.output.exists())

    def test_final_path_cannot_be_an_arbitrary_existing_directory(self):
        self.prepare_sets()
        self.output.mkdir()
        file = self.output / "unrelated"
        file.write_bytes(b"keep")
        with self.assertRaises(Problem) as error:
            self.run_restore()
        self.assertEqual(error.exception.code, "RESTORE_OUTPUT")
        self.assertEqual(file.read_bytes(), b"keep")

    def test_different_immutable_plans_cannot_be_combined(self):
        self.prepare_sets()
        other_plan = self.plan()
        other = self.build(other_plan, output=str(self.base / "other-build"))
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[0], Path(other["path"])])
        self.assertEqual(error.exception.code, "COLLECTION_IDENTITY")
        self.assertFalse(self.output.exists())

    def test_duplicate_replica_roots_restore_each_package_once(self):
        self.prepare_sets()
        duplicate = self.base / "replica"
        shutil.copytree(self.sets[0], duplicate)
        result, review = self.run_restore([self.sets[0], duplicate, self.sets[1]])
        self.assertEqual(result["packages"], self.plan_record["counts"]["packages"])
        self.assertEqual(
            len(review["selected_package_ids"]), len(set(review["selected_package_ids"]))
        )

    def test_interrupted_member_is_not_published_and_explicit_retry_reuses_owned_session(self):
        self.file("large.bin", b"x" * (3 * 1024 * 1024))
        plan = self.plan(maximum=8 * 1024 * 1024, target=4 * 1024 * 1024)
        build = self.build(plan)
        self.sets = [Path(build["path"])]
        self.output = self.base / "restored"
        progress = Progress()
        progress.control_poll = lambda: (
            "CANCEL" if progress.name == "Restore" and progress.done > 0 else None
        )
        with self.assertRaises(Problem) as error:
            self.run_restore(progress=progress)
        self.assertEqual(error.exception.code, "CANCELLED")
        self.assertFalse(self.output.exists())
        sessions = list(self.base.glob(".restored.archivist-restore-*"))
        self.assertEqual(len(sessions), 1)
        self.assertTrue(list((sessions[0] / "work").glob("*.partial")))
        self.assertFalse(list((sessions[0] / "data").rglob("large.bin")))
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(
            hash_file(next(self.output.rglob("large.bin"))), hash_file(self.source / "large.bin")
        )

    def test_process_exit_after_verified_member_publication_recovers_owned_session(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "restore-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import recovery
original=recovery.verify_package
def crash(*args, **kwargs):
    result=original(*args, **kwargs)
    if kwargs.get('_transactional_work') is not None:
        os._exit(51)
    return result
recovery.verify_package=crash
app=Application(Path(sys.argv[1]))
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        crashed = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments)],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(crashed.returncode, 51, crashed.stderr)
        self.assertFalse(self.output.exists())
        before = {
            path.relative_to(Path(review["session"]) / "data").as_posix(): path.stat().st_ino
            for path in (Path(review["session"]) / "data").rglob("*")
            if path.is_file()
        }
        self.assertTrue(before)
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        for relative, inode in before.items():
            self.assertEqual((self.output / relative).stat().st_ino, inode)

    def test_initialization_process_death_keeps_retry_path_usable(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "initialize-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import collection_restore
original=collection_restore.atomic_json
def crash(path, value):
    original(path, value)
    if Path(path).name == 'SESSION.json':
        os._exit(52)
collection_restore.atomic_json=crash
app=Application(Path(sys.argv[1]))
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments)],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 52, result.stderr)
        self.assertFalse(Path(review["session"]).exists())
        leftovers = list(self.base.glob(".restored.archivist-restore-*.initializing-*"))
        self.assertEqual(len(leftovers), 1)
        self.assertTrue((leftovers[0] / "SESSION.json").is_file())
        saved = (leftovers[0] / "SESSION.json").read_bytes()
        restored, _ = self.run_restore()
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        self.assertEqual((leftovers[0] / "SESSION.json").read_bytes(), saved)

    def test_process_death_after_initialized_session_publication_resumes(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "initialized-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import recovery
original=recovery.publish_new
expected=Path(sys.argv[3]).resolve()
def crash(source, destination):
    original(source, destination)
    if Path(destination).resolve() == expected:
        os._exit(53)
recovery.publish_new=crash
app=Application(Path(sys.argv[1]))
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments), review["session"]],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 53, result.stderr)
        session = Path(review["session"])
        marker = (session / "SESSION.json").read_bytes()
        self.assertTrue((session / "session.sqlite").is_file())
        self.assertFalse(self.output.exists())
        restored, _ = self.run_restore()
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        self.assertEqual((session / "SESSION.json").read_bytes(), marker)

    def test_publish_before_final_receipt_reconciles_without_overwrite(self):
        self.prepare_sets()
        actual = recovery.publish_new

        def fail_after_publish(source, destination):
            actual(source, destination)
            if Path(destination).resolve() == self.output.resolve():
                raise OSError("after final directory publication")

        with mock.patch("archivist.recovery.publish_new", side_effect=fail_after_publish):
            with self.assertRaises(OSError):
                self.run_restore()
        self.assertTrue(self.output.is_dir())
        before = {
            str(path): (path.stat().st_ino, hash_file(path))
            for path in self.output.rglob("*")
            if path.is_file()
        }
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(result["metadata_application"]["state"], "PREVIOUSLY_APPLIED")
        self.assertEqual(
            before,
            {
                str(path): (path.stat().st_ino, hash_file(path))
                for path in self.output.rglob("*")
                if path.is_file()
            },
        )

    def test_cached_manifest_tampering_is_detected_before_resume(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        cache = next((Path(waiting["session"]) / "manifests").glob("*.gz"))
        cache.write_bytes(b"tampered")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_SESSION")

    def test_waiting_restore_is_not_reported_as_completed_job(self):
        self.prepare_sets()
        args = {"bundles": [str(self.sets[0])], "output": str(self.output)}
        args["approval"] = self.app.call("preflight_collection_restore", args)["approval"]
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit("collection_restore", args)
            coordinator.items[ident]["future"].result(timeout=5)
            row = coordinator.list(ident)[0]
            self.assertEqual(row["state"], "WAITING")
            self.assertEqual(row["result"]["state"], "WAITING_MEDIA")
            self.assertIn("Attach", row["wait_reason"])
            self.assertEqual(self.app.call("history")[0]["state"], "WAITING")
        finally:
            coordinator.close()
