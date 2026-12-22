"""Prove planning, calibration, replica publication and isolated recovery agree."""

import hashlib
import subprocess
import sys
from pathlib import Path
from unittest import mock

import test_recovery_v2 as legacy
from approval_helpers import approved_call
from test_core import Fixture
from archivist import compression, recovery
from archivist.util import Problem


class SevenPlan(Fixture):
    def test_mixed_replica_and_independent_restore(self):
        expected = {
            "Raw/odd": hashlib.shake_256(b"test").digest(70000),
            "Text/café.txt": b"c" * 85000,
            "Text/empty": b"",
            "ZIP/note": b"hello",
            "PAX/a": b"x",
            "Blank/zero": b"",
        }
        for name, data in expected.items():
            self.file(name, data)
        parent = self.plan(self.scan(hash_files=True)["snapshot_id"], tar_format="gnu")
        packages = {
            p["anchor"]: p["id"]
            for p in self.app.call("packages", {"plan_id": parent["id"]})["packages"]
            if p["kind"] == "data"
        }
        changes = {
            packages[anchor]: dict(codec=codec)
            for anchor, codec in (
                ("Text", "7z-lzma2"),
                ("Blank", "7z-copy"),
                ("Raw", "7z-copy"),
                ("ZIP", "zip-deflate"),
            )
        }
        plan = approved_call(self.app, "revise", dict(plan_id=parent["id"], codec_changes=changes))
        info = dict(plan_id=plan["id"])
        self.assertTrue(plan["counts"]["exact_once"])
        report = approved_call(
            self.app,
            "sample",
            dict(**info, package_id=packages["Text"], max_bytes=32768, trial=dict(codec="7z-copy")),
        )
        self.assertEqual(
            {(r["codec"], r["level"]) for r in report["results"] if r["planned"] or r["trial"]},
            {("7z-copy", 0), ("7z-lzma2", 6)},
        )
        predicted = {r["package_id"]: r for r in self.app.call("estimates", info)["rows"]}
        self.assertEqual(predicted[packages["Text"]]["basis"], "SAMPLED")
        result = self.build(plan)
        root = Path(result["path"])
        index = recovery.validate_kit(root)["index"]
        self.assertTrue(index["seven_payloads"] and index["zip_payloads"])
        self.assertIn(recovery.SEVEN_FEATURE, index["required_features"])
        actual = {r["package_id"]: r for r in self.app.call("estimates", info)["rows"]}
        matched = 0
        for ref in index["packages"]:
            r, obj, _ = recovery.validate_receipt(root, ref)
            if r["codec"] in recovery.SEVEN_METHODS:
                matched += 1
                self.assertNotIn("tar_bytes", r)
                self.assertNotIn("tar_format", r)
                self.assertEqual(obj.suffix, ".7z")
                k = r["package_id"]
                self.assertLessEqual(obj.stat().st_size, predicted[k]["estimated_artifact_bytes"])
                self.assertEqual(obj.stat().st_size, actual[k]["forecast_encoded_bytes"])
                self.assertTrue(actual[k]["exact_observation"])
        self.assertEqual(matched, 3)
        self.source.rename(self.base / "offline-source")
        copy = approved_call(self.app, "copy", legacy.RecoveryV2Tests.copy_args(self, root))
        replica = Path(copy["path"])
        root.rename(self.base / "offline-stage")
        self.workspace.rename(self.base / "offline-workspace")
        destination = self.base / "restored"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(replica / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(replica),
                "--to",
                str(destination),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=self.base,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        folder = destination / index["sources"][0]["namespace"]
        self.assertEqual(
            {
                p.relative_to(folder).as_posix(): p.read_bytes()
                for p in folder.rglob("*")
                if p.is_file()
            },
            expected,
        )

    def test_limits_defaults_and_incompatible_metadata(self):
        self.assertEqual(compression.recipe("7z-lzma2", 0), ("7z-copy", 0))
        self.assertEqual(compression.recipe("7z-lzma2"), ("7z-lzma2", 6))
        self.file("one", b"x")
        sid = self.scan()["snapshot_id"]
        with mock.patch.object(recovery, "MAX_SEVEN_HEADER", 120):
            with self.assertRaises(Problem) as blocked:
                self.plan(sid, codec="7z-copy")
            self.assertEqual(blocked.exception.code, "SEVEN_LIMIT")
        plan = self.plan(sid, codec="7z-lzma2")
        self.assert_problem(
            "SEVEN_PROFILE",
            "preflight_build",
            dict(
                plan_id=plan["id"],
                output=str(self.base / "stage"),
                preservation=recovery.XATTR_PROFILE,
            ),
        )
        with mock.patch.object(
            recovery, "wrapper_module", side_effect=recovery.RecoveryError("missing lzma")
        ):
            self.assert_problem(
                "CODEC_MISSING",
                "preflight_build",
                dict(plan_id=plan["id"], output=str(self.base / "stage")),
            )
        self.assertFalse((self.base / "stage").exists())
