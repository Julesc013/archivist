"""Logical plan reads use the caller's transaction and immutable owner projection."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import sqlite3

from .util import require


class Draft:
    """Assign a draft inside one transaction. Cache only the active package."""

    def __init__(self, store, plan_id):
        self.db = store.db
        self.plan_id = plan_id
        self._last = self._keys = None

    def keys(self, package_id):
        if self._keys is not None and self._last == package_id:
            return self._keys
        row = self.db.execute(
            "SELECT plan_key,id FROM owner_keys WHERE plan_id=? AND package_id=?",
            (self.plan_id, package_id),
        ).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO plan_keys(plan_id) VALUES (?) ON CONFLICT(plan_id) DO NOTHING",
                (self.plan_id,),
            )
            plan = self.db.execute(
                "SELECT id FROM plan_keys WHERE plan_id=?", (self.plan_id,)
            ).fetchone()[0]
            package = self.db.execute(
                "INSERT INTO owner_keys(plan_key,plan_id,package_id) VALUES (?,?,?)",
                (plan, self.plan_id, package_id),
            ).lastrowid
            row = plan, package
        self._last, self._keys = package_id, tuple(row)
        return self._keys

    def add(self, package_id, node):
        plan, package = self.keys(package_id)
        self.db.execute(
            "INSERT INTO members(plan_key,node_id,package_key) VALUES (?,?,?)",
            (plan, node, package),
        )


def transfer(store, plan_id, source, target):
    """Move all members between two existing physical groups in the same draft."""
    rows = store.db.execute(
        "SELECT plan_key,id,package_id FROM owner_keys WHERE plan_id=? AND package_id IN (?,?)",
        (plan_id, source, target),
    )
    keys = {pid: (plan, key) for plan, key, pid in rows}
    require(len(keys) == 2, "MEMBERSHIP", "Missing draft ownership")
    store.db.execute(
        "UPDATE members SET package_key=? WHERE plan_key=? AND package_key=?",
        (keys[target][1], *keys[source]),
    )


_JOIN = " FROM plan_members m JOIN observed_nodes n ON n.id=m.node_id "
_PACKAGE = """ FROM plan_ranges m CROSS JOIN observed_nodes n
    ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1)
    WHERE m.plan_id=? AND m.package_id=? """
_ORDER = "ORDER BY m.node_id,n.id"


@contextmanager
def _stream(store, sql, args):
    cursor = store.db.execute(sql, args)
    try:
        yield cursor
    except BaseException:
        # Preserve the original cancellation, I/O or consumer error.
        with suppress(sqlite3.Error):
            cursor.close()
        raise
    else:
        cursor.close()


def ordered(store, plan_id, package_id):
    """Open one ordered cursor, including directories, without touching source files."""
    return _stream(store, "SELECT n.*" + _PACKAGE + _ORDER, (plan_id, package_id))


def identities(store, plan_id, package_id):
    return _stream(store, "SELECT n.id,n.kind" + _PACKAGE + _ORDER, (plan_id, package_id))


def member(store, plan_id, node_id):
    return store.one(
        "SELECT n.*,m.package_id" + _JOIN + "WHERE m.plan_id=? AND n.id=?", (plan_id, node_id)
    )


def page(store, plan_id, package_id, limit, offset):
    return store.rows(
        "SELECT n.id,n.name,n.kind,n.size,n.mtime_ns,n.mode,n.class,n.extension,n.sha256"
        + _PACKAGE
        + _ORDER
        + " LIMIT ? OFFSET ?",
        (plan_id, package_id, limit, offset),
    )


def count(store, plan_id, package_id):
    return store.db.execute(
        "SELECT coalesce(sum(span),0) FROM plan_ranges WHERE plan_id=? AND package_id=?",
        (plan_id, package_id),
    ).fetchone()[0]


def sample(store, plan_id, package_id):
    return store.rows(
        "SELECT n.*" + _PACKAGE + "AND n.size>0 ORDER BY n.size DESC,n.id LIMIT 16",
        (plan_id, package_id),
    )


def class_sizes(store, plan_id, package_id):
    return store.rows(
        "SELECT n.class,SUM(n.size) amount" + _PACKAGE + "AND n.kind='file' GROUP BY n.class",
        (plan_id, package_id),
    )


def file_count(store, plan_id):
    return store.db.execute(
        "SELECT COUNT(*)" + _JOIN + "WHERE m.plan_id=? AND n.kind='file'", (plan_id,)
    ).fetchone()[0]


def recorded_hashes(store, plan_id):
    return _stream(
        store,
        "SELECT n.id,n.size,n.sha256,m.package_id,ps.namespace"
        + _JOIN
        + "JOIN plan_sources ps ON ps.plan_id=m.plan_id AND ps.snapshot_id=n.snapshot_id "
        "WHERE m.plan_id=? AND n.kind='file' AND n.sha256 IS NOT NULL ORDER BY n.id",
        (plan_id,),
    )
