"""Live status and stop acceptance do not wait for the work database transaction."""

import threading
import time
from unittest import mock

from test_core import Fixture
from archivist.application import Application
from archivist.jobs import Coordinator, Journal
from archivist.util import Problem


class JobStatusTests(Fixture):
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
            for _ in range(150):
                row = journal.enqueue(self.app, "scan", {"root": str(self.source)})
                journal.control(row["id"], "CANCEL")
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
