"""Replay retained RAM planning with real Chromium. Usage: python ram_desktop.py NEW_SCREENSHOT_DIRECTORY."""

import gzip
import json
import os
import sqlite3
import sys
import threading
import tempfile

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from archivist.application import Application
from archivist.web import make_server
from playwright.sync_api import sync_playwright, expect

work = Path(sys.argv[1]).resolve()
work.mkdir()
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
    app = Application(ctrl, workspace_approval=Application.review_workspace(ctrl)["approval"])
    server = make_server(app, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"],
                chromium_sandbox=True,
            )
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.set_default_timeout(20000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle")
            try:
                page.locator("#survey-source").click()
                page.get_by_label("Folder to survey", exact=True).fill(str(root))
                page.get_by_label("Count bytes by file family and size", exact=True).uncheck()
                report = base / "tree.jsonl.gz"
                page.get_by_label("New summary file (optional)", exact=True).fill(str(report))
                page.screenshot(path=work / "depth-options.png")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text(report.name)
                assert not report.exists()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Survey results")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                with gzip.open(report, "rt") as stream:
                    rows = [json.loads(line) for line in stream]
                assert rows[-1]["totals"]["files"] == 4 and "groups" not in rows[-1]["totals"]
                page.screenshot(path=work / "depth-report.png")
                print("survey PASS")
                page.locator("#dialog-close").click()
                page.locator("#trial-source").click()
                page.get_by_label("Folder to plan", exact=True).fill(str(root))
                page.get_by_label("Prefer grouping at depth", exact=True).fill("16")
                page.get_by_label("Target flexibility · %", exact=True).fill("10")
                page.screenshot(path=work / "ram-controls.png")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("RAM plan results")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                page.screenshot(path=work / "ram-result.png")
                print("ram-plan PASS")
                root.rename(base / "offline")
                page.get_by_role("button", name="Adjust grouping…").click()
                assert page.get_by_label("Target flexibility · %", exact=True).input_value() == "10"
                page.get_by_label("Prefer grouping at depth", exact=True).fill("4")
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text("2 proposal")
                page.get_by_role("button", name="Survey RAM scan…").click()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text("Survey results")
                expect(page.locator("#dialog-body")).to_contain_text("4 files")
                page.locator("#dialog-close").click()
                page.locator("#trial-source").click()
                expect(page.locator("#dialog-body")).to_contain_text("2 proposal")
                page.get_by_role("button", name="Save project…").click()
                page.get_by_label("New RAM project file", exact=True).fill(str(base / "saved.ap20"))
                if callable(getattr(sqlite3.Connection, "serialize", None)):
                    page.get_by_label(
                        "Use extra RAM to avoid an uncompressed scratch database", exact=True
                    ).check()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-body")).to_contain_text("saved.ap20")
                assert not (base / "saved.ap20").exists()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog-title")).to_have_text(
                    "RAM plan results", timeout=18000
                )
                assert (base / "saved.ap20").is_file()
                page.screenshot(path=work / "ram-saved.png")
                page.get_by_role("button", name="Discard RAM project…").click()
                page.locator("#dialog-submit").click()
                expect(page.locator("#dialog")).not_to_be_visible()
                assert not app.call("ram_current")["retained"]
                print("offline replan, survey, save and discard PASS")
                assert not errors
            except Exception:
                print(page.locator("body").inner_text()[-1100:])
                raise
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.tasks.close()
        server.server_close()
