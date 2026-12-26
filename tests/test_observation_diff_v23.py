"""Recorded-only observation differences with bounded output and cancellation."""

import os
from unittest import mock

from test_core import Fixture
from archivist import inventory, observation_diff
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class ObservationDiffTests(Fixture):
    def compare(self, before, after, **page):
        return self.app.call(
            "scan_diff",
            {
                "target_snapshot_id": before["snapshot_id"],
                "snapshot_id": after["snapshot_id"],
                **page,
            },
        )

    def test_invalid_or_one_sided_hash_does_not_establish_identity(self):
        for left, right in ((None, "a" * 64), ("?", "?"), ("", "")):
            self.assertEqual(
                observation_diff._content(
                    dict(kind="file", size=1, sha256=left),
                    dict(kind="file", size=1, sha256=right),
                ),
                "contents_not_compared",
            )

    def test_unchanged_unhashed_observations_do_not_claim_content_identity(self):
        self.file("entry", b"same recorded metadata")
        before = self.scan()
        after = self.scan(source_id=before["source_id"])
        result = self.compare(before, after)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["counts"]["unchanged_metadata"], 2)
        self.assertEqual(result["counts"]["contents_not_compared"], 1)
        self.assertEqual(result["counts"]["recorded_hash_equal"], 0)
        self.assertFalse(result["source_payloads_read"])
        self.assertFalse(result["requires_reconciliation"])
        self.assertEqual(result["coverage"]["after"]["state"], "ENUMERATED")

    def test_same_size_mutation_uses_recorded_hash_evidence(self):
        path = self.file("entry", b"before")
        before = self.scan(hash_files=True)
        stamp = path.stat().st_mtime_ns
        path.write_bytes(b"after!")
        os.utime(path, ns=(stamp, stamp))
        after = self.scan(source_id=before["source_id"], hash_files=True)
        self.source.rename(self.base / "offline-source")
        result = self.compare(before, after)
        row = next(item for item in result["rows"] if item["path"] == "entry")
        self.assertEqual(row["change"], "changed")
        self.assertEqual(row["content_evidence"], "recorded_hash_differs")
        self.assertIn("sha256", row["fields"])
        self.assertEqual(result["counts"]["recorded_hash_differs"], 1)
        self.assertFalse(result["source_payloads_read"])

    def test_tree_merge_handles_names_that_sort_differently_as_flat_strings(self):
        for name in ("A/child", "A-/file", "A0", "é/readme", "removed", "swap"):
            self.file(name, name.encode())
        before = self.scan(hash_files=True)
        (self.source / "removed").unlink()
        (self.source / "swap").unlink()
        self.file("swap/child", b"replacement is a directory")
        self.file(" added.txt", b"new")
        self.file("A-/file", b"changed")
        after = self.scan(source_id=before["source_id"], hash_files=True)
        result = self.compare(before, after)
        rows = {row["path"]: row for row in result["rows"]}
        self.assertEqual(rows["removed"]["change"], "removed")
        self.assertEqual(rows[" added.txt"]["change"], "added")
        self.assertEqual(rows["swap"]["change"], "changed")
        self.assertIn("kind", rows["swap"]["fields"])
        self.assertEqual(rows["swap/child"]["change"], "added")
        self.assertEqual(rows["A-/file"]["change"], "changed")
        self.assertNotIn("A0", rows)
        self.assertNotIn("é/readme", rows)

    def test_change_page_is_bounded_and_offsets_follow_the_same_order(self):
        self.file("kept", b"old")
        before = self.scan()
        for index in range(250):
            self.file("items/{:04d}".format(index), b"new")
        after = self.scan(source_id=before["source_id"])
        full = self.compare(before, after, limit=1000)
        page = self.compare(before, after, limit=3, offset=7)
        self.assertEqual(len(page["rows"]), 3)
        self.assertEqual(page["rows"], full["rows"][7:10])
        self.assertEqual(page["counts"], full["counts"])
        self.assertEqual(page["total"], full["total"])
        self.assertGreater(page["total"], 250)

    def test_unrelated_sources_and_incomplete_observations_are_not_compared(self):
        self.file("entry")
        before, unrelated = self.scan(), self.scan()
        self.assert_problem(
            "SCAN_DIFF_SOURCE",
            "scan_diff",
            {"snapshot_id": unrelated["snapshot_id"], "target_snapshot_id": before["snapshot_id"]},
        )
        after = self.scan(source_id=before["source_id"])
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE snapshots SET state='RUNNING' WHERE id=?", (after["snapshot_id"],)
            )
            store.commit()
        self.assert_problem(
            "SCAN_DIFF_STATE",
            "scan_diff",
            {"snapshot_id": after["snapshot_id"], "target_snapshot_id": before["snapshot_id"]},
        )

    def test_cancelled_comparison_leaves_observation_and_plan_fingerprints_unchanged(self):
        self.file("entry")
        before = self.scan()
        plan = self.plan(before["snapshot_id"])
        after = self.scan(source_id=before["source_id"])
        observations = self.app.call("scans")
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as caught:
            self.app.call(
                "scan_diff",
                {"snapshot_id": after["snapshot_id"], "target_snapshot_id": before["snapshot_id"]},
                progress,
            )
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(self.app.call("scans"), observations)
        self.assertEqual(self.app.call("plans")[0]["fingerprint"], plan["fingerprint"])

    def test_missing_sequence_and_switched_snapshot_block_a_partial_projection(self):
        # Model a future provider at today's inventory boundary. No change
        # journal is activated and the original revision remains immutable.
        self.file("kept", b"A")
        self.file("unseen", b"B")
        before = self.scan()
        original = self.plan(before["snapshot_id"])
        with Store(self.workspace) as store:
            projected = inventory.InventoryBuilder(
                store,
                self.source,
                "fixture",
                "delta-fixture",
                {"base": before["snapshot_id"], "sequence": 10, "snapshot": "one"},
                Progress(),
                before["source_id"],
            )
            projected.add("", "directory")
            projected.add("kept", "file", size=1, mtime_ns=0)
            expected = 11
            for sequence, identity, name in (
                (11, "one", "added"),
                (13, "one", "gap"),
                (14, "two", "switched"),
            ):
                if identity != "one":
                    projected.issue(name, "SNAPSHOT_CHANGED", "Expected snapshot one", "error")
                elif sequence != expected:
                    projected.issue(name, "SEQUENCE_GAP", "Missing entry 12", "error")
                else:
                    projected.add(name, "file", size=2, mtime_ns=0)
                    expected += 1
            partial = projected.finish()
        self.assertEqual(partial["state"], "REVIEW")
        self.assertEqual(self.plan(partial["snapshot_id"])["state"], "BLOCKED")
        result = self.compare(before, partial)
        self.assertTrue(result["requires_reconciliation"])
        self.assertEqual(result["coverage"]["after"]["state"], "INCOMPLETE")
        self.assertEqual(result["coverage"]["after"]["errors"], 2)
        self.assertIn("reconcile", result["basis"])
        self.assertEqual(result["counts"]["removed"], 1)
        reverse = self.compare(partial, before, offset=100)
        self.assertEqual(reverse["rows"], [])
        self.assertEqual(reverse["coverage"]["before"], result["coverage"]["after"])
        current = self.scan(source_id=before["source_id"])
        self.assertFalse(self.compare(before, current)["requires_reconciliation"])
        plans = {row["id"]: row for row in self.app.call("plans")}
        self.assertEqual(plans[original["id"]]["fingerprint"], original["fingerprint"])
        self.assertEqual(self.compare(before, partial), result)

    def test_error_free_index_metadata_is_still_unproven(self):
        for backend in ("efu", "everything", "new-index"):
            coverage = observation_diff._coverage(
                dict(state="COMPLETE", backend=backend, counts="{}")
            )
            self.assertEqual(coverage["state"], "UNPROVEN")

    def test_deep_merge_resumes_each_sibling_and_preserves_binary_order(self):
        # Build stored observations directly so the host path API isn't the limit.
        self.file("z")
        before = self.scan()
        after = self.scan(source_id=before["source_id"])
        depth = 2049
        with Store(self.workspace) as store:
            for scan, size in ((before, 1), (after, 2)):
                key, parent = store.db.execute(
                    "SELECT snapshot_key,id FROM nodes WHERE parent IS NULL AND snapshot_key="
                    "(SELECT id FROM observation_keys WHERE snapshot_id=?)",
                    (scan["snapshot_id"],),
                ).fetchone()
                for level in range(depth):
                    parent = store.db.execute(
                        "INSERT INTO nodes(snapshot_key,parent,name,kind,eligible) VALUES(?,?,'a','directory',1)",
                        (key, parent),
                    ).lastrowid
                    if level in (0, depth - 1):
                        store.db.execute(
                            "INSERT INTO nodes(snapshot_key,parent,name,kind,eligible,size) VALUES(?,?,'é','file',1,?)",
                            (key, parent, size),
                        )
                store.db.execute(
                    "UPDATE nodes SET size=? WHERE snapshot_key=? AND name='z'", (size, key)
                )
            store.commit()
        result = self.compare(before, after)
        changed = [row["path"] for row in result["rows"] if row["path"]]
        self.assertEqual(changed, ["a/" * depth + "é", "a/é", "z"])
        self.assertEqual(result["counts"]["recorded_size_differs"], 3)
        self.assertEqual(self.compare(after, after)["total"], 0)

    def test_unreachable_cycle_refuses_even_when_page_is_full(self):
        self.file("A/B/file")
        before = self.scan()
        self.file("added")
        after = self.scan(source_id=before["source_id"])
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE nodes SET parent=id WHERE name='B' AND snapshot_key="
                "(SELECT id FROM observation_keys WHERE snapshot_id=?)",
                (after["snapshot_id"],),
            )
            store.commit()
        self.assert_problem(
            "SCAN_DIFF_TREE",
            "scan_diff",
            {
                "target_snapshot_id": before["snapshot_id"],
                "snapshot_id": after["snapshot_id"],
                "limit": 1,
            },
        )

    def test_relative_byte_boundary_includes_separator_and_unicode(self):
        self.file("A/B/é")
        scan = self.scan()
        with mock.patch.object(observation_diff, "MAX_PATH_BYTES", 6):
            self.assertEqual(self.compare(scan, scan)["total"], 0)
        with mock.patch.object(observation_diff, "MAX_PATH_BYTES", 5):
            self.assert_problem(
                "SCAN_DIFF_TREE",
                "scan_diff",
                {"snapshot_id": scan["snapshot_id"], "target_snapshot_id": scan["snapshot_id"]},
            )
        self.assertEqual(self.compare(scan, scan)["total"], 0)
