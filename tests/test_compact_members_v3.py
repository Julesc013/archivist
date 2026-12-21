"""The compact index must preserve owners, revisions and plan scope."""

from __future__ import annotations

from contextlib import closing
import sqlite3
from unittest.mock import patch

from approval_helpers import reviewed_app
from legacy_inventory import legacy_nodes
from test_core import Fixture
from archivist import evidence, membership, owner_schema, planning, schema
from archivist.progress import Progress
from archivist.store import Store


class CompactOwnersTests(Fixture):
    def test_physical_keys_cannot_cross_a_plan_and_stream_is_indexed(self):
        self.file("a/x")
        sid = self.scan()["snapshot_id"]
        a, b = self.plan(sid), self.plan(sid)
        with Store(self.workspace) as store:
            key, ident, node = store.db.execute(
                "SELECT plan_key, package_key, node_id FROM members LIMIT 1"
            ).fetchone()
            self.assertTrue(all(type(v) is int for v in (key, ident, node)))
            other = store.db.execute(
                "SELECT id FROM owner_keys WHERE plan_key<>? LIMIT 1", (key,)
            ).fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                store.db.execute(
                    "UPDATE members SET package_key=? WHERE plan_key=? AND node_id=?",
                    (other, key, node),
                )
            for plan in (a, b):
                statement = "SELECT n.*" + membership._PACKAGE + "ORDER BY m.node_id"
                steps = " ".join(
                    row[-1]
                    for row in store.db.execute(
                        "EXPLAIN QUERY PLAN " + statement, (plan["id"], "P000001")
                    )
                )
                self.assertIn("package_members", steps)
                self.assertNotIn("TEMP B-TREE", steps)
            self.assertEqual(store.rows("PRAGMA foreign_key_check"), [])

    def test_upgrade_six_with_shared_owner_and_failure_after_rekey(self):
        self.file("a/x")
        self.file("b/y")
        base = self.plan()
        with Store(self.workspace) as store:
            child = planning.revise_plan(
                store, base["id"], Progress(), codec_changes={"P000001": {"codec": "gzip"}}
            )
            before = [
                tuple(row)
                for row in store.db.execute("SELECT * FROM plan_members ORDER BY plan_id,node_id")
            ]
        path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            legacy_nodes(db, 6)
            original = schema.logical_digest(db)
        compact = owner_schema.compact

        def fail(db):
            compact(db)
            raise RuntimeError("after owners")

        with patch.object(owner_schema, "compact", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "after owners"):
                reviewed_app(self.workspace)
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(schema.logical_digest(db), original)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            evidence.check_database(db)
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(
                before,
                [
                    tuple(row)
                    for row in store.db.execute(
                        "SELECT * FROM plan_members ORDER BY plan_id,node_id"
                    )
                ],
            )
            self.assertEqual(
                store.one("SELECT count(*) n FROM owner_keys WHERE plan_id=?", (child["id"],))["n"],
                0,
            )
            evidence.check_database(store.db)
        self.assertEqual(self.build(child)["state"], "COMPLETE")
