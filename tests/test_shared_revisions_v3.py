"""Revisions retain physical membership and independently verifiable logical scope."""

import sqlite3
from contextlib import closing

from approval_helpers import reviewed_app
from archivist import schema
from archivist.store import Store
from test_core import Fixture


class SharedRevisionTests(Fixture):
    def test_schema_four_upgrade_preserves_original_members_and_backup(self):
        self.file("group/one")
        plan = self.plan()
        database = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(database)) as db:
            db.execute("DROP TABLE shared_packages")
            db.execute("PRAGMA user_version=4")
            db.commit()
            fingerprint = schema.logical_digest(db)
            original = db.execute("SELECT * FROM members ORDER BY node_id").fetchall()
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 5)
            self.assertEqual(store.need("plans", plan["id"])["fingerprint"], plan["fingerprint"])
            self.assertEqual(
                [tuple(r) for r in store.db.execute("SELECT * FROM plan_members ORDER BY node_id")],
                original,
            )
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM shared_packages").fetchone()[0], 0
            )
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v4.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), fingerprint)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
