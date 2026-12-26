"""Live status and stop acceptance do not wait for the work database transaction."""

import concurrent.futures
import contextlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_arguments, reviewed_app
from archivist import resources
from archivist.jobs import Coordinator, Journal, dispatch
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
            app = reviewed_app(self.base / "rollback-workspace")
            app._write = worker
            scan_args = approved_arguments(app, "scan", {"root": str(self.source)})
            coordinator = Coordinator(app)
            contender = None
            try:
                ident = coordinator.submit("scan", scan_args)
                self.assertTrue(locked.wait(5))

                def submit():
                    try:
                        outcomes["id"] = coordinator.submit("scan", scan_args)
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
                stopped = coordinator.list(ident)[0]
                self.assertEqual(stopped["state"], "RUNNING")
                self.assertTrue(stopped["cancel_requested"])
                self.assertTrue(stopped["progress"]["cancel_requested"])
                self.assertFalse(release.is_set())
            finally:
                release.set()
                if contender:
                    contender.join(10)
                coordinator.close()
            self.assertFalse(contender.is_alive())
            self.assertNotIn("error", outcomes)
            self.assertEqual(app.call("job", {"job_id": ident})["state"], "CANCELLED")

    def test_large_pages_and_out_of_range_positions_share_one_boundary(self):
        journal = Journal(self.workspace)
        self.terminal_history(journal, 1103)
        high = resources.Window(256 * resources.MIB)
        with mock.patch.object(resources, "window", return_value=high):
            first = self.app.call("jobs", {"limit": 1100, "compact": True})
            last = self.app.call("jobs", {"limit": 1100, "compact": True, "offset": 1100})
            self.assertEqual((len(first), len(last)), (1100, 3))
            ids = [row["id"] for row in first + last]
            self.assertEqual(len(set(ids)), 1103)
            selected = self.app.call("jobs", {"job_ids": ids, "limit": len(ids)})
            self.assertEqual([row["id"] for row in selected], ids)
            self.assertEqual(self.app.call("volumes", {"limit": 1100}), [])
        for action in ("jobs", "volumes"):
            for args in ({"offset": True}, {"offset": 1.5}, {"limit": 2.5}, {"offset": 1 << 63}):
                with self.subTest(action=action, args=args), self.assertRaises(Problem) as refused:
                    self.app.call(action, args)
                self.assertEqual(refused.exception.code, "PAGE")
        with self.assertRaises(Problem) as refused:
            journal.events(ids[0], after=1 << 63)
        self.assertEqual(refused.exception.code, "PAGE")

    def test_selected_summaries_preserve_requested_order_across_history_pages(self):
        journal = Journal(self.workspace)
        self.terminal_history(journal, 1001)
        ids = [f"fixture-history-{n:04d}" for n in range(1000)]
        with journal.connection() as store:
            # Even malformed heavy columns must not be read as part of status.
            store.db.execute("UPDATE jobs SET arguments='unread',result='unread'")
            store.db.commit()
        page = self.app.call("jobs", {"job_ids": ids, "limit": 1000, "compact": True})
        self.assertEqual([row["id"] for row in page], ids)
        self.assertTrue(all("arguments" not in row and "result" not in row for row in page))
        chosen = self.app.call("jobs", {"job_ids": [ids[-1], "missing", ids[0]]})
        self.assertEqual([row["id"] for row in chosen], [ids[-1], ids[0]])
        for args in (
            {"job_ids": ids},
            {"job_ids": [ids[0]], "offset": 1},
            {"job_ids": [ids[0]], "include_active": True},
            {"job_ids": [ids[0], ids[0]]},
            {"job_ids": [None]},
            {"job_ids": []},
            {"job_ids": "any"},
        ):
            with self.subTest(args=str(args)[:50]), self.assertRaises(Problem):
                self.app.call("jobs", args)

    def test_queue_beyond_the_live_window_drains_each_intent_once(self):
        ready, release = threading.Event(), threading.Event()
        ran = []
        app = self.app

        class Waiting:
            workspace = self.workspace

            def call(self, action, args, progress):
                if action != "scan":
                    return app.call(action, args, progress)
                ran.append(progress.job_id)
                ready.set()
                if not release.wait(45):
                    raise RuntimeError("worker release timed out")
                return {"verified": True}

        args = approved_arguments(self.app, "scan", {"root": str(self.source)})
        coordinator = Coordinator(Waiting())
        try:
            first = coordinator.submit("scan", args)
            self.assertTrue(ready.wait(5))
            ids = [first]
            for n in range(24):
                ids.append(coordinator.submit("scan", args, idempotency_key=f"waiting-{n}"))
            self.assertEqual(
                coordinator.submit("scan", args, idempotency_key="waiting-23"), ids[-1]
            )
            self.assertLessEqual(len(coordinator.items), 16)
            pending = ids.pop()
            coordinator.control(pending, "pause", expected_generation=1)
            resumed = coordinator.control(pending, "resume", expected_generation=1)
            self.assertEqual(resumed["control_generation"], 2)
            ids.append(pending)
            omitted = ids.pop(-2)
            coordinator.control(omitted, "cancel", expected_generation=1)
            coordinator._publish_observation()
            live = coordinator.journal.live_observation()
            self.assertLessEqual(len(live["jobs"]), 16)
            self.assertIn(first, {row["id"] for row in live["jobs"]})
            self.terminal_history(coordinator.journal)
            self.assertIn(first, {row["id"] for row in coordinator.list()})
            self.assertEqual(coordinator.list(pending)[0]["state"], "QUEUED")
            release.set()
            deadline = time.monotonic() + 40
            while coordinator.busy() and time.monotonic() < deadline:
                time.sleep(0.03)
            self.assertFalse(coordinator.busy())
            self.assertCountEqual(ran, ids)
            self.assertEqual(coordinator.journal.show(omitted)["state"], "CANCELLED")
            self.assertEqual(coordinator.journal.show(pending)["result"], {"verified": True})
            with coordinator.lock:
                for record in coordinator.items.values():
                    self.assertNotIn("arguments", record["row"])
                    self.assertNotIn("result", record["row"])
        finally:
            release.set()
            coordinator.close()

    def test_shutdown_revisits_disk_backlog_after_writer_releases_exclusive_lock(self):
        locked = threading.Event()
        journal = Journal(self.workspace)
        args = approved_arguments(self.app, "scan", {"root": str(self.source)})
        ids = [journal.enqueue(self.app, "scan", args)["id"] for _ in range(20)]

        class Waiting:
            workspace = self.workspace

            def call(self, action, args, progress):
                with journal.connection() as writer:
                    writer.db.execute("BEGIN EXCLUSIVE")
                    locked.set()
                    try:
                        if not progress.cancelled.wait(20):
                            raise RuntimeError("stop never arrived")
                    finally:
                        writer.db.rollback()
                    progress.check()

        coordinator = Coordinator(Waiting())
        try:
            self.assertTrue(locked.wait(10))
        finally:
            coordinator.close()
        rows = journal.list()
        self.assertCountEqual([r["id"] for r in rows], ids)
        self.assertEqual({r["state"] for r in rows}, {"CANCELLED"})
        self.assertEqual(sum(r["attempt_count"] for r in rows), 1)

    def test_shutdown_cancels_unclaimed_work_past_a_full_history_page(self):
        journal = Journal(self.workspace)
        prototype = journal.enqueue(
            self.app, "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
        )
        with journal.connection() as store:
            store.db.executemany(
                "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,"
                "created,updated,progress) SELECT ?,action,arguments,settings_origins,intent_digest,"
                "state,created,updated,progress FROM jobs WHERE id=?",
                [(f"task-{number:016x}", prototype["id"]) for number in range(131)],
            )
            store.db.commit()
        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(self.app)
        try:
            self.assertEqual(len(coordinator.list()), 116)
            with coordinator.lock:
                for row in journal.list(offset=100):
                    coordinator._remember(row)
            self.assertLessEqual(len(coordinator._rows), 116)
            self.assertTrue(coordinator.busy())
        finally:
            coordinator.close()
        with journal.connection() as store:
            states = dict(store.db.execute("SELECT state,COUNT(*) FROM jobs GROUP BY state"))
        self.assertEqual(states, {"CANCELLED": 132})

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
            ident = coordinator.submit(
                "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            self.assertEqual(record["row"]["state"], "QUEUED")
            self.assertTrue(future.set_running_or_notify_cancel())
            try:
                coordinator.run(record)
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
                    ident = coordinator.submit(
                        "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                    )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            self.assertTrue(future.set_running_or_notify_cancel())
            try:
                with mock.patch.object(Journal, "claim", retry_after_refusal):
                    coordinator.run(record)
            finally:
                future.set_result(None)
            self.assertEqual(record["row"]["state"], "QUEUED")
            self.assertEqual(record["row"]["control_generation"], 2)
            self.assertEqual(record["row"]["attempt_count"], 0)
            self.assertFalse(record["row"]["cancel_requested"])
            with coordinator.lock:
                coordinator._schedule(record["row"])
                retried = coordinator.items[ident]["future"]
            self.assertIsNot(retried, future)
            retried.result(timeout=10)
            saved = coordinator.journal.show(ident)
            self.assertEqual(
                (saved["state"], saved["control_generation"], saved["attempt_count"]),
                ("COMPLETE", 2, 1),
            )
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
            active = coordinator.submit(
                "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
            self.assertTrue(ready.wait(5))
            # Model the monitor adopting 130 independent queue generations
            # before their external cancellation is observed. Only bookkeeping
            # and the already-validated inbox reader are modeled; the blocked
            # running worker, status path and pending Future objects are real.
            template = coordinator.journal.enqueue(
                self.app, "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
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
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
            record = coordinator.items[ident]
            coordinator.journal.control(ident, "CANCEL")
            coordinator.journal.resume(self.app, ident)
            # The executor starts before run binds the claimed generation to
            # control_row. Its cache still describes the cancelled generation.
            self.assertTrue(future.set_running_or_notify_cancel())
            coordinator._poll_controls(coordinator.journal, [record])
            try:
                coordinator.run(record)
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

    def test_delayed_direct_control_acknowledgement_cannot_stop_explicit_retry(self):
        for action in ("cancel", "pause"):
            for interleaving in ("unbound", "pending-replacement", "bound-replacement"):
                with self.subTest(action=action, interleaving=interleaving):
                    entered, release = threading.Event(), threading.Event()
                    calls, futures, threads = [], [], []

                    class Completed:
                        workspace = self.workspace

                        def call(self, operation, args, progress):
                            entered.set()
                            if not release.wait(10):
                                raise RuntimeError("Test release deadline")
                            progress.check()
                            calls.append(operation)
                            return {"done": True}

                    with mock.patch.object(Coordinator, "_watch"):
                        coordinator = Coordinator(Completed())
                    first = concurrent.futures.Future()
                    futures.append(first)

                    def execute(record, future):
                        try:
                            coordinator.run(record)
                        except BaseException as exc:
                            future.set_exception(exc)
                        else:
                            future.set_result(None)

                    def delayed_dispatch(app, operation, args):
                        result = dispatch(app, operation, args)
                        resumed = coordinator.journal.resume(self.app, args["job_id"])
                        if interleaving == "unbound":
                            self.assertTrue(first.set_running_or_notify_cancel())
                        else:
                            # Another observer stopped the old pending Future
                            # and adopted the explicitly resumed generation.
                            self.assertTrue(first.cancel())
                            replacement = concurrent.futures.Future()
                            futures.append(replacement)
                            with coordinator.lock, mock.patch.object(
                                coordinator.executor, "submit", return_value=replacement
                            ):
                                coordinator._schedule(resumed)
                            if interleaving == "bound-replacement":
                                self.assertTrue(replacement.set_running_or_notify_cancel())
                                worker = threading.Thread(
                                    target=execute,
                                    args=(coordinator.items[args["job_id"]], replacement),
                                )
                                threads.append(worker)
                                worker.start()
                                self.assertTrue(entered.wait(5))
                        # The receipt still describes the old generation, even
                        # though a newer pending or running record now exists.
                        return result

                    try:
                        with mock.patch.object(coordinator.executor, "submit", return_value=first):
                            ident = coordinator.submit(
                                "scan",
                                approved_arguments(self.app, "scan", {"root": str(self.source)}),
                            )
                        with mock.patch("archivist.jobs.dispatch", side_effect=delayed_dispatch):
                            result = coordinator.control(ident, action)
                        record = coordinator.items[ident]
                        future = record["future"]
                        self.assertEqual(result["control_generation"], 1)
                        self.assertFalse(future.cancelled())
                        self.assertFalse(record["progress"].cancelled.is_set())
                        self.assertFalse(record["progress"].paused.is_set())
                        release.set()
                        if not threads:
                            if interleaving == "pending-replacement":
                                self.assertTrue(future.set_running_or_notify_cancel())
                            execute(record, future)
                        future.result(timeout=10)
                        saved = coordinator.journal.show(ident)
                        self.assertEqual(
                            (saved["state"], saved["control_generation"], saved["attempt_count"]),
                            ("COMPLETE", 2, 1),
                        )
                        self.assertEqual(calls, ["scan"])
                    finally:
                        release.set()
                        for worker in threads:
                            worker.join(10)
                            self.assertFalse(worker.is_alive())
                        for future in futures:
                            if not future.done() and not future.cancel():
                                future.set_result(None)
                        coordinator.close()

    def test_old_worker_cannot_downgrade_an_observed_retry_generation(self):
        for claimed in (False, True):
            with self.subTest(new_generation_claimed=claimed):
                with mock.patch.object(Coordinator, "_watch"):
                    coordinator = Coordinator(self.app)
                future = concurrent.futures.Future()
                attempt = None
                try:
                    with mock.patch.object(coordinator.executor, "submit", return_value=future):
                        ident = coordinator.submit(
                            "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                        )
                    record = coordinator.items[ident]
                    record["progress"].phase("Old generation")
                    coordinator.journal.control(ident, "CANCEL")
                    coordinator.journal.resume(self.app, ident)
                    if claimed:
                        self.assertTrue(future.set_running_or_notify_cancel())
                        attempt = coordinator.journal.claim(ident, coordinator.owner)
                        self.assertIsNotNone(attempt)
                    current = next(row for row in coordinator.list() if row["id"] == ident)
                    expected_state = "RUNNING" if claimed else "QUEUED"
                    self.assertEqual(
                        (current["control_generation"], current["state"]), (2, expected_state)
                    )
                    self.assertEqual(current["progress_source"], "DURABLE_JOURNAL")
                    self.assertNotEqual(current["progress"]["phase"], "Old generation")
                    with mock.patch.object(
                        coordinator.journal,
                        "list",
                        side_effect=sqlite3.OperationalError("database is locked"),
                    ):
                        cached = next(row for row in coordinator.list() if row["id"] == ident)
                    self.assertEqual(
                        (cached["control_generation"], cached["state"]), (2, expected_state)
                    )
                    self.assertFalse(cached["cancel_requested"])
                    self.assertEqual(cached["progress_source"], "CACHED_DURABLE")
                    self.assertTrue(cached["durable_status_stale"])
                    self.assertEqual(coordinator._rows[ident]["control_generation"], 2)
                finally:
                    if attempt:
                        coordinator.journal.finish(
                            ident, attempt, "COMPLETE", Progress().state(), {"fixture": True}
                        )
                    if not future.done() and not future.cancel():
                        future.set_result(None)
                    coordinator.close()

    def test_acceptance_returns_when_worker_claims_before_submission_finishes(self):
        for operation in ("submit", "resume"):
            with self.subTest(operation=operation):
                entered, release = threading.Event(), threading.Event()
                adopted = []
                with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
                    app = reviewed_app(self.base / (operation + "-acceptance"))

                    def payload(store, action, args, progress):
                        store.db.execute("BEGIN EXCLUSIVE")
                        entered.set()
                        if not release.wait(10):
                            raise RuntimeError("Test release deadline")
                        store.db.rollback()
                        progress.check()
                        return {"controlled": True}

                    app._write = payload
                    scan_args = approved_arguments(app, "scan", {"root": str(self.source)})
                    with mock.patch.object(Coordinator, "_watch"):
                        coordinator = Coordinator(app)
                    journal = coordinator.journal
                    connection, control_lock = journal.connection, journal.control_lock

                    def adopt():
                        # Model an ordinary monitor claim after commit, before
                        # the submitting thread publishes its response.
                        with connection(impatient=True) as store:
                            row = store.one("SELECT * FROM jobs WHERE state='QUEUED'")
                        with coordinator.lock:
                            coordinator._schedule(journal.decode(row))
                            adopted.append(row["id"])
                        self.assertTrue(entered.wait(5))

                    @contextlib.contextmanager
                    def observed_connection(*args, **kwargs):
                        # A short test-only SQLite wait makes the broken
                        # post-commit reread fail without a ten-second delay.
                        with connection(impatient=True) as store:
                            yield store
                        if operation == "submit" and not adopted:
                            adopt()

                    @contextlib.contextmanager
                    def observed_control_lock():
                        with control_lock():
                            yield
                        if operation == "resume" and not adopted:
                            adopt()

                    try:
                        if operation == "resume":
                            row = journal.enqueue(
                                app,
                                "scan",
                                approved_arguments(app, "scan", {"root": str(self.source)}),
                            )
                            ident = row["id"]
                            journal.control(ident, "PAUSE")
                        with mock.patch.object(journal, "connection", observed_connection):
                            if operation == "submit":
                                ident = coordinator.submit("scan", scan_args)
                            else:
                                with mock.patch.object(
                                    journal, "control_lock", observed_control_lock
                                ):
                                    accepted = journal.resume(app, ident)
                                self.assertEqual(accepted["control_generation"], 2)
                        self.assertEqual(adopted, [ident])
                        self.assertFalse(release.is_set())
                        self.assertFalse(coordinator.items[ident]["future"].done())
                        # Initial admission must not overwrite the later RUNNING
                        # binding, which keeps cancellation available under SQL.
                        binding = json.loads(journal.binding_path(ident).read_text())
                        self.assertEqual(binding["state"], "RUNNING")
                        self.assertEqual(
                            binding["control_generation"], 1 if operation == "submit" else 2
                        )
                        self.assertEqual(coordinator.items[ident]["row"]["state"], "RUNNING")
                    finally:
                        release.set()
                        coordinator.close()

    def test_delayed_enqueue_snapshot_keeps_the_completed_worker(self):
        class Completed:
            workspace = self.workspace

            def call(self, action, args, progress):
                return {"done": True}

        with mock.patch.object(Coordinator, "_watch"):
            coordinator = Coordinator(Completed())
        enqueue = coordinator.journal.enqueue

        def adopted_before_response(*args, **kwargs):
            accepted = enqueue(*args, **kwargs)
            with coordinator.lock:
                coordinator._schedule(accepted)
                future = coordinator.items[accepted["id"]]["future"]
            future.result(timeout=10)
            self.assertEqual(accepted["state"], "QUEUED")
            return accepted

        try:
            with mock.patch.object(
                coordinator.journal, "enqueue", side_effect=adopted_before_response
            ), mock.patch.object(
                coordinator.executor, "submit", wraps=coordinator.executor.submit
            ) as submitted:
                ident = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
            self.assertEqual(submitted.call_count, 1)
            self.assertEqual(coordinator.items[ident]["row"]["state"], "COMPLETE")
            self.assertEqual(coordinator._rows[ident]["state"], "COMPLETE")
            self.assertEqual(coordinator.journal.show(ident)["attempt_count"], 1)
        finally:
            coordinator.close()

    def test_pending_admission_pins_workspace_without_holding_status_lock(self):
        entered, release = threading.Event(), threading.Event()
        coordinator = Coordinator(self.app)
        replacement = reviewed_app(self.base / "replacement")
        original = coordinator.journal.enqueue
        result = {}

        def slow(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test release deadline")
            return original(*args, **kwargs)

        def submit():
            try:
                result["id"] = coordinator.submit(
                    "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
                )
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
