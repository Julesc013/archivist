"""Replay retained RAM planning with real Chromium from a checkout or portable kit."""

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import threading
import tempfile

from pathlib import Path
from playwright.sync_api import sync_playwright, expect

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("screenshots", type=Path, help="New directory for screenshots")
parser.add_argument("--kit", type=Path, default=Path(__file__).resolve().parents[2])
args = parser.parse_args()
kit = args.kit.resolve(strict=True)
if not (kit / "archivist.py").is_file():
    parser.error("Expected the extracted directory containing archivist.py")
work = args.screenshots.resolve()
work.mkdir()


def open_service(ctrl):
    # Import only after selecting the build under test.
    sys.path.insert(0, str(kit))
    from archivist import __commit__
    from archivist.application import Application
    from archivist.web import make_server

    print("Kit", kit, __commit__)
    instance = Application(ctrl, workspace_approval=Application.review_workspace(ctrl)["approval"])
    return instance, make_server(instance, 0)


def check_offline_editor(page):
    """Exercise the same package table while the original folder is absent."""
    page.get_by_role("button", name="Edit on Plan", exact=True).click()
    expect(page.locator("#plan-select")).to_be_focused()
    expect(page.locator("#open-build")).to_be_hidden()
    expect(page.locator("#plan-next")).to_contain_text("Editing in memory")
    expect(page.locator("#plan-summary")).to_contain_text("4 files")
    data = page.locator("#package-rows tr").filter(has=page.locator("input:enabled")).first
    data.press("Enter")
    expect(page.locator("#member-rows tr").first).to_be_visible()
    page.locator("#sample-codec").click()
    expect(page.locator("#sample-panel")).to_contain_text("projected")
    expect(page.get_by_role("button", name="Review sample")).to_be_visible()
    page.screenshot(path=work / "temporary-estimate.png")
    for button in ("Lock group", "Unlock group"):
        if page.locator("#edit-groups").get_attribute("aria-pressed") != "true":
            page.get_by_role("button", name="Edit groups", exact=True).click()
        data.press("Enter")
        page.get_by_role("button", name=button, exact=True).click()
        expect(page.locator("#dialog-body")).to_contain_text("Apply revision in memory")
        page.get_by_role("button", name="Confirm revision", exact=True).click()
        expect(page.locator("#plan-revision-note")).to_contain_text("Revision of")
        if button == "Lock group":
            expect(data).to_contain_text("Locked")
            page.get_by_role("button", name="Compare changes", exact=True).click()
            expect(page.locator("#dialog-body")).to_contain_text("Locked")
            page.keyboard.press("Escape")
        else:
            expect(data).not_to_contain_text("Locked")
    expect(page.locator("#plan-select")).to_have_value(re.compile("^ram:"))
    page.locator("#plan-open-ram").click()
    expect(page.locator("#dialog-body")).to_contain_text("5 proposals")
    page.keyboard.press("Escape")
    print("offline package inspector, forecast, lock, comparison and unlock PASS")


