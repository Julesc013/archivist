"""Service, publication and interruption boundaries, not implementation mock counts."""

import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock
from test_core import Fixture, ROOT
from approval_helpers import approved_arguments, reviewed_restore, approved_call
from archivist import artifacts, recovery
from archivist.application import Application
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, atomic_json, canonical, hash_file, json_read
from archivist.web import make_server


class HttpTests(Fixture):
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
        self.thread.join()
        super().tearDown()

    def request(self, path, body=None, auth=True, headers=None):
        h = (
            {
                "X-AP20-Token": self.server.session_token,
                "X-AP20-Workspace": self.server.tasks.workspace_generation,
            }
            if auth
            else {}
        )
        if headers:
            h.update(headers)
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + path, data=raw, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as r:
            return r.code, r.read(), r.headers

    def test_entire_public_asset_set_is_served(self):
        status, raw, headers = self.request("/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn(b"Archivist", raw)
        self.assertIn(b"/bootstrap.js", raw)
        self.assertIn(b"/app.css", raw)
        for path, mime in [
            ("/bootstrap.js", "javascript"),
            ("/app.js", "javascript"),
            ("/acquisition.js", "javascript"),
            ("/app.css", "css"),
        ]:
            status, raw, headers = self.request(path, auth=False)
            self.assertEqual(status, 200)
            self.assertGreater(len(raw), 100)
            self.assertIn(mime, headers["Content-Type"])
            if path == "/bootstrap.js":
                self.assertIn(b"/app.js", raw)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_source_code_and_traversal_not_served(self):
        for path in [
            "/application.py",
            "/../ap20/application.py",
            "/workspace.sqlite",
            "/missing.js",
        ]:
            self.assertEqual(self.request(path)[0], 404)

    def test_api_requires_token(self):
        self.assertEqual(self.request("/api/read?action=status", auth=False)[0], 403)
        self.assertEqual(self.request("/api/read?action=status")[0], 200)

    def other_workspace(self):
        path = self.base / "other-workspace"
        app = Application(path, workspace_approval=Application.review_workspace(path)["approval"])
        app.call("status")
        return app

    def switch_workspace(self, app):
        # The HTTP caller explicitly approves this exact control-workspace binding.
        review = Application.review_workspace(app.workspace)
        return self.request(
            "/api/workspace", {"path": str(app.workspace), "approval": review["approval"]}
        )

    def test_journalled_reconciliation_uses_the_bound_control_route(self):
        status, raw, _ = self.request("/api/read?action=job_reconcile")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "ACTION")
        status, raw, _ = self.request("/api/job-control", {"id": "missing", "action": "reconcile"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "JOB")

    def test_passive_json_read_accepts_large_selections_and_keeps_action_boundaries(self):
        args = {"packages": ["P%06d" % number for number in range(10000)]}
        body = {"action": "packages", "args": args}
        self.assertGreater(len(json.dumps(body)), 65536)
        with mock.patch.object(self.app, "call", return_value={"ok": True}) as call:
            code, raw, _ = self.request("/api/read", body)
            self.assertEqual(code, 200, raw)
            call.assert_called_once_with("packages", args)
            call.reset_mock()
            for rejected, reason in (
                ({"action": "scan"}, "ACTION"),
                ({"action": "ram_plan", "args": {"retain": True}}, "RAM_OPTIONS"),
                ({"action": "ram_plan", "args": {"recover_job": "j"}}, "RAM_OPTIONS"),
                ({"action": "status", "args": []}, "ARGUMENTS"),
                ({"action": "status", "approval": "unexpected"}, "ARGUMENTS"),
            ):
                with self.subTest(rejected=rejected):
                    code, raw, _ = self.request("/api/read", rejected)
                    self.assertEqual(code, 400)
                    self.assertEqual(json.loads(raw)["error"]["code"], reason)
            call.assert_not_called()

    def test_desktop_exact_job_summaries_use_the_bound_workspace(self):
        args = approved_arguments(
            self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
        )
        job = self.app.call("job_submit", {"action": "scan", "arguments": args})
        query = {"job_ids": ["missing", job["id"]], "compact": True, "impatient": True}
        path = "/api/read?action=jobs&args=" + urllib.parse.quote(json.dumps(query))
        status, raw, _ = self.request(path, headers={"X-AP20-Desktop": "1"})
        self.assertEqual(status, 200, raw)
        (summary,) = json.loads(raw)
        self.assertEqual(summary["id"], job["id"])
        self.assertTrue(summary["progress"]["events_omitted"])
        self.assertFalse({"arguments", "attempts", "result"}.intersection(summary))

    def test_http_controls_reject_a_stale_generation_on_both_routes(self):
        args = approved_arguments(
            self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
        )
        job = self.app.call("job_submit", {"action": "scan", "arguments": args})
        for route, extra in (
            ("/api/cancel", {}),
            *(
                ("/api/job-control", {"action": name})
                for name in ("pause", "cancel", "resume", "reconcile")
            ),
        ):
            with self.subTest(route=route, extra=extra):
                status, raw, _ = self.request(
                    route,
                    {
                        "id": job["id"],
                        "expected_generation": str(2**53 + 1),
                        **extra,
                    },
                )
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], "JOB_CHANGED")
        row = self.app.call("job", {"job_id": job["id"]})
        self.assertFalse(row["cancel_requested"] or row["pause_requested"])
        self.assertEqual(row["control_generation"], 1)

    def test_missing_workspace_binding_refuses_reads_and_writes(self):
        for path, body in (
            ("/api/read?action=status", None),
            ("/api/tasks", None),
            ("/api/preferences", {"appearance": "dark"}),
            ("/api/task", {"action": "scan", "args": {"root": str(self.source)}}),
        ):
            with self.subTest(path=path):
                status, raw, _ = self.request(path, body, headers={"X-AP20-Workspace": ""})
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], "WORKSPACE_CHANGED")
        self.assertFalse(self.server.tasks.list())
        self.assertNotEqual(self.app.call("preferences").get("appearance"), "dark")

    def test_workspace_switch_invalidates_old_tab_and_rotates_page_binding(self):
        old_generation = self.server.tasks.workspace_generation
        other = self.other_workspace()
        status, raw, _ = self.switch_workspace(other)
        self.assertEqual(status, 200, raw)
        generation = json.loads(raw)["workspace_generation"]
        self.assertNotEqual(generation, old_generation)
        self.assertEqual(generation, self.server.tasks.workspace_generation)
        status, page, _ = self.request("/", auth=False)
        self.assertEqual(status, 200)
        self.assertIn(generation.encode(), page)
        self.assertNotIn(b"__WORKSPACE_GENERATION__", page)
        stale = {"X-AP20-Workspace": old_generation}
        for path, body in (
            ("/api/read?action=status", None),
            ("/api/tasks", None),
            ("/api/task/missing", None),
            ("/api/preferences", {"appearance": "dark"}),
            ("/api/task", {"action": "scan", "args": {"root": str(self.source)}}),
            ("/api/cancel", {"id": "missing"}),
            ("/api/workspace", {"path": str(self.workspace)}),
            ("/api/stop", {}),
        ):
            with self.subTest(path=path):
                status, raw, _ = self.request(path, body, headers=stale)
                self.assertEqual(status, 400)
                self.assertEqual(json.loads(raw)["error"]["code"], "WORKSPACE_CHANGED")
        self.assertFalse(self.server.tasks.list())
        self.assertFalse(self.server.tasks.closed)
        self.assertNotEqual(other.call("preferences").get("appearance"), "dark")
        self.assertEqual(self.request("/api/read?action=status")[0], 200)

    def test_delayed_preference_request_keeps_its_original_workspace(self):
        other = self.other_workspace()
        original = self.app.call
        entered, release = threading.Event(), threading.Event()
        results = []

        def delayed(action, args=None, progress=None):
            if action == "set_preferences":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Settings fixture did not release")
            return original(action, args, progress)

        def client():
            results.append(self.request("/api/preferences", {"appearance": "dark"}))

        with mock.patch.object(self.app, "call", side_effect=delayed):
            thread = threading.Thread(target=client)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                status, raw, _ = self.switch_workspace(other)
                self.assertEqual(status, 200, raw)
            finally:
                release.set()
                thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0][0], 200)
        self.assertEqual(self.app.call("preferences")["appearance"], "dark")
        self.assertNotEqual(other.call("preferences").get("appearance"), "dark")

    def test_task_checks_workspace_binding_at_atomic_submission(self):
        other = self.other_workspace()
        original = self.server.tasks.submit
        entered, release = threading.Event(), threading.Event()
        results = []

        def delayed(action, args, workspace_generation=None):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Submission fixture did not release")
            return original(action, args, workspace_generation)

        def client():
            results.append(
                self.request(
                    "/api/task",
                    {"action": "scan", "args": {"root": str(self.source)}},
                )
            )

        with mock.patch.object(self.server.tasks, "submit", side_effect=delayed):
            thread = threading.Thread(target=client)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                status, raw, _ = self.switch_workspace(other)
                self.assertEqual(status, 200, raw)
            finally:
                release.set()
                thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0][0], 400)
        self.assertEqual(json.loads(results[0][1])["error"]["code"], "WORKSPACE_CHANGED")
        self.assertFalse(self.server.tasks.list())

    def test_failed_workspace_switch_preserves_binding(self):
        generation = self.server.tasks.workspace_generation
        status, _, _ = self.request("/api/workspace", {"path": str(self.base / "absent")})
        self.assertEqual(status, 400)
        self.assertIs(self.server.tasks.app, self.app)
        self.assertEqual(self.server.tasks.workspace_generation, generation)
        self.assertEqual(self.request("/api/read?action=status")[0], 200)

    def test_generation_failure_cannot_retarget_an_old_page(self):
        generation = self.server.tasks.workspace_generation
        other = self.other_workspace()
        with mock.patch("archivist.web.secrets.token_urlsafe", side_effect=OSError("No entropy")):
            status, raw, _ = self.switch_workspace(other)
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "OSError")
        self.assertIs(self.server.tasks.app, self.app)
        self.assertEqual(self.server.tasks.workspace_generation, generation)
        status, raw, _ = self.request("/api/read?action=status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["workspace"], str(self.app.workspace))

    def run_task(self, action, args):
        code, raw, _ = self.request("/api/task", dict(action=action, args=args))
        self.assertEqual(code, 202, raw)
        task = json.loads(raw)["task_id"]
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            code, raw, _ = self.request("/api/task/" + task)
            self.assertEqual(code, 200, raw)
            row = json.loads(raw)
            if row["state"] not in ("QUEUED", "RUNNING"):
                return row
            time.sleep(0.02)
        self.fail(f"{action} did not finish")

    def test_discard_from_an_earlier_tab_cannot_lose_a_later_measurement(self):
        self.file("group/episode.txt", b"review" * 2048)
        saved = self.base / "previous.ap2"
        args = dict(
            root=str(self.source), retain=True, output=str(saved), policy=dict(codec="gzip")
        )
        opened = self.run_task("export", approved_arguments(self.app, "export", args))
        self.assertEqual(opened["state"], "COMPLETE", opened)
        initial = opened["result"]
        original = hash_file(saved)

        sample = dict(plan_id=initial["plan_ref"], package_id="P000001", planned=True)
        measured = self.run_task("sample", approved_arguments(self.app, "sample", sample))
        self.assertEqual(measured["state"], "COMPLETE", measured)
        current = measured["result"]
        self.assertEqual(current["plan_ref"], initial["plan_ref"])
        self.assertNotEqual(current["project"], initial["project"])
        stale = self.run_task("ram_discard", dict(project=initial["project"]))
        self.assertEqual(stale["state"], "FAILED", stale)
        self.assertEqual(stale["error"]["code"], "RAM_STALE")
        code, raw, _ = self.request("/api/read", dict(action="ram_current", args={}))
        self.assertEqual(code, 200, raw)
        retained = json.loads(raw)
        self.assertEqual(retained["project"], current["project"])
        self.assertEqual(retained["checkpoint"]["samples"], 1)
        self.assertFalse(retained["saved"])
        closed = self.run_task("ram_discard", dict(project=current["project"]))
        self.assertEqual(closed["state"], "COMPLETE", closed)
        self.assertTrue(closed["result"]["discarded"])
        self.assertEqual(self.app.trials.status(), {"state": "empty"})
        self.assertEqual(hash_file(saved), original)

    def test_desktop_status_and_quit_follow_the_current_ram_proposal(self):
        def status():
            code, raw, _ = self.request("/api/tasks", headers={"X-AP20-Desktop": "1"})
            self.assertEqual(code, 200, raw)
            return json.loads(raw)

        def cannot_stop():
            code, raw, _ = self.request("/api/stop", {})
            self.assertEqual(code, 400)
            self.assertEqual(json.loads(raw)["error"]["code"], "RAM_ACTIVE")
            self.assertFalse(self.server.tasks.closed)

        self.assertEqual(status(), {"tasks": [], "ram": {"state": "empty"}})
        self.file("season/episode.txt", b"review")
        args = dict(root=str(self.source), retain=True, policy=dict(codec="none"))
        raw = urllib.parse.quote(json.dumps(args))
        code, error, _ = self.request("/api/read?action=ram_plan&args=" + raw)
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(error)["error"]["code"], "RAM_OPTIONS")
        project = self.app.call("ram_plan", args)["project"]
        with mock.patch.object(self.app.trials, "current", side_effect=AssertionError):
            self.assertEqual(
                status()["ram"], {"state": "unsaved", "project": project, "proposals": 1}
            )
        self.assertEqual(json.loads(self.request("/api/tasks")[1]), [])
        cannot_stop()
        with self.app.trials.lock:
            self.assertEqual(status()["ram"], {"state": "busy"})
            cannot_stop()
        target = self.other_workspace()
        with mock.patch("archivist.web.Application", side_effect=AssertionError):
            code, raw, _ = self.switch_workspace(target)
            self.assertEqual(code, 400)
            self.assertEqual(json.loads(raw)["error"]["code"], "RAM_ACTIVE")
        self.assertIs(self.server.tasks.app, self.app)
        output = self.base / "checked.ap20"
        approved_call(self.app, "export", dict(output=str(output), project=project))
        self.assertEqual(status()["ram"], {"state": "saved", "project": project, "proposals": 1})
        # A second tab replans while the first still shows the previous save.
        current = self.app.call("ram_plan", dict(project=project, policy={"group_depth": 3}))
        self.assertEqual(
            status()["ram"],
            {"state": "unsaved", "project": current["project"], "proposals": 2},
        )
        cannot_stop()
        self.app.call("ram_discard", dict(project=current["project"]))
        self.assertEqual(status()["ram"], {"state": "empty"})
        self.assertTrue(output.exists())

    def test_quit_waits_for_final_discard_receipt_without_cancelling_it(self):
        from archivist.jobs import Journal

        self.file("sample.txt")
        project = self.app.call("ram_plan", dict(root=str(self.source), retain=True))["project"]
        tasks = self.server.tasks
        finishing, quit_requested = threading.Event(), threading.Event()
        finish = Journal.finish
        require_workspace = tasks.require_workspace

        def hold_receipt(*args, **kwargs):
            finishing.set()
            if not quit_requested.wait(10):
                raise AssertionError("Quit did not reach the service")
            return finish(*args, **kwargs)

        def observe_quit(generation):
            require_workspace(generation)
            quit_requested.set()

        with mock.patch.object(Journal, "finish", hold_receipt):
            try:
                ident = tasks.submit("ram_discard", {"project": project})
                self.assertTrue(finishing.wait(10))
                self.assertEqual(self.app.trials.status()["state"], "empty")
                with mock.patch.object(tasks, "require_workspace", side_effect=observe_quit):
                    status, raw, _ = self.request("/api/stop", {})
                self.assertEqual(status, 200, raw)
                self.assertTrue(json.loads(raw)["stopping"])
                self.assertTrue(tasks.items[ident]["future"].done())
                self.assertEqual(Journal(self.workspace).show(ident)["state"], "COMPLETE")
            finally:
                quit_requested.set()

    def test_quit_cannot_overtake_a_preference_write_from_another_tab(self):
        from concurrent.futures import ThreadPoolExecutor

        writing, release = threading.Event(), threading.Event()
        call = self.app.call

        def hold_write(action, *args):
            if action == "set_preferences":
                writing.set()
                if not release.wait(10):
                    raise AssertionError("Preference write was never released")
            return call(action, *args)

        with mock.patch.object(self.app, "call", side_effect=hold_write), ThreadPoolExecutor(
            1
        ) as pool:
            future = pool.submit(self.request, "/api/preferences", {"selected_plan": None})
            try:
                self.assertTrue(writing.wait(10))
                code, raw, _ = self.request("/api/stop", {})
                self.assertEqual(code, 400, raw)
                self.assertEqual(json.loads(raw)["error"]["code"], "BUSY")
                self.assertFalse(self.server.tasks.closed)
            finally:
                release.set()
            self.assertEqual(future.result(timeout=10)[0], 200)
        self.assertEqual(self.request("/api/stop", {})[0], 200)

    def test_disconnected_stop_response_still_shuts_down_service(self):
        handler = self.server.RequestHandlerClass
        original = handler.reply

        def disconnected(instance, value, status=200):
            if value == {"stopping": True}:
                raise BrokenPipeError("Client closed before the stop acknowledgement")
            return original(instance, value, status)

        with mock.patch.object(handler, "reply", disconnected):
            with mock.patch.object(handler, "error_response") as failed_response:
                with self.assertRaises((OSError, urllib.error.URLError)):
                    self.request("/api/stop", {})
                self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.server.tasks.closed)
        failed_response.assert_called_once()
        self.assertIsInstance(failed_response.call_args[0][0], BrokenPipeError)

    def test_cross_origin_write_rejected(self):
        status, body, _ = self.request(
            "/api/preferences",
            {"appearance": "dark"},
            headers={"Origin": "https://untrusted.example"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"]["code"], "ORIGIN")

    def test_dns_rebinding_host_rejected(self):
        self.assertEqual(
            self.request("/", auth=False, headers={"Host": "untrusted.example"})[0], 403
        )

    def test_http_scan_and_plan_share_real_core(self):
        self.file("A/x.txt", b"bytes")
        args = {"root": str(self.source), "backend": "filesystem"}
        review = self.app.call("preflight_scan", args)
        record = self.run_task("scan", {**args, "approval": review["approval"]})
        self.assertEqual(record["state"], "COMPLETE", record)
        sid = record["result"]["snapshot_id"]
        self.assertEqual(
            self.app.call("browse", {"snapshot_id": sid})["directory"]["total_bytes"], 5
        )

    def test_saved_preferences_roundtrip(self):
        self.assertEqual(
            self.request("/api/preferences", {"appearance": "dark", "view": "plan"})[0], 200
        )
        self.assertEqual(self.app.call("preferences")["appearance"], "dark")

    def test_bad_action_not_accepted_as_shell(self):
        status, raw, _ = self.request("/api/task", {"action": "rm -rf anything", "args": {}})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "ACTION")


class FailureBoundaryTests(Fixture):
    def test_atomic_publication_refuses_existing_file_and_empty_directory(self):
        src = self.base / "part"
        src.write_text("new")
        dst = self.base / "final"
        dst.write_text("old")
        with self.assertRaises(OSError):
            recovery.publish_new(src, dst)
        self.assertEqual(dst.read_text(), "old")
        self.assertTrue(src.exists())
        a = self.base / "part-dir"
        b = self.base / "existing-dir"
        a.mkdir()
        b.mkdir()
        before = b.stat().st_ino
        with self.assertRaises(OSError):
            recovery.publish_new(a, b)
        self.assertEqual(before, b.stat().st_ino)
        self.assertTrue(a.exists())

    def test_crash_after_package_commit_before_catalogue_is_recoverable(self):
        self.file("A/x.txt", b"abc" * 500)
        p = self.plan()
        args = {"plan_id": p["id"], "output": str(self.base / "build")}
        review = self.app.call("preflight_build", args)
        with mock.patch.object(
            artifacts, "publish_bundle", side_effect=OSError("injected catalogue failure")
        ):
            with self.assertRaises(OSError):
                self.app.call("build", {**args, "approval": review["approval"]})
        committed = list((self.base / "build" / "packages").rglob("payload.tar"))
        self.assertTrue(committed)
        hashes = {str(x): hash_file(x) for x in committed}
        result = self.build(p)
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(hashes, {str(x): hash_file(x) for x in committed})
        self.assertEqual(recovery.run(result["path"])["logical_bytes"], 1500)

    def test_cancel_during_packaging_never_publishes_incomplete_package(self):
        self.file("big", b"x" * (3 * 1024 * 1024))
        p = self.plan(target=5 * 1024 * 1024, maximum=6 * 1024 * 1024)
        args = {"plan_id": p["id"], "output": str(self.base / "build")}
        review = self.app.call("preflight_build", args)
        progress = Progress()

        def callback(state):
            if state["phase"] == "Build package" and state["done"] > 0:
                progress.cancelled.set()

        # Use advance hook to avoid dependence on UI throttling.
        original = progress.advance

        def advance(n, path=""):
            original(n, path)
            if n and progress.name.startswith("Build"):
                progress.cancelled.set()

        progress.advance = advance
        with self.assertRaises(Problem) as cm:
            self.app.call("build", {**args, "approval": review["approval"]}, progress)
        self.assertEqual(cm.exception.code, "CANCELLED")
        self.assertFalse((self.base / "build" / "ARCHIVE.json").exists())
        self.assertEqual((self.source / "big").stat().st_size, 3 * 1024 * 1024)

    @unittest.skipIf(os.name == "nt", "POSIX no-follow descriptor fixture")
    def test_source_replaced_by_symlink_is_not_read(self):
        f = self.file("x", b"original")
        p = self.plan()
        f.unlink()
        secret = self.base / "secret"
        secret.write_bytes(b"secret!")
        f.symlink_to(secret)
        with self.assertRaises((OSError, Problem)):
            self.build(p)
        self.assertEqual(secret.read_bytes(), b"secret!")

    def test_empty_directory_only_archive(self):
        (self.source / "Empty" / "Nested").mkdir(parents=True)
        b = self.build()
        out = self.base / "restore"
        r = reviewed_restore(b["path"], out)
        ns = json_read(Path(b["path"]) / "ARCHIVE.json")["sources"][0]["namespace"]
        self.assertTrue((out / ns / "Empty" / "Nested").is_dir())
        self.assertEqual(r["logical_bytes"], 0)

    @unittest.skipUnless(shutil.which("zstd"), "External zstd unavailable")
    def test_compression_measurement_is_explicit_and_roundtripped(self):
        self.file("A/text.txt", b"abcd" * 16000)
        p = self.plan()
        pkg = next(
            x
            for x in self.app.call("packages", {"plan_id": p["id"]})["packages"]
            if x["kind"] == "data"
        )
        result = approved_call(
            self.app, "sample", {"plan_id": p["id"], "package_id": pkg["id"], "max_bytes": 65536}
        )
        self.assertEqual(len(result["results"]), 6)
        self.assertEqual([r["codec"] for r in result["results"] if r["planned"]], ["none"])
        self.assertTrue(
            all(x["roundtrip_sha256"] == result["sample_sha256"] for x in result["results"])
        )
        self.assertEqual(
            self.app.call("packages", {"plan_id": p["id"]})["plan"]["fingerprint"], p["fingerprint"]
        )

    def hostile_bundle(self, member_name="safe", kind="file", tar_type=None):
        root = self.base / "hostile"
        root.mkdir()
        payload = root / "payload.tar"
        info = tarfile.TarInfo(member_name)
        info.size = 1
        info.mtime = 0
        info.mode = 0o600
        if tar_type is not None:
            info.type = tar_type
            info.size = 0
            info.linkname = "../outside"
        with tarfile.open(payload, "w", format=tarfile.PAX_FORMAT) as out:
            out.addfile(info, io.BytesIO(b"x") if info.size else None)
        manifest = root / "members.jsonl.gz"
        row = {
            "name": member_name,
            "kind": kind,
            "size": info.size,
            "mtime_ns": 0,
            "mode": 0o600,
            "sha256": hashlib.sha256(b"x" if info.size else b"").hexdigest(),
        }
        with gzip.open(manifest, "wb") as out:
            out.write(canonical(row) + b"\n")
        receipt = {
            "format": "AP20Package/1",
            "package_id": "P000001",
            "codec": "none",
            "artifact": "payload.tar",
            "artifact_bytes": payload.stat().st_size,
            "artifact_sha256": hash_file(payload),
            "manifest": "members.jsonl.gz",
            "manifest_bytes": manifest.stat().st_size,
            "manifest_sha256": hash_file(manifest),
            "tar_bytes": payload.stat().st_size,
            "logical_bytes": info.size,
            "member_count": 1,
        }
        atomic_json(root / "receipt.json", receipt)
        atomic_json(
            root / "ARCHIVE.json",
            {
                "format": "AP20Archive/1",
                "packages": [
                    {
                        "package_id": "P000001",
                        "receipt": "receipt.json",
                        "receipt_sha256": hash_file(root / "receipt.json"),
                    }
                ],
                "scope": "PARTIAL_PLAN",
                "planned_packages": 2,
            },
        )
        (root / "README.txt").write_text("Synthetic hostile fixture; never execute its helper.\n")
        (root / "RESTORE.py").write_text("# Synthetic fixture helper; not executed.\n")
        names = ("ARCHIVE.json", "README.txt", "RESTORE.py", "receipt.json")
        (root / "SHA256SUMS").write_text(
            "".join(hash_file(root / name) + "  " + name + "\n" for name in names), encoding="utf-8"
        )
        return root

    def test_consistently_resealed_traversal_manifest_rejected(self):
        root = self.hostile_bundle("../outside")
        out = self.base / "restore"
        with self.assertRaises(recovery.RecoveryError):
            reviewed_restore(root, out)
        self.assertFalse(out.exists())
        self.assertFalse((self.base / "outside").exists())

    def test_tar_symlink_rejected_even_when_receipts_match(self):
        root = self.hostile_bundle("link", tar_type=tarfile.SYMTYPE)
        out = self.base / "restore"
        with self.assertRaises(recovery.RecoveryError):
            reviewed_restore(root, out)
        self.assertFalse(out.exists())

    def test_declared_decode_limit_enforced(self):
        root = self.hostile_bundle()
        r = json_read(root / "receipt.json")
        r["tar_bytes"] = 1024
        atomic_json(root / "receipt.json", r)
        index = json_read(root / "ARCHIVE.json")
        index["packages"][0]["receipt_sha256"] = hash_file(root / "receipt.json")
        atomic_json(root / "ARCHIVE.json", index)
        names = ("ARCHIVE.json", "README.txt", "RESTORE.py", "receipt.json")
        (root / "SHA256SUMS").write_text(
            "".join(hash_file(root / name) + "  " + name + "\n" for name in names), encoding="utf-8"
        )
        with self.assertRaisesRegex(recovery.RecoveryError, "Decoded stream exceeds"):
            recovery.run(root)

    def test_plan_database_tamper_is_detected(self):
        self.file("x")
        p = self.plan()
        with Store(self.workspace) as db:
            db.db.execute(
                "UPDATE packages SET codec='gzip' WHERE plan_id=? AND kind='data'", (p["id"],)
            )
            db.commit()
        self.assert_problem(
            "PLAN_CHANGED",
            "preflight_build",
            {"plan_id": p["id"], "output": str(self.base / "build")},
        )

    @unittest.skipIf(os.name == "nt", "Unix executable launchers; native Windows has its own check")
    def test_unix_launchers_resolve_installation_from_other_directory(self):
        for name in ("GUI.sh", "CLI.sh", "GUI.command", "CLI.command"):
            with self.subTest(launcher=name):
                proc = subprocess.run(
                    [str(ROOT / "launchers" / name), "--help"],
                    cwd=self.base,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("usage:", proc.stdout)

    @unittest.skipUnless(os.name == "nt", "Native Windows launcher execution requires Windows")
    def test_windows_double_click_bootstrap(self):
        for name in ("GUI.cmd", "CLI.cmd"):
            proc = subprocess.run(
                ["cmd", "/c", str(ROOT / "launchers" / name), "--help"],
                cwd=self.base,
                input="\n",
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("usage:", proc.stdout)

    def test_windows_launchers_do_not_require_powershell(self):
        for name in ("GUI.cmd", "CLI.cmd"):
            text = (ROOT / "launchers" / name).read_text().lower()
            self.assertIn("py -3", text)
            self.assertIn("%~dp0..\\archivist.py", text)
            self.assertNotIn("powershell.exe", text)
            self.assertNotIn("executionpolicy", text)


if __name__ == "__main__":
    unittest.main()


class CliWorkflowTests(Fixture):
    def test_preflight_list_of_ids_is_printable(self):
        import contextlib
        from archivist.cli import print_result

        with contextlib.redirect_stdout(io.StringIO()) as output:
            print_result({"operation": "build", "packages": ["P000001", "P000002"]})
        self.assertIn("P000001", output.getvalue())

    def test_real_cli_scan_plan_build_copy_restore(self):
        self.file("Project/readme.txt", b"preserve this\n" * 100)
        (self.source / "Empty").mkdir()

        def run(*args):
            p = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "archivist.py"),
                    "--yes",
                    "--workspace",
                    str(self.workspace),
                    "--quiet",
                    "--json",
                    *args,
                ],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)

        scan = run("scan", str(self.source), "--backend", "filesystem")
        plan = run(
            "plan",
            scan["snapshot_id"],
            "--minimum",
            "0",
            "--target",
            "500KB",
            "--maximum",
            "1MB",
            "--codec",
            "gzip",
        )
        built = run("build", plan["id"], "--output", str(self.base / "build"), "--yes")
        dest = run("dest", str(self.base / "backup"), "--label", "Test destination")
        copied = run("copy", built["path"], "--destination", dest["id"], "--yes")
        self.assertEqual(copied["state"], "COPY_READBACK")
        replica = next((self.base / "backup" / "AP20-archives").glob("replica-*"))
        restored = run("restore", str(replica), "--output", str(self.base / "restored"), "--yes")
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        ns = json.loads((replica / "ARCHIVE.json").read_text())["sources"][0]["namespace"]
        self.assertEqual(
            (self.base / "restored" / ns / "Project/readme.txt").read_bytes(),
            (self.source / "Project/readme.txt").read_bytes(),
        )
        self.assertTrue((self.base / "restored" / ns / "Empty").is_dir())
