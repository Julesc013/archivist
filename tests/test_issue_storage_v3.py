"""The physical layout can change. The complete diagnostic transcript cannot."""

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from approval_helpers import reviewed_app
from legacy_inventory import legacy_issues
from test_core import Fixture
from archivist import evidence, issue_schema, schema
from archivist.store import Store
from archivist.util import Problem


def transcript(db):
    return [tuple(row) for row in db.execute("SELECT * FROM issues ORDER BY id")]


class Diagnostics(Fixture):
    def observe(self):
        self.file("Ω/text")
        self.file("Ω/text-two")
        sid = self.scan()["snapshot_id"]
        with Store(self.workspace) as store:
            for ident, name in store.db.execute(
                "SELECT id,name FROM observed_nodes WHERE kind='file' AND snapshot_id=? ORDER BY id",
                (sid,),
            ):
                store.issue(sid, "Ω/" + name, "MORE", "identical detail", "info", ident)
            store.issue(sid, "Ω/other", "MORE", "identical detail", "info", ident)
            store.issue(sid, "row:45", "IMPORT", "not a file", "error")
            store.commit()
            return sid, ident, transcript(store.db)

    def test_same_names_multiple_scans_and_non_node_errors(self):
        first, ident, before = self.observe()
        second = self.scan()["snapshot_id"]
        with Store(self.workspace) as store:
            self.assertEqual(store.one("SELECT count(*) n FROM issue_groups")["n"], 2)
            self.assertEqual(
                [r[0] for r in store.db.execute("SELECT literal FROM issue_records ORDER BY id")],
                [None, None, "Ω/other", "row:45"],
            )
            store.issue(
                second,
                "Ω/" + store.one("SELECT name FROM nodes WHERE id=?", (ident,))["name"],
                "OTHER",
                node_id=ident,
            )
            self.assertEqual(transcript(store.db)[:-1], before)
            self.assertNotEqual(first, second)
            evidence.check_database(store.db)
            store.db.execute("UPDATE issue_records SET literal=NULL WHERE id=5")
            with self.assertRaises(Problem) as caught:
                evidence.check_database(store.db)
            self.assertEqual(caught.exception.code, "ISSUE_REFERENCE")

    def previous(self):
        _, _, expected = self.observe()
        path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            legacy_issues(db)
            db.execute("PRAGMA user_version=9")
            db.execute("UPDATE issues SET id=90 WHERE id=4")
            db.commit()
            self.assertEqual(transcript(db)[:-1], expected[:-1])
            return path, transcript(db)

    def test_upgrade_checks_all_fields_and_rolls_back_before_retry(self):
        path, expected = self.previous()
        append = issue_schema.append

        def corrupt(db, *args):
            append(db, *args)
            db.execute("UPDATE issue_records SET literal='different' WHERE id=1")

        with patch.object(issue_schema, "append", side_effect=corrupt):
            with self.assertRaises(Problem) as caught:
                reviewed_app(self.workspace)
            self.assertEqual(caught.exception.code, "MIGRATION_ISSUES")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(transcript(db), expected)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(transcript(store.db), expected)
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            evidence.check_database(store.db)
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v9.sqlite")) as db:
            self.assertEqual(transcript(db), expected)

    @unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "RAM restore unavailable")
    def test_old_save_upgrades_only_in_private_memory(self):
        path, expected = self.previous()
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
        image = path.read_bytes()
        with Store.in_memory(64 * 1024**2, image=image) as store:
            self.assertEqual(transcript(store.db), expected)
            evidence.check_database(store.db)
        self.assertEqual(path.read_bytes(), image)