with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    root = base / "Films"
    for name, sz in [
        ("index.csv", 9234),
        ("photos/a/b.jpg", 3931),
        ("E/show/video.mkv", 130000),
        ("E/show/clip.txt", 2450),
    ]:
        f = root / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(b"x" * sz)
    ctrl = base / "control"
    app, server = open_service(ctrl)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"],
                chromium_sandbox=True,
            )
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            page = context.new_page()
            page.set_default_timeout(20000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle")
            try:
                status = page.locator("#ram-project")
                expect(page.locator("#connection-state")).to_have_text("Service running")
                expect(status).to_be_hidden()
                page.screenshot(path=work / "home.png")
                for width in (320, 390, 700, 830, 1024, 1280):
                    page.set_viewport_size({"width": width, "height": 860})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                        width
                    )
                    expect(page.locator("#connection-state")).to_be_visible()
                    if width == 390:
                        page.screenshot(path=work / "home-narrow.png")

                def temporary():
                    page.locator("#new-scan").click()
                    page.get_by_label("Source directory", exact=True).fill(str(root))
                    page.get_by_label("Keep scan in", exact=True).select_option("memory")
                    expect(page.locator("#dialog-submit")).to_have_text("Scan and plan")

                page.locator("#new-scan").click()
                page.get_by_label("Source directory", exact=True).fill(str(root))
                page.screenshot(path=work / "scan.png")
                page.get_by_role("button", name="Folder sizes only…").click()
                expect(page.get_by_label("Folder to summarise", exact=True)).to_have_value(
                    str(root)
                )
                page.get_by_label("Count bytes by file family and size", exact=True).uncheck()
                report = base / "tree.jsonl.gz"
                page.get_by_label("New summary file (optional)", exact=True).fill(str(report))
                page.screenshot(path=work / "depth-options.png")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text(report.name)
                assert not report.exists()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Folder summary")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                with gzip.open(report, "rt") as stream:
                    rows = [json.loads(line) for line in stream]
                assert rows[-1]["totals"]["files"] == 4 and "groups" not in rows[-1]["totals"]
                page.screenshot(path=work / "depth-report.png")
                print("survey PASS")
                page.locator("#dialog-close").click()
                page.get_by_role("button", name="Resume Scan source").click()
                expect(page.get_by_label("Source directory", exact=True)).to_have_value(str(root))
                page.get_by_label("Keep scan in", exact=True).select_option("memory")
                page.get_by_text("Archive settings", exact=True).click()
                expect(page.get_by_label("After planning", exact=True)).to_have_value("keep")
                expect(page.get_by_label("New project file", exact=True)).to_be_hidden()
                page.get_by_text("Size limits and folder grouping", exact=True).click()
                page.get_by_label("Prefer grouping at depth", exact=True).fill("16")
                for label in ("Minimum goal · GB", "Target · GB", "Maximum · GB"):
                    expect(page.get_by_label(label, exact=True)).to_have_value("")
                page.get_by_label("Flexibility · %", exact=True).fill("15")
                page.screenshot(path=work / "ram-controls.png")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("RAM plan results")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                page.screenshot(path=work / "ram-result.png")
                page.context.set_offline(True)
                expect(page.locator("#connection-state")).to_have_text(
                    "Disconnected · reconnecting"
                )
                expect(status).to_be_disabled()
                expect(page.locator("#ram-actions")).to_be_hidden()
                expect(page.locator("#ram-changed")).to_contain_text("Reconnect")
                expect(page.locator("#plan-open-ram")).to_be_disabled()
                page.context.set_offline(False)
                expect(page.locator("#ram-actions")).to_be_visible()
                expect(status).to_be_enabled()
                print("ram-plan PASS")
                expect(status).to_have_text("RAM · Unsaved")
                page.keyboard.press("Escape")
                page.reload()
                expect(status).to_have_text("RAM · Unsaved")
                page.locator("#appearance").click()
                page.set_viewport_size({"width": 390, "height": 844})
                expect(status).to_be_visible()
                page.screenshot(path=work / "ram-narrow.png")
                page.set_viewport_size({"width": 1280, "height": 860})
                page.locator("[data-view=plan]").click()
                expect(page.locator("#plan-open-ram")).to_be_visible()
                page.locator("#file-menu summary").click()
                page.locator("[data-file=quit]").click()
                expect(page.locator("#dialog-title")).to_have_text("RAM project open")
                assert not server.tasks.closed
                page.screenshot(path=work / "quit-protected.png")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("RAM plan results")
                page.locator("#appearance").click()
                page.get_by_role("button", name="Edit on Plan", exact=True).click()
                # Automatic sizing gives the video its own archive. Measure only
                # the smaller members, independent of the package sort order.
                data = page.locator("#package-rows tr").filter(has=page.locator("input:enabled"))
                expect(data).to_have_count(2)
                data.filter(has_not=page.get_by_text("E/show", exact=True)).press("Enter")
                members = page.locator("#member-rows")
                for name in ("index.csv", "b.jpg", "clip.txt"):
                    expect(members).to_contain_text(name)
                expect(members).not_to_contain_text("video.mkv")
                page.locator("#sample-codec").click()
                expect(page.locator("#sample-panel")).to_contain_text("No source read")
                page.get_by_role("button", name="Review sample").click()
                expect(page.locator("#dialog-body")).to_contain_text("temporary project")
                expect(page.locator("#dialog-body")).to_contain_text("15,615 bytes")
                page.locator("#dialog-submit").click()
                expect(page.locator("#sample-results")).to_contain_text("Whole package")
                expect(page.locator("#plan-select")).to_have_value(re.compile("^ram:"))
                expect(page.locator("#sample-results h3").first).to_be_in_viewport()
                page.screenshot(path=work / "temporary-measured.png")
                root.rename(base / "offline")
                page.locator("#sample-codec").click()
                expect(page.locator("#sample-panel")).to_contain_text("Whole package measured")
                print("RAM measurement, reviewed original read and offline forecast PASS")
                status.click()
                page.get_by_role("button", name="Adjust grouping…").click()
                expect(page.get_by_label("Flexibility · %", exact=True)).to_have_value("15")
                page.get_by_label("Prefer grouping at depth", exact=True).fill("4")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text("2 proposal")
                page.locator("#dialog-body").get_by_text(
                    "Size, time and tape estimates", exact=True
                ).click()
                expect(page.locator("#ram-summary .forecast-panel")).to_contain_text(
                    "Estimates from Linux"
                )
                page.screenshot(path=work / "forecast.png")
                page.get_by_role("button", name="Folder summary…").click()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Folder summary")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                page.locator("#dialog-close").click()
                status.click()
                expect(page.locator("#dialog-body")).to_contain_text("2 proposal")
                page.get_by_role("button", name="Save project…").click()
                page.get_by_label("New RAM project file", exact=True).fill(str(base / "saved.ap2"))
                if callable(getattr(sqlite3.Connection, "serialize", None)):
                    page.get_by_label(
                        "Use extra RAM to avoid an uncompressed scratch database", exact=True
                    ).check()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text("saved.ap2")
                expect(page.locator("#dialog-body")).to_contain_text(
                    "The compressed project needs separate space."
                )
                assert not (base / "saved.ap2").exists()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text(
                    "RAM plan results", timeout=18000
                )
                assert (base / "saved.ap2").is_file()
                expect(status).to_have_text("RAM · Copy saved")
                page.screenshot(path=work / "ram-saved.png")
                page.get_by_role("button", name="Continue on disk…").click()
                expect(page.get_by_label("Project file", exact=True)).to_have_count(0)
                page.keyboard.press("Escape")
                # A second tab changes the project. Neither the previous save
                # nor its discard button can describe this new proposal.
                status.click()
                expect(page.locator("#ram-summary")).to_be_visible()
                other = page.context.new_page()
                other.goto(page.url)
                other.locator("#ram-project").click()
                other.get_by_role("button", name="Adjust grouping…").click()
                other.locator("#dialog-submit").click()
                expect(other.locator("#dialog-body")).to_contain_text("3 proposals")
                expect(status).to_have_text("RAM · Unsaved")
                expect(page.locator("#ram-changed")).to_be_visible()
                expect(page.locator("#ram-actions")).to_be_hidden()
                other.close()
                status.click()
                check_offline_editor(page)
                status.click()
                page.get_by_role("button", name="Discard RAM project…").click()
                expect(page.locator("#dialog-cancel")).to_be_focused()
                page.keyboard.press("Escape")
                assert app.call("ram_current")["retained"]
                status.click()
                page.get_by_role("button", name="Discard RAM project…").click()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog")).not_to_be_visible()
                expect(status).to_be_hidden()
                assert not app.call("ram_current")["retained"]
                assert (base / "saved.ap2").is_file()
                print("offline replan, survey, save, stale tab and discard PASS")
                (base / "offline").rename(root)
                page.locator("[data-view=sources]").click()
                for mode in ("preview", "save"):
                    temporary()
                    page.get_by_text("Memory and save options", exact=True).click()
                    page.get_by_label("After planning", exact=True).select_option(mode)
                    if mode == "save":
                        direct = base / "direct.ap2"
                        proposed = page.get_by_label("New project file", exact=True)
                        suggested = Path(proposed.input_value())
                        assert suggested.parent == ctrl.parent and suggested.suffix == ".ap2"
                        assert not suggested.exists()
                        proposed.fill("")
                        page.locator("#dialog-submit").click()
                        expect(page.locator("#dialog-error")).to_contain_text("Choose a new file")
                        page.get_by_label("New project file", exact=True).fill(str(direct))
                        page.locator("#dialog-submit").click()
                        expect(page.locator("#dialog-title")).to_have_text(
                            "Review RAM project save"
                        )
                        assert not direct.exists()
                    page.locator("#dialog-submit").click()
                    expect(page.locator("#dialog-title")).to_have_text("RAM plan results")
                    expect(status).to_be_hidden()
                    assert not app.call("ram_current")["retained"]
                    if mode == "save":
                        assert direct.exists()
                    page.keyboard.press("Escape")
                temporary()
                page.locator("#dialog-submit").click()
                page.get_by_role("button", name="Continue on disk…").click()
                root.rename(base / "offline")
                destination = base / "Opened project"
                page.get_by_label("New workspace directory", exact=True).fill(str(destination))
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Review workspace import")
                assert not destination.exists()
                page.screenshot(path=work / "continued-review.png")
                page.locator("#dialog-submit").click()
                page.locator("#dialog-body").get_by_role(
                    "button", name="Review imported workspace"
                ).click()
                expect(page.locator("#dialog-submit")).to_have_text("Close project and review")
                assert app.call("ram_current")["retained"]
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Review control workspace")
                assert server.tasks.app.workspace == ctrl
                page.locator("#dialog-submit").click()
                expect(page.locator("#workspace-name")).to_have_text(str(destination))
                expect(status).to_be_hidden()
                assert len(server.tasks.app.call("plans")) == 1
                assert not (base / "switch.ap2").exists()
                page.locator("[data-view=sources]").click()
                page.locator("#scan-list button").first.click()
                page.locator("#survey-source").click()
                expect(page.get_by_label("Folder to summarise", exact=True)).to_have_count(0)
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                page.keyboard.press("Escape")
                print("direct offline workspace copy, switch and recorded summary PASS")
                page.locator("#file-menu summary").click()
                page.locator("[data-file=quit]").click()
                page.locator("#dialog-submit").click()
                expect(page.locator("#service-title")).to_be_focused()
                expect(page.locator("#app-shell")).to_be_hidden()
                page.screenshot(path=work / "stopped.png")
                assert server.tasks.closed
                print("preview, immediate save and service shutdown PASS")
                assert not errors
            except Exception:
                page.screenshot(path=work / "error.png")
                print(page.locator("body").inner_text()[-1100:])
                raise
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.tasks.close()
        server.server_close()
