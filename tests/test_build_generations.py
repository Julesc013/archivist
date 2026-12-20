"""A later failed attempt cannot erase accepted catalogue generations."""

import json
import shutil
import subprocess
import sys
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture, ROOT
from archivist import artifacts, build_history
from archivist.store import Store
from archivist.util import Problem


class BuildGenerationTests(Fixture):
    def partial(self):
        self.file("first.txt", b"first source")
        first = self.scan()
        second_root = self.base / "second-source"
        second_root.mkdir()
        (second_root / "second.txt").write_bytes(b"second source")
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
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        selected = [p["id"] for p in packages if p["snapshot_id"] == first["snapshot_id"]]
        result = self.build(plan, packages=selected)
        return plan, result

    def test_failed_later_attempt_cannot_allow_stale_staging_reconnect(self):
        plan, result = self.partial()
        old = self.base / "old-partial"
        shutil.copytree(result["path"], old)
        self.build(plan)
        with Store(self.workspace) as store:
            before = build_history.latest(store, result["build_id"])
        args = {"plan_id": plan["id"], "output": result["path"]}
        review = self.app.call("preflight_build", args)
        with mock.patch.object(
            artifacts.recovery,
            "verify_package",
            side_effect=Problem("CANCELLED", "after running detail replaced"),
        ):
            self.assert_problem("CANCELLED", "build", {**args, "approval": review["approval"]})
        with Store(self.workspace) as store:
            self.assertEqual(before, build_history.latest(store, result["build_id"]))
            self.assertNotIn(
                "catalogue_sha256", json.loads(store.need("builds", result["build_id"])["detail"])
            )
        self.assert_problem(
            "BUILD_REBIND_GENERATION",
            "preflight_rebind_build",
            {"build_id": result["build_id"], "path": str(old)},
        )

    def test_process_death_after_extended_publication_reconciles_known_prefix(self):
        plan, result = self.partial()
        with Store(self.workspace) as store:
            previous = build_history.latest(store, result["build_id"])
        program = """
import os, sys
from archivist.application import Application
from archivist import build_history
app = Application(sys.argv[1], workspace_approval=Application.review_workspace(sys.argv[1])["approval"])
original = build_history.record
def crash(store, root, index, catalogue_sha256):
    if len(index['packages']) > int(sys.argv[4]):
        os._exit(73)
    return original(store, root, index, catalogue_sha256)
build_history.record = crash
args = {'plan_id':sys.argv[2], 'output':sys.argv[3]}
review = app.call('preflight_build', args)
app.call('build', dict(args, approval=review['approval']))
"""
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                program,
                str(self.workspace),
                plan["id"],
                result["path"],
                str(previous["packages"]),
            ],
            cwd=ROOT,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 73, child.stderr.decode())
        with Store(self.workspace) as store:
            self.assertEqual(previous, build_history.latest(store, result["build_id"]))
        done = self.build(plan)
        self.assertEqual(done["state"], "COMPLETE")
        with Store(self.workspace) as store:
            latest = build_history.latest(store, result["build_id"])
            self.assertGreater(latest["generation"], previous["generation"])
            self.assertEqual(latest["catalogue_sha256"], done["catalogue_sha256"])
            count = store.one(
                "SELECT COUNT(*) AS n FROM build_accepted_packages WHERE build_id=?",
                (result["build_id"],),
            )["n"]
            self.assertEqual(count, done["packages"])
        self.app.call("verify", {"bundle": result["path"]})

    def test_same_generation_reverification_does_not_duplicate_history(self):
        self.file("data.txt")
        plan = self.plan()
        result = self.build(plan)
        with Store(self.workspace) as store:
            before = store.rows("SELECT * FROM build_generations ORDER BY generation")
        with mock.patch.object(artifacts, "__version__", "9.9.9"):
            self.build(plan)
        with Store(self.workspace) as store:
            self.assertEqual(
                before, store.rows("SELECT * FROM build_generations ORDER BY generation")
            )
        self.assertEqual(
            self.app.call("build_resume", {"build_id": result["build_id"]})["state"], "COMPLETE"
        )
