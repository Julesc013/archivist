"""Native-browser first-use acceptance, using disposable directories only.

Measure rendered element styles (including inherited colors), not merely the
palette variables. No physical media, vendor drive or OS read-only change is
attempted. Standalone mode also supports native Windows/macOS runner smoke tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__
from archivist.web import make_server
from scripts.portable_desktop import check as portable_desktop
from scripts.release_support import STARTUP_CASES, STARTUP_CONTROLS, REVIEW_CONTROLS

# CSS viewports, not claims of native browser zoom or a physical screen DPI.
MEASURE = """selectors => {
    function rgba(value) {
        const match = /^rgba?\\(([^)]+)\\)$/.exec(value);
        if (!match) throw new Error('Unexpected computed color: ' + value);
        const values = match[1].split(/[, ]+/).map(Number);
        if (values.length === 3) values.push(1);
        if (values.length !== 4 || values.some(v => !Number.isFinite(v))) throw new Error(value);
        return values;
    }
    function composite(front, back) {
        return front.slice(0, 3).map((v, i) => v * front[3] + back[i] * (1 - front[3])).concat(1);
    }
    function background(element) {
        const layers = [];
        for (let e = element; e; e = e.parentElement) {
            const css = getComputedStyle(e);
            if (Number(css.opacity) !== 1) throw new Error('Unexpected opacity for ' + element.id);
            layers.unshift(rgba(css.backgroundColor));
        }
        return layers.reduce((back, front) => composite(front, back), [255, 255, 255, 1]);
    }
    function luminance(rgb) {
        const linear = rgb.slice(0, 3).map(v => {
            const x = v / 255;
            return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
        });
        return linear[0] * .2126 + linear[1] * .7152 + linear[2] * .0722;
    }
    return selectors.map(selector => {
        const [query, pseudo] = selector.split('::'), element = document.querySelector(query);
        if (!element || !element.getClientRects().length) throw new Error('Not rendered: ' + selector);
        const css = getComputedStyle(element, pseudo ? '::' + pseudo : null), bg = background(element);
        const fg = rgba(css.color);
        if (pseudo) fg[3] *= Number(css.opacity);
        const foreground = composite(fg, bg);
        const a = luminance(foreground), b = luminance(bg);
        return {selector, foreground: foreground.slice(0, 3), background: bg.slice(0, 3),
            ratio: Math.round(((Math.max(a, b) + .05) / (Math.min(a, b) + .05)) * 1000) / 1000};
    });
}"""


def contrast(page, selectors):
    result = page.evaluate(MEASURE, list(selectors))
    assert len(result) == len(selectors), result
    assert all(item["ratio"] >= 4.5 for item in result), result
    return result


def page_geometry(page):
    row = page.evaluate("""() => ({width:innerWidth, height:innerHeight,
        scroll_width:document.documentElement.scrollWidth,
        scheme:getComputedStyle(document.documentElement).colorScheme})""")
    assert row["scroll_width"] <= row["width"] + 1, row
    return row


def navigate(page, name):
    """Use the visible navigation controls at the current viewport."""
    toggle = page.locator("#navigation-toggle")
    if toggle.is_visible() and toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    page.get_by_label("Workflow", exact=True).get_by_role("button", name=name, exact=True).click()


def choose_theme(page, theme, *, startup=False):
    from playwright.sync_api import expect

    control = page.locator("#startup-appearance" if startup else "#appearance")
    root = page.locator("html")
    # A second toggle may be necessary to pin the current OS choice explicitly.
    for _ in range(2):
        if root.get_attribute("data-appearance") == theme:
            break
        control.click()
    expect(root).to_have_attribute("data-appearance", theme)
    expect(control).to_have_attribute(
        "aria-label", "Switch to " + ("dark" if theme == "light" else "light") + " mode"
    )


def startup(page, pending_workspace):
    from playwright.sync_api import expect

    original = page.viewport_size
    records = []
    review = page.locator("#workspace-approval-review")
    accept = page.locator("#workspace-approval-accept")
    path = page.locator("#workspace-approval-path")
    for preference, system, width, height in STARTUP_CASES:
        page.set_viewport_size({"width": width, "height": height})
        page.emulate_media(color_scheme=system)
        if preference == "system":
            assert page.locator("html").get_attribute("data-appearance") is None
        else:
            choose_theme(page, preference, startup=True)
        # Editing even the same path intentionally invalidates its prior review.
        path.fill(str(pending_workspace) + " ")
        path.fill(str(pending_workspace))
        expect(accept).to_be_disabled()
        disclosure = page.locator("#workspace-source-protection")
        if not disclosure.evaluate("node => node.open"):
            disclosure.locator("summary").click()
        initial = contrast(page, STARTUP_CONTROLS)
        path.focus()
        focus = path.evaluate("""el => {
            const css = getComputedStyle(el);
            return css.outlineStyle !== 'none' && parseFloat(css.outlineWidth) >= 2;
        }""")
        assert focus, "Workspace input has no visible focus outline"
        geometry = page_geometry(page)
        assert geometry["scheme"] == (system if preference == "system" else preference), geometry
        review.click()
        expect(accept).to_be_enabled()
        expect(page.locator("#workspace-approval-state")).to_contain_text(
            "No files have been created"
        )
        assert not pending_workspace.exists()
        reviewed = contrast(page, REVIEW_CONTROLS)
        assert page_geometry(page)["width"] == width
        accept.scroll_into_view_if_needed()
        expect(accept).to_be_in_viewport()
        records.append(
            {
                "preference": preference,
                "system": system,
                **geometry,
                "initial": initial,
                "reviewed": reviewed,
                "focus_outline": focus,
                "approval_reachable": True,
                "workspace_absent_after_review": not pending_workspace.exists(),
            }
        )
    # The caller captures/approves the final dark review, then tests first use.
    return records, original


def click_during_archive_refresh(page, selector):
    """Exercise a real refresh between pointer down and pointer up."""
    segment = page.locator(selector).first
    segment.hover()
    target = segment.element_handle()
    page.mouse.down()
    try:
        # Reproduce overlapping completion, navigation and user refresh on
        # fast hosts too. Keep the original click and deadline throughout.
        page.evaluate("() => Promise.all([archiveView(), archiveView(), archiveView()])")
        assert target.evaluate("node => node.isConnected"), "Refresh detached the pressed segment"
    finally:
        page.mouse.up()
        target.dispose()


def first_use(page, base, app):
    from playwright.sync_api import expect

    source = base / "ui-originals"
    staging = base / "ui-staging"
    destination = base / "ui-copy"
    restored = base / "ui-restored"
    source.mkdir()
    (source / "empty").mkdir()
    files = {"sample.txt": b"Archivist first-use smoke\n", "資料.bin": bytes(range(256))}
    for name, data in files.items():
        (source / name).write_bytes(data)

    def control(name, owner=None):
        return (owner or page).get_by_role("button", name=name, exact=True)

    def fill(label, value):
        page.get_by_label(label, exact=True).fill(str(value))

    def confirm(name):
        control(name).click()
        expect(page.locator("#dialog")).to_be_hidden(timeout=30000)

    def verify_dialog_actions():
        geometry = page_geometry(page)
        item = page.locator("#dialog-submit")
        expect(item).to_be_enabled()
        expect(item).to_be_in_viewport()
        hit = item.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
        }""")
        assert hit, "Confirmation control is covered"
        return {
            "width": geometry["width"],
            "height": geometry["height"],
            "confirmation_visible_and_uncovered": hit,
            "colors": contrast(page, ("#dialog-title", "#dialog-submit", "#dialog-cancel")),
        }

    page.set_viewport_size({"width": 830, "height": 860})
    expect(page.locator("#app-shell")).to_be_visible()
    expect(page.locator("#appearance")).to_have_attribute("aria-label", "Switch to light mode")
    navigate(page, "2 Plan")
    expect(page.locator("#new-plan")).to_be_disabled()
    control("Go to Sources").click()
    expect(page.locator("#view-sources")).to_be_visible()
    assert page.url.endswith("#view=sources")
    page.go_back()
    expect(page.locator("#view-plan")).to_be_visible()
    page.go_forward()
    expect(page.locator("#view-sources")).to_be_visible()
    expect(page.locator("#use-plan")).to_be_disabled()
    expect(page.locator("#use-plan")).to_be_hidden()
    expect(page.locator("#source-empty button")).to_have_count(1)
    expect(control("Scan a source…")).to_be_enabled()
    expect(page.locator("#survey-source")).to_be_hidden()
    control("Scan a source…").click()
    expect(page.get_by_label("Keep scan in", exact=True)).to_have_value("disk")
    # A missing path produces an in-dialog, legible error instead of silence.
    control("Scan").click()
    expect(page.locator("#dialog-error")).to_contain_text("Enter a source directory")
    error_colors = contrast(page, ("#dialog-error", "#dialog-submit"))
    fill("Source directory", source)
    fill("Label (optional)", "First use")
    page.get_by_label("Read every file now and record SHA-256 (slower)").check()
    control("Scan").click()
    expect(page.locator("#dialog-title")).to_have_text("Review scan")
    # Entering review moves focus to Close. The screen reader may skip
    # the surrounding region name when that region was already open.
    close_review = page.locator("#dialog-close")
    expect(close_review).to_be_focused()
    expect(close_review).to_have_accessible_description("Review scan")
    assert not app.call("scans")
    control("Back to edit").click()
    expect(page.get_by_label("Source directory", exact=True)).to_have_value(str(source))
    control("Scan").click()
    expect(page.locator(".review-command")).to_be_visible()
    confirm("Confirm scan")
    expect(page.locator("#scan-list")).to_contain_text("First use", timeout=30000)
    expect(control("Create plan…")).to_be_enabled()
    expect(page.locator("#task-progress")).to_be_hidden()
    page.locator("#source-space .storage-segment").first.click()
    expect(page.locator("#tree-rows .storage-focus")).to_have_count(1)
    page.locator("#source-space select").select_option(
        value=page.locator("#source-space option").filter(has_text="empty").get_attribute("value")
    )
    expect(page.locator("#tree-path")).to_contain_text("empty")
    page.locator("#tree-up").click()
    expect(page.locator("#tree-rows tr")).to_have_count(3)
    control("Create plan…").click()
    page.locator("#dialog-body .group-options > summary").click()
    fill("Minimum goal · GB", "0")
    fill("Target · GB", "0.001")
    fill("Maximum · GB", "0.005")
    expect(page.get_by_label("Encoding", exact=True)).to_have_value("zstd")
    slider = page.get_by_role("slider", name="Compression level")
    expect(slider).to_have_value("3")
    if not shutil.which("zstd"):
        # Exercise the explicit user choice on hosts without the optional tool.
        slider.press("Home")
        expect(slider).to_have_value("0")
    control("Create plan").click()
    expect(page.locator("#dialog-title")).to_have_text("Review plan")
    assert not app.call("plans")
    confirm("Confirm plan")
    expect(page.locator("#package-rows tr[data-select]").first).to_be_visible(timeout=30000)
    assert page.url.endswith("#view=plan")
    expect(page.locator("#member-rows tr").first).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 700})
    selected = page.locator("#package-rows tr.selected")
    selected.locator(".plan-jump").click()
    expect(page.locator("#package-name")).to_be_focused()
    page.locator("#return-to-groups").click()
    expect(selected).to_be_focused()
    page.set_viewport_size({"width": 830, "height": 860})
    page.locator("#plan-space .storage-segment").first.click()
    expect(page.locator("#member-rows tr").first).to_be_visible()
    page.locator("#open-build").click()
    page.locator("#build-plan").click()
    fill("Staging output directory", staging)
    control("Review build").click()
    expect(page.locator("#dialog-title")).to_have_text("Review build", timeout=30000)
    assert not staging.exists()
    control("Back to edit").click()
    expect(page.get_by_label("Staging output directory", exact=True)).to_have_value(str(staging))
    assert not staging.exists()
    control("Review build").click()
    expect(page.locator("#dialog-title")).to_have_text("Review build", timeout=30000)
    assert not staging.exists()
    layout = [verify_dialog_actions()]
    page.set_viewport_size({"width": 390, "height": 700})
    layout.append(verify_dialog_actions())
    confirm("Confirm build")
    expect(page.locator("#build-rows")).to_contain_text(str(staging), timeout=30000)
    expect(page.locator("#notice")).to_contain_text("build: COMPLETE", timeout=30000)
    page.set_viewport_size({"width": 830, "height": 860})
    page.locator("#stage-copy").click()
    expect(page.locator("#archive-context")).to_be_hidden()
    expect(page.locator("#stage-title")).to_have_text("Copy from staging")
    row = page.locator("#build-rows tr").filter(has_text=str(staging))
    click_during_archive_refresh(page, "#stage-space .storage-segment")
    expect(page.locator("#build-rows .storage-focus")).to_have_count(1)
    measured = sum(
        item["actual_bytes"]
        for item in json.loads((staging / "ARCHIVE.json").read_text(encoding="utf-8"))["packages"]
    )
    assert app.call("builds")[0]["detail"]["archive_bytes"] == measured
    control("Verify", row).click()
    expect(page.locator("#archive-verification-result")).to_have_attribute(
        "data-state", "CONTENTS_VERIFIED", timeout=30000
    )
    expect(page.locator("#archive-verification-result h2")).to_have_text("Full plan verified")
    assert page.locator("#archive-verification-result").is_visible()
    # Copy with no registered destination explicitly guides the operator into
    # registration, then returns to the same reviewed copy form.
    page.locator("#stage-choice").click()
    expect(page.locator("#dialog-title")).to_have_text("Register destination")
    fill("Destination directory", destination)
    control("Review registration").click()
    expect(page.locator("#dialog-title")).to_have_text(
        "Review destination registration", timeout=30000
    )
    assert not destination.exists()
    control("Confirm destination registration").click()
    expect(page.locator("#dialog-title")).to_have_text("Copy verified artifacts", timeout=30000)
    control("Review copy").click()
    expect(page.locator("#dialog-title")).to_have_text("Review copy", timeout=30000)
    assert not list(destination.glob("*/ARCHIVE.json"))
    confirm("Confirm copy")
    expect(page.locator("#notice")).to_contain_text("copy: COPY_READBACK", timeout=30000)
    replicas = app.call("replicas")
    assert len(replicas) == 1, replicas
    replica = Path(replicas[0]["path"])
    expect(page.locator("#replica-rows")).to_contain_text(str(replica), timeout=30000)
    click_during_archive_refresh(page, "#copy-space .storage-segment")
    expect(page.locator("#replica-rows .storage-focus")).to_have_count(1)
    page.locator("#copy-recover").click()
    expect(page.locator("#recover-source")).to_have_value(str(replica))
    digest = hashlib.sha256((replica / "ARCHIVE.json").read_bytes()).hexdigest()
    expect(page.locator("#recovery-expected")).to_have_attribute("title", digest)
    page.locator("#recovery-change").click()
    expect(page.locator("#recover-source")).to_have_value("")
    page.locator("#recovery-records > summary").click()
    page.locator("#recover-replicas button").first.click()
    expect(page.locator("#recover-source")).to_have_value(str(replica))
    expect(page.locator("#recovery-expected")).to_have_attribute("title", digest)
    page.get_by_text("Find paths and choose packages", exact=True).click()
    page.locator("#recover-query").fill("sample.txt")
    page.locator("#find-recovery").click()
    page.locator("#recovery-space .storage-segment").first.click()
    expect(page.locator("#recovery-matches .storage-focus")).to_contain_text("sample.txt")
    page.locator("#recover-query").fill("different")
    expect(page.locator("#recovery-space")).to_be_hidden()
    page.get_by_text("Find paths and choose packages", exact=True).click()
    fill("Restore into a new directory", restored)
    control("Review restoration…").click()
    expect(page.locator("#dialog-title")).to_have_text("Review restore", timeout=30000)
    expect(close_review).to_be_focused()
    expect(close_review).to_have_accessible_description("Review restore")
    assert not restored.exists()
    confirm("Confirm restore")
    expect(page.locator("#recovery-result")).to_have_attribute(
        "data-state", "RESTORED_VERIFIED", timeout=30000
    )
    expect(page.locator("#recovery-result h2")).to_have_text("Full plan restored and verified")
    observed = {path.name: path.read_bytes() for path in restored.rglob("*") if path.is_file()}
    assert observed == files, observed.keys()
    assert (source / "empty").is_dir() and any(
        path.is_dir() and path.name == "empty" for path in restored.rglob("*")
    )
    assert all((source / name).read_bytes() == data for name, data in files.items())
    assert (staging / "ARCHIVE.json").is_file() and (replica / "ARCHIVE.json").is_file()
    # Finish the original first-use path before altering the source list.
    source_review(page, base, app)
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    return {
        "status": "PASS",
        "viewport": [830, 860],
        "appearance": "dark",
        "empty_state_actions": True,
        "missing_path_error_visible": True,
        "error_colors": error_colors,
        "dialog_layout": layout,
        "source_files": digests,
        "restored_files": {
            name: hashlib.sha256(data).hexdigest() for name, data in observed.items()
        },
        "empty_directory_restored": True,
        "reviewed_listing_and_binding": True,
        "source_bytes_unchanged": True,
        "staging_retained": True,
        "archive_verification_visible": True,
        "new_outputs_absent_before_confirmation": True,
        "build_state": "COMPLETE",
        "copy_state": "COPY_READBACK",
        "restore_state": "RESTORED_VERIFIED",
        "physical_tape_qualification": "NOT_PERFORMED",
    }


