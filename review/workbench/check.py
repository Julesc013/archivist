"""Offline interaction smoke test for built reviews. Requires Playwright + Chromium."""

import argparse
import csv
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import sync_playwright


def inspect(browser, output):
    prefix = "Archivist-3.0-"
    page = browser.new_page(viewport={"width": 1366, "height": 768}, offline=True)
    page.set_default_timeout(4500)
    errors, requests = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda r: requests.append(r.url) if r.url.startswith("http") else None)
    ev = page.evaluate
    loc = page.locator
    select = page.select_option

    def open_doc(name):
        page.goto((output / (prefix + name + ".html")).as_uri())
        assert not errors, errors
        assert ev("!document.body.innerText.includes('undefined')")
        for width in [320, 390, 1366]:
            page.set_viewport_size({"width": width, "height": 768})
            assert ev("document.documentElement.scrollWidth<=innerWidth"), (name, width)

    def click(action, value=None):
        selector = f'[data-a="{action}"]'
        if value is not None:
            selector += f'[data-v="{value}"]'
        loc(selector + ":visible").first.click()
        assert not errors, errors

    def confirm(text=None):
        if text:
            assert text in loc("dialog .cmdText").text_content()
        click("confirm")

    def finish(job):
        page.wait_for_function(
            "name=>S.job?.kind===name && S.job.status==='complete'", arg=job, timeout=13000
        )
        assert not errors, errors

    def scenario(key):
        click("scenarios")
        click("scenario", key)

    with ZipFile(output / (prefix + "Review.zip")) as bundle:
        assert set(bundle.namelist()) == {"Start.html"} | {
            prefix + f + ".html" for f in ["Workbench", "CLI", "Architecture", "Formats-Media"]
        }
        for name in bundle.namelist():
            if name != "Start.html":
                assert bundle.read(name) == (output / name).read_bytes()
                assert name in bundle.read("Start.html").decode()

    open_doc("Workbench")
    for view in ev("Object.keys(navs)"):
        click("nav", view)
        assert ev("S.view") == view
        click("cmd")
        assert loc("dialog pre").text_content().startswith("archivist ")
        page.keyboard.press("Escape")
    click("nav", "plan")
    click("select", "A4")
    select("#format", "zip")
    select("#compression", "deflate")
    click("recipecommand")
    assert "--format zip --compression deflate" in loc("dialog pre").text_content()
    click("close")
    click("apply")
    assert ev("S.dirty && recipe(one()).f==='zip'")
    click("undo")
    assert ev("!S.dirty && recipe(one()).c==='zstd'")
    click("redo")
    click("tab", "contents")
    loc("input[data-e]").first.click()
    click("move")
    click("doEntries", "move")
    assert ev("entries().length===new Set(entries().map(x=>x.id)).size && count(entries())===44520")
    click("save")
    click("close")
    assert ev("S.rev===7 && S.dirty")
    click("save")
    confirm("draft-changes.json")
    assert ev("S.rev===8 && !S.dirty")
    click("nav", "stage")
    click("build")
    click("close")
    assert ev("!S.job && !S.built")
    click("build")
    confirm("stage build --plan r8")
    click("pause")
    confirm("jobs pause")
    page.wait_for_function("S.job.status==='paused'")
    click("resume")
    confirm("jobs resume")
    finish("build")
    assert ev("S.view==='copy' && S.built.groups.some(g=>g.recipe.f==='zip')")
    select("#mediumKind", "disk")
    click("copywrite")
    confirm("copy write --stage ST8")
    finish("copy")
    click("compare")
    select("#basis", "reverse")
    click("verifygo")
    confirm("--reference C8 --subject ST8")
    finish("verify")
    page.fill("#find", "unmatched")
    assert loc("[data-a=restore]").is_disabled()
    page.fill("#find", "drawing")
    select("#range", "all")
    click("restore")
    assert loc("dialog .cmdText").text_content().count("--entry ") == 6
    click("close")
    select("#range", "file")
    click("restore")
    confirm("restore --from C8")
    finish("restore")
    assert "drawing" in ev("S.restored")
    print("Editing, cancellation, build, pause, copy, reverse comparison and recovery passed.")

    scenario("tiny")
    click("rebalance")
    assert ev("S.items.length===2 && entries().length===4 && S.items.every(g=>!rule(g))")
    click("undo")
    assert ev("S.items.length===4")
    scenario("gap")
    click("nav", "stage")
    click("build")
    assert loc("dialog [data-a=confirm]").is_disabled()
    click("close")
    scenario("swap")
    click("copywrite")
    assert loc("dialog [data-a=confirm]").is_disabled()
    click("close")
    scenario("missing")
    assert "unavailable" in ev("rule(one())")
    scenario("interrupt")
    confirm("copy write")
    page.wait_for_function("S.job.status==='waiting'", timeout=6000)
    click("resume")
    confirm()
    finish("copy")
    assert ev("S.replica.ltfs && !S.replica.remounted")
    click("reload")
    confirm("copy finalise")
    assert ev("S.replica.remounted")
    scenario("restore")
    click("restore")
    assert loc("dialog [data-a=confirm]").is_disabled()
    click("close")
    click("loadstage")
    click("restore")
    assert loc("dialog [data-a=confirm]").is_enabled()
    click("close")
    print("Residual grouping, gaps, missing backend, changed media, resume and reload passed.")

    scenario("welcome")
    assert ev("S.view==='source' && !S.rev && !S.scanned && !$('modal').open")
    click("nav", "settings")
    assert not loc("#theme, #density").count()
    click("nav", "archive")
    click("adopt")
    assert "archive open" in loc("dialog pre").text_content()
    click("close")
    assert ev("!S.adopted")
    click("project")
    click("newproj")
    click("reviewProject")
    confirm("project init")
    assert ev("S.view==='source' && S.workspace==='/control/Workshop' && !S.items.length")
    scenario("welcome")
    click("readscan")
    click("close")
    click("scan")
    confirm("scan /Volumes/Studio")
    finish("scan")
    assert ev("S.observed.length===1")
    click("create")
    confirm("plan create O1 --format")
    assert ev("S.items.length===3 && entries().every(e=>e.src===1)")
    page.emulate_media(color_scheme="dark")
    page.wait_for_function("document.documentElement.dataset.theme==='dark'")
    page.emulate_media(color_scheme="light")
    page.wait_for_function("document.documentElement.dataset.theme==='light'")
    select("#format", "zip")
    click("appearance")
    assert ev("document.documentElement.dataset.theme==='dark' && !$('modal').open")
    assert loc("#format").input_value() == "zip"
    page.emulate_media(color_scheme="dark")
    click("appearance")
    assert ev("document.documentElement.dataset.theme==='light' && !$('modal').open")
    assert loc("#format").input_value() == "zip"
    click("notes")
    page.fill("#comment", "Review a moved entry")
    click("addnote")
    assert "moved entry" in loc("#notelist").text_content()
    click("close")
    for width in (320, 390, 768, 1366):
        page.set_viewport_size({"width": width, "height": 768})
        for view in ev("Object.keys(navs)"):
            ev("v=>navigate(v)", view)
            assert ev("document.documentElement.scrollWidth<=innerWidth"), (view, width)
    print("First use, single-source scan, appearance, notes and navigation passed.")

    open_doc("CLI")
    root = Path(__file__).resolve().parents[2]
    plan = root / "docs/plans/3.0"
    # build.validate checks every baseline path against the live parser.
    # Compare names too so a duplicate cannot stand in for an omitted verb.
    with (plan / "commands.psv").open(encoding="utf-8", newline="") as stream:
        commands = list(csv.DictReader(stream, delimiter="|"))
    baseline = sorted(path for row in commands for path in row["baseline"].split(";") if path)
    assert sorted(ev("leaves.map(x=>x.path)")) == baseline
    assert sorted(ev("suggestions.map(x=>x.command)")) == sorted(row["command"] for row in commands)
    for older in (False, True):
        ev("v=>go('',v)", older)
        assert ev("""listings().every(x=>{
             selectVerb(nameOf(x));
             return $('help').textContent.includes('usage:') && $('help').textContent===helpFor(x)
        })""")
    page.fill("#prompt", "archivist scan --help")
    page.press("#prompt", "Enter")
    assert ev("current==='scan'")
    select("#shell", "ps")
    page.fill("#path", "D:\\John's files")
    assert "John''s" in loc("#built").text_content()
    open_doc("Architecture")
    with (plan / "operation-surfaces.csv").open(encoding="utf-8", newline="") as stream:
        operations = sorted(row["operation"] for row in csv.DictReader(stream))
    paths = sorted(
        p.relative_to(root).as_posix()
        for p in (root / "source").rglob("*")
        if p.suffix in {".py", ".js", ".css", ".html"}
    )
    assert sorted(ev("files.map(f=>f.path)")) == paths
    assert sorted(ev("ops.map(o=>o.operation)")) == operations
    assert ev("old.length===312 && scope.length===69")
    for i, expected in enumerate([69, 312, len(operations)]):
        ev("i=>records(i)", i)
        assert loc("#recordTable tbody tr").count() == expected
    page.fill("#avg", "100")
    assert "exceeds" in loc("#estimate").text_content()
    open_doc("Formats-Media")
    select("#format", "ustar")
    page.check("#large")
    assert "cannot" in loc("#recipeState").text_content()
    select("#format", "zip")
    assert "ZIP64" in loc("#recipeState").text_content()
    select("#format", "7z")
    page.uncheck("#has7")
    assert loc("#recipeState .bad").count() == 1
    assert loc("#matrix button").count() == 220
    select("#cart", "PA")
    assert "Hold" in loc("#profile").text_content()
    select("#drive", "10")
    assert "40 TB" in loc("#capacity").text_content()
    assert "Check" in loc("#profile").text_content()
    select("#hardware", "off")
    assert "Hold" in loc("#profile").text_content()
    select("#adapter", "managed")
    assert "--drive-compression off" in loc("#tapeCmd").text_content()
    assert "Check" in loc("#profile").text_content()
    assert ev("""mediaRule('L9',10,'raw')[0]==='block'
              && mediaRule('M8',8,'ltfs')[0]==='hold'
              && mediaRule('M8',9,'ltfs')[0]==='block'
              && mediaRule('LH',10,'raw')[0]==='block'
              && mediaRule('LA',10,'ltfs')[0]==='pass'
              && mediaRule('L5',7,'raw','read')[0]==='pass'
              && mediaRule('L5',7,'raw','write')[0]==='block'""")
    assert not requests, requests
    assert not errors, errors
    print("Help pages, source map, requirement routing, formats and drive cases passed offline.")
    page.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--chromium", help="Optional browser executable")
    args = p.parse_args()
    with sync_playwright() as api:
        browser = api.chromium.launch(executable_path=args.chromium, chromium_sandbox=True)
        try:
            inspect(browser, args.output.resolve())
        finally:
            browser.close()


if __name__ == "__main__":
    main()
