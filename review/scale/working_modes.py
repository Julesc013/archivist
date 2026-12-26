"""Compare survey, temporary and durable planning on one disposable mounted tree."""

from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def fixture(tree, per_folder):
    tree.mkdir()
    dirs = [tree, tree]
    for i in range(9):
        folder = tree / ("branch-%02d" % i)
        for depth in range(1, 23):
            folder.mkdir()
            dirs.append(folder)
            folder = folder / ("level-%02d" % (depth + 1))
    logical = 0
    for i in range(per_folder * len(dirs)):
        name = "document-" + hashlib.sha256(str(i).encode()).hexdigest()[:28]
        suffix = ("csv", "txt", "mp4", "zip", "dat")[i % 5]
        size = i % 256 + 1
        logical += size
        (dirs[i // per_folder] / (name + "." + suffix)).write_bytes(bytes([i % 256]) * size)
    return per_folder * len(dirs), logical


def written():
    try:
        values = dict(line.split(": ") for line in Path("/proc/self/io").read_text().splitlines())
        return int(values["write_bytes"])
    except (OSError, KeyError, ValueError):
        return None


def worker(mode, base):
    from archivist.application import Application
    from archivist.progress import Progress
    from scripts.benchmark_v2 import rss, workspace_footprint
    from scripts.qualified_operations import approved_call

    source = str(base / "tree")
    path = base / (mode + "-control")
    output = base / (mode + ".ap2")
    policy = dict(group_depth=4, codec="none", target_slack=10, cache_mix=False)
    args = dict(root=source, policy=policy)
    record = {"mode": mode}
    before = written()
    start = time.perf_counter()
    if mode in ("totals", "survey"):
        result = Application.survey_source(
            dict(root=source, depth=int(mode == "survey"), mix=mode == "survey"), Progress()
        )
        record.update(
            files=result["totals"]["files"],
            bytes=result["totals"]["logical_bytes"],
            state=result["state"],
        )
    else:
        if mode != "ram":
            app = Application(
                path, workspace_approval=Application.review_workspace(path)["approval"]
            )
        if mode == "retained":
            result = app.call("ram_plan", dict(args, retain=True))
            scan, plan = result["scan"], result["plan"]
            record.update(database_bytes=result["database_bytes"])
            record["saves"] = []
            (base / "tree").rename(base / "offline")
            for memory_only in (False, True):
                path_out = base / ("project-" + str(memory_only) + ".ap2")
                w = written()
                stamp = time.perf_counter()
                receipt = approved_call(
                    app,
                    "export",
                    dict(
                        output=str(path_out), project=result["project"], no_disk_scratch=memory_only
                    ),
                )
                after_write = written()
                if not receipt["readback"] or (
                    memory_only and receipt["database_image"] != "memory"
                ):
                    raise ValueError("Unexpected save policy or failed readback")
                record["saves"].append(
                    dict(
                        no_disk_scratch=memory_only,
                        seconds=round(time.perf_counter() - stamp, 4),
                        database_image=receipt["database_image"],
                        bytes=receipt["bytes"],
                        linux_write_bytes=after_write - w
                        if w is not None and after_write is not None
                        else None,
                        **rss(),
                    )
                )
            held = rss()
            stamp = time.perf_counter()
            closed = app.call("ram_discard", dict(project=result["project"]))
            elapsed = time.perf_counter() - stamp
            record["discard"] = dict(before=held, after=rss(), seconds=elapsed)
            if not closed["discarded"] or app.call("ram_current")["retained"]:
                raise ValueError("Temporary project still open after discard")
        elif mode == "disk":
            scan = approved_call(
                app,
                "scan",
                dict(
                    root=source,
                    backend="filesystem",
                    cache_extensions=False,
                    hash_files=False,
                    cache_fingerprints=False,
                ),
            )
            plan = approved_call(app, "plan", dict(snapshots=[scan["snapshot_id"]], policy=policy))
            record.update(database_bytes=(path / "workspace.sqlite").stat().st_size)
        else:
            result = (
                Application.trial_plan(args, Progress())
                if mode == "ram"
                else approved_call(app, "export", dict(args, output=str(output)))
            )
            scan, plan = result["scan"], result["plan"]
            record.update(database_bytes=result["database_bytes"])
            if mode == "save":
                record.update(
                    compressed_bytes=result["export"]["bytes"],
                    readback=result["export"]["readback"],
                )
        record.update(
            files=plan["counts"]["files"],
            bytes=plan["counts"]["logical_bytes"],
            fingerprint=scan["fingerprint"],
            counts=plan["counts"],
            state=plan["state"],
        )
    after = written()
    record.update(
        seconds=round(time.perf_counter() - start, 4),
        linux_write_bytes=after - before if after is not None and before is not None else None,
        control_bytes=workspace_footprint(path)["logical_bytes"],
        **rss(),
    )
    if mode == "disk":
        record["offline_reports"] = []
        for depth in (0, 1, 4, 16, "all"):
            start = time.perf_counter()
            dest = base / ("report-" + str(depth) + ".gz")
            report = approved_call(
                app,
                "export_inventory",
                dict(snapshot_id=scan["snapshot_id"], depth=depth, output=str(dest)),
            )
            if (
                report["totals"]["logical_bytes"] != record["bytes"]
                or report["totals"]["files"] != record["files"]
                or not report["readback"]
            ):
                raise ValueError("Report differs")
            record["offline_reports"].append(
                dict(
                    depth=depth,
                    named=report["named_files"],
                    collapsed=report["collapsed_folders"],
                    bytes=report["bytes"],
                    seconds=round(time.perf_counter() - start, 4),
                )
            )
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("--per-folder", type=int, default=500)
    parser.add_argument("--worker", choices=["totals", "survey", "ram", "disk", "save", "retained"])
    parser.add_argument(
        "--compare-saves",
        action="store_true",
        help="Compare automatic and RAM-only save of one offline scan. Requires SQLite serialization.",
    )
    options = parser.parse_args()
    if options.worker:
        print(json.dumps(worker(options.worker, options.parent)))
        return
    from scripts.benchmark_v2 import filesystem_facts

    with tempfile.TemporaryDirectory(dir=options.parent.resolve()) as scratch:
        base = Path(scratch)
        files, logical = fixture(base / "tree", options.per_folder)
        print(
            json.dumps(
                dict(
                    commit=subprocess.check_output(
                        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
                    ).strip(),
                    sqlite=sqlite3.sqlite_version,
                    python=platform.python_version(),
                    system=platform.platform(),
                    filesystem=filesystem_facts(base).get("filesystem_type"),
                    files=files,
                    logical_bytes=logical,
                )
            ),
            flush=True,
        )
        exact = None
        for mode in (
            ("retained",) if options.compare_saves else ("totals", "survey", "ram", "disk", "save")
        ):
            run = json.loads(
                subprocess.check_output(
                    [sys.executable, "-B", __file__, str(base), "--worker", mode]
                )
            )
            if (run["files"], run["bytes"]) != (files, logical) or run["state"] not in (
                "COMPLETE",
                "READY",
            ):
                raise ValueError("Coverage differs")
            if "counts" in run:
                current = run["fingerprint"], run["counts"]
                if exact is not None and current != exact:
                    raise ValueError("Plans disagree")
                exact = current
            print(json.dumps(run), flush=True)


if __name__ == "__main__":
    main()
