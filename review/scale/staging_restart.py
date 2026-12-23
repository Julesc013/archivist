"""Linux staging and recovery exercise for this extracted portable build.
Run from the extracted kit with the kit and its tests directory on PYTHONPATH.
Only the test's own isolated child can be stopped.
"""

import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from approval_helpers import approved_arguments, approved_call, reviewed_app
from archivist import __version__, recovery
from archivist.progress import Progress
from archivist.web import make_server
from playwright.sync_api import expect, sync_playwright

OFFSET = 6 * 1024**2
MODES = ("writing", "before", "after")


def serve(base, mode, port):
    app = reviewed_app(base / "Workspace")
    server = make_server(app, port)
    hit = threading.Event()
    advance, publish = Progress.advance, recovery.publish_new

    def hold():
        hit.set()
        if not threading.Event().wait(100):
            raise RuntimeError("Expected test process to stop during the holding interval")

    def checkpoint(progress, amount, path=""):
        advance(progress, amount, path)
        if mode == "writing" and progress.name.startswith("Build ") and progress.done >= OFFSET:
            hold()

    def publish_set(source, target):
        payload = Path(source).is_dir() and any(Path(source).glob("payload.*"))
        if payload and mode == "before":
            hold()
        publish(source, target)
        if payload and mode == "after":
            hold()

    if mode == "restart":
        print(server.server_port, flush=True)
        try:
            server.serve_forever()
        finally:
            server.tasks.close()
            server.server_close()
        return
    with patch.object(Progress, "advance", checkpoint), patch.object(
        recovery, "publish_new", publish_set
    ):
        args = json.loads((base / "args.json").read_text())
        job = server.tasks.submit("build", approved_arguments(app, "build", args))
        for n in range(65):
            if hit.wait(0.5):
                break
            row = server.tasks.list(job)[0]
            assert row["state"] in ("QUEUED", "RUNNING"), row.get("error")
        assert hit.is_set()
        print(server.server_port, flush=True)
        server.serve_forever()


