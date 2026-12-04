"""Live status and stop acceptance do not wait for the work database transaction."""

import concurrent.futures
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_core import Fixture
from archivist.application import Application
from archivist.jobs import Coordinator, Journal
from archivist.progress import Progress
from archivist.util import Problem


class JobStatusTests(Fixture):
    def terminal_history(self, journal, count=150):
        # History pagination does not depend on submitting/cancelling hundreds
        # of jobs while the live worker races a fixture deadline. Seed the
        # already-terminal journal page in one transaction instead.
        created = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        progress = Progress()
        progress.finish()
        with journal.connection() as store:
            store.db.executemany(
                "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,"
                "state,created,updated,completed,progress) VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        "fixture-history-{:04d}".format(number),
                        "scan",
                        "{}",
                        "{}",
                        "fixture-terminal-intent",
                        "CANCELLED",
                        created,
                        created,
                        created,
                        json.dumps(progress.state()),
                    )
                    for number in range(count)
                ],
            )
            store.db.commit()

    def test_status_and_stop_stay_available_during_sql_lock_and_blocked_submission(self):
        locked, release = threading.Event(), threading.Event()
        outcomes = {}

        def worker(store, action, args, progress):
            progress.phase("Controlled database wait", None, "items")
            store.db.execute("BEGIN EXCLUSIVE")
            locked.set()
            if not release.wait(20):
                raise RuntimeError("Test release deadline")
            store.db.rollback()
            progress.check()
            return {"controlled": True}

        with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
            app = Application(self.base / "rollback-workspace")
            app._write = worker
            coordinator = Coordinator(app)
            contender = None
            try:
                ident = coordinator.submit("scan", {"root": str(self.source)})
                self.assertTrue(locked.wait(5))

                def submit():
                    try:
                        outcomes["id"] = coordinator.submit("scan", {"root": str(self.source)})
                    except Exception as exc:
                        outcomes["error"] = exc

                contender = threading.Thread(target=submit)
                contender.start()
                deadline = time.monotonic() + 3
                while coordinator._bound_requests == 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertGreater(coordinator._bound_requests, 0)
                start = time.monotonic()
                rows = coordinator.list()
                self.assertLess(time.monotonic() - start, 1.5)
                row = next(row for row in rows if row["id"] == ident)
                self.assertTrue(row["durable_status_stale"])
                self.assertEqual(row["progress_source"], "WORKER_MEMORY")
                self.assertEqual(row["progress"]["phase"], "Controlled database wait")
                self.assertFalse(row["progress"]["liveness"]["worker_finished"])
                self.assertTrue(row["progress"]["events_omitted"])
                start = time.monotonic()
                control = coordinator.control(ident, "cancel")
                self.assertLess(time.monotonic() - start, 1.5)
                self.assertEqual(control["acceptance"], "DURABLE_INBOX")
                self.assertTrue(control["cancel_requested"])
                self.assertEqual(control["state"], "RUNNING")
                self.assertFalse(release.is_set())
            finally:
                release.set()
                if contender:
                    contender.join(10)
                coordinator.close()
            self.assertFalse(contender.is_alive())
            self.assertNotIn("error", outcomes)
            self.assertEqual(app.call("job", {"job_id": ident})["state"], "CANCELLED")

    def test_older_active_job_is_included_beyond_history_page_and_events_are_explicit(self):
        ready, release = threading.Event(), threading.Event()

        class Waiting:
            workspace = self.workspace

            def call(self, action, args, progress):
                progress.phase("Awaiting fixture", None, "items")
                progress.event("INFO", "DETAIL_ONLY", detail="bounded event")
                ready.set()
                if not release.wait(20):
                    raise RuntimeError("Test release deadline")
                return {"done": True}

        coordinator = Coordinator(Waiting())
        try:
            ident = coordinator.submit("scan", {})
            self.assertTrue(ready.wait(5))
            journal = Journal(self.workspace)
            self.terminal_history(journal)
            self.assertNotIn(ident, {row["id"] for row in journal.list()})
            rows = coordinator.list()
            self.assertIn(ident, {row["id"] for row in rows})
            self.assertLessEqual(len(rows), 116)
            self.assertTrue(all(row["progress"].get("events_omitted") for row in rows))
            self.assertTrue(all(row["progress"]["events"] == [] for row in rows))
            detail = coordinator.list(ident)[0]
            self.assertTrue(
                any(event["code"] == "DETAIL_ONLY" for event in detail["progress"]["events"])
            )
        finally:
            release.set()
            coordinator.close()

    def test_cancelled_before_claim_refreshes_cached_terminal_state(self):
        # Pause exactly between adoption and claim, independently of runner I/O
        # speed and of the monitor's scheduling interval.
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        future = concurrent.futures.Future()
        try:
            with mock.patch.object(coordinator.executor, "submit", return_value=future):
                ident = coordinator.submit("scan", {"root": str(self.source)})
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            self.assertEqual(record["row"]["state"], "QUEUED")
            self.assertTrue(future.set_running_or_notify_cancel())
            try:
                coordinator.run(record, record["row"]["arguments"])
            finally:
                future.set_result(None)
            self.assertEqual(coordinator.journal.show(ident)["state"], "CANCELLED")
            self.assertEqual(record["row"]["state"], "CANCELLED")
            self.assertEqual(coordinator._rows[ident]["state"], "CANCELLED")
            self.assertEqual(record["row"]["attempt_count"], 0)
        finally:
            future.cancel()
            coordinator.close()

    def test_durable_history_page_does_not_resurrect_cancelled_pending_futures(self):
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        try:
            cancelled = set()
            # These futures remain queued behind a worker until it is free to
            # discover the durable cancellation. They are not 17 active jobs.
            with mock.patch.object(
                coordinator.executor,
                "submit",
                side_effect=lambda *args: concurrent.futures.Future(),
            ):
                for _ in range(17):
                    ident = coordinator.submit("scan", {"root": str(self.source)})
                    coordinator.journal.control(ident, "CANCEL")
                    cancelled.add(ident)
            self.terminal_history(coordinator.journal)
            rows = coordinator.list()
            self.assertLessEqual(len(rows), 116)
            self.assertEqual(len(rows), 100)
            self.assertFalse(cancelled.intersection(row["id"] for row in rows))
        finally:
            coordinator.close()

    def test_refused_claim_observes_a_concurrent_explicit_retry_generation(self):
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        future = concurrent.futures.Future()
        claim = Journal.claim

        def retry_after_refusal(journal, ident, owner):
            attempt = claim(journal, ident, owner)
            self.assertIsNone(attempt)
            journal.resume(self.app, ident)
            return attempt

        try:
            with mock.patch.object(coordinator.executor, "submit", return_value=future):
                ident = coordinator.submit("scan", {"root": str(self.source)})
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            self.assertTrue(future.set_running_or_notify_cancel())
            try:
                with mock.patch.object(Journal, "claim", retry_after_refusal):
                    coordinator.run(record, record["row"]["arguments"])
            finally:
                future.set_result(None)
            self.assertEqual(record["row"]["state"], "QUEUED")
            self.assertEqual(record["row"]["control_generation"], 2)
            self.assertEqual(record["row"]["attempt_count"], 0)
            self.assertFalse(record["row"]["cancel_requested"])
        finally:
            future.cancel()
            coordinator.close()

    def test_cancel_churn_is_bounded_with_a_blocked_worker_and_busy_journal(self):
        ready, release = threading.Event(), threading.Event()

        class Waiting:
            workspace = self.workspace

            def call(self, action, args, progress):
                ready.set()
                if not release.wait(20):
                    raise RuntimeError("Test release deadline")
                return {"done": True}

        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(Waiting())
        pending = []
        try:
            active = coordinator.submit("scan", {})
            self.assertTrue(ready.wait(5))
            # Model the monitor adopting 130 independent queue generations
            # before their external cancellation is observed. Only bookkeeping
            # and the already-validated inbox reader are modeled; the blocked
            # running worker, status path and pending Future objects are real.
            template = coordinator.journal.enqueue(self.app, "scan", {"root": str(self.source)})
            coordinator.journal.control(template["id"], "CANCEL")
            with coordinator.lock, mock.patch.object(
                coordinator.executor,
                "submit",
                side_effect=lambda *args: concurrent.futures.Future(),
            ):
                for number in range(130):
                    row = dict(template, id="task-{:016x}".format(number), state="QUEUED")
                    coordinator._schedule(row)
                    pending.append(coordinator.items[row["id"]]["future"])
            self.assertGreater(len(coordinator._rows), 116)
            with mock.patch.object(
                coordinator.journal,
                "list",
                side_effect=sqlite3.OperationalError("database is locked"),
            ), mock.patch.object(
                coordinator.journal,
                "inbox",
                side_effect=Problem("JOB_CONTROL_CORRUPT", "fixture invalid binding"),
            ), self.assertRaises(Problem) as unavailable:
                coordinator.list()
            self.assertEqual(unavailable.exception.code, "JOB_STATUS_BUSY")
            self.assertTrue(all(not future.cancelled() for future in pending))
            with mock.patch.object(
                coordinator.journal,
                "list",
                side_effect=sqlite3.OperationalError("database is locked"),
            ), mock.patch.object(
                coordinator.journal,
                "inbox",
                side_effect=lambda row: (
                    {
                        "generation": row["control_generation"],
                        "requests": [{"request": "CANCEL"}],
                    }
                    if row["id"] != active
                    else None
                ),
            ):
                rows = coordinator.list()
            self.assertLessEqual(len(rows), 116)
            self.assertLessEqual(len(coordinator._rows), 116)
            self.assertLessEqual(len(coordinator.items), 100)
            self.assertTrue(all(future.cancelled() for future in pending))
            live = next(row for row in rows if row["id"] == active)
            self.assertEqual(live["state"], "RUNNING")
            self.assertEqual(live["progress_source"], "WORKER_MEMORY")
            self.assertFalse(live["progress"]["liveness"]["worker_finished"])
            self.assertTrue(live["durable_status_stale"])
        finally:
            release.set()
            # Model jobs have no SQL rows: remove their completed bookkeeping
            # before close attempts real durable stop delivery.
            with coordinator.lock:
                for ident in list(coordinator.items):
                    if ident != active:
                        coordinator.items[ident]["future"].cancel()
                        del coordinator.items[ident]
                        coordinator._rows.pop(ident, None)
            coordinator.close()

    def test_unrecorded_terminal_outcome_remains_visible_after_future_finishes(self):
        class Completed:
            workspace = self.workspace

            def call(self, action, args, progress):
                return {"done": True}

        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(Completed())
        try:
            with mock.patch.object(Journal, "finish", side_effect=OSError("fixture disk full")):
                ident = coordinator.submit("scan", {})
                with self.assertRaisesRegex(OSError, "fixture disk full"):
                    coordinator.items[ident]["future"].result(timeout=10)
            # Later completed work must not evict this unresolved durable
            # RUNNING attempt merely because its worker Future has finished.
            with coordinator.lock:
                for number in range(101):
                    done = concurrent.futures.Future()
                    done.set_result(None)
                    coordinator.items["fixture-stopped-{}".format(number)] = {
                        "future": done,
                        "row": {"state": "CANCELLED"},
                    }
                coordinator._prune_items()
            self.assertIn(ident, coordinator.items)
            self.terminal_history(coordinator.journal)
            for stale in (False, True):
                with self.subTest(durable_status_stale=stale):
                    if stale:
                        with mock.patch.object(
                            coordinator.journal,
                            "list",
                            side_effect=sqlite3.OperationalError("database is locked"),
                        ):
                            rows = coordinator.list()
                    else:
                        rows = coordinator.list()
                    row = next(row for row in rows if row["id"] == ident)
                    self.assertEqual(row["state"], "RUNNING")
                    self.assertEqual(row["progress_source"], "WORKER_MEMORY")
                    self.assertEqual(row["durable_status_stale"], stale)
                    self.assertTrue(row["progress"]["liveness"]["worker_finished"])
                    self.assertFalse(row["terminal_outcome_recorded"])
                    self.assertIn("fixture disk full", row["status_error"]["message"])
                    self.assertLessEqual(len(rows), 116)
        finally:
            coordinator.close()

    def test_queued_inbox_stops_pending_future_and_imports_after_sql_unlock(self):
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        future = concurrent.futures.Future()
        try:
            with mock.patch.object(coordinator.executor, "submit", return_value=future):
                ident = coordinator.submit("scan", {"root": str(self.source)})
            record = coordinator.items[ident]
            with coordinator.journal.connection() as locked:
                locked.db.execute("BEGIN IMMEDIATE")
                control = coordinator.journal.control(ident, "CANCEL")
                self.assertEqual(control["acceptance"], "DURABLE_INBOX")
                coordinator._poll_controls(coordinator.journal, [record])
                self.assertTrue(future.cancelled())
                self.assertEqual(record["row"]["state"], "CANCELLED")
                self.assertEqual(
                    locked.one("SELECT state FROM jobs WHERE id=?", (ident,))["state"], "QUEUED"
                )
                locked.db.rollback()
            # Execute one monitor iteration, which must import this saved
            # generation without scheduling or executing the cancelled work.
            with mock.patch.object(
                coordinator._wake,
                "wait",
                side_effect=lambda _: setattr(coordinator, "closed", True),
            ), mock.patch.object(coordinator.executor, "submit") as submit:
                coordinator._watch()
            submit.assert_not_called()
            saved = coordinator.journal.show(ident)
            self.assertEqual(saved["state"], "CANCELLED")
            self.assertEqual(saved["attempt_count"], 0)
        finally:
            future.cancel()
            coordinator.close()

    def test_queued_inbox_from_an_old_generation_cannot_stop_explicit_retry(self):
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        first, retried = concurrent.futures.Future(), concurrent.futures.Future()
        try:
            with mock.patch.object(coordinator.executor, "submit", return_value=first):
                ident = coordinator.submit("scan", {"root": str(self.source)})
            coordinator.journal.control(ident, "CANCEL")
            coordinator._poll_controls(coordinator.journal, [coordinator.items[ident]])
            self.assertTrue(first.cancelled())
            row = coordinator.journal.resume(self.app, ident)
            with coordinator.lock, mock.patch.object(
                coordinator.executor, "submit", return_value=retried
            ):
                coordinator._schedule(row)
            record = coordinator.items[ident]
            coordinator._poll_controls(coordinator.journal, [record])
            self.assertFalse(retried.cancelled())
            self.assertFalse(record["progress"].cancelled.is_set())
            self.assertEqual(record["row"]["state"], "QUEUED")
            self.assertEqual(record["row"]["control_generation"], 2)
        finally:
            first.cancel()
            retried.cancel()
            coordinator.close()

    def test_started_unbound_future_cannot_cancel_a_new_retry_generation(self):
        calls = []

        class Completed:
            workspace = self.workspace

            def call(self, action, args, progress):
                calls.append(action)
                return {"done": True}

        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(Completed())
        future = concurrent.futures.Future()
        try:
            with mock.patch.object(coordinator.executor, "submit", return_value=future):
                ident = coordinator.submit("scan", {})
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            coordinator.journal.resume(self.app, ident)
            # The executor starts before run binds the claimed generation to
            # control_row. Its cache still describes the cancelled generation.
            self.assertTrue(future.set_running_or_notify_cancel())
            coordinator._poll_controls(coordinator.journal, [record])
            try:
                coordinator.run(record, record["row"]["arguments"])
            finally:
                future.set_result(None)
            saved = coordinator.journal.show(ident)
            self.assertEqual(
                (saved["state"], saved["control_generation"], saved["attempt_count"]),
                ("COMPLETE", 2, 1),
            )
            self.assertEqual(calls, ["scan"])
        finally:
            future.cancel()
            coordinator.close()

    def test_pending_admission_pins_workspace_without_holding_status_lock(self):
        entered, release = threading.Event(), threading.Event()
        coordinator = Coordinator(self.app)
        replacement = Application(self.base / "replacement")
        original = coordinator.journal.enqueue
        result = {}

        def slow(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test release deadline")
            return original(*args, **kwargs)

        def submit():
            try:
                result["id"] = coordinator.submit("scan", {"root": str(self.source)})
            except Exception as exc:
                result["error"] = exc

        thread = threading.Thread(target=submit)
        try:
            with mock.patch.object(coordinator.journal, "enqueue", side_effect=slow):
                thread.start()
                self.assertTrue(entered.wait(3))
                self.assertTrue(coordinator.busy())
                self.assertEqual(coordinator.list(), [])
                with coordinator.lock, self.assertRaises(Problem) as refused:
                    coordinator.switch_app(replacement)
                self.assertEqual(refused.exception.code, "BUSY")
                self.assertEqual(coordinator.app.workspace, self.app.workspace)
                release.set()
                thread.join(5)
            self.assertNotIn("error", result)
        finally:
            release.set()
            thread.join(5)
            coordinator.close()
