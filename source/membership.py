"""Logical plan reads use the caller's transaction and immutable owner projection."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import sqlite3

_JOIN = " FROM plan_members m JOIN observed_nodes n ON n.id=m.node_id "
_PACKAGE = _JOIN + "WHERE m.plan_id=? AND m.package_id=? "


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
    return _stream(store, "SELECT n.*" + _PACKAGE + "ORDER BY m.node_id", (plan_id, package_id))


def identities(store, plan_id, package_id):
    return _stream(
        store, "SELECT n.id,n.kind" + _PACKAGE + "ORDER BY m.node_id", (plan_id, package_id)
    )


def member(store, plan_id, node_id):
    return store.one(
        "SELECT n.*,m.package_id" + _JOIN + "WHERE m.plan_id=? AND n.id=?", (plan_id, node_id)
    )


def page(store, plan_id, package_id, limit, offset):
    return store.rows(
        "SELECT n.id,n.name,n.kind,n.size,n.mtime_ns,n.mode,n.class,n.extension,n.sha256"
        + _PACKAGE
        + "ORDER BY m.node_id LIMIT ? OFFSET ?",
        (plan_id, package_id, limit, offset),
    )


def count(store, plan_id, package_id):
    return store.db.execute(
        "SELECT COUNT(*) FROM plan_members WHERE plan_id=? AND package_id=?", (plan_id, package_id)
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
