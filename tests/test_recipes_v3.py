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