def source_review(page, base, app):
    """Only the chosen listing is read. Its synthetic Windows source stays offline."""
    from playwright.sync_api import expect

    offline = str(base / "offline") if os.name == "nt" else r"D:\Offline"
    listing = base / "offline.efu"
    listing.write_text(
        f'Filename,Size,Date Modified,Attributes\n"{offline}\\one.txt",3,133000000000000000,32\n',
        encoding="utf-8",
    )
    target = base / "relocated"
    target.mkdir()
    (target / "one.txt").write_bytes(b"one")
    before = app.call("scans")
    navigate(page, "1 Source")
    page.locator("#file-menu summary").click()
    page.locator('[data-file="efu"]').click()
    page.get_by_label("Everything export path (.efu / .csv)", exact=True).fill(str(listing))
    page.get_by_label("Original Windows root", exact=True).fill(offline)
    page.get_by_label("Source label", exact=True).fill("Offline listing")
    submit = page.locator("#dialog-submit")
    submit.click()
    expect(page.locator("#dialog-title")).to_have_text("Review import")
    expect(page.locator(".review-command")).to_be_visible()
    assert app.call("scans") == before
    submit.click()
    expect(page.locator("#scan-list")).to_contain_text("Offline listing", timeout=30000)
    expect(page.locator("#tree-rows")).to_contain_text("one.txt", timeout=30000)
    expect(page.locator("#task-progress")).to_be_hidden()
    imported = next(row for row in app.call("scans") if row["label"] == "Offline listing")
    assert imported["root"] == offline
    page.locator("#source-bind").click()
    expect(page.get_by_label("Source", exact=True)).to_have_value(imported["source_id"])
    page.get_by_label("Current root directory", exact=True).fill(str(target))
    submit.click()
    expect(page.locator("#dialog-title")).to_have_text("Review binding")
    expect(page.locator(".review-command")).to_be_visible()
    expect(page.locator("#dialog-body")).to_contain_text(offline)
    expect(page.locator("#dialog-body")).to_contain_text(str(target))
    assert not any(row["root"] == str(target) for row in app.call("sources"))
    submit.click()
    expect(page.locator("#scan-list")).to_contain_text(str(target), timeout=30000)
    expect(page.locator("#task-progress")).to_be_hidden()
    after = app.call("scans")
    assert [row for row in after if row["id"] != imported["id"]] == before
    assert next(row for row in after if row["id"] == imported["id"])["root"] == str(target)


