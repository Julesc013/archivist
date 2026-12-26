"""Estimate control-file space from the retained generation and the actual plan."""

from pathlib import Path
from unittest.mock import patch
import shutil

from approval_helpers import approved_call
from test_core import Fixture
from archivist import artifacts, recovery, staging_space
from archivist.progress import Progress
from archivist.store import Store


class StagingSpaceTests(Fixture):
    def test_cost_grows_with_the_escaped_paths_and_the_local_rows(self):
        package = dict(anchor="plain", id="P000001")
        controls = staging_space.Controls()
        short = controls.row(package)
        long = controls.row(dict(package, anchor="&雪" * 150))
        self.assertGreater(long, short + 150 * 10)
        self.assertEqual(
            staging_space.row_bytes(dict(package, anchor="a/b/c"), outer_depth=1),
            staging_space.row_bytes(dict(package, anchor="a")),
        )
        self.assertLess(controls.reserve(short), 8 * 1024**2)
        self.assertGreater(controls.reserve(100000 * short), 32 * 1024**2)
        self.assertGreater(controls.reserve(short, retained=50_000_000), 150_000_000)

    def test_review_and_pool_use_the_same_small_set_budget_at_the_exact_boundary(self):
        self.file("ampersand & snow/file", b"input")
        plan = self.plan()
        disk = approved_call(
            self.app, "destination", dict(path=str(self.base / "disk"), label="scratch")
        )
        pool = self.app.call(
            "staging_pool_save", dict(label="trial", members=[dict(destination_id=disk["id"])])
        )
        request = dict(pool_id=pool["id"], plan_id=plan["id"])
        (placement,) = self.app.call("preflight_staging_build", request)["placements"]
        reviewed = placement["build_review"]
        self.assertLess(placement["used"], 8 * 1024**2)
        self.assertEqual(
            placement["write_allowance"], reviewed["capacity_breakdown"]["set_allowance_bytes"]
        )
        args = dict(plan_id=plan["id"], output=placement["output"])
        need = reviewed["estimated_required_bytes"]
        usage = shutil.disk_usage(self.base)
        with patch.object(shutil, "disk_usage", return_value=usage._replace(free=need - 1)):
            self.assert_problem("STAGING_SPACE", "preflight_build", args)
        with patch.object(shutil, "disk_usage", return_value=usage._replace(free=need)):
            admitted = self.app.call("preflight_build", args)
        self.assertEqual(admitted["estimated_required_bytes"], need)
        self.assertFalse(Path(args["output"]).exists())

    def test_dependency_overhead_follows_the_plan_even_for_a_partial_build(self):
        self.file("first", b"one")
        small = self.plan()
        for n in range(16):
            self.file(f"item-{n}", bytes([n]) * 18000)
        wide = self.plan(target=32768, maximum=32768)
        with Store(self.workspace) as store:
            a = staging_space.Controls(store, small["id"])
            b = staging_space.Controls(store, wide["id"])
        self.assertGreater(b.reserve(1), a.reserve(1))

    def test_partial_review_keeps_only_requested_payloads_and_owner_directories(self):
        for label in ("one", "two", "three"):
            self.file(f"{label}/data", b"d" * 30000)
        plan = self.plan(target=40000, maximum=100000, merge_below=1)
        with Store(self.workspace) as store:
            groups = artifacts._build_packages(store, plan["id"], set(), Progress())
        data = [p["id"] for p in groups if p["kind"] == "data"]
        dirs = [p["id"] for p in groups if p["kind"] == "directories"]
        self.assertGreater(len(data), 1)
        request = dict(
            plan_id=plan["id"],
            output=str(self.base / "stage"),
            packages=[dirs[0], data[-1], data[-1]],
        )
        query = Store.rows

        def bounded(store, sql, args=()):
            if sql.startswith("SELECT * FROM packages WHERE plan_id=? ORDER BY"):
                self.fail("Partial review loaded every full package row")
            return query(store, sql, args)

        with patch.object(Store, "rows", bounded):
            result = self.app.call("preflight_build", request)
        self.assertEqual(result["packages"], [data[-1]] + dirs)
        self.assert_problem("PACKAGE", "preflight_build", dict(request, packages=["missing"]))

    def test_repeated_directory_edges_do_not_reserve_their_expanded_cross_product(self):
        self.file("hello")
        plan = self.plan()
        with Store(self.workspace) as store:
            data = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],)
            )

            def additions():
                for i in range(3, 5123):
                    yield dict(
                        data,
                        id=f"P{i:06d}",
                        kind="data" if i <= 4098 else "directories",
                        logical_id=f"logical-{i}",
                    )

            columns = list(data.keys())
            store.db.executemany(
                "INSERT INTO packages ("
                + ",".join(columns)
                + ") VALUES ("
                + ",".join(":" + key for key in columns)
                + ")",
                additions(),
            )
            requested = {f"P{i:06d}" for i in range(3, 1004)}
            chosen = artifacts._build_packages(store, plan["id"], requested, Progress())
            self.assertEqual([p["id"] for p in chosen if p["kind"] == "data"], sorted(requested))
            self.assertEqual(sum(p["kind"] == "directories" for p in chosen), 1025)
            controls = staging_space.Controls(store, plan["id"])
            self.assertTrue(controls.needs_groups)
            self.assertLess(controls.frame, recovery.MAX_JSON)
            self.assertLess(controls.reserve(controls.row(data)), 2 * 1024**2)
            store.db.rollback()
