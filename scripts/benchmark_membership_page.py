#!/usr/bin/env python3
"""Compare offset expansion and span seeking, with an independent ordinal oracle."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from archivist import analytics, composition, membership
from archivist.application import Application
from archivist.operations import approval_action
from archivist.store import Store


def measure(db, func):
    calls = 0

    def step():
        nonlocal calls
        calls += 1
        return 0

    db.set_progress_handler(step, 100)
    try:
        result = func()
    finally:
        db.set_progress_handler(None, 0)
    times = []
    for _ in range(7):
        before = time.perf_counter()
        func()
        times.append((time.perf_counter() - before) * 1000)
    return result, dict(median_ms=round(statistics.median(times), 4), vm_steps_floor=calls * 100)


def benchmark(root, n=100000):
    efu = root / "listing.efu"
    with efu.open("w", encoding="utf-8", newline="") as stream:
        rows = csv.writer(stream)
        rows.writerow(["Filename", "Size", "Date Modified", "Attributes"])
        for i in range(n):
            rows.writerow([f"D:\\item-{i:07d}.log", str(i % 1000), "133000000000000000", "32"])
    workspace = root / "control"
    app = Application(
        workspace, workspace_approval=Application.review_workspace(workspace)["approval"]
    )

    def run(action, **args):
        reviewed = app.call(approval_action(action), args)
        return app.call(action, dict(args, approval=reviewed["approval"]))

    scan = run("import_efu", input=str(efu), root="D:\\", label="owned")
    plan = run(
        "plan",
        snapshots=[scan["snapshot_id"]],
        policy=dict(minimum=0, target=1000000000, maximum=1500000000, codec="gzip"),
    )["id"]
    results = []
    with Store(workspace) as store:
        package = store.one("SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan,))
        if package["file_count"] != n:
            raise RuntimeError("Unexpected fixture membership")
        pid = package["id"]
        args = plan, pid
        sql = (
            """SELECT n.id,n.parent,n.name,n.kind,n.size,n.total_files,n.total_bytes,n.mtime_ns,n.mode,n.class,n.extension,n.sha256"""
            + membership._PACKAGE
            + membership._ORDER
            + " LIMIT ? OFFSET ?"
        )
        for offset in (0, n // 2, n - 100):
            baseline, previous = measure(store.db, lambda: store.rows(sql, (*args, 100, offset)))
            rows, revised = measure(store.db, lambda: membership.page(store, *args, 100, offset))
            if rows != baseline or [r["name"] for r in rows] != [
                f"item-{i:07d}.log" for i in range(offset, offset + 100)
            ]:
                raise RuntimeError("Different page")
            results.append(dict(offset=offset, expanded=previous, seek=revised))
        basis, walk = measure(store.db, lambda: composition.population(store, *args)[0])
        saved, lookup = measure(store.db, lambda: composition.lookup(store, package, None))
        if basis != saved or analytics.plan_projection(store, plan)["files"] != n:
            raise RuntimeError("Different population")
        ranges = store.one(
            "SELECT count(*) AS n FROM plan_ranges WHERE plan_id=? AND package_id=?", args
        )["n"]
        return dict(
            python=platform.python_version(),
            sqlite=sqlite3.sqlite_version,
            platform=sys.platform,
            entries=n,
            spans=ranges,
            pages=results,
            population_walk=walk,
            population_lookup=lookup,
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(benchmark(Path(directory).resolve()), indent=2))
