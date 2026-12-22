"""Exercise 100k real files under 20k directories. Disposable Linux scratch only.
Writes 100,000 short files and 20,009 directories on the selected scratch filesystem.
"""

import argparse
import hashlib
import json
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist.application import Application
from archivist.operations import approval_action
from archivist.store import Store
from archivist import membership, evidence


def run(base):
    src = base / "original"
    work = base / "control"
    result = dict(
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        kernel=platform.release(),
        source_commit=subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        runs=[],
    )
    expected = {}
    for i in range(20000):
        owner = f"g{i % 8}"
        folder = src / owner / f"d{i:06d}"
        folder.mkdir(parents=True)
        for j, ext in enumerate(["bin", "png", "json", "csv", ""]):
            name = f"{i:06d}-{j}" + ("ü" * 90 if j == 1 else "") + ("." + ext if ext else "")
            b = hashlib.shake_256(name.encode()).digest((i * j) % 150)
            file = folder / name
            file.write_bytes(b)
            expected[file.relative_to(src).as_posix()] = (
                owner,
                len(b),
                hashlib.sha256(b).hexdigest(),
            )
    app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])

    def invoke(action, **args):
        review = app.call(approval_action(action), args)
        return app.call(action, dict(args, approval=review["approval"]))

    start = time.monotonic()
    obs = invoke("scan", root=str(src), backend="filesystem", hash_files=True)
    result.update(acquisition_seconds=time.monotonic() - start, counts=obs["counts"])
    assert obs["counts"]["eligible_files"] == 100000 and obs["counts"]["errors"] == 0
    src.rename(base / "offline")
    start = time.monotonic()
    plan = invoke(
        "plan",
        snapshots=[obs["snapshot_id"]],
        policy={"minimum": 0, "target": 1000000000, "maximum": 1500000000},
    )
    ids = {
        r["anchor"]: r["id"]
        for r in app.call("packages", {"plan_id": plan["id"]})["packages"]
        if r["kind"] == "data"
    }
    assert set(ids) == set(f"g{n}" for n in range(8)), ids

    def check(plan, start, action):
        elapsed = time.monotonic() - start
        missing = set(expected)
        with Store(work) as store:
            evidence.check_database(store.db)
            for owner, pid in ids.items():
                with membership.ordered(store, plan["id"], pid) as stream:
                    for row in stream:
                        path = store.observed_path(row)
                        missing.remove(path)
                        assert (owner, row["size"], row["sha256"]) == expected[path], path
            assert not missing
            total = store.db.execute(
                "SELECT SUM(pgsize) FROM dbstat WHERE name IN ('members','package_members')"
            ).fetchone()[0]
            result["runs"].append(
                dict(
                    action=action,
                    seconds=elapsed,
                    workspace=sum(f.stat().st_size for f in work.rglob("*") if f.is_file()),
                    all_membership_indexes_bytes=total,
                    checked_files=len(expected),
                )
            )
        print(result["runs"][-1], file=sys.stderr, flush=True)

    check(plan, start, "initial")
    for action, names, destination in [
        ("32 isolated files", [f"g0/d{i:06d}/{i:06d}-3.csv" for i in range(0, 8192, 256)], "g1"),
        ("128 directories", [f"g0/d{i:06d}" for i in range(0, 8192, 64)], "g3"),
        ("file from moved directory", ["g0/d000000/000000-0.bin"], "g5"),
    ]:
        with Store(work) as store:
            nodes = [
                store.one("SELECT id FROM nodes WHERE name=?", (p.split("/")[-1],))["id"]
                for p in names
            ]
        start = time.monotonic()
        plan = invoke(
            "revise", plan_id=plan["id"], move={"node_ids": nodes, "target": ids[destination]}
        )
        moved = set(names)
        for path, (_, size, sha) in expected.items():
            if path in moved or path.rsplit("/", 1)[0] in moved:
                expected[path] = (destination, size, sha)
        check(plan, start, action)
    start = time.monotonic()
    plan = invoke("revise", plan_id=plan["id"], compression={"packages": "all", "level": 7})
    check(plan, start, "all to level 7")
    result["state"] = "PASS"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scratch", type=Path, required=True, help="An existing directory on disposable storage"
    )
    args = parser.parse_args()
    if not __debug__ or not args.scratch.is_dir():
        parser.error("Check your scratch directory and run Python without -O")
    with tempfile.TemporaryDirectory(dir=args.scratch.resolve()) as temp:
        print(json.dumps(run(Path(temp)), indent=2))
