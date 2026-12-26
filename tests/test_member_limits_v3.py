"""Scale the independent reader ceiling down without changing archive byte ceilings."""

import gzip
import json
from pathlib import Path
from unittest import mock
from approval_helpers import reviewed_restore

from archivist import handoff, preservation, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical
from test_core import Fixture


class ReaderLimitTests(Fixture):
    def packages(self, plan, kind="data"):
        with Store(self.workspace) as store:
            return store.rows(
                "SELECT * FROM packages WHERE plan_id=? AND kind=? ORDER BY id", (plan["id"], kind)
            )

    def test_count_only_split_balances_the_tail_and_round_trips(self):
        for i in range(5):
            self.file("entry%d" % i, b"")
        with mock.patch.object(recovery, "MAX_MEMBERS", 4):
            plan = self.plan()
            self.assertEqual([p["file_count"] for p in self.packages(plan)], [3, 2])
            self.assertTrue(plan["counts"]["exact_once"])
            build = self.build(plan)
            self.assertEqual(build["state"], "COMPLETE")
            self.source.rename(self.base / "offline")
            out = self.base / "recovered"
            reviewed_restore(Path(build["path"]), out)
            self.assertEqual(
                sorted(p.name for p in out.rglob("*") if p.is_file()),
                ["entry%d" % i for i in range(5)],
            )

    def test_metadata_and_nested_whole_subtrees_obey_the_same_limit(self):
        for i in range(7):
            self.file("parent/child-%d/file" % i)
        with mock.patch.object(recovery, "MAX_MEMBERS", 3):
            plan = self.plan(minimum=50000)
            self.assertEqual(plan["state"], "READY")
            self.assertEqual(sorted(p["file_count"] for p in self.packages(plan)), [1, 3, 3])
            self.assertEqual(
                [p["dir_count"] for p in self.packages(plan, "directories")], [3, 3, 3]
            )
            self.assertEqual(self.plan(self.scan()["snapshot_id"])["counts"]["files"], 7)

    def test_split_by_size_and_member_count_with_auto_codecs(self):
        for i in range(8):
            self.file("f%d.txt" % i, b"x" * 100)
        with mock.patch.object(recovery, "MAX_MEMBERS", 2):
            rows = self.packages(
                self.plan(maximum=29000, target=22000, codec="auto", text_minimum=1)
            )
            self.assertEqual([p["file_count"] for p in rows], [2, 2, 2, 2])
            self.assertTrue(all(p["codec"] == "zstd" for p in rows))

    def test_oversized_merge_and_move_refuse_without_changing_the_parent(self):
        for name in ("one/a", "one/b", "two/a", "two/b"):
            self.file(name)
        with mock.patch.object(recovery, "MAX_MEMBERS", 2):
            plan = self.plan()
            rows = self.packages(plan)
            ids = [p["id"] for p in rows]
            node = self.app.call("members", {"plan_id": plan["id"], "package_id": ids[0]})["rows"][
                0
            ]["id"]
            for change in ({"merge": ids}, {"move": {"node_ids": [node], "target": ids[1]}}):
                self.assert_approved_problem(
                    "PACKAGE_MEMBER_LIMIT", "revise", {"plan_id": plan["id"], **change}
                )
            self.assertEqual(rows, self.packages(plan))
            with Store(self.workspace) as store:
                self.assertEqual(store.db.execute("SELECT count(*) FROM plans").fetchone()[0], 1)

    def test_saved_oversized_group_fails_preflight_even_with_old_ready_status(self):
        for i in range(3):
            self.file(str(i))
        plan = self.plan()
        with mock.patch.object(recovery, "MAX_MEMBERS", 2):
            self.assert_problem(
                "PACKAGE_MEMBER_LIMIT",
                "preflight_build",
                {"plan_id": plan["id"], "output": str(self.base / "out")},
            )
        self.assertFalse((self.base / "out").exists())

    def test_handoff_bound_counts_header_packages_members_and_issues(self):
        self.file("item")
        plan = self.plan()
        # Header, two packages, root directory and member. The end row is separate.
        with Store(self.workspace) as store:
            with mock.patch.object(handoff, "MAX_RECORDS", 5):
                handoff.review_export(store, plan["id"], Progress())
            with mock.patch.object(handoff, "MAX_RECORDS", 4), self.assertRaises(Problem) as caught:
                handoff.review_export(store, plan["id"], Progress())
            self.assertEqual(caught.exception.code, "HANDOFF_FORMAT")

    def test_long_utf8_manifest_preserves_both_names_and_exact_line_limit(self):
        path = "/".join(["é" * 100] * 150 + ["δ.txt"])
        node = dict(kind="file", size=10, mtime_ns=7)
        record = preservation.member_record("set/" + path, path, node, 0o755, 7)
        record["sha256"] = "1" * 64
        self.assertGreater(len(canonical(record)), recovery.MAX_LINE)
        line = preservation.member_line(record)
        self.assertEqual(json.loads(line), record)
        self.assertLess(len(line), recovery.MAX_LINE)
        pending = self.base / "test.jsonl.gz"
        with gzip.open(pending, "wb") as out:
            out.write(line)
        with mock.patch.object(recovery, "MAX_LINE", len(line)):
            self.assertEqual(preservation.member_line(record), line)
            self.assertEqual(list(recovery.manifest_rows(pending)), [record])
        with mock.patch.object(recovery, "MAX_LINE", len(line) - 1):
            with self.assertRaises(Problem) as too_long:
                preservation.member_line(record)
            self.assertEqual(too_long.exception.code, "MANIFEST_LIMIT")
            with self.assertRaises(recovery.RecoveryError):
                list(recovery.manifest_rows(pending))

    def test_plan_prices_both_path_fields_before_a_disconnected_build(self):
        self.file("界" * 45 + ".txt")
        snapshot = self.scan()["snapshot_id"]
        self.source.rename(self.base / "disconnected")
        with mock.patch.object(recovery, "MAX_LINE", 600):
            self.assertTrue(self.plan(snapshot)["counts"]["exact_once"])
        with mock.patch.object(recovery, "MAX_LINE", 300):
            with self.assertRaises(Problem) as too_large:
                self.plan(snapshot)
            self.assertEqual(too_large.exception.code, "MANIFEST_LIMIT")
            self.assertGreater(too_large.exception.detail["encoded_bytes"], 300)

    def test_namespaced_length_uses_utf8_bytes_and_the_reader_boundary(self):
        name = "資料.txt"
        self.file(name)
        scan = self.scan()
        # Observe the actual namespaced entry spelling, including any volume
        # normalization on the current host, rather than assuming a key length.
        control = self.plan(scan["snapshot_id"])
        with Store(self.workspace) as store:
            namespace = store.one(
                "SELECT namespace FROM plan_sources WHERE plan_id=?", (control["id"],)
            )["namespace"]
            stored = store.one(
                "SELECT name FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
                (scan["snapshot_id"],),
            )["name"]
        size = len((namespace + "/" + stored).encode("utf-8"))
        with mock.patch.object(recovery, "MAX_MEMBER_PATH_BYTES", size):
            self.assertEqual(self.plan(scan["snapshot_id"])["state"], "READY")
            self.assertEqual(recovery.parts(namespace + "/" + stored), [namespace, stored])
        with mock.patch.object(recovery, "MAX_MEMBER_PATH_BYTES", size - 1):
            with self.assertRaises(Problem) as caught:
                self.plan(scan["snapshot_id"])
            self.assertEqual(caught.exception.code, "MEMBER_PATH_LIMIT")
            self.assertEqual(caught.exception.detail["encoded_bytes"], size)
            with self.assertRaises(recovery.RecoveryError):
                recovery.parts(namespace + "/" + stored)
