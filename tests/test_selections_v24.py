"""Compact selection receipts freeze exact source-namespaced metadata closure."""

import json
import subprocess
import sys
import tracemalloc
from unittest import mock

from test_core import Fixture, ROOT
from archivist import selections
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class SelectionReceiptTests(Fixture):
    def two_sources(self):
        self.file("alpha%_/one", b"source one")
        self.file("other/two", b"source one, second package")
        first = self.scan()
        other = self.base / "second-source"
        other.mkdir()
        (other / "three").write_bytes(b"source two")
        second = self.app.call("scan", {"root": str(other), "backend": "filesystem"})
        plan = self.app.call(
            "plan",
            {
                "snapshots": [first["snapshot_id"], second["snapshot_id"]],
                "policy": {"minimum": 0, "target": 2000000, "maximum": 4000000, "codec": "none"},
            },
        )
        return plan, first, second

    def test_selection_is_deterministic_and_includes_only_owners_metadata(self):
        plan, first, _ = self.two_sources()
        args = {
            "plan_id": plan["id"],
            "criteria": {"snapshot_ids": [first["snapshot_id"]], "kind": "data"},
        }
        receipt = self.app.call("package_selection", args)
        self.assertEqual(receipt, self.app.call("package_selection", args))
        self.assertEqual(receipt["format"], selections.FORMAT)
        self.assertEqual(receipt["source_count"], 1)
        self.assertEqual(receipt["namespace_count"], 1)
        with Store(self.workspace) as store:
            checked, ids = selections.resolve(store, receipt, Progress())
            rows = store.rows(
                "SELECT * FROM packages WHERE plan_id=? AND snapshot_id=?",
                (plan["id"], first["snapshot_id"]),
            )
        self.assertEqual(checked, receipt)
        self.assertEqual(set(ids), {row["id"] for row in rows})
        self.assertEqual(receipt["matched_count"], sum(row["kind"] == "data" for row in rows))
        self.assertEqual(
            receipt["metadata_count"], sum(row["kind"] == "directories" for row in rows)
        )
        self.assertEqual(receipt["package_count"], len(rows))

    def test_empty_unknown_and_unbounded_criteria_never_broaden_to_all(self):
        plan, _, _ = self.two_sources()
        for criteria, code in (
            ({"snapshot_ids": []}, "SELECTION_CRITERIA"),
            ({"package_ids": []}, "SELECTION_CRITERIA"),
            ({"query": "absent literal query"}, "SELECTION_EMPTY"),
            ({"snapshot_ids": ["not-in-this-plan"]}, "SELECTION_CRITERIA"),
            ({"package_ids": ["not-in-this-plan"]}, "SELECTION_CRITERIA"),
            ({"query": "x" * 4097}, "SELECTION_CRITERIA"),
            ({"snapshot_ids": ["x"] * 257}, "SELECTION_CRITERIA"),
            ({"surprise": True}, "SELECTION_CRITERIA"),
        ):
            with self.subTest(criteria=criteria):
                self.assert_problem(
                    code, "package_selection", {"plan_id": plan["id"], "criteria": criteria}
                )
        whole = self.app.call("package_selection", {"plan_id": plan["id"], "criteria": {}})
        self.assertEqual(whole["source_count"], 2)
        self.assertEqual(whole["matched_count"], whole["package_count"])

    def test_query_is_literal_and_cli_receipt_equals_shared_boundary(self):
        plan, _, _ = self.two_sources()
        receipt = self.app.call(
            "package_selection", {"plan_id": plan["id"], "criteria": {"query": "%_"}}
        )
        self.assertEqual(receipt["matched_count"], 1)
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "--quiet",
                "package-selection",
                plan["id"],
                "--query",
                "%_",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), receipt)

    def test_membership_recipe_namespace_and_plan_changes_invalidate_receipt(self):
        plan, _, _ = self.two_sources()
        receipt = self.app.call("package_selection", {"plan_id": plan["id"]})
        changes = (
            ("UPDATE packages SET level=level+1 WHERE plan_id=?", (plan["id"],)),
            (
                "UPDATE plan_sources SET namespace=namespace||'-changed' WHERE plan_id=?",
                (plan["id"],),
            ),
            ("UPDATE plans SET fingerprint=? WHERE id=?", ("f" * 64, plan["id"])),
        )
        with Store(self.workspace) as store:
            for sql, args in changes:
                with self.subTest(sql=sql):
                    store.db.execute("SAVEPOINT changed")
                    store.db.execute(sql, args)
                    with self.assertRaises(Problem) as changed:
                        selections.resolve(store, receipt, Progress())
                    self.assertEqual(changed.exception.code, "SELECTION_CHANGED")
                    store.db.execute("ROLLBACK TO changed")
                    store.db.execute("RELEASE changed")
            altered = {**receipt, "package_count": receipt["package_count"] + 1}
            with self.assertRaises(Problem) as changed:
                selections.resolve(store, altered, Progress())
            self.assertEqual(changed.exception.code, "SELECTION_CHANGED")

    def test_large_synthetic_membership_receipt_stays_compact_with_bounded_python_memory(self):
        self.file("data", b"seed")
        plan = self.plan()
        with Store(self.workspace) as store:
            row = store.one("SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],))
            columns = tuple(row)
            template = list(row.values())
            index = columns.index("id")

            def rows():
                for number in range(12000):
                    value = template.copy()
                    value[index] = "synthetic-%06d" % number
                    yield value

            store.db.executemany(
                "INSERT INTO packages VALUES(" + ",".join("?" for _ in columns) + ")", rows()
            )
            store.commit()
            expected = store.db.execute(
                "SELECT COUNT(*) FROM packages WHERE plan_id=?", (plan["id"],)
            ).fetchone()[0]
            tracemalloc.start()
            try:
                # The selection service must stream its package rows; this
                # fixture measures metadata selection, not a valid payload build.
                with mock.patch.object(
                    store, "rows", side_effect=AssertionError("unbounded rows helper")
                ):
                    receipt = selections.create(store, plan["id"], {}, Progress())
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        self.assertEqual(receipt["package_count"], expected)
        self.assertGreater(receipt["package_count"], 10000)
        self.assertLess(len(json.dumps(receipt)), 1024)
        self.assertLess(peak, 4 * 1024 * 1024)

    def test_selection_can_be_cancelled_without_persisting_partial_authority(self):
        self.file("data", b"contents")
        plan = self.plan()
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as stopped:
            self.app.call("package_selection", {"plan_id": plan["id"]}, progress)
        self.assertEqual(stopped.exception.code, "CANCELLED")
        receipt = self.app.call("package_selection", {"plan_id": plan["id"]})
        self.assertGreater(receipt["package_count"], 0)
