"""External observers keep live timing without mistaking heartbeats for progress."""

from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import threading
import time
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_arguments, reviewed_app
from archivist.jobs import Coordinator, JobObserver, Journal
from archivist.progress import Progress
from archivist.util import atomic_json, json_read


class JobLivenessTests(Fixture):
    def recorded_observation(self):
        journal = Journal(self.workspace)
        row = journal.enqueue(
            self.app, "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
        )
        attempt = journal.claim(row["id"], "controlled-observer-fixture")
        row = journal.show(row["id"])
        progress = Progress()
        progress.phase("Controlled wait", 100, "bytes")
        progress.check()
        snapshot = {
            key: row.get(key)
            for key in (
                "id",
                "action",
                "state",
                "intent_digest",
                "control_generation",
                "attempt_count",
                "created",
                "started",
                "control",
            )
        }
        snapshot["progress"] = progress.state(include_events=False)
        journal.publish_observation("coordinator-0123456789abcdef", [snapshot])
        return journal, row, attempt, progress

    def test_cli_live_status_and_events_return_during_exclusive_database_wait(self):
        ready, release = threading.Event(), threading.Event()

        def worker(store, action, args, progress):
            progress.phase("Blocked database fixture", 100, "bytes")
            progress.check()
            store.db.execute("BEGIN EXCLUSIVE")
            ready.set()
            if not release.wait(30):
                raise RuntimeError("Test release deadline")
            store.db.rollback()
            progress.check()
            return {"done": True}

        with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
            app = reviewed_app(self.base / "rollback-workspace")
            app._write = worker
            coordinator = Coordinator(app)
            try:
                ident = coordinator.submit(
                    "scan", approved_arguments(app, "scan", {"root": str(self.source)})
                )
                self.assertTrue(ready.wait(5))
                # Require the real launcher to return while the transaction is
                # held. Process startup is separate from the observer budget.
                result = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "archivist.py"),
                        "--yes",
                        "--workspace",
                        str(app.workspace),
                        "--json",
                        "jobs",
                        "show",
                        ident,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                with closing(sqlite3.connect(app.workspace / "workspace.sqlite", timeout=0)) as db:
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
                row = json.loads(result.stdout)
                self.assertEqual(row["state"], "RUNNING")
                self.assertEqual(row["progress_source"], "COORDINATOR_OBSERVATION")
                self.assertTrue(row["durable_status_stale"])
                self.assertTrue(row["details_incomplete"])
                observer = JobObserver(app.workspace)
                started = time.monotonic()
                page = observer.call("job_events", {"job_id": ident, "after": 7})
                self.assertEqual(page["next_cursor"], 7)
                self.assertTrue(page["durable_status_stale"])
                self.assertEqual(page["events"], [])
                first = observer.call("job", {"job_id": ident})["progress"]
                self.assertLess(time.monotonic() - started, 2.5)
                time.sleep(1.1)
                second = observer.call("job", {"job_id": ident})["progress"]
                live = coordinator.list(ident)[0]["progress"]
                self.assertGreater(second["elapsed_seconds"], first["elapsed_seconds"] + 0.7)
                self.assertGreater(second["idle_seconds"], first["idle_seconds"] + 0.7)
                self.assertEqual(second["done"], first["done"])
                self.assertAlmostEqual(
                    second["elapsed_seconds"], live["elapsed_seconds"], delta=0.8
                )
                self.assertFalse(second["liveness"]["observation_stale"])
                self.assertGreater(second["liveness"]["worker_checkpoint_age_seconds"], 0.7)
                # The observation freshness contract includes ages from zero to three seconds.
                self.assertGreaterEqual(second["liveness"]["coordinator_heartbeat_age_seconds"], 0)
                self.assertLessEqual(second["liveness"]["coordinator_heartbeat_age_seconds"], 3)
            finally:
                release.set()
                coordinator.close()

    def test_observation_freshness_boundaries_extrapolate_only_time(self):
        journal, row, _, _ = self.recorded_observation()
        observation = json_read(journal.observation_path())
        progress = observation["jobs"][0]["progress"]
        progress.update(
            elapsed_seconds=2, phase_seconds=1, idle_seconds=0.5, done=25, eta_seconds=10
        )
        progress["liveness"].update(worker_checkpoint_age_seconds=0.25, counter_age_seconds=0.5)
        for age, fresh in ((0, True), (3, True), (3.001, False), (-0.001, False)):
            with self.subTest(age=age):
                observation["observed_unix_seconds"] = 1000 - age
                atomic_json(journal.observation_path(), observation)
                with mock.patch("archivist.jobs.time.time", return_value=1000):
                    shown = journal.show(row["id"])["progress"]
                advanced = age if fresh else 0
                self.assertEqual(shown["elapsed_seconds"], 2 + advanced)
                self.assertEqual(shown["phase_seconds"], 1 + advanced)
                self.assertEqual(shown["idle_seconds"], 0.5 + advanced)
                self.assertEqual(shown["done"], 25)
                self.assertEqual(shown["total"], 100)
                self.assertEqual(shown["eta_seconds"], 10 if fresh else None)
                liveness = shown["liveness"]
                self.assertEqual(liveness["worker_checkpoint_age_seconds"], 0.25 + advanced)
                self.assertEqual(liveness["counter_age_seconds"], 0.5 + advanced)
                self.assertEqual(
                    liveness["coordinator_heartbeat_age_seconds"],
                    round(age, 2) if age >= 0 else None,
                )
                self.assertEqual(liveness["observation_stale"], not fresh)
                self.assertEqual(
                    liveness["clock_relation"],
                    "bounded_wall_interval" if fresh else "unknown_or_stale",
                )

    def test_stale_or_future_observation_does_not_extrapolate_time_or_eta(self):
        journal, row, _, _ = self.recorded_observation()
        observation = json_read(journal.observation_path())
        observation["jobs"][0]["progress"].update(
            elapsed_seconds=2, phase_seconds=1, idle_seconds=1, done=25, eta_seconds=10
        )
        for age in (60, -30):
            with self.subTest(age=age):
                observation["observed_unix_seconds"] = 1000 - age
                atomic_json(journal.observation_path(), observation)
                with mock.patch("archivist.jobs.time.time", return_value=1000):
                    shown = journal.show(row["id"])["progress"]
                self.assertEqual(shown["elapsed_seconds"], 2)
                self.assertEqual(shown["done"], 25)
                self.assertIsNone(shown["eta_seconds"])
                self.assertTrue(shown["liveness"]["observation_stale"])
                self.assertEqual(shown["liveness"]["clock_relation"], "unknown_or_stale")

    def test_observation_cannot_establish_terminal_state_or_override_new_attempt(self):
        journal, row, attempt, progress = self.recorded_observation()
        original = json_read(journal.observation_path())
        forged = json.loads(json.dumps(original))
        forged["jobs"][0]["state"] = "COMPLETE"
        atomic_json(journal.observation_path(), forged)
        shown = journal.show(row["id"])
        self.assertEqual(shown["state"], "RUNNING")
        self.assertEqual(shown["observation_error"]["code"], "JOB_OBSERVATION")
        stale = json.loads(json.dumps(original))
        stale["jobs"][0]["control_generation"] += 1
        atomic_json(journal.observation_path(), stale)
        shown = journal.show(row["id"])
        self.assertNotIn("progress_source", shown)
        # A matching old observation also cannot hide a recorded terminal result.
        atomic_json(journal.observation_path(), original)
        progress.finish()
        journal.finish(row["id"], attempt, "COMPLETE", progress.state(), {"verified": True}, None)
        shown = journal.show(row["id"])
        self.assertEqual(shown["state"], "COMPLETE")
        self.assertEqual(shown["result"], {"verified": True})
        self.assertNotIn("progress_source", shown)

    def test_foreign_optional_observation_is_retained_and_does_not_fail_payload(self):
        path = self.workspace / "job-live.json"
        path.write_text("This file is not owned by the liveness protocol.\n", encoding="utf-8")
        before = path.read_bytes()
        self.file("data", b"payload")
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit(
                "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
            deadline = time.monotonic() + 8
            while coordinator.busy() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(coordinator.busy())
            shown = coordinator.list(ident)[0]
            self.assertEqual(shown["state"], "COMPLETE")
            self.assertEqual(path.read_bytes(), before)
        finally:
            coordinator.close()
        self.assertEqual(path.read_bytes(), before)

    def test_current_observation_is_bounded_and_excludes_event_history(self):
        journal, row, _, _ = self.recorded_observation()
        observation = journal.live_observation()
        self.assertEqual(len(observation["jobs"]), 1)
        self.assertEqual(observation["jobs"][0]["id"], row["id"])
        self.assertLess(journal.observation_path().stat().st_size, 256 * 1024)
        self.assertNotIn("arguments", observation["jobs"][0])
        self.assertNotIn("result", observation["jobs"][0])
        self.assertTrue(observation["jobs"][0]["progress"]["events_omitted"])
        self.assertEqual(observation["jobs"][0]["progress"]["events"], [])

    def test_idle_observation_does_not_write_or_pin_workspace_switching(self):
        coordinator = Coordinator(self.app)
        try:
            with mock.patch.object(coordinator.journal, "publish_observation") as publication:
                for _ in range(20):
                    coordinator._publish_observation()
                    self.assertEqual(coordinator._bound_requests, 0)
                    self.assertFalse(coordinator.busy())
                    with coordinator.lock:
                        coordinator.switch_app(self.app)
                publication.assert_not_called()
        finally:
            coordinator.close()
