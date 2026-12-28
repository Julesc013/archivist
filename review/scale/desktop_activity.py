"""Pause a disposable disk copy at a real byte counter and interrupt browser delivery."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from approval_helpers import approved_arguments, approved_call, reviewed_app
from archivist.progress import Progress
from archivist.web import make_server


def exercise(base, captures, browser):
    source = base / "Concerts"
    source.mkdir()
    (source / "recording.wav").write_bytes(bytes(range(256)) * 65536)
    app = reviewed_app(base / "Archive project")
    scan = approved_call(app, "scan", {"root": str(source)})
    plan = approved_call(
        app, "plan", {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
    )
    build = approved_call(app, "build", {"plan_id": plan["id"], "output": str(base / "Stage")})
    disk = approved_call(app, "destination", {"path": str(base / "Replica"), "label": "Test disk"})
    args = approved_arguments(app, "copy", {"destination": disk["id"], "bundle": build["path"]})
    server = make_server(app, 0)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    hold = threading.Event()
    entered = threading.Event()
    advance = Progress.advance

    def checkpoint(progress, n, path=""):
        advance(progress, n, path)
        if progress.name == "Copy archive object" and progress.done == 6 * 1024**2:
            entered.set()
            if not hold.wait(45):
                raise RuntimeError("Browser did not release the copy")

    page = browser.new_page(viewport={"width": 1280, "height": 820})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(12000)
    try:
        page.goto(f"http://127.0.0.1:{server.server_port}/#view=copy")
        expect(page.locator("#connection-state")).to_have_text("Service running")
        with patch.object(Progress, "advance", checkpoint):
            job = server.tasks.submit("copy", args)
            try:
                assert entered.wait(15), server.tasks.list(job)[0].get("error")
                expect(page.locator("#task-phase")).to_contain_text("Copying")
                expect(page.locator("#task-progress")).to_have_js_property("value", 6 * 1024**2)
                expect(page.locator("#pause-task")).to_be_enabled()
                expect(page.locator("#cancel-task")).to_be_enabled()
                page.screenshot(path=captures / "copy.png")
                page.set_viewport_size({"width": 390, "height": 844})
                page.screenshot(path=captures / "copy-narrow.png")
                for control in ("pause-task", "cancel-task", "show-activity"):
                    expect(page.locator("#" + control)).to_be_in_viewport()
                # The selected set now has a direct control above the history.
                # Check its hit target too. The fixed activity bar can cover it.
                destination = page.locator("#stage-choice")
                expect(destination).to_be_in_viewport(ratio=1)
                destination.click(trial=True)
                history = page.locator("#build-rows .primary")
                history.scroll_into_view_if_needed()
                expect(history).to_be_in_viewport(ratio=1)
                history.click(trial=True)
                assert page.locator("#build-rows").evaluate(
                    "node => node.scrollWidth <= node.clientWidth + 1"
                )
                page.set_viewport_size({"width": 1280, "height": 820})
                pause = page.locator("#pause-task")
                pause.focus()
                page.context.set_offline(True)
                expect(page.locator("#connection-state")).to_have_text(
                    "Disconnected · reconnecting"
                )
                expect(page.locator("#task-phase")).to_have_text("Activity unknown")
                expect(page.locator("#task-progress")).to_be_hidden()
                expect(pause).to_be_disabled()
                expect(page.locator("#activity-bar")).to_be_focused()
                page.screenshot(path=captures / "disconnected.png")
                page.context.set_offline(False)
                expect(page.locator("#connection-state")).to_have_text("Service running")
                expect(pause).to_be_focused()
                expect(page.locator("#task-phase")).to_contain_text("Copying")
                expect(page.locator("#task-progress")).to_have_js_property("value", 6 * 1024**2)
                page.locator("#show-activity").click()
                expect(page.locator("#job-details")).to_contain_text(job)
                page.screenshot(path=captures / "job.png")
            finally:
                hold.set()
        expect(page.locator("#task-phase")).to_have_text("Copy · complete", timeout=30000)
        expect(page.locator("#task-progress")).to_be_hidden()
        expect(page.locator("#job-title")).to_contain_text("complete")
        expect(page.locator("#job-snapshot")).to_contain_text("The job changed")
        page.locator("#job-refresh").click()
        expect(page.locator("#job-attempts")).to_contain_text("COMPLETE")
        expect(page.locator("#job-snapshot")).to_be_hidden()
        results = [row for row in server.tasks.list() if row["action"] == "copy"]
        assert [row["id"] for row in results] == [job]
        record = server.tasks.list(job)[0]
        assert record["state"] == "COMPLETE" and record["result"]["state"] == "COPY_READBACK"
        assert not errors, errors
        print(
            "PASS: one copy, disconnected and reconnected at 6 MiB, independent readback completed"
        )
    finally:
        hold.set()
        page.close()
        server.shutdown()
        worker.join()
        server.tasks.close()
        server.server_close()


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir()
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(Path(folder) / "config")
        chromium = pw.chromium.launch(
            executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
        )
        try:
            exercise(Path(folder).resolve(), output, chromium)
        finally:
            chromium.close()
