"""Actual CLI invocations share settings validation and omitted-option semantics."""

import contextlib
import io
import json
import subprocess
import sys

from unittest import mock

from test_core import Fixture, ROOT
from archivist import cli
from archivist.util import Problem
from archivist.store import Store


class SettingsCliTests(Fixture):
    def cli(self, *args, code=0):
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--yes",
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                *args,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout if code == 0 else result.stderr)

    def test_declining_the_review_keeps_the_revision_and_overrides(self):
        before = self.app.call("settings")
        args = [
            "--workspace",
            str(self.workspace),
            "--quiet",
            "--json",
            "settings",
            "set",
            "defaults.scan.hash_files",
            "true",
            "--revision",
            "0",
        ]
        with mock.patch.object(cli.sys.stdin, "isatty", return_value=True), mock.patch.object(
            cli, "_prompt", return_value="no"
        ) as prompt, contextlib.redirect_stderr(io.StringIO()) as review:
            with self.assertRaises(Problem) as failure:
                cli.execute(args, session_app=self.app)
        self.assertEqual(failure.exception.code, "NOT_APPROVED")
        prompt.assert_called_once()
        delta = json.loads(review.getvalue())["changes"]
        self.assertEqual(
            [(d["key"], d["before"], d["after"]) for d in delta],
            [("defaults.scan.hash_files", False, True)],
        )
        self.assertEqual(before, self.app.call("settings"))

    def test_atomic_pairs_and_revision_refusal_through_cli(self):
        initial = self.cli("settings", "show")
        updated = self.cli(
            "settings",
            "set",
            "defaults.scan.hash_files",
            "true",
            "defaults.scan.timeout",
            "20",
            "--revision",
            str(initial["revision"]),
        )
        self.assertTrue(updated["values"]["defaults.scan.hash_files"])
        self.assertEqual(updated["values"]["defaults.scan.timeout"], 20)
        self.cli("settings", "set", "defaults.scan.hash_files", "false", "--revision", "0", code=2)
        self.cli(
            "settings",
            "set",
            "defaults.scan.hash_files",
            "false",
            "defaults.scan.timeout",
            "invalid",
            code=2,
        )
        self.assertEqual(self.cli("settings", "show"), updated)

    def test_cli_omitted_scan_flags_use_saved_defaults_and_explicit_false_wins(self):
        self.file("payload", b"metadata versus content hash")
        self.cli("settings", "set", "defaults.scan.hash_files", "true")
        hashed = self.cli("scan", str(self.source))
        unhashed = self.cli(
            "scan", str(self.source), "--source-id", hashed["source_id"], "--no-hash-files"
        )
        with Store(self.workspace) as store:
            first = store.one(
                "SELECT sha256 FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
                (hashed["snapshot_id"],),
            )
            second = store.one(
                "SELECT sha256 FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
                (unhashed["snapshot_id"],),
            )
        self.assertEqual(len(first["sha256"]), 64)
        self.assertIsNone(second["sha256"])
        self.assertEqual(hashed["source_id"], unhashed["source_id"])

    def test_native_presets_use_the_same_sizes_in_both_clients(self):
        self.file("one")
        sid = self.scan()["snapshot_id"]
        presets = self.app.call("status")["sizing_presets"]
        for name, target in (("lto7", 50), ("lto8", 100), ("lto9", 150), ("lto10-40", 150)):
            p = presets[name]
            self.assertEqual(p["target"], target * 10**9)
            self.assertEqual(p["minimum"], target * 10**8)
            self.assertEqual(p["maximum"], min(target * 2, 200) * 10**9)
        result = self.cli(
            "plan", sid, "--media", "lto7", "--flexibility", "20", "--maximum", "65GB"
        )
        self.assertEqual(result["policy"]["maximum"], 65_000_000_000)
        self.assertEqual(result["policy"]["target"], presets["lto7"]["target"])
        self.assertEqual(result["policy"]["minimum_slack"], 20)
        self.assertEqual(result["policy"]["target_slack"], 20)
        result = self.cli("plan", sid, "--minimum", "0", "--flexibility", "auto")
        self.assertEqual(result["policy"]["minimum_slack"], 10)
        self.assertEqual(result["policy"]["minimum"], 0)

    def test_cli_plan_defaults_and_partial_override_use_one_policy(self):
        self.file("payload", b"small")
        self.cli(
            "settings",
            "set",
            "defaults.plan.minimum",
            "0",
            "defaults.plan.target",
            "20000",
            "defaults.plan.maximum",
            "30000",
            "defaults.plan.codec",
            "none",
        )
        scan = self.cli("scan", str(self.source))
        plan = self.cli("plan", scan["snapshot_id"], "--target", "25000", "--tar-format", "ustar")
        self.assertEqual(plan["policy"]["tar_format"], "ustar")
        self.assertEqual(plan["policy"]["minimum"], 0)
        self.assertEqual(plan["policy"]["target"], 25000)
        self.assertEqual(plan["policy"]["maximum"], 30000)
        self.assertEqual(plan["policy"]["codec"], "none")

    def test_bulk_recipe_cli_preserves_overrides_and_parent(self):
        for folder in ("a", "b"):
            self.file(folder + "/file")
        sid = self.scan()["snapshot_id"]
        plan = self.cli("plan", sid, "--minimum", "0", "--codec", "gzip")
        self.assertEqual(plan["policy"]["level"], 6)
        path = self.base / "recipes.json"
        path.write_text(
            json.dumps(
                {
                    "compression": {"packages": "all", "codec": "zip-deflate"},
                    "codec_changes": {"P000001": {"codec": "none"}},
                }
            )
        )
        saved = self.cli("edit", plan["id"], "--changes", str(path))
        rows = self.cli("packages", saved["id"], "--kind", "data")["packages"]
        self.assertEqual(
            [(r["codec"], r["level"]) for r in rows], [("none", 0), ("zip-deflate", 6)]
        )
        self.assertEqual(saved["parent_plan"], plan["id"])

    def test_review_sample_from_cli_does_not_need_the_source(self):
        self.file("source-file", b"xyz" * 1000)
        plan = self.plan(codec="gzip", level=8)
        self.source.rename(self.base / "unplugged")
        args = (
            "sample",
            plan["id"],
            "P000001",
            "--max-bytes",
            "1024",
            "--try-codec",
            "xz",
            "--try-level",
            "1",
        )
        review = self.cli(*args, "--review-only")
        self.assertEqual(review["read_bytes"], 1024)
        self.assertEqual(
            review["experiments"], [{"codec": "gzip", "level": 8}, {"codec": "xz", "level": 1}]
        )
        self.assertFalse(review["whole"])
        recipe = ("sample", plan["id"], "P000001", "--review-only")
        auto = self.cli(*recipe)
        self.assertTrue(auto["whole"])
        self.assertEqual(auto["experiments"], [{"codec": "gzip", "level": 8}])
        self.assertEqual(self.cli(*recipe, "--planned")["approval"], auto["approval"])
        comparison = self.cli(*recipe, "--compare")
        self.assertFalse(comparison["whole"])
        self.assertGreater(len(comparison["experiments"]), 1)
        selected = self.cli("estimates", plan["id"], "--package", "P000001")
        self.assertEqual(selected["total"], 1)
        self.assertEqual([r["package_id"] for r in selected["rows"]], ["P000001"])
        self.cli("estimates", plan["id"], "--package", "P999999", code=2)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(
            SystemExit
        ) as incompatible:
            cli.parser().parse_args([*recipe, "--compare", "--whole"])
        self.assertEqual(incompatible.exception.code, 2)
        (self.base / "unplugged").rename(self.source)
        result = self.cli(*args)
        self.assertEqual(result["sample_bytes"], 1024)
        self.assertTrue(any(r["planned"] for r in result["results"]))
        self.assertEqual(
            [(r["codec"], r["level"]) for r in result["results"] if r["trial"]], [("xz", 1)]
        )

    def test_reset_schema_and_no_ambiguous_duplicate_keys(self):
        schema = self.cli("settings", "schema")
        self.assertTrue(any(field["key"] == "defaults.scan.backend" for field in schema["fields"]))
        self.cli("settings", "set", "defaults.scan.hash_files", "true")
        reset = self.cli("settings", "reset", "defaults.scan.hash_files")
        self.assertFalse(reset["values"]["defaults.scan.hash_files"])
        self.assertEqual(reset["origins"]["defaults.scan.hash_files"], "default")
        self.cli("settings", "reset", code=2)
        self.cli("settings", "reset", "defaults.scan.hash_files", "--all", code=2)
        self.cli(
            "settings",
            "set",
            "defaults.scan.hash_files",
            "true",
            "defaults.scan.hash_files",
            "false",
            code=2,
        )
