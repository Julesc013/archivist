"""Bound complete catalogue rewrites while retaining exact package recovery."""

from pathlib import Path
import hashlib
import json
import subprocess
import sys
from unittest.mock import patch

from approval_helpers import approved_call
from test_core import Fixture, ROOT
from archivist import artifacts, build_history, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class CheckpointTests(Fixture):
    def many(self, count=10):
        for n in range(count):
            self.file(f"data-{n:03d}", bytes([n]) * 18000)
        return self.plan(target=32768, maximum=32768)

    def test_catalogue_work_is_linear_and_reverification_reuses_the_generation(self):
        plan = self.many(16)
        result = self.build(plan)
        root = Path(result["path"])
        with Store(self.workspace) as store:
            counts = [
                row["packages"]
                for row in store.rows("SELECT packages FROM build_generations ORDER BY generation")
            ]
        self.assertEqual(counts, [1, 2, 4, 8, 16, 17])
        self.assertLess(sum(counts), 3 * result["packages"])
        with patch.object(artifacts, "publish_bundle", wraps=artifacts.publish_bundle) as publish:
            repeated = self.build(plan)
        self.assertEqual(publish.call_count, 0)
        self.assertEqual(repeated["catalogue_sha256"], result["catalogue_sha256"])
        self.assertEqual(recovery.run(root)["logical_bytes"], 16 * 18000)

    def test_catalogue_changed_during_last_notification_never_marks_complete(self):
        plan = self.many(2)
        root = self.base / "build"
        args = {"plan_id": plan["id"], "output": str(root)}
        review = self.app.call("preflight_build", args)
        progress = Progress()
        notify = progress.set_package

        def change_catalogue(package, *values):
            notify(package, *values)
            if package is None:
                with (root / "ARCHIVE.json").open("ab") as file:
                    file.write(b" ")

        with patch.object(progress, "set_package", change_catalogue), self.assertRaises(
            Problem
        ) as caught:
            self.app.call("build", dict(args, approval=review["approval"]), progress)
        self.assertEqual(caught.exception.code, "BUILD_REBIND_GENERATION")
        self.assertEqual(json.loads((root / "BUILD.json").read_bytes())["state"], "INTERRUPTED")

    def interrupt(self, plan):
        root = self.base / "build"
        program = """
import os,sys
from archivist.application import Application
from archivist import artifacts
app=Application(sys.argv[1],workspace_approval=Application.review_workspace(sys.argv[1])['approval'])
original=artifacts.build_package
completed=0
def stop(*args,**kwargs):
    global completed
    result=original(*args,**kwargs)
    completed+=1
    if completed==7:
        os._exit(76)
    return result
artifacts.build_package=stop
args=dict(plan_id=sys.argv[2],output=sys.argv[3])
review=app.call('preflight_build',args)
app.call('build',dict(args,approval=review['approval']))
"""
        result = subprocess.run(
            [sys.executable, "-c", program, str(self.workspace), plan["id"], str(root)],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 76, result.stderr.decode())
        return root

    def test_abrupt_exit_leaves_an_independent_prefix_and_reuses_the_unsealed_tail(self):
        plan = self.many()
        root = self.interrupt(plan)
        index = recovery.validate_kit(root)["index"]
        self.assertEqual(index["scope"], "PARTIAL_PLAN")
        self.assertEqual(recovery.run(root)["packages"], 4)
        resume = self.app.call("build_resume", dict(build_id=index["build_id"]))
        self.assertEqual(len(resume["completed_package_ids"]), 4)
        saved = {
            p: (p.stat().st_ino, hashlib.sha256(p.read_bytes()).digest())
            for p in root.rglob("payload.tar")
        }
        self.assertEqual(len(saved), 7)
        review = self.app.call("preflight_build", dict(plan_id=plan["id"], output=str(root)))
        self.assertEqual(len(review["unsealed_package_receipts"]), 3)
        with Store(self.workspace) as store:
            remaining = store.rows(
                "SELECT * FROM packages WHERE plan_id=? ORDER BY kind,id", (plan["id"],)
            )[7:]
        self.assertEqual(
            review["capacity_breakdown"]["package_bytes"],
            artifacts.capacity.staging_requirement(remaining)["package_bytes"],
        )
        with patch.object(artifacts, "build_package", wraps=artifacts.build_package) as create:
            result = self.build(plan)
        self.assertEqual(create.call_count, result["packages"] - len(saved))
        for path, identity in saved.items():
            self.assertEqual(
                identity, (path.stat().st_ino, hashlib.sha256(path.read_bytes()).digest())
            )
        self.assertEqual(recovery.run(root)["logical_bytes"], 10 * 18000)
        with Store(self.workspace) as store:
            self.assertEqual(build_history.latest(store, index["build_id"])["packages"], 11)

    def test_edited_unsealed_payload_is_rejected_and_never_promoted(self):
        plan = self.many()
        root = self.interrupt(plan)
        before = (root / "ARCHIVE.json").read_bytes()
        item = sorted(root.rglob("payload.tar"))[-1]
        item.write_bytes(b"!" * item.stat().st_size)
        with self.assertRaises((Problem, recovery.RecoveryError)):
            self.build(plan)
        self.assertEqual((root / "ARCHIVE.json").read_bytes(), before)
        self.assertEqual(recovery.run(root)["packages"], 4)

    def test_final_package_crash_can_be_sealed_with_the_source_offline(self):
        plan = self.many(6)
        root = self.interrupt(plan)
        self.source.rename(self.base / "source-offline")
        args = dict(plan_id=plan["id"], output=str(root))
        review = self.app.call("preflight_build", args)
        self.assertEqual(review["capacity_breakdown"]["package_bytes"], 0)
        with patch.object(artifacts, "build_package", side_effect=AssertionError("No new writes")):
            result = self.app.call("build", dict(args, approval=review["approval"]))
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(recovery.run(root)["logical_bytes"], 6 * 18000)

    def test_changed_pending_receipt_needs_a_new_review(self):
        plan = self.many()
        root = self.interrupt(plan)
        args = dict(plan_id=plan["id"], output=str(root))
        review = self.app.call("preflight_build", args)
        receipt = sorted(root.rglob("receipt.json"))[-1]
        receipt.write_bytes(receipt.read_bytes() + b" ")
        self.assert_problem("APPROVAL", "build", dict(args, approval=review["approval"]))
        self.assertEqual(recovery.run(root)["packages"], 4)

    def test_lost_pending_directory_cannot_be_rebuilt_without_a_source(self):
        plan = self.many(6)
        root = self.interrupt(plan)
        self.source.rename(self.base / "offline")
        package = sorted(root.rglob("receipt.json"))[-1].parent
        package.rename(self.base / "detached-package")
        with self.assertRaises((Problem, OSError)):
            self.app.call("preflight_build", dict(plan_id=plan["id"], output=str(root)))
        self.assertFalse(package.exists())
        self.assertEqual(recovery.run(root)["packages"], 4)

    def test_pool_retry_reserves_new_objects_once_and_seals_pending_only_after_readback(self):
        plan = self.many(6)
        disk = approved_call(
            self.app, "destination", {"path": str(self.base / "stage"), "label": "stage"}
        )
        pool = self.app.call(
            "staging_pool_save", {"label": "pool", "members": [{"destination_id": disk["id"]}]}
        )
        args = dict(pool_id=pool["id"], plan_id=plan["id"])
        initial = self.app.call("preflight_staging_build", args)
        original = artifacts.build_package
        calls = []

        def stop(*args, **kwargs):
            ref = original(*args, **kwargs)
            calls.append(ref["package_id"])
            if len(calls) == 7:
                raise Problem("CANCELLED", "Interrupted before the last publication")
            return ref

        with patch.object(artifacts, "build_package", stop):
            self.assert_problem(
                "CANCELLED", "staging_build", dict(args, approval=initial["approval"])
            )
        self.source.rename(self.base / "offline")
        review = self.app.call("preflight_staging_build", args)
        (placement,) = review["placements"]
        self.assertEqual(placement["unsealed"], sorted(calls[4:]))
        self.assertEqual(placement["reusable"], sorted(calls[:4]))
        self.assertEqual(placement["used"], placement["write_allowance"])
        self.assertEqual(sum(placement["package_estimates"].values()), 0)
        self.app.call("staging_build", dict(args, approval=review["approval"]))
        self.assertEqual(recovery.run(placement["output"])["logical_bytes"], 6 * 18000)
