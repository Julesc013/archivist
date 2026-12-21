"""Frozen assignments must expand exactly and survive a verified upgrade."""

from contextlib import closing
import sqlite3

from approval_helpers import reviewed_app
from archivist import evidence, owner_schema, schema
from archivist.store import Store
from archivist.util import Problem
from test_core import Fixture


class RangeTests(Fixture):
    def test_v7_upgrade_retains_singletons_and_a_readable_original(self):
        self.file("a/one")
        self.file("b/two")
        base = self.plan()
        path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                ALTER TABLE members RENAME TO current_members;
                DROP INDEX package_members;
                CREATE TABLE members(plan_key INTEGER NOT NULL, node_id INTEGER NOT NULL REFERENCES nodes(id),
                    package_key INTEGER NOT NULL, PRIMARY KEY(plan_key,node_id),
                    FOREIGN KEY(plan_key,package_key) REFERENCES owner_keys(plan_key,id)) WITHOUT ROWID;
                CREATE INDEX package_members ON members(plan_key,package_key,node_id);
                INSERT INTO members SELECT m.plan_key,n.id,m.package_key FROM current_members m
                    JOIN nodes n ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1);
                DROP TABLE current_members;
                PRAGMA user_version=7;
            """)
            evidence.check_database(db)
            expected = db.execute("SELECT * FROM members ORDER BY node_id").fetchall()
            original = schema.logical_digest(db)
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(
                [(a, b, c, 1) for a, b, c in expected],
                [tuple(row) for row in store.db.execute("SELECT * FROM members ORDER BY node_id")],
            )
            evidence.check_database(store.db)
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v7.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), original)
        self.assertEqual(self.build(base)["state"], "COMPLETE")

    def test_ordered_expansion_rejects_overlap_and_missing_tail(self):
        for i in range(8):
            self.file(f"dir/{i}")
        self.plan()
        with Store(self.workspace) as store:
            db = store.db
            node = db.execute("SELECT max(id) FROM nodes").fetchone()[0]
            low = db.execute("SELECT min(node_id) FROM members").fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE members SET span=?", (owner_schema.MAX_SPAN + 1,))
            db.execute("UPDATE members SET span=? WHERE node_id=?", (node - low + 1, low))
            with self.assertRaisesRegex(Problem, "overlapping"):
                evidence.check_database(db)
            db.rollback()
            db.execute(
                "UPDATE members SET span=?-node_id+2 WHERE node_id=(SELECT max(node_id) FROM members)",
                (node,),
            )
            with self.assertRaisesRegex(Problem, "incomplete"):
                evidence.check_database(db)
            db.rollback()
