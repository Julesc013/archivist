"""Exercise reviewed retry of real disk copies in a disposable Linux service.

Set PYTHONPATH to the kit and its tests directory. Only this test's own service
child can be terminated. A callback holds the specified real copy boundary.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from approval_helpers import approved_arguments, approved_call, reviewed_app
from archivist import __version__, recovery
from archivist.progress import Progress
from archivist.web import make_server
from playwright.sync_api import expect, sync_playwright

OFFSET = 6 * 1024**2
CASES = ("pause", "cancel", "stream", "before", "after")


def serve(base, mode, port):
    app = reviewed_app(base / "Workspace")
    server = make_server(app, port)
    hit = threading.Event()
    release = threading.Event()
    advance, publish = Progress.advance, recovery.publish_new

    def wait():
        hit.set()
        if not release.wait(90):
            raise RuntimeError("No checkpoint acknowledgement")

    def checkpoint(progress, amount, path=""):
        advance(progress, amount, path)
        if (
            mode in ("stream", "pause", "cancel")
            and progress.name == "Copy archive object"
            and progress.done == OFFSET
        ):
            wait()

    def publish_set(source, target):
        whole = (
            Path(target).name.startswith("replica-") and Path(target).parent.name == "AP20-archives"
        )
        if whole and mode == "before":
            wait()
        publish(source, target)
        if whole and mode == "after":
            wait()

    if mode == "restart":
        print(server.server_port, flush=True)
        try:
            server.serve_forever()
        finally:
            server.tasks.close()
            server.server_close()
        return
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        args = json.loads((base / "copy.json").read_text())
        with patch.object(Progress, "advance", checkpoint), patch.object(
            recovery, "publish_new", publish_set
        ):
            job = server.tasks.submit("copy", approved_arguments(app, "copy", args))
            assert hit.wait(30), server.tasks.list(job)[0].get("error")
            print(server.server_port, flush=True)
            if sys.stdin.readline().strip() == "continue":
                release.set()
                thread.join(90)
    finally:
        release.set()
        server.shutdown()
        thread.join()
        server.tasks.close()
        server.server_close()


def start(base, mode, port=0):
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "from copy_recovery import serve,Path,sys; serve(Path(sys.argv[1]),sys.argv[2],int(sys.argv[3]))",
            str(base),
            mode,
            str(port),
        ],
        cwd=Path(__file__).resolve().parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        return proc, int(proc.stdout.readline())
    except BaseException:
        proc.kill()
        proc.wait()
        raise


def exercise(base, case, captures, browser):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    source = base / "Originals"
    source.mkdir()
    expected = bytes(range(256)) * 65536
    (source / "recording.wav").write_bytes(expected)
    app = reviewed_app(base / "Workspace")
    scan = approved_call(app, "scan", {"root": str(source)})
    plan = approved_call(
        app, "plan", {"snapshots": [scan["snapshot_id"]], "policy": {"codec": "none"}}
    )
    build = approved_call(app, "build", {"plan_id": plan["id"], "output": str(base / "Stage")})
    media = base / "Replica"
    allocation = app.call(
        "allocate", {"plan_id": plan["id"], "media": [{"id": "one", "capacity": 100_000_000}]}
    )
    capacity = allocation["media"][0]["used"]
    disk = approved_call(
        app, "destination", {"path": str(media), "label": "Test disk", "capacity": capacity}
    )
    args = {"destination": disk["id"], "bundle": build["path"]}
    (base / "copy.json").write_text(json.dumps(args))
    review = app.call("preflight_copy", args)
    assert review["estimated_additional_bytes"] == capacity
    final = Path(review["target"])
    record = {"case": case, "capacity_bytes": capacity}
    page = browser.new_page(viewport={"width": 1280, "height": 840})
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    status = page.locator("#connection-state")
    phase = page.locator("#task-phase")

    def press(label):
        page.get_by_role("button", name=label, exact=True).click()

    proc, port = start(base, case)
    try:
        page.goto(f"http://127.0.0.1:{port}/#view=copy")
        expect(status).to_have_text("Service running")
        assert final.exists() == (case == "after")
        fragments = [p for p in media.rglob("*.partial-*") if p.is_file()]
        if case in ("pause", "cancel", "stream"):
            expect(page.locator("#task-progress")).to_have_js_property("value", OFFSET)
            (fragment,) = fragments
            assert fragment.stat().st_size == OFFSET
            identity = fragment.stat().st_ino
        else:
            assert fragments == []
        if case in ("pause", "cancel"):
            page.locator("#" + case + "-task").click()
            expect(page.locator("#task-metrics")).to_contain_text(
                "pause requested" if case == "pause" else "cancellation requested"
            )
            page.screenshot(path=captures / (case + "-requested.png"))
            proc.stdin.write("continue\n")
            proc.stdin.flush()
            expect(phase).to_contain_text("paused" if case == "pause" else "cancelled")
        else:
            proc.kill()
            record["exit_code"] = proc.wait(timeout=5)
            expect(status).to_have_text("Disconnected · reconnecting")
            proc, again = start(base, "restart", port)
            assert again == port
            expect(status).to_have_text("Session changed · reload this page")
            page.reload()
            expect(status).to_have_text("Service running")
        page.locator("#show-activity").click()
        expect(page.locator("#jobs-list")).to_contain_text(
            {"pause": "paused", "cancel": "cancelled"}.get(case, "interrupted"), ignore_case=True
        )
        press("Review recovery…")
        expect(page.locator("#dialog-title")).to_have_text("Review job recovery")
        record["review"] = page.locator("#dialog-body p").first.inner_text()
        if fragments:
            assert f"{OFFSET:,} bytes" in record["review"], record
        page.screenshot(path=captures / (case + "-retry.png"))
        press("Retry this job")
        expect(phase).to_have_text("Copy · complete", timeout=30000)
        page.locator("#file-menu summary").click()
        page.locator("[data-file=quit]").click()
        page.locator("#dialog-submit").click()
        expect(page.locator("#service-title")).to_be_visible()
        assert proc.wait(timeout=10) == 0
        assert not errors, errors
    except Exception:
        print(record, phase.text_content(), page.locator("#notice").text_content(), flush=True)
        page.screenshot(path=captures / (case + "-error.png"))
        raise
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        page.close()
    app = reviewed_app(base / "Workspace")
    (job,) = app.call("jobs", {"limit": 100})
    job = app.call("job", {"job_id": job["id"]})
    assert job["attempt_count"] == 2 and job["state"] == "COMPLETE"
    attempts = [r["state"] for r in reversed(job["attempts"])]
    assert attempts == [
        {"pause": "PAUSED", "cancel": "CANCELLED"}.get(case, "INTERRUPTED"),
        "COMPLETE",
    ], attempts
    result = job["result"]
    assert (
        result["state"] == "COPY_READBACK"
        and result["verification"]["state"] == "CONTENTS_VERIFIED"
    )
    assert len(app.call("replicas")) == 1
    assert list(final.parent.iterdir()) == [final] and not list(final.rglob("*.partial-*"))
    if fragments:
        assert any(p.stat().st_ino == identity for p in final.rglob("payload.tar"))
    assert result["reused"] == (case == "after")
    if case == "after":
        assert result["catalogue_reconciled"]
    for path in (source, base / "Workspace", base / "Stage"):
        path.rename(base / ("offline-" + path.name))
    scratch = base / "Scratch"
    scratch.mkdir()
    restored = base / "Restore"
    subprocess.run(
        [
            sys.executable,
            "-I",
            str(final / "RESTORE.py"),
            "--yes",
            "--scratch",
            str(scratch),
            str(final),
            "--to",
            str(restored),
        ],
        check=True,
        capture_output=True,
        cwd=base,
        timeout=90,
    )
    (output,) = [p for p in restored.rglob("*") if p.is_file()]
    assert output.name == "recording.wav" and output.read_bytes() == expected
    record.update(
        attempts=attempts,
        reused_replica=result["reused"],
        checked_prefix_bytes=OFFSET if fragments else 0,
        restored_bytes=len(expected),
        replicas=1,
        orphan_streams=0,
        readback=result["state"],
    )
    print(record, flush=True)
    return record


if __name__ == "__main__":
    output = Path(sys.argv[1]).resolve()
    output.mkdir()
    cases = sys.argv[2:] or CASES
    assert set(cases) <= set(CASES)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
        )
        results = []
        try:
            for case in cases:
                with TemporaryDirectory() as name:
                    results.append(exercise(Path(name).resolve(), case, output, browser))
        finally:
            browser.close()
    (output / "copy-recovery.json").write_text(
        json.dumps({"product": __version__, "checks": results}, indent=2) + "\n"
    )
