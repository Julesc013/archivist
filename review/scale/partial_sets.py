"""Exercise a trusted portable build from two partial inputs through standalone restore.

Run in disposable Linux storage with Chromium, Playwright, par2 and zstd.
Only pass an Archivist ZIP built from a trusted checkout. This program runs it.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import zipfile


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: partial_sets.py PORTABLE_ZIP CHROMIUM_EXECUTABLE")
    with tempfile.TemporaryDirectory(prefix="archivist-repack-") as temp:
        base = Path(temp).resolve()
        if not __debug__:
            raise RuntimeError("Require active assertions")
        with zipfile.ZipFile(sys.argv[1]) as archive:
            archive.extractall(base)
        appdir = next(base.glob("archivist-*"))
        sys.path.insert(0, str(appdir))
        from archivist.application import Application
        from archivist.operations import approval_action
        from archivist import recovery, artifacts
        from archivist.util import Problem
        from archivist.store import Store

        assert Path(artifacts.__file__).parent.parent == appdir
        source = base / "offsite"
        files = {
            "1/big.csv": b"1,2,3,4\n" * 300000,
            "1/zero": b"",
            "1/exception.pdf": b"%PDF" + bytes(range(256)) * 350,
            "2/raw.bin": hashlib.shake_256(b"real read").digest(1500123),
            "3/📸.jpg": bytes(900000),
        }
        for rel, data in files.items():
            path = source / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (source / "empty").mkdir()
        control = base / "evidence"
        app = Application(
            control, workspace_approval=Application.review_workspace(control)["approval"]
        )

        def invoke(action, **args):
            now = app.call(approval_action(action), args)
            return app.call(action, dict(args, approval=now["approval"]))

        def replica(build, label):
            dest = invoke("destination", path=str(base / label), label=label)
            result = invoke("copy", bundle=str(build), destination=dest["id"])
            assert result["state"] == "COPY_READBACK"
            return Path(result["path"])

        obs = invoke("scan", root=str(source), backend="filesystem")
        plan = invoke(
            "plan",
            snapshots=[obs["snapshot_id"]],
            policy=dict(minimum=0, target=5000000, maximum=10000000),
        )
        groups = app.call("packages", {"plan_id": plan["id"]})["packages"]
        ids = {p["anchor"]: p["id"] for p in groups if p["kind"] == "data"}
        assert all(p["codec"] == "zstd" and p["level"] == 3 for p in groups if p["kind"] == "data")
        invoke(
            "sample",
            plan_id=plan["id"],
            package_id=ids["1"],
            max_bytes=98304,
            trial={"codec": "7z-lzma2", "level": 6},
        )
        child = invoke(
            "revise",
            plan_id=plan["id"],
            codec_changes={
                ids["1"]: {"codec": "7z-lzma2"},
                ids["2"]: {"codec": "7z-copy"},
                ids["3"]: {"codec": "zip-deflate"},
            },
        )
        with Store(control) as store:
            ident = store.one("SELECT id FROM nodes WHERE name='exception.pdf'")["id"]
        child = invoke(
            "revise", plan_id=child["id"], move={"node_ids": [ident], "target": ids["3"]}
        )
        from archivist.web import make_server
        from playwright.sync_api import sync_playwright, expect

        inputs = []
        parents = []
        for number, selection in enumerate([[ids["1"], ids["2"]], [ids["3"]]]):
            build = invoke(
                "build",
                plan_id=plan["id"],
                output=str(base / f"stage-{number}"),
                packages=selection,
                parity_percent=5,
            )
            assert build["state"] == "PARTIAL_PLAN", build
            parents.append(build["catalogue_sha256"])
            inputs.append(replica(build["path"], f"parent-replica-{number}"))
            Path(build["path"]).rename(base / f"stage-offline-{number}")
        source.rename(base / "source-offline")
        args = dict(
            plan_id=child["id"],
            output=str(base / "new-stage"),
            from_archive=[str(path) for path in inputs],
        )
        try:
            app.call("preflight_build", args)
        except Problem as e:
            assert e.code == "CONVERSION_PARITY", e
        else:
            raise AssertionError("reduced protection")
        budget = app.call("preflight_build", dict(args, parity_percent=5))["conversion_reads"]
        assert budget["maximum_passes_per_input"] == 4 and budget["repeated_inputs"] == {
            ids["1"]: 2
        }
        server = make_server(app, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        previous = os.environ.get("ARCHIVIST_CONFIG_HOME")
        os.environ["ARCHIVIST_CONFIG_HOME"] = str(base / "config")
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=sys.argv[2], chromium_sandbox=True, headless=True
                )
                version = browser.version
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: print(e, file=sys.stderr))
                try:
                    page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle")
                    page.locator("#app-shell").wait_for(state="visible")
                    page.locator('button[data-view="plan"]').click()
                    page.locator("#plan-select").select_option(child["id"])
                    expect(page.locator("#plan-summary")).to_contain_text("packages")
                    page.locator("#open-build").click()
                    page.locator("#build-plan").click()
                    page.get_by_label("Staging output directory", exact=True).fill(args["output"])
                    page.get_by_text(
                        "Use existing archives instead of the originals", exact=True
                    ).click()
                    page.get_by_label("Re-encode from archive (optional)", exact=True).fill(
                        str(inputs[0])
                    )
                    page.get_by_role("button", name="Add input location", exact=True).click()
                    page.get_by_label("Input archive 2", exact=True).fill(str(inputs[1]))
                    page.get_by_text("Extra metadata and repair files", exact=True).click()
                    page.get_by_label("PAR2 redundancy (%) · 0 disables", exact=True).fill("5")
                    page.get_by_role("button", name="Review build", exact=True).click()
                    for expected in parents + [
                        "Re-encode from 2 sealed sets",
                        "up to 4 passes per input",
                        "No original file contents",
                    ]:
                        expect(page.locator("#dialog-body")).to_contain_text(
                            expected, timeout=20000
                        )
                    page.get_by_role("button", name="Confirm build", exact=True).click()
                    expect(page.locator("#notice")).to_have_text(
                        re.compile(r"^build: COMPLETE"), timeout=90000
                    )
                except Exception:
                    print(
                        page.locator("#notice").inner_text(),
                        page.locator("#dialog-error").inner_text(),
                        page.locator("#dialog-body").inner_text()[:1000],
                        file=sys.stderr,
                    )
                    raise
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            server.tasks.close()
            thread.join(timeout=10)
            if previous is not None:
                os.environ["ARCHIVIST_CONFIG_HOME"] = previous
            else:
                os.environ.pop("ARCHIVIST_CONFIG_HOME", None)
        for n, path in enumerate(inputs):
            path.rename(base / f"parent-offline-{n}")
        out = Path(args["output"])
        childbuild = recovery.validate_kit(out)
        output = replica(str(out), "child-replica")
        out.rename(base / "stage-two-offline")
        index = recovery.validate_kit(output)["index"]
        assert [row["catalogue_sha256"] for row in index["converted_from"]["sets"]] == parents
        control.rename(base / "control-offline")
        target = base / "restored"
        scratch = base / "readback"
        scratch.mkdir()
        r = subprocess.run(
            [
                sys.executable,
                "-I",
                str(output / "RESTORE.py"),
                "--scratch",
                str(scratch),
                "--yes",
                str(output),
                "--to",
                str(target),
            ],
            cwd=base,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert not r.returncode, r.stderr
        root = target / index["sources"][0]["namespace"]
        assert (root / "empty").is_dir()
        assert {
            p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
        } == files
        print(
            json.dumps(
                dict(
                    extracted=Path(sys.argv[1]).name,
                    reads=budget,
                    zip_sha256=hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(),
                    plan=plan["id"],
                    parents=parents,
                    browser=version,
                    child=childbuild["catalogue_sha256"],
                    packages=len(index["packages"]),
                    parity=index["parity_percent"],
                    files=len(files),
                    bytes=sum(map(len, files.values())),
                    state="PASS",
                ),
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
