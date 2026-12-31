"""Exercise the extracted portable launcher without stdin or repository cwd."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def scan_review(method, url, payload):
    if method == "POST" and url.endswith("/api/read") and payload:
        request = json.loads(payload)
        if request.get("action") == "preflight_scan":
            return request["args"]
    return None


class LoopbackStartupTests(unittest.TestCase):
    def test_open_local_service_without_network_name_resolution(self):
        from archivist.web import make_server

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "socket.getfqdn", side_effect=AssertionError("unexpected name service")
        ):
            server = make_server(None, 0, workspace=Path(tmp) / "pending")
            try:
                self.assertEqual(server.server_name, "127.0.0.1")
                self.assertEqual(server.server_address, ("127.0.0.1", server.server_port))
                self.assertGreater(server.server_port, 0)
            finally:
                server.tasks.close()
                server.server_close()


@unittest.skipUnless(
    sys.platform.startswith("linux") or sys.platform == "darwin",
    "POSIX default path qualification; Windows ACL path remains separate",
)
class DesktopStartupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="archivist-desktop-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.program = self.base / "portable"
        self.program.mkdir()
        shutil.copy2(ROOT / "archivist.py", self.program)
        for folder in ("source", "launchers"):
            shutil.copytree(
                ROOT / folder, self.program / folder, ignore=shutil.ignore_patterns("__pycache__")
            )
        self.env = os.environ.copy()
        self.env.pop("ARCHIVIST_WORKSPACE", None)
        self.env.update(
            HOME=str(self.base),
            XDG_DATA_HOME=str(self.base / "data"),
            XDG_CONFIG_HOME=str(self.base / "config"),
            ARCHIVIST_CONFIG_HOME=str(self.base / "config"),
            ARCHIVIST_PYTHON=sys.executable,
        )
        self.expected = (
            self.base / "Library" / "Application Support" / "Archivist" / "v3"
            if sys.platform == "darwin"
            else self.base / "data" / "archivist" / "v3"
        )
        self.media = self.base / "source-disk"
        self.media.mkdir()
        (self.media / "data.txt").write_text("untouched", encoding="utf-8")
        self.cwd = self.base / "unrelated"
        self.cwd.mkdir()

    def launch(self, *args, alias=False):
        command = (
            [sys.executable, str(self.program / "archivist.py"), "gui"]
            if alias
            else [
                str(
                    self.program
                    / "launchers"
                    / ("GUI.command" if sys.platform == "darwin" else "GUI.sh")
                )
            ]
        )
        output = tempfile.TemporaryFile()
        self.addCleanup(output.close)
        child = subprocess.Popen(
            command + ["--no-browser", "--port", "0", *args],
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            cwd=self.cwd,
            env=self.env,
        )

        def stop():
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()

        self.addCleanup(stop)
        deadline = time.monotonic() + 20
        while True:
            # Child stdout shares this file description. Never rewind its write cursor.
            log = os.pread(output.fileno(), 65536, 0).decode(errors="replace")
            match = re.search(r"GUI: (http://127\.0\.0\.1:\d+/)", log)
            if match:
                break
            self.assertIsNone(child.poll(), log)
            if time.monotonic() >= deadline:
                self.fail(
                    f"Desktop did not announce a URL within 20 s. "
                    f"launcher={command[0]} output_bytes={os.fstat(output.fileno()).st_size} "
                    f"workspace_exists={self.expected.exists()} log={log!r}"
                )
            time.sleep(0.05)
        url = self.url = match.group(1)
        with urllib.request.urlopen(url, timeout=5) as response:
            html = response.read().decode()
        headers = {}
        for name, header in (
            ("ap20-token", "X-AP20-Token"),
            ("ap20-workspace", "X-AP20-Workspace"),
        ):
            headers[header] = re.search(r'name="' + name + r'" content="([^"]+)"', html)[1]

        def request(path, body=None):
            payload = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(
                url + path, data=payload, headers={**headers, "Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                with exc:
                    code = json.load(exc)["error"]["code"]
                self.fail(f"{path} returned HTTP {exc.code} ({code})")

        def finish():
            if child.poll() is not None:
                return
            try:
                request("api/stop", {})
                child.wait(timeout=10)
            finally:
                stop()

        self.addCleanup(finish)
        return request("api/session"), finish

    def test_extracted_launcher_opens_default_without_source_or_media_operations(self):
        before = hashlib.sha256((self.media / "data.txt").read_bytes()).digest()
        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        self.assertEqual(Path(session["workspace"]), self.expected)
        finish()
        with closing(sqlite3.connect(self.expected / "workspace.sqlite")) as db:
            for table in ("sources", "snapshots", "plans", "builds", "destinations", "jobs"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual(hashlib.sha256((self.media / "data.txt").read_bytes()).digest(), before)
        self.assertEqual(list(self.cwd.iterdir()), [])

    def test_custom_path_and_environment_override_stay_pending(self):
        custom = self.base / "explicit"
        session, finish = self.launch("--workspace", str(custom))
        self.assertFalse(session["workspace_approved"])
        self.assertEqual(Path(session["workspace"]), custom)
        self.assertFalse(custom.exists())
        finish()
        self.env["ARCHIVIST_WORKSPACE"] = str(self.expected)
        session, finish = self.launch(alias=True)
        self.assertFalse(session["workspace_approved"])
        self.assertFalse(self.expected.exists())
        finish()

    def test_relaunch_reuses_collection_and_second_desktop_remains_pending(self):
        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        competing, stop_competing = self.launch(alias=True)
        self.assertFalse(competing["workspace_approved"], competing)
        self.assertIn("startup_notice", competing)
        stop_competing()
        finish()
        dbpath = self.expected / "workspace.sqlite"
        with closing(sqlite3.connect(dbpath)) as db:
            collection = db.execute("SELECT value FROM meta WHERE key='collection_id'").fetchone()
        session, finish = self.launch(alias=True)
        self.assertTrue(session["workspace_approved"], session)
        finish()
        with closing(sqlite3.connect(dbpath)) as db:
            self.assertEqual(
                db.execute("SELECT value FROM meta WHERE key='collection_id'").fetchone(),
                collection,
            )

    def test_unknown_default_is_not_initialised(self):
        self.expected.mkdir(parents=True, mode=0o700)
        dbpath = self.expected / "workspace.sqlite"
        dbpath.write_bytes(b"foreign store")
        session, finish = self.launch()
        self.assertFalse(session["workspace_approved"], session)
        self.assertIn("startup_notice", session)
        finish()
        self.assertEqual(dbpath.read_bytes(), b"foreign store")
        self.assertEqual(list(self.expected.iterdir()), [dbpath])

    def test_future_schema_refused_without_mutation(self):
        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        finish()
        path = self.expected / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=9999")
            db.commit()
        before = {p.name: p.read_bytes() for p in self.expected.iterdir() if p.is_file()}
        session, finish = self.launch()
        self.assertFalse(session["workspace_approved"], session)
        finish()
        self.assertEqual(
            {p.name: p.read_bytes() for p in self.expected.iterdir() if p.is_file()}, before
        )

    def test_linked_default_refused(self):
        self.expected.parent.mkdir(parents=True)
        self.expected.symlink_to(self.media, target_is_directory=True)
        session, finish = self.launch()
        self.assertFalse(session["workspace_approved"], session)
        finish()
        self.assertEqual([p.name for p in self.media.iterdir()], ["data.txt"])

    @unittest.skipUnless(
        os.environ.get("ARCHIVIST_TEST_CHROMIUM"), "Optional actual Chromium check"
    )
    def test_visible_sources_and_cancel_saved_scan(self):
        from playwright.sync_api import expect, sync_playwright

        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        requests = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.on(
                    "request", lambda req: requests.append((req.method, req.url, req.post_data))
                )
                page.goto(self.url)
                expect(page.locator("#app-shell")).to_be_visible(timeout=15000)
                expect(page.locator("#workspace-onboarding")).to_be_hidden()
                expect(page.locator("#view-sources")).to_be_visible()
                rail = page.locator("#workflow")
                expect(rail).to_be_visible()
                self.assertAlmostEqual(rail.bounding_box()["width"], 188, delta=1)
                self.assertLessEqual(
                    rail.bounding_box()["x"] + rail.bounding_box()["width"],
                    page.locator("#main").bounding_box()["x"],
                )
                toggle = page.locator("#appearance")
                for system, action in (("dark", "light"), ("light", "dark")):
                    page.emulate_media(color_scheme=system)
                    expect(toggle).to_have_attribute("aria-label", f"Switch to {action} mode")
                page.set_viewport_size({"width": 390, "height": 780})
                expect(rail).to_be_hidden()
                menu = page.get_by_role("button", name="Open navigation")
                menu.click()
                expect(rail.locator('[data-view="sources"]')).to_be_focused()
                page.keyboard.press("Escape")
                expect(menu).to_be_focused()
                menu.click()
                rail.get_by_role("button", name="Archive library").click()
                expect(page.locator("#archive-catalogues")).to_be_visible()
                expect(page.locator("#archive-context")).to_be_hidden()
                expect(rail).to_be_hidden()
                page.go_back()
                expect(page.locator("#view-sources")).to_be_visible()
                page.locator("#new-scan").click()
                page.locator("#dialog-body").get_by_role(
                    "textbox", name="Source directory", exact=True
                ).fill(str(self.media))
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Review scan")
                expect(page.locator("#dialog-body")).to_contain_text(str(self.media))
                toggle.focus()
                page.keyboard.press("Enter")
                expect(toggle).to_be_focused()
                expect(page.locator("html")).to_have_attribute("data-appearance", "dark")
                expect(page.locator("#dialog-title")).to_have_text("Review scan")
                expect(page.locator("#dialog-body")).to_contain_text(str(self.media))
                self.assertFalse(any(url.endswith("/api/preferences") for _, url, _ in requests))
                self.assertTrue(
                    any(
                        (scan_review(*request) or {}).get("root") == str(self.media)
                        for request in requests
                    )
                )
                page.locator("#dialog-cancel").click()
                expect(page.locator("#dialog")).to_be_hidden()
                self.assertFalse(
                    [
                        (url, payload)
                        for method, url, payload in requests
                        if method == "POST"
                        and url.endswith("/api/task")
                        and payload
                        and json.loads(payload).get("action") == "scan"
                    ]
                )
            finally:
                browser.close()
        finish()
        with closing(sqlite3.connect(self.expected / "workspace.sqlite")) as db:
            for table in ("sources", "snapshots", "jobs"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        self.assertEqual((self.media / "data.txt").read_text(), "untouched")

    @unittest.skipUnless(
        os.environ.get("ARCHIVIST_TEST_CHROMIUM"), "Optional actual Chromium check"
    )
    def test_second_tab_cannot_close_a_newer_measurement(self):
        from playwright.sync_api import sync_playwright
        from scripts.portable_desktop import project_tabs

        _, finish = self.launch()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                editor = context.new_page()
                editor.goto(self.url)
                project_tabs(editor, self.media)
            finally:
                browser.close()
        finish()
        self.assertEqual((self.media / "data.txt").read_text(), "untouched")

    @unittest.skipUnless(
        os.environ.get("ARCHIVIST_TEST_CHROMIUM"), "Optional actual Chromium check"
    )
    def test_confirmed_scan_uses_the_live_review_in_the_extracted_client(self):
        from playwright.sync_api import expect, sync_playwright

        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.goto(self.url)
                expect(page.locator("#app-shell")).to_be_visible(timeout=15000)
                page.locator("#new-scan").click()
                page.locator("#dialog-body").get_by_role(
                    "textbox", name="Source directory", exact=True
                ).fill(str(self.media))
                with page.expect_response(
                    lambda response: (
                        (
                            scan_review(
                                response.request.method, response.url, response.request.post_data
                            )
                            or {}
                        ).get("root")
                        == str(self.media)
                    )
                ) as reviewed, page.expect_response(
                    lambda response: (
                        response.url.endswith("/api/describe")
                        and response.request.post_data
                        and json.loads(response.request.post_data).get("action") == "scan"
                    )
                ) as described:
                    page.locator("#dialog-submit").click()
                review = reviewed.value.json()
                report = described.value.json()
                described_args = json.loads(described.value.request.post_data)["arguments"]
                self.assertEqual(described_args, review["arguments"])
                self.assertNotIn(review["approval"], json.dumps(report["copy"]))
                self.assertEqual(review["write_targets"], [])
                expect(page.locator("#dialog-title")).to_have_text("Review scan")
                with page.expect_request(
                    lambda request: (
                        request.url.endswith("/api/task")
                        and request.post_data
                        and json.loads(request.post_data).get("action") == "scan"
                    )
                ) as submitted, page.expect_response(
                    lambda response: (
                        response.url.endswith("/api/preferences")
                        and response.request.method == "POST"
                    ),
                    timeout=15000,
                ) as saved:
                    page.locator("#dialog-submit").click()
                args = json.loads(submitted.value.post_data)["args"]
                self.assertEqual(args, {**review["arguments"], "approval": review["approval"]})
                self.assertTrue(saved.value.ok, saved.value.status)
                expect(page.locator("#notice")).to_contain_text("Scan complete", timeout=15000)
            finally:
                browser.close()
        finish()
        with closing(sqlite3.connect(self.expected / "workspace.sqlite")) as db:
            for table in ("sources", "snapshots", "jobs"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 1)
            selected = db.execute(
                "SELECT value FROM settings WHERE key='selected_snapshot'"
            ).fetchone()
            self.assertIsNotNone(selected)
            self.assertEqual(
                db.execute("SELECT id,state FROM snapshots").fetchone(),
                (json.loads(selected[0]), "COMPLETE"),
            )

    def test_default_startup_uses_schema_and_storage_geometry_then_only_reopen_cost(self):
        from archivist import desktop, workspace_access
        from archivist.util import Problem

        review = workspace_access.review
        root = self.expected
        storage = review(root)["storage_inspection"]
        needed = desktop._startup_bytes(root, storage, fresh=True)
        self.assertGreater(needed, 0)
        self.assertLess(needed, 64 * 1024**2)
        free = needed - 1

        def constrained(path, **kwargs):
            result = review(path, **kwargs)
            result["storage_inspection"]["free_bytes"] = free
            return result

        with mock.patch.object(desktop, "platform_workspace", return_value=root), mock.patch.object(
            workspace_access, "review", side_effect=constrained
        ):
            with self.assertRaises(Problem) as caught:
                desktop.open_default_tasks(root)
            self.assertEqual(caught.exception.code, "DESKTOP_SPACE")
            self.assertEqual(caught.exception.detail["estimated_bytes"], needed)
            self.assertFalse(root.exists())

            free = needed
            tasks = desktop.open_default_tasks(root)
            tasks.close()
            self.addCleanup(workspace_access.revoke, root)
            self.assertLessEqual((root / "workspace.sqlite").stat().st_size, free)
            storage = review(root)["storage_inspection"]
            free = desktop._startup_bytes(root, storage, fresh=False)
            self.assertLess(free, needed)
            with mock.patch.object(
                desktop.Store, "in_memory", side_effect=AssertionError("fresh probe")
            ):
                desktop.open_default_tasks(root).close()

    def test_default_space_estimate_includes_large_volume_allocation_units(self):
        from archivist import desktop

        with mock.patch.object(desktop.recovery, "allocation_unit", return_value=(1024**2, "test")):
            storage = {"existing_ancestor": str(self.base)}
            needed = desktop._startup_bytes(self.base / "a" / "b", storage, fresh=True)
            self.assertEqual(needed % (1024**2), 0)
            self.assertGreaterEqual(needed, 7 * 1024**2)

    def test_queued_work_is_not_adopted_by_automatic_startup(self):
        session, finish = self.launch()
        self.assertTrue(session["workspace_approved"], session)
        finish()
        # Synthetic durable job header: the default bootstrap must stop at
        # the read-only state check without decoding/dispatching its operation.
        dbpath = self.expected / "workspace.sqlite"
        with closing(sqlite3.connect(dbpath)) as db:
            db.execute(
                "INSERT INTO jobs(id, action, arguments, settings_origins, intent_digest, "
                "state, created, updated) VALUES(?,?,?,?,?,?,?,?)",
                ("queued-fixture", "scan", "{}", "{}", "fixture", "QUEUED", "fixture", "fixture"),
            )
            db.commit()
        before = dbpath.read_bytes()
        session, finish = self.launch()
        self.assertFalse(session["workspace_approved"], session)
        self.assertIn("Outstanding jobs", session["startup_notice"])
        finish()
        self.assertEqual(dbpath.read_bytes(), before)

    def test_remembered_default_spelling_does_not_grant_authority(self):
        config = Path(self.env["ARCHIVIST_CONFIG_HOME"])
        config.mkdir()
        (config / "launcher.json").write_text(
            json.dumps({"format": "AP20Launcher/1", "workspace": str(self.expected)})
        )
        session, finish = self.launch()
        self.assertFalse(session["workspace_approved"], session)
        self.assertIn("remembered", session["startup_notice"])
        finish()
        self.assertFalse(self.expected.exists())
