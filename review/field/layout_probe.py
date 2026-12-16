"""Measure RC1's real workflow with an open chooser, draft and report.

Requires developer Playwright and Chromium. Run from the checkout being measured.
Prints observations rather than treating any observed regression as a pass.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from field_probe import fixture, report
from archivist.web import make_server


MEASURE = """() => {
    const box = s => document.querySelector(s).getBoundingClientRect();
    const height = s => Math.round(box(s).height);
    const view = box('main'), notice = box('#notice-bar'), bar = box('.workflow');
    return {width: innerWidth, height: innerHeight, nav: Math.round(bar.height),
            planTab: height('[data-view=plan]'), main: Math.round(view.height),
            draft: height('#task-drafts'), notice: height('#notice-bar'),
            scroll: Math.round(document.documentElement.scrollWidth),
            mainTop: Math.round(view.top), noticeBottom: Math.round(notice.bottom),
            planHeadingTop: Math.round(box('#view-plan h1').top)};
}"""


def inspect(page, plan):
    page.locator('[data-view="media"]').click()
    page.locator("#media-register").click()
    page.get_by_label("Label", exact=True).fill("Demo")
    page.locator('[data-view="plan"]').click()
    page.locator("#plan-select").select_option(plan["id"])
    page.locator("#plan-analysis > summary").click()
    page.locator("#review-plan").click()
    expect(page.locator("#plan-report")).to_contain_text("Plan review")
    page.locator("#plan-analysis > summary").click()
    page.locator("#package-rows [data-select=P000005]").click()
    expect(page.locator("#package-name")).to_have_text("P000005")
    expect(page.locator("#task-drafts")).to_be_visible()
    expect(page.locator("#notice-bar")).to_be_visible()
    control = page.locator(".workflow .operation-chooser > button")
    for width, height in [
        (1440, 900),
        (1280, 720),
        (1366, 768),
        (1024, 768),
        (960, 540),
        (1600, 900),
        (1920, 1080),
        (320, 640),
    ]:
        page.set_viewport_size({"width": width, "height": height})
        report("closed", **page.evaluate(MEASURE))
        control.click()
        expect(control).to_have_attribute("aria-expanded", "true")
        report("open", **page.evaluate(MEASURE))
        control.click()
        expect(control).to_have_attribute("aria-expanded", "false")


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        app, plan = fixture(Path(tmp))
        server = make_server(app, 0)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
            report("browser", version=browser.version)
            page = browser.new_page(viewport={"width": 1440, "height": 900}, color_scheme="dark")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(10000)
            page.goto(f"http://127.0.0.1:{server.server_port}", wait_until="networkidle")
            inspect(page, plan)
            browser.close()
            if errors:
                raise RuntimeError(errors)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    main()
