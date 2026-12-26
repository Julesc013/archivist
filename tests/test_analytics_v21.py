"""Measured advice must retain its evidence basis and independent package copies."""

from contextlib import nullcontext
from dataclasses import asdict
import base64
import json
from pathlib import Path
import sqlite3
import tarfile
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from archivist import analytics, capacity, catalogue, parity, planning, recovery, resources, review
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, digest, no_links, now


class AnalyticsTests(Fixture):
    def test_wrapper_margin_is_counted_once_before_parity_and_replaced_by_measurements(self):
        self.file("data.bin", b"compressible" * 20000)
        sid = self.scan()["snapshot_id"]
        for codec in ("none", "gzip", "bzip2", "xz", "zstd", "zip-store", "zip-deflate"):
            plan = self.plan(sid, codec=codec)
            with Store(self.workspace) as store:
                packages, _ = planning.allocation_packages(store, plan["id"])
                package = next(p for p in packages if p["kind"] == "data")
                base = package["estimated_bytes"]
                margin = base // 100 + 65536 if codec in ("gzip", "bzip2", "xz", "zstd") else 0
                budget = capacity.staging_requirement([package], parity_percent=5)
                self.assertEqual(budget["codec_allowance_bytes"], margin)
                self.assertEqual(budget["artifact_bytes"], base + margin)
                self.assertEqual(package["footprint"]["artifact_bytes"], budget["artifact_bytes"])
                self.assertEqual(
                    budget["sidecar_bytes"],
                    parity.estimate_bytes(base + margin + budget["manifest_bytes"], 5),
                )
                self.assertEqual(
                    budget["required_bytes"],
                    package["allocation_bytes"]
                    + budget["sidecar_bytes"]
                    + budget["set_allowance_bytes"],
                )
                self.assertEqual(
                    review.plan_review(store, plan["id"])["staging"]["codec_allowance_bytes"],
                    margin,
                )
            if codec == "gzip":
                request = {"plan_id": plan["id"], "output": str(self.base / "committed")}
                preflight = self.app.call("preflight_build", request)
                self.assertEqual(preflight["capacity_breakdown"]["codec_allowance_bytes"], margin)
                bundle = self.build(plan, output=request["output"])["path"]
                with Store(self.workspace) as store:
                    measured, _ = planning.allocation_packages(store, plan["id"], bundle=bundle)
                    actual = next(p for p in measured if p["kind"] == "data")
                    self.assertLess(actual["footprint"]["artifact_bytes"], base)
                    self.assertNotIn("codec_allowance_bytes", actual["footprint"])

    def test_extended_allowance_bounds_maximum_valid_binary_pax_values(self):
        names = ["user." + str(i).zfill(2) + "n" * 248 for i in range(recovery.MAX_XATTRS)]
        value = b"\xff" * (recovery.MAX_XATTR_BYTES // len(names))
        values = {name: base64.b64encode(value).decode("ascii") for name in names}
        entry = tarfile.TarInfo("file")
        baseline = len(entry.tobuf(format=tarfile.PAX_FORMAT))
        entry.pax_headers.update(recovery.xattr_pax(values))
        extended = len(entry.tobuf(format=tarfile.PAX_FORMAT))
        bound = analytics.tar_estimate_bound(
            {"estimated_bytes": 13312, "file_count": 1, "dir_count": 0},
            recovery.XATTR_PROFILE,
        )
        self.assertGreater(extended - baseline, recovery.MAX_XATTR_BYTES)
        self.assertGreaterEqual(bound["extended_metadata_allowance_bytes"], extended - baseline)

    def test_extended_offline_review_counts_file_and_directory_metadata(self):
        self.file("Project/data", b"x")
        plan = self.plan()
        self.source.rename(self.base / "offline-source")
        with Store(self.workspace) as store:
            result = review.plan_review(store, plan["id"], preservation=recovery.XATTR_PROFILE)
        total = 0
        for package in result["packages"]:
            estimate = package["estimate"]
            members = package["file_count"] + package["dir_count"]
            self.assertEqual(estimate["extended_metadata_allowance_bytes"], members * 128 * 1024)
            self.assertGreaterEqual(
                estimate["extended_manifest_allowance_bytes"], members * recovery.MAX_LINE
            )
            self.assertGreater(estimate["conservative_tar_bytes"], package["estimated_bytes"])
            total += estimate["extended_total_allowance_bytes"]
        self.assertEqual(result["staging"]["extended_metadata_allowance_bytes"], total)
        self.assertFalse(result["source_currently_verified"])

    def compressed_build(self):
        self.file("Project/report.txt", b"repeatable text\n" * 6000)
        plan = self.plan(codec="gzip", level=6)
        return plan, self.build(plan)

    def data_row(self, result):
        return next(row for row in result["rows"] if row["data_basis"]["class"] != "empty")

    def test_page_boundary_tracks_memory_and_sqlite_integers(self):
        for args in ((True, 0), (1.5, 0), (10, -1), (10, False), (10, 1 << 63), (0, 0)):
            with self.subTest(args=args), self.assertRaises(Problem) as invalid:
                analytics.Page(*args)
            self.assertEqual(invalid.exception.code, "PAGE")
        high = resources.Window(256 * resources.MIB)
        low = resources.Window(4 * resources.MIB)
        self.assertGreater(high.report_rows, 1000)
        self.assertLess(low.report_rows, high.report_rows)
        with mock.patch.object(resources, "window", return_value=high):
            analytics.Page(high.report_rows, (1 << 63) - 1)
            self.assertEqual(resources.report()["report_page_rows"], high.report_rows)
        with mock.patch.object(resources, "window", return_value=low):
            analytics.Page(low.report_rows)
            with self.assertRaises(Problem) as refused:
                analytics.Page(low.report_rows + 1)
            self.assertEqual(refused.exception.code, "PAGE")
            self.assertEqual(refused.exception.detail["available_rows"], low.report_rows)

    def test_unmeasured_future_separates_assumptions_from_capacity(self):
        self.file("Project/report.txt", b"a" * 90000)
        plan = self.plan(codec="gzip", level=6)
        with Store(self.workspace) as store:
            result = analytics.estimates(store, plan["id"])
        row = self.data_row(result)
        self.assertEqual(row["basis"], "HEURISTIC")
        self.assertLess(row["forecast_encoded_bytes"], row["conservative_tar_bytes"])
        self.assertIn("Assumed", row["reason"])
        self.assertEqual(row["projected_data_bytes"], 45000)
        self.assertGreaterEqual(row["estimated_artifact_bytes"], row["conservative_tar_bytes"])
        self.assertFalse(row["capacity_guarantee"])

    def test_older_exact_observation_survives_more_than_4096_newer_measurements(self):
        plan, _ = self.compressed_build()
        with Store(self.workspace) as store:
            row = store.db.execute(
                "SELECT * FROM measurements WHERE id GLOB 'compression-*'"
            ).fetchone()
            report = json.loads(row["report"])
            actual = report["measurement"]["encoded_bytes"]

            def reports():
                for n in range(4097):
                    measured = dict(
                        report["measurement"], artifact_sha256=digest(n), encoded_bytes=actual + 1
                    )
                    other = dict(report, logical_id=digest(["other", n]), measurement=measured)
                    yield (
                        "compression-" + digest(measured),
                        row["plan_id"],
                        row["package_id"],
                        "2099-01-01",
                        json.dumps(other),
                    )

            store.db.executemany("INSERT INTO measurements VALUES(?,?,?,?,?)", reports())
            store.commit()

            def estimate_exact():
                reads = 0
                decode = analytics._measurement

                def counted(raw):
                    nonlocal reads
                    reads += 1
                    return decode(raw)

                with mock.patch.object(analytics, "_measurement", counted):
                    answer = analytics.estimates(store, plan["id"])
                # One validation pass and one exact lookup. No ratio scan.
                self.assertEqual(reads, 4098 + 1)
                return answer

            result = estimate_exact()
            self.assertEqual(result["history_samples"], 4098)
            self.assertFalse(result["history_truncated"])
            self.assertIsNone(result["history_limit"])
            best = self.data_row(result)
            self.assertTrue(best["exact_observation"])
            self.assertEqual(best["forecast_encoded_bytes"], actual)
            with mock.patch.object(analytics, "_history_budget", return_value=0):
                self.assertEqual(estimate_exact(), result)
            self.assertFalse(list(self.workspace.glob("archivist-history-*")))

            store.db.execute("DELETE FROM measurements WHERE id=?", (row["id"],))
            store.commit()
            similar = self.data_row(analytics.estimates(store, plan["id"]))
            self.assertEqual(similar["sample_count"], 4097)
            self.assertEqual(similar["sample_encoded_bytes"], (actual + 1) * 4097)
            with mock.patch.object(analytics, "_history_budget", return_value=0):
                self.assertEqual(self.data_row(analytics.estimates(store, plan["id"])), similar)

    def test_verified_history_informs_a_future_plan_without_mutating_it(self):
        first, built = self.compressed_build()
        with Store(self.workspace) as store:
            analytics.record_build_measurements(store, built["path"])
        self.file("Project/new.txt", b"more text\n" * 6000)
        future = self.plan(codec="gzip", level=6)
        with Store(self.workspace) as store:
            before = store.need("plans", future["id"])
            rows = list(
                store.db.execute("SELECT * FROM owned_members WHERE plan_id=?", (future["id"],))
            )
            result = analytics.estimates(store, future["id"])
            self.assertEqual(before, store.need("plans", future["id"]))
            self.assertEqual(
                rows,
                list(
                    store.db.execute("SELECT * FROM owned_members WHERE plan_id=?", (future["id"],))
                ),
            )
        row = self.data_row(result)
        self.assertEqual(row["basis"], "CALIBRATED")
        self.assertGreater(row["sample_count"], 0)
        self.assertLess(row["forecast_encoded_bytes"], row["conservative_tar_bytes"])
        self.assertIn("not confidence", result["uncertainty"])
        allocation = self.app.call(
            "allocate", {"plan_id": future["id"], "media": [{"id": "disk", "capacity": 10000000}]}
        )
        self.assertEqual(self.data_row(allocation["compression_forecast"])["basis"], "CALIBRATED")
        # The allocated objects still include their conservative TAR bound.
        self.assertGreater(
            sum(item["artifact_bytes"] for item in allocation["package_footprints"]),
            row["forecast_encoded_bytes"],
        )

    def test_codec_level_profile_and_data_class_mismatch_fall_back(self):
        _, built = self.compressed_build()
        with Store(self.workspace) as store:
            analytics.record_build_measurements(store, built["path"])
        for codec, level in (("gzip", 3), ("zstd", 6)):
            plan = self.plan(codec=codec, level=level)
            with Store(self.workspace) as store:
                self.assertEqual(
                    self.data_row(analytics.estimates(store, plan["id"]))["basis"], "HEURISTIC"
                )
        plan = self.plan(codec="gzip", level=6)
        with Store(self.workspace) as store:
            result = analytics.estimates(store, plan["id"], preservation="posix-user-xattrs-v1")
            self.assertEqual(self.data_row(result)["basis"], "HEURISTIC")
        (self.source / "Project/report.txt").rename(self.source / "Project/report.jpg")
        plan = self.plan(codec="gzip", level=6)
        with Store(self.workspace) as store:
            self.assertEqual(
                self.data_row(analytics.estimates(store, plan["id"]))["basis"], "HEURISTIC"
            )

    def test_repeated_calibration_does_not_inflate_sample_weight(self):
        plan, built = self.compressed_build()
        with Store(self.workspace) as store:
            analytics.record_build_measurements(store, built["path"])
            count = analytics.estimates(store, plan["id"])["history_samples"]
            again = analytics.record_build_measurements(store, built["path"])
            self.assertEqual(again["recorded"], 0)
            self.assertGreater(again["already_recorded"], 0)
            self.assertEqual(analytics.estimates(store, plan["id"])["history_samples"], count)

    def test_calibration_survives_durable_progress_between_reads_and_measurement_write(self):
        _, built = self.compressed_build()
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM measurements")
            store.commit()
        journal = Journal(self.workspace)
        arguments = {"bundle": built["path"]}
        row = journal.enqueue(self.app, "calibrate", arguments)
        attempt = journal.claim(row["id"], "calibration-progress-fixture")
        checkpoints = []

        def checkpoint(state):
            checkpoints.append(state["phase"])
            journal.checkpoint(row["id"], attempt, state)

        progress = Progress(checkpoint)
        result = self.app.call("calibrate", arguments, progress)
        progress.finish()
        journal.finish(row["id"], attempt, "COMPLETE", progress.state(), result, None)
        self.assertIn("Check TAR trailer", checkpoints)
        self.assertGreater(result["recorded"], 0)
        self.assertTrue(result["payload_verified"])
        self.assertEqual(journal.show(row["id"])["state"], "COMPLETE")
        with Store(self.workspace) as store:
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0],
                result["recorded"],
            )

    def test_calibration_rejects_corrupt_payload_and_keeps_history_unchanged(self):
        plan, built = self.compressed_build()
        root, _, refs = recovery.inspect(built["path"])
        receipt, payload, _ = next(
            checked
            for checked in (recovery.validate_receipt(root, ref) for ref in refs)
            if checked[0]["logical_bytes"]
        )
        encoded = payload.read_bytes()
        payload.write_bytes(encoded[:-1] + bytes([encoded[-1] ^ 1]))
        with Store(self.workspace) as store:
            before = store.db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
            with self.assertRaises(recovery.RecoveryError):
                analytics.record_build_measurements(store, built["path"])
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0], before
            )

    def test_immediate_build_hook_checks_result_identity_without_reading_payloads(self):
        _, built = self.compressed_build()
        with Store(self.workspace) as store:
            with mock.patch.object(
                recovery, "verify_package", side_effect=AssertionError("unexpected payload decode")
            ):
                result = analytics._record_verified_build(store, built)
                self.assertTrue(result["payload_verified"])
            with self.assertRaises(Problem) as caught:
                analytics._record_verified_build(store, {**built, "catalogue_sha256": "0" * 64})
            self.assertEqual(caught.exception.code, "MEASUREMENT_BUILD")

    def test_resumed_build_calibrates_only_its_freshly_verified_selection(self):
        self.file("A/file.txt", b"same text" * 2000)
        self.file("B/file.txt", b"more text" * 2000)
        plan = self.plan(codec="gzip", level=6)
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        a, b = [package["id"] for package in packages if package["kind"] == "data"]
        built = self.build(plan, packages=[a])
        root, _, refs = recovery.inspect(built["path"])
        receipt, payload, _ = recovery.validate_receipt(
            root, next(ref for ref in refs if ref["package_id"] == a)
        )
        data = payload.read_bytes()
        payload.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM measurements WHERE package_id=?", (a,))
            store.commit()
        resumed = self.build(plan, packages=[b])
        measured = resumed["compression_measurements"]
        self.assertNotIn(a, measured["verified_package_ids"])
        self.assertIn(b, measured["verified_package_ids"])
        self.assertEqual(measured["verification_selection_scope"], "SELECTED_PACKAGES")
        with Store(self.workspace) as store:
            self.assertEqual(
                store.db.execute(
                    "SELECT COUNT(*) FROM measurements WHERE package_id=?", (a,)
                ).fetchone()[0],
                0,
            )

    def test_malformed_history_is_not_silently_used_or_discarded(self):
        self.file("x.txt", b"x")
        plan = self.plan()
        with Store(self.workspace) as store:
            store.db.execute(
                "INSERT INTO measurements VALUES (?,?,?,?,?)",
                ("compression-bad", plan["id"], "P000001", now(), '{"format":"unknown"}'),
            )
            store.commit()
            with self.assertRaises(Problem) as caught:
                analytics.estimates(store, plan["id"])
            self.assertEqual(caught.exception.code, "MEASUREMENT")

    def test_measurement_boundary_rejects_invalid_bytes(self):
        measured = analytics.CompressionMeasurement(
            "a" * 64, "gzip", 6, "logical-files-v1", "text", 100, 10240, 50
        )
        for field, value in (
            ("encoded_bytes", True),
            ("tar_bytes", 0),
            ("level", 20),
            ("artifact_sha256", "not-a-digest"),
        ):
            with self.assertRaises(Problem):
                analytics.CompressionMeasurement(**{**asdict(measured), field: value})

    def test_calibration_cleanup_error_does_not_replace_verification_failure(self):
        _, built = self.compressed_build()
        with Store(self.workspace) as store:
            connection = store.db
            proxy = mock.Mock(wraps=connection)

            def execute(sql, *args):
                if sql.startswith("ROLLBACK TO"):
                    raise sqlite3.OperationalError("injected rollback failure")
                return connection.execute(sql, *args)

            proxy.execute.side_effect = execute
            store.db = proxy
            try:
                with mock.patch.object(
                    recovery,
                    "verify_package",
                    side_effect=ValueError("injected original verification failure"),
                ):
                    with self.assertRaisesRegex(
                        ValueError, "original verification failure"
                    ) as caught:
                        analytics.record_build_measurements(store, built["path"])
                self.assertIn("rollback failure", caught.exception.calibration_cleanup_error)
            finally:
                store.db = connection
                connection.rollback()

    def test_duplicate_index_setup_failure_closes_the_owned_scratch_context(self):
        self.file("A/file", b"same")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        scratch = mock.MagicMock()
        scratch.__exit__.return_value = False
        scratch.__enter__.return_value.execute.side_effect = sqlite3.OperationalError("disk full")
        with Store(self.workspace) as store, mock.patch.object(
            recovery, "temporary_database", return_value=scratch
        ):
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk full"):
                analytics.duplicates(store, plan["id"])
        scratch.__exit__.assert_called_once()

    def test_duplicate_report_honors_cancellation_before_returning_success(self):
        self.file("A/file", b"same")
        self.file("B/file", b"same")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        progress = Progress()
        progress.cancelled.set()
        with Store(self.workspace) as store:
            with self.assertRaises(Problem) as caught:
                analytics.duplicates(store, plan["id"], progress=progress)
        self.assertEqual(caught.exception.code, "CANCELLED")

    def test_duplicate_hash_coverage_is_explicit_for_unhashed_observations(self):
        self.file("A/file.txt", b"duplicate")
        self.file("B/file.txt", b"duplicate")
        plan = self.plan()
        with Store(self.workspace) as store:
            result = analytics.duplicates(store, plan["id"])
        self.assertEqual(
            result["coverage"],
            {"files": 2, "hashed_files": 0, "missing_hashes": 2, "complete": False},
        )
        self.assertEqual(result["groups"], [])
        self.assertFalse(result["membership_changed"])

    def test_duplicate_order_and_total_distinguish_two_bytes_above_signed_range(self):
        for n in range(6):
            self.file(str(n), b"data")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        with Store(self.workspace) as store:
            with analytics.membership.recorded_hashes(store, plan["id"]) as rows:
                observations = [
                    dict(row, size=(1 << 62) + i // 3, sha256=str(i // 3) * 64)
                    for i, row in enumerate(rows)
                ]
            with mock.patch.object(
                analytics.membership, "recorded_hashes", return_value=nullcontext(observations)
            ):
                report = analytics.duplicates(store, plan["id"], limit=1)
        self.assertEqual(report["total"], 2)
        self.assertEqual(report["groups"][0]["sha256"], "1" * 64)
        self.assertEqual(report["groups"][0]["redundant_logical_bytes"], (1 << 63) + 2)
        self.assertEqual(report["redundant_logical_bytes"], (1 << 64) + 2)
        self.assertIs(type(report["redundant_logical_bytes"]), int)

    def test_duplicate_report_uses_observations_after_source_changes(self):
        first = self.file("A/file.txt", b"duplicate")
        self.file("B/file.txt", b"duplicate")
        self.file("C/other.txt", b"other")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        first.write_bytes(b"changed")
        with Store(self.workspace) as store:
            before = list(
                store.db.execute("SELECT * FROM owned_members WHERE plan_id=?", (plan["id"],))
            )
            result = analytics.duplicates(store, plan["id"], member_limit=1)
            self.assertEqual(
                before,
                list(
                    store.db.execute("SELECT * FROM owned_members WHERE plan_id=?", (plan["id"],))
                ),
            )
        self.assertEqual(result["coverage"]["hashed_files"], 3)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["groups"][0]["package_count"], 2)
        self.assertEqual(result["groups"][0]["members_omitted"], 1)
        self.assertFalse(result["source_currently_verified"])
        self.assertEqual(result["redundant_logical_bytes"], len(b"duplicate"))

    def test_duplicate_manifest_fallback_needs_no_source_or_payload_read(self):
        self.file("A/file.txt", b"duplicate")
        self.file("B/file.txt", b"duplicate")
        plan = self.plan()
        built = self.build(plan)
        with Store(self.workspace) as store:
            with mock.patch.object(
                recovery, "verify_package", side_effect=AssertionError("payload")
            ):
                result = analytics.duplicates(store, plan["id"], bundle=built["path"])
        self.assertEqual(result["total"], 1)
        self.assertTrue(result["coverage"]["complete"])
        self.assertFalse(result["payload_verified"])

    def test_duplicate_groups_are_paged_and_empty_files_have_no_byte_savings(self):
        for name in ("A/empty", "B/empty"):
            self.file(name, b"")
        for name in ("A/text", "B/text"):
            self.file(name, b"text")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        with Store(self.workspace) as store:
            first = analytics.duplicates(store, plan["id"], limit=1)
            second = analytics.duplicates(store, plan["id"], limit=1, offset=1)
        self.assertEqual(first["total"], 2)
        self.assertEqual(len(first["groups"]), 1)
        self.assertEqual(second["groups"][0]["size"], 0)
        self.assertEqual(second["groups"][0]["redundant_logical_bytes"], 0)

    def test_duplicate_manifest_from_another_plan_is_rejected(self):
        self.file("A/text", b"text")
        original = self.plan()
        built = self.build(original)
        future = self.plan()
        with Store(self.workspace) as store:
            with self.assertRaises(Problem) as caught:
                analytics.duplicates(store, future["id"], bundle=built["path"])
            self.assertEqual(caught.exception.code, "DUPLICATE_PLAN")


