"""Reviewed reconnects preserve sealed bytes and recover interrupted metadata commits."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture, ROOT
from archivist import build_rebind, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, hash_file, json_read


class BuildRebindTests(Fixture):
    def setup_set(self, relocate=True):
        self.file("A/data.txt", b"checked reconnect contents" * 100)
        plan = self.plan()
        result = self.build(plan)
        root = Path(result["path"])
        if relocate:
            target = self.base / "another-disk" / "retained-set"
            target.parent.mkdir()
            root.rename(target)
            root = target
        return plan, result, root

    def contents(self, root):
        return {
            p.relative_to(root).as_posix(): (hash_file(p), p.stat().st_mtime_ns)
            for p in root.rglob("*")
            if p.is_file()
        }

    def review(self, result, root):
        return self.app.call(
            "preflight_rebind_build", {"build_id": result["build_id"], "path": str(root)}
        )

    def reconnect(self, result, root, review=None):
        review = review or self.review(result, root)
        return self.app.call(
            "rebind_build",
            {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]},
        )

    def pending(self, result, root, before_marker=False):
        review = self.review(result, root)
        failure = OSError("injected reconnect commit interruption")
        function = "_replace_marker" if before_marker else "_update_record"
        with mock.patch.object(build_rebind, function, side_effect=failure):
            with self.assertRaises(OSError) as caught:
                self.reconnect(result, root, review)
        self.assertIs(caught.exception, failure)
        with Store(self.workspace) as store:
            path = build_rebind.journal_path(store, result["build_id"])
            return path, json_read(path)

    def test_relocated_complete_set_readonly_review_then_offline_verified_reconnect(self):
        plan, result, root = self.setup_set()
        self.source.rename(self.base / "offline-source")
        before = self.contents(root)
        old_record = self.app.call("builds")[0]
        with mock.patch.object(build_rebind.recovery, "run") as readback, mock.patch.object(
            build_rebind.storage_probe, "probe"
        ) as probe:
            review = self.review(result, root)
        readback.assert_not_called()
        probe.assert_not_called()
        self.assertEqual(self.contents(root), before)
        self.assertFalse(review["payload_verified"])
        self.assertEqual(review["package_count"], result["packages"])
        completed = self.reconnect(result, root, review)
        self.assertEqual(completed["state"], "STAGING_REBOUND")
        self.assertEqual(completed["packages_verified"], result["packages"])
        after = self.contents(root)
        self.assertNotEqual(after.pop("BUILD.json"), before.pop("BUILD.json"))
        self.assertEqual(after, before)
        record = self.app.call("builds")[0]
        self.assertEqual(Path(record["path"]).resolve(), root.resolve())
        self.assertEqual(record["state"], old_record["state"])
        self.assertEqual(
            record["detail"]["staging_rebind"]["catalogue_sha256"], completed["catalogue_sha256"]
        )
        resumed = self.app.call("build_resume", {"build_id": result["build_id"]})
        self.assertEqual(resumed["plan_id"], plan["id"])
        self.assertEqual(resumed["completed_package_ids"], review["completed_package_ids"])

    def test_same_path_reconnect_invalidates_previous_build_approval(self):
        plan, result, root = self.setup_set(relocate=False)
        args = {"plan_id": plan["id"], "output": str(root)}
        old = self.app.call("preflight_build", args)
        self.reconnect(result, root)
        current = self.app.call("preflight_build", args)
        self.assertNotEqual(current["approval"], old["approval"])
        self.assert_problem("APPROVAL", "build", {**args, "approval": old["approval"]})
        self.assertEqual(
            self.app.call("build", {**args, "approval": current["approval"]})["state"], "COMPLETE"
        )

    def test_partial_plan_reconnect_does_not_require_any_source_online(self):
        self.file("A/file", b"first")
        first = self.scan()
        second_root = self.base / "second-source"
        second_root.mkdir()
        (second_root / "B").write_bytes(b"second")
        second = approved_call(
            self.app, "scan", {"root": str(second_root), "backend": "filesystem"}
        )
        plan = approved_call(
            self.app,
            "plan",
            {
                "snapshots": [first["snapshot_id"], second["snapshot_id"]],
                "policy": {"minimum": 0, "target": 2000000, "maximum": 4000000, "codec": "none"},
            },
        )
        with Store(self.workspace) as store:
            selected = [
                row["id"]
                for row in store.rows(
                    "SELECT id FROM packages WHERE plan_id=? AND snapshot_id=?",
                    (plan["id"], first["snapshot_id"]),
                )
            ]
        result = self.build(plan, packages=selected)
        self.assertEqual(result["state"], "PARTIAL_PLAN")
        root = self.base / "moved-partial"
        Path(result["path"]).rename(root)
        self.source.rename(self.base / "offline-first")
        second_root.rename(self.base / "offline-second")
        review = self.review(result, root)
        self.assertEqual(review["scope"], "PARTIAL_PLAN")
        done = self.reconnect(result, root, review)
        self.assertEqual(done["packages_verified"], len(selected))
        self.assertEqual(self.app.call("builds")[0]["state"], "PARTIAL_PLAN")
        (self.base / "offline-second").rename(second_root)
        with Store(self.workspace) as store:
            remaining = [
                row["id"]
                for row in store.rows(
                    "SELECT id FROM packages WHERE plan_id=? AND snapshot_id=?",
                    (plan["id"], second["snapshot_id"]),
                )
            ]
        args = {"plan_id": plan["id"], "output": str(root), "packages": remaining}
        next_review = self.app.call("preflight_build", args)
        self.assertEqual(
            self.app.call("build", {**args, "approval": next_review["approval"]})["state"],
            "COMPLETE",
        )

    def test_damaged_payload_never_rebinds_marker_or_catalogue(self):
        _, result, root = self.setup_set()
        review = self.review(result, root)
        index = recovery.validate_kit(root)["index"]
        receipt = json_read(root / index["packages"][0]["receipt"])
        payload = root / receipt["artifact"]
        with payload.open("r+b") as stream:
            stream.seek(512)
            stream.write(b"changed")
        before = self.contents(root)
        old_path = self.app.call("builds")[0]["path"]
        with self.assertRaisesRegex(recovery.RecoveryError, "checksum mismatch"):
            self.reconnect(result, root, review)
        self.assertEqual(self.contents(root), before)
        self.assertEqual(self.app.call("builds")[0]["path"], old_path)
        with Store(self.workspace) as store:
            self.assertFalse(build_rebind.journal_path(store, result["build_id"]).exists())

    def test_unknown_file_and_directory_refuse_without_deletion(self):
        _, result, root = self.setup_set()
        unexpected = root / "unsealed-object"
        for kind in ("file", "directory"):
            with self.subTest(kind=kind):
                unexpected.write_bytes(b"retain") if kind == "file" else unexpected.mkdir()
                self.assert_problem(
                    "BUILD_REBIND_UNSEALED",
                    "preflight_rebind_build",
                    {"build_id": result["build_id"], "path": str(root)},
                )
                self.assertTrue(unexpected.exists())
                unexpected.unlink() if kind == "file" else unexpected.rmdir()

    def test_replaced_root_invalidates_approved_reconnect_before_probe(self):
        _, result, root = self.setup_set()
        review = self.review(result, root)
        # A byte-for-byte clone still has a different observed directory identity.
        detached = root.with_name("detached")
        root.rename(detached)
        shutil.copytree(detached, root)
        before = self.contents(root)
        with mock.patch.object(build_rebind.storage_probe, "probe") as probe:
            self.assert_problem(
                "APPROVAL",
                "rebind_build",
                {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]},
            )
        probe.assert_not_called()
        self.assertEqual(self.contents(root), before)

    def test_marker_before_database_interruption_has_reviewed_retry(self):
        plan, result, root = self.setup_set()
        before = self.contents(root)
        journal_path, journal = self.pending(result, root)
        self.assertEqual(hash_file(root / "BUILD.json"), journal["new_marker_sha256"])
        self.assertEqual(self.app.call("builds")[0]["path"], journal["old_record"]["path"])
        self.assert_problem(
            "BUILD_REBIND_PENDING", "preflight_build", {"plan_id": plan["id"], "output": str(root)}
        )
        review = self.review(result, root)
        self.assertIsNotNone(review["pending_rebind"])
        self.assertTrue(journal_path.exists())
        self.reconnect(result, root, review)
        self.assertFalse(journal_path.exists())
        after = self.contents(root)
        before.pop("BUILD.json")
        after.pop("BUILD.json")
        self.assertEqual(after, before)

    def test_process_exit_between_marker_and_database_is_recoverable(self):
        _, result, root = self.setup_set()
        review = self.review(result, root)
        args = {"build_id": result["build_id"], "path": str(root), "approval": review["approval"]}
        program = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
from archivist import build_rebind
from archivist.application import Application
build_rebind._update_record = lambda *a, **k: os._exit(74)
Application(sys.argv[2], workspace_approval=Application.review_workspace(sys.argv[2])["approval"]).call('rebind_build', json.loads(sys.argv[3]))
"""
        child = subprocess.run(
            [sys.executable, "-c", program, str(ROOT), str(self.workspace), json.dumps(args)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 74, child.stderr)
        fresh = self.review(result, root)
        self.assertIsNotNone(fresh["pending_rebind"])
        self.assertNotEqual(fresh["approval"], review["approval"])
        self.assertEqual(self.reconnect(result, root, fresh)["state"], "STAGING_REBOUND")

    def test_partial_candidate_write_can_resume_but_conflicting_bytes_refuse(self):
        _, result, root = self.setup_set()
        journal_path, journal = self.pending(result, root, before_marker=True)
        candidate = root / journal["candidate_file"]
        expected = canonical(journal["new_marker"]) + b"\n"
        candidate.write_bytes(expected[:31])
        review = self.review(result, root)
        self.reconnect(result, root, review)
        self.assertFalse(candidate.exists())
        self.assertFalse(journal_path.exists())
        self.assertEqual((root / "BUILD.json").read_bytes(), expected)

    def test_reconnect_rechecks_writability_even_when_volume_identity_matches(self):
        _, result, root = self.setup_set()
        with Store(self.workspace) as store:
            review = build_rebind.preflight(store, result["build_id"], root, Progress())
            report = dict(review["storage_inspection"], read_only=True)
            with mock.patch.object(
                build_rebind.storage_capabilities, "inspect_path", return_value=report
            ):
                with self.assertRaises(Problem) as changed:
                    build_rebind._check_target(store, review)
            self.assertEqual(changed.exception.code, "STAGING_READ_ONLY")

    def test_changed_pool_explains_refusal_and_preserves_the_pending_transaction(self):
        _, result, root = self.setup_set()
        inspect = build_rebind.storage_capabilities.inspect_path
        for loss, expected in (
            (None, "allocation pool now unknown"),
            ("pool-B", "different allocation pool"),
        ):
            with self.subTest(replacement=loss):
                current = "pool-A"

                def observe(*args, **kwargs):
                    report = inspect(*args, **kwargs)
                    if Path(args[0]) == root:
                        report["binding"].pop("allocation_pool", None)
                        if current:
                            report["binding"]["allocation_pool"] = current
                    return report

                with mock.patch.object(
                    build_rebind.storage_capabilities, "inspect_path", side_effect=observe
                ):
                    if loss is None:
                        path, _ = self.pending(result, root)
                        before = self.contents(root)
                        evidence = path.read_bytes()
                    approval = self.review(result, root)
                    current = loss
                    with mock.patch.object(
                        build_rebind.storage_probe, "probe"
                    ) as probe, self.assertRaises(Problem) as refused:
                        self.reconnect(result, root, approval)
                    self.assertEqual(refused.exception.code, "BUILD_REBIND_CHANGED")
                    self.assertEqual(refused.exception.detail["changed"], [expected])
                    probe.assert_not_called()
                    self.assertEqual(path.read_bytes(), evidence)
                    self.assertEqual(before, self.contents(root))

    def test_retry_repeats_journal_and_already_replaced_marker_flushes(self):
        _, result, root = self.setup_set()
        journal_path, _ = self.pending(result, root)
        original = build_rebind.fsync_dir
        calls = []

        def observe(path):
            calls.append(Path(path).resolve())
            return original(path)

        with mock.patch.object(build_rebind, "fsync_dir", observe):
            self.reconnect(result, root)
        self.assertEqual(calls[:2], [self.workspace.resolve(), root.resolve()])
        self.assertFalse(journal_path.exists())

    def test_retry_failed_marker_flush_keeps_journal_and_old_catalogue_path(self):
        _, result, root = self.setup_set()
        journal_path, journal = self.pending(result, root)
        primary = OSError("staging directory flush is unavailable")
        original = build_rebind.fsync_dir

        def fail_staging(path):
            if Path(path).resolve() == root.resolve():
                raise primary
            return original(path)

        with mock.patch.object(build_rebind, "fsync_dir", fail_staging):
            with self.assertRaises(OSError) as caught:
                self.reconnect(result, root)
        self.assertIs(caught.exception, primary)
        self.assertTrue(journal_path.exists())
        self.assertEqual(self.app.call("builds")[0]["path"], journal["old_record"]["path"])
        self.assertEqual(self.reconnect(result, root)["state"], "STAGING_REBOUND")

    def test_hardlinked_retained_candidate_never_writes_external_alias(self):
        _, result, root = self.setup_set()
        _, journal = self.pending(result, root, before_marker=True)
        outside = self.base / "unrelated-empty-file"
        outside.write_bytes(b"")
        candidate = root / journal["candidate_file"]
        try:
            os.link(outside, candidate)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("Host filesystem lacks hard links: " + str(exc))
        self.assert_problem(
            "BUILD_REBIND_CONFLICT",
            "preflight_rebind_build",
            {"build_id": result["build_id"], "path": str(root)},
        )
        self.assertEqual(outside.read_bytes(), b"")
        self.assertEqual(candidate.read_bytes(), b"")

    def test_short_candidate_writes_complete_the_exact_marker(self):
        _, result, root = self.setup_set()
        original = os.write
        calls = []

        def short_write(fd, data):
            calls.append(len(data))
            return original(fd, data[:17])

        with mock.patch.object(build_rebind.os, "write", short_write):
            outcome = self.reconnect(result, root)
        self.assertGreater(len(calls), 1)
        self.assertEqual(outcome["state"], "STAGING_REBOUND")
        self.assertIn("staging_rebind_id", json_read(root / "BUILD.json"))

    def test_tampered_pending_marker_or_journal_is_retained_and_refused(self):
        _, result, root = self.setup_set()
        journal_path, journal = self.pending(result, root, before_marker=True)
        journal["new_marker"]["plan_id"] = "foreign-plan"
        journal_path.write_bytes(canonical(journal) + b"\n")
        before = self.contents(root)
        self.assert_problem(
            "BUILD_REBIND_JOURNAL",
            "preflight_rebind_build",
            {"build_id": result["build_id"], "path": str(root)},
        )
        self.assertEqual(self.contents(root), before)
        self.assertTrue(journal_path.exists())

    def test_older_genuine_partial_copy_cannot_downgrade_completed_record(self):
        self.file("A/data", b"A" * 70000)
        self.file("B/data", b"B" * 70000)
        plan = self.plan(target=80000, maximum=131072)
        with Store(self.workspace) as store:
            selected = store.one(
                "SELECT id FROM packages WHERE plan_id=? AND kind<>'directories' ORDER BY id",
                (plan["id"],),
            )["id"]
        partial = self.build(plan, packages=[selected])
        self.assertEqual(partial["state"], "PARTIAL_PLAN")
        old_copy = self.base / "older-partial-copy"
        shutil.copytree(partial["path"], old_copy)
        complete = self.build(plan)
        self.assertEqual(complete["state"], "COMPLETE")
        before = self.contents(old_copy)
        self.assert_problem(
            "BUILD_REBIND_GENERATION",
            "preflight_rebind_build",
            {"build_id": partial["build_id"], "path": str(old_copy)},
        )
        self.assertEqual(self.contents(old_copy), before)
        self.assertEqual(self.app.call("builds")[0]["state"], "COMPLETE")

    def test_cancel_during_readback_does_not_prepare_reconnect_journal(self):
        _, result, root = self.setup_set()
        before = self.contents(root)
        review = self.review(result, root)
        progress = Progress()
        original = recovery.verify_package

        def cancel(*args, **kwargs):
            progress.cancelled.set()
            return original(*args, **kwargs)

        with Store(self.workspace) as store, mock.patch.object(recovery, "verify_package", cancel):
            with self.assertRaises(Problem) as caught:
                self.app.call(
                    "rebind_build",
                    {
                        "build_id": result["build_id"],
                        "path": str(root),
                        "approval": review["approval"],
                    },
                    progress,
                )
            self.assertEqual(caught.exception.code, "CANCELLED")
            self.assertFalse(build_rebind.journal_path(store, result["build_id"]).exists())
        self.assertEqual(self.contents(root), before)
