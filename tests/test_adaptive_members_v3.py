"""Adaptive ownership must be indistinguishable from an expanded assignment."""

import sqlite3
from contextlib import closing
from unittest.mock import patch

from approval_helpers import reviewed_app
from test_core import Fixture
from archivist import evidence, membership, owner_schema, schema
from archivist.store import Store
from archivist.util import Problem


class OwnershipUpgrade(Fixture):
    def test_upgrade_eight_interruption_backup_and_reuse(self):
        for i in range(22):
            self.file(f"group/entry-{i}")
        plan = self.plan()
        path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(f"""
                ALTER TABLE members RENAME TO current_members;
                DROP INDEX package_members;
                CREATE TABLE members(plan_key INTEGER NOT NULL, node_id INTEGER NOT NULL REFERENCES nodes(id),
                    package_key INTEGER NOT NULL,{owner_schema.SPAN},PRIMARY KEY(plan_key,node_id),
                    FOREIGN KEY(plan_key,package_key) REFERENCES owner_keys(plan_key,id)) WITHOUT ROWID;
                CREATE UNIQUE INDEX package_members ON members(plan_key,package_key,node_id);
                INSERT INTO members SELECT plan_key,node_id,package_key,span FROM current_members;
                DROP TABLE current_members;
                PRAGMA user_version=8;
            """)
            evidence.check_database(db)
            original = schema.logical_digest(db)
            before = db.execute("SELECT * FROM members ORDER BY node_id").fetchall()
        upgrade = owner_schema.upgrade_eight

        def fail(db):
            upgrade(db)
            raise OSError("interrupted after column change")

        with patch.object(owner_schema, "upgrade_eight", side_effect=fail):
            with self.assertRaisesRegex(OSError, "column change"):
                reviewed_app(self.workspace)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("pragma user_version").fetchone()[0], 8)
            self.assertEqual(schema.logical_digest(db), original)
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(
                [(*row, None) for row in before],
                [tuple(r) for r in store.db.execute("SELECT * FROM members ORDER BY node_id")],
            )
            evidence.check_database(store.db)
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v8.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), original)
        self.assertEqual(self.build(plan)["state"], "COMPLETE")

    def test_reader_orders_sparse_bits_and_detects_wrong_owner_or_duplicate(self):
        for i in range(24):
            self.file(f"group/file-{i}")
        plan = self.plan()["id"]
        with Store(self.workspace) as store:
            db = store.db
            row = db.execute(
                "SELECT plan_key,package_key,node_id FROM members WHERE span=24"
            ).fetchone()
            plan_key, owner, first = row
            pid = db.execute("SELECT package_id FROM owner_keys WHERE id=?", (owner,)).fetchone()[0]
            nodes = [first + i for i in [0, 4, 5, 11, 23]]
            bits = sum(1 << (n - first) for n in nodes)
            mask = owner_schema.encode(plan_key, owner, first, 24, bits)
            db.execute("UPDATE members SET mask=? WHERE node_id=?", (mask, first))
            db.execute("UPDATE packages SET file_count=5 WHERE plan_id=? AND id=?", (plan, pid))
            membership.validate_draft(store, plan)
            with membership.identities(store, plan, pid) as rows:
                self.assertEqual([r[0] for r in rows], nodes)
            for i in range(6):
                self.assertEqual(
                    [r["id"] for r in membership.page(store, plan, pid, 2, i)], nodes[i : i + 2]
                )
            self.assertIsNone(membership.member(store, plan, first + 1))
            self.assertEqual(membership.intersecting(store, plan, [first + 1, first + 2]), [])
            self.assertEqual(membership.intersecting(store, plan, [first + 3, first + 4]), [pid])
            db.execute("SAVEPOINT damage")
            db.execute(
                "UPDATE members SET mask=? WHERE node_id=?",
                (owner_schema.encode(plan_key, owner + 1, first, 24, bits), first),
            )
            with self.assertRaisesRegex(Problem, "bitmap"):
                evidence.check_database(db)
            db.execute("ROLLBACK TO damage")
            db.execute(
                "INSERT INTO members(plan_key,package_key,node_id) VALUES(?,?,?)",
                (plan_key, owner, first + 4),
            )
            with self.assertRaisesRegex(Problem, "Overlapping"):
                membership.validate_draft(store, plan)
            db.rollback()
