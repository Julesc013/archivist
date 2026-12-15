"""Run a disposable Linux browser / CLI parity check. Only generated sources."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from approval_helpers import reviewed_app
from archivist.web import make_server
from archivist.progress import Progress


@contextmanager
def service(app):
    server = make_server(app, 0)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield "http://127.0.0.1:%d/" % server.server_port
    finally:
        server.shutdown()
        server.server_close()
        server.tasks.close()
        worker.join(5)


def check(page, base, app, out):
    source = base / "Operator's files"
    for name, amount in [
        ("Photos/scan.tif", 1500000),
        ("Projects/report.pdf", 1400000),
        ("Notes/draft.txt", 130000),
        ("list.csv", 50000),
    ]:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([len(name)]) * amount)

    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    def fill(label, value):
        page.get_by_label(label, exact=True).fill(str(value))

    def shot(name):
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.screenshot(path=out / (name + ".png"))

    page.locator("#new-scan").wait_for()
    shot("start")
    first = page.locator(".workflow button").first
    height = first.bounding_box()["height"]
    page.locator(".workflow .operation-chooser > button").click()
    assert first.bounding_box()["height"] == height
    page.locator(".workflow .operation-chooser > button").click()
    page.locator("#new-scan").click()
    fill("Source directory", source)
    fill("Label (optional)", "Workshop disk")
    # A partially hidden disclosure still satisfies a normal visibility check.
    options = page.get_by_text("Advanced source and acquisition options", exact=True)
    expect(options).to_be_visible()
    assert options.evaluate(
        """el => {
            const area = el.closest('.dialog-content').getBoundingClientRect();
            const rect = el.getBoundingClientRect();
            return rect.top >= area.top && rect.bottom <= area.bottom;
        }"""
    ), "Advanced scan options are clipped above the action row"
    shot("scan")
    click("Scan")
    page.locator(".review-command summary").first.click()
    command = page.locator(".review-command code").first.text_content()
    assert shlex.split(command)[0] == sys.executable
    assert "--yes" not in shlex.split(command)
    assert not app.call("scans")
    shot("review")
    # Hold a real checkpoint long enough for the poller to see the live job.
    # No injected file sizes, simulated completion or altered result.
    release = threading.Event()
    update = Progress.update

    def checkpoint(progress, done, path=""):
        update(progress, done, path)
        if progress.name == "Scan" and done == 6:
            progress.emit(True)
            if not release.wait(40):
                raise TimeoutError("No browser acknowledgement of the scan checkpoint")

    with patch.object(Progress, "update", checkpoint):
        try:
            click("Confirm scan")
            expect(page.locator("#scan-live-total")).to_contain_text(
                "files observed", timeout=25000
            )
            expect(page.locator("#task-progress")).to_be_visible()
            assert page.locator("#task-progress").get_attribute("value") is None
            shot("running")
        finally:
            release.set()
    expect(page.locator("#tree-rows tr")).to_have_count(4, timeout=30000)
    expect(page.locator("#scan-live")).to_be_hidden()
    expect(page.locator("#task-progress")).to_be_hidden()
    shot("source")
    page.locator("#use-plan").click()
    for name, value in [
        ("Minimum goal · GB", "0.001"),
        ("Target · GB", "0.002"),
        ("Maximum · GB", "0.0025"),
    ]:
        fill(name, value)
    expect(page.get_by_label("Encoding", exact=True)).to_have_value("none")
    click("Create plan")
    click("Confirm plan")
    expect(page.locator("#package-rows tr")).to_have_count(3, timeout=30000)
    page.locator("#plan-space .storage-segment").first.click()
    expect(page.locator("#member-rows tr").first).to_be_visible()
    expect(page.locator("#package-rows input").first).to_be_hidden()
    page.locator("#edit-groups").click()
    page.locator("#package-rows input").first.check()
    page.locator("#edit-groups").click()
    expect(page.locator("#package-rows input").first).not_to_be_checked()
    for w, h in ((1366, 768), (830, 860), (390, 780), (320, 640)):
        page.set_viewport_size({"width": w, "height": h})
        shot("plan-" + str(w))
    page.set_viewport_size({"width": 1366, "height": 768})
    page.locator("#open-build").click()
    fill("Staging output directory", source / "bad-target")
    click("Review build")
    expect(page.locator("#dialog-error")).not_to_be_empty(timeout=30000)
    assert not (source / "bad-target").exists()
    page.locator("#dialog-operation-details").click()
    expect(page.locator("#task-inspector .operation-command code")).to_contain_text("invoke")
    shot("overlap")
    click("Back to form")
    page.locator("#dialog-close").click()
    page.locator("[data-view=sources]").click()
    page.locator("#new-scan").click()
    fill("Source directory", base / "disconnected")
    click("Scan")
    click("Confirm scan")
    expect(page.locator("#scan-summary")).to_contain_text("did not complete", timeout=30000)
    expect(page.locator("#tree-rows tr")).to_have_count(0)
    expect(page.locator("#use-plan")).to_be_disabled()
    shot("failed")
    page.locator("#retry-scan").click()
    expect(page.get_by_label("Source directory", exact=True)).to_have_value(
        str(base / "disconnected")
    )
    fill("Source directory", source)
    click("Scan")
    click("Confirm scan")
    expect(page.locator("#tree-rows tr")).to_have_count(4, timeout=30000)
    expect(page.locator("#use-plan")).to_be_enabled()
    return command


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--executable")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    if sys.platform != "linux":
        raise SystemExit("Linux POSIX shell exercise only")
    with tempfile.TemporaryDirectory(prefix="archivist-rehearsal-") as folder:
        base = Path(folder)
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
        app = reviewed_app(base / "workspace")
        errors = []
        with service(app) as url, sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=args.executable, chromium_sandbox=True)
            page = browser.new_page(
                viewport={"width": 1366, "height": 768}, color_scheme="dark", has_touch=True
            )
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(15000)
            page.goto(url)
            try:
                command = check(page, base, app, args.out)
            except BaseException:
                page.screenshot(path=args.out / "failure.png")
                print(page.locator("#notice").text_content(), errors)
                raise
            browser.close()
        assert not errors, errors
        # Exercise the rendered shell quoting in a new process. Only our own
        # disposable path and the exact expected local launcher may be used.
        argv = shlex.split(command)
        assert argv[:4] == [sys.executable, str(ROOT / "archivist.py"), "invoke", "--intent-json"]
        assert len(argv) == 5 and json.loads(argv[-1])["action"] == "scan"
        assert command == shlex.join(argv)
        expected = app.call("scans")
        refused = subprocess.run(
            ["sh", "-c", command],
            cwd=base,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=45,
        )
        assert refused.returncode and app.call("scans") == expected
        approved = subprocess.run(
            ["sh", "-c", command + " --yes"],
            cwd=base,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=45,
        )
        assert approved.returncode == 0, approved.stderr
        rows = app.call("scans")
        assert len(rows) == len(expected) + 1
        assert rows[0]["fingerprint"] == expected[0]["fingerprint"]
        print(
            "PASS",
            browser.version,
            "CLI refusal and approved parity, overlap, scan failure, viewport checks",
        )


if __name__ == "__main__":
    main()
