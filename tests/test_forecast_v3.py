"""Resource scenarios are bounded catalogue reads, never hardware evidence."""

import contextlib
import io
import json
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import cli, forecast, inventory, web
from archivist.util import Problem


class ForecastTests(Fixture):
    def test_manual_cli_needs_neither_workspace_nor_source_and_matches_application(self):
        args = dict(
            files=10000,
            directories=11,
            logical_bytes=10**12,
            name_bytes=42,
            directory_name_bytes=37,
            rate=100000000,
            hash_files=True,
            cache_extensions=True,
        )
        with mock.patch.object(
            cli, "approve_workspace", side_effect=AssertionError("approval")
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            manual = cli.execute(
                [
                    "--json",
                    "forecast",
                    "--files",
                    "10000",
                    "--directories",
                    "11",
                    "--logical-bytes",
                    "1TB",
                    "--directory-name-bytes",
                    "37",
                    "--name-bytes",
                    "42",
                    "--rate",
                    "100MB",
                    "--hash-files",
                    "--cache-extensions",
                ]
            )
        self.assertEqual(json.loads(output.getvalue()), manual)
        before = self.app.call("history")
        result = self.app.call("forecast", args)
        for key in (
            "steps",
            "source_content_bytes",
            "source_reads",
            "working_allowance_bytes",
            "settled_control_bytes",
            "file_row_budget_bytes",
        ):
            self.assertEqual(manual[key], result[key])
        self.assertEqual(
            [row["operation"] for row in result["steps"]],
            ["scan", "plan", "build", "copy", "verify", "restore"],
        )
        self.assertEqual(result["source_content_bytes"], 10**12)
        self.assertFalse(result["grants_approval"])
        self.assertEqual(self.app.call("history"), before)
        self.assertFalse(self.app.call("jobs"))

    def test_grouping_sensitivity_keeps_the_fragmented_reserve_and_exact_integers(self):
        for n in (0, 1, 8192, 8193, 1000000, 2**53 + 1):
            forecasted = forecast.evaluate(None, {"files": n})
            cases = forecasted["membership_scenarios"]
            self.assertEqual([x["assumed_files_per_row"] for x in cases], [8192, 128, 1])
            for case in cases:
                width = case["assumed_files_per_row"]
                rows = (n + width - 1) // width
                self.assertEqual(case["ownership_rows"], rows)
                self.assertEqual(case["variable_membership_bytes"], 28 * rows)
                self.assertEqual(
                    case["settled_control_bytes"],
                    forecasted["settled_control_bytes"] - 28 * (n - rows),
                )
                self.assertEqual(
                    case["working_allowance_bytes"], 5000000 + 2 * case["settled_control_bytes"]
                )
            self.assertEqual(
                cases[-1]["working_allowance_bytes"], forecasted["working_allowance_bytes"]
            )
        self.assertNotIn(
            "membership_scenarios", forecast.evaluate(None, {"ordinary": True, "files": 10})
        )

    def test_alternating_owner_models_never_reduce_the_admission_estimate(self):
        for count in (0, 1, 511, 512, 513, 100000, 2**53 + 11):
            data = forecast.evaluate(None, {"files": count})
            whole, tail = divmod(count, 512)
            self.assertEqual(
                data["working_allowance_bytes"],
                data["membership_scenarios"][-1]["working_allowance_bytes"],
            )
            for case in data["alternating_scenarios"]:
                expected_masks = case["alternating_owners"] * whole
                self.assertEqual(case["bitmap_rows"], expected_masks)
                self.assertEqual(case["tail_rows"], tail)
                cost = (10000 * expected_masks + 69) // 70 + 28 * tail
                self.assertEqual(case["variable_membership_bytes"], cost)
                self.assertEqual(
                    case["working_allowance_bytes"],
                    data["working_allowance_bytes"] - 2 * (28 * count - cost),
                )

    def test_unknown_size_and_zero_are_distinct_and_only_hash_reads_contents(self):
        direct = forecast.evaluate(None, {"files": 10000})
        hashed = forecast.evaluate(None, {"files": 10000, "hash_files": True})
        zero = forecast.evaluate(None, {"files": 10000, "logical_bytes": 0, "hash_files": True})
        self.assertIsNone(direct["source_reads"]["extra_pass_seconds"])
        self.assertIsNone(hashed["source_reads"]["bytes_through_build"])
        self.assertEqual(zero["source_reads"]["bytes_through_build"], 0)
        self.assertGreater(zero["source_reads"]["extra_pass_seconds"][0], 0)
        self.assertEqual(direct["source_content_bytes"], 0)
        self.assertIsNone(hashed["source_content_bytes"])
        self.assertGreater(direct["steps"][0]["seconds"][0], 0)
        self.assertIsNone(hashed["steps"][0]["seconds"])
        self.assertGreater(zero["steps"][0]["seconds"][0], 0)
        self.assertEqual(zero["steps"][-1]["output_bytes"], 0)
        self.assertIsNone(direct["steps"][2]["output_bytes"])
        self.assertIsNone(direct["steps"][4]["seconds"])

    def test_source_pass_cost_is_counted_once_and_never_charged_to_readback(self):
        args = dict(files=10000, logical_bytes=10**12, rate=100000000)
        direct, hashed = [forecast.evaluate(None, dict(args, hash_files=h)) for h in (False, True)]
        for scenario, passes in ((direct, 1), (hashed, 2)):
            reads = scenario["source_reads"]
            self.assertEqual(reads["payload_passes_through_build"], passes)
            self.assertEqual(reads["bytes_through_build"], passes * 10**12)
            self.assertEqual(reads["archive_verify_source_bytes"], 0)
            self.assertEqual(reads["extra_pass_seconds"], [10000.805, 10001.61])
        self.assertEqual(direct["steps"][1:], hashed["steps"][1:])
        self.assertEqual(hashed["settled_control_bytes"] - direct["settled_control_bytes"], 340000)
        self.assertEqual(
            forecast.evaluate(None, {"files": 0})["source_reads"]["payload_passes_through_build"], 0
        )

    def test_shape_and_cache_cost_and_independent_reserve_warning(self):
        a = dict(files=10000, logical_bytes=0, directories=2, name_bytes=15)
        default = self.app.call("forecast", a)
        self.assertTrue(default["inputs"]["cache_extensions"])
        base = self.app.call("forecast", {**a, "cache_extensions": False})
        self.assertEqual(default["settled_control_bytes"] - base["settled_control_bytes"], 30000)
        for options in (
            {"directories": 10000},
            {"name_bytes": 200},
            {"directory_name_bytes": 200},
            {"hash_files": True},
            {"cache_fingerprints": True},
            {"cache_extensions": True},
        ):
            changed = self.app.call("forecast", {**a, "cache_extensions": False, **options})
            self.assertGreater(changed["settled_control_bytes"], base["settled_control_bytes"])
            self.assertEqual(changed["source_content_bytes"], 0)
        approved_call(
            self.app,
            "settings_update",
            {
                "changes": {
                    "resources.workspace_reserve": 123,
                    "defaults.scan.cache_extensions": False,
                },
                "expected_revision": 0,
            },
        )
        with mock.patch(
            "archivist.workspace_budget.available",
            return_value=base["working_allowance_bytes"] + 122,
        ):
            warned = self.app.call("forecast", {**a, "cache_extensions": False})
            self.assertTrue(warned["allowance_exceeds_free"])
            self.assertEqual(warned["working_allowance_bytes"], base["working_allowance_bytes"])
        with mock.patch("archivist.workspace_budget.available", side_effect=OSError("detached")):
            unknown = self.app.call("forecast", a)
            self.assertNotIn("free_bytes", unknown)
            self.assertFalse(unknown["inputs"]["cache_extensions"])

    def test_breakdown_reconciles_every_combination_including_large_counts(self):
        n = 2**53 + 1
        for mask in range(8):
            opts = dict(
                files=n,
                directories=3,
                name_bytes=7,
                extension_bytes=0,
                hash_files=bool(mask & 4),
                cache_fingerprints=bool(mask & 2),
                cache_extensions=bool(mask & 1),
            )
            result = forecast.evaluate(None, opts)
            parts = result["index_breakdown"]
            self.assertEqual(
                result["file_row_budget_bytes"], 129 + 34 * bool(mask & 4) + 34 * bool(mask & 2)
            )
            for phase in result["steps"][:2]:
                self.assertEqual(
                    sum(x["bytes"] for x in parts[phase["operation"]]), phase["control_bytes"]
                )
            self.assertEqual(
                sum(p["control_bytes"] for p in result["steps"][:2]),
                result["settled_control_bytes"],
            )
            self.assertEqual(
                web.desktop_values(result)["index_breakdown"]["scan"][0]["bytes"], str(112 * n)
            )

    def test_compact_reference_and_scale_warning_do_not_grant_approval(self):
        for n, d, names, hashes, measured in (
            (100000, 101, 42, False, 23744514),
            (100000, 101, 42, True, 27148290),
            (100000, 2, 42, False, 22532098),
            (10000, 10001, 42, False, 9011202),
            (20000, 21, 16, False, 3862530),
            (20000, 21, 240, False, 14422018),
        ):
            result = forecast.evaluate(
                None,
                dict(
                    files=n,
                    directories=d,
                    name_bytes=names,
                    directory_name_bytes=9,
                    hash_files=hashes,
                    cache_extensions=True,
                ),
            )
            self.assertLess(abs(result["settled_control_bytes"] - measured), measured // 10)
            self.assertFalse(result["grants_approval"])
        scenario = forecast.evaluate(None, {"files": 100001})
        self.assertIn("extrapolates", " ".join(scenario["notes"]))

    def test_recorded_bytes_prevent_rounding_up_every_name_and_suffix(self):
        self.file("a", b"")
        self.file("xy.md", b"")
        self.file("abc.x", b"")
        self.file("folder/no_ext", b"")
        saved = self.scan(cache_extensions=False)
        self.source.rename(self.base / "offline")
        args = dict(snapshot_id=saved["snapshot_id"])
        off = self.app.call("forecast", dict(args, cache_extensions=False))
        on = self.app.call("forecast", dict(args, cache_extensions=True))
        self.assertEqual(on["settled_control_bytes"] - off["settled_control_bytes"], 3)
        self.assertEqual(on["steps"][0]["control_bytes"], 500000 + 112 * 4 + 41 + 3 + 2 * 255 + 21)
        self.assertEqual(on["steps"][1]["control_bytes"], 4 * 28 + 2 * 360 + 6 + 8192)
        self.assertNotIn("index_breakdown", forecast.evaluate(None, {"files": 1, "ordinary": True}))

    def test_listing_counts_each_inferred_parent_only_once(self):
        stamp = "133000000000000000"
        saved = self.import_rows(
            [
                [r"D:\folder\sub\child", "1", stamp, "32"],
                [r"D:\folder", "", stamp, "16"],
                [r"D:\folder\sub", "", stamp, "16"],
            ]
        )
        self.assertEqual(saved["counts"]["directories"], 3)
        self.assertEqual(saved["counts"]["directory_name_bytes"], 9)
        result = self.app.call("forecast", {"snapshot_id": saved["snapshot_id"]})
        self.assertEqual(result["inputs"]["directory_name_bytes"], 5)

    def test_folder_cost_counts_nonroot_components_and_requires_no_payload(self):
        def model(length, directories):
            return forecast.evaluate(
                None,
                dict(
                    files=20000, directories=directories, directory_name_bytes=length, name_bytes=16
                ),
            )

        self.assertEqual(
            model(180, 1)["settled_control_bytes"], model(9, 1)["settled_control_bytes"]
        )
        short, long = model(9, 20001), model(180, 20001)
        self.assertEqual(
            long["settled_control_bytes"] - short["settled_control_bytes"], 9 * 171 * 20000 // 2
        )
        self.assertEqual(short["source_content_bytes"], long["source_content_bytes"])

    def test_saved_workflow_counts_are_available_with_every_payload_detached(self):
        self.file("αβ/sub/abc.txt", b"abc")
        self.file("zero.dat", b"")
        scan = self.scan()
        plan = self.plan(scan["snapshot_id"])
        built = self.build(plan)
        self.source.rename(self.base / "offline")
        (self.base / "build").rename(self.base / "unplugged")
        before = self.app.call("history")
        with mock.patch.object(inventory, "scan_filesystem", side_effect=AssertionError("walk")):
            for key, ident, first in (
                ("snapshot_id", scan["snapshot_id"], "scan"),
                ("plan_id", plan["id"], "build"),
                ("build_id", built["build_id"], "copy"),
            ):
                data = self.app.call("forecast", {key: ident})
                self.assertEqual(data["steps"][0]["operation"], first)
                self.assertEqual(data["inputs"]["files"], 2)
                self.assertEqual(data["inputs"]["logical_bytes"], 3)
                if key == "snapshot_id":
                    self.assertEqual(data["inputs"]["name_bytes"], 8)
                    # Two named folders, 4 + 3 bytes. Round the mean up and omit root.
                    self.assertEqual(data["inputs"]["directory_name_bytes"], 4)
                if key == "build_id":
                    self.assertGreater(data["inputs"]["archive_bytes"], 3)
        self.assertEqual(self.app.call("history"), before)

    def test_decimal_transport_preserves_large_inputs_and_rejects_unsafe_json(self):
        n = 2**53 + 1
        args = web.desktop_arguments(
            "forecast", {"files": str(n), "logical_bytes": "10TB", "rate": "200MiB"}
        )
        self.assertEqual(args, dict(files=n, logical_bytes=10**13, rate=200 * 1024**2))
        result = web.desktop_values(self.app.call("forecast", args))
        self.assertEqual(result["inputs"]["files"], str(n))
        self.assertEqual(
            int(result["settled_control_bytes"]),
            forecast.evaluate(None, args)["settled_control_bytes"],
        )
        for value in (n, -1, "1e6", "1.2", "100000000000000000000", True):
            with self.assertRaises(Problem):
                web.desktop_arguments("forecast", dict(files=value))

    def test_exact_zettabyte_forecast_without_widening_database_fields(self):
        from archivist import web
        from archivist.util import bytes_value, aggregate_bytes, sizes

        logical = 8 * 10**21
        encoded = logical - 1
        args = web.desktop_arguments(
            "forecast", dict(files="100000000", logical_bytes="8ZB", archive_bytes=str(encoded))
        )
        report = forecast.evaluate(None, args)
        self.assertEqual(report["inputs"]["logical_bytes"], logical)
        self.assertEqual(web.desktop_values(report)["inputs"]["archive_bytes"], str(encoded))
        self.assertIn("8.00 ZB", sizes(logical))
        self.assertEqual(aggregate_bytes("8ZiB"), 8 << 70)
        self.assertEqual(
            aggregate_bytes("1234567.123456789012345678901234YB"), 1234567123456789012345678901234
        )
        with self.assertRaises(Problem):
            bytes_value("8ZB")
        self.assertFalse(report["grants_approval"])

    def test_invalid_combinations_fail_before_any_source_observation(self):
        for opts in (
            {},
            {"files": True},
            {"files": -1},
            {"files": 0, "logical_bytes": 1},
            {"files": 2, "garbage": "x"},
            {"files": 1, "snapshot_id": "x"},
            {"files": 2, "rate": 0},
            {"files": 2, "directory_name_bytes": 0},
            {"files": 2, "name_bytes": 0},
            {"files": 2**63},
        ):
            with self.subTest(opts=opts):
                self.assert_problem("FORECAST_INPUT", "forecast", opts)
        self.assertEqual(self.app.call("scans"), [])

    def test_ordinary_restore_includes_review_extraction_and_output_readback(self):
        result = forecast.evaluate(
            None, dict(files=2, logical_bytes=10000, ordinary=True, rate=100)
        )
        verify, restore = result["steps"]
        self.assertGreaterEqual(verify["seconds"][0], 100)
        self.assertGreaterEqual(restore["seconds"][0], 300)
        self.assertEqual(restore["output_bytes"], 10000)
        self.assertGreater(restore["reference_rss_bytes"][0], 0)
        self.assertEqual(result["inputs"]["directories"], 0)
        self.assertNotIn("working_allowance_bytes", result)

    def test_ordinary_reference_scales_with_entries_and_respects_the_reader_limits(self):
        from archivist.foreign_archive import MAX_ENTRIES, MAX_LOGICAL_BYTES

        def scenario(count, **kwargs):
            return forecast.evaluate(
                None, {"ordinary": True, "files": count, "logical_bytes": 0, **kwargs}
            )

        small = scenario(16)
        many = scenario(20000)
        for first, second in zip(small["steps"], many["steps"]):
            self.assertGreater(second["reference_rss_bytes"][0], first["reference_rss_bytes"][0])
            self.assertGreater(second["seconds"][0], first["seconds"][0])
        self.assertIn("Outside the measured restore", " ".join(scenario(MAX_ENTRIES)["notes"]))
        for extra in (dict(directories=1), dict(logical_bytes=MAX_LOGICAL_BYTES + 1)):
            with self.assertRaises(Problem) as caught:
                scenario(MAX_ENTRIES, **extra)
            self.assertEqual(caught.exception.code, "FORECAST_LIMIT")
