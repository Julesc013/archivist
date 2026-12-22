#!/usr/bin/env python3
"""Compare equivalent range-only and adaptive plans against a generated EFU oracle."""

from __future__ import annotations

import argparse
import csv
import json
from contextlib import nullcontext
from pathlib import Path
import platform
import sqlite3
from statistics import median
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from archivist import evidence, membership
from archivist.application import Application
from archivist.operations import approval_action
from archivist.store import Store


def trial(root, listing, count, groups, adaptive):
    app = Application(root, workspace_approval=Application.review_workspace(root)["approval"])

    def run(action, **args):
        review = app.call(approval_action(action), args)
        return app.call(action, dict(args, approval=review["approval"]))

    scan = run("import_efu", input=str(listing), root="D:\\", label="generated")
    start = time.perf_counter()
    with nullcontext() if adaptive else patch.object(membership, "compact_draft"):
        plan = run(
            "plan",
            snapshots=[scan["snapshot_id"]],
            policy=dict(minimum=0, target=1000000000, maximum=1500000000, codec="none"),
        )["id"]
    plan_seconds = time.perf_counter() - start
    with Store(root) as store:
        evidence.check_database(store.db)
        records = store.rows("SELECT id,anchor FROM packages WHERE kind='data'")
        if len(records) != groups:
            raise RuntimeError("Expected one package per directory")
        physical = store.one(
            """SELECT count(*) AS rows, sum(mask IS NOT NULL) AS bitmaps FROM members"""
        )
        allocated = store.one("""SELECT sum(pgsize) AS n FROM dbstat
                            WHERE name IN ('members','package_members')""")["n"]
        walks, pages = [], []
        for _ in range(3):
            start = time.perf_counter()
            for package in records:
                key = int(package["anchor"][1:])
                wanted = range(key, count, groups)
                with membership.ordered(store, plan, package["id"]) as stream:
                    for i in wanted:
                        row = next(stream, None)
                        if (
                            row is None
                            or row["name"] != f"file-{i:07d}.dat"
                            or row["size"] != i % 1000
                        ):
                            raise RuntimeError(f"Different member at {i}")
                    if next(stream, None) is not None:
                        raise RuntimeError("Unexpected extra member")
            walks.append(round(time.perf_counter() - start, 4))
            start = time.perf_counter()
            for package in records:
                key = int(package["anchor"][1:])
                wanted = range(key, count, groups)
                for offset in [0, len(wanted) // 2, max(0, len(wanted) - 100)]:
                    page = membership.page(store, plan, package["id"], 100, offset)
                    if [r["name"] for r in page] != [
                        f"file-{i:07d}.dat" for i in wanted[offset : offset + 100]
                    ]:
                        raise RuntimeError("Different page")
            pages.append(round(1000 * (time.perf_counter() - start), 3))
        owners = {p["anchor"]: p["id"] for p in records}
        actual = {
            r[0]: r[1]
            for r in store.db.execute(
                """SELECT n.name,m.package_id FROM plan_members m
                       JOIN nodes n ON n.id=m.node_id WHERE m.plan_id=? AND n.kind='file'""",
                (plan,),
            )
        }
        if len(actual) != count or any(
            actual[f"file-{i:07d}.dat"] != owners[f"d{i % groups:03d}"] for i in range(count)
        ):
            raise RuntimeError("Incorrect reverse ownership")
        return dict(
            **dict(physical),
            tree_bytes=allocated,
            plan_seconds=round(plan_seconds, 4),
            full_walk_seconds=median(walks),
            walks_seconds=walks,
            three_pages_per_group_ms=median(pages),
            pages_ms=pages,
        )


def benchmark(root, n, owners):
    cases = []
    for groups in owners:
        listing = root / "listing.efu"
        with listing.open("w", encoding="utf-8", newline="") as stream:
            output = csv.writer(stream)
            output.writerow(["Filename", "Size", "Date Modified", "Attributes"])
            for i in range(n):
                output.writerow(
                    [
                        f"D:\\d{i % groups:03d}\\file-{i:07d}.dat",
                        str(i % 1000),
                        "133000000000000000",
                        "32",
                    ]
                )
        result = {"packages": groups}
        for adaptive, label in [(False, "ranges"), (True, "adaptive")]:
            result[label] = trial(
                root / f"workspace-{groups}-{label}", listing, n, groups, adaptive
            )
            print(label, groups, result[label], file=sys.stderr, flush=True)
        cases.append(result)
    return dict(
        python=platform.python_version(),
        platform=sys.platform,
        sqlite=sqlite3.sqlite_version,
        files=n,
        positions_per_bitmap=membership.PAGE_SIZE,
        cases=cases,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--owners", nargs="+", type=int, default=[1, 2, 8, 257])
    args = parser.parse_args()
    if not 1 <= args.files <= 1000000 or not all(
        1 <= g <= min(args.files, 512) for g in args.owners
    ):
        parser.error("Use 1–1,000,000 files and 1–512 owners with at least one file each")
    with tempfile.TemporaryDirectory() as folder:
        print(
            json.dumps(
                benchmark(Path(folder).resolve(), args.files, sorted(set(args.owners))), indent=2
            )
        )
