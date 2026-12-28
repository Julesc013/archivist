"""Start a checked portable ZIP and exercise its visible, narrow control surface."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

from archivist import __commit__, __version__
from scripts import browser_zoom, portable_resources
from scripts.build_release import DEFAULT_EPOCH, build
from scripts.check_release import check_installer, extract_verified, sha256
from scripts.release_support import BETA1_ZIP


def stop_failed_launch(child):
    """Reap only this test's launcher and its service after a failed assertion."""
    if child.poll() is not None:
        return
    if sys.platform == "win32":
        # GUI.cmd starts an interpreter through a command shell. Terminating
        # just the shell leaves Python holding the disposable workspace lock.
        try:
            subprocess.run(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
                    "/PID",
                    str(child.pid),
                    "/T",
                    "/F",
                ],
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if child.poll() is None:
        child.terminate()
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


@contextmanager
def launch(root, work):
    """Use the platform launcher outside its own directory with no repository imports."""
    launcher = {"win32": "GUI.cmd", "darwin": "GUI.command"}.get(sys.platform, "GUI.sh")
    env = os.environ.copy()
    for name in ("PYTHONPATH", "ARCHIVIST_WORKSPACE"):
        env.pop(name, None)
    env.update(
        ARCHIVIST_CONFIG_HOME=str(work / "config"),
        ARCHIVIST_PYTHON=sys.executable,
        PYTHONUTF8="1",
    )
    if sys.platform == "win32":
        # A Windows default needs explicit review until ACL support is qualified.
        env["LOCALAPPDATA"] = str(work)
        workspace = work / "Archivist" / "v3"
    else:
        # Other hosts exercise the same pending path via the environment.
        workspace = work / "new workspace"
        env["ARCHIVIST_WORKSPACE"] = str(workspace)
    log = work / "startup.log"
    with log.open("xb") as output:
        child = subprocess.Popen(
            [str(root / "launchers" / launcher), "--no-browser", "--port", "0"],
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
        )
        try:
            deadline = time.monotonic() + 45
            while True:
                text = log.read_text(encoding="utf-8", errors="replace")
                match = re.search(r"GUI: (http://127\.0\.0\.1:\d+/)", text)
                if match:
                    break
                if child.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"{launcher} did not start. {text[-600:]}")
                time.sleep(0.05)
            yield match[1], workspace, launcher, child.pid
            assert child.wait(timeout=20) == 0
        finally:
            stop_failed_launch(child)


def qualified_zip(directory):
    """Bind the exact installed bytes to this run before starting the launcher."""
    receipt = json.loads((directory / "build-receipt.json").read_bytes())
    archive = directory / f"archivist-{__version__}.zip"
    if (
        receipt["source_commit"] != __commit__
        or receipt["version"] != __version__
        or archive.is_symlink()
    ):
        raise ValueError("Unexpected portable distribution or source revision")
    records = [row for row in receipt["artifacts"] if row["file"].endswith(".zip")]
    if (
        len(records) != 1
        or records[0]["file"] != archive.name
        or records[0]["sha256"] != sha256(archive)
    ):
        raise ValueError("Portable ZIP differs from its build receipt")
    return archive


def tab_to(page, target):
    """Follow the actual tab order, including disclosures and the native picker."""
    steps = 0
    deadline = time.monotonic() + 15
    while not target.evaluate("node => node === document.activeElement"):
        if time.monotonic() >= deadline:
            raise AssertionError(f"Tab did not reach {target}")
        page.keyboard.press("Tab")
        steps += 1
    page.wait_for_function("""() => {
        const e = document.activeElement, r = e.getBoundingClientRect();
        const style = getComputedStyle(e);
        return e !== document.body && r.left >= -1 && r.right <= innerWidth + 1 &&
            r.bottom > 0 && r.top < innerHeight && parseFloat(style.outlineWidth) > 0;
    }""")
    assert steps > 0, "Expected a separate keyboard decision"
    return steps


