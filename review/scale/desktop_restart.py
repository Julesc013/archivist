"""Stop a disposable child service after two plans and recover the saved one.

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
    saved = base / "Recordings.ap20"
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
            tab.locator("#trial-source").click()
            put("Folder to plan", source)
            put("Plan name", "Saved session")
            put("Prefer grouping at depth", 1)
            submit()
            expect(ram).to_have_text("RAM · Unsaved")
            press("Save project…")
            put("New RAM project file", saved)
            submit()
            expect(tab.locator("#dialog-title")).to_have_text("Review RAM project save")
            assert not saved.exists()
            submit()
            expect(ram).to_have_text("RAM · Copy saved")
            result["export_bytes"] = saved.stat().st_size
            tab.screenshot(path=out / "checked-save.png")
            press("Adjust grouping…")
            put("Plan name", "Unsaved changes")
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
            expect(tab.locator("#trial-source")).to_be_disabled()
            expect(tab.locator("#ram-hint")).to_contain_text("Reconnect")
            tab.screenshot(path=out / "lost-service.png")
            proc, reused = start(port)
            assert port == reused
            expect(status).to_have_text("Session changed · reload this page")
            tab.screenshot(path=out / "new-service.png")
            tab.reload()
            expect(status).to_have_text("Service running")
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
    assert sum(1 for j in jobs if j["action"] == "export") == 1
    result["accepted_plans"] = 2
    result["accepted_exports"] = 1
    result["journal_actions"] = [(j["action"], j["state"]) for j in jobs]
    dest = base / "Imported project"
    approved_call(original, "import", dict(input=str(saved), output=str(dest)))
    app = reviewed_app(dest)
    plans = app.call("plans")
    assert len(plans) == 1 and plans[0]["label"] == "Saved session"
    result["recovered_plans"] = [p["label"] for p in plans]
    args = dict(plan_id=plans[0]["id"], output=str(base / "Stage"))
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
    for path in [source, workspace, dest, saved, base / "Stage"]:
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
