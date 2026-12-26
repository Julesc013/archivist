"""Bound complete catalogue rewrites while retaining exact package recovery."""

from pathlib import Path
import hashlib
import subprocess
import sys
from unittest.mock import patch

from test_core import Fixture, ROOT
from archivist import artifacts, build_history, recovery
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
