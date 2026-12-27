"""GUI service contracts and terminal progress regression boundaries."""

import json
import concurrent.futures
import threading
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from unittest import mock
from pathlib import Path

from test_core import Fixture
from approval_helpers import approved_call, approved_arguments, reviewed_app
from archivist.progress import Progress
from archivist.web import Tasks, make_server
from archivist.util import Problem


class ProgressLifecycleTests(unittest.TestCase):
    def tasks(self, app):
        # Fake payloads still exercise the real persistent queue contract.
        temp = tempfile.TemporaryDirectory(prefix="archivist-jobs-test-")
        self.addCleanup(temp.cleanup)
        app.workspace = Path(temp.name) / "workspace"
        reviewed_app(app.workspace)
        return Tasks(app)

    def test_failed_observer_is_disabled_without_changing_work_or_cancellation(self):
        observer = mock.Mock(side_effect=RuntimeError("x" * 1000))
        progress = Progress(observer)
        progress.phase("Build", total=100, unit="bytes")
        progress.update(50, "file")
        progress.check()
        self.assertIsNone(progress.callback)
        observer.assert_called_once()
        warnings = [
            event
            for event in progress.state()["events"]
            if event["code"] == "PROGRESS_OBSERVER_FAILED"
        ]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(len(warnings[0]["message"]), 500)
        progress.cancelled.set()
        with self.assertRaises(Problem) as error:
            progress.update(51)
        self.assertEqual(error.exception.code, "CANCELLED")

    def test_repeated_reader_phase_resets_total_and_path_for_new_objects(self):
        progress = Progress()
        reader = progress.recovery_callback()
        reader("Hash object", 0, 100, "first")
        reader("Hash object", 50, 100, "first")
        reader("Hash object", 0, 200, "second")
        state = progress.state()
        self.assertEqual((state["done"], state["total"], state["path"]), (0, 200, "second"))
        self.assertEqual(len([event for event in state["events"] if event["code"] == "PHASE"]), 2)
        progress.phase("Publish")
        self.assertEqual(progress.state()["path"], "")

    def test_job_package_scope_is_separate_from_step_and_returned_by_value(self):
        progress = Progress()
        progress.set_overall(1, 3, "built and verified packages")
        progress.set_package("P000002", 2, 3)
        progress.phase("Hash", 1024, "bytes")
        progress.update(512)
        state = progress.state()
        self.assertEqual(state["overall"]["done"], 1)
        self.assertEqual(state["package"]["index"], 2)
        self.assertEqual(state["done"], 512)
        state["overall"]["done"] = 99
        self.assertEqual(progress.state()["overall"]["done"], 1)

    def test_cancelling_a_finished_task_does_not_rewrite_its_progress(self):
        class ImmediateApplication:
            def call(self, action, arguments, progress):
                return {"complete": True}

        tasks = self.tasks(ImmediateApplication())
        try:
            ident = tasks.submit("scan", {"approval": "fixture-model-only"})
            tasks.items[ident]["future"].result(timeout=2)
            before = tasks.list(ident)[0]
            self.assertFalse(tasks.cancel(ident)["cancel_requested"])
            after = tasks.list(ident)[0]
            # Response liveness may advance; durable job content and frozen
            # terminal progress must remain exactly unchanged by late cancel.
            self.assertIsInstance(before["coordinator_responded_at"], str)
            self.assertGreaterEqual(
                after["coordinator_responded_at"], before["coordinator_responded_at"]
            )
            self.assertEqual(after["progress"], before["progress"])
            before.pop("coordinator_responded_at")
            after.pop("coordinator_responded_at")
            self.assertEqual(after, before)
        finally:
            tasks.close()

    def test_close_cancels_queued_futures_and_finishes_their_records(self):
        entered, release = threading.Event(), threading.Event()

        class WaitingApplication:
            def call(self, action, arguments, progress):
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Test worker was not released")
                progress.check()

        tasks = self.tasks(WaitingApplication())
        closer = None
        try:
            tasks.submit("scan", {"approval": "fixture-model-only"})
            self.assertTrue(entered.wait(timeout=2))
            queued = tasks.submit("scan", {"approval": "fixture-model-only"})
            closer = threading.Thread(target=tasks.close)
            closer.start()
            with self.assertRaises(concurrent.futures.CancelledError):
                tasks.items[queued]["future"].result(timeout=2)
            record = tasks.list(queued)[0]
            self.assertEqual(record["state"], "CANCELLED")
            self.assertTrue(record["progress"]["finished"])
            self.assertIn("completed", record)
        finally:
            release.set()
            if closer:
                closer.join(timeout=3)
            else:
                tasks.close()
        self.assertFalse(closer.is_alive())

    def test_successor_cannot_claim_when_predecessor_exits_mid_shutdown(self):
        entered, release, started = threading.Event(), threading.Event(), []

        class WaitingApplication:
            def call(self, action, arguments, progress):
                started.append(progress.job_id)
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Test worker was not released")
                progress.check()

        tasks = self.tasks(WaitingApplication())
        try:
            first = tasks.submit("scan", {"approval": "fixture-model-only"})
            self.assertTrue(entered.wait(timeout=2))
            queued = tasks.submit("scan", {"approval": "fixture-model-only"})
            control = tasks.journal.control
            advanced = threading.Event()

            def stop(ident, *args, **kwargs):
                result = control(ident, *args, **kwargs)
                if ident == first:
                    # Force the executor to take its successor before close
                    # can cancel that Future. The durable job must not start.
                    release.set()
                    tasks.items[queued]["future"].result(timeout=5)
                    advanced.set()
                return result

            with mock.patch.object(tasks.journal, "control", stop):
                tasks.close()
            self.assertTrue(advanced.is_set())
            self.assertEqual(started, [first])
            row = tasks.journal.show(queued)
            self.assertEqual((row["state"], row["attempt_count"]), ("CANCELLED", 0))
        finally:
            release.set()
            tasks.close()

    def test_terminal_timing_is_frozen_and_finish_is_idempotent(self):
        with mock.patch("archivist.progress.time.monotonic", return_value=100) as clock:
            progress = Progress()
            progress.phase("Copy", total=4096, unit="bytes")
            clock.return_value = 110
            progress.advance(1024)
            clock.return_value = 120
            progress.finish()
            first = progress.state()
            clock.return_value = 10000
            progress.finish()
            later = progress.state()
        self.assertEqual(first, later)
        self.assertEqual(later["elapsed_seconds"], 20)
        self.assertTrue(later["finished"])
        self.assertIsNone(later["eta_seconds"])

    def test_cancelled_queued_task_has_terminal_timing_and_completion(self):
        entered = threading.Event()
        release = threading.Event()

        class WaitingApplication:
            def call(self, action, arguments, progress):
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Test worker was not released")
                progress.check()
                return {"complete": True}

        tasks = self.tasks(WaitingApplication())
        try:
            tasks.submit("scan", {"approval": "fixture-model-only"})
            self.assertTrue(entered.wait(timeout=2))
            queued = tasks.submit("scan", {"approval": "fixture-model-only"})
            tasks.cancel(queued)
            first = tasks.list(queued)[0]
            time.sleep(0.02)
            later = tasks.list(queued)[0]
            self.assertEqual(later["state"], "CANCELLED")
            self.assertIn("completed", later)
            self.assertTrue(later["progress"]["finished"])
            self.assertEqual(
                first["progress"]["elapsed_seconds"], later["progress"]["elapsed_seconds"]
            )
        finally:
            release.set()
            tasks.close()


class GuiServiceContractTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server = make_server(self.app, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.tasks.close()
        self.thread.join(timeout=3)
        super().tearDown()

    def request(self, path, body=None):
        headers = {
            "X-AP20-Token": self.server.session_token,
            "X-AP20-Workspace": self.server.tasks.workspace_generation,
        }
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    def read(self, action, arguments):
        query = urllib.parse.urlencode({"action": action, "args": json.dumps(arguments)})
        return self.request("/api/read?" + query)

    def test_desktop_request_memory_is_shared_until_dispatch_returns(self):
        from archivist import resources

        self.addCleanup(resources.window, fresh=True)
        writing, release = threading.Event(), threading.Event()

        def hold(action, args, generation):
            writing.set()
            if not release.wait(15):
                raise AssertionError("Timed out waiting for competing request")
            return "accepted"

        small = {"action": "verify", "args": {"paths": ["x" * 2500]}}
        large = {"action": "verify", "args": {"paths": ["x" * 128] * 8192}}
        with mock.patch.object(
            resources, "headroom", return_value=65536
        ) as free, mock.patch.object(
            self.server.tasks, "submit", side_effect=hold
        ) as submit, mock.patch.object(
            self.server.tasks, "cancel", return_value={"cancel_requested": True}
        ), concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            other = pool.submit(self.request, "/api/task", small)
            try:
                self.assertTrue(writing.wait(10))
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    self.request("/api/task", small)
                with caught.exception as reply:
                    problem = json.load(reply)["error"]
                self.assertEqual(problem["code"], "REQUEST_SIZE")
                self.assertEqual(submit.call_count, 1)
                self.assertTrue(self.request("/api/cancel", {"id": "running"})["cancel_requested"])
            finally:
                release.set()
            self.assertEqual(other.result(timeout=10)["task_id"], "accepted")
            self.assertEqual(self.request("/api/task", small)["task_id"], "accepted")
            free.return_value = 128 << 20
            self.assertEqual(self.request("/api/task", large)["task_id"], "accepted")
            self.assertEqual(submit.call_args[0][1], large["args"])

    def test_follow_up_can_reuse_request_budget_before_first_handler_exits(self):
        from archivist import resources

        self.addCleanup(resources.window, fresh=True)
        handler = self.server.RequestHandlerClass
        send = handler.finish_reply
        body = {"action": "verify", "args": {"paths": ["x" * 2500]}}
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                sent, finish, done = threading.Event(), threading.Event(), threading.Event()

                def slow_return(instance, raw):
                    send(instance, raw)
                    if not sent.is_set():
                        sent.set()
                        finish.wait(10)
                        done.set()

                first = Problem("BUSY", "Busy") if rejected else "first"
                with mock.patch.object(
                    resources, "headroom", return_value=65536
                ), mock.patch.object(handler, "finish_reply", slow_return), mock.patch.object(
                    self.server.tasks, "submit", side_effect=[first, "second"]
                ):
                    try:
                        if rejected:
                            with self.assertRaises(urllib.error.HTTPError) as caught:
                                self.request("/api/task", body)
                            with caught.exception as reply:
                                self.assertEqual(json.load(reply)["error"]["code"], "BUSY")
                        else:
                            self.assertEqual(self.request("/api/task", body)["task_id"], "first")
                        self.assertTrue(sent.wait(5))
                        self.assertEqual(self.request("/api/task", body)["task_id"], "second")
                        self.assertFalse(done.is_set())
                    finally:
                        finish.set()
                        self.assertTrue(done.wait(5))

    def test_archive_open_agrees_across_http_application_and_copied_intent(self):
        import subprocess
        import zipfile

        path = self.base / "résumé & data.bin"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("example", b"data")
            archive.writestr("next", b"two")
        args = {"input": str(path), "limit": 1, "format": "auto"}
        report = self.app.describe_operation("archive_open", args)
        self.assertTrue(report["command"]["copyable"], report["blockers"])
        direct = self.app.call("archive_open", args)
        self.assertEqual(self.read("archive_open", args), direct)
        self.assertEqual(direct["entries"][0]["path"], "example")
        self.assertEqual(direct["files_hashed"], 0)
        copied = json.loads(
            subprocess.check_output(
                report["command"]["argv"] + ["--json", "--quiet", "--yes"], cwd=self.base
            )
        )
        self.assertEqual(copied, direct)
        page = self.read("archive_open", {**args, "cursor": direct["next_cursor"]})
        self.assertEqual(page["entries"][0]["path"], "next")
        self.assertIsNone(page["next_cursor"])

    def test_plan_from_http_review_and_pasted_command_have_identical_decisions(self):
        import subprocess

        self.file("plan input & résumé")
        args = {"snapshots": [self.scan()["snapshot_id"]], "policy": {"codec": "gzip"}}
        self.source.rename(self.base / "offline")
        from archivist.web import desktop_arguments, desktop_values

        review = self.read("preflight_plan", args)
        native = self.app.call("preflight_plan", args)
        self.assertEqual(review, desktop_values(native))
        decoded = desktop_arguments("plan", review["arguments"])
        self.assertEqual(decoded, native["arguments"])
        self.assertEqual(review["write_targets"], [])
        report = self.app.describe_operation("plan", decoded)
        self.assertTrue(report["command"]["copyable"], report["blockers"])
        self.assertEqual(report["authority"]["preflight_action"], "preflight_plan")
        self.assertNotIn(review["approval"], json.dumps(report["command"]))
        self.assertEqual(self.app.call("plans"), [])
        direct = self.app.call("plan", {**decoded, "approval": review["approval"]})
        copied = json.loads(
            subprocess.check_output(
                report["command"]["argv"] + ["--json", "--quiet", "--yes"], cwd=self.base
            )
        )
        self.assertEqual(copied["fingerprint"], direct["fingerprint"])
        self.assertEqual(copied["counts"], direct["counts"])
        self.assertNotEqual(copied["id"], direct["id"])

    def test_browser_wire_preserves_large_values_without_coercing_names(self):
        from archivist.web import desktop_arguments, desktop_values

        values = [
            sign * ((1 << power) + delta)
            for sign in (-1, 1)
            for power in (8, 15, 16, 31, 32, 53, 63, 64, 127)
            for delta in range(-2, 3)
        ]
        payload = {"items": [{"value": n} for n in values], "missing": None, "valid": True}
        with mock.patch.object(self.app, "call", return_value=payload):
            result = self.read("plans", {})
        self.assertEqual(
            [r["value"] for r in result["items"]], [n if abs(n) < 2**53 else str(n) for n in values]
        )
        self.assertIs(result["valid"], True)
        self.assertIsNone(result["missing"])
        self.assertEqual(payload["items"][-1]["value"], values[-1])
        name = str(2**53 + 1)
        args = {
            "move": {
                "node_ids": [1, 2**53 + 1, 2**63 - 1],
                "keep_node_ids": [2**53 + 2],
                "target": name,
            }
        }
        self.assertEqual(desktop_arguments("revise", desktop_values(args)), args)
        self.assertEqual(desktop_arguments("preflight_revise", desktop_values(args)), args)
        for bad in ("00", " 1", "1.5", "３", True, 2**53, str(2**63)):
            with self.assertRaises(Problem):
                desktop_arguments("browse", {"node_id": bad})

    def test_browse_large_node_round_trip_against_real_database(self):
        from archivist.store import Store

        self.file("first")
        sid = self.scan()["snapshot_id"]
        with Store(self.workspace) as store:
            store.db.execute(
                "INSERT INTO nodes(id,snapshot_key,parent,name,kind,eligible) SELECT ?,snapshot_key,id,'gap','file',0 FROM nodes WHERE snapshot_key=(SELECT id FROM observation_keys WHERE snapshot_id=?) AND parent IS NULL",
                (2**53 + 10, sid),
            )
            store.commit()
        self.file("folder/child")
        sid = self.scan()["snapshot_id"]
        root = self.read("browse", {"snapshot_id": sid})
        child = next(n for n in root["rows"] if n["name"] == "folder")
        self.assertIsInstance(child["id"], str)
        result = self.read("browse", {"snapshot_id": sid, "node_id": child["id"]})
        self.assertEqual(result["directory"]["id"], child["id"])
        self.assertEqual(result["rows"][0]["name"], "child")
        self.assertIsInstance(result["rows"][0]["mtime_ns"], str)

    def test_off_page_package_detail_and_move_search_use_real_catalogue(self):
        for number in range(105):
            self.file(f"Project-{number:03d}/notes.txt", b"notes")
        plan = self.plan()
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        first = next(package for package in packages if package["kind"] == "data")
        revised = approved_call(
            self.app,
            "revise",
            {
                "plan_id": plan["id"],
                "codec_changes": {first["id"]: {"codec": "gzip", "level": 5}},
            },
        )
        later_page = self.read("packages", {"plan_id": revised["id"], "offset": 100})
        self.assertGreater(later_page["total"], 100)
        self.assertNotIn(first["id"], [package["id"] for package in later_page["packages"]])
        detail = self.read("package", {"plan_id": revised["id"], "package_id": first["id"]})
        self.assertEqual((detail["codec"], detail["level"]), ("gzip", 5))
        targets = self.read(
            "packages",
            {
                "plan_id": revised["id"],
                "query": "Project-104",
                "kind": "data",
                "snapshot_id": detail["snapshot_id"],
                "exclude_package_id": detail["id"],
            },
        )
        self.assertEqual(targets["total"], 1)
        self.assertEqual(targets["packages"][0]["anchor"], "Project-104")

    def test_completed_http_task_remains_complete_without_clock_growth(self):
        self.file("notes.txt", b"notes")
        submitted = self.request(
            "/api/task",
            {
                "action": "scan",
                "args": approved_arguments(
                    self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
                ),
            },
        )
        deadline = time.monotonic() + 5
        record = None
        while time.monotonic() < deadline:
            record = self.request("/api/task/" + submitted["task_id"])
            if record["state"] not in ("RUNNING", "QUEUED"):
                break
            time.sleep(0.01)
        self.assertEqual(record["state"], "COMPLETE", record)
        time.sleep(0.03)
        later = self.request("/api/task/" + submitted["task_id"])
        self.assertEqual(record["progress"], later["progress"])
        self.assertTrue(later["progress"]["finished"])


if __name__ == "__main__":
    unittest.main()
