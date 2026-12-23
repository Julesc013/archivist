"""Exercise saved-plan editing through a running app at desktop and mobile widths."""

from pathlib import Path
import json
import os
import tempfile
import threading
import subprocess
import sys
from playwright.sync_api import sync_playwright, expect
from approval_helpers import approved_call, reviewed_app
from archivist import __commit__, __version__
from archivist.web import make_server

assert __debug__
out = Path(os.environ["OUT"])
out.mkdir(exist_ok=True)
report = dict(commit=__commit__, version=__version__, actions=[])
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    os.environ["ARCHIVIST_CONFIG_HOME"] = str(d / "cfg")
    source = d / "Vault"
    (source / "Letters").mkdir(parents=True)
    (source / "Map").mkdir()
    for i in range(123):
        (source / "Letters" / f"page-{i:03d}.txt").write_bytes((f"{i} test\n".encode() * i))
    (source / "Map" / "key.zip").write_bytes(b"map bytes")
    app = reviewed_app(d / "Project")
    sid = approved_call(app, "scan", dict(root=str(source)))["snapshot_id"]
    initial = approved_call(
        app,
        "plan",
        dict(
            snapshots=[sid],
            policy=dict(codec="gzip", level=4, minimum=0, target=2000000, maximum=4000000),
        ),
    )
    server = make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            b = playwright.chromium.launch(
                executable_path=os.environ["ARCHIVIST_TEST_CHROMIUM"], chromium_sandbox=True
            )
            p = b.new_page(viewport=dict(width=1240, height=860))
            p.set_default_timeout(14000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            plan = p.locator("#plan-select")

            def groups():
                return {
                    r["id"]: r
                    for r in app.call("packages", dict(plan_id=plan.input_value(), kind="data"))[
                        "packages"
                    ]
                }

            def choose(pid, width=1240):
                p.set_viewport_size(dict(width=width, height=860))
                row = p.locator(f'#package-rows tr[data-select="{pid}"]')
                row.focus()
                row.press("Enter")
                expect(p.locator("#package-name")).to_contain_text(pid)
                if p.locator("#edit-groups").get_attribute("aria-pressed") != "true":
                    p.locator("#edit-groups").click()
                expect(p.locator("#lock-package")).to_be_enabled()

            def approve(action, fragment):
                previous = plan.input_value()
                expect(p.locator("#dialog-body")).to_contain_text(fragment)
                assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                p.screenshot(path=out / (action + ".png"))
                p.locator("#dialog-submit").click()
                expect(plan).not_to_have_value(previous, timeout=22000)
                expect(p.locator("#dialog")).to_be_hidden()
                expect(p.locator("#package-rows tr").first).to_be_visible()
                result = groups()
                assert sum(g["file_count"] for g in result.values()) == 124
                report["actions"].append(
                    dict(
                        action=action,
                        width=p.viewport_size["width"],
                        groups=[
                            (r["file_count"], r["codec"], r["level"], r.get("locked", False))
                            for r in result.values()
                        ],
                    )
                )
                print(report["actions"][-1], flush=True)
                return result

            try:
                p.goto(f"http://127.0.0.1:{server.server_port}/#view=plan")
                expect(p.locator("#connection-state")).to_have_text("Service running")
                expect(plan).to_have_value(initial["id"])
                docs = next(k for k, r in groups().items() if r["anchor"] == "Letters")
                expect(p.locator("#split-package")).to_be_hidden()
                choose(docs)
                p.locator("#split-package").click()
                n = p.get_by_label("Files in first group", exact=True)
                n.fill("123")
                p.get_by_role("button", name="Review split", exact=True).click()
                expect(p.locator("#encoding-editor")).to_contain_text("Choose a whole number")
                expect(p.locator("#dialog")).to_be_hidden()
                n.fill("101")
                p.get_by_role("button", name="Review split", exact=True).click()
                split = approve("split", "101 files ending with")
                assert split[docs]["file_count"] == 101
                added = next(k for k, r in split.items() if r["file_count"] == 22)
                choose(docs, 390)
                p.locator("#lock-package").click()
                locked = approve("lock", "Lock " + docs)
                assert locked[docs]["locked"]
                choose(docs, 320)
                expect(p.locator("#split-package")).to_be_disabled()
                expect(p.locator("#edit-codec")).to_be_disabled()
                expect(p.locator("#sample-codec")).to_be_enabled()
                expect(p.locator("#lock-package")).to_have_text("Unlock group")
                p.locator("#bulk-codec").click()
                p.get_by_label("Compression level", exact=True).press("ArrowRight")
                p.locator("#dialog-submit").click()
                changed = approve("level", "Skipped 1 locked group")
                assert changed[docs]["level"] == 4 and changed[added]["level"] == 5
                p.get_by_role("button", name="Compare changes", exact=True).click()
                expect(p.locator("#dialog-body")).to_contain_text("Encoding")
                p.keyboard.press("Escape")
                choose(docs, 1240)
                p.locator("#lock-package").click()
                unlocked = approve("unlock", "Unlock " + docs)
                assert not unlocked[docs].get("locked")
                p.get_by_role("button", name="Compare changes", exact=True).click()
                expect(p.locator("#dialog-body")).to_contain_text("Unlocked " + docs)
                p.keyboard.press("Escape")
                choose(docs, 1240)
                p.locator("#edit-codec").click()
                p.locator("#encoding-editor input[type=range]").press("ArrowRight")
                p.get_by_role("button", name="Save revision", exact=True).click()
                updated = approve("align", "gzip level 5")
                assert updated[docs]["level"] == 5
                choose(docs, 1240)
                for key in (docs, added):
                    p.get_by_label("Select " + key, exact=True).check()
                p.locator("#merge-packages").click()
                final = approve("merge", "123 files")
                assert final[docs]["file_count"] == 123 and added not in final and not errors, (
                    errors
                )
                report["page_errors"] = errors
                last = plan.input_value()
            except BaseException:
                print(p.locator("body").inner_text()[-1000:], flush=True)
                p.screenshot(path=out / "edit-error.png")
                raise
            finally:
                b.close()
    finally:
        server.shutdown()
        server.tasks.close()
        server.server_close()
    stage = approved_call(app, "build", dict(plan_id=last, output=str(d / "Stage")))
    source.rename(d / "Originals")
    (d / "Project").rename(d / "Offline")
    dst = d / "Restored"
    (d / "scratch").mkdir()
    verify = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(Path(stage["path"]) / "RESTORE.py"),
            stage["path"],
            "--to",
            str(dst),
            "--scratch",
            str(d / "scratch"),
            "--yes",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    report["readback"] = json.loads(verify.stdout)["destination_readback"]
    assert report["readback"]["files"] == 124
    (tree,) = (q for q in dst.iterdir() if q.is_dir())

    def contents(root):
        return {str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file()}

    assert contents(tree) == contents(d / "Originals")
    report.update(restored_files=len(contents(tree)), status="PASS")
    (out / "desktop.json").write_text(json.dumps(report, indent=2))
