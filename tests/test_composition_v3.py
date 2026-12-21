"""Population forecasts must survive sparse caches and heavily skewed media."""

import unittest

from approval_helpers import approved_call
from archivist import composition
from test_core import Fixture


class Distribution(unittest.TestCase):
    def test_extreme_weights_cover_every_band_and_fill_budget(self):
        weights = {0: 10**15, **{i: 1 for i in range(1, 15)}}
        shares = composition._shares(weights, dict.fromkeys(weights, 48), 48)
        self.assertEqual(sum(shares.values()), 48)
        self.assertGreaterEqual(min(shares.values()), 1)
        self.assertEqual(composition._shares(weights, weights, 10**17), weights)
        self.assertEqual(composition._shares({1: 100, 2: 1}, {1: 3, 2: 20}, 17), {1: 3, 2: 14})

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