def start(base, mode, port=0):
    proc = subprocess.Popen(
        [sys.executable, "-u", __file__, "child", str(base), mode, str(port)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        return proc, int(proc.stdout.readline())
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise


def exercise(browser, base, codec, mode, folder):
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    src, stage, work = base / "Originals", base / "Stage", base / "Workspace"
    src.mkdir()
    data = random.Random(429).randbytes(12 * 1024**2 + 193)
    (src / "sample.bin").write_bytes(data)
    app = reviewed_app(work)
    scan = approved_call(app, "scan", dict(root=str(src)))
    plan = approved_call(
        app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=dict(codec=codec))
    )
    args = dict(plan_id=plan["id"], output=str(stage))
    first = app.call("preflight_build", args)
    (base / "args.json").write_text(json.dumps(args))
    page = browser.new_page(viewport={"width": 390 if mode == "writing" else 1270, "height": 840})
    page.set_default_timeout(15000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    status = page.locator("#connection-state")
    phase = page.locator("#task-phase")

    def press(label):
        page.get_by_role("button", name=label, exact=True).click()

    record = dict(codec=codec, mode=mode)
    proc, port = start(base, mode)
    try:
        page.goto(f"http://127.0.0.1:{port}/#view=archive")
        expect(status).to_have_text("Service running")
        expect(phase).to_contain_text("Staging")
        record["headline"] = phase.inner_text()
        proc.kill()
        assert proc.wait(timeout=10) == -9
        expect(status).to_have_text("Disconnected · reconnecting")
        (original,) = [p for p in stage.rglob("payload.*") if p.stat().st_size > 1024**2]
        before = original.stat()
        record["first_bytes"] = before.st_size
        assert (".partial-" in str(original)) == (mode != "after")
        current = reviewed_app(work).call("preflight_build", args)
        record["changed"] = sorted(
            k
            for k, v in first["approval_components"].items()
            if current["approval_components"].get(k) != v
        )
        if first["write_targets"] != current["write_targets"]:
            record["changed"].append("write_targets")
        assert (current["approval"] != first["approval"]) == bool(record["changed"])
        proc, again = start(base, "restart", port)
        assert again == port
        expect(status).to_have_text("Session changed · reload this page")
        page.reload()
        expect(status).to_have_text("Service running")
        page.locator("#show-activity").click()
        expect(page.locator("#jobs-list")).to_contain_text("interrupted", ignore_case=True)
        press("Review recovery…")
        expect(page.locator("#dialog-title")).to_have_text("Review job recovery")
        review = page.locator("#dialog-body p").first
        record["review"] = review.inner_text()
        page.screenshot(path=folder / (codec + "-" + mode + ".png"))
        if record["changed"]:
            assert "Staging evidence changed" in record["review"]
            assert page.get_by_role("button", name="Retry this job", exact=True).count() == 0
            press("Review build again…")
            expect(page.locator("#dialog-title")).to_have_text("Review build")
            expect(page.locator("#dialog-body")).to_contain_text(str(stage))
            assert original.stat().st_mtime_ns == before.st_mtime_ns
            press("Confirm build")
        else:
            assert "Completed packages must pass verification" in record["review"]
            press("Retry this job")
        expect(phase).to_have_text("Build · complete", timeout=30000)
        if record["changed"]:
            expect(page.locator("#notice")).to_contain_text("build: COMPLETE")
        page.locator("#file-menu summary").click()
        page.locator("[data-file=quit]").click()
        page.locator("#dialog-submit").click()
        expect(page.locator("#service-title")).to_be_visible()
        assert proc.wait(timeout=10) == 0
        assert not errors, errors
    except Exception:
        print(record, phase.text_content(), page.locator("#notice").text_content(), flush=True)
        page.screenshot(path=folder / (codec + "-" + mode + "-error.png"))
        raise
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        page.close()
    app = reviewed_app(work)
    jobs = [
        app.call("job", {"job_id": x["id"]})
        for x in app.call("jobs", {"limit": 100})
        if x["action"] == "build"
    ]
    record["jobs"] = len(jobs)
    assert len(jobs) == (2 if record["changed"] else 1)
    (job,) = [j for j in jobs if j["state"] == "COMPLETE"]
    assert sum(j["attempt_count"] for j in jobs) == 2
    record["attempts"] = sorted([r["state"] for j in jobs for r in j["attempts"]], reverse=True)
    assert record["attempts"] == ["INTERRUPTED", "COMPLETE"]
    result = job["result"]
    assert result["state"] == "COMPLETE"
    (done,) = [
        p
        for p in stage.rglob("payload.*")
        if p.stat().st_size > 1024**2 and ".partial-" not in str(p)
    ]
    left = [p for p in stage.rglob("*") if p.is_file() and ".partial-" in str(p)]
    record.update(
        packages=result["packages"],
        published_bytes=done.stat().st_size,
        retained_bytes=sum(p.stat().st_size for p in left),
        retained_files=len(left),
        reused=(done.stat().st_ino == before.st_ino),
    )
    assert record["reused"] == (mode == "after")
    assert original.stat().st_mtime_ns == before.st_mtime_ns
    assert bool(left) == (mode != "after")
    assert (
        hashlib.sha256((src / "sample.bin").read_bytes()).digest() == hashlib.sha256(data).digest()
    )
    disk = approved_call(
        app, "destination", dict(path=str(base / "Disk"), label="Disposable", capacity=100_000_000)
    )
    args = dict(bundle=result["path"], destination=disk["id"])
    target = Path(app.call("preflight_copy", args)["target"])
    copied = approved_call(app, "copy", args)
    assert (
        copied["state"] == "COPY_READBACK"
        and copied["verification"]["state"] == "CONTENTS_VERIFIED"
    )
    assert not list(target.rglob("*.partial-*"))
    assert len([p for p in target.rglob("payload.*") if p.stat().st_size > 1024**2]) == 1
    for p in (src, stage, work):
        p.rename(base / ("offline-" + p.name))
    scratch = base / "scratch"
    scratch.mkdir()
    restored = base / "Restored"
    sub = subprocess.run(
        [
            sys.executable,
            "-I",
            str(target / "RESTORE.py"),
            "--yes",
            "--scratch",
            str(scratch),
            str(target),
            "--to",
            str(restored),
        ],
        cwd=base,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert sub.returncode == 0, sub.stderr
    (out,) = [p for p in restored.rglob("*") if p.is_file()]
    assert out.name == "sample.bin" and out.read_bytes() == data
    record.update(
        replica_fragments=0,
        readback=copied["state"],
        restored=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        js_errors=errors,
    )
    print(record, flush=True)
    return record


if __name__ == "__main__":
    if sys.argv[1] == "child":
        serve(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
    else:
        assert sys.platform.startswith("linux") and __debug__
        out = Path(sys.argv[1]).resolve()
        out.mkdir()
        rows = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            try:
                for codec in sys.argv[2:] or ["none", "gzip", "zip-deflate", "7z-copy"]:
                    for mode in MODES:
                        with tempfile.TemporaryDirectory() as tmp:
                            rows.append(exercise(browser, Path(tmp).resolve(), codec, mode, out))
                            (out / "staging.json").write_text(
                                json.dumps(dict(product=__version__, cases=rows), indent=2) + "\n"
                            )
            finally:
                browser.close()
