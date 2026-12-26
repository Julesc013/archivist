"""Immutable offline recipe decisions and checked streaming encoders."""

from unittest import mock

from approval_helpers import approved_call
from archivist import compression
from test_core import Fixture


class Recipes(Fixture):
    def test_new_policy_defaults_zero_storage_and_invalid_levels(self):
        self.file("entry.bin")
        request = {"snapshots": [self.scan()["snapshot_id"]]}
        self.source.rename(self.base / "offline")
        for policy, expected in [
            ({}, ("zstd", 3)),
            ({"codec": "gzip"}, ("gzip", 6)),
            ({"codec": "zip-deflate"}, ("zip-deflate", 6)),
            ({"codec": "zip-deflate", "level": 0}, ("zip-store", 0)),
            ({"codec": "none"}, ("none", 0)),
            ({"level": 0}, ("none", 0)),
            ({"level": 22}, ("zstd", 22)),
        ]:
            review = self.app.call("preflight_plan", {**request, "policy": policy})
            resolved = review["arguments"]["policy"]
            self.assertEqual((resolved["codec"], resolved["level"]), expected)
        for codec, level in (
            ("gzip", 10),
            ("zip-deflate", 10),
            ("zstd", 23),
            ("zstd", True),
            ("zstd", -1),
        ):
            self.assert_problem(
                "CODEC_LEVEL" if level == 10 else "SETTINGS_VALUE",
                "preflight_plan",
                {**request, "policy": {"codec": codec, "level": level}},
            )
        self.assertEqual(self.app.call("status")["compression_profiles"], compression.PROFILES)

    def test_split_group_receives_requested_level_after_membership_is_known(self):
        for n in range(4):
            self.file(str(n), b"x" * 13000)
        plan = self.plan(target=27000, maximum=34000, codec="gzip", level=8)
        packages = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})["packages"]
        self.assertGreater(len(packages), 1)
        self.assertTrue(all((p["codec"], p["level"]) == ("gzip", 8) for p in packages))
        self.assertEqual(self.build(plan)["state"], "COMPLETE")

    def test_default_requires_provider_without_changing_members_or_recipe(self):
        self.file("photo.jpg")
        plan = approved_call(self.app, "plan", {"snapshots": [self.scan()["snapshot_id"]]})
        args = {"plan_id": plan["id"]}
        before = self.app.call("packages", args)["packages"]
        self.assertEqual(
            [(r["codec"], r["level"]) for r in before if r["kind"] == "data"], [("zstd", 3)]
        )
        with mock.patch("archivist.artifacts.shutil.which", return_value=None):
            self.assert_problem(
                "ZSTD_MISSING", "preflight_build", {**args, "output": str(self.base / "staged")}
            )
        self.assertEqual(before, self.app.call("packages", args)["packages"])
        self.assertFalse((self.base / "staged").exists())

    def test_paged_bulk_edits_reuse_frozen_owners_without_source_or_member_reads(self):
        for i in range(261):
            self.file(f"folder-{i:03}/leaf")
        parent = self.plan(codec="gzip", level=5)
        args = {"plan_id": parent["id"]}
        self.source.rename(self.base / "offline")
        data = self.app.call("packages", {**args, "kind": "data", "limit": 1000})["packages"]
        self.assertEqual(len(data), 261)
        chosen = [data[0]["id"], data[-1]["id"]]
        edit = {
            **args,
            "compression": {"packages": "all", "codec": "zstd", "keep_level": True},
            "codec_changes": {chosen[0]: {"codec": "gzip"}},
        }
        with mock.patch(
            "archivist.planning._measure_group", side_effect=AssertionError("membership replay")
        ):
            review = self.app.call("preflight_revise", edit)
            self.assertEqual(
                review["encoding"],
                {
                    "packages": 261,
                    "files": 261,
                    "changed": 261,
                    "recipes": [
                        {"codec": "gzip", "level": 6, "packages": 1},
                        {"codec": "zstd", "level": 5, "packages": 260},
                    ],
                },
            )
            self.assert_problem(
                "APPROVAL",
                "revise",
                {
                    **edit,
                    "compression": {"packages": chosen, "codec": "gzip"},
                    "approval": review["approval"],
                },
            )
            child = self.app.call("revise", {**edit, "approval": review["approval"]})
            grandchild = approved_call(
                self.app,
                "revise",
                {"plan_id": child["id"], "compression": {"packages": chosen, "level": 7}},
            )
        rows = self.app.call("packages", {"plan_id": grandchild["id"], "limit": 1000})["packages"]
        self.assertEqual(
            [(r["codec"], r["level"]) for r in rows if r["id"] in chosen],
            [("gzip", 7), ("zstd", 7)],
        )
        self.assertEqual(sum(r["level"] == 5 for r in rows), 259)
        self.assertTrue(all(r["codec"] == "none" for r in rows if r["kind"] == "directories"))
        self.assertEqual(
            data, self.app.call("packages", {**args, "kind": "data", "limit": 1000})["packages"]
        )
        self.assertTrue(grandchild["counts"]["exact_once"])

    def test_level_only_store_keeps_containers_and_rejects_bad_mixed_scope_atomically(self):
        self.file("A/file")
        self.file("B/file")
        initial = self.plan(codec="gzip")
        a, b = self.app.call("packages", {"plan_id": initial["id"], "kind": "data"})["packages"]
        parent = approved_call(
            self.app,
            "revise",
            {"plan_id": initial["id"], "codec_changes": {b["id"]: {"codec": "zip-deflate"}}},
        )
        args = {"plan_id": parent["id"]}
        for code, patch in [
            ("CODEC_LEVEL", {"packages": "all", "level": 10}),
            ("EDIT_CODEC", {"packages": "all", "level": True}),
            ("EDIT_CODEC", {"packages": "all", "codec": "auto"}),
            ("EDIT_CODEC", {"packages": "all", "codec": "gzip", "keep_level": True, "level": 3}),
            ("PACKAGE", {"packages": [a["id"], "missing"], "codec": "gzip"}),
            ("PACKAGE", {"packages": [a["id"], a["id"]], "codec": "none"}),
        ]:
            self.assert_problem(code, "preflight_revise", {**args, "compression": patch})
        self.assertEqual(len(self.app.call("plans")), 2)
        result = approved_call(
            self.app, "revise", {**args, "compression": {"packages": "all", "level": 0}}
        )
        rows = self.app.call("packages", {"plan_id": result["id"], "kind": "data"})["packages"]
        self.assertEqual([(r["codec"], r["level"]) for r in rows], [("none", 0), ("zip-store", 0)])
        self.assertEqual(self.build(result)["state"], "COMPLETE")

    def test_extended_tar_filters_are_declared_bounded_and_independently_decodable(self):
        import tarfile
        from pathlib import Path
        from archivist import recovery
        from archivist.util import json_read

        self.file("a/item", b"example" * 1000)
        self.file("b/second", b"more")
        initial = self.plan(codec="xz")
        plan = approved_call(
            self.app,
            "revise",
            {"plan_id": initial["id"], "codec_changes": {"P000001": {"codec": "bzip2"}}},
        )
        root = Path(self.build(plan)["path"])
        index = recovery.validate_kit(root)["index"]
        self.assertEqual(index["tar_filters"], ["bzip2", "xz"])
        self.assertIn(recovery.TAR_FILTER_FEATURE, index["required_features"])
        self.assertIn(
            "python RESTORE.py . --scratch", (root / "README.txt").read_text(encoding="utf-8")
        )
        with self.assertRaises(recovery.RecoveryError):
            recovery.format_features({**index, "helper_capabilities": []}, "Archive")
        checked = set()
        for ref in index["packages"]:
            receipt = json_read(root / ref["receipt"])
            codec = receipt["codec"]
            if codec not in recovery.TAR_FILTERS:
                continue
            checked.add(codec)
            self.assertIn(recovery.TAR_FILTER_FEATURE, receipt["required_features"])
            with self.assertRaises(recovery.RecoveryError):
                recovery.format_features({**receipt, "required_features": []}, "Package")
            path = root / receipt["artifact"]
            with tarfile.open(path, "r:*") as archive:
                for item in archive:
                    self.assertEqual(
                        archive.extractfile(item).read(),
                        (self.source / item.name.split("/", 1)[1]).read_bytes(),
                    )
            raw = path.read_bytes()
            broken = self.base / "damaged"
            for data, limit in (
                (raw[:-1], receipt["tar_bytes"]),
                (raw + b"x", receipt["tar_bytes"]),
                (raw, 512),
            ):
                broken.write_bytes(data)
                with self.assertRaises(recovery.RecoveryError), recovery.decoded(
                    broken, codec, limit
                ) as stream:
                    while stream.read(333):
                        pass
        self.assertEqual(checked, set(recovery.TAR_FILTERS))

    def test_review_sample_once_offline_then_use_the_planned_method(self):
        payload = b"m" * (1024 * 1024 + 97531)
        path = self.file("large", payload)
        parent = self.plan(codec="zip-deflate", level=9)
        args = {"plan_id": parent["id"], "package_id": "P000001"}
        self.source.rename(self.base / "offline")
        review = self.app.call("preflight_sample", args)
        self.assertEqual(review["read_bytes"], len(payload))
        self.assertEqual(review["files"], 1)
        self.assertNotIn("selection", review)
        self.assertRegex(review["selection_sha256"], "^[a-f0-9]{64}$")
        self.assertEqual(review["write_targets"], [])
        self.assertIn({"codec": "zip-deflate", "level": 9}, review["experiments"])
        self.assert_problem("APPROVAL_REQUIRED", "sample", args)
        self.assert_problem(
            "APPROVAL", "sample", {**args, "max_bytes": 1024, "approval": review["approval"]}
        )
        (self.base / "offline").rename(self.source)
        result = self.app.call("sample", {**args, "approval": review["approval"]})
        self.assertEqual(result["sample_bytes"], len(payload))
        self.assertTrue(result["whole"])
        self.assertEqual(result["positions"], [])
        partial = approved_call(self.app, "sample", dict(args, max_bytes=32768))
        positions = partial["positions"]
        self.assertEqual(sum(r["bytes"] for r in positions), partial["sample_bytes"])
        self.assertEqual(partial["sample_bytes"], 32768)
        for first, second in zip(positions, positions[1:]):
            self.assertLessEqual(first["offset"] + first["bytes"], second["offset"])
        self.assertEqual(
            [(r["codec"], r["level"]) for r in result["results"] if r["planned"]],
            [("zip-deflate", 9)],
        )
        self.assertEqual(path.read_bytes(), payload)
        self.assertEqual(self.app.call("plans")[0]["fingerprint"], parent["fingerprint"])

    def test_optional_trial_is_unique_validated_and_reviewed_before_original_access(self):
        self.file("source", b"example" * 500)
        plan = self.plan(codec="gzip", level=8)
        args = {"plan_id": plan["id"], "package_id": "P000001"}
        for trial in (
            [],
            {},
            {"codec": "auto"},
            {"codec": "xz", "level": None},
            {"codec": "xz", "bad": 1},
        ):
            self.assert_problem("SAMPLE_TRIAL", "preflight_sample", {**args, "trial": trial})
        request = {**args, "trial": {"codec": "gzip", "level": 8}}
        review = self.app.call("preflight_sample", request)
        self.assertEqual(review["experiments"].count(request["trial"]), 1)
        with mock.patch(
            "archivist.sampling.regular_source", side_effect=AssertionError("read before approval")
        ):
            self.assert_problem(
                "APPROVAL",
                "sample",
                {**args, "trial": {"codec": "gzip", "level": 7}, "approval": review["approval"]},
            )
        report = self.app.call("sample", {**request, "approval": review["approval"]})
        self.assertEqual(sum(r["trial"] and r["planned"] for r in report["results"]), 1)
        self.assertEqual(
            next(r["output_bytes"] for r in report["results"] if r["codec"] == "none"),
            report["sample_bytes"],
        )

    def test_selected_tar_encoders_sample_nonstandard_levels(self):
        self.file("entry", b"text " * 200)
        sid = self.scan()["snapshot_id"]
        for method, level in (("gzip", 7), ("xz", 2), ("bzip2", 4), ("zip-store", 0)):
            plan = self.plan(sid, codec=method, level=level)
            result = approved_call(
                self.app, "sample", {"plan_id": plan["id"], "package_id": "P000001"}
            )
            chosen = [r for r in result["results"] if r["planned"]]
            self.assertEqual(len(chosen), 1)
            self.assertEqual((chosen[0]["codec"], chosen[0]["level"]), (method, level))
            self.assertEqual(chosen[0]["roundtrip_sha256"], result["sample_sha256"])
