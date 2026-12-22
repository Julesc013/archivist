"""Render four standalone, offline design reviews, separate from the product.
Run in a disposable checkout matching the source revision, on Python 3.12.
"""

import argparse
import ast
import csv
import json
import os
from pathlib import Path
import re
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PLAN = ROOT / "docs/plans/3.0"
BASE = "1d39483a8232201a8523f9ed154d914bbcd86697"
os.environ["COLUMNS"] = "92"
sys.path.insert(0, str(ROOT))
from archivist import application, cli, compression, operation_explanation, operations  # noqa: E402


def records(path, delimiter=","):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter=delimiter))


def table(name, rows):
    with (PLAN / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def parser_records(p, path=""):
    sub = next((a.choices for a in p._actions if isinstance(a, argparse._SubParsersAction)), {})
    yield dict(
        path=path,
        leaf=not sub,
        help=p.format_help(),
        usage=p.format_usage(),
        args=len(p._actions) - 1,
    )
    for name, child in sub.items():
        yield from parser_records(child, (path + " " + name).strip())


# Deliberate target ownership. Names are leaves within a single application package.
DOMAINS = {
    "app": (
        "Operations",
        "Resolve defaults, effect manifests, approvals and request fingerprints. Clients have no write engine.",
        "__init__ application operations operation_explanation native_command_recipes execution_evidence contracts intent_files settings diagnostics workflow_review compat util installation",
    ),
    "acquire": (
        "Acquisition",
        "Bounded directory frontier, provider evidence, acquisition issues, refresh and coverage. Close input handles before planning.",
        "acquisition inventory observation_diff traversal path_cache snapshots snapshot_ioctl",
    ),
    "catalogue": (
        "Catalogue",
        "Manage project data and entry queries. Derive an offline search index from checked manifests.",
        "store schema node_schema owner_schema archive_catalogues catalogue evidence archive_html history_maintenance handoff",
    ),
    "plan": (
        "Planning",
        "Assign original entry IDs, apply locks, validate recipe costs and freeze repeatable placement.",
        "planning membership packing capacity forecast selections allocation_freeze analytics review sampling composition",
    ),
    "archive": (
        "Formats",
        "Dispatch by direction and profile. Own streaming writers, entry sidecars, generation seals and the publication boundary.",
        "artifacts compression conversion seven build_service build_history build_rebind kit_publication preservation parity content_signatures tooling",
    ),
    "storage": (
        "Storage",
        "Authorise exact paths, check names, identities and shared free-space pools. Maintain copies and locations.",
        "native_storage workspace_budget storage_capabilities storage_probe volumes staging artifact_locations destinations destination_repair replicas sealed_copy retention batches source_media source_media_native workspace_access write_access write_policy health",
    ),
    "media": (
        "Media",
        "Resolve cartridge, drive, transport and recording constraints separately. Hold device leases until outcome is known.",
        "media_profiles tape_transport native_transport linux_tape ltfs_lifecycle ltfs_publication",
    ),
    "recover": (
        "Recovery",
        "Decode manifests and ordinary files without the project. Keep the recovery entry point usable independently.",
        "recovery recovery_commands collection_restore transport_reader foreign_archive ordinary source_compare",
    ),
    "jobs": (
        "Jobs",
        "Own coordinator, durable step receipts, bounded event streams, controlled stop and reconciliation.",
        "jobs job_schema progress",
    ),
    "clients": (
        "Clients",
        "Present the same operation as accessible desktop views, scripts or CLI. Never generate shell commands for GUI dispatch.",
        "cli web desktop folder_picker static/index.html static/app.js static/acquisition.js static/bootstrap.js static/app.css",
    ),
}
SPECIAL = {
    "desktop": "Keep direct launch independent of CLI parsing. Qualify default ownership and relaunch on each native host.",
    "foreign_archive": "Keep independent reading. Extract a shared entry stream, selection and publication path after native identity tests pass.",
    "application": "Split request dispatch from domain execution. Keep one coordinator.",
    "operation_explanation": "Split request schema, explanation and platform-specific argv generation. Remove duplicate defaulting.",
    "artifacts": "Extract PAX and independent ZIP adapters. Retire AP20 writes from the new route only after recovery proof.",
    "recovery": "Preserve a portable independent entry point. Split manifest, decoder, mapping and publication responsibilities.",
    "inventory": "Separate ingestion, representability and batched storage. Keep per-entry gap accounting.",
    "store": "Move the working schema behind project repositories. Keep recovery free of live database dependencies.",
    "schema": "Version a fresh project. Only migrate a copy when explicitly supported. Refuse future versions without writing.",
    "static/app.js": "Replace shared mutable page state with selected IDs and task controllers. Remove old routes after parity.",
    "static/index.html": "Replace the all-views shell progressively. Mount one task and keep global navigation stable.",
    "static/app.css": "Replace accumulated overrides with theme tokens, shared controls and responsive pane layouts.",
    "planning": "Retain exact membership checks. Replace universal TAR costs with per-recipe bounds.",
    "packing": "Keep local grouping and residual regression oracles. Add locked membership and multi-format budgets.",
    "media_profiles": "Replace hand-listed execution assumptions with a versioned data registry plus qualified drive adapters.",
    "linux_tape": "Keep experimental and isolated. No typed setting implies an actual driver implementation.",
    "cli": "Retire repeated parsing and branching behind the typed commands and a reviewed translation table.",
    "web": "Keep the local service and HTTP session checks. Remove domain-specific branching from transport.",
    "jobs": "Split request journal, one coordinator, observer and stop acknowledgement. Do not replay uncertain writes.",
    "collection_restore": "Unify selection and restore sessions with the reader. Retain multi-medium checkpoints.",
    "handoff": "Carry selection, origin and recipe digests. Rebuild every host binding, never import approvals.",
    "evidence": "Isolate V12/V13 migration as historical tooling. Maintain explicit import translators only.",
    "content_signatures": "Keep type hints advisory. Never open payloads for a default type count.",
    "archive_catalogues": "Add entry-level index rebuilding and incomplete cases without expecting every medium online.",
}


def sources():
    domain_index = {n: key for key, (_, _, names) in DOMAINS.items() for n in names.split()}
    data = []
    all_names = {p.stem for p in (ROOT / "source").glob("*.py")}
    for full in sorted((ROOT / "source").rglob("*")):
        if full.suffix not in (".py", ".js", ".css", ".html"):
            continue
        path = full.relative_to(ROOT).as_posix()
        code = full.read_text(encoding="utf-8")
        name = full.stem if path.endswith(".py") else path[7:]
        if name not in domain_index:
            raise ValueError(
                f"Assign {path} to a workbench domain before regenerating the source map"
            )
        owner = domain_index[name]
        links = set()
        doc = ""
        if path.endswith(".py"):
            tree = ast.parse(code)
            doc = (ast.get_docstring(tree) or "").split("\n")[0]
            for imp in ast.walk(tree):
                if isinstance(imp, ast.ImportFrom) and imp.level:
                    links.update(
                        ([imp.module.split(".")[0]] if imp.module else [a.name for a in imp.names])
                    )
        dest = {
            "operation_explanation": "explain",
            "application": "dispatch",
            "media_profiles": "profiles",
            "artifacts": "publish",
            "recovery": "reader",
            "static/app.js": "gui/",
            "static/app.css": "gui/themes",
            "static/index.html": "gui/shell",
            "cli": "cli/",
            "web": "http",
            "folder_picker": "picker",
            "__init__": "version",
        }.get(name, name)
        data.append(
            dict(
                path=path,
                lines=len(code.splitlines()),
                target=owner + "/" + dest,
                domain=owner,
                treatment=SPECIAL.get(
                    name, "Retain the tested responsibility. Relocate only when its caller moves."
                ),
                purpose=doc or DOMAINS[owner][1],
                imports=" ".join(sorted(links & all_names)),
            )
        )
    return data


def historic():
    rows = []
    for f in ("12-requirement-trace", "17-prior-requirements"):
        for r in records(PLAN / ("annexes/" + f + ".csv")):
            key = r["historical_id"]
            state = "Recheck"
            note = (
                "Keep the behavioural obligation. Retest against the selected 3.0 source and scope."
            )
            if key.startswith(
                ("MODEL-", "FMT-", "PLAN-", "PRES-", "UI-", "UX24-", "FLOW-")
            ) or key in (
                "N24-016",
                "N24-017",
                "AP-012",
                "AP-025",
                "AP-040",
                "G1",
                "G2",
                "G6",
                "G7",
            ):
                state, note = (
                    "Beta 1",
                    "Translate the requirement into the new model. Old names and layouts are not acceptance criteria.",
                )
            if key in ("N24-015", "N24-024", "N24-025", "N23-13"):
                state, note = (
                    "Beta 3",
                    "Qualify scheduling, snapshot or staging support by profile.",
                )
            if key == "AP-048":
                state, note = "Beta 4", "Prove protection, custody and independent recovery."
            if key == "N23-19":
                state, note = (
                    "Split",
                    "Beta 3 metadata and snapshots, Beta 4 segmentation and encryption, 4.0 robotics.",
                )
            if key in ("AP-016", "N241-005", "F03", "F09", "F11", "N242-027"):
                state, note = (
                    "Superseded",
                    "Keep the historical observation. Replace version-specific counts, physical layout or earlier comparison with the new acceptance record.",
                )
            if key in (
                "AP-001",
                "AP-018",
                "AP-032",
                "N24-019",
                "N242-021",
                "G10",
                "REL-01",
                "REL-02",
                "REL-03",
                "REL-04",
                "REL-05",
                "REL-06",
                "REL-07",
                "REL-08",
            ):
                state, note = (
                    "Recheck",
                    "Preserve original provenance. A separate exact-build gate applies to this beta.",
                )
            if key in ("AP-022", "N24-020", "N242-024", "N242-023", "G9", "N23-17"):
                state, note = (
                    "Recheck",
                    "Gather named host, drive, operator or device evidence. CI cannot qualify the actual combination.",
                )
            if key == "AP-010":
                state, note = (
                    "Verified baseline",
                    "The recorded 372-file rehearsal and root grouping tests cover this control. Recheck the new recipe planner.",
                )
            if key in ("AP-047", "LTFS-01", "LTFS-02", "LTFS-03", "LTFS-04", "LTFS-05", "LTFS-06"):
                note = "Retain the qualified software boundary. Keep physical support and media turns separately gated."
            if (
                key.startswith("N242-")
                and state == "Recheck"
                and key not in ("N242-021", "N242-023", "N242-024")
            ):
                note = "Repeat the command, review, effects and client checks through a single resolved request."
            rows.append(
                dict(
                    id=key,
                    decision=state,
                    parents=r["backlog_ids"],
                    note=note,
                    reference=f + " / " + key,
                    source=r["canonical_candidate_path"],
                    text=r["baseline_text"],
                )
            )
    return rows


def validate():
    scope = records(PLAN / "scope.psv", "|")
    old = records(PLAN / "annexes/15-release-backlog.csv")
    assert len(scope) == 69 and [x["id"] for x in scope] == [x["id"] for x in old]
    for x, y in zip(scope, old):
        x.update(title=y["title"], legacyTest=y["acceptance"], priority=y["priority"])
    history = historic()
    assert len(history) == len({r["id"] for r in history}) == 312
    for r in history:
        assert set(re.findall(r"\d{3}-\d{2}", r["parents"])) <= {x["id"] for x in scope}
    ops = records(PLAN / "operation-surfaces.csv")
    keys = {r["operation"] for r in ops}
    assert keys == application.READ_ACTIONS | application.WRITE_ACTIONS | set(
        operation_explanation.LIFECYCLES
    )
    for r in ops:
        k = r["operation"]
        assert r["current_registry"] == (
            "read"
            if k in application.READ_ACTIONS
            else "write"
            if k in application.WRITE_ACTIONS
            else "lifecycle"
        )
        assert r["current_review_action"] == (operations.approval_action(k) or "")
    now = list(parser_records(cli.parser()))
    commands = records(PLAN / "commands.psv", "|")
    mapping = [k for c in commands for k in c["baseline"].split(";") if k]
    assert sorted(mapping) == sorted(x["path"] for x in now if x["leaf"])
    assert len(commands) == len({r["command"] for r in commands})
    source = sources()
    profiles = json.loads((PLAN / "profiles.json").read_text())
    assert len({x[0] for x in profiles["media"]}) == len(profiles["media"])
    assert all(k in profiles["methods"] for x in profiles["formats"] for k in x[5])
    assert profiles["defaultCompression"] == compression.DEFAULT
    for codec, profile in compression.PROFILES.items():
        if codec == "auto":
            continue
        name = codec.split("-", 1)[-1]
        assert profiles["methods"][name][3:] == [profile["maximum"], profile["default"]], codec
    probes = json.loads((PLAN / "format-trials.json").read_text())
    print(
        f"{len(source)} source files, {len(now) - 1} parser paths, {len(mapping)} leaves, {len(commands)} proposed verbs, {len(ops)} surfaces, {len(probes['trials'])} trials"
    )
    return dict(
        scope=scope,
        history=history,
        ops=ops,
        now=now,
        commands=commands,
        source=source,
        profiles=profiles,
        probes=probes,
        domains={k: v[:2] for k, v in DOMAINS.items()},
    )


def json_html(data):
    return (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace("&", "\\u0026")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--inventory", action="store_true", help="Regenerate proposal inventory CSVs explicitly"
    )
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    data = validate()
    if args.inventory:
        table("ownership.csv", data["source"])
        table(
            "historical-routing.csv",
            [
                {k: v for k, v in row.items() if k not in ("source", "text")}
                for row in data["history"]
            ],
        )
    if not args.out:
        return
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    prefix = "Archivist-3.0-"
    files = {}
    for name, fields in {
        "Workbench": "profiles commands ops",
        "CLI": "now commands ops profiles",
        "Architecture": "source domains scope history ops",
        "Formats-Media": "profiles probes",
    }.items():
        html = (HERE / (name + ".html")).read_text()
        for slot in ("style.css", "shared.js", "report.css", "report.js"):
            if "@@" + slot + "@@" in html:
                html = html.replace("@@" + slot + "@@", (HERE / slot).read_text())
        html = html.replace("@@DATA@@", json_html({k: data[k] for k in fields.split()}))
        assert "@@" not in html
        filename = prefix + name + ".html"
        (out / filename).write_text(html)
        files[filename] = html
    files["Start.html"] = (
        (HERE / "Start.html")
        .read_text()
        .replace("@@report.css@@", (HERE / "report.css").read_text())
    )
    with zipfile.ZipFile(out / (prefix + "Review.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)


if __name__ == "__main__":
    main()
