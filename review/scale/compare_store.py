"""Compare two physical membership layouts with the same seeded file tree.

Only create workspaces in a fresh, private, disposable directory on Linux.
Use fresh observations for both layouts and verify every entry after reopen.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import time
from unittest.mock import patch

from fixture import (
    physical_owners,
    Application,
    ROOT,
    approved_call,
    emit,
    filesystem_facts,
    rss,
    workspace_footprint,
)
from archivist import store
from archivist.util import canonical


def sample(index, seed):
    data = hashlib.shake_256(f"{seed}/{index}".encode("ascii")).digest(512)
    return "%08d-%s" % (index, data[: 8 + index % 25].hex()), data[: (index % 257)]


def layout(without_rowid):
    """Change only the storage strategy of the membership primary key."""
    head, tail = store.SCHEMA.split("CREATE TABLE members(", 1)
    ddl, rest = tail.split(";", 1)
    ddl = ddl.replace(" WITHOUT ROWID", "")
    if without_rowid:
        ddl += " WITHOUT ROWID"
    return head + "CREATE TABLE members(" + ddl + ";" + rest


def verify(db, args, plan_id, sid):
    if (
        db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("Broken database")
    result = hashlib.sha256()
    count = 0
    # Independent expected names, ordinal-to-directory mapping, lengths and
    # optional content digests. A correct count alone would miss substitution.
    for index in range(args.count):
        name, payload = sample(index, args.seed)
        parent = "d%08d" % (index // args.fanout)
        if index % args.fanout == 0:
            root = db.execute("SELECT id FROM nodes WHERE parent IS NULL").fetchone()[0]
            parent_id = db.execute(
                "SELECT id FROM nodes WHERE parent=? AND name=? AND kind='directory'",
                (root, parent),
            ).fetchone()[0]
        row = db.execute(
            "SELECT n.size,CASE WHEN n.sha256 IS NOT NULL THEN lower(hex(n.sha256)) END,m.package_id "
            "FROM nodes n JOIN owned_members m ON m.node_id=n.id JOIN observation_keys k ON k.id=n.snapshot_key "
            "WHERE k.snapshot_id=? AND n.parent=? AND n.name=? AND n.kind='file' AND m.plan_id=?",
            (sid, parent_id, name, plan_id),
        ).fetchone()
        expected = (len(payload), hashlib.sha256(payload).hexdigest() if args.hash else None)
        if not row or row[:2] != expected:
            raise ValueError("Entry mismatch at " + str(index))
        result.update(canonical([parent, name, *row]))
        count += 1
    expected = count + (count + args.fanout - 1) // args.fanout + 2
    if any(
        db.execute("SELECT count(*) FROM " + table).fetchone()[0] != expected
        for table in ("nodes", "members")
    ):
        raise ValueError("Coverage differs")
    if not db.execute(
        "SELECT 1 FROM nodes n JOIN owned_members m ON n.id=m.node_id WHERE n.name='empty' AND n.kind='directory' AND m.plan_id=?",
        (plan_id,),
    ).fetchone():
        raise ValueError("Missing empty directory")
    return result.hexdigest()


def measure(work, source, args, compact, attempt):
    with patch.object(store, "SCHEMA", layout(compact)):
        app = Application(work, workspace_approval=Application.review_workspace(work)["approval"])
        start = time.monotonic()
        scan = approved_call(
            app,
            "scan",
            dict(root=str(source), backend="filesystem", hash_files=args.hash, label="paired"),
        )
        scan_wall = time.monotonic() - start
        if scan["state"] != "COMPLETE":
            raise ValueError(scan["counts"])
        offline = source.with_name("offline")
        source.rename(offline)
        try:
            start = time.monotonic()
            plan = approved_call(
                app,
                "plan",
                dict(snapshots=[scan["snapshot_id"]], policy={"minimum": 0, "codec": "none"}),
            )
            plan_wall = time.monotonic() - start
            if plan["state"] != "READY" or not plan["counts"]["exact_once"]:
                raise ValueError(plan["counts"])
        finally:
            offline.rename(source)
        closed = workspace_footprint(work)
        with closing(
            sqlite3.connect((work / "workspace.sqlite").as_uri() + "?mode=ro", uri=True)
        ) as db:
            physical_owners(db)
            digest = verify(db, args, plan["id"], scan["snapshot_id"])
            membership = dict(
                db.execute(
                    "SELECT name,sum(pgsize) FROM dbstat WHERE name IN "
                    "(SELECT name FROM sqlite_master WHERE tbl_name='members') GROUP BY name"
                )
            )
        emit(
            phase="layout",
            pair=attempt,
            without_rowid=compact,
            scan_s=scan_wall,
            plan_s=plan_wall,
            observations=scan["counts"]["observations"],
            closed=closed,
            scan_space=scan["control_space"],
            plan_space=plan["control_space"],
            membership=membership,
            checked_membership=digest,
            process_memory=rss(),
        )
        return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--fanout", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261220)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--hash", action="store_true")
    args = parser.parse_args()
    if (
        not 1 <= args.count <= 1000000
        or not 1 <= args.fanout <= 1000000
        or not 1 <= args.repeat <= 20
    ):
        parser.error("Use 1–1M entries and fanout, 1–20 pairs")
    root = args.scratch.resolve(strict=True)
    entries = args.count + (args.count + args.fanout - 1) // args.fanout
    if shutil.disk_usage(root).free < 3 * 1024**3 + entries * 8192:
        raise RuntimeError("Insufficient disposable storage")
    if hasattr(os, "statvfs") and os.statvfs(root).f_favail < entries + 10000:
        raise RuntimeError("Insufficient disposable inodes")
    emit(
        phase="environment",
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        platform=platform.platform(),
        count=args.count,
        fanout=args.fanout,
        seed=args.seed,
        hashed=args.hash,
        filesystem=filesystem_facts(root).get("filesystem_type"),
        source_tree=subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD:source"], text=True
        ).strip(),
    )
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        base = Path(tmp)
        source = base / "source"
        source.mkdir()
        (source / "empty").mkdir()
        for i in range(args.count):
            if i % args.fanout == 0:
                folder = source / ("d%08d" % (i // args.fanout))
                folder.mkdir()
            name, payload = sample(i, args.seed)
            with (folder / name).open("xb") as stream:
                stream.write(payload)
        prior = None
        for attempt in range(args.repeat):
            for compact in (False, True) if attempt % 2 == 0 else (True, False):
                with tempfile.TemporaryDirectory(dir=base) as t:
                    digest = measure(Path(t) / "control", source, args, compact, attempt + 1)
                if prior is not None and digest != prior:
                    raise ValueError("Package membership changed")
                prior = digest


if __name__ == "__main__":
    main()
