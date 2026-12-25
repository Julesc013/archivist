"""Consolidate provisional data groups before the first plan is frozen.

Keep the original cohesive units until a residual pool has found a home.
Only the final assignment rewrites membership. Work in one source at a time.
"""

from __future__ import annotations

import sqlite3
from . import membership, recovery


def _common(a, b):
    parts = []
    for left, right in zip(a.split("/"), b.split("/")):
        if left != right:
            break
        parts.append(left)
    return "/".join(parts)


def _candidate(db, item, kind, target, limit, *, siblings=False):
    """Prefer a local fit, then a fit anywhere with the same encoding."""
    room = limit - item["cost"]
    preferred = target - item["cost"]
    if room < 0:
        return None
    for local in (True,) if siblings else (True, False):
        where = "kind=? AND codec=? AND level=? AND members<=?"
        args = (
            kind,
            item["codec"],
            item["level"],
            recovery.payload_member_limit(item["codec"]) - item["members"],
        )
        if local:
            where += " AND parent=?"
            args += (item["parent"],)
        for clause, bounds, order in (
            ("cost<=?", (preferred,), "DESC"),
            ("cost>? AND cost<=?", (preferred, room), "ASC"),
        ):
            result = db.execute(
                f"SELECT * FROM bins WHERE {where} AND {clause} ORDER BY cost {order},anchor,id LIMIT 1",
                args + bounds,
            ).fetchone()
            if result:
                return result
    return None


def _absorb(db, host, item, threshold, *, ready="host"):
    size = host["size"] + item["size"]
    anchor = _common(host["anchor"], item["anchor"])
    # A combined anchor can be the sibling directory itself. Moving its
    # lookup key to the grandparent would strand the next local sibling.
    parent = host["parent"] if host["parent"] == item["parent"] else anchor.rpartition("/")[0]
    db.execute(
        "UPDATE bins SET size=?,cost=cost+?,members=members+?,kind=?,anchor=?,parent=?,merged=1 WHERE id=?",
        (
            size,
            item["cost"],
            item["members"],
            ready if size >= threshold else "pool",
            anchor,
            parent,
            host["id"],
        ),
    )


def _group(db, threshold, target, limit, progress, *, fill=False):
    # A stable input order independent of filesystem enumeration. Pool whole
    # siblings and root files before considering established projects.
    for unit in db.execute("SELECT * FROM units ORDER BY parent,cost DESC,anchor,id"):
        progress.check()
        kind = "host" if unit["size"] >= threshold else "pool"
        partner = (
            _candidate(db, unit, "pool", target, limit, siblings=True) if kind == "pool" else None
        )
        # Reaching the minimum does not close a group made of small
        # siblings. Keep filling it up to the target. Intact projects are
        # never candidates here, even if they have exactly the same size.
        if kind == "pool" and not partner:
            partner = _candidate(
                db, unit, "filling", target, limit if fill else target, siblings=True
            )
        if partner:
            _absorb(db, partner, unit, threshold, ready="filling")
            owner = partner["id"]
        else:
            owner = unit["id"]
            db.execute("INSERT INTO bins VALUES (?,?,?,?,?,?,?,?,?,0)", (*unit, kind))
        db.execute("INSERT INTO assignments VALUES (?,?)", (unit["id"], owner))

    db.execute("UPDATE bins SET kind='host' WHERE kind='filling'")
    _combine_pools(db, threshold, target, limit, progress, fill)
    # Freeze the list before changing bins. A combined pool may fit nowhere
    # even though its original components can each fit a different host.
    db.execute(
        "CREATE TABLE residuals AS SELECT * FROM bins WHERE kind='pool' ORDER BY cost DESC,anchor,id"
    )
    for pool in db.execute("SELECT * FROM residuals ORDER BY rowid"):
        progress.check()
        host = _candidate(db, pool, "host", target, limit)
        if host:
            _absorb(db, host, pool, threshold)
            db.execute("UPDATE assignments SET owner=? WHERE owner=?", (host["id"], pool["id"]))
            db.execute("DELETE FROM bins WHERE id=?", (pool["id"],))
            continue
        # Keep one original id for whatever is left. Read from a separate
        # immutable list so updates cannot skip a row under SQLite.
        db.execute("DELETE FROM parts")
        db.execute("INSERT INTO parts SELECT id FROM assignments WHERE owner=?", (pool["id"],))
        if db.execute("SELECT count(*) FROM parts").fetchone()[0] < 2:
            continue
        db.execute("DELETE FROM bins WHERE id=?", (pool["id"],))
        remainder = None
        for unit in db.execute(
            "SELECT u.* FROM parts p JOIN units u ON u.id=p.id ORDER BY u.cost DESC,u.anchor,u.id"
        ):
            progress.check()
            # Only after the entire remainder has failed to fit, place the
            # largest constituent in the tightest available space. Keep
            # larger gaps open for combinations of the smaller constituents.
            host = _candidate(db, unit, "host", limit, limit)
            if host:
                _absorb(db, host, unit, threshold)
                owner = host["id"]
            elif remainder is None:
                owner = remainder = unit["id"]
                db.execute("INSERT INTO bins VALUES (?,?,?,?,?,?,?,?,'pool',0)", tuple(unit))
            else:
                owner = remainder
                _absorb(
                    db,
                    db.execute("SELECT * FROM bins WHERE id=?", (owner,)).fetchone(),
                    unit,
                    threshold,
                )
            db.execute("UPDATE assignments SET owner=? WHERE id=?", (owner, unit["id"]))

    # A partial absorption can open space for another small group.
    _combine_pools(db, threshold, target, limit, progress, fill)