def project_tabs(editor, source):
    """Measure an unchanged plan while another tab holds a close confirmation."""
    from playwright.sync_api import expect

    editor.locator("#new-scan").click()
    editor.get_by_role("textbox", name="Source directory", exact=True).fill(str(source))
    editor.get_by_label("Keep scan in", exact=True).select_option("memory")
    editor.get_by_text("Archive settings", exact=True).click()
    editor.get_by_label("Encoding", exact=True).select_option("gzip")
    editor.locator("#dialog-submit").click()
    editor.get_by_role("button", name="Edit on Plan", exact=True).click(timeout=15000)
    editor.locator("#package-rows tr[data-select]").first.click()
    selection = editor.locator("#plan-select").input_value()
    assert selection.startswith("ram:")

    other = editor.context.new_page()
    other.goto(editor.url)
    other.locator("#ram-project").click()
    discard = other.get_by_role("button", name="Discard RAM project…", exact=True)
    discard.click()
    expect(other.locator("#dialog-cancel")).to_be_focused()
    editor.locator("#sample-codec").click()
    editor.get_by_role("button", name="Review sample", exact=True).click()
    expect(editor.locator("#dialog-body")).to_contain_text(
        "Keep measurements in the temporary project"
    )
    editor.locator("#dialog-submit").click()
    expect(editor.locator("#sample-results h3")).to_be_visible(timeout=15000)
    expect(editor.locator("#plan-select")).to_have_value(selection)
    expect(other.locator("#dialog-title")).to_have_text("RAM project changed", timeout=15000)
    expect(other.locator("#dialog-submit")).to_be_hidden()
    expect(other.locator("#dialog-cancel")).to_be_focused()

    other.locator("#dialog-cancel").click()
    other.locator("#ram-project").click()
    discard.click()
    other.locator("#dialog-submit").click()
    # Closing the plan and publishing its final job receipt are separate.
    # Require both tabs to observe completion before testing normal shutdown.
    for tab in (other, editor):
        expect(tab.locator("#task-phase")).to_have_text(
            "Close RAM project · complete", timeout=15000
        )
    expect(editor.locator("#ram-project")).to_be_hidden(timeout=15000)
    expect(editor.locator("#package-rows tr[data-select]")).to_have_count(0)
    other.close()