def main():
    from playwright.sync_api import expect, sync_playwright

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    p.add_argument("--executable")
    p.add_argument("--native-zoom", action="store_true", help="Check 200% in full Chromium")
    p.add_argument(
        "--portable-dist", type=Path, help="Use a previously qualified portable build directory"
    )
    p.add_argument("--beta1-zip", type=Path, help="Also qualify upgrades from the Beta 1 ZIP")
    args = p.parse_args()
    if args.beta1_zip and args.browser != "chromium":
        p.error("--beta1-zip requires the Chromium first-use trial")
    if args.native_zoom and args.browser != "chromium":
        p.error("--native-zoom requires Chromium")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "status": "FAILED",
        "product_version": __version__,
        "platform": platform.platform(),
        "system": platform.system(),
        "browser": args.browser,
        "source_commit": os.environ.get("GITHUB_SHA")
        or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "source_dirty": bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True
            ).strip()
        ),
        "javascript_errors": [],
    }
    with tempfile.TemporaryDirectory(prefix="archivist-ui-") as td:
        base = Path(td).resolve()
        workspace = base / "control"
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
        server = make_server(None, 0, workspace=workspace)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                launch = {"headless": True}
                if args.executable:
                    launch["executable_path"] = args.executable
                if args.browser == "chromium":
                    launch["chromium_sandbox"] = True
                browser = getattr(pw, args.browser).launch(**launch)
                report["browser_version"] = browser.version
                if args.browser == "chromium":
                    report["portable_desktop"] = portable_desktop(
                        browser,
                        args.portable_dist,
                        beta1_zip=args.beta1_zip,
                        zoom_browser=pw.chromium if args.native_zoom else None,
                    )
                page = browser.new_page(viewport={"width": 830, "height": 860}, color_scheme="dark")
                page.set_default_timeout(15000)
                page.on("pageerror", lambda error: report["javascript_errors"].append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle")
                expect(page.locator("#workspace-onboarding")).to_be_visible()
                report["startup_cases"], _ = startup(page, workspace)
                page.locator("#workspace-approval-accept").click()
                expect(page.locator("#app-shell")).to_be_visible()
                report["first_use"] = first_use(page, base, server.tasks.app)
                assert not report["javascript_errors"], report["javascript_errors"]
                browser.close()
                report["status"] = "PASS"
        except BaseException as error:
            report["failure"] = {"type": type(error).__name__, "message": str(error)[:8000]}
            raise
        finally:
            server.shutdown()
            server.server_close()
            server.tasks.close()
            thread.join(timeout=10)
            args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
