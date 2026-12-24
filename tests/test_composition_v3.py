"""Population forecasts must survive sparse caches and heavily skewed media."""

import unittest

from approval_helpers import approved_call
from archivist import composition
from test_core import Fixture


class Distribution(unittest.TestCase):
    def test_sample_lists_exact_ties_and_includes_only_the_two_percent_window(self):
        from archivist.sampling import _recommend

        def result(level, size, seconds):
            return dict(
                codec="bzip2",
                level=level,
                forecast_encoded_bytes=size,
                encode_seconds=seconds,
                decode_seconds=0.001,
            )

        trials = [
            result(3, 10201, 0.01),
            result(7, 10200, 0.02),
            result(1, 10000, 0.10),
            result(9, 10000, 0.05),
        ]
        for rows in (trials, trials[::-1]):
            pick = _recommend(rows)
            self.assertEqual(pick["level"], 7)
            self.assertEqual(pick["minimum_ties"], 2)
            self.assertIn("2 settings tie", pick["criterion"])
            self.assertCountEqual([r["level"] for r in pick["within_two_percent"]], [7, 1, 9])
            self.assertEqual(pick["within_two_percent"][-1]["forecast_encoded_bytes"], 10200)
        only = _recommend([trials[-1]])
        self.assertEqual(only["minimum_ties"], 1)
        self.assertNotIn("settings tie", only["criterion"])

    def test_growth_evidence_is_bounded_and_requires_similar_halves(self):
        from archivist.util import Problem

        group = dict(bytes=655360, files=1)
        trial = dict(
            input_bytes=65536, encoded_payload_bytes=9000, files=1, half_payload_bytes=[8000, 8000]
        )
        self.assertEqual(composition.growth_saving(group, trial, "xz"), 63000)
        for halves in ([2000, 8400], [4800, 4800]):
            self.assertEqual(
                composition.growth_saving(group, dict(trial, half_payload_bytes=halves), "xz"), 0
            )
        for change in ({"files": 2}, {"half_payload_bytes": [1]}, {"half_payload_bytes": [0, 0]}):
            with self.assertRaises(Problem):
                composition.growth_saving(group, {**trial, **change}, "xz")

    def test_member_startup_applies_only_to_linked_equal_sized_records(self):
        from archivist.util import Problem

        group = dict(files=16, bytes=16 * 8192)
        trial = dict(files=4, input_bytes=32768, framed_bytes=12000, prefix_bytes=10000)
        self.assertEqual(composition.member_saving(group, trial, "xz", 3), 24000)
        self.assertEqual(composition.member_saving(group, trial, "bzip2", 1), 16000)
        for prefix in (6000, 12000):
            item = dict(trial, prefix_bytes=prefix)
            self.assertEqual(composition.member_saving(group, item, "gzip", 5), 0)
        for codec, change in [
            ("7z-lzma2", {}),
            ("zip-deflate", {}),
            ("xz", {"files": 0}),
            ("xz", {"input_bytes": 32767}),
            ("xz", {"prefix_bytes": -1}),
        ]:
            with self.assertRaises(Problem):
                composition.member_saving(group, dict(trial, **change), codec, 3)

    def test_period_requires_all_original_offsets_and_respects_the_diagnostic_budget(self):
        import hashlib
        from archivist import sampling

        tile = hashlib.shake_256(b"pattern").digest(6163)
        source = tile * 230
        regions = composition._regions(len(source), 98304)
        observed = b"".join(source[i : i + n] for i, n in regions)
        self.assertEqual(sampling._period(observed, regions), tile)
        changed = bytearray(observed)
        changed[-1] ^= 1
        self.assertIsNone(sampling._period(changed, regions))
        self.assertIsNone(sampling._period(observed, [(0, len(observed))]))
        for codec in ("bzip2", "gzip", "zip-deflate"):
            for level in range(1, 10):
                for size in (32769, 262144, 513 * 1024, 999999, 10**12):
                    lengths = composition.repeat_lengths(size, codec, level)
                    self.assertTrue(0 < sum(lengths) <= 1048576)

    def test_deflate_rejects_weak_overlap_and_invalid_periodic_costs(self):
        from archivist.util import Problem

        group = dict(bytes=1703936, files=1)
        trial = dict(input_bytes=98304, encoded_payload_bytes=37624, files=1)
        for codec in ("gzip", "zip-deflate"):
            evidence = dict(trial, half_payload_bytes=[28950, 28953])
            # Gaps can bring distant matches within Deflate's finite window.
            self.assertEqual(composition.growth_saving(group, evidence, codec), 0)
            for costs in ([0, 100], [4000], [1, 10**12]):
                with self.assertRaises(Problem):
                    composition.growth_saving(
                        group, dict(trial, repeat_costs=costs, period_bytes=3), codec
                    )

    def test_extreme_weights_cover_every_band_and_fill_budget(self):
        weights = {0: 10**15, **{i: 1 for i in range(1, 15)}}
        shares = composition._shares(weights, dict.fromkeys(weights, 48), 48)
        self.assertEqual(sum(shares.values()), 48)
        self.assertGreaterEqual(min(shares.values()), 1)
        self.assertEqual(composition._shares(weights, weights, 10**17), weights)
        self.assertEqual(composition._shares({1: 100, 2: 1}, {1: 3, 2: 20}, 17), {1: 3, 2: 14})

    def test_certainty_selection_reconciles_multiple_dominant_files_and_a_single_slot(self):
        key = "unknown/large"
        sizes = [10**12, 10**10] + [2**20] * 90
        groups = {}
        uniform, largest = [], []
        for node, size in enumerate(sizes):
            composition.include(groups, size, "unknown", None, "object")
            composition._retain(uniform, (node, node, size))
            composition._retain(largest, (size, node))
        self.assertEqual(len(uniform), composition.MAX_FILES)
        self.assertEqual(len(largest), composition.MAX_FILES)
        candidates = {key: (uniform, largest)}
        original = composition.describe(groups)
        single = composition._choose(dict(groups), candidates, {key: 1})
        self.assertEqual(single[key], {0: sizes[0]})
        chosen = composition._choose(groups, candidates, {key: 5})
        self.assertEqual(chosen[key + composition.LARGEST], {0: sizes[0], 1: sizes[1]})
        self.assertEqual(len(chosen[key]), 3)
        self.assertFalse(set(chosen[key]).intersection(chosen[key + composition.LARGEST]))
        sampled = composition.describe(groups)
        self.assertTrue(composition.same_population(sampled, original))
        for field in ("padding", "bytes", "files"):
            groups[key][field] += 1
            self.assertFalse(composition.same_population(sampled, original))
            groups[key][field] -= 1
        del sampled["groups"][key]
        self.assertFalse(composition.same_population(sampled, original))

    def test_spread_windows_cover_interiors_with_no_extra_reads(self):
        for count in range(24576, 24590):
            for size, probes in ((count + 1, 1), (count + 64, 1), (count + 65, 3), (count * 50, 6)):
                offsets = composition._regions(size, count)
                self.assertEqual(sum(n for _, n in offsets), count)
                self.assertEqual(len(offsets), probes)
                if probes > 1:
                    self.assertEqual(sum(offsets[-1]), size)
                    if probes == 3:
                        self.assertTrue(any(p <= size // 2 < p + n for p, n in offsets))
                for (start, n), (next_start, _) in zip(offsets, offsets[1:]):
                    self.assertLessEqual(start + n, next_start)

    def test_large_partial_reads_keep_edges_budget_and_order_at_all_cutovers(self):
        minimum = 16 * 1024**2
        self.assertEqual(len(composition._regions(2 * minimum, minimum - 1)), 6)
        for count in (minimum, minimum + 1, 23000003, 32 << 20, 64 << 20):
            for size, probes in (
                (count * 4 + 1, 6),
                (count * 4, 42),
                (count * 2 + 1, 42),
                (count * 2, 42),
                (count * 2 - 1, 42),
                (count * 10 // 9 + 1, 42),
                (count * 10 // 9, 7),
            ):
                with self.subTest(count=count, size=size):
                    spans = composition._regions(size, count)
                    self.assertEqual(spans, composition._regions(size, count))
                    self.assertEqual(len(spans), probes)
                    self.assertEqual(spans[0][0], 0)
                    self.assertEqual(sum(n for _, n in spans), count)
                    self.assertEqual(sum(spans[-1]), size)
                    end = 0
                    for offset, length in spans:
                        self.assertGreaterEqual(offset, end)
                        self.assertGreaterEqual(length, 4096)
                        end = offset + length

    def test_partial_regions_do_not_lock_to_the_number_of_gaps(self):
        # Count coverage analytically for a one-third occupied repeating
        # record. Vary its phase, including records aligned with the edges.
        for mib, read in ((27, 17), (47, 24), (68, 19)):
            size, count = mib << 20, read << 20
            spans = composition._regions(size, count)
            for repeats in (40, 41):
                for phase in range(97):

                    def prefix(position):
                        cycles, fraction = divmod(position * repeats * 97 + size * phase, size * 97)
                        return cycles * size * 97 + min(3 * fraction, size * 97)

                    sampled = sum(prefix(start + n) - prefix(start) for start, n in spans)
                    expected = count * repeats * 97
                    self.assertLess(abs(sampled - expected) * 10, 4 * expected)

    def test_dense_windows_keep_the_tail_even_for_small_members(self):
        self.assertEqual(composition._regions(1000, 990), [(0, 990)])
        self.assertEqual(sum(composition._regions(1000, 989)[-1]), 1000)
        for size, probes in ((32768, 3), (1024**2, 7)):
            budget = size * 91 // 100
            regions = composition._regions(size, budget)
            self.assertEqual(len(regions), probes)
            self.assertEqual(sum(n for _, n in regions), budget)
            for point in (0, size // 2, size - 1):
                self.assertTrue(any(start <= point < start + n for start, n in regions))

    def test_dense_reads_bound_every_unobserved_gap_and_keep_minimum_runs(self):
        minimum = 7 * 32768
        for count in (minimum, minimum + 1, minimum + 53, 1 << 20, 64 << 20):
            for omitted in (65, 4096, count // 9):
                regions = composition._regions(count + omitted, count)
                self.assertEqual(len(regions), 7)
                self.assertEqual(sum(n for _, n in regions), count)
                end = 0
                for start, amount in regions:
                    self.assertGreaterEqual(amount, 32768)
                    self.assertLessEqual(end, start)
                    self.assertLessEqual(start - end, (omitted + 5) // 6)
                    end = start + amount
                self.assertEqual(end, count + omitted)
        self.assertEqual(len(composition._regions(minimum + 4095, minimum - 1)), 3)
        self.assertEqual(len(composition._regions(minimum + minimum // 9 + 1, minimum)), 6)

    def test_region_boundaries(self):
        for size in range(1, 80):
            for budget in range(1, size + 1):
                end = total = 0
                for start, length in composition._regions(size, budget):
                    self.assertGreaterEqual(start, end)
                    end = start + length
                    total += length
                self.assertEqual(total, budget)
                self.assertLessEqual(end, size)


class SampleMix(Fixture):
    def test_smaller_types_survive_a_wall_of_large_files_without_an_extension_cache(self):
        for i in range(60):
            self.file("media%02d.jpg" % i, b"m" * 70000)
        self.file("report.CSV", b"hello" * 80)
        self.file("compressed.ZIP", b"PK" * 40)
        self.file("opaque", b"q" * 20)
        self.file("empty.txt", b"")
        plan = self.plan(
            self.scan(cache_extensions=False)["snapshot_id"],
            target=6000000,
            maximum=7000000,
            codec="gzip",
        )
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=65536)
        a = self.app.call("preflight_sample", args)
        self.assertEqual(a, self.app.call("preflight_sample", args))
        self.assertEqual(a["read_bytes"], 65536)
        self.assertLessEqual(a["files"], 48)
        result = approved_call(self.app, "sample", args)
        self.assertEqual(result["population"], a["population"])
        self.assertEqual(result["sample_bytes"], a["read_bytes"])
        self.assertEqual(
            {p["band"] for p in result["positions"]},
            {"compressed/medium", "structured/small", "archive/small", "unknown/small"},
        )
        self.assertEqual(
            a["population"]["class_bytes"], {"compressed": 4200080, "text": 400, "unknown": 20}
        )

    def test_dominant_file_and_small_neighbours_have_separate_population_weights(self):
        import hashlib

        raw = hashlib.shake_256(b"single size band").digest(65536)
        self.file("0000.dat", raw[:61440])
        for i in range(154):
            self.file(f"{i + 1:04}.dat", bytes(384))
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=98304)
        reviewed = self.app.call("preflight_sample", args)
        self.assertEqual(reviewed["files"], 24)
        self.assertLessEqual(reviewed["read_bytes"], 98304)
        result = approved_call(self.app, "sample", args)
        self.assertEqual(result["population"], reviewed["population"])
        self.assertEqual(result["sample_bytes"], reviewed["read_bytes"])
        self.assertEqual(
            sorted((g["files"], g["bytes"]) for g in result["population"]["groups"].values()),
            [(1, 61440), (154, 154 * 384)],
        )
        choice = next(r for r in result["results"] if r["planned"])
        self.assertTrue(60000 < choice["forecast_encoded_bytes"] < 80000)
        self.source.rename(self.base / "offline")
        advice = self.app.call("estimates", {"plan_id": plan["id"]})
        row = next(item for item in advice["rows"] if item["package_id"] == "P000001")
        self.assertEqual(row["basis"], "SAMPLED")
        self.assertEqual(row["forecast_encoded_bytes"], choice["forecast_encoded_bytes"])

    def test_shortening_distant_repetitions_cannot_invent_gzip_dictionary_matches(self):
        import hashlib

        payload = hashlib.shake_256(b"repeated file").digest(32000)
        for i in range(8):
            self.file(str(i), payload)
        plan = self.plan(codec="gzip")
        result = approved_call(
            self.app, "sample", dict(plan_id=plan["id"], package_id="P000001", max_bytes=32768)
        )
        projected = next(r for r in result["results"] if r["planned"])
        self.assertGreater(projected["forecast_encoded_bytes"], 8 * len(payload) * 0.95)
        self.assertGreaterEqual(
            projected["no_further_savings_bytes"], projected["forecast_encoded_bytes"]
        )

    def test_tiny_budget_reads_exact_unbuffered_regions_once_across_all_recipes(self):
        from contextlib import contextmanager
        from unittest import mock
        from archivist import sampling

        self.file("test.bin", b"1234" * 100000)
        plan = self.plan(codec="gzip")
        observed = []
        original = sampling.regular_source

        @contextmanager
        def traced(*args, **kwargs):
            self.assertEqual(kwargs.get("buffering"), 0)
            with original(*args, **kwargs) as (reader, st):
                wrapper = mock.Mock(wraps=reader)

                def read(n):
                    observed.append((reader.tell(), n))
                    return reader.read(n)

                wrapper.read.side_effect = read
                yield wrapper, st

        with mock.patch.object(sampling, "regular_source", traced):
            report = approved_call(
                self.app, "sample", dict(plan_id=plan["id"], package_id="P000001", max_bytes=1024)
            )
        self.assertEqual(observed, [(p["offset"], p["bytes"]) for p in report["positions"]])
        self.assertEqual(sum(n for _, n in observed), 1024)
        self.assertGreater(len(report["results"]), 2)

    def test_zip_restarts_per_file_and_weights_by_population(self):
        self.file("data.txt", b"x" * 40000)
        self.file("data2.txt", b"x" * 40000)
        self.file("raw", bytes(range(256)) * 20)
        plan = self.plan(codec="zip-deflate")
        report = approved_call(
            self.app, "sample", dict(plan_id=plan["id"], package_id="P000001", max_bytes=40960)
        )
        self.assertTrue(
            all(item["roundtrip_sha256"] == report["sample_sha256"] for item in report["results"])
        )
        trial = next(item for item in report["results"] if item["planned"])
        self.assertEqual(trial["bands"]["text/small"]["files"], 2)
        self.assertLess(
            sum(g["encoded_payload_bytes"] for g in trial["bands"].values()), trial["output_bytes"]
        )
        best = report["recommendation"]
        self.assertLessEqual(
            best["forecast_encoded_bytes"] * 100,
            min(item["forecast_encoded_bytes"] for item in report["results"]) * 102,
        )
        projection = composition.project(
            {
                "groups": {
                    "text/small": {"files": 10, "bytes": 1000},
                    "unknown/large": {"files": 1, "bytes": 10**7},
                }
            },
            "gzip",
            "pax",
            {
                "text/small": {"input_bytes": 1000, "encoded_payload_bytes": 10},
                "unknown/large": {"input_bytes": 1000, "encoded_payload_bytes": 1000},
            },
        )
        self.assertEqual(projection["projected_data_bytes"], 10**7 + 10)


class PlanAdvice(Fixture):
    def estimate(self, plan, **kwargs):
        result = self.app.call("estimates", {"plan_id": plan["id"], **kwargs})
        return next(row for row in result["rows"] if row["package_id"] == "P000001")

    def test_stored_layout_matches_unicode_names_sizes_and_empty_stream_maps_offline(self):
        from archivist import recovery

        for i, size in enumerate([0] * 9 + [1, 127, 128, 16383, 16384, 80000]):
            self.file(f"資料/film-{i:02}-🎬.bin", b"x" * size)
        self.file("Empty/nothing", b"")
        snapshot = self.scan(cache_extensions=False)["snapshot_id"]
        for codec in ("zip-store", "7z-copy"):
            with self.subTest(codec=codec):
                plan = self.plan(snapshot, codec=codec, minimum=0)
                args = {"plan_id": plan["id"]}
                unplugged = self.source.rename(self.base / "offline")
                estimate = self.app.call("estimates", args)["rows"]
                forecast = self.app.call("forecast", args)["compression"]
                unplugged.rename(self.source)
                data = {r["package_id"]: r for r in estimate if r["codec"] == codec}
                self.assertEqual(forecast["evidence"]["recorded"], len(data))
                self.assertEqual(len(data), 2)
                pid = max(data, key=lambda k: data[k]["forecast_encoded_bytes"])
                trial = approved_call(
                    self.app, "sample", dict(args, package_id=pid, planned=True, max_bytes=32768)
                )
                self.assertFalse(trial["whole"])
                self.assertEqual(
                    trial["results"][0]["forecast_encoded_bytes"],
                    data[pid]["forecast_encoded_bytes"],
                )
                after = self.app.call("forecast", args)["compression"]
                self.assertEqual(
                    after["archive_projection_bytes"], forecast["archive_projection_bytes"]
                )
                self.assertEqual(after["archive_budget_bytes"], forecast["archive_budget_bytes"])
                built = self.build(plan, output=str(self.base / codec))
                root, _, refs = recovery.inspect(built["path"])
                for ref in refs:
                    key = ref["package_id"]
                    if key in data:
                        row = data[key]
                        actual = recovery.validate_receipt(root, ref)[1].stat().st_size
                        self.assertEqual(row["basis"], "RECORDED")
                        self.assertEqual(row["forecast_encoded_bytes"], actual)
                        self.assertFalse(row["capacity_guarantee"])
                for row in self.app.call("estimates", args)["rows"]:
                    if row["package_id"] in data:
                        self.assertTrue(row["exact_observation"])
                        self.assertEqual(row["forecast_check"]["actual_minus_projected_bytes"], 0)

    def test_zip64_local_central_and_end_records_follow_the_writer(self):
        import io
        from unittest import mock
        import zipfile
        from archivist import artifacts, membership
        from archivist.progress import Progress
        from archivist.store import Store

        for index, size in enumerate((0, 950, 960, 1000, 1001)):
            self.file("file-%d" % index, b"x" * size)
        plan = self.plan(codec="zip-store")
        with Store(self.workspace) as store:
            package = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],)
            )
            for threshold, count in ((1000, 100), (100000, 4), (100000, 5)):
                with self.subTest(threshold=threshold, count=count), mock.patch.object(
                    zipfile, "ZIP64_LIMIT", threshold
                ), mock.patch.object(zipfile, "ZIP_FILECOUNT_LIMIT", count):
                    raw = io.BytesIO()
                    with zipfile.ZipFile(raw, "w", allowZip64=True) as archive, membership.ordered(
                        store, plan["id"], package["id"]
                    ) as rows:
                        for item in rows:
                            name = "disk/" + store.observed_path(item)
                            data = io.BytesIO(b"x" * item["size"])
                            reader = artifacts.HashReader(data, Progress(), name)
                            artifacts._zip_file(archive, package, dict(item, name=name), reader)
                    _, estimate = composition.stored_layout(
                        store, package, "disk", "zip-store", Progress()
                    )
                    self.assertEqual(estimate["forecast_encoded_bytes"], len(raw.getvalue()))

    def test_reviewed_whole_records_share_only_tar_history_and_replay_offline(self):
        import hashlib

        common = hashlib.shake_256(b"common").digest(6824)
        for i in range(36):
            tail = hashlib.shake_256(str(i).encode()).digest(1368)
            self.file(f"sheet-{i:03}.bin", common + tail)
        snapshot = self.scan()["snapshot_id"]
        for codec in ("gzip", "xz", "zip-deflate", "7z-lzma2"):
            with self.subTest(codec=codec):
                plan = self.plan(snapshot, codec=codec)
                args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=65536, planned=True)
                review = self.app.call("preflight_sample", args)
                report = approved_call(self.app, "sample", args)
                self.assertEqual(review["read_bytes"], report["sample_bytes"])
                self.assertEqual(report["sample_bytes"], args["max_bytes"])
                item = report["results"][0]
                band = next(iter(item["bands"].values()))
                if codec in ("zip-deflate", "7z-lzma2"):
                    self.assertEqual(report["sampled_files"], 16)
                    self.assertNotIn("prefix_bytes", band)
                    continue
                self.assertEqual(len(report["positions"]), 8)
                self.assertTrue(
                    all(s["offset"] == 0 and s["bytes"] == 8192 for s in report["positions"])
                )
                self.assertIn("prefix_bytes", band)
                self.assertGreater(item["shared_history_adjustment_bytes"], 0)
                unplugged = self.source.rename(self.base / "unplugged")
                advice = self.estimate(plan)
                self.assertEqual(advice["basis"], "SAMPLED")
                self.assertEqual(advice["forecast_encoded_bytes"], item["forecast_encoded_bytes"])
                self.assertFalse(advice["capacity_guarantee"])
                unplugged.rename(self.source)
                self.build(plan, output=str(self.base / codec))
                actual = self.estimate(plan)["forecast_encoded_bytes"]
                self.assertLess(
                    abs(item["forecast_encoded_bytes"] - actual),
                    abs(item["linear_forecast_bytes"] - actual),
                )

    def test_record_selection_preserves_near_complete_order_and_rejects_different_edges(self):
        for i in range(16):
            self.file(f"f-{i}.dat", bytes([i]) * 8192)
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True)
        partial = approved_call(self.app, "sample", dict(args, max_bytes=65536))
        band = next(iter(partial["results"][0]["bands"].values()))
        self.assertNotIn("prefix_bytes", band)
        almost = approved_call(self.app, "sample", dict(args, max_bytes=16 * 8192 - 1))
        self.assertEqual(almost["sampled_files"], 16)
        self.assertEqual(almost["results"][0]["projection_method"], "sampled_tar")

    def test_periodic_models_keep_original_evidence_and_improve_over_the_straight_ratio(self):
        import hashlib
        from archivist import recovery

        tile = hashlib.shake_256(b"recorded patterns").digest(7163)
        data = tile * 203
        self.file("sample.bin", data)
        snapshot = self.scan()["snapshot_id"]
        for codec in ("gzip", "zip-deflate", "bzip2"):
            with self.subTest(codec=codec):
                plan = self.plan(snapshot, codec=codec)
                args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=98304, planned=True)
                report = approved_call(self.app, "sample", args)
                self.assertEqual(report["sample_bytes"], 98304)
                observed = b"".join(
                    data[r["offset"] : r["offset"] + r["bytes"]] for r in report["positions"]
                )
                measured = report["results"][0]
                self.assertEqual(measured["roundtrip_sha256"], hashlib.sha256(observed).hexdigest())
                band = next(iter(measured["bands"].values()))
                self.assertEqual(band["period_bytes"], len(tile))
                self.assertLessEqual(
                    sum(composition.repeat_lengths(len(data), codec, measured["level"])), 1048576
                )
                unplugged = self.source.rename(self.base / "offline")
                expected = self.estimate(plan)
                self.assertEqual(
                    measured["forecast_encoded_bytes"], expected["forecast_encoded_bytes"]
                )
                self.assertEqual(expected["basis"], "SAMPLED")
                unplugged.rename(self.source)
                built = self.build(plan, output=str(self.base / codec))
                root, _, refs = recovery.inspect(built["path"])
                item = next(r for r in refs if r["package_id"] == "P000001")
                actual = recovery.validate_receipt(root, item)[1].stat().st_size
                self.assertLess(
                    abs(measured["forecast_encoded_bytes"] - actual),
                    abs(measured["linear_forecast_bytes"] - actual),
                )

    def test_overlap_measures_a_single_sample_while_preserving_the_full_exposure(self):
        import hashlib

        data = hashlib.shake_256(b"shared input").digest(5971) * 301
        self.file("labels.bin", data)
        plan = self.plan(codec="7z-lzma2")
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=98304)
        review = self.app.call("preflight_sample", args)
        sample = approved_call(self.app, "sample", args)
        self.assertEqual(sample["sample_bytes"], review["read_bytes"])
        planned = next(m for m in sample["results"] if m["planned"])
        self.assertEqual(len(next(iter(planned["bands"].values()))["half_payload_bytes"]), 2)
        self.assertGreater(planned["shared_history_adjustment_bytes"], 0)
        self.assertGreater(planned["no_further_savings_bytes"], len(data) - sample["sample_bytes"])
        row = self.estimate(plan)
        self.assertEqual(row["forecast_encoded_bytes"], planned["forecast_encoded_bytes"])
        self.assertGreater(row["linear_forecast_bytes"], row["forecast_encoded_bytes"])
        self.build(plan)
        actual = self.estimate(plan)["forecast_encoded_bytes"]
        self.assertLess(
            abs(actual - row["forecast_encoded_bytes"]), abs(actual - row["linear_forecast_bytes"])
        )

    def test_first_build_records_projection_before_learning_and_reverification_never_rescores(self):
        from archivist import analytics
        from archivist.store import Store
        from archivist.util import Problem

        self.file("input.csv", b"first,second,third\n" * 3500)
        sid = self.scan()["snapshot_id"]
        for codec in ("zip-deflate", "7z-lzma2", "gzip"):
            with self.subTest(codec=codec):
                plan = self.plan(sid, codec=codec)
                if codec != "zip-deflate":
                    approved_call(
                        self.app,
                        "sample",
                        dict(plan_id=plan["id"], package_id="P000001", max_bytes=8192),
                    )
                projected = self.estimate(plan)
                self.assertNotIn("forecast_check", projected)
                build = self.build(plan, output=str(self.base / codec))
                measured = self.estimate(plan)
                check = measured["forecast_check"]
                self.assertEqual(check["basis"], projected["basis"])
                self.assertEqual(check["projected_bytes"], projected["forecast_encoded_bytes"])
                self.assertEqual(check["actual_bytes"], measured["forecast_encoded_bytes"])
                self.assertEqual(
                    check["actual_minus_projected_bytes"],
                    check["actual_bytes"] - check["projected_bytes"],
                )
                with Store(self.workspace) as store:
                    result = analytics.record_build_measurements(store, build["path"])
                    self.assertEqual(result["recorded"], 0)
                self.assertEqual(self.estimate(plan)["forecast_check"], check)
                with self.assertRaises(Problem):
                    analytics._validated_check(
                        {"forecast_check": dict(check, actual_bytes=-1)}, check["actual_bytes"]
                    )

    def test_offline_recipe_reuse_requires_unchanged_population_and_same_recipe(self):
        self.file("first.csv", b"line,1\n" * 10000)
        self.file("second.csv", b"line,2\n" * 10000)
        plan = self.plan(codec="gzip", level=5)
        args = {"plan_id": plan["id"], "package_id": "P000001"}
        report = approved_call(self.app, "sample", {**args, "trial": {"codec": "gzip", "level": 8}})
        self.source.rename(self.base / "offline")
        self.assertEqual(self.estimate(plan)["basis"], "SAMPLED")
        self.assertEqual(
            self.estimate(plan, preservation="posix-user-xattrs-v1")["basis"], "HEURISTIC"
        )
        for level, expected in ((8, "SAMPLED"), (9, "HEURISTIC")):
            revised = approved_call(
                self.app,
                "revise",
                dict(plan_id=plan["id"], codec_changes={"P000001": {"level": level}}),
            )
            row = self.estimate(revised)
            self.assertEqual(row["basis"], expected)
            if level == 8:
                self.assertEqual(row["sample_id"], report["id"])
                self.assertEqual(
                    row["forecast_encoded_bytes"],
                    next(r["forecast_encoded_bytes"] for r in report["results"] if r["trial"]),
                )
        first = self.app.call("members", args)["rows"][0]
        moved = approved_call(
            self.app, "revise", dict(plan_id=plan["id"], move={"node_ids": [first["id"]]})
        )
        self.assertEqual(self.estimate(moved)["basis"], "HEURISTIC")

    def test_misleading_sample_does_not_spend_unverified_savings(self):
        import hashlib

        data = bytearray(hashlib.shake_256(b"opaque fixture").digest(1500000))
        for start, amount in composition._regions(len(data), 3072):
            data[start : start + amount] = bytes(amount)
        self.file("misleading.txt", data)
        plan = self.plan(codec="gzip", level=6)
        args = {"plan_id": plan["id"]}

        def allocate(capacity, **kw):
            return self.app.call(
                "allocate", dict(**args, media=[{"id": "disk", "capacity": capacity}], **kw)
            )

        before = allocate(10**8)
        approved_call(self.app, "sample", dict(**args, package_id="P000001", max_bytes=3072))
        row = self.estimate(plan)
        self.assertEqual(row["basis"], "SAMPLED")
        self.assertFalse(row["capacity_guarantee"])
        self.assertLess(row["forecast_encoded_bytes"], len(data) // 10)
        self.assertGreater(row["no_further_savings_bytes"], len(data) * 0.95)
        after = allocate(10**8)
        self.assertEqual(before["package_footprints"], after["package_footprints"])
        too_small = after["media"][0]["used"] - len(data) // 2
        self.assertIn("P000001", allocate(too_small)["unallocated"])
        build = self.build(plan)
        measured = allocate(10**8, bundle=build["path"])
        actual = next(
            p["artifact_bytes"]
            for p in measured["package_footprints"]
            if p["package_id"] == "P000001"
        )
        self.assertGreater(actual, row["forecast_encoded_bytes"] * 10)
        self.assertGreaterEqual(row["estimated_artifact_bytes"], actual)
        self.assertEqual(self.estimate(plan)["forecast_encoded_bytes"], actual)
        self.assertIn("P000001", allocate(too_small, bundle=build["path"])["unallocated"])

    def test_zip_calibration_is_observation_specific_and_never_a_tar_ratio(self):
        self.file("a.csv", b"hello world\n" * 5000)
        plan = self.plan(codec="zip-deflate", level=7)
        built = self.build(plan)
        self.assertEqual(built["compression_measurements"]["verified_zip_packages"], 1)
        row = self.estimate(plan)
        self.assertTrue(row["exact_observation"])
        self.assertNotIn("weighted_ratio", row)
        self.assertEqual(
            self.estimate(self.plan(codec="zip-deflate", level=7))["basis"], "HEURISTIC"
        )


class CachedAdvice(Fixture):
    def test_offline_tar_projection_includes_directory_objects_without_spending_the_reserve(self):
        from contextlib import nullcontext
        from unittest import mock
        from archivist import recovery

        for i in range(70):
            self.file(f"folder-{i}/{'a' * 82}.txt", bytes(i * 17))
        sid = self.scan()["snapshot_id"]
        for dialect in ("pax", "gnu", "ustar"):
            with self.subTest(dialect=dialect):
                plan = self.plan(sid, minimum=1_000_000, tar_format=dialect)
                args = dict(plan_id=plan["id"])
                offline = self.source.rename(self.base / "offline")
                guard = (
                    mock.patch(
                        "archivist.membership.ordered",
                        side_effect=AssertionError("unexpected inventory replay"),
                    )
                    if dialect != "gnu"
                    else nullcontext()
                )
                with guard:
                    rows = self.app.call("estimates", args)["rows"]
                    forecast = self.app.call("forecast", args)["compression"]
                offline.rename(self.source)
                self.assertEqual(len(rows), 2)
                built = self.build(plan, output=str(self.base / dialect))
                root, _, refs = recovery.inspect(built["path"])
                actual = {
                    ref["package_id"]: recovery.validate_receipt(root, ref)[1].stat().st_size
                    for ref in refs
                }
                self.assertEqual(sum(actual.values()), forecast["archive_projection_bytes"])
                self.assertLess(
                    forecast["archive_projection_bytes"], forecast["archive_budget_bytes"]
                )
                for row in rows:
                    self.assertEqual(row["forecast_encoded_bytes"], actual[row["package_id"]])
                    self.assertFalse(row["capacity_guarantee"])
                    self.assertEqual(row["basis"], "HEURISTIC")

    def test_large_population_shared_by_recipe_revisions_with_fallback_for_older_plans(self):
        from unittest import mock
        from archivist.store import Store

        for index in range(70):
            self.file(f"part-{index}.log", b"m" * (index + 1))
        parent = self.plan(self.scan(cache_extensions=False)["snapshot_id"], codec="gzip")
        revised = approved_call(
            self.app,
            "revise",
            dict(plan_id=parent["id"], compression={"packages": "all", "level": 3}),
        )
        self.source.rename(self.base / "offline")

        def basis(plan):
            return self.app.call("estimates", {"plan_id": plan["id"]})["rows"][0]["data_basis"]

        with mock.patch(
            "archivist.membership.composition",
            side_effect=AssertionError("unexpected inventory replay"),
        ):
            expected = basis(parent)
            self.assertEqual(basis(revised), expected)
        self.assertEqual(expected["groups"]["structured/small"]["files"], 70)
        with Store(self.workspace) as store:
            self.assertEqual(
                store.db.execute("DELETE FROM measurements WHERE id GLOB 'mix1-*'").rowcount, 1
            )
            store.commit()
        self.assertEqual(basis(parent), expected)

    def test_tape_illustrations_are_offline_and_never_stack_compression(self):
        self.file("plain.csv", b"a" * 10001)
        self.file("data.zip", b"x" * 3000)
        self.file("mystery.what", b"?" * 1100)
        sid = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        for codec in ("none", "zip-store", "7z-copy", "gzip", "zip-deflate", "7z-lzma2"):
            plan = self.plan(sid, codec=codec)
            result = self.app.call("forecast", {"plan_id": plan["id"]})
            c = result["compression"]
            scenario = c["drive_scenarios"]
            self.assertFalse(scenario["measured"])
            self.assertFalse(scenario["affects_capacity"])
            base = c["archive_projection_bytes"]
            self.assertEqual(base, scenario["native_archive_bytes"])
            self.assertEqual(base, result["inputs"]["archive_bytes"])
            self.assertFalse(result["grants_approval"])
            if codec in ("none", "zip-store", "7z-copy"):
                self.assertEqual(
                    scenario["stored_payload_bytes"],
                    dict(text=10001, compressed=3000, unknown=1100),
                )
                self.assertEqual(scenario["software_compressed_input_bytes"], 0)
                self.assertEqual(scenario["text_only"][1], dict(ratio=2, archive_bytes=base - 5000))
            else:
                self.assertEqual(scenario["software_compressed_input_bytes"], 14101)
                self.assertEqual(scenario["text_only"], [])

    def test_full_plan_uses_every_page_and_separates_projection_from_staging(self):
        for i in range(103):
            self.file(f"p-{i}/data.log", b"row\n" * 700)
        plan = self.plan(codec="gzip")
        args = {"plan_id": plan["id"]}
        rows = self.app.call("estimates", dict(args, limit=1000))["rows"]
        self.assertGreater(len(rows), 100)
        cold = self.app.call("forecast", args)
        self.assertEqual(
            cold["compression"]["archive_projection_bytes"],
            sum(r["forecast_encoded_bytes"] for r in rows),
        )
        approved_call(self.app, "sample", dict(args, package_id="P000001"))
        self.source.rename(self.base / "offline")
        forecast = self.app.call("forecast", args)
        mix = forecast["compression"]
        self.assertEqual(mix["evidence"]["sampled"], 1)
        self.assertEqual(mix["evidence"]["assumed"], 102)
        self.assertEqual(mix["packages"], len(rows))
        self.assertLess(
            mix["archive_projection_bytes"], cold["compression"]["archive_projection_bytes"]
        )
        self.assertEqual(mix["archive_budget_bytes"], cold["compression"]["archive_budget_bytes"])
        self.assertEqual(
            mix["staging_allowance_bytes"], cold["compression"]["staging_allowance_bytes"]
        )
        self.assertGreater(mix["staging_allowance_bytes"], mix["archive_budget_bytes"])
