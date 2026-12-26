"""Control-space exhaustion is separate from failures on an original disk."""

import sqlite3
from unittest.mock import patch

from test_core import Fixture
from approval_helpers import approved_call
from archivist import inventory
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import MAX_AGGREGATE, Problem


class WorkspaceSpaceTests(Fixture):
    def test_failure_to_log_does_not_replace_the_original_failure(self):
        self.file("source")
        with Store(self.workspace) as store:
            original = inventory.InventoryBuilder.finish

            def fail(builder):
                store.db.execute(
                    "CREATE TEMP TRIGGER refuse BEFORE UPDATE ON snapshots "
                    "BEGIN SELECT RAISE(ABORT,'secondary storage failure'); END"
                )
                raise Problem("ORIGINAL", "source disconnected")

            with patch.object(inventory.InventoryBuilder, "finish", fail):
                with self.assertRaises(Problem) as error:
                    inventory.scan_filesystem(store, self.source, "test", Progress())
                self.assertEqual(error.exception.code, "ORIGINAL")
                self.assertIn(
                    "secondary storage failure", error.exception.detail["scan_record_error"]
                )
            self.assertIs(inventory.InventoryBuilder.finish, original)

    def test_real_sqlite_page_limit_cannot_publish_a_complete_observation(self):
        with Store(self.workspace) as store:
            count = store.db.execute("PRAGMA page_count").fetchone()[0]
            store.db.execute("PRAGMA max_page_count=" + str(count + 24))
            builder = inventory.InventoryBuilder(
                store, str(self.source), "full", "filesystem", {}, Progress()
            )
            with self.assertRaises(sqlite3.OperationalError) as error:
                for i in range(2000):
                    builder.add("%05d" % i + "x" * 200, "file", size=1)
            self.assertIn("full", str(error.exception).lower())
            builder.failed(error.exception)
            sid = builder.id
        with Store(self.workspace) as store:
            self.assertEqual(store.need("snapshots", sid)["state"], "FAILED")
            self.assertEqual(store.rows("SELECT * FROM plans"), [])
        self.file("retry")
        self.assertEqual(self.scan()["state"], "COMPLETE")

    def test_scan_admission_is_reviewed_and_rechecked_before_enumerating(self):
        args = {"root": str(self.source), "workspace_reserve": 123456789}
        review = self.app.call("preflight_scan", args)
        self.assertEqual(review["arguments"]["workspace_reserve"], args["workspace_reserve"])
        self.assert_problem(
            "APPROVAL", "scan", dict(args, approval=review["approval"], workspace_reserve=1)
        )
        with patch(
            "archivist.workspace_budget.available", return_value=args["workspace_reserve"]
        ), patch.object(
            inventory, "scan_filesystem", side_effect=AssertionError("enumeration started")
        ):
            self.assert_problem("WORKSPACE_SPACE", "scan", dict(args, approval=review["approval"]))
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.app.call("sources"), [])

    def test_low_space_during_scan_or_plan_is_recoverable(self):
        for i in range(20):
            self.file("archive/%03d" % i, b"data")
        args = {"root": str(self.source), "workspace_reserve": 100}
        with patch("archivist.workspace_budget.available", side_effect=[101, 99]):
            with self.assertRaises(Problem) as failure:
                approved_call(self.app, "scan", args)
        self.assertEqual(failure.exception.code, "WORKSPACE_SPACE")
        self.assertEqual(self.app.call("scans")[0]["state"], "FAILED")
        scan = approved_call(self.app, "scan", args)
        self.assertEqual(scan["state"], "COMPLETE")
        self.assertGreaterEqual(scan["control_space"]["samples"], 2)
        self.assertEqual(scan["control_space"]["reserve_bytes"], 100)
        space = scan["control_space"]
        self.assertGreater(space["peak_catalogue_logical_bytes"], 0)
        self.assertEqual(
            space["peak_growth_bytes"],
            space["peak_catalogue_logical_bytes"] - space["initial_catalogue_logical_bytes"],
        )
        self.assertGreaterEqual(
            space["peak_catalogue_logical_bytes"], space["last_catalogue_logical_bytes"]
        )
        self.assertGreaterEqual(space["elapsed_ms"], 0)
        logged = self.app.call("history")[0]["result"]
        self.assertEqual(logged["control_space"], space)
        request = {"snapshots": [scan["snapshot_id"]], "workspace_reserve": 100}
        with patch("archivist.workspace_budget.available", side_effect=[101, 99]):
            self.assert_approved_problem("WORKSPACE_SPACE", "plan", request)
        self.assertEqual(self.app.call("plans"), [])
        self.assertEqual(approved_call(self.app, "plan", request)["state"], "READY")

    def test_space_change_after_commit_is_a_warning_and_not_a_replayed_scan(self):
        with patch("archivist.workspace_budget.available", side_effect=[100, 100, 1]):
            result = approved_call(
                self.app, "scan", {"root": str(self.source), "workspace_reserve": 10}
            )
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(result["control_space"]["minimum_free_bytes"], 1)
        self.assertIn("threshold", result["control_space"]["post_commit_warning"])
        self.assertEqual(len(self.app.call("scans")), 1)

    def test_long_sql_statement_checks_space_and_preserves_the_stop_code(self):
        with Store(self.workspace) as store:
            progress = Progress()
            with patch("archivist.workspace_budget.available", side_effect=[200, 50]) as sample:
                with self.assertRaises(Problem) as stop:
                    with progress.monitor_workspace(self.workspace, 100) as floor, progress.sqlite(
                        store.db
                    ):
                        floor.next_check = 0
                        store.db.execute(
                            "WITH RECURSIVE values_cte(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM values_cte WHERE x<10000) SELECT sum(x) FROM values_cte"
                        ).fetchone()
                self.assertEqual(stop.exception.code, "WORKSPACE_SPACE")
                self.assertEqual(sample.call_count, 2)
                progress.check()
                self.assertNotIn("control_space", progress.state())

    def test_defaults_are_frozen_and_malformed_limits_are_refused(self):
        approved_call(
            self.app,
            "settings_update",
            {"changes": {"resources.workspace_reserve": 1234}, "expected_revision": 0},
        )
        prepared = self.app.resolve_arguments("scan", {"root": str(self.source)})
        self.assertEqual(prepared["workspace_reserve"], 1234)
        approved_call(self.app, "settings_reset", {"expected_revision": 1})
        self.assertEqual(self.app.resolve_arguments("scan", prepared)["workspace_reserve"], 1234)
        for value in (0, 2**53, 2**53 + 1, MAX_AGGREGATE):
            with self.subTest(accepted=value):
                args = {"root": str(self.source), "workspace_reserve": value}
                self.assertEqual(
                    self.app.resolve_arguments("scan", args)["workspace_reserve"], value
                )
        for invalid in (-1, True, "42", 1.5, MAX_AGGREGATE + 1):
            self.assert_problem(
                "SETTINGS_VALUE",
                "preflight_scan",
                {"root": str(self.source), "workspace_reserve": invalid},
            )
