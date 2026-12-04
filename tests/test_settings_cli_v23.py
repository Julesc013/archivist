"""Actual CLI invocations share settings validation and omitted-option semantics."""

import json
import subprocess
import sys

from test_core import Fixture, ROOT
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
                "SELECT sha256 FROM nodes WHERE snapshot_id=? AND kind='file'",
                (hashed["snapshot_id"],),
            )
            second = store.one(
                "SELECT sha256 FROM nodes WHERE snapshot_id=? AND kind='file'",
                (unhashed["snapshot_id"],),
            )
        self.assertEqual(len(first["sha256"]), 64)
        self.assertIsNone(second["sha256"])
        self.assertEqual(hashed["source_id"], unhashed["source_id"])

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
        plan = self.cli("plan", scan["snapshot_id"], "--target", "25000")
        self.assertEqual(plan["policy"]["minimum"], 0)
        self.assertEqual(plan["policy"]["target"], 25000)
        self.assertEqual(plan["policy"]["maximum"], 30000)
        self.assertEqual(plan["policy"]["codec"], "none")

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
