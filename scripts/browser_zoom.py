"""Check browser page zoom in a new disposable Chromium profile."""

from __future__ import annotations

import json

from scripts.release_support import native_zoom_evidence


def check(chromium, work, url, review):
    """Use the browser zoom API. No access to files, sites or the user's browser."""
    extension = work / "zoom"
    extension.mkdir()
    manifest = {
        "manifest_version": 3,
        "name": "Archivist zoom test",
        "version": "1.0",
        "background": {"service_worker": "zoom.js"},
    }
    (extension / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (extension / "zoom.js").write_text(
        "chrome.runtime.onInstalled.addListener(() => {});", encoding="utf-8"
    )
    errors = []
    with chromium.launch_persistent_context(
        str(work / "zoom-profile"),
        channel="chromium",
        chromium_sandbox=True,
        headless=True,
        no_viewport=True,
        args=[
            "--window-size=1366,900",
            f"--disable-extensions-except={extension}",
            f"--load-extension={extension}",
        ],
    ) as context:
        context.set_default_timeout(15000)
        workers = context.service_workers
        worker = workers[0] if workers else context.wait_for_event("serviceworker")
        page = context.pages[0] if context.pages else context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.locator("#new-scan").wait_for(state="visible")
        page.bring_to_front()
        before = page.evaluate("() => ({width: innerWidth, ratio: devicePixelRatio})")
        zoom = worker.evaluate("""async () => {
            const [tab, extra] = await chrome.tabs.query({active: true});
            if (!tab || extra) throw new Error('Expected a single active tab');
            const initial = await chrome.tabs.getZoom(tab.id);
            await chrome.tabs.setZoom(tab.id, 2);
            return {initial, actual: await chrome.tabs.getZoom(tab.id)};
        }""")
        page.wait_for_function(
            """start => Math.abs(devicePixelRatio - start.ratio * 2) < 0.01 &&
                       Math.abs(2 * innerWidth - start.width) <= 2""",
            arg=before,
        )
        keyboard, display = review(page)
        evidence = dict(
            **zoom,
            before=before,
            after={key: display[key] for key in ("width", "ratio", "scroll")},
            pinch=page.evaluate("visualViewport.scale"),
            keyboard=keyboard,
            focus_returned=True,
            accessible_review=True,
        )
        native_zoom_evidence(evidence)
    assert not errors, errors
    return evidence
