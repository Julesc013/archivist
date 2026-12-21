"""Logical plan reads use the caller's transaction and immutable owner projection."""

from __future__ import annotations

from contextlib import contextmanager, suppress
import sqlite3

_JOIN = " FROM plan_members m JOIN nodes n ON n.id=m.node_id "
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