def _combine_pools(db, threshold, target, limit, progress, fill):
    db.execute("UPDATE bins SET kind='pending' WHERE kind='pool'")
    # Only one running total per encoding, independent of the directory count.
    remaining = {}
    if fill:
        for codec, level, size, cost, members in db.execute(
            "SELECT codec,level,size,cost,members FROM bins WHERE kind='pending'"
        ):
            progress.check()
            a, b, n = remaining.get((codec, level), (0, 0, 0))
            remaining[codec, level] = a + size, b + cost, n + members
    while True:
        progress.check()
        item = db.execute(
            "SELECT * FROM bins WHERE kind='pending' ORDER BY cost DESC,anchor,id LIMIT 1"
        ).fetchone()
        if not item:
            if fill:
                db.execute("UPDATE bins SET kind='host' WHERE kind='filling'")
            return
        partner = _candidate(db, item, "pool", target, limit)
        if fill:
            key = item["codec"], item["level"]
            size, cost, members = remaining[key]
            left = size - item["size"]
            remaining[key] = left, cost - item["cost"], members - item["members"]
            # Fill only combined residuals. Reserve this unit when adding
            # it would strand a tail that could form a legal group with it.
            if not partner:
                partner = _candidate(db, item, "filling", target, limit)
                if partner and left < threshold <= size and cost <= limit:
                    cap = recovery.payload_member_limit(item["codec"])
                    if members <= cap and (
                        cost + partner["cost"] > limit or members + partner["members"] > cap
                    ):
                        partner = None
        if partner:
            _absorb(db, partner, item, threshold, ready="filling" if fill else "host")
            db.execute("UPDATE assignments SET owner=? WHERE owner=?", (partner["id"], item["id"]))
            db.execute("DELETE FROM bins WHERE id=?", (item["id"],))
        else:
            db.execute("UPDATE bins SET kind='pool' WHERE id=?", (item["id"],))


def consolidate(store, plan, snapshot, policy, progress, overhead):
    threshold = policy.merge_threshold()
    if not threshold:
        return
    with store.temporary_database("archivist-groups-") as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE units(id TEXT PRIMARY KEY,anchor TEXT,parent TEXT,codec TEXT,level INTEGER,size INTEGER,cost INTEGER,members INTEGER);
            CREATE INDEX siblings ON units(parent,cost DESC,anchor,id);
            CREATE TABLE bins(id TEXT PRIMARY KEY,anchor TEXT,parent TEXT,codec TEXT,level INTEGER,size INTEGER,cost INTEGER,members INTEGER,kind TEXT,merged INTEGER);
            CREATE INDEX local_fit ON bins(kind,codec,level,parent,cost,anchor,id);
            CREATE INDEX source_fit ON bins(kind,codec,level,cost,anchor,id);
            CREATE INDEX pending_order ON bins(kind,cost DESC,anchor,id);
            CREATE INDEX matching ON bins(codec,level,id);
            CREATE TABLE assignments(id TEXT PRIMARY KEY,owner TEXT);
            CREATE INDEX constituents ON assignments(owner,id);
            CREATE TABLE parts(id TEXT PRIMARY KEY);
        """)
        for row in store.db.execute(
            """SELECT p.id,p.anchor,p.reason,p.codec,p.level,SUM(n.size) size,SUM(n.total_cost) cost,COUNT(*) members
               FROM packages p CROSS JOIN owned_members m ON m.plan_id=p.plan_id AND m.package_id=p.id
               CROSS JOIN nodes n ON n.id=m.node_id
               WHERE p.plan_id=? AND p.snapshot_id=? AND p.kind='data' GROUP BY p.id""",
            (plan, snapshot),
        ):
            progress.check()
            anchor = row["anchor"]
            parent = anchor.rpartition("/")[0] if row["reason"] == "WHOLE_DIRECTORY" else anchor
            db.execute(
                "INSERT INTO units VALUES (?,?,?,?,?,?,?,?)",
                (
                    row["id"],
                    anchor,
                    parent,
                    row["codec"],
                    row["level"],
                    row["size"],
                    row["cost"],
                    row["members"],
                ),
            )
        _group(
            db,
            threshold,
            policy.target - overhead,
            policy.preferred_limit() - overhead,
            progress,
            fill=policy.target_slack is not None,
        )
        # Each owner keeps its own id, so moving a unit never moves an earlier
        # assignment a second time. Metadata and saved revisions never participate.
        for unit, owner in db.execute("SELECT id,owner FROM assignments WHERE id<>owner"):
            progress.check()
            membership.transfer(store, plan, unit, owner)
            store.db.execute("DELETE FROM packages WHERE plan_id=? AND id=?", (plan, unit))
        counts = db.execute("SELECT count(*) FROM bins").fetchone()[0]
        for row in db.execute("SELECT * FROM bins"):
            progress.check()
            if row["size"] < policy.preferred_minimum():
                if row["size"] >= threshold:
                    reason = "SMALL_POLICY"
                elif counts == 1:
                    reason = "SMALL_SOURCE"
                elif not db.execute(
                    "SELECT 1 FROM bins WHERE codec=? AND level=? AND id<>? LIMIT 1",
                    (row["codec"], row["level"], row["id"]),
                ).fetchone():
                    reason = "SMALL_ENCODING"
                else:
                    reason = "SMALL_NO_CAPACITY"
            elif row["merged"]:
                reason = "SMALL_GROUPS_COMBINED"
            else:
                continue
            store.db.execute(
                "UPDATE packages SET anchor=?,reason=? WHERE plan_id=? AND id=?",
                (row["anchor"], reason, plan, row["id"]),
            )
