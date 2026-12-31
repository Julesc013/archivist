#!/usr/bin/env python3
"""Optional Playwright workflow fixture with native localhost navigation by default.

All assets and API responses come from the real local server under its CSP.
Playwright is a development-only dependency; the application does not require it.
Browser sandboxing stays enabled. A blocked launch is reported, never bypassed.
Task and viewport captures retain live navigation and activity chrome; short
modal captures show the actual dialog. No screenshot hides or rewrites
application content. Every capture records its treatment and original PNG hash.
"""

import argparse
from contextlib import contextmanager
import hashlib
import importlib.metadata
import os
import platform
import json
import re
import sys
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist.application import Application
from archivist import __commit__, __version__, handoff, intent_files
from archivist.compat import platform_description
from archivist.store import Store
from archivist.util import canonical
from archivist.web import make_server
from scripts import gui_usability
from scripts.qualified_operations import approved_call


class PreferenceDelayApplication(Application):
    """Hold one real settings write inside its normal writer-lock boundary."""

    def __init__(self, workspace):
        super().__init__(
            workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
        )
        self.hold_preferences = threading.Event()
        self.preferences_started = threading.Event()
        self.release_preferences = threading.Event()
        self.preference_delay_seconds = None
        self.hold_scan = threading.Event()
        self.scan_waiting = threading.Event()
        self.release_scan = threading.Event()

    def _write(self, store, action, arguments, progress):
        if action == "scan" and self.hold_scan.is_set():
            self.hold_scan.clear()
            progress.phase("Pause qualification checkpoint", None, "items")
            self.scan_waiting.set()
            deadline = time.monotonic() + 60
            while not self.release_scan.wait(0.02):
                progress.check()
                if time.monotonic() >= deadline:
                    raise RuntimeError("Browser fixture did not pause or release its held scan")
        if action == "set_preferences" and self.hold_preferences.is_set():
            self.hold_preferences.clear()
            started = time.monotonic()
            self.preferences_started.set()
            try:
                if not self.release_preferences.wait(30):
                    raise RuntimeError("Browser fixture did not release its held preference write")
            finally:
                self.preference_delay_seconds = time.monotonic() - started
        return super()._write(store, action, arguments, progress)


class ResponseFaultFixture:
    """Inject a bounded localhost delivery fault after normal server dispatch.

    Authorization, durable acceptance and the actual response value are unchanged.
    Only delivery is held/dropped; this is a network model, not a storage failure.
    """

    def __init__(self, server):
        self.pending = None
        self.lock = threading.Lock()
        self.started = threading.Event()
        self.release = threading.Event()
        self.accepted_id = None
        fixture = self
        original = server.RequestHandlerClass

        class Handler(original):
            def reply(self, value, status=200):
                mode = None
                with fixture.lock:
                    if (
                        fixture.pending == "lost_ack"
                        and self.path == "/api/task"
                        or fixture.pending in ("headers", "body")
                        and self.path == "/api/tasks"
                    ):
                        mode, fixture.pending = fixture.pending, None
                if mode is None:
                    return super().reply(value, status)
                if mode == "lost_ack":
                    fixture.accepted_id = value["task_id"]
                    fixture.started.set()
                    self.close_connection = True
                    return
                raw = canonical(value)
                if mode == "body":
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.headers_common(len(raw))
                    self.end_headers()
                    self.wfile.write(raw[:1])
                    self.wfile.flush()
                fixture.started.set()
                fixture.release.wait(15)
                try:
                    if mode == "body":
                        self.wfile.write(raw[1:])
                    else:
                        super().reply(value, status)
                except OSError:
                    # A correctly bounded browser request can already be aborted.
                    pass

        server.RequestHandlerClass = Handler

    def arm(self, mode):
        self.started.clear()
        self.release.clear()
        with self.lock:
            self.pending = mode


@contextmanager
def between_fleet_targets(workspace, base):
    """Put the two real targets on distinct pages without creating extra media."""
    ids = [f"paging-{i:03}" for i in range(100)]
    with Store(workspace) as store:
        store.db.executemany(
            "INSERT INTO destinations(id,label,path,kind,identity,reserve) VALUES (?,?,?,'disk',?,0)",
            [
                (
                    ident,
                    "Fleet target 1 · offline",
                    str(base / ident),
                    json.dumps({"media_id": ident}),
                )
                for ident in ids
            ],
        )
        store.commit()
    try:
        yield
    finally:
        with Store(workspace) as store:
            store.db.executemany("DELETE FROM destinations WHERE id=?", [(ident,) for ident in ids])
            store.commit()


