"""Stop a disposable child service and reproduce a later proposal from a checked save.

Run with the kit root and its tests directory on PYTHONPATH. Linux only.
The script uses a new temporary tree and a new screenshot directory.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from playwright.sync_api import sync_playwright, expect
from approval_helpers import reviewed_app, approved_call
from archivist import __version__
from archivist.util import Problem


def start(port=0):
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            """
from approval_helpers import reviewed_app
from archivist.web import make_server
from pathlib import Path
import sys
srv=make_server(reviewed_app(Path(sys.argv[1])),int(sys.argv[2]))
print(srv.server_port)
try: srv.serve_forever()
finally:
    srv.tasks.close()
    srv.server_close()
""",
            str(workspace),
            str(port),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        listening = int(proc.stdout.readline())
    except (ValueError, OSError):
        proc.kill()
        proc.wait()
        raise
    return proc, listening


out = Path(sys.argv[1]).resolve()
out.mkdir()
result = {
    "product": __version__,
    "test": "disposable local service, forced exit after saved and unsaved proposals",
}
with tempfile.TemporaryDirectory() as td:
    base = Path(td).resolve()
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
    source = base / "Sessions"
    workspace = base / "Control"
    saved = base / "Recordings.ap2"
    revised = base / "Recovered.ap2"
    expected = {}
    for folder in range(32):
        for n in range(64):
            name = f"Session {folder:02d}/Batch {n // 16}/note {n:02d}.txt"
            f = source / name
            f.parent.mkdir(parents=True, exist_ok=True)
            expected[name] = ("Recording notes for " + name + "\n").encode() * 32
            f.write_bytes(expected[name])
    (source / "Empty folder").mkdir()
    result["files"] = len(expected)
    result["logical_bytes"] = sum(map(len, expected.values()))
    proc, port = start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            tab = browser.new_page(viewport={"width": 1280, "height": 860})
            tab.set_default_timeout(30000)
            errors = []
            tab.on("pageerror", lambda e: errors.append(str(e)))
            tab.goto(f"http://127.0.0.1:{port}/")

            def press(label):
                tab.get_by_role("button", name=label, exact=True).click()

            def put(label, value):
                tab.get_by_label(label, exact=True).fill(str(value))

            def submit():
                tab.locator("#dialog-submit").click()

            status = tab.locator("#connection-state")
            ram = tab.locator("#ram-project")
            expect(status).to_have_text("Service running")
            tab.locator("#new-scan").click()
            put("Source directory", source)
            tab.get_by_label("Keep scan in", exact=True).select_option("memory")
            tab.get_by_text("Archive settings", exact=True).click()
            tab.get_by_text("Memory and save options", exact=True).click()
            put("Plan name", "Saved session")
            tab.get_by_text("Size limits and folder grouping", exact=True).click()
            put("Prefer grouping at depth", 1)
            tab.get_by_label("After planning", exact=True).select_option("checkpoint")
            put("New project file", saved)
            tab.screenshot(path=out / "save-choice.png")
            submit()
            expect(tab.locator("#dialog-title")).to_have_text("Review RAM project save")
            expect(tab.locator("#dialog-body")).to_contain_text("working project stays in RAM")
            assert not saved.exists()
            submit()
            expect(ram).to_have_text("RAM · Copy saved")
            result["export_bytes"] = saved.stat().st_size
            tab.screenshot(path=out / "checked-save.png")
            source.rename(base / "Offline")
            press("Adjust grouping…")
            put("Plan name", "Recorded changes")
            put("Prefer grouping at depth", 2)
            submit()
            expect(tab.locator("#dialog-body")).to_contain_text("2 proposals")
            expect(ram).to_have_text("RAM · Unsaved")
            tab.keyboard.press("Escape")
            # Terminate only this fixture child. There is no external PID input.
            proc.kill()
            result["forced_exit_code"] = proc.wait(timeout=6)
            expect(status).to_have_text("Disconnected · reconnecting")
            expect(tab.locator("#task-phase")).to_have_text("Activity unknown")
            expect(ram).to_be_disabled()
            expect(ram).to_have_text("RAM · Unknown")
            tab.screenshot(path=out / "lost-service.png")
            proc, reused = start(port)
            assert port == reused
            expect(status).to_have_text("Session changed · reload this page")
            tab.screenshot(path=out / "new-service.png")
            tab.reload()
            expect(status).to_have_text("Service running")
            expect(ram).to_be_hidden()
            tab.locator("#file-menu summary").click()
            tab.locator("[data-file=recover-ram]").click()
            expect(tab.locator("#dialog-title")).to_have_text("Recover RAM project")
            expect(tab.locator("#dialog-body")).to_contain_text(str(saved))
            choices = tab.get_by_label("Saved project or later change", exact=True)
            expect(choices.locator("option")).to_have_count(2)
            choices.select_option(index=1)
            expect(tab.locator("#dialog-body")).to_contain_text("open the saved proposal")
            choices.select_option(index=0)
            expect(tab.locator("#dialog-body")).to_contain_text("reproduce 1 change")
            for width in (320, 390, 768, 1280):
                tab.set_viewport_size({"width": width, "height": 860})
                assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                if width in (390, 1280):
                    tab.screenshot(path=out / f"recover-{width}.png")
            put("RAM per database · MiB", 32)
            press("Recover in RAM")
            expect(tab.locator("#dialog-body")).to_contain_text("Recovered in RAM")
            expect(tab.locator("#dialog-body")).to_contain_text("2 proposals")
            expect(ram).to_have_text("RAM · Unsaved")
            tab.screenshot(path=out / "replayed.png")
            press("Save project…")
            put("New RAM project file", revised)
            submit()
            expect(tab.locator("#dialog-body")).to_contain_text(str(revised))
            assert not revised.exists()
            submit()
            expect(ram).to_have_text("RAM · Copy saved")
            expect(tab.locator("#dialog-title")).to_have_text("RAM plan results")
            result["recovered_bytes"] = revised.stat().st_size
            press("Close RAM project…")
            press("Close project")
            expect(ram).to_be_hidden()
            tab.locator("#file-menu summary").click()
            tab.locator("[data-file=quit]").click()
            submit()
            expect(tab.locator("#service-title")).to_be_visible()
            assert proc.wait(timeout=10) == 0
            assert not errors, errors
            browser.close()
            result["old_tab_refused_and_reload_empty"] = True
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    original = reviewed_app(workspace)
    assert not original.call("plans") and not original.call("scans")
    jobs = original.call("jobs", {"limit": 100})
    assert sum(1 for j in jobs if j["action"] == "ram_plan") == 2
    assert sum(1 for j in jobs if j["action"] == "export") == 2
    assert all(j["state"] == "COMPLETE" for j in jobs)
    records = [
        original.call("job", dict(job_id=j["id"]))["result"]
        for j in jobs
        if j["action"] == "ram_plan"
    ]
    assert records[0]["plan"]["fingerprint"] == records[1]["plan"]["fingerprint"]
    assert records[0]["plan"]["id"] != records[1]["plan"]["id"]
    result["reproduced_fingerprint"] = records[0]["plan"]["fingerprint"]
    result["accepted_exports"] = 2
    result["journal_actions"] = [(j["action"], j["state"]) for j in jobs]
    dest = base / "Imported project"
    initial = base / "Initial"
    approved_call(original, "import", dict(input=str(saved), output=str(initial)))
    assert [p["label"] for p in reviewed_app(initial).call("plans")] == ["Saved session"]
    approved_call(original, "import", dict(input=str(revised), output=str(dest)))
    app = reviewed_app(dest)
    plans = app.call("plans")
    assert sorted(p["label"] for p in plans) == ["Recorded changes", "Saved session"]
    (changed,) = [p for p in plans if p["label"] == "Recorded changes"]
    assert changed["fingerprint"] == result["reproduced_fingerprint"]
    result["recovered_plans"] = [p["label"] for p in plans]
    (base / "Offline").rename(source)
    args = dict(plan_id=changed["id"], output=str(base / "Stage"))
    try:
        app.call("preflight_build", args)
    except Problem as exc:
        assert exc.code == "SOURCE_UNBOUND", exc.code
        result["first_preflight"] = exc.code
    else:
        raise AssertionError("source should need explicit binding")
    source_id = app.call("scans")[0]["source_id"]
    approved_call(app, "bind", dict(source_id=source_id, root=str(source)))
    built = approved_call(app, "build", args)
    disk = approved_call(app, "destination", dict(path=str(base / "Copy"), label="Test disk"))
    replica = approved_call(app, "copy", dict(bundle=built["path"], destination=disk["id"]))
    result["copy"] = replica["state"]
    assert replica["state"] == "COPY_READBACK"
    location = Path(replica["path"])
    namespace = app.call("packages", {"plan_id": args["plan_id"]})["sources"][0]["namespace"]
    for path in [source, workspace, dest, saved, revised, initial, base / "Stage"]:
        path.rename(path.with_name("unavailable-" + path.name))
    scratch = base / "Scratch"
    scratch.mkdir()
    restore = base / "Restored"
    subprocess.run(
        [
            sys.executable,
            "-I",
            str(location / "RESTORE.py"),
            "--scratch",
            str(scratch),
            "--yes",
            str(location),
            "--to",
            str(restore),
        ],
        cwd=base,
        check=True,
        capture_output=True,
        timeout=150,
    )
    root = restore / namespace
    recovered = {
        p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
    }
    assert expected == recovered and (root / "Empty folder").is_dir()
    result["restored_files"] = len(recovered)
    result["empty_directory"] = True
    result["status"] = "PASS"
    print(json.dumps(result, indent=2))
    (out / "restart.json").write_text(json.dumps(result, indent=2) + "\n")
