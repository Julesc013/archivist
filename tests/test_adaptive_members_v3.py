"""Adaptive ownership must be indistinguishable from an expanded assignment."""

import sqlite3
from contextlib import closing
from unittest.mock import patch

from approval_helpers import reviewed_app
from legacy_inventory import legacy_issues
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
            legacy_issues(db)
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


class FragmentedPlans(Fixture):
    def test_alternating_assignments_reopen_inherit_edit_export_and_build(self):
        from archivist import catalogue, planning
        from archivist.progress import Progress

        for i in range(1087):
            self.file(f"data/{i:06}.txt", bytes([i % 256]))
        self.file("other/seed", b"seed")
        parent = self.plan(self.scan(hash_files=True)["snapshot_id"])
        progress = Progress()
        with Store(self.workspace) as store:
            rows = store.db.execute("SELECT id,anchor FROM packages WHERE kind='data'").fetchall()
            groups = {anchor: pid for pid, anchor in rows}
            a, b = groups["data"], groups["other"]
            ids = [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM nodes WHERE kind='file' AND name<>'seed' ORDER BY id"
                )
            ]
            seed = store.one("SELECT id FROM nodes WHERE name='seed'")["id"]
            self.assertEqual(len(ids), 1087)
            before = store.one("SELECT count(*) AS c FROM plans")["c"]
            actual_pack = membership._pack_page
            aborted = Progress()

            def stop(*args):
                actual_pack(*args)
                aborted.cancelled.set()
                aborted.check()

            move = dict(node_ids=ids[::2], target=b)
            with patch.object(membership, "_pack_page", side_effect=stop), self.assertRaisesRegex(
                Problem, "cancelled"
            ):
                planning.revise_plan(store, parent["id"], aborted, move=move)
            self.assertEqual(store.one("SELECT count(*) AS c FROM plans")["c"], before)
            child = planning.revise_plan(store, parent["id"], progress, move=move)
            packed = store.rows("SELECT * FROM owned_ranges WHERE plan_id=?", (child["id"],))
            self.assertLessEqual(len(packed), 9)
            self.assertGreaterEqual(sum(row["mask"] is not None for row in packed), 4)
            self.assertEqual(
                store.one("SELECT count(*) AS n FROM members WHERE mask IS NOT NULL")["n"],
                sum(row["mask"] is not None for row in packed),
            )
        with Store(self.workspace) as store:
            evidence.check_database(store.db)
            revision = planning.revise_plan(
                store, child["id"], progress, codec_changes={a: {"codec": "7z-lzma2"}}
            )
            self.assertEqual(
                store.rows("SELECT * FROM owned_ranges WHERE plan_id=?", (revision["id"],)), []
            )
            damaged = store.one(
                "SELECT plan_key,node_id,mask FROM members WHERE mask IS NOT NULL LIMIT 1"
            )
            mask = damaged["mask"]
            store.db.execute("SAVEPOINT tamper")
            store.db.execute(
                "UPDATE members SET mask=? WHERE plan_key=? AND node_id=?",
                (mask[:-1] + bytes([mask[-1] ^ 1]), damaged["plan_key"], damaged["node_id"]),
            )
            from archivist import artifacts

            with self.assertRaisesRegex(Problem, "bitmap"):
                artifacts.validate_plan(store, revision["id"], progress)
            store.db.execute("ROLLBACK TO tamper")
            store.db.execute("RELEASE tamper")
            truth = {node: b if i % 2 == 0 else a for i, node in enumerate(ids)}
            truth[seed] = b
            for plan in [child, revision]:
                key = plan["id"]
                self.assertEqual(membership.file_count(store, key), len(truth))
                with membership.recorded_hashes(store, key) as hashes:
                    self.assertEqual({r[0]: r[3] for r in hashes}, truth)
                for group in [a, b]:
                    wanted = sorted(n for n, v in truth.items() if v == group)
                    with membership.identities(store, key, group) as stream:
                        self.assertEqual([r[0] for r in stream], wanted)
                    for offset, limit in [(0, 512), (1, 513), (19, 516), (31, 1000), (0, 0)]:
                        self.assertEqual(
                            [r["id"] for r in membership.page(store, key, group, limit, offset)],
                            wanted[offset : offset + limit],
                        )
                    for offset in (
                        0,
                        1,
                        192,
                        248,
                        254,
                        255,
                        256,
                        333,
                        510,
                        len(wanted) - 3,
                        len(wanted),
                    ):
                        self.assertEqual(
                            [r["id"] for r in membership.page(store, key, group, 15, offset)],
                            wanted[offset : offset + 15],
                        )
                for node in ids[::17]:
                    self.assertEqual(membership.member(store, key, node)["package_id"], truth[node])
                    self.assertEqual(membership.intersecting(store, key, [node]), [truth[node]])
            delta = catalogue.diff_plans(
                store, parent["id"], child["id"], limit=1000, exact_total=True
            )
            self.assertEqual([r["id"] for r in delta["rows"]], ids[::2])
            restored = planning.revise_plan(
                store, revision["id"], progress, move=dict(node_ids=ids[::2], target=a)
            )
            with membership.identities(store, restored["id"], a) as stream:
                self.assertEqual([r[0] for r in stream], ids)
            self.assertEqual(
                packed, store.rows("SELECT * FROM owned_ranges WHERE plan_id=?", (child["id"],))
            )
            export = self.base / "packed.ap20"
            evidence.export_workspace(store, export, progress)
        restored_ws = self.base / "reopened"
        evidence.import_workspace(export, restored_ws, progress)
        reviewed_app(restored_ws)
        with Store(restored_ws, create=False) as other:
            evidence.check_database(other.db)
            with membership.identities(other, revision["id"], a) as stream:
                self.assertEqual([r[0] for r in stream], ids[1::2])
        self.assertEqual(self.build(revision)["state"], "COMPLETE")