def history_fixture(workspace, count=150):
    """Owned synthetic history only; these rows do not claim executed archives."""
    ids = ["task-" + format(0xFFF0000000000000 + index, "016x") for index in range(count)]
    progress = canonical(
        {
            "phase": "Synthetic history fixture",
            "unit": "items",
            "done": 1,
            "total": 1,
            "elapsed_seconds": 1,
            "idle_seconds": 0,
            "events": [],
        }
    ).decode()
    with Store(workspace) as store:
        store.db.executemany(
            "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,created,updated,local_authority,progress,result) VALUES(?, 'verify', '{}', '{}', ?, 'COMPLETE', '2099-01-01T00:00:00Z', '2099-01-01T00:00:00Z', 0, ?, ?)",
            [
                (
                    ident,
                    "0" * 64,
                    progress,
                    canonical({"fixture": "history only; no execution"}).decode(),
                )
                for ident in ids
            ],
        )
        store.commit()
    return ids


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True)
    p.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    p.add_argument("--executable", help="Optional locally installed browser executable")
    p.add_argument(
        "--force-fallback-dialog", action="store_true", help="Qualify the non-native dialog path"
    )
    p.add_argument(
        "--parity-percent", type=int, default=0, help="Exercise real PAR2 creation when configured"
    )
    p.add_argument(
        "--user-xattrs", action="store_true", help="Exercise native user xattrs through the GUI"
    )
    p.add_argument(
        "--mixed-zip",
        action="store_true",
        help="Use ZIP Store and ZIP Deflate alongside PAX directory metadata",
    )
    p.add_argument(
        "--mixed-seven",
        action="store_true",
        help="Use ZIP Store, 7z LZMA2 and PAX directory metadata",
    )
    a = p.parse_args()
    if a.mixed_seven and (a.mixed_zip or a.user_xattrs):
        p.error("--mixed-seven requires ordinary files and is separate from --mixed-zip")
    mixed = a.mixed_seven or a.mixed_zip
    if a.mixed_zip and a.user_xattrs:
        p.error("--mixed-zip requires ordinary logical files")
    from playwright.sync_api import expect, sync_playwright

    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    records = []
    outcome = "FAILED"
    failure = None
    browser_version = None
    preference_ordering = {"status": "NOT_RUN"}
    workspace_binding = {"status": "NOT_RUN"}
    workspace_permission_workflow = {"status": "NOT_RUN"}
    usability_workflow = {"status": "NOT_RUN"}
    operation_details_workflow = {"status": "NOT_RUN"}
    multi_source_staging = {"status": "NOT_RUN"}
    staging_reconnect = {"status": "NOT_RUN"}
    media_copy_handoff = {"status": "NOT_RUN"}
    settings_workflow = {"status": "NOT_RUN"}
    durable_jobs_workflow = {"status": "NOT_RUN"}
    source_observation_workflow = {"status": "NOT_RUN"}
    staging_pool_workflow = {"status": "NOT_RUN"}
    collection_restore_workflow = {"status": "NOT_RUN"}
    mixed_media_workflow = {"status": "NOT_RUN"}
    external_artifacts_workflow = {"status": "NOT_RUN"}
    media_attachment_workflow = {"status": "NOT_RUN"}
    transport_workflow = {"status": "NOT_RUN"}
    native_controls_workflow = {"status": "NOT_RUN"}
    retention_workflow = {"status": "NOT_RUN"}
    live_jobs_workflow = {"status": "NOT_RUN"}
    request_recovery_workflow = {"status": "NOT_RUN"}
    diagnostics_workflow = {"status": "NOT_RUN"}
    native_metadata_workflow = {"status": "NOT_RUN"}
    ltfs_lifecycle_workflow = {"status": "NOT_RUN"}
    archive_fleet_workflow = {"status": "NOT_RUN"}
    history_maintenance_workflow = {"status": "NOT_RUN"}
    screenshots = []
    source_commit = os.environ.get("GITHUB_SHA")
    source_dirty = None
    try:
        source_commit = (
            source_commit
            or subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True
            ).strip()
        )
        source_dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=str(ROOT), text=True
            ).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        pass
    with tempfile.TemporaryDirectory(prefix="archivist-browser-") as t:
        base = Path(t)
        staging = base / "build"
        source = base / "Source"
        source.mkdir()
        for path, data in [
            ("Projects/Small App/src/main.py", b'print("Hello")\n' * 5000),
            ("Projects/Small App/README.md", b"Documentation\n" * 2000),
            ("Photos/2026/capture.bin", bytes(range(256)) * 2000),
            ("Software/Installer/README.txt", b"Installation notes"),
            ("Software/Installer/setup.bin", bytes(range(256)) * 1000),
            ("loose.txt", b"One root note"),
            ("Duplicate A.txt", b"Duplicate content for the recorded hash report"),
            ("Duplicate B.txt", b"Duplicate content for the recorded hash report"),
        ]:
            f = source / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
        (source / "Empty").mkdir()
        second_source = base / "Second Disk"
        second_source.mkdir()
        (second_source / "second-source.txt").write_bytes(b"Another source disk.\n" * 20)
        app = PreferenceDelayApplication(base / "workspace")
        server = make_server(app, 0)
        delivery_faults = ResponseFaultFixture(server)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"
        previous_config = os.environ.get("ARCHIVIST_CONFIG_HOME")
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")

        def passed(name):
            records.append({"check": name, "result": "PASS"})

        try:
            if a.user_xattrs:
                os.setxattr(source / "loose.txt", "user.archivist-gui", b"binary\x00\xffmetadata")
            with sync_playwright() as pw:
                launch = {"headless": True}
                if a.executable:
                    launch["executable_path"] = a.executable
                if a.browser == "chromium":
                    launch["chromium_sandbox"] = True
                browser = getattr(pw, a.browser).launch(**launch)
                browser_version = browser.version
                main_context = browser.new_context(
                    viewport={"width": 1440, "height": 1000}, color_scheme="light"
                )
                page = main_context.new_page()
                page.context.tracing.start(screenshots=True, snapshots=True, sources=True)
                try:
                    page.set_default_timeout(15000)

                    def screenshot(filename, title, explanation):
                        path = out / filename
                        targets = {
                            "tutorial-00-workspace-permission.png": "#workspace-onboarding",
                            "tutorial-01-settings.png": "#view-settings",
                            "tutorial-02-jobs.png": "#view-jobs",
                            "tutorial-03-sources.png": "#view-sources",
                            "tutorial-04-plan.png": "#view-plan",
                            "tutorial-05-archive.png": "#view-archive",
                            "tutorial-06-recover.png": "#recovery-result",
                            "tutorial-07-mixed-media.png": "#allocation",
                            "tutorial-10-copy-readback.png": "#replica-history-panel",
                            "tutorial-14-register-existing.png": "#artifact-registration-result",
                            "tutorial-17-collection-waiting.png": "#collection-recovery",
                            "tutorial-18-collection-complete.png": "#collection-recovery",
                            "tutorial-20-transport-inspection.png": "#transport-result",
                            "tutorial-21-transport-recovery.png": "#transport-result",
                            "tutorial-29-offline-catalogue.png": "#archive-catalogues",
                            "tutorial-31-batch-complete.png": "#archive-fleet",
                        }
                        target = (
                            "#dialog"
                            if page.locator("#dialog").is_visible()
                            else targets.get(filename)
                        )
                        hidden_chrome = []
                        treatment = "Unmodified live viewport."
                        if target == "#dialog":
                            if page.locator("#dialog").get_attribute("aria-modal") == "false":
                                page.screenshot(path=str(path), full_page=False)
                                treatment = "Unmodified live task viewport with navigation and activity chrome."
                            else:
                                page.locator(target).screenshot(path=str(path))
                                treatment = "Unmodified live modal dialog; the visible scroll area is captured."
                        elif target:
                            # The modern frame scrolls long panels within main.
                            # An element screenshot larger than its scrollport may
                            # capture blank/clipped areas. Photograph the actual
                            # window at the panel instead, including all chrome.
                            page.locator(target).evaluate(
                                "element => element.scrollIntoView({block:'start', inline:'nearest'})"
                            )
                            page.screenshot(path=str(path), full_page=False)
                            treatment = "Unmodified live viewport scrolled to the named panel; longer content continues below."
                        else:
                            page.locator("#notice").scroll_into_view_if_needed()
                            page.screenshot(path=str(path), full_page=False)
                        screenshots.append(
                            {
                                "file": filename,
                                "capture_target": target or "application viewport",
                                "capture_treatment": treatment,
                                "capture_hidden_chrome": hidden_chrome,
                                "title": title,
                                "explanation": explanation,
                                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            }
                        )

                    def open_disclosure(selector):
                        disclosure = page.locator(selector)
                        expect(disclosure).to_be_visible(timeout=30000)
                        if not disclosure.evaluate("node => node.open"):
                            disclosure.locator(":scope > summary").click()

                    def open_review_evidence():
                        summary = page.get_by_text(
                            "Current capacity, identities and complete review evidence", exact=True
                        )
                        expect(summary).to_be_visible(timeout=30000)
                        disclosure = summary.locator("..")
                        if not disclosure.evaluate("node => node.open"):
                            summary.click()

                    def open_storage_panel(panel_id):
                        panel = page.locator("#" + panel_id)
                        if not panel.evaluate("node => node.open"):
                            panel.locator(":scope > summary").click()

                    def click_build_action(name, row=None):
                        owner = row if row is not None else page.locator("#build-rows")
                        # A closed native details element removes its contents
                        # from the accessibility tree. Locate the intended
                        # button first, then open its visible summary normally.
                        control = owner.get_by_role(
                            "button", name=name, exact=True, include_hidden=True
                        ).first
                        expect(control).to_be_attached(timeout=15000)
                        if not control.is_visible():
                            control.locator("xpath=ancestor::details[1]/summary").click()
                        expect(control).to_be_visible()
                        control.click()

                    errors = []
                    submitted_actions = []
                    submitted_controls = []
                    page.on("pageerror", lambda e: errors.append(str(e)))

                    def observe_submission(request):
                        if request.url == origin + "/api/task" and request.method == "POST":
                            submitted_actions.append(json.loads(request.post_data)["action"])
                        elif (
                            request.url == origin + "/api/job-control" and request.method == "POST"
                        ):
                            submitted_controls.append(json.loads(request.post_data)["action"])

                    page.on("request", observe_submission)
                    page.add_init_script(
                        "window.__cspViolations=[]; document.addEventListener('securitypolicyviolation', function(e){window.__cspViolations.push({blockedURI:e.blockedURI,directive:e.effectiveDirective}); if(e.blockedURI==='inline') document.documentElement.setAttribute('data-test-inline-csp','blocked');});"
                    )
                    if a.force_fallback_dialog:
                        page.add_init_script(
                            "HTMLDialogElement.prototype.showModal=undefined; HTMLDialogElement.prototype.close=undefined;"
                        )
                    # A separate fresh service proves that merely opening the
                    # browser cannot create even the control workspace.
                    pending_workspace = base / "reviewed-control-workspace"
                    pending_server = make_server(None, 0, workspace=pending_workspace)
                    pending_thread = threading.Thread(
                        target=pending_server.serve_forever, daemon=True
                    )
                    pending_thread.start()
                    try:
                        pending_origin = "http://127.0.0.1:" + str(pending_server.server_port)
                        page.goto(pending_origin + "/", wait_until="networkidle")
                        expect(page.locator("#workspace-onboarding")).to_be_visible()
                        expect(page.locator("#app-shell")).to_be_hidden()
                        expect(
                            page.get_by_role("button", name="Approve control workspace", exact=True)
                        ).to_be_disabled()
                        assert not pending_workspace.exists()
                        assert pending_server.tasks.app is None
                        startup_cases, original_viewport = gui_usability.startup(
                            page, pending_workspace
                        )
                        assert pending_server.tasks.app is None
                        page.get_by_role(
                            "button", name="Review workspace permission", exact=True
                        ).click()
                        expect(page.locator("#workspace-approval-report")).to_contain_text(
                            str(pending_workspace)
                        )
                        expect(
                            page.get_by_role("button", name="Approve control workspace", exact=True)
                        ).to_be_enabled()
                        assert not pending_workspace.exists()
                        screenshot(
                            "tutorial-00-workspace-permission.png",
                            "Approve the control workspace before its first write",
                            "The application has not created its database, locks or job journal. This read-only review names the exact control workspace and identity; archive media retain separate per-operation write approval.",
                        )
                        changed = base / "unapproved-control-workspace"
                        page.get_by_label("Control workspace directory", exact=True).fill(
                            str(changed)
                        )
                        expect(
                            page.get_by_role("button", name="Approve control workspace", exact=True)
                        ).to_be_disabled()
                        assert not changed.exists() and not pending_workspace.exists()
                        page.get_by_label("Control workspace directory", exact=True).fill(
                            str(pending_workspace)
                        )
                        page.get_by_role(
                            "button", name="Review workspace permission", exact=True
                        ).click()
                        expect(
                            page.get_by_role("button", name="Approve control workspace", exact=True)
                        ).to_be_enabled()
                        page.get_by_role(
                            "button", name="Approve control workspace", exact=True
                        ).click()
                        expect(page.locator("#app-shell")).to_be_visible()
                        expect(page.locator("#workspace-name")).to_have_text(str(pending_workspace))
                        assert (pending_workspace / "workspace.sqlite").is_file()
                        assert not changed.exists()
                        workspace_permission_workflow = {
                            "status": "PASS",
                            "startup_created_workspace": False,
                            "review_created_workspace": False,
                            "path_edit_revoked_review": True,
                            "explicit_confirmation_created_workspace": True,
                            "unapproved_other_path_created": False,
                        }
                        passed(
                            "Read-only GUI startup and workspace review precede the first explicitly approved database or job-journal write"
                        )
                        first_use = gui_usability.first_use(page, base, pending_server.tasks.app)
                        usability_workflow = {
                            "status": "PASS",
                            "startup_cases": startup_cases,
                            "first_use": first_use,
                        }
                        passed(
                            "Rendered theme contrast and constrained-window first-use archive, copy and recovery"
                        )
                        page.set_viewport_size(original_viewport)
                        page.emulate_media(color_scheme="light")

                    finally:
                        pending_server.shutdown()
                        pending_server.server_close()
                        pending_server.tasks.close()
                        pending_thread.join(timeout=10)
                    response = page.goto(origin + "/", wait_until="networkidle")
                    assert response.status == 200
                    assert "script-src 'self'" in response.headers["content-security-policy"]
                    expect(page.locator("#workspace-name")).not_to_have_text("")
                    expect(page.locator("#app-version")).to_have_text(__version__)
                    expect(page.locator("#app-version")).to_have_attribute(
                        "title", __commit__ or __version__
                    )
                    page.locator("#app-shell").wait_for(state="visible")
                    page.locator("#compatibility").wait_for(state="hidden")
                    passed(
                        "Native localhost navigation and capability bootstrap under the server CSP"
                    )
                    gui_usability.navigate(page, "Settings")
                    expect(page.locator("#settings-state")).to_contain_text("Saved revision")
                    timeout_setting = page.locator('[data-setting-key="defaults.scan.timeout"]')
                    hash_setting = page.locator('[data-setting-key="defaults.scan.hash_files"]')
                    expect(
                        page.locator('[data-setting-key="defaults.scan.backend"]')
                    ).to_have_value("filesystem")
                    timeout_setting.fill("31")
                    page.locator("#settings-cancel").click()
                    expect(timeout_setting).to_have_value("1800")
                    timeout_setting.fill("31")
                    page.locator("#settings-save").click()
                    expect(page.locator("#dialog-title")).to_have_text("Review workspace settings")
                    expect(page.locator("#dialog-body")).to_contain_text("1800")
                    assert app.call("settings")["values"]["defaults.scan.timeout"] == 1800
                    page.locator("#dialog-submit").click()
                    expect(page.locator("#settings-state")).to_contain_text("Saved revision")
                    saved = app.call("settings")
                    assert saved["values"]["defaults.scan.timeout"] == 31
                    hash_setting.check()
                    page.locator('[data-setting-key="defaults.plan.minimum"]').fill("1")
                    page.locator('[data-setting-key="defaults.plan.target"]').fill("0")
                    page.locator("#settings-save").click()
                    expect(page.locator("#settings-state")).to_contain_text("POLICY_LIMIT")
                    assert app.call("settings") == saved
                    page.locator("#settings-cancel").click()
                    hash_setting.check()
                    approved_call(
                        app,
                        "settings_update",
                        {
                            "expected_revision": saved["revision"],
                            "changes": {"defaults.scan.timeout": 32},
                        },
                    )
                    page.locator("#settings-save").click()
                    expect(page.locator("#settings-state")).to_contain_text("SETTINGS_STALE")
                    expect(hash_setting).to_be_checked()
                    assert app.call("settings")["values"]["defaults.scan.hash_files"] is False
                    page.locator("#settings-reload").click()
                    expect(timeout_setting).to_have_value("32")
                    expect(hash_setting).not_to_be_checked()
                    page.locator("#settings-reset").click()
                    page.get_by_label("Reset scope", exact=True).select_option("key")
                    page.get_by_label("Setting to reset", exact=True).select_option(
                        "defaults.scan.timeout"
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("1 saved override")
                    screenshot(
                        "tutorial-24-scoped-reset.png",
                        "Reset one saved default",
                        "The current revision and selected scope are reviewed before resetting a saved default. Existing jobs, plans and archives keep their recorded settings.",
                    )
                    page.get_by_role("button", name="Reset selected defaults", exact=True).click()
                    expect(page.locator("#settings-state")).to_contain_text("Saved revision")
                    expect(timeout_setting).to_have_value("1800")
                    assert app.call("settings")["origins"]["defaults.scan.timeout"] == "default"
                    screenshot(
                        "tutorial-01-settings.png",
                        "Review saved settings",
                        "Filesystem scanning is the default. Save validates the complete settings update; Cancel retains the current revision.",
                    )
                    settings_workflow = {
                        "status": "PASS",
                        "save_cancel": True,
                        "atomic_rejection": True,
                        "stale_revision_refused": True,
                        "filesystem_default": True,
                        "scoped_reset": True,
                    }
                    passed(
                        "Real Settings Save/Cancel, atomic invalid-batch refusal and stale-revision rejection"
                    )
                    gui_usability.navigate(page, "1 Source")
                    page.locator("#filesystem-snapshots summary").click()
                    page.locator("#snapshot-refresh").click()
                    expect(page.locator("#snapshot-list")).to_contain_text("0 recorded snapshots")
                    page.locator("#snapshot-create").click()
                    expect(page.locator("#dialog-body")).to_contain_text("Linux Btrfs only")
                    page.keyboard.press("Escape")
                    passed(
                        "Snapshot controls expose the native boundary and list actual workspace records"
                    )
                    # Draft tasks are non-modal; verify actual intra-app navigation
                    # and then test focus containment on a genuine short decision.
                    page.get_by_role("button", name="Scan a source…", exact=True).click()
                    expect(page.locator("#dialog")).to_have_attribute("aria-modal", "false")
                    page.get_by_label("Source directory", exact=True).fill(str(source))
                    page.get_by_label("Label (optional)", exact=True).fill("Navigation draft")
                    gui_usability.navigate(page, "Jobs")
                    expect(page.locator("#dialog")).not_to_be_visible()
                    page.get_by_role("button", name="Resume Scan source", exact=True).click()
                    expect(page.get_by_label("Source directory", exact=True)).to_have_value(
                        str(source)
                    )
                    expect(page.get_by_label("Label (optional)", exact=True)).to_have_value(
                        "Navigation draft"
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#dialog")).not_to_be_visible()
                    expect(page.locator("#new-scan")).to_be_focused()
                    passed("Task navigation retains unsubmitted draft without submission")
                    before_drafts = list(submitted_actions)
                    for number in range(1, 13):
                        page.locator("#new-scan").click()
                        page.get_by_label("Label (optional)", exact=True).fill(f"Pending {number}")
                        gui_usability.navigate(page, "Jobs")
                        gui_usability.navigate(page, "1 Source")
                    drafts = page.locator("#task-drafts")
                    expect(drafts.get_by_role("group")).to_have_count(12)
                    ninth = drafts.get_by_role("group", name="Draft 9", exact=True)
                    ninth.get_by_role("button", name="Resume Scan source").press("Enter")
                    expect(page.get_by_label("Label (optional)", exact=True)).to_have_value(
                        "Pending 9"
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#new-scan")).to_be_focused()
                    expect(page.locator("#dialog-body > *")).to_have_count(0)
                    for _ in range(11):
                        drafts.get_by_role("button", name="Discard Scan source").first.click()
                    expect(drafts).to_be_hidden()
                    expect(drafts.locator(":scope > *")).to_have_count(0)
                    assert submitted_actions == before_drafts
                    passed(
                        "Twelve draft tasks resume by number and release all controls on discard"
                    )
                    page.locator("#file-menu summary").click()
                    quit_button = page.locator('[data-file="quit"]')
                    quit_button.focus()
                    page.keyboard.press("Enter")
                    expect(page.locator("#dialog")).to_have_attribute("aria-modal", "true")
                    page.locator("#dialog-submit").focus()
                    page.keyboard.press("Tab")
                    expect(page.locator("#dialog-close")).to_be_focused()
                    page.keyboard.press("Shift+Tab")
                    expect(page.locator("#dialog-submit")).to_be_focused()
                    page.keyboard.press("Escape")
                    assert not page.locator("#dialog").is_visible()
                    passed(
                        "Modal keyboard focus cycle, Escape dismissal and focus return"
                        + (
                            " using fallback dialog"
                            if a.force_fallback_dialog
                            else " using native dialog"
                        )
                    )
                    page.get_by_role("button", name="Scan a source…", exact=True).click()
                    page.get_by_label("Source directory", exact=True).fill(str(source))
                    page.get_by_label("Label (optional)", exact=True).fill(
                        "Workshop sample · synthetic"
                    )
                    page.get_by_text("Advanced source and acquisition options", exact=True).click()
                    page.get_by_label("Acquisition", exact=True).select_option("filesystem")
                    page.get_by_label("Read every file now and record SHA-256 (slower)").check()
                    # Advisory estimates cannot launch a scan or change its inputs.
                    before_estimates = list(submitted_actions)
                    forecast = page.get_by_text("Estimate space, memory and time", exact=True)
                    forecast.click()
                    page.get_by_label("Estimated files", exact=True).fill("100000")
                    page.get_by_label("Total file data", exact=True).fill("1TB")
                    expect(page.locator(".forecast-phase")).to_have_count(6)
                    extension_choice = page.get_by_label(
                        "Cache extensions for file type reports", exact=True
                    )
                    expect(extension_choice).to_be_checked()
                    expect(page.locator(".forecast-result")).to_contain_text("249 B")
                    expect(page.locator(".forecast-result")).to_contain_text(
                        "Source payload passes through staging · 2"
                    )
                    early = page.get_by_label(
                        "Read every file now and record SHA-256 (slower)", exact=True
                    )
                    early.uncheck()
                    expect(page.locator(".forecast-result")).to_contain_text(
                        "Source payload passes through staging · 1"
                    )
                    expect(page.locator(".forecast-result")).to_contain_text(
                        "Archive verification needs 0 source bytes"
                    )
                    early.check()
                    expect(page.locator(".forecast-result")).to_contain_text("249 B")
                    page.get_by_text("Where the space goes", exact=True).click()
                    tables = page.locator(".forecast-result table")
                    costs = tables.filter(has_text="Estimated cost")
                    scenarios = tables.filter(has_text="Files per row")
                    expect(scenarios).to_contain_text("Working space")
                    expect(scenarios.locator("tbody tr")).to_have_count(3)
                    expect(scenarios.locator("tbody tr").nth(1)).to_contain_text("128")
                    expect(costs).to_contain_text("Extension cache")
                    expect(costs).to_contain_text("File membership")
                    suffix = page.get_by_label("Average suffix bytes per file", exact=True)
                    suffix.fill("10")
                    expect(page.locator(".forecast-result")).to_contain_text("256 B")
                    suffix.fill("")
                    extension_choice.uncheck()
                    expect(page.locator(".forecast-result")).to_contain_text("246 B")
                    page.get_by_label(
                        "Cache metadata fingerprints for repeat planning", exact=True
                    ).check()
                    page.get_by_label("Cache extensions for file type reports", exact=True).check()
                    expect(page.locator(".forecast-result")).to_contain_text("283 B")
                    page.get_by_label("Estimated files", exact=True).fill("9007199254740993")
                    expect(page.locator(".forecast-result")).to_contain_text("9007199254740993")
                    expect(page.locator(".forecast-result .error")).to_be_visible()
                    page.get_by_label("Estimated files", exact=True).fill("-1")
                    expect(page.locator(".forecast-panel [role=status]")).to_contain_text(
                        "Estimate unavailable"
                    )
                    expect(page.locator(".forecast-phase")).to_have_count(0)
                    page.get_by_label("Estimated files", exact=True).fill("100000")
                    expect(page.locator(".forecast-phase")).to_have_count(6)
                    assert list(submitted_actions) == before_estimates
                    forecast.click()
                    passed(
                        "Index choices update advisory resources and preserve exact counts without submitting work"
                    )
                    # Operation details are a passive projection of the exact form,
                    # independently of the live inspection and scan which follow.
                    before_details_actions = list(submitted_actions)

                    def source_signature():
                        return {
                            item.relative_to(source).as_posix(): {
                                "size": item.stat().st_size,
                                "mtime_ns": item.stat().st_mtime_ns,
                                "mode": item.stat().st_mode,
                                "sha256": hashlib.sha256(item.read_bytes()).hexdigest(),
                            }
                            for item in source.rglob("*")
                            if item.is_file()
                        }

                    original_signature = source_signature()
                    page.locator("#dialog-operation-details").click()
                    expect(page.locator(".operation-status")).to_contain_text("Draft explanation")
                    expect(page.locator("#dialog-submit")).to_be_hidden()
                    expect(page.locator("#task-inspector-title")).to_be_focused()
                    expect(page.get_by_label("Source directory", exact=True)).to_be_visible()
                    expect(page.locator("#dialog")).to_have_attribute("aria-modal", "false")
                    operation_report = page.evaluate(
                        "operationDetailsState.panel.operationParts.report"
                    )
                    assert operation_report["format"] == "ArchivistOperationExplanation/1"
                    assert operation_report["action"] == "scan"
                    assert operation_report["arguments"]["root"] == str(source)
                    assert operation_report["arguments"]["hash_files"] is True
                    assert operation_report["arguments"]["cache_fingerprints"] is True
                    assert operation_report["arguments"]["cache_extensions"] is True
                    assert "files" not in operation_report["arguments"]
                    assert "logical_bytes" not in operation_report["arguments"]
                    assert operation_report["authority"]["grants_authority"] is False
                    assert operation_report["privacy"]["passive_io"] == "NONE"
                    assert operation_report["command"]["copyable"] is True
                    assert "--yes" not in operation_report["command"]["argv"]
                    page.locator("#task-inspector-title").focus()
                    page.keyboard.press("Tab")
                    assert page.evaluate(
                        "document.getElementById('task-inspector').contains(document.activeElement)"
                    ), "Inspector keyboard entry failed"
                    # Controlled clipboard adapters exercise the actual browser
                    # click handlers, success notice and denied-permission fallback.
                    page.evaluate("""() => {
                        window.__detailsCopied = [];
                        window.__detailsClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
                        Object.defineProperty(navigator, 'clipboard', { configurable:true, value:{ writeText: async text => { window.__detailsCopied.push(text); } } });
                    }""")
                    page.get_by_role("button", name="Copy command", exact=True).click()
                    expect(page.locator(".operation-copy-status")).to_contain_text("Command copied")
                    assert (
                        page.evaluate("window.__detailsCopied[0]")
                        == operation_report["copy"]["command"]
                    )
                    page.get_by_role("button", name="Copy review summary", exact=True).click()
                    expect(page.locator(".operation-copy-status")).to_contain_text(
                        "Redacted review summary copied"
                    )
                    copied_summary = page.evaluate("window.__detailsCopied[1]")
                    assert copied_summary == operation_report["copy"]["summary"]
                    assert (
                        str(source) not in copied_summary
                        and str(app.workspace) not in copied_summary
                    )
                    page.get_by_role("button", name="Copy structured details", exact=True).click()
                    expect(page.locator(".operation-copy-status")).to_contain_text(
                        "Redacted structured details copied"
                    )
                    copied_structured = page.evaluate("window.__detailsCopied[2]")
                    assert copied_structured == operation_report["copy"]["structured"]
                    assert json.loads(copied_structured)["privacy"]["redacted"] is True
                    assert (
                        str(source) not in copied_structured
                        and str(app.workspace) not in copied_structured
                    )
                    geometries = []
                    for width, height in (
                        (1366, 768),
                        (683, 384),
                        (320, 700),
                        (390, 700),
                        (480, 600),
                        (768, 860),
                        (1024, 700),
                        (1280, 800),
                        (1920, 1080),
                        (2560, 1200),
                    ):
                        page.set_viewport_size({"width": width, "height": height})
                        heading = page.locator("#task-inspector-title")
                        heading.scroll_into_view_if_needed()
                        geometry = heading.evaluate("""node => {
                            const r=node.getBoundingClientRect(), body=document.querySelector('#task-inspector'), draft=document.querySelector('#dialog-body');
                            const d=draft.getBoundingClientRect(), i=body.getBoundingClientRect();
                            return { width:innerWidth, height:innerHeight, left:r.left, right:r.right,
                                top:r.top, bottom:r.bottom, body_scroll_width:body.scrollWidth,
                                body_client_width:body.clientWidth, draft_scroll_width:draft.scrollWidth,
                                draft_client_width:draft.clientWidth, page_scroll_width:document.documentElement.scrollWidth,
                                layout:i.left >= d.right-1 ? 'split' : i.top >= d.bottom-1 ? 'stacked' : 'overlap',
                                task_content_height:document.querySelector('#dialog-content').clientHeight,
                                device_pixel_ratio:devicePixelRatio };
                        }""")
                        assert geometry["left"] >= -1 and geometry["right"] <= width + 1, geometry
                        assert geometry["top"] >= -1 and geometry["bottom"] <= height + 1, geometry
                        assert geometry["page_scroll_width"] <= width + 1, geometry
                        assert geometry["body_scroll_width"] <= geometry["body_client_width"] + 1, (
                            geometry
                        )
                        assert (
                            geometry["draft_scroll_width"] <= geometry["draft_client_width"] + 1
                        ), geometry
                        assert geometry["layout"] == ("split" if width >= 1050 else "stacked"), (
                            geometry
                        )
                        if height >= 640:
                            assert geometry["task_content_height"] >= 160, geometry
                        back = page.get_by_role("button", name="Back to form", exact=True)
                        back.scroll_into_view_if_needed()
                        expect(back).to_be_in_viewport()
                        geometry["back_reachable"] = True
                        geometries.append(geometry)
                        heading.scroll_into_view_if_needed()
                        if width == 1366:
                            screenshot(
                                "tutorial-33-operation-details.png",
                                "Inspect an operation beside its draft",
                                "The passive explanation appears beside the actual inputs and shows source/control roles, effects, procedure and equivalent guarded CLI. Describing and copying do not submit a job or grant write authority.",
                            )
                        if width == 320:
                            screenshot(
                                "tutorial-34-operation-details-narrow.png",
                                "Read operation details on a narrow screen",
                                "At 320 CSS pixels the retained draft and its inspector stack in one scrolling task. Long evidence tables scroll locally; the Back to form action stays reachable.",
                            )
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    # Text-resizing via CSS is deliberately not native browser
                    # zoom. The same live form and inspector are exercised.
                    text_scale_layout = []
                    for percent in (100, 150, 200):
                        page.evaluate(
                            "percent => document.documentElement.style.fontSize=percent+'%'",
                            percent,
                        )
                        heading = page.locator("#task-inspector-title")
                        heading.scroll_into_view_if_needed()
                        scale = page.evaluate("""() => {
                            const d=document.querySelector('#dialog-body'), i=document.querySelector('#task-inspector');
                            return {font_px:parseFloat(getComputedStyle(document.documentElement).fontSize),
                                page_width:innerWidth, document_width:document.documentElement.scrollWidth,
                                draft_width:d.clientWidth, draft_scroll_width:d.scrollWidth,
                                inspector_width:i.clientWidth, inspector_scroll_width:i.scrollWidth};
                        }""")
                        assert scale["document_width"] <= scale["page_width"] + 1, scale
                        assert scale["draft_scroll_width"] <= scale["draft_width"] + 1, scale
                        assert scale["inspector_scroll_width"] <= scale["inspector_width"] + 1, (
                            scale
                        )
                        back = page.get_by_role("button", name="Back to form", exact=True)
                        back.scroll_into_view_if_needed()
                        expect(back).to_be_in_viewport()
                        text_scale_layout.append(
                            {"percent": percent, "back_reachable": True, **scale}
                        )
                    page.evaluate("document.documentElement.style.removeProperty('font-size')")
                    page.emulate_media(forced_colors="active")
                    forced_color_layout = {"state": "NOT_SUPPORTED"}
                    if page.evaluate("matchMedia('(forced-colors: active)').matches"):
                        back = page.get_by_role("button", name="Back to form", exact=True)
                        back.scroll_into_view_if_needed()
                        back.focus()
                        expect(back).to_be_in_viewport()
                        assert back.evaluate(
                            "node=>getComputedStyle(node).outlineStyle!=='none' && parseFloat(getComputedStyle(node).outlineWidth)>=2"
                        )
                        forced_color_layout = {
                            "state": "PASS",
                            "focus_outline": True,
                            "contrast": gui_usability.contrast(
                                page, ("#dialog-title", "#dialog-cancel", "#task-inspector-title")
                            ),
                        }
                    page.emulate_media(forced_colors="none")
                    # Measure normal text tokens in both shipped themes, rather
                    # than assuming the existing palette passes contrast.
                    old_appearance = page.evaluate(
                        "document.documentElement.getAttribute('data-appearance')"
                    )
                    contrasts = []

                    def luminance(color):
                        if re.fullmatch(r"#[0-9a-fA-F]{3}", color):
                            color = "#" + "".join(character * 2 for character in color[1:])
                        assert re.fullmatch(r"#[0-9a-fA-F]{6}", color), color
                        values = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
                        linear = [
                            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                            for value in values
                        ]
                        return sum(
                            weight * value
                            for weight, value in zip((0.2126, 0.7152, 0.0722), linear)
                        )

                    for theme in ("light", "dark"):
                        colors = page.evaluate(
                            """theme => {
                            document.documentElement.setAttribute('data-appearance',theme);
                            const css=getComputedStyle(document.documentElement), result={};
                            ['ink','muted','danger','warning','good','accent','accent-ink','surface','bg'].forEach(key=>result[key]=css.getPropertyValue('--'+key).trim()); return result;
                        }""",
                            theme,
                        )
                        pairs = [
                            (foreground, background)
                            for foreground in (
                                "ink",
                                "muted",
                                "danger",
                                "warning",
                                "good",
                                "accent",
                            )
                            for background in ("surface", "bg")
                        ] + [("accent-ink", "accent")]
                        for foreground, background in pairs:
                            high, low = sorted(
                                (luminance(colors[foreground]), luminance(colors[background])),
                                reverse=True,
                            )
                            ratio = (high + 0.05) / (low + 0.05)
                            assert ratio >= 4.5, (theme, foreground, background, ratio)
                            contrasts.append(
                                {
                                    "theme": theme,
                                    "foreground": foreground,
                                    "background": background,
                                    "ratio": round(ratio, 3),
                                }
                            )
                    page.evaluate(
                        "value => { if(value===null) document.documentElement.removeAttribute('data-appearance'); else document.documentElement.setAttribute('data-appearance',value); }",
                        old_appearance,
                    )
                    page.evaluate(
                        "Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async()=>{throw new Error('Fixture clipboard permission denied');}}})"
                    )
                    page.get_by_role("button", name="Copy review summary", exact=True).click()
                    fallback = page.get_by_label("Selectable copy text", exact=True)
                    expect(fallback).to_be_visible()
                    expect(fallback).to_have_value(operation_report["copy"]["summary"])
                    expect(fallback).to_be_focused()
                    screenshot(
                        "tutorial-35-operation-copy-review.png",
                        "Copy a redacted review for another person",
                        "The review summary omits local paths and authority. When clipboard permission is denied, the exact text remains selectable; nothing is sent to another service.",
                    )
                    assert list(submitted_actions) == before_details_actions
                    assert source_signature() == original_signature
                    # A controlled cached-revision change exercises the displayed
                    # stale state; backend stale authority is tested separately.
                    page.get_by_label("Label (optional)", exact=True).fill(
                        "Changed during inspection"
                    )
                    expect(page.locator(".operation-status")).to_contain_text("Stale explanation")
                    expect(
                        page.get_by_role("button", name="Copy command", exact=True)
                    ).to_be_disabled()
                    page.get_by_label("Label (optional)", exact=True).fill(
                        "Workshop sample · synthetic"
                    )
                    expect(
                        page.get_by_role("button", name="Copy command", exact=True)
                    ).to_be_disabled()
                    page.get_by_role("button", name="Back to form", exact=True).click()
                    page.locator("#dialog-operation-details").click()
                    expect(page.locator(".operation-status")).to_contain_text("Draft explanation")
                    expect(
                        page.get_by_role("button", name="Copy command", exact=True)
                    ).to_be_enabled()
                    old_revision = page.evaluate("S.status.operational_settings.revision")
                    page.evaluate(
                        "S.status.operational_settings.revision++; operationDetailsCurrent()"
                    )
                    expect(
                        page.get_by_role("button", name="Copy command", exact=True)
                    ).to_be_disabled()
                    expect(page.locator(".operation-status")).to_contain_text("Stale explanation")
                    page.evaluate(
                        "revision=>{S.status.operational_settings.revision=revision;}", old_revision
                    )
                    page.evaluate(
                        """() => { if(window.__detailsClipboard) Object.defineProperty(navigator,'clipboard',window.__detailsClipboard); else delete navigator.clipboard; }"""
                    )
                    page.get_by_role("button", name="Back to form", exact=True).click()
                    expect(page.get_by_label("Source directory", exact=True)).to_have_value(
                        str(source)
                    )
                    expect(page.locator("#dialog-operation-details")).to_be_focused()
                    expect(page.locator("#dialog-submit")).to_be_visible()
                    operation_details_workflow = {
                        "status": "PASS",
                        "passive_no_task_submission": True,
                        "source_payloads_unchanged": True,
                        "workspace_authority_granted": False,
                        "exact_command_copy": True,
                        "redacted_summary_copy": True,
                        "redacted_structured_copy": True,
                        "clipboard_success_and_denial": "Controlled adapters exercised actual native-browser click handlers",
                        "clipboard_fallback_selectable": True,
                        "stale_cached_revision_disables_command": True,
                        "form_retained": True,
                        "keyboard_focus_contained": True,  # actual short modal above
                        "task_draft_visible": True,
                        "task_inspector_nonmodal": True,
                        "inspector_focus_return": True,
                        "edited_draft_permanently_stales_copy": True,
                        "text_scale_method": "Actual CSS root-font resizing, not native browser zoom",
                        "text_scale_layout": text_scale_layout,
                        "forced_color_layout": forced_color_layout,
                        "geometries": geometries,
                        "zoom_method": "683x384 CSS viewport exercises the reflow area of a 1366x768 screen at 200% zoom. Native browser zoom was not invoked or qualified; device pixel ratio is recorded separately.",
                        "contrast_pairs": contrasts,
                    }
                    passed(
                        "Passive operation details preserve exact inputs, source bytes, guarded copy, redaction, clipboard fallback, keyboard focus and narrow/zoom layout"
                    )
                    page.get_by_role("button", name="Inspect storage", exact=True).click()
                    expect(page.locator("#dialog-body .storage-observation")).to_contain_text(
                        "Storage observations", timeout=15000
                    )
                    expect(page.locator("#dialog-body .storage-observation")).to_contain_text(
                        str(source)
                    )
                    passed("Named source storage inspection reports observed filesystem evidence")
                    app.hold_scan.set()
                    history_ids = history_fixture(app.workspace)
                    delivery_faults.arm("lost_ack")
                    scans_before = submitted_actions.count("scan")
                    page.get_by_role("button", name="Scan", exact=True).click()
                    page.get_by_role("button", name="Confirm scan", exact=True).click()
                    assert app.scan_waiting.wait(10), (
                        "Actual scan worker did not reach fixture checkpoint"
                    )
                    assert delivery_faults.started.wait(5), (
                        "Fixture did not drop the accepted acknowledgement"
                    )
                    active_id = delivery_faults.accepted_id
                    gui_usability.navigate(page, "Jobs")
                    active_card = page.locator('.job-card[data-job-id="' + active_id + '"]')
                    expect(active_card).to_contain_text("RUNNING", timeout=15000)
                    active_card.get_by_role("button", name="Details and events", exact=True).click()
                    expect(page.locator("#job-title")).to_contain_text("scan")

                    def check_job_context(card, state, controls):
                        context = f"scan {active_id} · {state}"
                        expect(card).to_have_accessible_name(context)
                        for name in controls:
                            control = card.get_by_role("button", name=name, exact=True)
                            expect(control).to_have_accessible_description(context)

                    check_job_context(
                        active_card,
                        "running",
                        (
                            "Pause",
                            "Cancel",
                            "Details and events",
                            "Operation details · Job controls",
                        ),
                    )
                    expect(page.locator("#task-phase")).to_have_role("status")
                    expect(page.locator("#task-phase")).to_have_attribute("aria-atomic", "true")
                    active_card.get_by_role("button", name="Pause", exact=True).focus()
                    stable = page.evaluate(
                        """async id => {
                        const card = document.querySelector('.job-card[data-job-id="' + id + '"]');
                        const control = document.activeElement, identity = card.querySelector('p.path');
                        const disclosure = document.querySelector('#job-facts details'); disclosure.open = true;
                        const range = document.createRange(); range.selectNodeContents(identity);
                        const selection = window.getSelection(); selection.removeAllRanges(); selection.addRange(range);
                        const selected = selection.toString(), scroll = window.scrollY;
                        let repeats = 0;
                        const observers = ['task-phase', 'jobs-summary'].map(id => {
                            const node = document.getElementById(id);
                            let previous = node.textContent;
                            const observer = new MutationObserver(() => {
                                if (previous === node.textContent) repeats++;
                                previous = node.textContent;
                            });
                            observer.observe(node, {subtree:true, childList:true, characterData:true});
                            return observer;
                        });
                        clearTimeout(pollingTimer);
                        for (let i = 0; i < 100; i++) { await polling(); clearTimeout(pollingTimer); }
                        observers.forEach(observer => observer.disconnect());
                        const result = {duplicate_status_updates: repeats, same_card: document.querySelector('.job-card[data-job-id="' + id + '"]') === card,
                            same_focused_control: document.activeElement === control,
                            selection_retained: selection.toString() === selected,
                            disclosure_open: disclosure.open, scroll_change: Math.abs(window.scrollY - scroll),
                            active_job: S.active, active_count: S.tasks.filter(t => t.id === id).length};
                        schedulePolling(750); return result;
                    }""",
                        active_id,
                    )
                    assert (
                        stable["same_card"]
                        and stable["same_focused_control"]
                        and stable["selection_retained"]
                        and stable["disclosure_open"]
                    ), stable
                    assert (
                        stable["duplicate_status_updates"] == 0
                        and stable["scroll_change"] <= 1
                        and stable["active_job"] == active_id
                        and stable["active_count"] == 1
                    ), stable
                    assert submitted_actions.count("scan") == scans_before + 1
                    assert not page.evaluate(
                        "Array.from(submissionReceipts.values()).some(row => row.uncertain)"
                    )
                    with Store(app.workspace) as store:
                        store.db.executemany(
                            "DELETE FROM jobs WHERE id=?", [(ident,) for ident in history_ids]
                        )
                        store.commit()
                    live_jobs_workflow = {
                        "status": "PASS",
                        "synthetic_history_rows": len(history_ids),
                        "actual_active_job": active_id,
                        "poll_cycles": 100,
                        **stable,
                    }
                    passed(
                        "100 real status polls retain focused controls, text selection, open evidence and scroll while an older active job remains beyond 150 synthetic history rows"
                    )
                    page.locator("#pause-task").click()
                    paused = next(
                        record for record in app.call("jobs") if record["action"] == "scan"
                    )
                    gui_usability.navigate(page, "Jobs")
                    job_card = page.locator(".job-card").filter(has_text=paused["id"])
                    expect(job_card).to_contain_text("PAUSED", timeout=15000)
                    assert app.call("job", {"job_id": paused["id"]})["state"] == "PAUSED"
                    check_job_context(job_card, "paused", ("Cancel", "Review recovery…"))
                    live_jobs_workflow["accessible_job_controls"] = True
                    # A retry must drain the same autosave writer as new work.
                    # Hold a real preferences operation so this is deterministic
                    # across engines rather than a timer-dependent contention.
                    app.hold_preferences.set()
                    # Exercise the actual selection writer. A theme click no longer writes.
                    page.evaluate("() => { prefs(); }")
                    assert app.preferences_started.wait(10), "Retry preferences write did not start"
                    job_card.get_by_role("button", name="Review recovery…", exact=True).click()
                    expect(page.locator("#dialog-title")).to_have_text("Review job recovery")
                    expect(page.locator("#dialog-body")).to_contain_text(paused["id"])
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Retry uses the original settings"
                    )
                    expect(page.locator("#dialog .task-context-label")).to_be_hidden()
                    page.get_by_role("button", name="Retry this job", exact=True).click()
                    page.wait_for_timeout(100)
                    assert submitted_controls.count("resume") == 0, (
                        "Retry was submitted while preferences held the writer lock"
                    )
                    assert app.call("job", {"job_id": paused["id"]})["attempt_count"] == 1
                    app.release_preferences.set()
                    expect(job_card).to_contain_text("COMPLETE", timeout=15000)
                    job_card.get_by_role("button", name="Details and events", exact=True).click()
                    expect(page.locator("#job-attempts")).to_contain_text("PAUSED")
                    expect(page.locator("#job-attempts")).to_contain_text("COMPLETE")
                    expect(page.locator("#job-events")).to_contain_text("Event evidence")
                    finished = app.call("job", {"job_id": paused["id"]})
                    assert finished["attempt_count"] == 2
                    assert finished["arguments"]["hash_files"] is True
                    assert finished["arguments"]["cache_fingerprints"] is True
                    assert finished["arguments"]["cache_extensions"] is True
                    screenshot(
                        "tutorial-02-jobs.png",
                        "Pause and review a durable job",
                        "The actual worker is paused, reviewed and retried. Attempts and events remain attached to the same job.",
                    )
                    durable_jobs_workflow = {
                        "status": "PASS",
                        "job_id": paused["id"],
                        "pause_acknowledged": True,
                        "reviewed_retry": True,
                        "retry_drained_preferences": True,
                        "attempts": 2,
                        "same_frozen_arguments": True,
                    }
                    request_recovery_workflow = {
                        "status": "RUNNING",
                        "lost_acknowledgement_after_durable_acceptance": True,
                        "submission_count": 1,
                        "same_job_id": active_id == paused["id"],
                    }
                    assert request_recovery_workflow["same_job_id"]
                    for mode in ("headers", "body"):
                        delivery_faults.arm(mode)
                        page.evaluate("schedulePolling(0)")
                        assert delivery_faults.started.wait(5), (
                            "Status delivery fault did not start: " + mode
                        )
                        expect(page.locator("#connection-state")).to_have_text(
                            "Status stale · reconnecting", timeout=8000
                        )
                        delivery_faults.release.set()
                        page.evaluate("schedulePolling(0)")
                        expect(page.locator("#connection-state")).to_have_text(
                            "Service running", timeout=10000
                        )
                        request_recovery_workflow[mode + "_deadline_and_reconnect"] = True
                    request_recovery_workflow["status"] = "PASS"
                    passed(
                        "Dropped accepted POST acknowledgement resolves through read-only lookup; stalled HTTP headers and JSON bodies expire and reconnect without replay"
                    )
                    passed(
                        "Actual worker pause through durable control, explicit recovery review and verified second attempt"
                    )
                    page.get_by_role(
                        "button", name="Prepare redacted support report…", exact=True
                    ).click()
                    expect(
                        page.get_by_label(
                            "Include recorded filesystem paths and filenames in this report",
                            exact=True,
                        )
                    ).not_to_be_checked()
                    page.get_by_role("button", name="Preview diagnostic report", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "1 recorded job · filesystem paths omitted"
                    )
                    screenshot(
                        "tutorial-25-diagnostics-preview.png",
                        "Preview a redacted support report",
                        "One selected job is summarized through the shared diagnostic service. Paths remain unchecked, and the report describes its bounds and omitted private evidence.",
                    )
                    diagnostic_file = base / "support-report.json"
                    page.get_by_label("New diagnostic JSON file", exact=True).fill(
                        str(diagnostic_file)
                    )
                    page.get_by_role("button", name="Export diagnostic report", exact=True).click()
                    page.get_by_role("button", name="Confirm diagnostic export", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Diagnostic report exported", timeout=15000
                    )
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Prepare support diagnostics"
                    )
                    expect(page.get_by_label("New diagnostic JSON file", exact=True)).to_have_value(
                        str(diagnostic_file)
                    )
                    diagnostic_bytes = diagnostic_file.read_bytes()
                    diagnostic_record = json.loads(diagnostic_bytes)
                    assert diagnostic_record["privacy"]["paths_included"] is False
                    assert [row["id"] for row in diagnostic_record["jobs"]] == [active_id]
                    assert (
                        str(base).encode() not in diagnostic_bytes
                        and server.session_token.encode() not in diagnostic_bytes
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        hashlib.sha256(diagnostic_bytes).hexdigest()
                    )
                    screenshot(
                        "tutorial-26-diagnostics-export.png",
                        "Keep the diagnostic export receipt",
                        "The new JSON file is read back before no-replace publication. The receipt records its exact byte count and SHA-256 without including private job intent in the report.",
                    )
                    diagnostics_workflow = {
                        "status": "PASS",
                        "selected_job_id": active_id,
                        "default_paths_omitted": True,
                        "private_intent_excluded": True,
                        "shared_backend_export": True,
                        "sha256": hashlib.sha256(diagnostic_bytes).hexdigest(),
                    }
                    page.keyboard.press("Escape")
                    passed(
                        "Real diagnostic preview and exported JSON retain selected job scope, redact paths/tokens and match the published digest"
                    )
                    gui_usability.navigate(page, "1 Source")
                    gui_usability.navigate(page, "Refresh")
                    page.locator("#scan-list > button").filter(has_text=str(source)).click()
                    expect(page.locator("#scan-summary")).to_contain_text("included files")
                    passed("Retried filesystem scan via GUI calls the actual acquisition code")
                    first_scan = next(
                        scan["id"] for scan in app.call("scans") if Path(scan["root"]) == source
                    )
                    original_scan = next(
                        record for record in app.call("scans") if record["id"] == first_scan
                    )
                    page.locator("#rescan-source").click()
                    expect(page.get_by_label("Source directory", exact=True)).to_be_disabled()
                    page.get_by_label("Read every file now and record SHA-256 (slower)").check()
                    page.get_by_role("button", name="Scan", exact=True).click()
                    page.get_by_role("button", name="Confirm scan", exact=True).click()
                    expect(page.locator("#scan-list > button")).to_have_count(2, timeout=15000)
                    expect(page.locator("#notice")).to_contain_text("Scan complete", timeout=15000)
                    rescanned = next(
                        record for record in app.call("scans") if record["id"] != first_scan
                    )
                    assert rescanned["source_id"] == original_scan["source_id"]
                    assert (
                        next(record for record in app.call("scans") if record["id"] == first_scan)
                        == original_scan
                    )
                    first_scan = rescanned["id"]
                    passed("Rescan keeps one SourceID and an unchanged prior observation")
                    page.locator("#compare-source").click()
                    expect(page.get_by_label("Baseline observation", exact=True)).to_have_value(
                        original_scan["id"]
                    )
                    page.get_by_role("button", name="Compare", exact=True).click()
                    expect(page.locator("#scan-comparison")).to_contain_text(
                        "0 added", timeout=15000
                    )
                    expect(page.locator("#scan-comparison")).to_contain_text(
                        "Equal size/mtime does not prove equal contents"
                    )
                    source_observation_workflow = {
                        "status": "PASS",
                        "source_id": original_scan["source_id"],
                        "baseline_observation": original_scan["id"],
                        "new_observation": rescanned["id"],
                        "same_source_id": True,
                        "immutable_baseline": True,
                        "diff_rendered": True,
                        "content_evidence_limit_visible": True,
                    }
                    passed(
                        "GUI observation diff uses immutable records and exposes content-evidence limits"
                    )
                    page.get_by_role("button", name="Scan a source…", exact=True).click()
                    page.get_by_label("Source directory", exact=True).fill(str(second_source))
                    page.get_by_label("Label (optional)", exact=True).fill("Second source disk")
                    page.get_by_text("Advanced source and acquisition options", exact=True).click()
                    page.get_by_label("Acquisition", exact=True).select_option("filesystem")
                    page.get_by_label("Read every file now and record SHA-256 (slower)").check()
                    page.get_by_role("button", name="Scan", exact=True).click()
                    page.get_by_role("button", name="Confirm scan", exact=True).click()
                    expect(page.locator("#scan-list > button")).to_have_count(3, timeout=15000)
                    expect(page.locator("#notice")).to_contain_text("Scan complete", timeout=15000)
                    expect(page.locator("#scan-list")).to_contain_text(str(second_source))
                    second_scan = next(
                        scan["id"]
                        for scan in app.call("scans")
                        if Path(scan["root"]) == second_source
                    )
                    screenshot(
                        "tutorial-03-sources.png",
                        "Scan and review each source",
                        "Each source has its own stable registration and immutable observation. Review scan issues and use Rescan for a later observation.",
                    )
                    gui_usability.choose_theme(page, "light")
                    page.get_by_role("button", name="Create plan…", exact=True).click()
                    for checkbox in page.locator("#dialog-body .object-checks input").all():
                        text = checkbox.locator("..").inner_text()
                        checkbox.set_checked(first_scan in text or second_scan in text)
                    expect(page.get_by_label("Archive sizes", exact=True)).to_have_count(0)
                    open_disclosure("#dialog-body .group-options")
                    expect(page.get_by_label("Flexibility · %", exact=True)).to_have_value("10")
                    expect(page.get_by_label("Target · GB", exact=True)).to_have_value("")
                    expect(page.get_by_label("Maximum · GB", exact=True)).to_have_value("")
                    page.get_by_label("Minimum goal · GB", exact=True).fill("0")
                    page.get_by_label("Target · GB", exact=True).fill("0.001")
                    page.get_by_label("Maximum · GB", exact=True).fill("0.005")
                    # Exercise the actual browser range control and its keyboard boundaries.
                    expect(page.get_by_label("Encoding", exact=True)).to_have_value("zstd")
                    slider = page.get_by_role("slider", name="Compression level", exact=True)
                    expect(slider).to_have_value("3")
                    slider.press("End")
                    expect(slider).to_have_value("22")
                    expect(page.locator("#dialog-body")).to_contain_text("extra memory")
                    slider.press("Home")
                    expect(slider).to_have_value("0")
                    page.get_by_label("Encoding", exact=True).select_option(
                        "zip-store" if mixed else "none"
                    )
                    page.get_by_text("Advanced grouping and compression", exact=True).click()
                    expect(page.get_by_label("TAR file headers", exact=True)).to_have_value("pax")
                    page.get_by_label("Automatic text share · %", exact=True).fill("0")
                    page.get_by_label("Automatic text minimum · GB", exact=True).fill("0")
                    page.get_by_role("button", name="Create plan", exact=True).click()
                    # Hold the writer at the boundary under test. Slower engines
                    # may spend the entire fixture deadline editing the form.
                    expect(
                        page.get_by_role("button", name="Confirm plan", exact=True)
                    ).to_be_visible()
                    # Reproduce the observed preference/task lock overlap without
                    # mocking either API response or weakening the backend lock.
                    app.preference_delay_seconds = None
                    app.preferences_started.clear()
                    app.release_preferences.clear()
                    app.hold_preferences.set()
                    page.evaluate("() => { prefs(); }")
                    assert app.preferences_started.wait(10), "Settings write did not start"
                    preference_ordering = {"status": "RUNNING", "held_writer_lock": True}
                    page.get_by_role("button", name="Confirm plan", exact=True).click()
                    expect(page.locator("#dialog")).not_to_be_visible()
                    # Give the browser/server request observers time to receive
                    # an incorrect eager submission while the lock stays held.
                    page.wait_for_timeout(100)
                    queued_before = sum(t["action"] == "plan" for t in server.tasks.list())
                    preference_ordering["queued_before_release"] = queued_before
                    preference_ordering["submitted_before_release"] = submitted_actions.count(
                        "plan"
                    )
                    assert app.preference_delay_seconds is None, (
                        "Fixture lost its held preference writer"
                    )
                    assert queued_before == 0, "Plan entered the worker before settings finished"
                    assert submitted_actions.count("plan") == 0, (
                        "Plan was submitted before settings finished"
                    )
                    app.release_preferences.set()
                    page.wait_for_selector("#package-rows tr[data-select]")
                    passed("Directory-first plan created and package table populated")
                    plan_tasks = [t for t in server.tasks.list() if t["action"] == "plan"]
                    assert len(plan_tasks) == 1 and plan_tasks[0]["state"] == "COMPLETE"
                    assert submitted_actions.count("plan") == 1
                    # Compact coordinator summaries deliberately omit private
                    # arguments. Read the one durable ID for the policy oracle.
                    plan_detail = app.call("job", {"job_id": plan_tasks[0]["id"]})
                    assert plan_detail["state"] == "COMPLETE"
                    assert plan_detail["arguments"]["policy"]["text_fraction"] == 0
                    assert plan_detail["arguments"]["policy"]["text_minimum"] == 0
                    assert app.call("settings")["values"]["defaults.plan.text_fraction"] != 0
                    settings_workflow["per_plan_overrides_preserve_defaults"] = True
                    preference_ordering.update(
                        status="PASS",
                        submitted_after_release=1,
                        plan_state="COMPLETE",
                        delay_seconds=round(app.preference_delay_seconds, 6),
                    )
                    passed(
                        "Preference saves finish before task submission without retrying user work"
                    )
                    forecast = page.locator("#plan-summary .forecast-panel")
                    forecast.locator("summary").click()
                    expect(forecast).to_contain_text("Projected archives", timeout=15000)
                    expect(forecast).to_contain_text("no drive savings assumed")
                    forecast.locator("summary").first.click()
                    page.locator("#plan-analysis summary").click()
                    page.locator("#review-plan").click()
                    expect(page.locator("#plan-report")).to_contain_text(
                        "Plan review", timeout=15000
                    )
                    expect(page.locator("#plan-report")).to_contain_text("Run current preflight")
                    page.locator("#export-review").click()
                    page.get_by_label("New plan review filename", exact=True).fill(
                        str(base / "review.html")
                    )
                    page.get_by_role("button", name="Export review", exact=True).click()
                    page.get_by_role(
                        "button", name="Confirm plan review export", exact=True
                    ).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Review exported:", timeout=15000
                    )
                    assert (base / "review.html").is_file()
                    report_html = (base / "review.html").read_text(encoding="utf-8")
                    assert "<script" not in report_html.lower()
                    page.locator("#duplicate-plan").click()
                    expect(page.locator("#plan-report")).to_contain_text(
                        "1 duplicate groups", timeout=15000
                    )
                    expect(page.locator("#plan-report")).to_contain_text("0 lack hashes")
                    page.locator("#estimate-plan").click()
                    expect(page.locator("#plan-report")).to_contain_text(
                        "Compression estimates", timeout=15000
                    )
                    expect(page.locator("#plan-report")).to_contain_text("never forecast savings")
                    passed(
                        "Queued plan review, offline HTML export, duplicate coverage and conservative estimates"
                    )
                    # Exercise partial sampling regardless of source order.
                    # A smaller group would trigger whole-package measurement.
                    sample_mib = 0.125
                    groups = app.call(
                        "packages",
                        {
                            "plan_id": page.locator("#plan-select").input_value(),
                            "kind": "data",
                            "snapshot_id": first_scan,
                        },
                    )["packages"]
                    group = next(
                        row
                        for row in groups
                        if row["file_count"] > 1 and row["logical_bytes"] > sample_mib * 2**20
                    )
                    page.locator(f'#package-rows tr[data-select="{group["id"]}"]').click()
                    page.wait_for_selector("#member-rows tr")
                    passed("Package inspector retrieves actual recorded file members")
                    page.screenshot(path=str(out / "plan-light.png"), full_page=True)
                    screenshot(
                        "tutorial-04-plan.png",
                        "Review the combined plan",
                        "Inspect package membership, grouping, codec and conservative capacity. Revisions preserve earlier decisions.",
                    )
                    gui_usability.choose_theme(page, "dark")
                    page.wait_for_timeout(500)
                    page.screenshot(path=str(out / "plan-dark.png"), full_page=True)
                    passed("One dark/light appearance setting; no theme framework")
                    if mixed:
                        original_id = page.locator("#plan-select").input_value()
                        page.locator("#sample-codec").click()
                        measurement = page.get_by_label("Measurement", exact=True)
                        expect(measurement).to_have_value("planned")
                        expect(measurement).to_be_hidden()
                        expect(page.locator("#sample-panel")).to_contain_text("No source read")
                        page.locator("#sample-panel summary").first.click()
                        measurement.select_option("sample")
                        read_limit = page.get_by_label("Maximum original read", exact=True)
                        read_limit.fill(str(sample_mib))
                        expect(page.locator("#sample-panel summary").first).to_contain_text(
                            f"up to {sample_mib} MiB"
                        )
                        expect(read_limit).to_be_focused()
                        page.get_by_label(
                            "Try another setting on the same bytes", exact=True
                        ).check()
                        sample_slider = page.locator("#sample-panel input[type=range]")
                        sample_slider.press("ArrowLeft")
                        sample_slider.press("ArrowLeft")
                        expect(sample_slider).to_have_value("4")
                        page.get_by_role("button", name="Review sample", exact=True).click()
                        expect(page.locator("#dialog-body")).to_contain_text("original files")
                        expect(page.locator("#dialog-body")).to_contain_text("gzip · 4")
                        page.locator("#dialog-submit").click()
                        result = page.locator("#sample-results")
                        expect(result).to_contain_text("Measured sample", timeout=30000)
                        expect(result).to_contain_text("trial")
                        expect(result).to_contain_text("Projected archive")
                        expect(result).to_contain_text("Sample coverage")
                        expect(result).to_contain_text("Suggested setting")
                        result.get_by_role(
                            "button", name="Review TAR + gzip · 4", exact=True
                        ).click()
                        expect(page.locator("#encoding-editor input[type=range]")).to_have_value(
                            "4"
                        )
                        expect(page.locator("#encoding-editor")).to_contain_text("from this sample")
                        editor_level = page.locator("#encoding-editor input[type=range]")
                        editor_level.press("ArrowRight")
                        expect(page.locator("#encoding-editor")).to_contain_text("not sampled")
                        editor_level.press("ArrowLeft")
                        expect(page.locator("#encoding-editor")).to_contain_text("from this sample")
                        expect(page.locator("#plan-select")).to_have_value(original_id)
                        passed(
                            "Approved one original sample and opened the measured trial without applying a revision"
                        )
                    page.get_by_role("button", name="Encoding…", exact=True).click()
                    expect(page.locator("#encoding-editor")).to_be_visible()
                    expect(page.locator("#dialog")).not_to_be_visible()
                    expect(page.locator("#member-rows")).to_be_visible()
                    edited_codec = (
                        "7z-lzma2" if a.mixed_seven else "zip-deflate" if mixed else "gzip"
                    )
                    page.locator("#encoding-editor select").select_option(edited_codec)
                    slider = page.locator("#encoding-editor input[type=range]")
                    expect(slider).to_have_value("6")
                    slider.press("End")
                    expect(slider).to_have_value("9")
                    page.get_by_role("button", name="Save revision", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(edited_codec + " level")
                    page.get_by_role("button", name="Confirm revision", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Saved a new plan revision", timeout=15000
                    )
                    page.wait_for_timeout(700)
                    passed("Codec edit saves a separate plan revision")
                    revision_id = page.locator("#plan-select").input_value()
                    page.locator("#bulk-codec").click()
                    expect(page.get_by_label("Apply to", exact=True)).to_have_value("all")
                    page.get_by_label("Encoding", exact=True).select_option("zstd")
                    page.get_by_role("button", name="Review revision", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "All unlocked payload packages"
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("recipes change")
                    page.locator("#dialog-close").click()
                    expect(page.locator("#plan-select")).to_have_value(revision_id)
                    passed("Keyboard compression endpoints, defaults and cancelled all-page review")
                    directory_group = next(
                        row["id"]
                        for row in app.call(
                            "packages",
                            {
                                "plan_id": revision_id,
                                "kind": "directories",
                                "snapshot_id": first_scan,
                            },
                        )["packages"]
                    )
                    page.locator("#edit-groups").click()
                    page.locator(f'#package-rows tr[data-select="{directory_group}"]').click()
                    page.get_by_role("checkbox", name="Select Projects", exact=True).check()
                    page.locator("#move-members").click()
                    expect(page.locator("#dialog-body")).to_contain_text("across all archives")
                    page.get_by_role("button", name="Choose exceptions…", exact=True).click()
                    page.get_by_role("button", name="Open Small App", exact=True).click()
                    kept = page.get_by_role(
                        "checkbox", name="Keep Projects/Small App/README.md in place", exact=True
                    )
                    kept.check()
                    page.get_by_role("button", name="Up one folder", exact=True).click()
                    expect(
                        page.get_by_role(
                            "checkbox", name="Keep Projects/Small App in place", exact=True
                        )
                    ).to_be_disabled()
                    page.get_by_role("button", name="Open Small App", exact=True).click()
                    expect(kept).to_be_checked()
                    page.get_by_role("button", name="Save revision", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text("1 selected file")
                    expect(page.locator("#dialog-body")).to_contain_text("1 file staying in place")
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Projects/Small App/README.md"
                    )
                    page.locator("#dialog-close").click()
                    expect(page.locator("#plan-select")).to_have_value(revision_id)
                    passed(
                        "Retained subtree choices survive navigation and appear in a cancellable move review"
                    )
                    page.locator("#move-members").click()
                    page.get_by_role("button", name="Save revision", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text("2 selected files")
                    expect(page.locator("#dialog-body")).to_contain_text("Projects")
                    page.locator("#dialog-close").click()
                    page.locator("#edit-groups").click()
                    expect(page.locator("#plan-select")).to_have_value(revision_id)
                    passed("Folder edit previews the full subtree without saving on cancel")
                    page.locator("#allocation summary").click()
                    expect(page.locator("#media-capacity")).to_have_value("")
                    page.locator("#media-capacity").fill("1")
                    page.get_by_role("button", name="Calculate fit", exact=True).click()
                    page.wait_for_selector("#allocation-results .fit-bar")
                    passed("Capacity allocation reconciled through the same planner boundary")
                    page.get_by_label("Filesystem adapter", exact=True).select_option("ltfs")
                    page.get_by_role("button", name="Calculate fit", exact=True).click()
                    expect(page.locator("#allocation-results")).to_contain_text(
                        "LTFS publication and object-ownership metadata budget", timeout=15000
                    )
                    page.get_by_label("Filesystem adapter", exact=True).select_option("disk")
                    page.get_by_role("button", name="Calculate fit", exact=True).click()
                    expect(page.locator("#allocation-results")).not_to_contain_text(
                        "LTFS publication and object-ownership metadata budget", timeout=15000
                    )
                    passed(
                        "Allocation adapter selection charges LTFS publication overhead separately from native capacity"
                    )
                    page.locator("#media-entry").select_option("mixed")
                    medium_rows = page.locator(".mixed-medium")
                    medium_rows.first.get_by_label("Medium label", exact=True).fill(
                        "Disk allocation"
                    )
                    medium_rows.first.get_by_label("Medium capacity · GB", exact=True).fill("1")
                    page.locator("#add-mixed-medium").click()
                    medium_rows.last.get_by_label("Medium label", exact=True).fill(
                        "LTFS allocation"
                    )
                    medium_rows.last.get_by_label("Medium adapter", exact=True).select_option(
                        "ltfs"
                    )
                    medium_rows.last.get_by_label("Medium capacity · GB", exact=True).fill("2")
                    page.get_by_role("button", name="Calculate fit", exact=True).click()
                    expect(page.locator("#allocation-results")).to_contain_text(
                        "LTFS allocation", timeout=15000
                    )
                    mixed_media_workflow = {
                        "status": "PASS",
                        "capacities": [1000000000, 2000000000],
                        "adapters": ["disk", "ltfs"],
                        "physical_media_qualified": False,
                    }
                    screenshot(
                        "tutorial-07-mixed-media.png",
                        "Plan different media",
                        "Each explicit row records its own adapter, native capacity, occupancy, reserve and file-size limit. Final copy review checks actual mounted identities.",
                    )
                    passed(
                        "Mixed-media rows pass distinct adapter and capacity choices to the shared allocator"
                    )
                    page.locator("#media-entry").select_option("uniform")
                    page.locator("#open-build").click()
                    page.locator("#build-plan").click()
                    open_disclosure("#dialog-body .build-extras")
                    page.get_by_label("Staging output directory", exact=True).fill(str(staging))
                    page.get_by_label("Preservation profile", exact=True).select_option(
                        "posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1"
                    )
                    page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True).fill(
                        str(a.parity_percent)
                    )
                    second_offline = base / "Second Disk offline"
                    second_source.rename(second_offline)
                    page.get_by_label("Build scope", exact=True).select_option("sources")
                    first_choice = page.get_by_label("Build source " + first_scan, exact=True)
                    expect(first_choice).not_to_be_checked()
                    expect(
                        page.get_by_label("Build source " + second_scan, exact=True)
                    ).not_to_be_checked()
                    first_choice.check()
                    page.get_by_role("button", name="Inspect storage", exact=True).click()
                    expect(page.locator("#dialog-body .storage-observation")).to_contain_text(
                        "nearest existing ancestor", timeout=15000
                    )
                    passed("New staging path inspection distinguishes its existing ancestor")
                    page.get_by_role("button", name="Review build", exact=True).click()
                    open_review_evidence()
                    expect(
                        page.get_by_role(
                            "heading", name="Staging · retained archive set", exact=True
                        )
                    ).to_be_visible(timeout=15000)
                    expect(
                        page.get_by_role(
                            "heading", name="Final destination · separate copy", exact=True
                        )
                    ).to_be_visible()
                    screenshot(
                        "tutorial-08-build-review.png",
                        "Approve a direct build",
                        "Review the source selection, staging path and retained-space budget. This first build deliberately selects one source while the other is offline.",
                    )
                    page.get_by_role("button", name="Confirm build", exact=True).click()
                    expect(page.locator("#notice")).to_have_text(
                        re.compile(r"^build: PARTIAL_PLAN"), timeout=30000
                    )
                    expect(page.locator("#notice")).not_to_have_class(
                        re.compile(r"(^|\s)error(\s|$)")
                    )
                    partial_index = json.loads((staging / "ARCHIVE.json").read_text())
                    first_packages = {ref["package_id"] for ref in partial_index["packages"]}
                    assert first_packages
                    passed("Explicit first-source build succeeds while the other source is offline")
                    second_offline.rename(second_source)
                    first_offline = base / "Source offline"
                    source.rename(first_offline)
                    partial_build = next(
                        build for build in app.call("builds") if build["path"] == str(staging)
                    )
                    original_staging = staging
                    committed_objects = {
                        item.relative_to(staging).as_posix(): hashlib.sha256(
                            item.read_bytes()
                        ).hexdigest()
                        for item in staging.rglob("*")
                        if item.is_file() and item.name != "BUILD.json"
                    }
                    original_marker = (staging / "BUILD.json").read_bytes()
                    staging = base / "Reconnected staging" / "archive-set"
                    staging.parent.mkdir()
                    original_staging.rename(staging)
                    click_build_action("Continue build…")
                    expect(page.locator("#notice")).to_have_class(
                        re.compile(r"(^|\s)error(\s|$)"), timeout=15000
                    )
                    expect(page.locator("#dialog")).not_to_be_visible()
                    builds_before_reconnect = submitted_actions.count("build")
                    click_build_action("Reconnect staging…")
                    expect(
                        page.get_by_label("Current staging archive-set directory", exact=True)
                    ).to_have_value(str(original_staging))
                    page.get_by_label("Current staging archive-set directory", exact=True).fill(
                        str(staging)
                    )
                    page.get_by_role("button", name="Review reconnection", exact=True).click()
                    # Check the initial review focus before opening evidence.
                    # Clicking its lower summary intentionally scrolls the
                    # dialog and moves focus to that native disclosure.
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review staging reconnection"
                    )
                    expect(page.locator("#dialog-title")).to_be_in_viewport()
                    expect(page.locator("#dialog-close")).to_be_focused()
                    open_review_evidence()
                    expect(
                        page.get_by_role(
                            "heading", name="Staging directory to reconnect", exact=True
                        )
                    ).to_be_visible(timeout=15000)
                    expect(page.locator("#dialog-body")).to_contain_text(str(original_staging))
                    expect(page.locator("#dialog-body")).to_contain_text(str(staging))
                    assert submitted_actions.count("rebind_build") == 0
                    assert (staging / "BUILD.json").read_bytes() == original_marker
                    assert next(
                        build for build in app.call("builds") if build["id"] == partial_build["id"]
                    )["path"] == str(original_staging)
                    screenshot(
                        "staging-reconnect-review.png",
                        "Reconnect moved staging",
                        "The review identifies both staging paths. Confirmation fully verifies the retained set before updating its binding.",
                    )
                    page.get_by_role(
                        "button", name="Confirm staging reconnection", exact=True
                    ).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Staging reconnected", timeout=30000
                    )
                    rebound_build = next(
                        build for build in app.call("builds") if build["id"] == partial_build["id"]
                    )
                    reconnect_operation = next(
                        entry
                        for entry in app.call("history")
                        if entry["kind"] == "rebind_build" and entry["state"] == "COMPLETE"
                    )
                    reconnect_result = reconnect_operation["result"]
                    assert rebound_build["path"] == str(staging)
                    assert rebound_build["plan_id"] == partial_build["plan_id"]
                    assert reconnect_operation["arguments"]["path"] == str(staging)
                    assert reconnect_operation["arguments"]["build_id"] == partial_build["id"]
                    assert reconnect_result["state"] == "STAGING_REBOUND"
                    assert reconnect_result["packages_verified"] == len(first_packages)
                    assert submitted_actions.count("build") == builds_before_reconnect
                    assert all(
                        hashlib.sha256((staging / name).read_bytes()).hexdigest() == digest
                        for name, digest in committed_objects.items()
                    )
                    assert not source.exists() and not original_staging.exists()
                    staging_reconnect = {
                        "status": "PASS",
                        "build_id": partial_build["id"],
                        "plan_id": partial_build["plan_id"],
                        "old_path": str(original_staging),
                        "path": str(staging),
                        "source_offline": True,
                        "ordinary_continue_refused": True,
                        "review_read_only": True,
                        "review_started_at_top": True,
                        "explicit_confirmation": True,
                        "build_not_started": True,
                        "state": reconnect_result["state"],
                        "packages_verified": reconnect_result["packages_verified"],
                        "encoded_bytes_verified": reconnect_result["encoded_bytes_verified"],
                        "catalogue_sha256": reconnect_result["catalogue_sha256"],
                        "catalogue_unchanged": reconnect_result["catalogue_sha256"]
                        == committed_objects["ARCHIVE.json"],
                        "committed_objects_unchanged": True,
                        "committed_object_count": len(committed_objects),
                    }
                    assert staging_reconnect["catalogue_unchanged"]
                    passed(
                        "Explicit staging reconnect verifies a relocated partial set before continuation"
                    )
                    click_build_action("Continue build…")
                    expect(page.get_by_label("Staging output directory", exact=True)).to_have_value(
                        str(staging), timeout=15000
                    )
                    expect(page.get_by_label("Preservation profile", exact=True)).to_have_value(
                        "posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1"
                    )
                    expect(
                        page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True)
                    ).to_have_value(str(a.parity_percent))
                    page.get_by_label("Build scope", exact=True).select_option("sources")
                    page.get_by_label("Build source " + second_scan, exact=True).check()
                    page.get_by_role("button", name="Review build", exact=True).click()
                    open_review_evidence()
                    page.get_by_role("button", name="Confirm build", exact=True).click()
                    expect(page.locator("#notice")).to_have_text(
                        re.compile(r"^build: COMPLETE"), timeout=30000
                    )
                    screenshot(
                        "tutorial-05-archive.png",
                        "Continue one retained staging set",
                        "The second source completes the same archive set while the first source is offline. Previously chosen preservation and parity options remain explicit.",
                    )
                    first_offline.rename(source)
                    complete_index = json.loads((staging / "ARCHIVE.json").read_text())
                    complete_packages = {ref["package_id"] for ref in complete_index["packages"]}
                    assert first_packages < complete_packages
                    assert complete_index["build_id"] == partial_build["id"]
                    multi_source_staging = {
                        "status": "PASS",
                        "sources": 2,
                        "other_source_offline_each_build": True,
                        "first_state": "PARTIAL_PLAN",
                        "final_state": "COMPLETE",
                        "initial_packages": sorted(first_packages),
                        "final_packages": sorted(complete_packages),
                        "same_archive_set": True,
                        "same_staging_directory": False,
                        "staging_relocated_after_first_build": True,
                        "build_id": partial_build["id"],
                        "initial_staging_path": str(original_staging),
                        "final_staging_path": str(staging),
                        "preservation_retained": True,
                        "parity_percent_retained": a.parity_percent,
                    }
                    passed(
                        "Continue build retains metadata options and completes one staging set from another disk"
                    )
                    built_index = json.loads((staging / "ARCHIVE.json").read_text())
                    built_receipts = [
                        json.loads((staging / ref["receipt"]).read_text())
                        for ref in built_index["packages"]
                    ]
                    assert all(
                        receipt["preservation"]
                        == ("posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1")
                        for receipt in built_receipts
                    )
                    if mixed:
                        assert {receipt["codec"] for receipt in built_receipts} == {
                            "none",
                            "zip-store",
                            edited_codec,
                        }
                        passed(
                            f"Desktop saved and verified PAX metadata, ZIP Store and {edited_codec} in one generation"
                        )
                    else:
                        passed(
                            "Build preflight, explicit confirmation and real TAR/gzip verification"
                        )
                    if a.parity_percent:
                        assert all(receipt.get("sidecars") for receipt in built_receipts)
                        passed(
                            "GUI selected PAR2 creation and sealed the actual generated sidecars"
                        )
                    gui_usability.navigate(page, "3 Stage")
                    page.wait_for_selector("#build-rows button")
                    click_build_action("Compare current source…")
                    page.get_by_role("button", name="Review additional reads", exact=True).click()
                    confirm = page.get_by_role(
                        "button", name="Confirm source comparison", exact=True
                    )
                    expect(confirm).to_be_visible(timeout=30000)
                    expect(page.locator("#dialog-body")).to_contain_text("Original bytes")
                    assert "compare_source" not in submitted_actions
                    confirm.click()
                    expect(page.locator("#archive-verification-result")).to_contain_text(
                        "Selected file contents match", timeout=30000
                    )
                    comparison = next(
                        row for row in app.call("history") if row["kind"] == "compare_source"
                    )
                    assert comparison["result"]["state"] == "SOURCE_MATCH"
                    assert (
                        comparison["result"]["source_bytes_read"]
                        == comparison["result"]["estimated_source_bytes"]
                    )
                    passed(
                        "Only a confirmed original comparison reads selected files against the staged manifests"
                    )
                    click_build_action("Calibrate…")
                    page.get_by_role("button", name="Verify and calibrate", exact=True).click()
                    expect(page.locator("#calibration-result")).to_contain_text(
                        "Compression evidence recorded", timeout=30000
                    )
                    expect(page.locator("#calibration-result")).to_contain_text("already recorded")
                    passed(
                        "Explicit GUI calibration decodes the existing build and reports reused measurements"
                    )
                    open_storage_panel("destination-section")
                    page.get_by_role("button", name="Register destination…", exact=True).click()
                    page.get_by_label("Destination directory", exact=True).fill(str(base / "disk"))
                    page.get_by_label("Cartridge barcode or disk ID (optional)", exact=True).fill(
                        "GUI-DISK-001"
                    )
                    page.get_by_role("button", name="Inspect storage", exact=True).click()
                    expect(page.locator("#dialog-body .storage-observation")).to_contain_text(
                        str(base / "disk"), timeout=15000
                    )
                    page.get_by_role("button", name="Review registration", exact=True).click()
                    open_review_evidence()
                    page.get_by_role(
                        "button", name="Confirm destination registration", exact=True
                    ).click()
                    expect(page.locator("#destination-list")).to_contain_text(
                        "Backup disk", timeout=15000
                    )
                    gui_usability.navigate(page, "2 Plan")
                    page.get_by_label("Report preservation profile", exact=True).select_option(
                        "posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1"
                    )
                    advertised_profiles = app.call("doctor")["capabilities"][
                        "preservation_profiles"
                    ]
                    displayed_profiles = page.locator("#report-preservation option").evaluate_all(
                        "items => items.map(item => item.value)"
                    )
                    assert displayed_profiles == advertised_profiles
                    assert {"apple-forks-v1", "windows-ads-v1"} <= set(displayed_profiles)
                    page.get_by_label("Built archive-set directory (optional)", exact=True).fill(
                        str(staging)
                    )
                    page.get_by_role("button", name="Calculate fit", exact=True).click()
                    page.get_by_role("button", name="Copy this medium…", exact=True).click()
                    expect(
                        page.locator("#dialog-body").get_by_label(
                            "Archive-set directory", exact=True
                        )
                    ).to_be_disabled()
                    expect(
                        page.get_by_label("Frozen package selection", exact=True)
                    ).to_be_disabled()
                    expected_copy_ids = sorted(complete_packages)
                    expect(page.locator("#dialog-body")).to_contain_text("Frozen package selection")
                    expect(page.locator("#dialog-body")).to_contain_text("Selection SHA-256:")
                    page.get_by_role("button", name="Review copy", exact=True).click()
                    open_review_evidence()
                    expect(
                        page.get_by_role(
                            "heading", name="Final destination · this replica", exact=True
                        )
                    ).to_be_visible(timeout=15000)
                    screenshot(
                        "tutorial-09-copy-review.png",
                        "Approve the measured copy selection",
                        "The copy review retains every selected package from allocation and binds the current destination identity and capacity.",
                    )
                    page.get_by_role("button", name="Confirm copy", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "copy: COPY_READBACK", timeout=30000
                    )
                    copy_operation = next(
                        entry
                        for entry in app.call("history")
                        if entry["kind"] == "copy" and entry["state"] == "COMPLETE"
                    )
                    copy_arguments = copy_operation["arguments"]
                    assert "packages" not in copy_arguments
                    copy_selection = copy_arguments["selection"]
                    assert copy_selection["package_count"] == len(expected_copy_ids)
                    assert copy_selection == app.call(
                        "package_selection",
                        {
                            "plan_id": complete_index["plan_id"],
                            "criteria": copy_selection["criteria"],
                        },
                    )
                    with Store(app.workspace) as stored_scope:
                        actual_copy_ids = [
                            item[0]
                            for item in stored_scope.db.execute(
                                "SELECT package_id FROM frozen_selection_members WHERE selection_id=? ORDER BY package_id",
                                (copy_selection["criteria"]["selection_id"],),
                            )
                        ]
                    assert actual_copy_ids == expected_copy_ids
                    assert copy_arguments["expected_plan_id"] == complete_index["plan_id"]
                    media_copy_handoff = {
                        "status": "PASS",
                        "measured_selection": True,
                        "stored_selection": True,
                        "compact_request": True,
                        "selection_count": copy_selection["package_count"],
                        "selection_digest": copy_selection["selection_digest"],
                        "package_ids": expected_copy_ids,
                        "expected_plan_id": copy_arguments["expected_plan_id"],
                        "preserved_source_path": copy_arguments["bundle"] == str(staging),
                        "copy_state": copy_operation["result"]["state"],
                    }
                    passed(
                        "Measured media selection reaches copy with every package and its original plan binding"
                    )
                    passed("Destination registration, identity review, copy and decoded readback")
                    replicas = list((base / "disk" / "AP20-archives").glob("replica-*"))
                    assert len(replicas) == 1
                    # This is an incompatible-registration fixture, not an
                    # LTFS mount. The actual GUI must expose the explicit steps
                    # and the native observation must refuse before any sync.
                    medium_root = base / "disk"

                    def medium_hashes():
                        return {
                            item.relative_to(medium_root).as_posix(): hashlib.sha256(
                                item.read_bytes()
                            ).hexdigest()
                            for item in medium_root.rglob("*")
                            if item.is_file()
                        }

                    lifecycle_before = medium_hashes()
                    with Store(app.workspace) as fixture_store:
                        fixture_store.db.execute(
                            "UPDATE destinations SET kind='ltfs' WHERE id=?",
                            (copy_arguments["destination"],),
                        )
                        fixture_store.commit()
                    try:
                        gui_usability.navigate(page, "Refresh")
                        page.get_by_role("button", name="LTFS lifecycle…", exact=True).click()
                        expect(page.locator("#dialog-body")).to_contain_text(
                            "Unmount using the installed LTFS or vendor procedure"
                        )
                        expect(
                            page.get_by_role("button", name="Record detached mount", exact=True)
                        ).to_be_visible()
                        expect(
                            page.get_by_role("button", name="Verify after remount…", exact=True)
                        ).to_be_visible()
                        screenshot(
                            "tutorial-28-ltfs-lifecycle.png",
                            "Review the LTFS copy lifecycle",
                            "The running interface exposes finalization, vendor unmount, observed detachment and separate remount readback. This ordinary-disk registration fixture is refused by native LTFS observation before any index sync; successful FUSE and physical-tape qualification remain separate.",
                        )
                        before_syncs = submitted_actions.count("replica_finalize")
                        page.get_by_role(
                            "button", name="Review index finalization…", exact=True
                        ).click()
                        expect(page.locator("#notice")).to_contain_text(
                            "LTFS_OBSERVATION", timeout=30000
                        )
                        expect(page.locator("#dialog-error")).to_contain_text("LTFS_OBSERVATION")
                        expect(page.locator("#dialog-title")).to_have_text("LTFS copy lifecycle")
                        expect(
                            page.get_by_label("Current LTFS replica directory", exact=True)
                        ).to_have_value(str(replicas[0]))
                        assert submitted_actions.count("replica_finalize") == before_syncs
                        assert medium_hashes() == lifecycle_before
                        expect(page.locator("#dialog-submit")).to_be_hidden()
                        page.locator("#dialog-cancel").click()
                        expect(page.locator("#dialog")).to_be_hidden()
                        ltfs_lifecycle_workflow = {
                            "status": "PASS",
                            "explicit_steps_visible": True,
                            "native_observation_refused_incompatible_registration": True,
                            "finalization_not_submitted": True,
                            "archive_and_marker_unchanged": True,
                            "native_ltfs_success_qualified": False,
                            "physical_tape_qualified": False,
                        }
                        passed(
                            "LTFS lifecycle controls expose explicit steps and native observation refuses an incompatible disk registration before index sync"
                        )
                    finally:
                        with Store(app.workspace) as fixture_store:
                            fixture_store.db.execute(
                                "UPDATE destinations SET kind='disk' WHERE id=?",
                                (copy_arguments["destination"],),
                            )
                            fixture_store.commit()
                        gui_usability.navigate(page, "Refresh")
                        expect(
                            page.get_by_role("button", name="LTFS lifecycle…", exact=True)
                        ).to_have_count(0)
                    page.get_by_role("button", name="Verify copy…", exact=True).first.click()
                    page.get_by_label("Verification context", exact=True).select_option(
                        "after_remount"
                    )
                    page.get_by_label("Verification note (optional)", exact=True).fill(
                        "Synthetic GUI context declaration; no physical remount performed"
                    )
                    page.get_by_role("button", name="Review verification", exact=True).click()
                    open_review_evidence()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "GUI-DISK-001", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("operator declarations")
                    page.get_by_role(
                        "button", name="Confirm replica verification", exact=True
                    ).click()
                    expect(page.locator("#replica-history-panel")).to_contain_text(
                        "Replica verification history", timeout=30000
                    )
                    expect(page.locator("#replica-history-panel")).to_contain_text(
                        "Synthetic GUI context declaration", timeout=15000
                    )
                    expect(page.locator("#dialog")).not_to_be_visible()
                    screenshot(
                        "tutorial-10-copy-readback.png",
                        "Inspect a separate readback event",
                        "Verification history records the original copy and a separate decoded readback. Remount notes remain operator declarations in this software fixture.",
                    )
                    page.get_by_role(
                        "button", name="Close replica verification history", exact=True
                    ).click()
                    expect(page.locator("#replica-history-panel")).to_be_hidden()
                    passed(
                        "Reviewed replica readback records declared context and a separate paginated history event"
                    )
                    open_storage_panel("destination-section")
                    page.get_by_role("button", name="Query device health…", exact=True).click()
                    page.get_by_label("Device path", exact=True).fill(
                        str(base / "nonexistent-device")
                    )
                    page.get_by_role("button", name="Read device health", exact=True).click()
                    expect(page.locator("#health-result")).to_contain_text(
                        "Device observation", timeout=30000
                    )
                    expect(page.locator("#health-result")).to_contain_text(
                        "No overall device health verdict"
                    )
                    passed(
                        "Explicit nonexistent-device health query reports absence/error without inventing a health pass"
                    )
                    gui_usability.navigate(page, "5 Recover")
                    page.get_by_label("Archive-set directory", exact=True).fill(str(replicas[0]))
                    page.get_by_text("Find paths and choose packages", exact=True).click()
                    page.get_by_label("Path or filename", exact=True).fill("loose.txt")
                    page.get_by_label("Member kind", exact=True).select_option("file")
                    page.get_by_label("Minimum bytes (optional)", exact=True).fill("1")
                    page.get_by_label("Maximum bytes (optional)", exact=True).fill("100")
                    page.locator("#find-recovery").click()
                    expect(page.locator("#recovery-search-summary")).to_contain_text(
                        "1 matching entries", timeout=15000
                    )
                    page.locator("#use-recovery-matches").click()
                    expect(page.locator("#recovery-selection")).to_contain_text(
                        "complete packages selected"
                    )
                    expect(page.locator("#recovery-selection")).to_contain_text(
                        "Whole-package extraction:"
                    )
                    page.locator("#clear-recovery-selection").click()
                    passed(
                        "Filtered queued manifest search proposes explicit whole-package recovery selection"
                    )
                    page.get_by_label("Path or filename", exact=True).fill("")
                    page.locator("#find-recovery").click()
                    expect(page.locator("#recovery-search-summary")).to_contain_text(
                        "4 matching entries", timeout=15000
                    )
                    expect(page.locator("#recovery-search-summary")).to_contain_text(
                        "Whole-package extraction:"
                    )
                    passed(
                        "Filter-only recovery search shows matched and whole-package extraction totals"
                    )
                    page.get_by_label("Restore into a new directory", exact=True).fill(
                        str(base / "restored")
                    )
                    open_storage_panel("restore-options")
                    page.get_by_label("Restore native metadata recovery", exact=True).select_option(
                        "portable"
                    )
                    page.get_by_role("button", name="Review restoration…", exact=True).click()
                    open_review_evidence()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Keep a portable metadata export"
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("Native metadata recovery")
                    screenshot(
                        "tutorial-27-native-metadata-policy.png",
                        "Choose native metadata recovery policy",
                        "Review native application, portable export or explicit metadata loss before restoring. This browser fixture has ordinary files and optional POSIX user xattrs; native stream fidelity is qualified separately.",
                    )
                    page.get_by_role("button", name="Confirm restore", exact=True).click()
                    expect(page.locator("#recovery-result")).to_have_attribute(
                        "data-state", "RESTORED_VERIFIED", timeout=30000
                    )
                    expect(page.locator("#notice")).to_contain_text("restored and verified")
                    restore_operation = next(
                        entry
                        for entry in app.call("history")
                        if entry["kind"] == "restore" and entry["state"] == "COMPLETE"
                    )
                    assert restore_operation["arguments"]["native_metadata"] == "portable"
                    assert restore_operation["result"]["native_metadata_policy"] == "portable"
                    assert (
                        restore_operation["result"]["native_metadata_representation"]
                        == "NOT_REQUESTED"
                    )
                    assert restore_operation["result"]["native_metadata_applied"] is False
                    screenshot(
                        "tutorial-06-recover.png",
                        "Restore from a verified copy",
                        "Restore to a new directory. Review content coverage and any reported metadata differences separately.",
                    )
                    passed(
                        "Recovery from copied artifacts through GUI; no original DB required by reader"
                    )
                    index = json.loads((replicas[0] / "ARCHIVE.json").read_text())
                    ns = next(
                        item["namespace"]
                        for item in index["sources"]
                        if item["snapshot_id"] == first_scan
                    )
                    expected = {
                        x.relative_to(source).as_posix(): x.read_bytes()
                        for x in source.rglob("*")
                        if x.is_file()
                    }
                    restored = base / "restored" / ns
                    actual = {
                        x.relative_to(restored).as_posix(): x.read_bytes()
                        for x in restored.rglob("*")
                        if x.is_file()
                    }
                    assert actual == expected and (restored / "Empty").is_dir()
                    second_ns = next(
                        item["namespace"]
                        for item in index["sources"]
                        if item["snapshot_id"] == second_scan
                    )
                    assert (base / "restored" / second_ns / "second-source.txt").read_bytes() == (
                        second_source / "second-source.txt"
                    ).read_bytes()
                    if a.user_xattrs:
                        assert (
                            os.getxattr(restored / "loose.txt", "user.archivist-gui")
                            == b"binary\x00\xffmetadata"
                        )
                        passed("GUI preservation and restoration retain actual binary user xattrs")
                    if a.parity_percent:
                        expect(page.locator("#recovery-result")).to_contain_text(
                            "PAR2 sidecar lengths and SHA-256 hashes verified"
                        )
                    passed(
                        "Independent comparison: original file paths/bytes and empty directory restored"
                    )
                    # Exercise the full pool workflow through actual rendered controls.
                    # Two temporary directories share this host filesystem: this is
                    # software workflow evidence, not two physical disk qualification.
                    gui_usability.navigate(page, "3 Stage")
                    open_storage_panel("destination-section")
                    for number in (1, 2):
                        page.locator("#new-destination").click()
                        page.get_by_label("Destination directory", exact=True).fill(
                            str(base / ("stage-disk-" + str(number)))
                        )
                        page.get_by_label("Label", exact=True).fill("Staging disk " + str(number))
                        page.get_by_role("button", name="Review registration", exact=True).click()
                        open_review_evidence()
                        page.get_by_role(
                            "button", name="Confirm destination registration", exact=True
                        ).click()
                        expect(page.locator("#destination-list")).to_contain_text(
                            "Staging disk " + str(number), timeout=15000
                        )
                    open_disclosure("#staging-pools")
                    page.locator("#new-staging-pool").click()
                    page.get_by_label("Staging pool label", exact=True).fill(
                        "Workshop staging pool"
                    )
                    page.get_by_label("Use Staging disk 1", exact=True).check()
                    page.get_by_label("Use Staging disk 2", exact=True).check()
                    screenshot(
                        "tutorial-11-pool-members.png",
                        "Choose staging disks",
                        "Register disk identities, then select explicit members and relative staging subdirectories. Shared filesystems keep one capacity budget.",
                    )
                    page.get_by_role("button", name="Save pool", exact=True).click()
                    expect(page.locator("#staging-pool-list")).to_contain_text(
                        "Workshop staging pool", timeout=15000
                    )
                    pool_card = page.locator(".pool-card").filter(has_text="Workshop staging pool")
                    pool_card.get_by_role("button", name="Edit pool…", exact=True).click()
                    page.get_by_label("Staging pool label", exact=True).fill(
                        "Workshop retained staging"
                    )
                    page.get_by_role("button", name="Save pool", exact=True).click()
                    expect(page.locator("#staging-pool-list")).to_contain_text(
                        "Workshop retained staging", timeout=15000
                    )
                    pool_card = page.locator(".pool-card").filter(
                        has_text="Workshop retained staging"
                    )
                    pool = next(
                        item
                        for item in app.call("staging_pools")
                        if item["label"] == "Workshop retained staging"
                    )
                    assert pool["revision"] == 2 and len(pool["members"]) == 2
                    pool_roots = []
                    detached_pool_disk = None
                    selections = [first_packages, complete_packages - first_packages]
                    for position, selected_ids in enumerate(selections):
                        pool_card.get_by_role(
                            "button", name="Review pool build…", exact=True
                        ).click()
                        page.get_by_label("Plan for staging pool", exact=True).select_option(
                            complete_index["plan_id"]
                        )
                        page.get_by_label("Staging package IDs (optional)", exact=True).fill(
                            ", ".join(sorted(selected_ids))
                        )
                        page.get_by_label("Staging preservation profile", exact=True).select_option(
                            "posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1"
                        )
                        page.get_by_label("Staging PAR2 redundancy · percent", exact=True).fill(
                            str(a.parity_percent)
                        )
                        page.get_by_role("button", name="Preview placement", exact=True).click()
                        expect(page.locator("#dialog-body")).to_contain_text(
                            "Staging placement", timeout=15000
                        )
                        if position == 1:
                            expect(page.locator("#dialog-body")).to_contain_text(
                                "offline or changed"
                            )
                        page.get_by_role("button", name="Review pool build", exact=True).click()
                        open_review_evidence()
                        expect(page.locator("#dialog-title")).to_have_text(
                            "Review staging pool build", timeout=15000
                        )
                        if position == 0:
                            screenshot(
                                "tutorial-12-pool-review.png",
                                "Review package placement",
                                "Review the exact staging directories, complete package selections, preservation options and conservative capacity before confirmation.",
                            )
                        page.get_by_role(
                            "button", name="Confirm staging pool build", exact=True
                        ).click()
                        expect(page.locator("#staging-result")).to_contain_text(
                            "Staging build: VERIFIED", timeout=30000
                        )
                        operation = next(
                            row
                            for row in app.call("history")
                            if row["kind"] == "staging_build" and row["state"] == "COMPLETE"
                        )
                        assert operation["arguments"]["packages"] == sorted(selected_ids)
                        assert len(operation["result"]["sets"]) == 1
                        pool_roots.append(Path(operation["result"]["sets"][0]["path"]))
                        if position == 0:
                            used_disk = next(
                                Path(member["destination_path"])
                                for member in pool["members"]
                                if str(pool_roots[0]).startswith(
                                    member["destination_path"] + os.sep
                                )
                            )
                            detached_pool_disk = (used_disk, base / "pool-disk-offline")
                            used_disk.rename(detached_pool_disk[1])
                    detached_pool_disk[1].rename(detached_pool_disk[0])
                    assert pool_roots[0].parent != pool_roots[1].parent
                    reservations = app.call("staging_reservations", {"pool_id": pool["id"]})
                    assert {row["state"] for row in reservations} == {"VERIFIED"}
                    pool_card.get_by_role("button", name="Reservations", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text("VERIFIED")
                    screenshot(
                        "tutorial-13-reservations.png",
                        "Inspect retained staging",
                        "Reservations record completed work and placement. Releasing a claim does not delete the retained archive files.",
                    )
                    page.get_by_role("button", name="Release claim…", exact=True).first.click()
                    expect(page.locator("#dialog-body")).to_contain_text("not deleted")
                    page.get_by_role("button", name="Release claim", exact=True).click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Staging reservations", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("RELEASED")
                    page.keyboard.press("Escape")
                    assert all((root / "ARCHIVE.json").is_file() for root in pool_roots)
                    staging_pool_workflow = {
                        "status": "PASS",
                        "members": 2,
                        "actual_capacity_domains": 1,
                        "physical_disks_qualified": False,
                        "revision_checked": True,
                        "offline_member_reported": True,
                        "separate_sets_built": 2,
                        "reservations_verified": True,
                        "release_deleted_files": False,
                    }
                    passed(
                        "Actual pool create/edit, shared-domain review, offline-member partial builds and nondestructive reservation release"
                    )
                    page.locator("#register-artifacts").click()
                    page.get_by_label("Existing archive-set directory", exact=True).fill(
                        str(pool_roots[0])
                    )
                    page.get_by_role("button", name="Verify and register", exact=True).click()
                    expect(page.locator("#artifact-registration-result")).to_contain_text(
                        "after verification", timeout=30000
                    )
                    external_artifacts_workflow = {
                        "status": "PASS",
                        "full_readback": True,
                        "registered_packages": len(first_packages),
                    }
                    screenshot(
                        "tutorial-14-register-existing.png",
                        "Register checked archive locations",
                        "An existing archive set undergoes full readback before its locations can participate in collection allocation.",
                    )
                    passed(
                        "Existing archive registration performs actual readback and records explicit locations"
                    )
                    page.locator("#destination-list").get_by_role(
                        "button", name="Attachment history", exact=True
                    ).first.click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Medium attachment history", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "no physical cartridge reload"
                    )
                    screenshot(
                        "tutorial-15-attachment-history.png",
                        "Review medium attachment history",
                        "Historical endpoint and identity records support review. They do not establish a physical reload or a new payload verification.",
                    )
                    page.keyboard.press("Escape")
                    media_attachment_workflow = {
                        "status": "PASS",
                        "historical_evidence_boundary": True,
                    }
                    passed(
                        "Actual medium attachment history exposes its historical and physical-qualification boundary"
                    )
                    # Both source roots are now absent while collection recovery runs.
                    source.rename(first_offline)
                    second_source.rename(second_offline)
                    gui_usability.navigate(page, "5 Recover")
                    open_storage_panel("collection-recovery")
                    page.locator("#collection-mode").select_option("new")
                    page.locator("#collection-roots").fill(str(pool_roots[0]))
                    collection_output = base / "collection-restored"
                    page.locator("#collection-output").fill(str(collection_output))
                    page.get_by_label(
                        "Collection native metadata recovery", exact=True
                    ).select_option("portable")
                    page.locator("#collection-review").click()
                    open_review_evidence()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review collection restoration", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "packages are still needed"
                    )
                    screenshot(
                        "tutorial-16-collection-review.png",
                        "Start multi-medium recovery",
                        "The first available set does not cover the whole collection. Review the missing packages and owned session before restoring available contents.",
                    )
                    page.get_by_role(
                        "button", name="Confirm collection restoration", exact=True
                    ).click()
                    expect(page.locator("#collection-result")).to_contain_text(
                        "Collection waiting for media", timeout=30000
                    )
                    assert not collection_output.exists()
                    session_path = page.locator("#collection-session").input_value()
                    assert session_path and Path(session_path).is_dir()
                    expect(page.locator("#collection-mode")).to_have_value("continue")
                    expect(page.locator("#collection-native-metadata")).not_to_be_visible()
                    screenshot(
                        "tutorial-17-collection-waiting.png",
                        "Keep the owned recovery session",
                        "Verified contents remain in the private session. The final destination is unpublished until all selected package coverage is present.",
                    )
                    detached_set = base / "collection-first-set-offline"
                    pool_roots[0].rename(detached_set)
                    page.locator("#collection-roots").fill(str(pool_roots[1]))
                    page.locator("#collection-review").click()
                    open_review_evidence()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review collection restoration", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Keep a portable metadata export"
                    )
                    page.get_by_role(
                        "button", name="Confirm collection restoration", exact=True
                    ).click()
                    expect(page.locator("#collection-result")).to_contain_text(
                        "Collection restored and verified", timeout=30000
                    )
                    assert page.locator("#collection-session").input_value() == session_path
                    continued_operation = next(
                        entry
                        for entry in app.call("history")
                        if entry["kind"] == "collection_restore" and entry["state"] == "COMPLETE"
                    )
                    assert continued_operation["arguments"].get("session") == session_path
                    assert "native_metadata" not in continued_operation["arguments"]
                    assert continued_operation["result"]["native_metadata_policy"] == "portable"
                    native_metadata_workflow = {
                        "status": "PASS",
                        "backend_profiles": True,
                        "restore_policy_bound": True,
                        "continuation_preserves_policy": True,
                        "ordinary_fixture_no_native_stream_claim": True,
                        "native_stream_fidelity_qualified": False,
                    }
                    passed(
                        "Backend preservation choices and explicit restore policy remain bound through collection continuation"
                    )
                    assert {
                        x.relative_to(collection_output / ns).as_posix(): x.read_bytes()
                        for x in (collection_output / ns).rglob("*")
                        if x.is_file()
                    } == expected
                    assert (collection_output / second_ns / "second-source.txt").read_bytes() == (
                        second_offline / "second-source.txt"
                    ).read_bytes()
                    assert (collection_output / ns / "Empty").is_dir()
                    if a.user_xattrs:
                        assert (
                            os.getxattr(collection_output / ns / "loose.txt", "user.archivist-gui")
                            == b"binary\x00\xffmetadata"
                        )
                    screenshot(
                        "tutorial-18-collection-complete.png",
                        "Complete and verify collection recovery",
                        "Attach the next archive set and continue the same session. The fixture verifies all file bytes, paths and empty directories before accepting the final result.",
                    )
                    collection_restore_workflow = {
                        "status": "PASS",
                        "source_roots_absent": True,
                        "first_set_absent_on_continue": True,
                        "owned_session_retained": True,
                        "waiting_unpublished": True,
                        "exact_file_comparison": True,
                        "sets": 2,
                    }
                    passed(
                        "Actual collection restore waits for another set, preserves session intent and verifies all bytes with original sources offline"
                    )
                    detached_set.rename(pool_roots[0])
                    first_offline.rename(source)
                    second_offline.rename(second_source)
                    gui_usability.navigate(page, "3 Stage")
                    open_storage_panel("sequential-transport")
                    page.locator("#transport-write").click()
                    page.get_by_label("Staged archive sets (one path per line)", exact=True).fill(
                        str(staging)
                    )
                    image_directory = base / "transport-image"
                    page.get_by_label("Image 1 directory", exact=True).fill(str(image_directory))
                    page.get_by_label("Image 1 capacity (bytes)", exact=True).fill("10000000")
                    page.get_by_label("Image 1 reserve (bytes)", exact=True).fill("1000")
                    page.get_by_role("button", name="Review images", exact=True).click()
                    open_review_evidence()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review transport image creation", timeout=30000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Disk space including sidecars"
                    )
                    transport_review_layout = []
                    for width, height in ((1440, 1000), (390, 844)):
                        page.set_viewport_size({"width": width, "height": height})
                        geometry = page.locator(".transport-review").evaluate(
                            """panel => {
                                const dialog = document.querySelector('#dialog');
                                const bounds = panel.getBoundingClientRect();
                                const cells = Array.from(panel.querySelectorAll('h4, dt, dd'));
                                return {
                                    viewport_width: window.innerWidth,
                                    dialog_width: dialog.clientWidth,
                                    dialog_scroll_width: dialog.scrollWidth,
                                    panel_width: panel.clientWidth,
                                    panel_scroll_width: panel.scrollWidth,
                                    complete_cards: panel.querySelectorAll('.transport-volume').length,
                                    facts_inside_panel: cells.every(cell => {
                                        const box = cell.getBoundingClientRect();
                                        return box.left >= bounds.left - 1 && box.right <= bounds.right + 1;
                                    }),
                                    panel_inside_dialog: bounds.left >= dialog.getBoundingClientRect().left &&
                                        bounds.right <= dialog.getBoundingClientRect().right
                                };
                            }"""
                        )
                        assert geometry["complete_cards"] == 1
                        assert geometry["facts_inside_panel"] and geometry["panel_inside_dialog"]
                        assert geometry["dialog_scroll_width"] <= geometry["dialog_width"] + 1
                        assert geometry["panel_scroll_width"] <= geometry["panel_width"] + 1
                        expect(page.locator(".transport-volume")).to_contain_text(
                            str(image_directory)
                        )
                        expect(page.locator(".transport-volume")).to_contain_text(
                            "Native budget after reserve"
                        )
                        transport_review_layout.append(geometry)
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    page.locator("#dialog").evaluate("dialog => { dialog.scrollTop = 0; }")
                    screenshot(
                        "tutorial-19-transport-review.png",
                        "Review sequential transport images",
                        "The image review separates native tape bytes from disk space for data, filemarks and recovery sidecars. Complete groups are not silently split.",
                    )
                    page.get_by_role(
                        "button", name="Confirm transport image creation", exact=True
                    ).click()
                    expect(page.locator("#transport-result")).to_contain_text(
                        "TRANSPORT_READBACK_VERIFIED", timeout=30000
                    )
                    assert image_directory.is_dir()
                    page.locator("#image-inspect").click()
                    expect(page.locator("#dialog")).not_to_be_visible()
                    page.locator("#transport-inspector").get_by_label(
                        "Transport image directory", exact=True
                    ).fill(str(image_directory))
                    page.get_by_role("button", name="Inspect image", exact=True).click()
                    expect(page.locator("#transport-result")).to_contain_text(
                        "Transport image inspection", timeout=30000
                    )
                    expect(page.locator("#transport-result")).to_contain_text("READBACK_VERIFIED")
                    screenshot(
                        "tutorial-20-transport-inspection.png",
                        "Inspect the recorded transport",
                        "Inspect volume identity, complete synchronized groups and recorded verification. Image results do not qualify a physical drive or cartridge.",
                    )
                    page.locator("#image-read").click()
                    page.locator("#dialog-body").get_by_label(
                        "Transport image directory", exact=True
                    ).fill(str(image_directory))
                    recovered_groups = base / "transport-groups"
                    page.get_by_label("Recovered archive groups directory", exact=True).fill(
                        str(recovered_groups)
                    )
                    page.get_by_role("button", name="Review recovery", exact=True).click()
                    open_review_evidence()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review transport image recovery", timeout=30000
                    )
                    page.get_by_role(
                        "button", name="Confirm transport image recovery", exact=True
                    ).click()
                    expect(page.locator("#transport-result")).to_contain_text(
                        "ARCHIVE_GROUPS_VERIFIED", timeout=30000
                    )
                    transport_operation = next(
                        row
                        for row in app.call("history")
                        if row["kind"] == "transport_read" and row["state"] == "COMPLETE"
                    )
                    assert transport_operation["result"]["groups"]
                    assert all(
                        group["verification"]["state"] == "CONTENTS_VERIFIED"
                        for group in transport_operation["result"]["groups"]
                    )
                    screenshot(
                        "tutorial-21-transport-recovery.png",
                        "Recover verified archive groups",
                        "Recovered groups retain ordinary archive sets and their standalone readers. Their contents are decoded and verified before they can be used for collection recovery.",
                    )
                    transport_workflow = {
                        "status": "PASS",
                        "creation_readback": True,
                        "image_inspection": True,
                        "decoded_groups_verified": len(transport_operation["result"]["groups"]),
                        "review_layout": transport_review_layout,
                        "physical_tape_qualified": False,
                    }
                    passed(
                        "Actual sequential image creation, inspection and group extraction pass decoded archive verification"
                    )
                    # The completed transport result also contains an exact-
                    # evidence disclosure. Select the native controls themselves.
                    page.locator("#sequential-transport > details > summary").click()
                    page.locator("#tape-write").click()
                    expect(
                        page.get_by_label("Enable this experimental native operation", exact=True)
                    ).not_to_be_checked()
                    expect(
                        page.get_by_label("Designate a new empty cartridge", exact=True)
                    ).not_to_be_checked()
                    before_native = submitted_actions.count("preflight_tape_write")
                    page.get_by_role("button", name="Review tape write", exact=True).click()
                    expect(page.locator("#dialog-error")).to_contain_text("experimental")
                    assert submitted_actions.count("preflight_tape_write") == before_native
                    page.get_by_label("Tape device", exact=True).fill(
                        str(base / "not-a-tape-device")
                    )
                    page.get_by_label("Drive serial", exact=True).fill("SYNTHETIC-NO-DEVICE")
                    page.get_by_label("Cartridge serial", exact=True).fill("SYNTHETIC-NO-CARTRIDGE")
                    page.locator("#dialog-body").get_by_label(
                        "Transport image directory", exact=True
                    ).fill(str(image_directory))
                    page.get_by_label(
                        "Enable this experimental native operation", exact=True
                    ).check()
                    page.get_by_label("Designate a new empty cartridge", exact=True).check()
                    page.get_by_role("button", name="Review tape write", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text("NATIVE_TAPE", timeout=30000)
                    assert submitted_actions.count("tape_write") == 0
                    assert not (base / "not-a-tape-device").exists()
                    expect(page.locator("#dialog-error")).to_contain_text("NATIVE_TAPE")
                    expect(page.get_by_label("Tape device", exact=True)).to_have_value(
                        str(base / "not-a-tape-device")
                    )
                    expect(
                        page.get_by_label("Designate a new empty cartridge", exact=True)
                    ).to_be_checked()
                    page.locator("#dialog-cancel").click()
                    expect(page.locator("#dialog")).to_be_hidden()
                    native_controls_workflow = {
                        "status": "PASS",
                        "opt_ins_default_false": True,
                        "unchecked_submission_blocked": True,
                        "invalid_device_refused": True,
                        "native_write_performed": False,
                        "physical_tape_qualified": False,
                    }
                    passed(
                        "Native controls require explicit opt-ins and refuse a nonexistent fixture device before any write"
                    )
                    original_build_row = page.locator("#build-rows tr").filter(
                        has_text=str(staging)
                    )
                    click_build_action("Retention…", original_build_row)
                    page.get_by_label("Minimum qualifying independent copies", exact=True).fill("1")
                    original_replica = next(
                        row for row in app.call("replicas") if Path(row["path"]) == replicas[0]
                    )
                    page.get_by_label("Qualifying replica IDs", exact=True).fill(
                        original_replica["id"]
                    )
                    page.get_by_role("button", name="Review retention", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "RETENTION_COPIES", timeout=30000
                    )
                    assert submitted_actions.count("staging_retire") == 0
                    assert staging.is_dir() and replicas[0].is_dir()
                    expect(page.locator("#dialog-error")).to_contain_text("RETENTION_COPIES")
                    expect(page.get_by_label("Qualifying replica IDs", exact=True)).to_have_value(
                        original_replica["id"]
                    )
                    screenshot(
                        "tutorial-22-retention-boundary.png",
                        "Review independent-copy retention",
                        "The software fixture deliberately refuses retirement backed only by a copy on the same filesystem. Retirement and permanent reclaim need their explicit policy and current replica evidence.",
                    )
                    retention_workflow = {
                        "status": "PASS",
                        "same_capacity_domain_refused": True,
                        "destructive_movement_performed": False,
                        "staging_retained": True,
                        "physical_independence_qualified": False,
                    }
                    passed(
                        "Retention review refuses same-filesystem replica independence without moving or deleting staging"
                    )
                    page.locator("#dialog-cancel").click()
                    expect(page.locator("#dialog")).to_be_hidden()
                    if a.parity_percent:
                        # Damage only an owned disposable fixture after its full
                        # recovery comparison. Real contents remain intact.
                        sidecar = next(
                            item["path"]
                            for receipt in built_receipts
                            for item in receipt.get("sidecars", [])
                        )
                        (replicas[0] / sidecar).unlink()
                        gui_usability.navigate(page, "3 Stage")
                        guide = page.locator("details.archive-guide")
                        if not guide.evaluate("el => el.open"):
                            guide.locator("summary").click()
                        guide.get_by_role("button", name="Check stored copies", exact=True).click()
                        expect(page.locator("#stored-copies-title")).to_be_focused()
                        page.locator("#stored-copies").get_by_role(
                            "button", name="Verify copy…", exact=True
                        ).first.click()
                        page.get_by_role("button", name="Review verification", exact=True).click()
                        open_review_evidence()
                        page.get_by_role(
                            "button", name="Confirm replica verification", exact=True
                        ).click()
                        expect(page.locator("#notice")).to_contain_text(
                            "PAR2 protection is degraded", timeout=30000
                        )
                        expect(page.locator("#replica-history-panel")).to_contain_text(
                            "Degraded PAR2 protection", timeout=15000
                        )
                        page.get_by_role(
                            "button", name="Close replica verification history", exact=True
                        ).click()
                        expect(page.locator("#stored-copies")).to_contain_text(
                            "PAR2 protection is degraded. Keep staging", timeout=15000
                        )
                        passed(
                            "Missing parity stays visible in completion, history and stored copies"
                        )
                    ordinary = base / "ordinary archive with spaces.zip"
                    with zipfile.ZipFile(
                        ordinary, "w", compression=zipfile.ZIP_DEFLATED
                    ) as archive:
                        for ordinal in range(101):
                            archive.writestr(f"résumé-{ordinal:03d}.txt", b"ordinary data")
                    page.locator('[data-view="library"]').click()
                    page.locator("#open-ordinary-archive").click()
                    entry = page.get_by_label("Archive file", exact=True)
                    entry.fill(str(ordinary))
                    page.get_by_role("button", name="List entries", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text("résumé-000.txt")
                    expect(page.locator("#dialog-body")).to_contain_text("Deflate")
                    page.get_by_label("Select résumé-000.txt", exact=True).check()
                    page.get_by_role("button", name="Next entries", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text("résumé-100.txt")
                    expect(page.locator("#dialog-body")).not_to_contain_text("résumé-000.txt")
                    page.get_by_label("Select résumé-100.txt", exact=True).check()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "2 files selected across pages"
                    )
                    page.get_by_role("button", name="Check contents", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Contents read", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("2 files · 26")
                    entry.fill(str(ordinary) + ".missing")
                    expect(page.locator("#dialog-body")).not_to_contain_text("résumé-100.txt")
                    page.keyboard.press("Escape")
                    passed("Archive library lists ZIP and checks selected contents across pages")
                    page.locator("#open-ordinary-archive").click()
                    page.get_by_label("Archive file", exact=True).fill(str(ordinary))
                    page.get_by_role("button", name="List entries", exact=True).click()
                    page.get_by_label("Select résumé-001.txt", exact=True).check()
                    page.get_by_role("button", name="Restore files…", exact=True).click()
                    recovered = base / "ordinary-recovered"
                    page.get_by_label("New recovery folder", exact=True).fill(str(recovered))
                    page.get_by_role("button", name="Review data-only restore", exact=True).click()
                    confirm = page.get_by_role(
                        "button", name="Confirm data-only restore", exact=True
                    )
                    expect(confirm).to_be_visible(timeout=15000)
                    assert not recovered.exists()
                    confirm.click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Readback verified", timeout=15000
                    )
                    assert [item.name for item in recovered.iterdir()] == ["résumé-001.txt"]
                    assert (recovered / "résumé-001.txt").read_bytes() == b"ordinary data"
                    passed(
                        "Reviewed ordinary ZIP restore publishes only the selected file after readback"
                    )
                    # Native browser/API fleet workflow with real archive copies.
                    # Renaming an owned fixture models offline media; no physical
                    # detach, drive failure or tape durability is claimed.
                    gui_usability.navigate(page, "4 Copy")
                    open_disclosure("#archive-catalogues")
                    page.locator("#adopt-catalogue").click()
                    page.get_by_label("Archive directory to catalogue", exact=True).fill(
                        str(staging)
                    )
                    page.get_by_label("Catalogue label", exact=True).fill("Fleet source archive")
                    page.get_by_role("button", name="Verify and catalogue", exact=True).click()
                    expect(page.locator("#catalogue-result")).to_contain_text(
                        "Catalogue verified", timeout=30000
                    )
                    page.locator("#catalogue-list").get_by_role(
                        "button", name="Reverify catalogue…", exact=True
                    ).first.click()
                    # The previous, now hidden form still holds the original label.
                    # Reverification loads its current record asynchronously.
                    reverify = page.get_by_role(
                        "heading", name="Reverify external archive catalogue", exact=True
                    )
                    expect(reverify).to_be_visible()
                    field = page.get_by_label("Catalogue label", exact=True)
                    expect(field).to_be_visible()
                    expect(field).to_have_value("Fleet source archive")
                    page.keyboard.press("Escape")
                    expect(page.locator("#dialog")).to_be_hidden()
                    adopted = app.call("catalogues")["rows"][0]
                    adopted_packages = app.call(
                        "catalogue_packages", {"catalogue_id": adopted["id"]}
                    )
                    assert adopted_packages["total"] == len(complete_packages)
                    offline_staging = base / "fleet-offline-source"
                    staging.rename(offline_staging)
                    try:
                        # Give the operator a real panel to close even if the prior
                        # catalogue operation returned to the list in this engine.
                        if not page.locator("#catalogue-details").is_visible():
                            page.locator("#catalogue-list").get_by_role(
                                "button", name="Inspect recorded packages", exact=True
                            ).first.click()
                        expect(page.locator("#catalogue-details")).to_be_visible()
                        page.locator("#catalogue-close").click()
                        expect(page.locator("#catalogue-details")).to_be_hidden()
                        page.locator("#catalogue-list").get_by_role(
                            "button", name="Inspect recorded packages", exact=True
                        ).first.click()
                        expect(page.locator("#catalogue-package-list")).to_contain_text(
                            "No source payloads are read"
                        )
                        panel = page.locator("#catalogue-package-list")
                        panel.get_by_label("Filename or path contains", exact=True).fill(
                            "LOOSE.TXT"
                        )
                        panel.get_by_role("button", name="Find recorded names", exact=True).click()
                        expect(panel).to_contain_text("loose.txt")
                        expect(
                            panel.get_by_role(
                                "button", name="Add to collection restore", exact=True
                            )
                        ).to_have_count(1)
                        assert page.locator("#catalogue-list .badge").first.evaluate(
                            "el => el.getClientRects().length && el.offsetHeight < 2 * parseFloat(getComputedStyle(el).fontSize)"
                        ), "Short catalogue status must fit a line on the wide layout"
                        assert not staging.exists()
                        passed(
                            "Filtering an offline catalogue finds an individual file without reconnecting its archive"
                        )
                        screenshot(
                            "tutorial-29-offline-catalogue.png",
                            "Inspect an archive while its source is offline",
                            "The recorded package and object catalogue stays readable without the archive medium. The browser fixture temporarily moves its owned archive directory; availability and fresh content verification remain separate facts.",
                        )
                    finally:
                        offline_staging.rename(staging)
                    fleet_paths = [base / "fleet-first", base / "fleet-second"]
                    open_storage_panel("destination-section")
                    for index, root in enumerate(fleet_paths):
                        page.get_by_role("button", name="Register destination…", exact=True).click()
                        page.get_by_label("Destination directory", exact=True).fill(str(root))
                        page.get_by_label("Label", exact=True).fill(
                            "Fleet target " + str(index + 1)
                        )
                        page.get_by_role("button", name="Review registration", exact=True).click()
                        open_review_evidence()
                        page.get_by_role(
                            "button", name="Confirm destination registration", exact=True
                        ).click()
                        expect(page.locator("#destination-list")).to_contain_text(
                            "Fleet target " + str(index + 1), timeout=15000
                        )
                    fleet_destinations = [
                        next(
                            row
                            for row in app.call("destinations", {"limit": 1000})
                            if Path(row["path"]) == root
                        )
                        for root in fleet_paths
                    ]
                    offline_target = base / "fleet-second-offline"
                    fleet_paths[1].rename(offline_target)
                    try:
                        with between_fleet_targets(app.workspace, base):
                            page.locator("#catalogue-list").get_by_role(
                                "button", name="Create replication batch…", exact=True
                            ).first.click()
                            page.get_by_label("Batch label", exact=True).fill(
                                "Workshop archive migration"
                            )
                            page.get_by_label("Batch purpose", exact=True).select_option("migrate")
                            expect(
                                page.get_by_label("Batch source kind", exact=True)
                            ).to_have_value("catalogue_id")
                            selected = page.get_by_label("Batch destination", exact=True)
                            first, second = [target["id"] for target in fleet_destinations]
                            # Prove each page transition using the two registered IDs.
                            # An empty picker must not pass the initial absence check.
                            first_option = selected.locator(f'option[value="{first}"]')
                            second_option = selected.locator(f'option[value="{second}"]')
                            expect(first_option).to_have_count(1)
                            expect(second_option).to_have_count(0)
                            selected.select_option(first)
                            add = page.get_by_role("button", name="Add copy target", exact=True)
                            add.click()
                            dialog = page.locator("#dialog-body")
                            dialog.get_by_role(
                                "button", name="Next destinations", exact=True
                            ).press("Enter")
                            expect(selected).to_be_focused()
                            expect(selected).to_have_value(first)
                            expect(second_option).to_have_count(1)
                            selected.select_option(second)
                            dialog.get_by_role(
                                "button", name="Previous destinations", exact=True
                            ).press("Enter")
                            expect(selected).to_be_focused()
                            expect(selected).to_have_value(second)
                            expect(first_option).to_have_count(1)
                            expect(second_option).to_have_count(1)
                            add.click()
                        before_batch_copies = submitted_actions.count("batch_copy")
                        page.get_by_role("button", name="Plan and review batch", exact=True).click()
                        open_review_evidence()
                        expect(page.locator("#dialog-title")).to_have_text(
                            "Review replication batch", timeout=30000
                        )
                        expect(page.locator("#dialog-body")).to_contain_text(
                            "1 ready · 1 waiting · 0 failed"
                        )
                        assert submitted_actions.count("batch_copy") == before_batch_copies
                        screenshot(
                            "tutorial-30-batch-review.png",
                            "Review every replication target",
                            "The current review freezes exact archive coverage and identifies one ready target and one unavailable target. Migration retains the original archive. Nothing has copied until confirmation.",
                        )
                        page.get_by_role(
                            "button", name="Confirm replication batch", exact=True
                        ).click()
                        open_disclosure("#archive-fleet")
                        expect(page.locator("#batch-title")).to_contain_text(
                            "PARTIAL", timeout=30000
                        )
                        expect(page.locator("#batch-facts")).to_contain_text(
                            "1 of 2 targets recorded complete"
                        )
                        batch_id = app.call("batches")["rows"][0]["id"]
                        partial_batch = app.call("batch", {"batch_id": batch_id})
                        assert partial_batch["state"] == "PARTIAL"
                        assert [item["destination_id"] for item in partial_batch["items"]] == [
                            first,
                            second,
                        ]
                        assert [item["state"] for item in partial_batch["items"]] == [
                            "COMPLETE",
                            "WAITING",
                        ]
                        first_replica = partial_batch["items"][0]["result"]["replica_id"]
                        assert all(
                            item["source"]["package_count"] == len(complete_packages)
                            for item in partial_batch["manifest"]["items"]
                        )
                    finally:
                        offline_target.rename(fleet_paths[1])
                    page.locator("#batch-actions").get_by_role(
                        "button", name="Review and continue…", exact=True
                    ).click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review replication batch", timeout=30000
                    )
                    open_review_evidence()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "2 ready · 0 waiting · 0 failed"
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Previously completed target: fresh readback"
                    )
                    page.get_by_role("button", name="Confirm replication batch", exact=True).click()
                    expect(page.locator("#batch-title")).to_contain_text("COMPLETE", timeout=30000)
                    expect(page.locator("#batch-facts")).to_contain_text(
                        "2 of 2 targets recorded complete"
                    )
                    completed_batch = app.call("batch", {"batch_id": batch_id})
                    assert completed_batch["manifest_sha256"] == partial_batch["manifest_sha256"]
                    assert completed_batch["items"][0]["result"]["replica_id"] == first_replica
                    assert completed_batch["items"][0]["result"]["reused"] is True
                    assert all(item["state"] == "COMPLETE" for item in completed_batch["items"])
                    assert all(
                        item["result"]["verification"]["state"] == "CONTENTS_VERIFIED"
                        for item in completed_batch["items"]
                    )
                    assert staging.is_dir() and (staging / "ARCHIVE.json").is_file()
                    screenshot(
                        "tutorial-31-batch-complete.png",
                        "Continue the same batch after reattachment",
                        "A fresh review verifies the earlier successful target and copies the remaining target. Both per-target readbacks are recorded under the original immutable batch; source archives remain retained.",
                    )
                    archive_fleet_workflow = {
                        "status": "PASS",
                        "catalogued_packages": adopted_packages["total"],
                        "offline_package_lookup": True,
                        "immutable_selection": True,
                        "paged_targets_keyboard": True,
                        "target_count": 2,
                        "partial_state": partial_batch["state"],
                        "resumed_state": completed_batch["state"],
                        "successful_replica_reused": True,
                        "source_retained": True,
                        "physical_disconnect_tested": False,
                    }
                    passed(
                        "GUI external catalogue, offline lookup and immutable two-target migration preserve partial success and resume through fresh readback"
                    )
                    gui_usability.navigate(page, "Jobs")
                    with Store(app.workspace) as history_store:
                        eligible = history_store.one(
                            "SELECT j.id,COUNT(s.id) AS steps FROM jobs j "
                            "JOIN job_steps s ON s.job_id=j.id AND s.state='ENDED' "
                            "WHERE j.state='COMPLETE' GROUP BY j.id HAVING COUNT(s.id)>1 "
                            "ORDER BY COUNT(s.id) DESC,j.id LIMIT 1"
                        )
                    assert eligible is not None, (
                        "Browser workflow must produce a completed multi-phase job"
                    )
                    before_history_job = app.call("job", {"job_id": eligible["id"]})
                    history_export = base / "private-progress-history.jsonl"
                    page.locator("#history-maintenance").click()
                    page.get_by_label("Progress history export file", exact=True).fill(
                        str(history_export)
                    )
                    page.get_by_label("Completed or cancelled job IDs (optional)", exact=True).fill(
                        eligible["id"]
                    )
                    page.get_by_label("Recent phases and steps to keep per job", exact=True).fill(
                        "1"
                    )
                    page.get_by_role("button", name="Review history compaction", exact=True).click()
                    open_review_evidence()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review progress history compaction", timeout=30000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("private export")
                    assert not history_export.exists()
                    screenshot(
                        "tutorial-32-history-compaction.png",
                        "Review export before progress compaction",
                        "A private history export is verified before old phase/step detail is compacted. Job intent, attempts, outcomes, controls and recovery evidence stay retained; SQLite pages become reusable without a file-size promise.",
                    )
                    page.get_by_role(
                        "button", name="Confirm progress history compaction", exact=True
                    ).click()
                    expect(page.locator("#history-maintenance-result")).to_contain_text(
                        "Progress history exported and compacted", timeout=30000
                    )
                    history_receipt = next(
                        row["result"]
                        for row in app.call("history")
                        if row["kind"] == "history_compact" and row["state"] == "COMPLETE"
                    )
                    assert history_receipt["removed_progress_records"] > 0
                    assert history_receipt["retained_authoritative_history"] is True
                    assert history_receipt["database_file_shrink_claimed"] is False
                    assert (
                        hashlib.sha256(history_export.read_bytes()).hexdigest()
                        == history_receipt["sha256"]
                    )
                    after_history_job = app.call("job", {"job_id": eligible["id"]})
                    for preserved in ("arguments", "result", "attempts", "state", "intent_digest"):
                        assert after_history_job[preserved] == before_history_job[preserved], (
                            preserved
                        )
                    page.get_by_role(
                        "button", name="Verify saved history export", exact=True
                    ).click()
                    expect(page.locator("#history-maintenance-result")).to_contain_text(
                        "Saved export verified:", timeout=30000
                    )
                    history_maintenance_workflow = {
                        "status": "PASS",
                        "review_before_export": True,
                        "removed_progress_records": history_receipt["removed_progress_records"],
                        "export_sha256": history_receipt["sha256"],
                        "independent_export_readback": True,
                        "authoritative_job_evidence_retained": True,
                        "database_file_shrink_claimed": False,
                    }
                    passed(
                        "GUI history maintenance reviews and verifies its private export while preserving authoritative job evidence"
                    )

                    def assert_narrow_page_width():
                        geometry = page.evaluate(
                            """() => ({width:innerWidth, scroll:document.documentElement.scrollWidth,
                            bodyWidth:document.body.scrollWidth, mainWidth:document.querySelector('main').scrollWidth,
                            overflowing:Array.from(document.querySelectorAll('main *'))
                            .filter(el=>el.getClientRects().length && !el.closest('.table-scroll') &&
                                (el.getBoundingClientRect().right>innerWidth+1 || el.scrollWidth>el.clientWidth+1))
                            .slice(0,20).map(el=>({tag:el.tagName,id:el.id,
                                right:Math.round(el.getBoundingClientRect().right),
                                client:el.clientWidth, scroll:el.scrollWidth,
                                overflow:getComputedStyle(el).overflowX}))})"""
                        )
                        assert geometry["scroll"] <= geometry["width"] + 1, geometry

                    page.set_viewport_size({"width": 390, "height": 844})
                    gui_usability.navigate(page, "2 Plan")
                    page.wait_for_timeout(300)
                    assert_narrow_page_width()
                    selector = page.locator("#plan-select")
                    selector.focus()
                    expect(selector).to_be_focused()
                    selected_plan = selector.input_value()
                    assert selected_plan and selector.evaluate(
                        """el => el.selectedOptions[0].text.includes(el.value) &&
                            el.parentElement.scrollWidth <= el.parentElement.clientWidth + 1 &&
                            el.getBoundingClientRect().right <= innerWidth + 1"""
                    ), "A full selected plan identifier must fit the closed control's container"
                    plan_table = page.locator("#view-plan .table-scroll").first
                    expect(plan_table).to_be_visible()
                    plan_table.focus()
                    expect(plan_table).to_be_focused()
                    assert plan_table.evaluate("""region => {
                        const table = region.querySelector('table');
                        const titles = Array.from(table.tHead.rows[0].cells, th => th.textContent);
                        const rows = Array.from(table.tBodies[0].rows);
                        return region.tabIndex === 0 && region.scrollWidth <= region.clientWidth + 1 &&
                            rows.length > 1 && rows.every(row => row.tabIndex === 0 &&
                                row.cells.length === titles.length && Array.from(row.cells).every((cell, i) =>
                                    cell.dataset.label === titles[i] && (i === 0 ||
                                        (getComputedStyle(cell).display === 'block' &&
                                         cell.scrollWidth <= cell.clientWidth + 1))));
                    }"""), "Every narrow package field must fit its labelled row"
                    first_row = page.locator("#package-rows tr").first
                    first_row.focus()
                    page.keyboard.press("Tab")
                    path_toggle = first_row.locator("summary")
                    expect(path_toggle).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(first_row.locator("details code")).to_be_visible()
                    expect(path_toggle).to_be_focused()
                    assert plan_table.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                    page.keyboard.press("Enter")
                    expect(first_row.locator("details code")).to_be_hidden()
                    assert_narrow_page_width()
                    gui_usability.navigate(page, "Jobs")
                    gui_usability.navigate(page, "2 Plan")
                    assert_narrow_page_width()
                    expect(selector).to_have_value(selected_plan)
                    page.screenshot(path=str(out / "plan-mobile.png"), full_page=True)
                    assert_narrow_page_width()
                    passed("Narrow screen stacks panels without page-level horizontal overflow")
                    gui_usability.navigate(page, "3 Stage")
                    expect(page.locator("#staging-pool-list")).to_contain_text(
                        "Workshop retained staging", timeout=15000
                    )
                    assert_narrow_page_width()
                    gui_usability.navigate(page, "4 Copy")
                    # The previously opened real catalogue remains displayed.
                    # Its long ID must wrap within the toolbar, not overflow.
                    catalogue_title = page.locator("#catalogue-title")
                    expect(catalogue_title).to_be_visible()
                    assert catalogue_title.evaluate(
                        "el => el.scrollWidth <= el.clientWidth + 1 && el.getBoundingClientRect().right <= innerWidth + 1"
                    ), "Long catalogue title must fit its narrow page"
                    for rows in ("#build-rows", "#replica-rows", "#catalogue-list tbody"):
                        # A stacked record must keep the location and every
                        # visible row action inside its keyboard-reachable region.
                        assert page.locator(rows).evaluate("""body => {
                            const region = body.closest('.table-scroll');
                            const bounds = region.getBoundingClientRect();
                            const controls = Array.from(body.querySelectorAll('button, summary'))
                                .filter(el => el.getClientRects().length);
                            return region.tabIndex === 0 && bounds.left >= -1 &&
                                bounds.right <= innerWidth + 1 && region.scrollWidth <= region.clientWidth + 1 &&
                                controls.length > 0 && controls.every(el => {
                                    const r = el.getBoundingClientRect();
                                    return r.width > 0 && r.left >= bounds.left - 1 && r.right <= bounds.right + 1;
                                });
                        }"""), f"Narrow rows must keep their actions in view: {rows}"
                    gui_usability.navigate(page, "3 Stage")
                    open_disclosure("#staging-pools")
                    page.locator("#new-staging-pool").click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Create staging pool", timeout=15000
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#new-staging-pool")).to_be_focused()
                    gui_usability.navigate(page, "5 Recover")
                    open_storage_panel("collection-recovery")
                    page.locator("#collection-session").scroll_into_view_if_needed()
                    assert_narrow_page_width()
                    passed(
                        "Narrow archive and collection controls preserve page width, readable tables and task focus return"
                    )
                    page.emulate_media(reduced_motion="reduce")
                    gui_usability.navigate(page, "Jobs")
                    expect(page.locator(".job-card").first).to_be_visible()
                    page.locator(".job-card").first.get_by_role(
                        "button", name="Details and events", exact=True
                    ).focus()
                    page.keyboard.press("Enter")
                    expect(page.locator("#job-details")).to_be_focused()
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth+1"
                    )
                    gui_usability.navigate(page, "Settings")
                    expect(page.locator("#settings-state")).to_contain_text("Saved revision")
                    page.locator("#diagnostics-open").focus()
                    page.keyboard.press("Enter")
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Prepare support diagnostics"
                    )
                    assert page.locator("#dialog").evaluate(
                        "node => node.getBoundingClientRect().width <= window.innerWidth"
                    )
                    assert page.evaluate(
                        "matchMedia('(prefers-reduced-motion: reduce)').matches && getComputedStyle(document.documentElement).scrollBehavior === 'auto'"
                    )
                    page.keyboard.press("Escape")
                    expect(page.locator("#diagnostics-open")).to_be_focused()
                    live_jobs_workflow["narrow_keyboard_navigation"] = True
                    live_jobs_workflow["reduced_motion_preference"] = True
                    page.emulate_media(reduced_motion="no-preference")
                    passed(
                        "Narrow Jobs and diagnostic controls retain keyboard focus and respect the reduced-motion preference"
                    )

                    page.set_viewport_size({"width": 1440, "height": 1000})
                    page.get_by_text("File", exact=True).first.click()
                    page.get_by_role("button", name="Save workspace copy…", exact=True).click()
                    filename = page.get_by_label("New output filename", exact=True)
                    suggested = Path(filename.input_value())
                    assert suggested.suffix == ".ap2" and suggested.parent == app.workspace.parent
                    filename.fill(str(base / "portable.ap2"))
                    page.get_by_role("button", name="Review save", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "temporary copy of the disk workspace"
                    )
                    page.get_by_role("button", name="Confirm workspace save", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Project copy saved", timeout=15000
                    )
                    assert (base / "portable.ap2").exists()
                    passed("Unified File export produces a real portable workspace bundle")

                    # Import retains the original form and a non-authorizing
                    # receipt. The current workspace is never silently changed.
                    before_import = page.locator("#workspace-name").inner_text()
                    imported = base / "imported-control"
                    page.get_by_text("File", exact=True).first.click()
                    page.get_by_role("button", name="Open project copy…", exact=True).click()
                    page.get_by_label("Project file", exact=True).fill(str(base / "portable.ap2"))
                    page.get_by_label("New workspace directory", exact=True).fill(str(imported))
                    page.get_by_role("button", name="Review workspace copy", exact=True).click()
                    page.get_by_role("button", name="Confirm workspace import", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Workspace imported", timeout=30000
                    )
                    expect(page.locator("#dialog-title")).to_have_text("Open project copy")
                    expect(page.get_by_label("New workspace directory", exact=True)).to_have_value(
                        str(imported)
                    )
                    expect(page.locator("#workspace-name")).to_have_text(before_import)
                    assert imported.is_dir()
                    page.keyboard.press("Escape")
                    expect(page.locator("#workspace-import-receipt")).to_be_visible()
                    page.get_by_role("button", name="Close workspace imported", exact=True).click()
                    passed(
                        "GUI workspace import retains the outcome and never implicitly activates the new workspace"
                    )

                    # A complete portable plan uses the actual shared export; it
                    # is not the earlier bounded review. Reconcile against the
                    # two currently attached fixture trees, then save a local
                    # execution file and run it using the ordinary CLI.
                    gui_usability.navigate(page, "2 Plan")
                    page.locator("#plan-select").select_option(complete_index["plan_id"])
                    expect(page.locator("#plan-summary")).to_contain_text("packages")
                    if not page.locator("#plan-analysis").evaluate("node => node.open"):
                        page.locator("#plan-analysis summary").click()
                    portable_plan = base / "gui-portable-plan.jsonl"
                    page.locator("#export-handoff").click()
                    page.get_by_label("New portable plan file", exact=True).fill(str(portable_plan))
                    page.get_by_label("Preservation profile", exact=True).select_option(
                        "logical-files-v1"
                    )
                    page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True).fill("0")
                    page.get_by_role("button", name="Review export", exact=True).click()
                    page.get_by_role(
                        "button", name="Confirm portable plan export", exact=True
                    ).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Portable plan exported:", timeout=30000
                    )
                    portable = handoff.inspect(portable_plan)
                    assert portable["header"]["plan"]["id"] == complete_index["plan_id"]
                    assert (
                        portable["counts"]["packages"]
                        == app.call("packages", {"plan_id": complete_index["plan_id"]})["total"]
                    )
                    assert len(portable["header"]["sources"]) == 2
                    page.get_by_text("File", exact=True).first.click()
                    page.get_by_role(
                        "button", name="Inspect / reconcile portable plan…", exact=True
                    ).first.click()
                    page.get_by_label("Portable handoff file", exact=True).fill(str(portable_plan))
                    page.get_by_role("button", name="Inspect portable file", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        portable["sha256"], timeout=30000
                    )
                    for observation in portable["header"]["sources"]:
                        page.get_by_label(
                            "Current mounted directory for " + observation["snapshot_id"],
                            exact=True,
                        ).fill(observation["root"])
                    page.get_by_label(
                        "Explicitly accept receiving-host ordinary timestamp/mode differences when recorded bytes match",
                        exact=True,
                    ).check()
                    before_plans = {row["id"] for row in app.call("plans")}
                    page.get_by_role(
                        "button", name="Review local reconciliation", exact=True
                    ).click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Review receiving source reconciliation"
                    )
                    page.get_by_role(
                        "button", name="Confirm receiving source reconciliation", exact=True
                    ).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Local plan reconciled:", timeout=30000
                    )
                    local_plan = page.locator("#plan-select").input_value()
                    assert local_plan and local_plan not in before_plans
                    assert (
                        app.call("packages", {"plan_id": local_plan})["total"]
                        == portable["counts"]["packages"]
                    )

                    stage_from_file = base / "gui-handoff-stage"
                    local_intent = base / "gui-local-build.json"
                    page.locator("#open-build").click()
                    page.locator("#build-plan").click()
                    open_disclosure("#dialog-body .build-extras")
                    page.get_by_label("Staging output directory", exact=True).fill(
                        str(stage_from_file)
                    )
                    page.get_by_label("Preservation profile", exact=True).select_option(
                        "logical-files-v1"
                    )
                    page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True).fill("0")
                    page.locator("#dialog-operation-details").click()
                    page.get_by_text("Save execution file…", exact=True).click()
                    page.get_by_label("New execution file path", exact=True).fill(str(local_intent))
                    before_builds = submitted_actions.count("build")
                    page.get_by_role("button", name="Review file export", exact=True).click()
                    page.get_by_role("button", name="Save execution file", exact=True).click()
                    expect(page.locator("#task-inspector")).to_contain_text(
                        "No operation executed.", timeout=30000
                    )
                    assert local_intent.is_file() and not stage_from_file.exists()
                    assert submitted_actions.count("build") == before_builds
                    frozen = intent_files.read(local_intent)
                    assert (
                        frozen["action"] == "build" and frozen["arguments"]["plan_id"] == local_plan
                    )
                    assert "approval" not in frozen["arguments"]
                    page.get_by_role("button", name="Back to form", exact=True).click()
                    page.keyboard.press("Escape")
                    run = subprocess.run(
                        [
                            sys.executable,
                            str(ROOT / "archivist.py"),
                            "--yes",
                            "--quiet",
                            "--json",
                            "invoke",
                            "--intent-file",
                            str(local_intent),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=180,
                    )
                    assert run.returncode == 0, run.stderr
                    assert (stage_from_file / "ARCHIVE.json").is_file()
                    passed(
                        "GUI portable plan export and reconciliation preserves complete membership; saved intent runs only through fresh CLI approval"
                    )

                    # Independent object inventory and recovery of the just-built
                    # set (the source trees are absent during the actual reader).
                    gui_usability.navigate(page, "3 Stage")
                    gui_usability.navigate(page, "Refresh")
                    build_row = page.locator("#build-rows tr").filter(has_text=str(stage_from_file))
                    expect(build_row).to_be_visible(timeout=30000)
                    build_row.locator("summary").click()
                    build_row.get_by_role("button", name="Evidence", exact=True).click()
                    expect(page.locator("#build-evidence")).to_contain_text(str(stage_from_file))
                    expect(page.locator("#dialog")).not_to_be_visible()
                    page.get_by_role("button", name="Close build evidence", exact=True).click()
                    build_row.locator("summary").click()
                    build_row.get_by_role(
                        "button", name="Export complete sealed checksums…", exact=True
                    ).click()
                    checksum_file = base / "gui-complete.sha256"
                    page.get_by_label("New complete checksum file", exact=True).fill(
                        str(checksum_file)
                    )
                    page.get_by_role("button", name="Review checksum export", exact=True).click()
                    page.get_by_role(
                        "button", name="Confirm sealed copy checksum export", exact=True
                    ).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Checksums saved:", timeout=30000
                    )
                    manifest_entries = {}
                    for line in checksum_file.read_text(encoding="ascii").splitlines():
                        sha, relative = line.split("  ", 1)
                        assert (
                            hashlib.sha256((stage_from_file / relative).read_bytes()).hexdigest()
                            == sha
                        )
                        assert relative not in manifest_entries
                        manifest_entries[relative] = sha
                    assert {"ARCHIVE.json", "RESTORE.py", "SHA256SUMS"} <= manifest_entries.keys()
                    source_oracle = {}
                    for observation in portable["header"]["sources"]:
                        root = Path(observation["root"])
                        for file in root.rglob("*"):
                            if file.is_file():
                                relative = (
                                    observation["namespace"]
                                    + "/"
                                    + file.relative_to(root).as_posix()
                                )
                                source_oracle[relative] = hashlib.sha256(
                                    file.read_bytes()
                                ).hexdigest()
                    scratch = base / "gui-handoff-scratch"
                    scratch.mkdir()
                    restored = base / "gui-handoff-restored"
                    source.rename(first_offline)
                    second_source.rename(second_offline)
                    try:
                        run = subprocess.run(
                            [
                                sys.executable,
                                "-I",
                                str(stage_from_file / "RESTORE.py"),
                                str(stage_from_file),
                                "--scratch",
                                str(scratch),
                                "--to",
                                str(restored),
                                "--yes",
                            ],
                            capture_output=True,
                            text=True,
                            timeout=180,
                        )
                        assert run.returncode == 0, run.stderr
                        actual = {
                            f.relative_to(restored).as_posix(): hashlib.sha256(
                                f.read_bytes()
                            ).hexdigest()
                            for f in restored.rglob("*")
                            if f.is_file()
                        }
                        assert actual == source_oracle
                        first_namespace = next(
                            item["namespace"]
                            for item in portable["header"]["sources"]
                            if item["root"] == str(source)
                        )
                        assert (restored / first_namespace / "Empty").is_dir()
                    finally:
                        first_offline.rename(source)
                        second_offline.rename(second_source)
                    passed(
                        "GUI sealed checksum export matches stored objects and the new handoff set independently restores with original source paths absent"
                    )

                    # The Media page owns its actual observation and result;
                    # opening a form or navigating to Activity cannot submit it.
                    gui_usability.navigate(page, "Media")
                    page.locator("#media-image-inspect").click()
                    page.locator("#media-transport-inspector").get_by_label(
                        "Transport image directory", exact=True
                    ).fill(str(image_directory))
                    page.locator("#media-transport-inspector").get_by_role(
                        "button", name="Inspect image", exact=True
                    ).click()
                    expect(page.locator("#media-transport-result")).to_contain_text(
                        "READBACK_VERIFIED", timeout=30000
                    )
                    expect(
                        page.locator("#media-transport-inspector").get_by_label(
                            "Transport image directory", exact=True
                        )
                    ).to_have_value(str(image_directory))
                    expect(page.locator("#dialog")).not_to_be_visible()
                    page.locator("#media-health").click()
                    page.locator("#media-health-panel").get_by_label(
                        "Device path", exact=True
                    ).fill(str(base / "another-nonexistent-device"))
                    page.locator("#media-health-panel").get_by_role(
                        "button", name="Read device health", exact=True
                    ).click()
                    expect(page.locator("#media-health-result")).to_contain_text(
                        "No overall device health verdict", timeout=30000
                    )
                    gui_usability.navigate(page, "1 Source")
                    page.locator("#new-scan").click()
                    page.get_by_label("Source directory", exact=True).fill(str(source))
                    scans_prior = submitted_actions.count("scan")
                    page.locator("#show-activity").click()
                    expect(page.locator("#view-jobs")).to_be_visible()
                    page.get_by_role("button", name="Resume Scan source", exact=True).click()
                    expect(page.get_by_label("Source directory", exact=True)).to_have_value(
                        str(source)
                    )
                    page.keyboard.press("Escape")
                    assert submitted_actions.count("scan") == scans_prior
                    passed(
                        "Media observations retain inputs and results; Activity opens durable Jobs without dropping or submitting the current draft"
                    )
                    assert not errors, errors
                    passed("No JavaScript runtime errors observed in tested workflow")
                    assert page.evaluate("window.__cspViolations.length") == 0
                    page.evaluate(
                        "var s=document.createElement('script'); s.textContent='window.__unexpectedInlineExecution=true'; document.head.appendChild(s);"
                    )
                    assert page.evaluate("window.__unexpectedInlineExecution === undefined")
                    expect(page.locator("html")).to_have_attribute(
                        "data-test-inline-csp", "blocked"
                    )
                    passed("CSP rejects a deliberately injected inline script")
                    context = browser.new_context(java_script_enabled=False)
                    offline_page = context.new_page()
                    offline_page.goto(origin + "/")
                    assert offline_page.locator("#compatibility").is_visible()
                    assert not offline_page.locator("#app-shell").is_visible()
                    assert "command-line interface" in offline_page.locator("noscript").inner_text()
                    context.close()
                    passed("JavaScript-disabled page shows readable recovery and CLI guidance")
                    context = browser.new_context()
                    context.add_init_script("window.fetch=undefined;")
                    limited_page = context.new_page()
                    api_requests = []
                    limited_page.on(
                        "request",
                        lambda request: (
                            api_requests.append(request.url) if "/api/" in request.url else None
                        ),
                    )
                    limited_page.goto(origin + "/", wait_until="networkidle")
                    expect(limited_page.locator("#compatibility-message")).to_contain_text(
                        "Missing capabilities: Fetch", timeout=15000
                    )
                    assert not limited_page.locator("#app-shell").is_visible()
                    assert not api_requests, api_requests
                    context.close()
                    passed("Missing browser capability blocks the app before API submission")
                    other_workspace = base / "other-workspace"
                    Application(
                        other_workspace,
                        workspace_approval=Application.review_workspace(other_workspace)[
                            "approval"
                        ],
                    )
                    previous_generation = page.evaluate("workspaceGeneration")
                    switcher = page.context.new_page()
                    switcher.on("pageerror", lambda e: errors.append(str(e)))
                    if a.force_fallback_dialog:
                        switcher.add_init_script(
                            "HTMLDialogElement.prototype.showModal=undefined; HTMLDialogElement.prototype.close=undefined;"
                        )
                    switcher.goto(origin + "/", wait_until="networkidle")
                    expect(switcher.locator("#app-shell")).to_be_visible()
                    switcher.get_by_text("File", exact=True).first.click()
                    switcher.get_by_role("button", name="Open workspace…", exact=True).click()
                    switcher.get_by_label("Existing workspace directory", exact=True).fill(
                        str(other_workspace)
                    )
                    switcher.get_by_role("button", name="Review workspace", exact=True).click()
                    switcher.get_by_role(
                        "button", name="Approve control workspace", exact=True
                    ).click()
                    expect(switcher.locator("#notice")).to_have_text(
                        "Control workspace opened. Media writes require separate approval."
                    )
                    expect(switcher.locator("#workspace-name")).to_have_text(str(other_workspace))
                    generation_rotated = server.tasks.workspace_generation != previous_generation
                    initiating_tab_refreshed = (
                        switcher.evaluate("workspaceGeneration")
                        == server.tasks.workspace_generation
                    )
                    tasks_before_stale_request = len(server.tasks.list())
                    refused_path = base / "stale-tab-must-not-create"
                    stale = page.evaluate(
                        """async args => {
                          try { return await request('/api/task', {action: 'destination', args}); }
                          catch (error) { return {code: error.code, status: error.status}; }
                        }""",
                        {"path": str(refused_path), "label": "Stale tab must not register"},
                    )
                    stale_task_queued = len(server.tasks.list()) != tasks_before_stale_request
                    destination_created = refused_path.exists()
                    assert stale == {"code": "WORKSPACE_CHANGED", "status": 400}
                    assert generation_rotated and initiating_tab_refreshed
                    assert not stale_task_queued and not destination_created
                    assert server.tasks.app.call("destinations") == []
                    expect(page.locator("#connection-state")).to_have_text(
                        "Confirm workspace · reload"
                    )
                    workspace_binding = {
                        "status": "PASS",
                        "generation_rotated": generation_rotated,
                        "initiating_tab_refreshed": initiating_tab_refreshed,
                        "stale_tab_code": stale["code"],
                        "stale_http_status": stale["status"],
                        "stale_task_queued": stale_task_queued,
                        "unexpected_destination_created": destination_created,
                    }
                    switcher.close()
                    assert not errors, errors
                    passed(
                        "Workspace generation rejects stale-tab writes after another tab switches"
                    )
                    outcome = "PASS"
                except BaseException:
                    try:
                        state = page.evaluate(
                            """() => ({
                              notice: document.getElementById('notice').textContent,
                              dialog: {
                                open: document.getElementById('dialog').hasAttribute('open'),
                                title: document.getElementById('dialog-title').textContent,
                                error: document.getElementById('dialog-error').textContent,
                                submitBusy, dialogVersion,
                                fields: Array.from(document.querySelectorAll('#dialog-body input, #dialog-body select')).slice(0, 24).map(x => ({label: x.getAttribute('aria-label'), value: x.value, valid: x.validity.valid, message: x.validationMessage}))
                              },
                              connection: document.getElementById('connection-state').textContent,
                              destinations: document.getElementById('destination-list').textContent,
                              active: S.active,
                              pendingSubmissions, preferenceFailure,
                              submitted: Array.from(submittedWork.keys()),
                              waiting: Array.from(waitingTasks.keys())
                            })"""
                        )
                        (out / "failure-state.json").write_text(
                            json.dumps({"ui": state, "tasks": server.tasks.list()}, indent=2)
                        )
                        page.screenshot(path=str(out / "failure.png"), full_page=True)
                    except Exception:
                        pass
                    try:
                        page.context.tracing.stop(path=str(out / "failure-trace.zip"))
                    except Exception:
                        pass
                    raise
                else:
                    page.context.tracing.stop()
                browser.close()
        except BaseException as exc:
            failure = {"type": type(exc).__name__, "message": str(exc)[:8000]}
            if browser_version is None:
                outcome = "BLOCKED"
            if "page" in locals():
                try:
                    page.screenshot(path=str(out / "failure.png"), full_page=True)
                except Exception:
                    pass
            raise
        finally:
            app.release_preferences.set()
            app.release_scan.set()
            delivery_faults.release.set()
            try:
                server.shutdown()
                server.server_close()
                server.tasks.close()
                thread.join()
            finally:
                if previous_config is None:
                    os.environ.pop("ARCHIVIST_CONFIG_HOME", None)
                else:
                    os.environ["ARCHIVIST_CONFIG_HOME"] = previous_config
            method = "Native localhost navigation with actual assets and server headers; synthetic sources. Browser sandbox enabled. Only completed checks are recorded."
            (out / "gui-validation.json").write_text(
                json.dumps(
                    {
                        "source_commit": source_commit,
                        "source_dirty": source_dirty,
                        "screenshots": screenshots,
                        "product_version": __version__,
                        "status": outcome,
                        "browser": a.browser,
                        "browser_version": browser_version,
                        "playwright_version": importlib.metadata.version("playwright"),
                        "python": platform.python_version(),
                        "platform": platform_description(),
                        "forced_dialog_fallback": a.force_fallback_dialog,
                        "parity_percent": a.parity_percent,
                        "user_xattrs_requested": a.user_xattrs,
                        "mixed_zip_requested": a.mixed_zip,
                        "mixed_seven_requested": a.mixed_seven,
                        "preference_ordering": preference_ordering,
                        "workspace_binding": workspace_binding,
                        "workspace_permission_workflow": workspace_permission_workflow,
                        "usability_workflow": usability_workflow,
                        "operation_details_workflow": operation_details_workflow,
                        "multi_source_staging": multi_source_staging,
                        "staging_reconnect": staging_reconnect,
                        "media_copy_handoff": media_copy_handoff,
                        "settings_workflow": settings_workflow,
                        "durable_jobs_workflow": durable_jobs_workflow,
                        "source_observation_workflow": source_observation_workflow,
                        "staging_pool_workflow": staging_pool_workflow,
                        "collection_restore_workflow": collection_restore_workflow,
                        "mixed_media_workflow": mixed_media_workflow,
                        "external_artifacts_workflow": external_artifacts_workflow,
                        "media_attachment_workflow": media_attachment_workflow,
                        "transport_workflow": transport_workflow,
                        "native_controls_workflow": native_controls_workflow,
                        "retention_workflow": retention_workflow,
                        "live_jobs_workflow": live_jobs_workflow,
                        "request_recovery_workflow": request_recovery_workflow,
                        "diagnostics_workflow": diagnostics_workflow,
                        "native_metadata_workflow": native_metadata_workflow,
                        "ltfs_lifecycle_workflow": ltfs_lifecycle_workflow,
                        "archive_fleet_workflow": archive_fleet_workflow,
                        "history_maintenance_workflow": history_maintenance_workflow,
                        "failure": failure,
                        "checks": records,
                        "count": len(records),
                        "method": method,
                        "javascript_errors": errors if "errors" in locals() else [],
                    },
                    indent=2,
                )
            )


if __name__ == "__main__":
    main()
