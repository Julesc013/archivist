#!/usr/bin/env python3
"""Optional Playwright workflow fixture with native localhost navigation by default.

All assets and API responses come from the real local server under its CSP.
Playwright is a development-only dependency; the application does not require it.
Browser sandboxing stays enabled. A blocked launch is reported, never bypassed.
"""

import argparse
import importlib.metadata
import os
import platform
import json
import re
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist.application import Application
from archivist import __version__
from archivist.web import make_server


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
    a = p.parse_args()
    from playwright.sync_api import expect, sync_playwright

    out = Path(a.output)
    out.mkdir(parents=True, exist_ok=True)
    records = []
    outcome = "FAILED"
    failure = None
    browser_version = None
    with tempfile.TemporaryDirectory(prefix="archivist-browser-") as t:
        base = Path(t)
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
        app = Application(base / "workspace")
        server = make_server(app, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f"http://127.0.0.1:{server.server_port}"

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
                page = browser.new_page(
                    viewport={"width": 1440, "height": 1000}, color_scheme="light"
                )
                page.context.tracing.start(screenshots=True, snapshots=True, sources=True)
                try:
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.add_init_script(
                        "window.__cspViolations=[]; document.addEventListener('securitypolicyviolation', function(e){window.__cspViolations.push({blockedURI:e.blockedURI,directive:e.effectiveDirective}); if(e.blockedURI==='inline') document.documentElement.setAttribute('data-test-inline-csp','blocked');});"
                    )
                    if a.force_fallback_dialog:
                        page.add_init_script(
                            "HTMLDialogElement.prototype.showModal=undefined; HTMLDialogElement.prototype.close=undefined;"
                        )
                    response = page.goto(origin + "/", wait_until="networkidle")
                    assert response.status == 200
                    assert "script-src 'self'" in response.headers["content-security-policy"]
                    expect(page.locator("#workspace-name")).not_to_have_text("")
                    page.locator("#app-shell").wait_for(state="visible")
                    page.locator("#compatibility").wait_for(state="hidden")
                    passed(
                        "Native localhost navigation and capability bootstrap under the server CSP"
                    )
                    page.locator("#filesystem-snapshots summary").click()
                    page.locator("#snapshot-refresh").click()
                    expect(page.locator("#snapshot-list")).to_contain_text("0 recorded snapshots")
                    page.locator("#snapshot-create").click()
                    expect(page.locator("#dialog-body")).to_contain_text("Linux Btrfs only")
                    page.keyboard.press("Escape")
                    passed(
                        "Snapshot controls expose the native boundary and list actual workspace records"
                    )
                    page.get_by_role("button", name="Scan a source…", exact=True).focus()
                    page.keyboard.press("Enter")
                    page.locator("#dialog-submit").focus()
                    page.keyboard.press("Tab")
                    expect(page.locator("#dialog-close")).to_be_focused()
                    page.keyboard.press("Shift+Tab")
                    expect(page.locator("#dialog-submit")).to_be_focused()
                    page.keyboard.press("Escape")
                    assert not page.locator("#dialog").is_visible()
                    expect(page.locator("#new-scan")).to_be_focused()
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
                    page.get_by_label("Acquisition", exact=True).select_option("filesystem")
                    page.get_by_label("Read every file now and record SHA-256 (slower)").check()
                    page.get_by_role("button", name="Scan", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text("Scan complete", timeout=15000)
                    passed("Filesystem scan via GUI calls the actual acquisition code")
                    page.get_by_role("button", name="Create plan…", exact=True).click()
                    page.get_by_label("Minimum goal · GB", exact=True).fill("0")
                    page.get_by_label("Target · GB", exact=True).fill("0.001")
                    page.get_by_label("Maximum · GB", exact=True).fill("0.005")
                    page.get_by_label("Encoding", exact=True).select_option("none")
                    page.get_by_role("button", name="Create plan", exact=True).click()
                    page.wait_for_selector("#package-rows tr[data-select]")
                    passed("Directory-first plan created and package table populated")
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
                    page.locator("#package-rows tr[data-select]").first.click()
                    page.wait_for_selector("#member-rows tr")
                    passed("Package inspector retrieves actual recorded file members")
                    page.screenshot(path=str(out / "plan-light.png"), full_page=True)
                    page.get_by_label("Appearance", exact=True).select_option("dark")
                    page.wait_for_timeout(500)
                    page.screenshot(path=str(out / "plan-dark.png"), full_page=True)
                    passed("One dark/light appearance setting; no theme framework")
                    page.get_by_role("button", name="Encoding…", exact=True).click()
                    # Inspector has a single codec select in this dialog.
                    page.locator("#dialog-body select").select_option("gzip")
                    page.get_by_role("button", name="Save revision", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "Saved a new plan revision", timeout=15000
                    )
                    page.wait_for_timeout(700)
                    passed("Codec edit saves a separate plan revision")
                    page.locator("#allocation summary").click()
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
                    page.get_by_role("button", name="Build this plan…", exact=True).click()
                    page.get_by_label("Staging output directory", exact=True).fill(
                        str(base / "build")
                    )
                    page.get_by_label("Preservation profile", exact=True).select_option(
                        "posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1"
                    )
                    page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True).fill(
                        str(a.parity_percent)
                    )
                    page.get_by_role("button", name="Review build", exact=True).click()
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
                    page.get_by_role("button", name="Confirm build", exact=True).click()
                    expect(page.locator("#notice")).to_have_text(
                        re.compile(r"^build: COMPLETE"), timeout=30000
                    )
                    expect(page.locator("#notice")).not_to_have_class(
                        re.compile(r"(^|\s)error(\s|$)")
                    )
                    passed("Build preflight, explicit confirmation and real TAR/gzip verification")
                    built_index = json.loads((base / "build" / "ARCHIVE.json").read_text())
                    built_receipts = [
                        json.loads((base / "build" / ref["receipt"]).read_text())
                        for ref in built_index["packages"]
                    ]
                    assert all(
                        receipt["preservation"]
                        == ("posix-user-xattrs-v1" if a.user_xattrs else "logical-files-v1")
                        for receipt in built_receipts
                    )
                    if a.parity_percent:
                        assert all(receipt.get("sidecars") for receipt in built_receipts)
                        passed(
                            "GUI selected PAR2 creation and sealed the actual generated sidecars"
                        )
                    page.get_by_role("button", name="3 Archive", exact=True).click()
                    page.wait_for_selector("#build-rows button")
                    page.get_by_role("button", name="Calibrate…", exact=True).first.click()
                    page.get_by_role("button", name="Verify and calibrate", exact=True).click()
                    expect(page.locator("#calibration-result")).to_contain_text(
                        "Compression evidence recorded", timeout=30000
                    )
                    expect(page.locator("#calibration-result")).to_contain_text("already recorded")
                    passed(
                        "Explicit GUI calibration decodes the existing build and reports reused measurements"
                    )
                    page.get_by_role("button", name="Register destination…", exact=True).click()
                    page.get_by_label("Destination directory", exact=True).fill(str(base / "disk"))
                    page.get_by_label("Cartridge barcode or disk ID (optional)", exact=True).fill(
                        "GUI-DISK-001"
                    )
                    page.get_by_role("button", name="Register", exact=True).click()
                    expect(page.locator("#destination-list")).to_contain_text(
                        "Backup disk", timeout=15000
                    )
                    page.get_by_role("button", name="Copy…", exact=True).first.click()
                    page.get_by_role("button", name="Review copy", exact=True).click()
                    expect(
                        page.get_by_role(
                            "heading", name="Final destination · this replica", exact=True
                        )
                    ).to_be_visible(timeout=15000)
                    page.get_by_role("button", name="Confirm copy", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "copy: COPY_READBACK", timeout=30000
                    )
                    passed("Destination registration, identity review, copy and decoded readback")
                    replicas = list((base / "disk" / "AP20-archives").glob("replica-*"))
                    assert len(replicas) == 1
                    page.get_by_role("button", name="Verify copy…", exact=True).first.click()
                    page.get_by_label("Verification context", exact=True).select_option(
                        "after_remount"
                    )
                    page.get_by_label("Verification note (optional)", exact=True).fill(
                        "Synthetic GUI context declaration; no physical remount performed"
                    )
                    page.get_by_role("button", name="Review verification", exact=True).click()
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "GUI-DISK-001", timeout=15000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text("operator declarations")
                    page.get_by_role(
                        "button", name="Confirm replica verification", exact=True
                    ).click()
                    expect(page.locator("#dialog-title")).to_have_text(
                        "Replica verification history", timeout=30000
                    )
                    expect(page.locator("#dialog-body")).to_contain_text(
                        "Synthetic GUI context declaration", timeout=15000
                    )
                    page.keyboard.press("Escape")
                    passed(
                        "Reviewed replica readback records declared context and a separate paginated history event"
                    )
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
                    page.get_by_role("button", name="4 Recover", exact=True).click()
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
                    page.get_by_role("button", name="Review restoration…", exact=True).click()
                    page.get_by_role("button", name="Confirm restore", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text(
                        "RESTORED_VERIFIED", timeout=30000
                    )
                    passed(
                        "Recovery from copied artifacts through GUI; no original DB required by reader"
                    )
                    index = json.loads((replicas[0] / "ARCHIVE.json").read_text())
                    ns = index["sources"][0]["namespace"]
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
                    if a.parity_percent:
                        # Damage only an owned disposable fixture after its full
                        # recovery comparison. Real contents remain intact.
                        sidecar = next(
                            item["path"]
                            for receipt in built_receipts
                            for item in receipt.get("sidecars", [])
                        )
                        (replicas[0] / sidecar).unlink()
                        page.get_by_role("button", name="3 Archive", exact=True).click()
                        page.get_by_role("button", name="Verify copy…", exact=True).first.click()
                        page.get_by_role("button", name="Review verification", exact=True).click()
                        page.get_by_role(
                            "button", name="Confirm replica verification", exact=True
                        ).click()
                        expect(page.locator("#notice")).to_contain_text(
                            "PAR2 protection is degraded", timeout=30000
                        )
                        expect(page.locator("#dialog-body")).to_contain_text(
                            "Degraded PAR2 protection", timeout=15000
                        )
                        page.keyboard.press("Escape")
                        passed(
                            "Missing real parity sidecar stays visible in replica completion and history"
                        )
                    page.set_viewport_size({"width": 390, "height": 844})
                    page.get_by_role("button", name="2 Plan", exact=True).click()
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(out / "plan-mobile.png"), full_page=True)
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth+1"
                    )
                    passed("Narrow screen stacks panels without page-level horizontal overflow")
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    page.get_by_text("File", exact=True).first.click()
                    page.get_by_role("button", name="Export workspace…", exact=True).click()
                    page.get_by_label("New output filename", exact=True).fill(
                        str(base / "portable.ap20")
                    )
                    page.get_by_role("button", name="Export", exact=True).click()
                    expect(page.locator("#notice")).to_contain_text("Exported:", timeout=15000)
                    assert (base / "portable.ap20").exists()
                    passed("Unified File export produces a real portable workspace bundle")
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
            server.shutdown()
            server.server_close()
            server.tasks.close()
            thread.join()
            method = "Native localhost navigation with actual assets and server headers; synthetic sources. Browser sandbox enabled. Only completed checks are recorded."
            (out / "gui-validation.json").write_text(
                json.dumps(
                    {
                        "source_commit": os.environ.get("GITHUB_SHA"),
                        "product_version": __version__,
                        "status": outcome,
                        "browser": a.browser,
                        "browser_version": browser_version,
                        "playwright_version": importlib.metadata.version("playwright"),
                        "python": platform.python_version(),
                        "platform": platform.platform(),
                        "forced_dialog_fallback": a.force_fallback_dialog,
                        "parity_percent": a.parity_percent,
                        "user_xattrs_requested": a.user_xattrs,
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
