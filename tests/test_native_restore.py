"""Native-policy recovery and portable export; model/host evidence stays distinct."""

import json
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, reviewed_restore
import test_native_metadata
from archivist import recovery
from archivist.util import Problem


class NativeRestoreTests(Fixture):
    bundle = test_native_metadata.NativeMetadataFormatTests.bundle
    tar_bytes = test_native_metadata.NativeMetadataFormatTests.tar_bytes
    reseal = test_native_metadata.NativeMetadataFormatTests.reseal
    native_bundle = test_native_metadata.NativeMetadataFormatTests.native_bundle
    write_row = test_native_metadata.NativeMetadataFormatTests.write_row

    def test_native_space_and_path_review_share_one_manifest_walk(self):
        root = self.native_bundle(bodies=[("note", b"metadata"), ("two", b"22")])
        args = dict(bundle=str(root), output=str(self.base / "new"), native_metadata="portable")
        with mock.patch.object(recovery, "manifest_rows", wraps=recovery.manifest_rows) as rows:
            review = self.app.call("preflight_restore", args)
        self.assertEqual(rows.call_count, len(review["packages"]))
        summary = review["native_metadata_requirements"]
        self.assertEqual(summary["streams"], 2)
        self.assertEqual(summary["stream_bytes"], 10)
        self.assertEqual(
            summary["allocation_bytes"], review["capacity"]["native_metadata_allocation_bytes"]
        )
        result = self.app.call("restore", dict(args, approval=review["approval"]))
        self.assertEqual(result["native_metadata_requirements"], summary)

    def test_shared_review_binds_policy_and_saved_default_is_used(self):
        root = self.native_bundle()
        approved_call(
            self.app,
            "settings_update",
            {
                "changes": {"defaults.restore.native_metadata": "portable"},
                "expected_revision": 0,
            },
        )
        args = {"bundle": str(root), "output": str(self.base / "from-settings")}
        review = self.app.call("preflight_restore", args)
        self.assertEqual(review["native_metadata"], "portable")
        self.assertEqual(review["native_metadata_requirements"]["stream_bytes"], 8)
        with self.assertRaises(Problem) as caught:
            self.app.call(
                "restore", {**args, "native_metadata": "discard", "approval": review["approval"]}
            )
        self.assertEqual(caught.exception.code, "APPROVAL")
        result = self.app.call("restore", {**args, "approval": review["approval"]})
        self.assertEqual(result["native_metadata_representation"], "PORTABLE_EXPORT")

    def test_cli_uses_the_same_policy_and_backend_review(self):
        import test_core

        root = self.native_bundle()
        output = self.base / "cli-export"
        process = subprocess.run(
            [
                sys.executable,
                str(test_core.ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "--quiet",
                "restore",
                str(root),
                "--output",
                str(output),
                "--native-metadata",
                "portable",
                "--yes",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
        result = json.loads(process.stdout)
        self.assertEqual(result["native_metadata_representation"], "PORTABLE_EXPORT")
        self.assertEqual((output / "safe.txt").read_bytes(), b"x")

    def test_portable_export_preserves_original_names_and_binary_bytes(self):
        root = self.native_bundle(
            bodies=[
                ("$DATA", b"binary\0\xff"),
                ("日本語", b""),
                ("é data", b"other"),
                ("line\nname", b"control-name"),
                ("details", b"a"),
                ("DETAILS", b"b"),
                ("ß", b"sharp-s"),
                ("ss", b"two-letters"),
            ]
        )
        output = self.base / "restored"
        result = reviewed_restore(root, output, native_metadata="portable")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        directory, record = recovery.native_export_record(row)
        folder = output / directory
        self.assertEqual(json.loads((folder / "metadata.json").read_text()), record)
        self.assertEqual(record["data_sha256"], row["sha256"])
        for source, exported in zip(row["native_metadata"]["streams"], record["streams"]):
            self.assertEqual(recovery.file_hash(folder / exported["file"]), source["sha256"])
        self.assertEqual((output / "safe.txt").read_bytes(), b"x")
        self.assertFalse(result["metadata_loss"])
        self.assertFalse(result["native_metadata_applied"])
        self.assertEqual(result["native_metadata_representation"], "PORTABLE_EXPORT")
        self.assertEqual(result["results"][0]["native_metadata"]["state"], "PORTABLE_EXPORTED")

    def test_apple_portable_export_retains_attributes_and_omission_ledger(self):
        root = self.native_bundle(recovery.APPLE_PROFILE)
        output = self.base / "apple-export"
        reviewed_restore(root, output, native_metadata="portable")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        directory, _ = recovery.native_export_record(row)
        record = json.loads((output / directory / "metadata.json").read_text())
        self.assertEqual(record["attributes"], {"com.apple.FinderInfo": "AAE="})
        self.assertEqual(record["excluded"], ["com.apple.quarantine"])
        recovery.verify_native_output(output / "safe.txt", row, "portable", output)

    def test_wrong_native_host_refuses_before_private_output_creation(self):
        profile = recovery.WINDOWS_PROFILE if sys.platform != "win32" else recovery.APPLE_PROFILE
        root = self.native_bundle(profile)
        with self.assertRaisesRegex(recovery.RecoveryError, "native .* APIs"):
            reviewed_restore(root, self.base / "out")
        self.assertFalse((self.base / "out").exists())
        self.assertFalse(list(self.base.glob(".out.partial-*")))

    def test_explicit_discard_reports_loss_and_still_verifies_native_archive(self):
        root = self.native_bundle()
        output = self.base / "discarded"
        result = reviewed_restore(root, output, native_metadata="discard")
        self.assertTrue(result["metadata_loss"])
        self.assertEqual(result["native_metadata_representation"], "DISCARDED")
        self.assertEqual(result["results"][0]["native_metadata"]["state"], "DISCARDED")
        self.assertFalse((output / recovery.NATIVE_EXPORT_ROOT).exists())
        (root / "native-streams.bin").write_bytes(b"corrupt!")
        with self.assertRaisesRegex(recovery.RecoveryError, "Native stream object checksum"):
            reviewed_restore(root, self.base / "corrupt-discard", native_metadata="discard")
        self.assertFalse((self.base / "corrupt-discard").exists())

    def test_unknown_policy_is_not_treated_as_discard(self):
        root = self.native_bundle()
        with self.assertRaisesRegex(
            recovery.RecoveryError, "Unknown native metadata recovery policy"
        ):
            reviewed_restore(root, self.base / "out", native_metadata="guess")
        self.assertFalse((self.base / "out").exists())

    def test_portable_write_corruption_is_detected_by_independent_readback(self):
        root = self.native_bundle()
        actual_hash = recovery.file_hash
        corrupted = []

        def change(path, progress=None, phase="Check archive"):
            if (
                phase == "Read back portable native metadata"
                and path.name.endswith(".bin")
                and not corrupted
            ):
                path.write_bytes(b"X" * path.stat().st_size)
                corrupted.append(str(path))
            return actual_hash(path, progress, phase)

        with mock.patch.object(recovery, "file_hash", side_effect=change):
            with self.assertRaisesRegex(
                recovery.RecoveryError, "Portable native stream readback differs"
            ):
                reviewed_restore(root, self.base / "out", native_metadata="portable")
        self.assertTrue(corrupted)
        self.assertFalse((self.base / "out").exists())
        self.assertTrue(list(self.base.glob(".out.partial-*")))

    def test_portable_long_stream_reports_progress_and_cancels_before_publication(self):
        root = self.native_bundle(bodies=[("large", b"R" * (3 * recovery.CHUNK + 1))])
        events = []

        def progress(phase, done, total, path):
            if phase == "Read native streams":
                events.append((done, total))
                if done >= recovery.CHUNK:
                    raise RuntimeError("cancel export")

        with self.assertRaisesRegex(RuntimeError, "cancel export"):
            reviewed_restore(root, self.base / "out", progress=progress, native_metadata="portable")
        self.assertEqual(
            events[:2], [(0, 3 * recovery.CHUNK + 1), (recovery.CHUNK, 3 * recovery.CHUNK + 1)]
        )
        self.assertFalse((self.base / "out").exists())

    def test_native_stream_limits_are_part_of_early_target_review(self):
        root = self.native_bundle(bodies=[("large", b"R" * 10000)])
        with self.assertRaisesRegex(recovery.RecoveryError, "per-file limit"):
            reviewed_restore(
                root, self.base / "limited", native_metadata="portable", _max_file_bytes=9999
            )
        self.assertFalse(list(self.base.glob(".limited.partial-*")))
        budget = self.app.call(
            "preflight_restore",
            {"bundle": str(root), "output": str(self.base / "full"), "native_metadata": "portable"},
        )["capacity"]
        self.assertGreaterEqual(budget["native_metadata_allocation_bytes"], 10000)
        free = budget["required_now_bytes"] - budget["native_metadata_allocation_bytes"]
        with mock.patch.object(
            recovery.shutil,
            "disk_usage",
            return_value=shutil.disk_usage(self.base)._replace(free=free),
        ):
            with self.assertRaisesRegex(recovery.RecoveryError, "Insufficient restore space"):
                reviewed_restore(root, self.base / "full", native_metadata="portable")
        self.assertFalse(list(self.base.glob(".full.partial-*")))

    def test_portable_reuse_refuses_changed_or_foreign_objects(self):
        root = self.native_bundle()
        output = self.base / "out"
        reviewed_restore(root, output, native_metadata="portable")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        directory, record = recovery.native_export_record(row)
        folder = output / directory
        (folder / "foreign").write_bytes(b"foreign")
        with self.assertRaisesRegex(recovery.RecoveryError, "foreign files"):
            recovery.verify_native_output(output / "safe.txt", row, "portable", output)
        (folder / "foreign").unlink()
        stream = folder / record["streams"][0]["file"]
        stream.write_bytes(b"wrong!!!")
        with self.assertRaisesRegex(recovery.RecoveryError, "checksum differs"):
            recovery.verify_native_output(output / "safe.txt", row, "portable", output)

    def test_sealed_portable_helper_recovers_without_sources_workspace_or_application(self):
        root = self.native_bundle(recovery.APPLE_PROFILE)
        shutil.rmtree(self.source)
        shutil.rmtree(self.workspace)
        output = self.base / "standalone"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(root / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(root),
                "--to",
                str(output),
                "--native-metadata",
                "portable",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(result["native_metadata_representation"], "PORTABLE_EXPORT")
        row = next(recovery.manifest_rows(root / "members.jsonl.gz"))
        recovery.verify_native_output(output / "safe.txt", row, "portable", output)


if __name__ == "__main__":
    unittest.main()
