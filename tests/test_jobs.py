"""Durable queue, cross-process ownership and explicit restart boundaries."""

import os
import json
import contextlib
import io
import sqlite3
import subprocess
import sys
import threading
import time
from unittest import mock

from test_core import Fixture, ROOT
from archivist.application import Application
from archivist.jobs import Coordinator, Journal
from archivist.progress import Progress
from archivist.cli import execute
from archivist.store import Store
from archivist.util import Problem


class JobTests(Fixture):
    def wait(self, app, ident, states=("COMPLETE",), timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            row = app.call("job", {"job_id": ident})
            if row["state"] in states:
                return row
            time.sleep(0.02)
        self.fail("Job did not reach {}: {}".format(states, row))

    def enqueue_scan(self, key=None):
        return self.app.call(
            "job_submit",
            {
                "action": "scan",
                "arguments": {"root": str(self.source), "backend": "filesystem"},
                "idempotency_key": key,
            },
        )

    def test_queued_intent_survives_new_application_and_keeps_id(self):
        self.file("kept.txt", b"durable")
        job = self.enqueue_scan()
        self.assertEqual(job["state"], "QUEUED")
        reopened = Application(self.workspace)
        coordinator = Coordinator(reopened)
        try:
            done = self.wait(reopened, job["id"])
            self.assertEqual(done["attempt_count"], 1)
            self.assertEqual(done["result"]["counts"]["eligible_files"], 1)
            self.assertTrue(done["progress"]["finished"])
        finally:
            coordinator.close()
        self.assertEqual(Application(self.workspace).call("job", {"job_id": job["id"]}), done)

    def test_idempotent_enqueue_and_conflicting_intent(self):
        first = self.enqueue_scan("browser-request-1")
        second = self.enqueue_scan("browser-request-1")
        self.assertEqual(first["id"], second["id"])
        self.assert_problem(
            "IDEMPOTENCY_CONFLICT",
            "job_submit",
            {
                "action": "scan",
                "arguments": {"root": "other"},
                "idempotency_key": "browser-request-1",
            },
        )
        self.assertEqual(len(self.app.call("jobs")), 1)

    def test_effective_arguments_are_deep_frozen_with_provenance(self):
        class Configured:
            workspace = self.workspace
            resolve_arguments = True

            def call(self, action, args):
                return {
                    "arguments": {"root": "fixed", "nested": [1]},
                    "settings_revision": 7,
                    "origins": {"acquisition.backend": "workspace"},
                }

        journal = Journal(self.workspace)
        row = journal.enqueue(Configured(), "scan", {})
        row["arguments"]["nested"].append(99)
        saved = journal.show(row["id"])
        self.assertEqual(saved["arguments"], {"root": "fixed", "nested": [1]})
        self.assertEqual(saved["settings_revision"], 7)
        self.assertEqual(saved["settings_origins"]["acquisition.backend"], "workspace")

    def test_no_second_coordinator_can_recover_or_steal_live_attempt(self):
        coordinator = Coordinator(self.app)
        try:
            with self.assertRaises(Problem) as error:
                Coordinator(Application(self.workspace))
            self.assertEqual(error.exception.code, "BUSY")
        finally:
            coordinator.close()
        replacement = Coordinator(self.app)
        replacement.close()

    def test_real_process_death_is_interrupted_and_never_replayed(self):
        job = self.enqueue_scan()
        script = """
import sys, time
from pathlib import Path
from archivist.jobs import Journal
from archivist.util import locked
workspace=Path(sys.argv[1])
with locked(workspace/'.jobs.lock'):
    journal=Journal(workspace)
    journal.claim(sys.argv[2], 'process-death-fixture')
    print('claimed', flush=True)
    time.sleep(60)
"""
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(self.workspace), job["id"]],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(process.stdout.readline().strip(), "claimed")
            process.kill()
            process.communicate(timeout=5)
            coordinator = Coordinator(Application(self.workspace))
            try:
                row = self.wait(self.app, job["id"], ("INTERRUPTED",))
                self.assertEqual(row["attempts"][0]["state"], "INTERRUPTED")
                time.sleep(0.1)
                self.assertEqual(self.app.call("scans"), [])
                self.app.call("job_resume", {"job_id": job["id"]})
                done = self.wait(self.app, job["id"])
                self.assertEqual(done["attempt_count"], 2)
                self.assertEqual(len(self.app.call("scans")), 1)
            finally:
                coordinator.close()
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_cross_client_running_pause_is_durable_and_not_completion(self):
        started = threading.Event()

        class Payload:
            workspace = self.workspace

            def call(self, action, args, progress):
                started.set()
                progress.phase("Fixture", None, "entries")
                while True:
                    progress.advance(1)
                    time.sleep(0.01)

        coordinator = Coordinator(Payload())
        try:
            ident = coordinator.submit("scan", {})
            self.assertTrue(started.wait(2))
            Application(self.workspace).call("job_pause", {"job_id": ident})
            row = self.wait(self.app, ident, ("PAUSED",))
            self.assertEqual(row["error"]["code"], "PAUSED")
            self.assertTrue(row["progress"]["finished"])
            self.assertEqual(row["attempts"][0]["state"], "PAUSED")
        finally:
            coordinator.close()

    def test_paused_queued_job_never_claimed_until_explicit_resume(self):
        job = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": job["id"]})
        coordinator = Coordinator(self.app)
        try:
            time.sleep(0.1)
            row = self.app.call("job", {"job_id": job["id"]})
            self.assertEqual((row["state"], row["attempt_count"]), ("PAUSED", 0))
            self.app.call("job_resume", {"job_id": job["id"]})
            self.assertEqual(self.wait(self.app, job["id"])["attempt_count"], 1)
        finally:
            coordinator.close()

    def test_cancellation_can_finish_a_paused_job_without_erasing_evidence(self):
        row = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": row["id"]})
        result = self.app.call("job_cancel", {"job_id": row["id"]})
        self.assertTrue(result["cancel_requested"])
        saved = self.app.call("job", {"job_id": row["id"]})
        self.assertEqual(saved["state"], "CANCELLED")
        self.assertTrue(saved["progress"]["cancel_requested"])
        self.assertEqual(saved["arguments"], row["arguments"])

    def test_failed_workspace_switch_does_not_publish_binding_or_steal_owner(self):
        other = Application(self.base / "other-workspace")
        first, second = Coordinator(self.app), Coordinator(other)
        try:
            publish = mock.Mock()
            with first.lock, self.assertRaises(Problem):
                first.switch_app(other, publish)
            publish.assert_not_called()
            self.assertIs(first.app, self.app)
            with first.lock:
                first.switch_app(Application(self.workspace), publish)
            publish.assert_called_once()
        finally:
            first.close()
            second.close()

    def test_cli_subprocess_submission_follow_and_control_share_the_queue(self):
        self.file("cli.txt", b"CLI")
        arguments = self.base / "args.json"
        arguments.write_text(json.dumps({"root": str(self.source), "backend": "filesystem"}))
        base = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--workspace",
            str(self.workspace),
            "--json",
            "--quiet",
            "jobs",
        ]
        queued = subprocess.run(
            base + ["submit", "scan", "--arguments", str(arguments)],
            capture_output=True,
            text=True,
            check=True,
        )
        row = json.loads(queued.stdout)
        self.assertEqual(row["state"], "QUEUED")
        subprocess.run(base + ["run"], capture_output=True, text=True, check=True)
        followed = subprocess.run(
            base + ["follow", row["id"]], capture_output=True, text=True, check=True
        )
        done = json.loads(followed.stdout)
        self.assertEqual(done["state"], "COMPLETE")
        self.assertEqual(done["result"]["counts"]["eligible_files"], 1)
        self.assertEqual(done["id"], row["id"])

    def test_cli_jsonl_progress_is_separate_from_final_json(self):
        self.file("example", b"data")
        row = self.enqueue_scan()
        coordinator = Coordinator(self.app)
        try:
            self.wait(self.app, row["id"])
        finally:
            coordinator.close()
        output, events = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(events):
            execute(
                [
                    "--workspace",
                    str(self.workspace),
                    "--json",
                    "--progress-jsonl",
                    "jobs",
                    "follow",
                    row["id"],
                ]
            )
        self.assertEqual(json.loads(output.getvalue())["state"], "COMPLETE")
        records = [json.loads(line) for line in events.getvalue().splitlines()]
        self.assertTrue(any(record["type"] == "job_event" for record in records))
        self.assertTrue(any(record["type"] == "progress" for record in records))

    def test_cli_write_job_does_not_bypass_approval_when_noninteractive(self):
        self.file("example", b"data")
        plan = self.plan()
        args_path = self.base / "build-args.json"
        args_path.write_text(
            json.dumps({"plan_id": plan["id"], "output": str(self.base / "build")})
        )
        output = io.StringIO()
        with mock.patch("sys.stdin.isatty", return_value=False), contextlib.redirect_stderr(output):
            with self.assertRaises(Problem) as failure:
                execute(
                    [
                        "--workspace",
                        str(self.workspace),
                        "jobs",
                        "submit",
                        "build",
                        "--arguments",
                        str(args_path),
                    ]
                )
        self.assertEqual(failure.exception.code, "CONFIRMATION")
        self.assertEqual(self.app.call("jobs"), [])
        self.assertFalse((self.base / "build").exists())

    def test_changed_approval_during_reconcile_never_mutates_frozen_intent(self):
        journal = Journal(self.workspace)
        row = journal.enqueue(self.app, "build", {"plan_id": "p", "approval": "old"})
        journal.claim(row["id"], "crashed")
        journal.recover()

        class Changed:
            workspace = self.workspace

            def call(self, action, args):
                return {"approval": "new"}

        report = journal.reconcile(Changed(), row["id"])
        self.assertFalse(report["may_retry"])
        with self.assertRaises(Problem) as failure:
            journal.resume(Changed(), row["id"])
        self.assertEqual(failure.exception.code, "JOB_REVIEW")
        self.assertEqual(journal.show(row["id"])["arguments"]["approval"], "old")

    def test_waiting_capacity_failure_exposes_action_and_attempt_history(self):
        class Full:
            workspace = self.workspace

            def call(self, action, args, progress):
                raise Problem("STAGING_SPACE", "Insufficient free space")

        coordinator = Coordinator(Full())
        try:
            ident = coordinator.submit("scan", {})
            row = self.wait(self.app, ident, ("WAITING",))
            self.assertIn("Free staging", row["wait_reason"])
            self.assertEqual(row["attempts"][0]["error"]["code"], "STAGING_SPACE")
        finally:
            coordinator.close()

    def test_bounded_cursor_reports_history_without_duplicate_events(self):
        job = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": job["id"]})
        first = self.app.call("job_events", {"job_id": job["id"], "limit": 1})
        self.assertEqual(len(first["events"]), 1)
        self.assertTrue(first["has_more"])
        second = self.app.call(
            "job_events", {"job_id": job["id"], "after": first["next_cursor"], "limit": 1}
        )
        self.assertEqual(second["events"][0]["kind"], "PAUSE_REQUESTED")
        self.assertFalse(second["has_more"])
        self.assertGreater(second["next_cursor"], first["next_cursor"])

    def test_failed_executor_submission_keeps_durable_queued_intent(self):
        coordinator = Coordinator(self.app)
        try:
            with coordinator.lock, mock.patch.object(
                coordinator.executor, "submit", side_effect=RuntimeError("fixture refusal")
            ):
                with self.assertRaises(RuntimeError):
                    coordinator.submit("scan", {"root": str(self.source), "backend": "filesystem"})
                row = self.app.call("jobs")[0]
                self.assertEqual(row["state"], "QUEUED")
            self.wait(self.app, row["id"])
        finally:
            coordinator.close()

    def test_sqlite_cancellation_preserves_reason_and_removes_handler(self):
        progress = Progress()
        connection = sqlite3.connect(":memory:")
        try:
            progress.cancelled.set()
            with self.assertRaises(Problem) as failure:
                with progress.sqlite(connection):
                    connection.execute(
                        "WITH RECURSIVE n(x) AS (SELECT 0 UNION ALL SELECT x+1 "
                        "FROM n WHERE x<1000000) SELECT sum(x) FROM n"
                    ).fetchone()
            self.assertEqual(failure.exception.code, "CANCELLED")
            self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
        finally:
            connection.close()

    def test_real_build_recovery_keeps_original_artifact_protocol(self):
        self.file("document.txt", b"source payload")
        plan = self.plan()
        args = {"plan_id": plan["id"], "output": str(self.base / "build")}
        args["approval"] = self.app.call("preflight_build", args)["approval"]
        job = self.app.call("job_submit", {"action": "build", "arguments": args})
        coordinator = Coordinator(self.app)
        try:
            row = self.wait(self.app, job["id"])
            self.assertEqual(row["result"]["state"], "COMPLETE")
            with Store(self.workspace) as store:
                steps = store.rows("SELECT state FROM job_steps WHERE job_id=?", (job["id"],))
            self.assertTrue(steps)
            self.assertTrue(all(step["state"] == "ENDED" for step in steps))
            self.app.call("verify", {"bundle": args["output"]})
        finally:
            coordinator.close()
