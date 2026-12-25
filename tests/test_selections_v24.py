"""Compact selection receipts freeze exact source-namespaced metadata closure."""

import json
import subprocess
import sys
import tracemalloc
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_call, reviewed_restore
from archivist import selections
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class SelectionReceiptTests(Fixture):
    def test_selection_over_old_counts_and_low_sql_parameter_limit(self):
        import sqlite3
        from types import SimpleNamespace
        from contextlib import closing

        chosen = selections.criteria(
            dict(
                snapshot_ids=[f"S{i}" for i in range(300)],
                package_ids=[f"P{i}" for i in range(1200)],
            )
        )
        with closing(sqlite3.connect(":memory:")) as db:
            try:
                db.execute("SELECT 1 FROM json_each('[]')")
            except sqlite3.OperationalError:
                self.skipTest("No SQLite JSON table function")
            if hasattr(db, "setlimit"):
                db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 32)
            db.execute("CREATE TABLE plan_sources(plan_id,snapshot_id)")
            db.execute("CREATE TABLE packages(plan_id,id,snapshot_id,kind)")
            db.executemany(
                "INSERT INTO plan_sources VALUES ('plan',?)", ((x,) for x in chosen["snapshot_ids"])
            )
            db.executemany(
                "INSERT INTO packages VALUES ('plan',?,?,'data')",
                ((x, f"S{i % 300}") for i, x in enumerate(chosen["package_ids"])),
            )
            sql, args = selections._query(SimpleNamespace(db=db), "plan", chosen)
            self.assertEqual(
                db.execute(sql + "SELECT count(*) FROM chosen", args).fetchone()[0], 1200
            )
            self.assertLess(len(args), 32)
            chosen["package_ids"][-1] = "unknown"
            with self.assertRaises(Problem):
                selections._query(SimpleNamespace(db=db), "plan", chosen)

    def two_sources(self):
        self.file("alpha%_/one", b"source one")
        self.file("other/two", b"source one, second package")
        first = self.scan()
        other = self.base / "second-source"
        other.mkdir()
        (other / "three").write_bytes(b"source two")
        second = approved_call(self.app, "scan", {"root": str(other), "backend": "filesystem"})
        plan = approved_call(
            self.app,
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
                "--yes",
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


class SelectionExecutionTests(Fixture):
    two_sources = SelectionReceiptTests.two_sources

    def source_selection(self):
        plan, first, second = self.two_sources()
        receipt = self.app.call(
            "package_selection",
            {"plan_id": plan["id"], "criteria": {"snapshot_ids": [first["snapshot_id"]]}},
        )
        return plan, receipt, second

    def test_direct_build_copy_and_independent_reader_preserve_exact_scope(self):
        from pathlib import Path

        plan, receipt, _ = self.source_selection()
        (self.base / "second-source").rename(self.base / "offline-source")
        args = {
            "plan_id": plan["id"],
            "output": str(self.base / "selected-build"),
            "selection": receipt,
        }
        review = self.app.call("preflight_build", args)
        self.assertEqual(review["selection"], receipt)
        built = self.app.call("build", {**args, "approval": review["approval"]})
        self.assertEqual(built["state"], "PARTIAL_PLAN")
        self.assertEqual(len(built["verified_package_ids"]), receipt["package_count"])
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "copy-disk"), "label": "Copy"}
        )
        copy_args = {
            "bundle": built["path"],
            "destination": destination["id"],
            "selection": receipt,
        }
        copy_review = self.app.call("preflight_copy", copy_args)
        copied = self.app.call("copy", {**copy_args, "approval": copy_review["approval"]})
        self.assertEqual(copied["state"], "COPY_READBACK")
        self.assertEqual(copied["selection"], receipt)
        restored = self.base / "restored"
        result = reviewed_restore(copy_review["target"], restored)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        contents = sorted(path.read_bytes() for path in Path(restored).rglob("*") if path.is_file())
        self.assertEqual(contents, [b"source one", b"source one, second package"])

    def test_queue_stores_compact_selection_and_worker_resolves_it(self):
        from archivist.jobs import Coordinator, Journal

        plan, receipt, _ = self.source_selection()
        args = {
            "plan_id": plan["id"],
            "output": str(self.base / "queued-build"),
            "selection": receipt,
        }
        review = self.app.call("preflight_build", args)
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit("build", {**args, "approval": review["approval"]})
            # The worker publishes and independently reads several packages.
            # Allow the same bounded wait as the collection recovery test on
            # busy Windows runners. Surface the last durable state on a stall.
            from concurrent.futures import TimeoutError

            try:
                coordinator.items[ident]["future"].result(timeout=60)
            except TimeoutError:
                state = Journal(self.workspace).show(ident)
                self.fail(f"Queued selection stalled in {state['state']}: {state.get('error')}")
            row = Journal(self.workspace).show(ident)
            self.assertEqual(row["state"], "COMPLETE", row.get("error"))
            self.assertNotIn("packages", row["arguments"])
            self.assertEqual(row["arguments"]["selection"], receipt)
            self.assertEqual(row["result"]["selection"], receipt)
            with Store(self.workspace) as store:
                _, expected = selections.resolve(store, receipt, Progress())
            self.assertCountEqual(row["result"]["verified_package_ids"], expected)
        finally:
            coordinator.close()

    def test_cli_build_uses_receipt_file_and_same_approval_boundary(self):
        plan, receipt, _ = self.source_selection()
        path = self.base / "selection.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "--quiet",
                "build",
                plan["id"],
                "--output",
                str(self.base / "cli-build"),
                "--selection",
                str(path),
                "--yes",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["selection"], receipt)
        self.assertEqual(json.loads(result.stdout)["state"], "PARTIAL_PLAN")

    def test_conflicting_changed_receipt_is_rejected_before_output(self):
        plan, receipt, _ = self.source_selection()
        output = self.base / "must-remain-absent"
        args = {"plan_id": plan["id"], "output": str(output), "selection": receipt}
        self.assert_problem("SELECTION_CONFLICT", "preflight_build", {**args, "packages": []})
        changed = {**receipt, "package_count": receipt["package_count"] + 1}
        self.assert_problem("SELECTION_CHANGED", "preflight_build", {**args, "selection": changed})
        self.assert_problem(
            "SELECTION_PLAN", "preflight_build", {**args, "plan_id": "another-plan"}
        )
        self.assertFalse(output.exists())

    def test_review_omits_large_id_arrays_and_retains_exact_selection_evidence(self):
        for index in range(105):
            self.file("folder-%03d/item" % index, b"small")
        plan = self.plan()
        receipt = self.app.call("package_selection", {"plan_id": plan["id"]})
        self.assertGreater(receipt["package_count"], 100)
        review = self.app.call(
            "preflight_build",
            {
                "plan_id": plan["id"],
                "output": str(self.base / "large-review"),
                "selection": receipt,
            },
        )
        self.assertNotIn("packages", review)
        self.assertEqual(review["packages_count"], receipt["package_count"])
        self.assertTrue(review["packages_omitted"])
        self.assertEqual(review["selection"], receipt)
        self.assertTrue(review["approval"])

    def test_staging_and_both_allocators_keep_selected_metadata_closure(self):
        plan, receipt, _ = self.source_selection()
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "staging-disk"), "label": "Stage"}
        )
        pool = self.app.call(
            "staging_pool_save",
            {"label": "Pool", "members": [{"destination_id": destination["id"]}]},
        )
        args = {"pool_id": pool["id"], "plan_id": plan["id"], "selection": receipt}
        review = self.app.call("preflight_staging_build", args)
        built = self.app.call("staging_build", {**args, "approval": review["approval"]})
        self.assertEqual(built["selection"], receipt)
        with Store(self.workspace) as store:
            _, ids = selections.resolve(store, receipt, Progress())
        for action in ("allocate", "collection_allocate"):
            report = self.app.call(
                action,
                {
                    "plan_id": plan["id"],
                    "selection": receipt,
                    "media": [{"id": "one", "capacity": 32 * 1024 * 1024}],
                },
            )
            self.assertEqual(report["selection"], receipt)
            self.assertEqual(report["unallocated"], [])
            self.assertEqual(set(report["media"][0]["packages"]), set(ids))

    def test_copy_receipt_does_not_weaken_source_catalogue_plan_binding(self):
        plan, receipt, _ = self.source_selection()
        revised = approved_call(
            self.app, "revert", {"plan_id": plan["id"], "target_plan_id": plan["id"]}
        )
        built = self.build(revised, output=str(self.base / "other-plan-build"))
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "copy-disk"), "label": "Copy"}
        )
        self.assert_problem(
            "SELECTION_PLAN",
            "preflight_copy",
            {
                "bundle": built["path"],
                "destination": destination["id"],
                "selection": receipt,
            },
        )
