"""Measure outer-depth semantics using only an owned fixture and the public service."""

import json
from pathlib import Path
import sqlite3
from contextlib import closing
import tempfile

from fixture import physical_owners, Application, approved_call, emit


def main():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        tree = base / "input"
        work = base / "control"
        tree.mkdir()
        cursor = tree
        for _ in range(256):
            cursor = cursor / "d"
            cursor.mkdir()
            (cursor / "f").write_bytes(b"x")
        (cursor / "empty").mkdir()
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        observation = approved_call(app, "scan", dict(root=str(tree), backend="filesystem"))
        if observation["state"] != "COMPLETE" or observation["counts"]["eligible_files"] != 256:
            raise RuntimeError(observation["counts"])
        tree.rename(base / "offline")
        previous = None
        for depth in (0, 4, 16, 32):
            plan = approved_call(
                app,
                "plan",
                dict(
                    snapshots=[observation["snapshot_id"]],
                    policy={"minimum": 0, "outer_depth": depth},
                ),
            )
            with closing(
                sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
            ) as db:
                physical_owners(db)
                owners = db.execute(
                    "SELECT node_id,package_id FROM owned_members WHERE plan_id=? ORDER BY node_id",
                    (plan["id"],),
                ).fetchall()
                anchors = db.execute(
                    "SELECT anchor FROM packages WHERE plan_id=? AND kind='data' ORDER BY id",
                    (plan["id"],),
                ).fetchall()
                policy = json.loads(
                    db.execute("SELECT policy FROM plans WHERE id=?", (plan["id"],)).fetchone()[0]
                )
            if (
                plan["state"] != "READY"
                or not plan["counts"]["exact_once"]
                or len(owners) != 514
                or anchors != [("d",)]
                or policy["outer_depth"] != depth
                or (previous is not None and owners != previous)
            ):
                raise RuntimeError(plan["counts"])
            emit(
                outer_depth=depth,
                files=plan["counts"]["files"],
                directories=plan["counts"]["directories"],
                assignments=len(owners),
                data_anchors=anchors,
            )
            previous = owners


if __name__ == "__main__":
    main()
