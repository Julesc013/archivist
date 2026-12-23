"""Frozen assignments must expand exactly and survive a verified upgrade."""

from contextlib import closing
import sqlite3

from approval_helpers import reviewed_app
from legacy_inventory import legacy_issues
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
            legacy_issues(db)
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
                [(a, b, c, 1, None) for a, b, c in expected],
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

    def test_interleaved_listing_keeps_exact_siblings_and_page_order(self):
        from archivist import membership

        files = [(d, f"file-{i:03}") for i in reversed(range(60)) for d in ("a", "b")]
        snap = self.import_rows(
            [[f"D:\\{d}\\{name}", "1", "133000000000000000", "32"] for d, name in files]
        )
        plan = self.plan(snap["snapshot_id"])
        with Store(self.workspace) as store:
            for package in store.rows("SELECT id,anchor FROM packages WHERE kind='data'"):
                pid = package["id"]
                group = package["anchor"]
                expected = [
                    r[0]
                    for r in store.db.execute(
                        "SELECT n.id FROM nodes n JOIN nodes p ON p.id=n.parent WHERE p.name=? ORDER BY n.id",
                        (group,),
                    )
                ]
                self.assertEqual(len(expected), 60)
                with membership.ordered(store, plan["id"], pid) as rows:
                    self.assertEqual([row["id"] for row in rows], expected)
                for node in expected:
                    self.assertEqual(membership.member(store, plan["id"], node)["package_id"], pid)
                self.assertEqual(
                    [r["id"] for r in membership.page(store, plan["id"], pid, 7, 43)],
                    expected[43:50],
                )

    def test_dense_edit_split_alternation_cancel_and_undo(self):
        from unittest.mock import patch
        from archivist import membership, planning, recovery
        from archivist.progress import Progress

        for i in range(64):
            self.file(f"bulk/{i}", bytes([i]))
        self.file("separate/x")
        original = self.plan()
        with Store(self.workspace) as store:

            def ids(plan, pid):
                with membership.identities(store, plan["id"], pid) as rows:
                    return [r[0] for r in rows]

            a, b = [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM packages WHERE kind='data' ORDER BY file_count DESC"
                )
            ]
            source = ids(original, a)
            target = ids(original, b)
            self.assertEqual(len(source), 64)
            self.assertEqual(store.one("SELECT max(span) n FROM members")["n"], 64)
            move = {"node_ids": source[7:12], "target": b}
            abort = Progress()

            def stop(*args):
                membership_move(*args)
                abort.cancelled.set()
                abort.check()

            membership_move = membership.move
            with patch.object(membership, "move", side_effect=stop), self.assertRaisesRegex(
                Problem, "cancelled"
            ):
                planning.revise_plan(store, original["id"], abort, move=move)
            self.assertEqual(store.one("SELECT count(*) n FROM plans")["n"], 1)
            child = planning.revise_plan(store, original["id"], Progress(), move=move)
            self.assertEqual(ids(child, a), source[:7] + source[12:])
            self.assertEqual(ids(child, b), sorted(target + source[7:12]))
            self.assertEqual(
                store.one("SELECT count(*) n FROM owned_ranges WHERE plan_id=?", (child["id"],))[
                    "n"
                ],
                4,
            )
            other = planning.revise_plan(
                store, original["id"], Progress(), move={"node_ids": source[::-2], "target": b}
            )
            self.assertEqual(ids(other, a), source[::2])
            self.assertEqual(ids(other, b), sorted(target + source[1::2]))
            self.assertEqual(ids(original, a), source)
            restored = planning.revise_plan(
                store, other["id"], Progress(), move={"node_ids": source[1::2], "target": a}
            )
            self.assertEqual(ids(restored, a), source)
            self.assertEqual(ids(restored, b), target)
            self.assertEqual(
                store.rows(
                    "SELECT span FROM plan_ranges WHERE plan_id=? AND package_id=?",
                    (restored["id"], a),
                ),
                [{"span": 64}],
            )
            self.assertEqual(ids(other, a), source[::2])
            undo = planning.revert_plan(store, other["id"], original["id"], Progress())
            self.assertEqual(undo["fingerprint"], original["fingerprint"])
            self.assertEqual(ids(undo, a), source)
            evidence.check_database(store.db)
        built = self.build(other)
        self.assertEqual(recovery.run(built["path"])["state"], "CONTENTS_VERIFIED")

    def test_reader_pages_and_revision_diff_cross_run_boundary(self):
        from archivist import catalogue, membership, planning
        from archivist.progress import Progress

        length = owner_schema.MAX_SPAN
        snapshot = self.import_rows(
            [[f"D:\\f{i:06}", "1", "133000000000000000", "32"] for i in range(length + 5)]
        )
        plan = self.plan(snapshot["snapshot_id"], target=100000000, maximum=150000000)
        with Store(self.workspace) as store:
            spans = store.rows("SELECT * FROM owned_ranges WHERE span>1 ORDER BY node_id")
            self.assertEqual([r["span"] for r in spans], [length, 5])
            pid = spans[0]["package_id"]
            first = spans[0]["node_id"]
            page = membership.page(store, plan["id"], pid, 5, length - 2)
            border = first + length
            self.assertEqual([r["id"] for r in page], list(range(border - 2, border + 3)))
            for offset in (0, 1, length // 2, length - 1, length, length + 3, length + 5):
                with self.subTest(offset=offset):
                    self.assertEqual(
                        [r["id"] for r in membership.page(store, plan["id"], pid, 5, offset)],
                        list(range(first + offset, min(first + offset + 5, border + 5))),
                    )
            child = planning.revise_plan(
                store, plan["id"], Progress(), move={"node_ids": [border - 1, border]}
            )
            late = membership.page(store, child["id"], pid, 5, length - 2)
            self.assertEqual(
                [row["id"] for row in late],
                [border - 2, border + 1, border + 2, border + 3, border + 4],
            )
            diff = catalogue.diff_plans(store, plan["id"], child["id"], exact_total=True)
            self.assertEqual([row["id"] for row in diff["rows"]], [border - 1, border])
            self.assertEqual(diff["total"], 2)
