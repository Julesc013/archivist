"""Retention uses the same reviewed service through CLI and durable GUI jobs."""

import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_retention_v23 as retention_fixture
from test_core import Fixture, ROOT
from archivist.jobs import Coordinator
from archivist.store import Store


class RetentionApplicationTests(Fixture):
    prepare = retention_fixture.RetentionTests.prepare

    def arguments(self):
        return {
            "build_id": self.built["build_id"],
            "action": "retire",
            "replica_ids": self.replica_ids,
            "minimum_copies": len(self.replica_ids),
        }

    def test_retired_staging_refuses_reactivation_but_verified_replica_can_register(self):
        self.prepare()
        args = self.arguments()
        with self.domains:
            args["approval"] = self.app.call("preflight_staging_retire", args)["approval"]
            retired = self.app.call("staging_retire", args)
            self.assertEqual(retired["state"], "RETIRED")
            self.assert_problem("RETENTION_PENDING", "build_resume", {"build_id": args["build_id"]})
            self.assert_problem(
                "RETENTION_PENDING",
                "preflight_rebind_build",
                {"build_id": args["build_id"], "path": retired["quarantine_path"]},
            )
            self.assert_problem(
                "RETENTION_PENDING",
                "register_artifacts",
                {"bundle": retired["quarantine_path"]},
            )
            registered = self.app.call("register_artifacts", {"bundle": str(self.replica_roots[0])})
            self.assertTrue(registered["registered_packages"])
            with Store(self.workspace) as store:
                self.assertEqual(store.need("builds", args["build_id"])["state"], "RETIRED")
            undo = {"build_id": args["build_id"], "action": "undo"}
            undo["approval"] = self.app.call("preflight_staging_retire", undo)["approval"]
            result = self.app.call("staging_retire", undo)
            self.assertEqual(result["state"], "RESTORED_STAGING")
            self.assertTrue(self.root.is_dir())

    def test_durable_preflight_and_execution_exclude_only_their_own_job(self):
        self.prepare()
        args = self.arguments()
        with self.domains:
            coordinator = Coordinator(self.app)
            try:
                review_id = coordinator.submit("preflight_staging_retire", args)
                review = self.wait_job(review_id)
                self.assertEqual(review["state"], "COMPLETE", review.get("error"))
                args["approval"] = review["result"]["approval"]
                execute_id = coordinator.submit("staging_retire", args)
                result = self.wait_job(execute_id)
                self.assertEqual(result["state"], "COMPLETE", result.get("error"))
                self.assertEqual(result["result"]["state"], "RETIRED")
            finally:
                coordinator.close()
        self.assertFalse(self.root.exists())

    def wait_job(self, ident):
        # Native Windows decoded readback crossed the former 10-second limit.
        # Keep the same bounded budget as the suite's real durable build jobs.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            row = self.app.call("job", {"job_id": ident})
            if row["state"] not in ("QUEUED", "RUNNING"):
                return row
            time.sleep(0.02)
        self.fail("Retention job did not finish: " + str(row))

    def test_job_wait_accepts_slow_completion_but_preserves_failure_boundaries(self):
        running = {"state": "RUNNING"}
        complete = {"state": "COMPLETE", "result": {"state": "RETIRED"}}
        failed = {"state": "FAILED", "error": {"code": "RETENTION_BUSY"}}
        cases = (
            ("slow completion", [0, 0, 11], [running, complete], complete),
            ("terminal failure", [0, 0], [failed], failed),
            ("bounded stall", [0, 0, 29.99, 30], [running, running], None),
        )
        for name, ticks, observations, expected in cases:
            app = SimpleNamespace(call=mock.Mock(side_effect=observations))
            clock = SimpleNamespace(monotonic=mock.Mock(side_effect=ticks), sleep=mock.Mock())
            with self.subTest(name=name), mock.patch.object(self, "app", app):
                # Replace this fixture's clock only; no actual worker is retried
                # and the test never waits for the simulated wall-clock budget.
                with mock.patch(__name__ + ".time", clock):
                    if expected is None:
                        with self.assertRaisesRegex(AssertionError, "Retention job did not finish"):
                            self.wait_job("owned-job")
                    else:
                        self.assertIs(self.wait_job("owned-job"), expected)
                self.assertEqual(
                    app.call.call_args_list,
                    [mock.call("job", {"job_id": "owned-job"})] * len(observations),
                )

    def test_cli_requires_policy_and_refuses_same_filesystem_replicas(self):
        self.prepare(copies=1)
        command = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--workspace",
            str(self.workspace),
            "--quiet",
            "--json",
            "staging-retire",
            self.built["build_id"],
            "--yes",
        ]
        missing = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        self.assertIn("RETENTION", json.loads(missing.stderr)["error"]["code"])
        same_disk = subprocess.run(
            command + ["--replica", self.replica_ids[0], "--minimum-copies", "1"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(same_disk.returncode, 2, same_disk.stdout + same_disk.stderr)
        self.assertEqual(json.loads(same_disk.stderr)["error"]["code"], "RETENTION_COPIES")
        self.assertTrue(Path(self.built["path"]).is_dir())
