"""A valid set on the wrong mounted volume must not satisfy a recorded selection."""

import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from approval_helpers import approved_call
from test_core import Fixture
from archivist import cli, operation_explanation, recovery
from archivist.util import hash_file


class RecordedRecovery(Fixture):
    def test_other_valid_set_at_same_path_requires_a_new_choice(self):
        self.file("notes.txt", b"first")
        active = Path(self.build()["path"])
        digest = hash_file(active / "ARCHIVE.json")
        choice = dict(bundle=str(active), expect_catalogue_sha256=digest)
        output = self.base / "restored"
        restore = dict(choice, output=str(output))
        approval = self.app.call("preflight_restore", restore)["approval"]
        original = self.base / "offline"
        active.rename(original)
        self.file("notes.txt", b"second")
        # Same file name, package IDs and mount path. Both kits are readable.
        other = Path(self.build(output=str(self.base / "second"))["path"])
        other.rename(active)
        self.assertEqual(
            self.app.call("verify", {"bundle": str(active)})["state"], "CONTENTS_VERIFIED"
        )
        with patch.object(recovery, "verify_package", side_effect=AssertionError("wrong payload")):
            for action, args in (
                ("verify", choice),
                ("recovery_find", dict(choice, query="notes")),
                ("preflight_restore", restore),
                ("restore", dict(restore, approval=approval)),
            ):
                with self.subTest(action=action), self.assertRaisesRegex(
                    recovery.RecoveryError, "differs from the selected set"
                ):
                    self.app.call(action, args)
        self.assertFalse(output.exists())
        self.assertFalse(list(self.base.glob(".restored.partial-*")))
        active.rename(self.base / "other")
        original.rename(active)
        matches = self.app.call("recovery_find", dict(choice, query="notes"))
        self.assertEqual(matches["total"], 1)
        self.assertEqual(matches["catalogue_sha256"], digest)
        self.assertEqual(self.app.call("verify", choice)["catalogue_sha256"], digest)
        result = approved_call(self.app, "restore", restore)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual([f.read_bytes() for f in output.rglob("notes.txt")], [b"first"])

    def test_reader_and_command_previews_keep_the_exact_catalogue(self):
        self.file("file.txt", b"offline")
        archive = Path(self.build()["path"])
        digest = hash_file(archive / "ARCHIVE.json")
        output = self.base / "new"
        for action, words, extra in (
            ("verify", ["verify", str(archive)], {}),
            ("recovery_find", ["find", str(archive), "file"], {"query": "file"}),
            (
                "restore",
                ["restore", str(archive), "--output", str(output)],
                {"output": str(output)},
            ),
        ):
            with self.subTest(action=action):
                parsed = cli.parser().parse_args(words + ["--expect-catalogue-sha256", digest])
                self.assertEqual(parsed.expect_catalogue_sha256, digest)
                args = dict(extra, bundle=str(archive), expect_catalogue_sha256=digest)
                report = self.app.describe_operation(action, args)
                self.assertTrue(report["command"]["copyable"], report["blockers"])
                intent = operation_explanation.parse_intent(
                    json.dumps(report["command"]["decoded_intent"])
                )
                self.assertEqual(intent["arguments"]["expect_catalogue_sha256"], digest)
        scratch = self.standalone_scratch()
        for expected in ("0" * 64, digest):
            result = subprocess.run(
                [
                    sys.executable,
                    "-ISB",
                    str(archive / "RESTORE.py"),
                    str(archive),
                    "--scratch",
                    str(scratch),
                    "--to",
                    str(output),
                    "--yes",
                    "--expect-catalogue-sha256",
                    expected,
                ],
                text=True,
                capture_output=True,
                timeout=30,
            )
            if expected == digest:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["state"], "RESTORED_VERIFIED")
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("differs from the selected set", result.stderr)
                self.assertFalse(output.exists())
                self.assertEqual(list(scratch.iterdir()), [])