def check_project_close(browser, root, work, source):
    from playwright.sync_api import expect

    work.mkdir()
    errors = []
    with launch(root, work) as (url, workspace, _, _):
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        context.on(
            "page", lambda page: page.on("pageerror", lambda error: errors.append(str(error)))
        )
        try:
            editor = context.new_page()
            editor.goto(url)
            editor.locator("#workspace-approval-review").click()
            editor.locator("#workspace-approval-accept").click()
            project_tabs(editor, source)
            editor.locator("#file-menu summary").click()
            editor.get_by_role("button", name="Quit service").click()
            editor.locator("#dialog-submit").click()
            expect(editor.locator("#service-closed")).to_be_visible()
        finally:
            context.close()
    assert not errors, errors
    path = workspace / "workspace.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        jobs = list(db.execute("SELECT action, state FROM jobs ORDER BY rowid"))
        for table in ("sources", "snapshots", "plans"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert jobs == [(name, "COMPLETE") for name in ("ram_plan", "sample", "ram_discard")], jobs
    return dict(
        stale_close_retired=True,
        same_plan=True,
        current_closed=True,
        jobs=[name for name, _ in jobs],
        persisted_plans=0,
    )


def scan_review(page, source, *, touch=False):
    """Exercise the same scan form, review and cancellation at each tested layout."""
    from playwright.sync_api import expect

    keyboard = {}
    scan = page.locator("#new-scan")
    if touch:
        scan.tap()
    else:
        scan.focus()
        page.keyboard.press("Enter")
    field = page.get_by_role("textbox", name="Source directory", exact=True)
    field.fill(str(source))
    keyboard["scan"] = tab_to(page, page.locator("#dialog-submit"))
    page.keyboard.press("Enter")
    expect(page.locator("#dialog-title")).to_have_text("Review scan")
    expect(page.locator("#dialog-body")).to_contain_text(str(source))
    cancel = page.get_by_role("button", name="Cancel", exact=True)
    expect(cancel).to_be_visible()
    accessible = page.locator("#dialog").aria_snapshot()
    assert "Review scan" in accessible and 'button "Cancel"' in accessible
    display = page.evaluate("""() => ({
        locale: navigator.language, touch: navigator.maxTouchPoints,
        ratio: devicePixelRatio, width: innerWidth, scroll: document.documentElement.scrollWidth,
        root_px: parseFloat(getComputedStyle(document.documentElement).fontSize)
    })""")
    keyboard["cancel"] = tab_to(page, cancel)
    page.keyboard.press("Enter")
    expect(page.locator("#dialog")).to_be_hidden()
    expect(scan).to_be_focused()
    return keyboard, display


def check(browser, distribution=None, *, zoom_browser=None, beta1_zip=None):
    from playwright.sync_api import expect

    errors = []
    with tempfile.TemporaryDirectory(prefix="archivist-first-") as tmp:
        work = Path(tmp).resolve()
        if distribution is None:
            distribution = work / "dist"
            build(distribution, DEFAULT_EPOCH)
        archive = qualified_zip(distribution)
        target = work / "Portable program"
        target.mkdir()
        root, sealed = extract_verified(archive, target)
        measurements = portable_resources.measure(root, __commit__)
        lifecycle = check_installer(root, work, __version__)
        upgrade = None
        if beta1_zip is not None:
            separate = work / "upgrade"
            separate.mkdir()
            upgrade = check_installer(root, separate, __version__, previous=(beta1_zip, BETA1_ZIP))
        source = work / "写真 01"
        source.mkdir()
        original = source / "data.txt"
        original.write_bytes(b"read only")
        page = browser.new_page(
            viewport={"width": 320, "height": 640},
            device_scale_factor=2,
            locale="de-DE",
            has_touch=True,
        )
        page.set_default_timeout(15000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        # A larger browser default exercises text reflow independently of pixel density.
        cdp = page.context.new_cdp_session(page)
        cdp.send("Page.setFontSizes", {"fontSizes": {"standard": 32, "fixed": 26}})
        with launch(root, work) as (url, workspace, launcher, pid):
            page.goto(url)
            expect(page.locator("#workspace-onboarding")).to_be_visible()
            expect(page.locator("#workspace-approval-path")).to_have_value(str(workspace))
            expect(page.locator("#workspace-approval-path")).to_be_focused()
            keyboard = {"review": tab_to(page, page.locator("#workspace-approval-review"))}
            page.keyboard.press("Enter")
            approve = page.locator("#workspace-approval-accept")
            expect(approve).to_be_enabled()
            assert not workspace.exists()
            expect(page.locator("#workspace-approval-state")).to_be_focused()
            keyboard["approve"] = tab_to(page, approve)
            page.keyboard.press("Enter")
            version = page.locator("#app-version")
            expect(version).to_have_text(__version__)
            expect(version).to_have_attribute("title", __commit__)
            menu = page.get_by_role("button", name="Open navigation")
            expect(page.locator("#new-scan")).to_be_focused()
            menu.tap()
            expect(page.locator('#workflow [data-view="sources"]')).to_be_focused()
            page.keyboard.press("Escape")
            expect(menu).to_be_focused()

            steps, display = scan_review(page, source, touch=True)
            keyboard.update(steps)
            measurements["desktop_after_review_rss_bytes"] = portable_resources.resident(pid)[0]
            assert (
                display["touch"] > 0 and display["ratio"] == 2 and display["locale"] == "de-DE"
            ), display
            assert display["width"] == 320 and display["scroll"] <= 321, display
            assert display["root_px"] == 32, display
            zoom = None
            if zoom_browser is not None:
                zoom = browser_zoom.check(
                    zoom_browser, work, url, lambda tab: scan_review(tab, source)
                )
            page.locator("#file-menu summary").tap()
            page.get_by_role("button", name="Quit service").tap()
            page.locator("#dialog-submit").tap()
            expect(page.locator("#service-closed")).to_be_visible()
        page.close()
        assert not errors, errors
        dbpath = workspace / "workspace.sqlite"
        with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
            for table in ("sources", "snapshots", "jobs"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        tabs = check_project_close(browser, root, work / "two tabs", source)
        assert original.read_bytes() == b"read only" and list(source.iterdir()) == [original]
        return dict(
            status="PASS",
            launcher=launcher,
            sha256=sha256(archive),
            sealed_files=len(sealed),
            version=__version__,
            source_commit=__commit__,
            display=display,
            native_zoom=zoom,
            pending_until_approval=True,
            keyboard_tabs=keyboard,
            project_tabs=tabs,
            focus_returned=True,
            accessible_review=True,
            cancelled_without_scan=True,
            clean_exit=True,
            installer_lifecycle=lifecycle,
            beta1_upgrade=upgrade,
            resource_trial=measurements,
        )
