"""One-edit differential study. The base must be a disposable fixture.py project.

The candidate reuses a known-good base and old package digests. It is neither a
project reader nor a replacement for validation at the build boundary.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import heapq
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from fixture import Application, emit, rss
from layout import check
from archivist.compression import PROFILES
from archivist.inventory import node_digest
from archivist.planning import PACKAGE_OVERHEAD, revise_plan
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import canonical


def edit_summary(store, base, kind, origin, destination, node):
    db = store.db
    plan = store.need("plans", base)
    policy = json.loads(plan["policy"])
    check(policy["minimum"] == 0 and plan["state"] == "READY", "fixture only")
    h = hashlib.sha256(canonical(policy))
    for source in db.execute(
        """SELECT ps.snapshot_id,s.fingerprint,ps.namespace FROM plan_sources ps
      JOIN snapshots s ON ps.snapshot_id=s.id WHERE ps.plan_id=? ORDER BY ps.snapshot_id""",
        (base,),
    ):
        h.update(canonical(list(source)))

    changed = {}
    reads = packages = 0
    for row in db.execute("SELECT * FROM packages WHERE plan_id=? ORDER BY id", (base,)):
        p = dict(row)
        pid = p["id"]
        packages += 1
        if kind == "codec" and pid == origin:
            p.update(codec="gzip", level=PROFILES["gzip"]["default"])
            changed[pid] = p
        if kind == "move" and pid in (origin, destination):
            members = db.execute(
                """SELECT node_id FROM owned_members
                WHERE plan_id=? AND package_id=? AND node_id<>? ORDER BY node_id""",
                (base, pid, node),
            )
            extra = [node] if pid == destination else []
            fingerprint = hashlib.sha256(p["snapshot_id"].encode())
            size = files = 0
            cost = PACKAGE_OVERHEAD
            for ident in heapq.merge((r[0] for r in members), extra):
                fact = store.one(
                    "SELECT * FROM observed_nodes WHERE id=?",
                    (ident,),
                )
                check(
                    fact["eligible"]
                    and fact["kind"] == "file"
                    and fact["snapshot_id"] == p["snapshot_id"],
                    "scope",
                )
                fingerprint.update(canonical([store.path(ident), node_digest(fact).hex()]))
                files += 1
                reads += 1
                cost += fact["total_cost"]
                size += fact["size"]
            check(0 < files and cost <= policy["maximum"], "expected both data packages to survive")
            p.update(
                logical_id=fingerprint.hexdigest(),
                logical_bytes=size,
                estimated_bytes=cost,
                file_count=files,
            )
            if pid == destination:
                p["reason"] = "MANUAL_MOVE"
            changed[pid] = p
        h.update(
            canonical([pid, p["logical_id"], p["codec"], p["level"], p["anchor"], p["reason"]])
        )
    return h.hexdigest(), changed, reads, packages


def trial(base, kind, rep):
    original = base / "control/workspace.sqlite"
    check(
        shutil.disk_usage(base).free > original.stat().st_size * 3 + 2**30, "insufficient scratch"
    )
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        work = Path(tmp) / "copy"
        work.mkdir()
        target = work / "workspace.sqlite"
        with closing(sqlite3.connect(original.as_uri() + "?mode=ro", uri=True)) as src, closing(
            sqlite3.connect(target)
        ) as dst:
            src.backup(dst)
        before = target.stat().st_size
        review = Application.review_workspace(work)
        with Store(work, workspace_approval=review["approval"]) as store:
            db = store.db
            (old,) = db.execute("SELECT id,fingerprint,counts FROM plans")
            pid = old[0]
            first, second = db.execute(
                "SELECT id FROM packages WHERE kind='data' ORDER BY id LIMIT 2"
            )
            a, b = first[0], second[0]
            node = db.execute(
                "SELECT min(node_id) FROM owned_members WHERE plan_id=? AND package_id=?", (pid, a)
            ).fetchone()[0]
            request = (
                dict(codec_changes={a: {"codec": "gzip"}})
                if kind == "codec"
                else dict(move={"target": b, "node_ids": [node]})
            )

            # Count durable bytes separately. A recipe may reuse membership without even reading it.
            def guard(action, table, *_):
                if (
                    action == sqlite3.SQLITE_READ
                    and kind == "codec"
                    and table in ("nodes", "members")
                ):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            db.set_authorizer(guard)
            delta = Path(tmp) / "delta.sqlite"
            start, cpu = time.perf_counter(), time.process_time()
            try:
                fingerprint, changed, touched, packages = edit_summary(store, pid, kind, a, b, node)
            finally:
                db.set_authorizer(None)
            payload = canonical([pid, old[1], fingerprint, request, changed])
            with closing(sqlite3.connect(delta)) as deltas:
                deltas.execute("CREATE TABLE delta(id INTEGER PRIMARY KEY, revision BLOB)")
                deltas.execute("INSERT INTO delta VALUES(1,?)", (payload,))
                deltas.commit()
            duration, cost = time.perf_counter() - start, time.process_time() - cpu
            with closing(sqlite3.connect(delta)) as deltas:
                replay = json.loads(deltas.execute("SELECT revision FROM delta").fetchone()[0])
            check(replay[:2] == [pid, old[1]], "base changed")
            start, cpu = time.perf_counter(), time.process_time()
            actual = revise_plan(store, pid, Progress(), **request)
            full_time, full_cpu = time.perf_counter() - start, time.process_time() - cpu
            check(
                actual["fingerprint"] == replay[2]
                and actual["counts"] == json.loads(old[2])
                and actual["state"] == "READY",
                "revision diverged",
            )
            # Compare every assignment and package column. The fixture has one contiguous ID space.
            diff = 0
            logical = 0
            expected_count = actual["counts"]["files"] + actual["counts"]["directories"]
            # The disposable fixture has one plan with physical, consecutive IDs.
            # Check the projection once, including missing, extra and repeated IDs.
            seen = bytearray(expected_count + 1)
            for pair in db.execute(
                """SELECT r.node_id,m.package_id,r.package_id FROM plan_members r
                LEFT JOIN owned_members m ON m.node_id=r.node_id AND m.plan_id=? WHERE r.plan_id=?""",
                (pid, actual["id"]),
            ):
                check(
                    0 < pair[0] <= expected_count and not seen[pair[0]] and pair[1] is not None,
                    "invalid logical assignment",
                )
                seen[pair[0]] = 1
                logical += 1
                expected = b if kind == "move" and pair[0] == node else pair[1]
                check(expected == pair[2], "owner mismatch")
                diff += int(pair[1] != pair[2])
            copied = db.execute(
                "SELECT count(*) FROM owned_members WHERE plan_id=?", (actual["id"],)
            ).fetchone()[0]
            physical = db.execute(
                "SELECT count(*) FROM members WHERE plan_key=(SELECT id FROM plan_keys WHERE plan_id=?)",
                (actual["id"],),
            ).fetchone()[0]
            check(
                logical == expected_count
                and copied == (0 if kind == "codec" else touched)
                and diff == int(kind == "move")
                and (physical == 0 if kind == "codec" else 0 < physical <= copied),
                "unexpected membership count",
            )
            for row in db.execute("SELECT * FROM packages WHERE plan_id=?", (pid,)):
                expected = dict(replay[4].get(row["id"], row))
                expected["plan_id"] = actual["id"]
                check(
                    expected
                    == store.one(
                        "SELECT * FROM packages WHERE plan_id=? AND id=?", (actual["id"], row["id"])
                    ),
                    "package mismatch",
                )
        emit(
            phase="edit",
            kind=kind,
            rep=rep,
            packages=packages,
            full_s=full_time,
            full_cpu_s=full_cpu,
            full_growth=target.stat().st_size - before,
            full_members=logical,
            new_physical_members=physical,
            new_logical_members=copied,
            candidate_s=duration,
            candidate_cpu_s=cost,
            candidate_db=delta.stat().st_size,
            candidate_bytes=len(payload),
            candidate_members_walked=touched,
            changed_owners=diff,
            metadata_and_fingerprint_match=True,
            memory=rss(),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    for repeat in range(args.repeat):
        for action in ("codec", "move"):
            trial(args.fixture.resolve(), action, repeat)
