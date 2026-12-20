"""A cache can change space and CPU, never recovery or membership semantics."""

import hashlib
from unittest import mock

from test_core import Fixture
from archivist import inventory, planning
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical


class IndexTests(Fixture):
    def test_cached_and_derived_fingerprints_share_one_offline_contract(self):
        self.file("leaf.txt", b"one")
        self.file("nested/zero", b"")
        (self.source / "empty").mkdir()
        with Store(self.workspace) as store:
            snapshots = [
                inventory.scan_filesystem(
                    store, self.source, "fixture", Progress(), cache_fingerprints=flag
                )
                for flag in (False, True)
            ]
            self.assertEqual(snapshots[0]["fingerprint"], snapshots[1]["fingerprint"])
            for flag, result in zip((False, True), snapshots):
                for row in store.ordered_nodes(result["snapshot_id"]):
                    if row["kind"] == "directory":
                        self.assertEqual(len(row["digest"]), 32)
                    else:
                        self.assertEqual(row["digest"] is not None, flag)
                        expected = hashlib.sha256(
                            canonical(
                                {
                                    k: row[k]
                                    for k in (
                                        "name",
                                        "kind",
                                        "size",
                                        "mtime_ns",
                                        "ctime_ns",
                                        "mode",
                                        "attributes",
                                        "eligible",
                                        "sha256",
                                        "inferred",
                                    )
                                }
                            )
                        ).digest()
                        self.assertEqual(inventory.node_digest(row), expected)
        self.source.rename(self.base / "offline")
        plan = self.plan(snapshots[0]["snapshot_id"])
        with Store(self.workspace) as store:
            with mock.patch.object(
                inventory, "regular_source", side_effect=AssertionError("source read")
            ):
                before = planning.finalize(
                    store, plan["id"], planning.Policy(minimum=0), Progress(), persist=False
                )
                for row in store.ordered_nodes(snapshots[0]["snapshot_id"]):
                    if row["kind"] == "file":
                        store.db.execute(
                            "UPDATE nodes SET digest=? WHERE id=?",
                            (inventory.node_digest(row), row["id"]),
                        )
                after = planning.finalize(
                    store, plan["id"], planning.Policy(minimum=0), Progress(), persist=False
                )
            self.assertEqual(before, after)
            store.db.rollback()

    def test_missing_directory_digest_or_bad_cache_is_never_a_leaf(self):
        for row in ({"kind": "directory", "digest": None}, {"kind": "file", "digest": b"short"}):
            with self.assertRaises(Problem) as error:
                inventory.node_digest(row)
            self.assertEqual(error.exception.code, "NODE_DIGEST")

    def test_excluded_ancestor_resets_early_totals_including_empty_files(self):
        with Store(self.workspace) as store:
            b = inventory.InventoryBuilder(
                store,
                str(self.source),
                "test",
                "fixture",
                {"cache_fingerprints": False},
                Progress(),
            )
            b.add("parent/file.txt", "file", 100)
            b.add("parent/empty", "file", 0)
            b.add("parent", "directory", eligible=False)
            b.finish()
            for row in store.ordered_nodes(b.id):
                self.assertFalse(
                    any(
                        row[key]
                        for key in ("total_bytes", "total_cost", "total_files", "text_bytes")
                    )
                )
