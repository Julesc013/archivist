"""Bound reconciliation storage independently of node count and directory width."""

import sqlite3
from unittest import mock

from archivist import inventory, recovery
from archivist.store import Store
from archivist.progress import Progress
from archivist.util import Problem, collision_key
from test_core import Fixture


class StreamingInventoryTests(Fixture):
    def test_observation_walk_is_scoped_ordered_and_has_no_sort(self):
        self.file("one/leaf")
        self.scan()
        self.file("other/second")
        sid = self.scan()["snapshot_id"]
        self.scan()
        with Store(self.workspace) as store:
            control = list(
                store.db.execute(
                    "SELECT * FROM observed_nodes WHERE snapshot_id=? ORDER BY id", (sid,)
                )
            )
            statements = []
            store.db.set_trace_callback(statements.append)
            self.assertEqual(list(store.ordered_nodes(sid)), control)
            self.assertEqual(list(store.ordered_nodes(sid, descending=True)), control[::-1])
            self.assertEqual(list(store.ordered_nodes("does-not-exist")), [])
            store.db.set_trace_callback(None)
            walks = [stmt for stmt in statements if "FROM nodes" in stmt]
            self.assertGreaterEqual(len(walks), 4)
            for stmt in walks:
                plan = " ".join(r[3] for r in store.db.execute("EXPLAIN QUERY PLAN " + stmt))
                self.assertNotIn("TEMP B-TREE", plan)
                self.assertNotIn("SCAN nodes", plan)

    def test_portability_sort_matches_reference_across_spills(self):
        with Store(self.workspace) as store:
            progress = Progress()
            builder = inventory.InventoryBuilder(
                store, str(self.source), "wide", "fixture", {}, progress
            )
            for branch in ("first", "second", "third"):
                for leaf in ("z", "Z", "Å", "A\u030a", "ß", "ss", "SS", "other"):
                    builder.add(branch + "/" + leaf, "file")
            store.db.create_function("fold_test", 1, collision_key)
            expected = [
                tuple(row)
                for row in store.db.execute(
                    "SELECT id,parent,name,fold_test(name) FROM observed_nodes WHERE snapshot_id=? ORDER BY parent,fold_test(name),name",
                    (builder.id,),
                )
            ]
            for limit in (1, 3, 8, 20):
                with mock.patch.object(inventory, "FOLD_BATCH", limit):
                    self.assertEqual(list(builder.portable_names()), expected)
                self.assertEqual(list(self.workspace.glob("archivist-portability-*")), [])
            with mock.patch.object(inventory, "FOLD_BATCH", 3):
                summary = builder.finish()
            self.assertEqual(summary["counts"]["errors"], 12)

    def test_spill_failure_aborts_observation_and_leaves_no_scratch(self):
        for i in range(12):
            self.file(f"a/{i}")
        with mock.patch.object(inventory, "FOLD_BATCH", 2), mock.patch.object(
            recovery, "temporary_database", side_effect=sqlite3.OperationalError("no scratch space")
        ):
            with self.assertRaises((Problem, sqlite3.OperationalError)) as err:
                self.scan()
        self.assertIn("no scratch space", str(err.exception))
        with Store(self.workspace) as store:
            self.assertEqual(store.one("SELECT state FROM snapshots")["state"], "FAILED")
        self.assertEqual(list(self.workspace.glob("archivist-portability-*")), [])

    def test_sibling_paths_do_not_reread_the_same_leaf_row(self):
        for index in range(36):
            self.file("group/subgroup/file-%d" % index)
        sid = self.scan()["snapshot_id"]
        with Store(self.workspace) as store:
            rows = list(store.ordered_nodes(sid))
            expected = [store.path(row["id"]) for row in rows]
            store._paths.clear()
            statements = []
            store.db.set_trace_callback(statements.append)
            actual = [store.observed_path(row) for row in rows]
            store.db.set_trace_callback(None)
            self.assertEqual(actual, expected)
            self.assertEqual(statements, [])
            self.assertEqual(len(store._paths), 3)
            # On a cold miss reopen the ancestors only. Never retain filenames.
            store._paths.clear()
            self.assertEqual(store.observed_path(rows[-1]), expected[-1])
            self.assertNotIn(rows[-1]["id"], store._paths)

    def test_directory_digest_streams_names_across_kinds_without_a_sort(self):
        with Store(self.workspace) as store:
            b = inventory.InventoryBuilder(
                store, str(self.source), "names", "fixture", {}, Progress()
            )
            b.add("z", "directory")
            b.add("middle", "file", size=12)
            b.add("a", "file", size=5)
            b.add("nested/child", "file", size=9)
            statements = []
            store.db.set_trace_callback(statements.append)
            b.finish()
            store.db.set_trace_callback(None)
            queries = [stmt for stmt in statements if "SELECT name,digest FROM nodes" in stmt]
            self.assertEqual(len(queries), 3)
            names = []
            for stmt in queries:
                plan = " ".join(r[3] for r in store.db.execute("EXPLAIN QUERY PLAN " + stmt))
                self.assertNotIn("TEMP B-TREE", plan)
                names.append([r[0] for r in store.db.execute(stmt)])
            self.assertIn(["a", "middle", "nested", "z"], names)