class ReviewAndSearchTests(Fixture):
    def test_review_exports_json_and_html_without_replacing_existing_files(self):
        self.file("Project/file.txt", b"data")
        plan = self.plan()
        with Store(self.workspace) as store:
            output = self.base / "review.json"
            exported = review.export_review(store, plan["id"], str(output))
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(exported["review_sha256"], report["review_sha256"])
            html = self.base / "review.html"
            review.export_review(store, plan["id"], str(html), format="html")
            self.assertIn("Archivist plan review", html.read_text())
            before = output.read_bytes()
            with self.assertRaises(Problem):
                review.export_review(store, plan["id"], str(output))
            self.assertEqual(output.read_bytes(), before)

    def test_shared_application_exports_review_and_records_build_calibration(self):
        self.file("Project/file.txt", b"repeat" * 20000)
        plan = self.plan(codec="gzip", level=6)
        built = self.build(plan)
        self.assertIn("recorded", built["compression_measurements"])
        result = self.app.call("plan_review", {"plan_id": plan["id"]})
        self.assertTrue(any(row["estimate"]["basis"] == "CALIBRATED" for row in result["packages"]))
        output = self.base / "app-review.json"
        exported = approved_call(
            self.app, "export_review", {"plan_id": plan["id"], "output": str(output)}
        )
        self.assertEqual(Path(exported["path"]), no_links(output))

    def test_review_export_rejects_source_workspace_and_bundle_overlap(self):
        self.file("Project/file.txt", b"data")
        plan = self.plan()
        built = self.build(plan)
        with Store(self.workspace) as store:
            for output in (
                self.source / "review.json",
                self.workspace / "review.json",
                Path(built["path"]) / "review.json",
            ):
                with self.assertRaises(Problem) as caught:
                    review.export_review(store, plan["id"], str(output), bundle=built["path"])
                self.assertEqual(caught.exception.code, "REVIEW_OVERLAP")
                self.assertFalse(output.exists())

    def test_review_publication_race_retains_competing_file_and_reports_partial(self):
        self.file("Project/file.txt", b"data")
        plan = self.plan()
        output = self.base / "review.json"
        real = recovery.publish_new

        def compete(partial, final):
            Path(final).write_bytes(b"competing file")
            return real(partial, final)

        with Store(self.workspace) as store, mock.patch.object(
            recovery, "publish_new", side_effect=compete
        ):
            with self.assertRaises(Problem) as caught:
                review.export_review(store, plan["id"], str(output))
        self.assertEqual(caught.exception.code, "REVIEW_PUBLICATION")
        self.assertEqual(output.read_bytes(), b"competing file")
        self.assertTrue(Path(caught.exception.detail["partial"]).is_file())

    def test_review_charges_only_metadata_for_the_visible_sources(self):
        self.file("Project/data", b"x")
        first = self.scan()["snapshot_id"]
        plan = self.plan(first)
        other = self.scan()["snapshot_id"]
        with Store(self.workspace) as store:
            seed = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND kind='directories'", (plan["id"],)
            )
            store.db.executemany(
                "INSERT INTO packages ("
                + ",".join(seed)
                + ") VALUES ("
                + ",".join(":" + key for key in seed)
                + ")",
                (
                    dict(seed, snapshot_id=other, logical_id=f"other-{i}", id=f"P{i:06d}")
                    for i in range(100, 1101)
                ),
            )
            local = review.plan_review(store, plan["id"], limit=2)
            self.assertTrue(local["page_selection"]["complete"])
            self.assertEqual(
                set(local["page_selection"]["packages"]), {p["id"] for p in local["packages"]}
            )
            store.db.execute(
                "UPDATE packages SET snapshot_id=? WHERE snapshot_id=?", (first, other)
            )
            with mock.patch.object(resources, "window", return_value=resources.Window(64_000_000)):
                full = review.plan_review(store, plan["id"], limit=2)
            selection = full["page_selection"]
            self.assertTrue(selection["complete"])
            self.assertEqual(len(selection["packages"]), 1003)
            self.assertEqual(full["recovery_commands"]["verify_argv"].count("--package"), 1003)
            with mock.patch.object(resources, "window", return_value=resources.Window(0)):
                constrained = review.plan_review(store, plan["id"], limit=2)
            selection = constrained["page_selection"]
            self.assertFalse(selection["complete"])
            self.assertEqual(selection["packages_omitted"], 1001)
            self.assertIn("omitted 1001 directory packages", review.render_html(constrained))
            self.assertNotIn("restore_argv", constrained["recovery_commands"])
            store.db.rollback()

    def test_review_is_bounded_and_contains_explicit_current_review_limits(self):
        for index in range(4):
            self.file("Project-" + str(index) + "/a.txt", b"x")
        plan = self.plan()
        with Store(self.workspace) as store:
            result = review.plan_review(
                store, plan["id"], limit=2, media=[{"id": "disk", "capacity": 10000000}]
            )
        self.assertEqual(len(result["packages"]), 2)
        self.assertGreater(result["packages_omitted"], 0)
        self.assertFalse(result["execution_approved"])
        self.assertFalse(result["payload_verified"])
        self.assertFalse(result["media"][0]["selection_complete"])
        self.assertFalse(result["media"][0]["recovery_commands"]["available"])
        claimed = result.pop("review_sha256")
        self.assertEqual(claimed, digest(result))

    def test_offline_review_does_not_read_live_sources(self):
        source = self.file("Project/file.txt", b"preserve")
        plan = self.plan()
        source.unlink()
        with Store(self.workspace) as store:
            with mock.patch.object(
                recovery, "verify_package", side_effect=AssertionError("payload")
            ):
                result = review.plan_review(store, plan["id"])
        self.assertEqual(result["plan"]["id"], plan["id"])
        self.assertFalse(result["recovery_commands"]["available"])
        self.assertFalse(result["recovery_commands"]["runnable"])
        self.assertIn("--scratch", result["recovery_commands"]["verify_argv"])
        self.assertIn("--package", result["recovery_commands"]["restore_argv"])

    def test_review_html_escapes_labels_and_folders_and_embeds_no_script(self):
        self.file("Project/file.txt")
        snapshot = self.scan()["snapshot_id"]
        plan = approved_call(
            self.app, "plan", {"snapshots": [snapshot], "label": "<script>alert(1)</script>"}
        )
        with Store(self.workspace) as store:
            document = review.render_html(review.plan_review(store, plan["id"]))
        self.assertNotIn("<script", document)
        self.assertIn("&lt;script&gt;", document)
        self.assertIn("Content-Security-Policy", document)

    def test_recovery_filters_report_whole_package_expansion(self):
        self.file("Project/small.txt", b"small")
        self.file("Project/large.txt", b"x" * 100)
        built = self.build()
        result = catalogue.find_members(
            built["path"], "Project", kind="file", min_bytes=50, max_bytes=100
        )
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0]["path"].rsplit("/", 1)[1], "large.txt")
        summary = result["selection_summary"]
        self.assertEqual(summary["matched_files"], 1)
        self.assertGreater(summary["whole_package_members"], summary["matched_members"])
        self.assertEqual(summary["whole_package_logical_bytes"], 105)
        self.assertFalse(result["payload_verified"])

    def test_recovery_package_filter_does_not_change_metadata_dependency_closure(self):
        self.file("A/file.txt", b"a")
        self.file("B/file.txt", b"b")
        built = self.build()
        all_rows = catalogue.find_members(built["path"], "file.txt")
        selected = [all_rows["matched_package_ids"][0]]
        result = catalogue.find_members(built["path"], "", kind="file", package_ids=selected)
        self.assertEqual(result["matched_package_ids"], selected)
        self.assertTrue(result["metadata_package_ids"])
        self.assertEqual(result["metadata_completeness"], "complete")

    def test_recovery_filters_reject_malformed_boundaries_and_unknown_packages(self):
        self.file("file.txt", b"a")
        built = self.build()
        for filters in (
            {"min_bytes": True},
            {"min_bytes": 2, "max_bytes": 1},
            {"package_ids": ["P999999"]},
            {"kind": "symlink"},
        ):
            with self.assertRaises(Problem):
                catalogue.find_members(built["path"], "file.txt", **filters)

    def test_recovery_dependency_diagnostics_identify_unavailable_zstd(self):
        self.file("file.txt", b"a")
        built = self.build()
        real = recovery.validate_receipt

        def pretend_zstd(*args, **kwargs):
            receipt, payload, manifest = real(*args, **kwargs)
            return {**receipt, "codec": "zstd"}, payload, manifest

        with mock.patch.object(
            recovery, "validate_receipt", side_effect=pretend_zstd
        ), mock.patch.object(catalogue.shutil, "which", return_value=None):
            result = catalogue.find_members(built["path"], "file.txt")
        self.assertEqual(result["selection_summary"]["missing_tools"], ["zstd"])
