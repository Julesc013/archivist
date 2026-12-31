"""Fresh workspace schema and identity become visible together or not at all."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from approval_helpers import external_change, reviewed_app
from archivist import store
from archivist.application import Application
from archivist.util import APP_ID, Problem


class WorkspaceBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-bootstrap-test-")
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()

    def test_open_session_never_initializes_a_missing_database(self):
        app = reviewed_app(self.base / "data #1 %20")
        app.call("set_preferences", {"appearance": "dark"})
        path = app.workspace / "workspace.sqlite"
        parked = path.rename(self.base / "parked")
        for request in (
            lambda: app.call("status"),
            lambda: app.call("set_preferences", {"appearance": "light"}),
            lambda: app.resolve_arguments("scan", {}),
            lambda: app.call("jobs"),
        ):
            with self.assertRaises(Problem) as caught:
                request()
            self.assertEqual(caught.exception.code, "WORKSPACE_MISSING")
            self.assertFalse(path.exists())
        parked.rename(path)
        self.assertEqual(app.call("preferences")["appearance"], "dark")

    def test_database_disappears_between_inspection_and_open(self):
        app = reviewed_app(self.base / "workspace")
        path = app.workspace / "workspace.sqlite"
        connect = sqlite3.connect

        def disconnect(*args, **kwargs):
            if args[0] != ":memory:":
                external_change(lambda: path.rename(self.base / "parked"))
            return connect(*args, **kwargs)

        with mock.patch.object(sqlite3, "connect", disconnect), self.assertRaises(
            Problem
        ) as caught:
            app.call("status")
        self.assertEqual(caught.exception.code, "WORKSPACE_MISSING")
        self.assertFalse(path.exists())

    def test_session_rejects_another_valid_collection_at_the_same_path(self):
        app = reviewed_app(self.base / "workspace")
        other = reviewed_app(self.base / "other")
        path = app.workspace / "workspace.sqlite"
        parked = path.rename(self.base / "parked")
        (other.workspace / path.name).rename(path)
        replacement = reviewed_app(app.workspace)
        before = replacement.call("history")
        for action, args in (
            ("status", {}),
            ("set_preferences", {"appearance": "dark"}),
            ("jobs", {}),
        ):
            with self.assertRaises(Problem) as caught:
                app.call(action, args)
            self.assertEqual(caught.exception.code, "WORKSPACE_CHANGED")
        self.assertEqual(replacement.call("history"), before)
        parked.replace(path)
        self.assertEqual(app.call("history"), [])

    def assert_unaccepted(self, root):
        path = root / "workspace.sqlite"
        self.assertTrue(path.is_file(), "Failed owned database remains available for inspection")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA application_id").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT name FROM sqlite_master").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        before = path.read_bytes()
        for create in (False, True):
            with self.assertRaises(Problem) as caught:
                store.Store(
                    root,
                    create=create,
                    workspace_approval=Application.review_workspace(root)["approval"],
                )
            self.assertEqual(caught.exception.code, "WORKSPACE_VERSION")
            self.assertEqual(path.read_bytes(), before)

    def test_independent_reader_never_sees_schema_without_initial_identity(self):
        root = self.base / "workspace"
        observed = []
        original_uid = store.uid

        def inspect_before_metadata(kind):
            try:
                with closing(sqlite3.connect(root / "workspace.sqlite", timeout=0)) as db:
                    observed.append(
                        (
                            db.execute("PRAGMA application_id").fetchone()[0],
                            db.execute("PRAGMA user_version").fetchone()[0],
                            db.execute("SELECT name FROM sqlite_master").fetchall(),
                        )
                    )
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                observed.append("locked")
            return original_uid(kind)

        with mock.patch.object(store, "uid", inspect_before_metadata):
            with store.Store(
                root, workspace_approval=Application.review_workspace(root)["approval"]
            ) as opened:
                self.assertEqual(opened.db.execute("PRAGMA synchronous").fetchone()[0], 2)
                identity = opened.one("SELECT value FROM meta WHERE key='collection_id'")["value"]
                created = opened.one("SELECT value FROM meta WHERE key='created'")["value"]
        self.assertEqual(len(observed), 1)
        self.assertIn(observed[0], ((0, 0, []), "locked"))
        with store.Store(
            root, create=False, workspace_approval=Application.review_workspace(root)["approval"]
        ) as reopened:
            self.assertEqual(reopened.db.execute("PRAGMA application_id").fetchone()[0], APP_ID)
            self.assertEqual(
                reopened.db.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION
            )
            self.assertEqual(
                reopened.one("SELECT value FROM meta WHERE key='collection_id'")["value"], identity
            )
            self.assertEqual(
                reopened.one("SELECT value FROM meta WHERE key='created'")["value"], created
            )
            self.assertEqual(reopened.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertIsNone(reopened.db.execute("PRAGMA foreign_key_check").fetchone())
            self.assertFalse(reopened.db.in_transaction)

    def test_schema_failure_rolls_back_all_created_objects(self):
        root = self.base / "schema-failure"
        with mock.patch.object(store, "SCHEMA", store.SCHEMA + "\nINVALID BOOTSTRAP SQL;"):
            with self.assertRaises(sqlite3.OperationalError):
                store.Store(root, workspace_approval=Application.review_workspace(root)["approval"])
        self.assert_unaccepted(root)

    def test_unconfirmed_full_synchronization_refuses_before_schema_writes(self):
        root = self.base / "unsafe-sync"
        connect = sqlite3.connect

        class UnconfirmedSync(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                if sql == "PRAGMA synchronous=FULL":
                    sql = "PRAGMA synchronous=OFF"
                return super().execute(sql, *args, **kwargs)

        def open_database(*args, **kwargs):
            return connect(*args, factory=UnconfirmedSync, **kwargs)

        with mock.patch.object(store.sqlite3, "connect", open_database):
            with self.assertRaises(Problem) as caught:
                store.Store(root, workspace_approval=Application.review_workspace(root)["approval"])
        self.assertEqual(caught.exception.code, "SQLITE_DURABILITY")
        self.assert_unaccepted(root)

    def test_metadata_failure_rolls_back_headers_schema_and_earlier_metadata(self):
        for function in ("uid", "now"):
            with self.subTest(function=function):
                root = self.base / function
                failure = RuntimeError("injected " + function + " failure")
                with mock.patch.object(store, function, side_effect=failure):
                    with self.assertRaises(RuntimeError) as caught:
                        store.Store(
                            root, workspace_approval=Application.review_workspace(root)["approval"]
                        )
                self.assertIs(caught.exception, failure)
                self.assert_unaccepted(root)

    def test_commit_failure_rolls_back_complete_unpublished_bootstrap(self):
        root = self.base / "commit-failure"
        connect = sqlite3.connect
        failure = sqlite3.OperationalError("injected bootstrap commit failure")

        class FailedCommit(sqlite3.Connection):
            def commit(self):
                raise failure

        def open_database(*args, **kwargs):
            return connect(*args, factory=FailedCommit, **kwargs)

        with mock.patch.object(store.sqlite3, "connect", open_database):
            with self.assertRaises(sqlite3.OperationalError) as caught:
                store.Store(root, workspace_approval=Application.review_workspace(root)["approval"])
        self.assertIs(caught.exception, failure)
        self.assert_unaccepted(root)

    def test_failed_cleanup_preserves_original_error(self):
        root = self.base / "cleanup-failure"
        connect = sqlite3.connect
        failure = RuntimeError("original bootstrap failure")
        cleanup = OSError("secondary close failure")

        class FailedClose(sqlite3.Connection):
            def close(self):
                super().close()
                raise cleanup

        def open_database(*args, **kwargs):
            return connect(*args, factory=FailedClose, **kwargs)

        with mock.patch.object(store.sqlite3, "connect", open_database):
            with mock.patch.object(store, "uid", side_effect=failure):
                with self.assertRaises(RuntimeError) as caught:
                    store.Store(
                        root, workspace_approval=Application.review_workspace(root)["approval"]
                    )
        self.assertIs(caught.exception, failure)
        self.assertIs(caught.exception.__cause__, cleanup)
        self.assert_unaccepted(root)

    def test_process_exit_before_metadata_never_publishes_workspace_identity(self):
        root = self.base / "process-exit"
        script = """
import os, sys
from archivist import store
from archivist.application import Application
store.uid = lambda kind: os._exit(73)
store.Store(sys.argv[1], workspace_approval=Application.review_workspace(sys.argv[1])["approval"])
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(root)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 73, child.stderr.decode(errors="replace"))
        self.assert_unaccepted(root)
