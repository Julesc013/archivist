"""Native output probe ordering/cleanup models; real APIs run in host fixtures."""

from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_restore
import test_native_metadata
import test_native_collection
from archivist import recovery


class NativeProbeTests(Fixture):
    bundle = test_native_metadata.NativeMetadataFormatTests.bundle
    tar_bytes = test_native_metadata.NativeMetadataFormatTests.tar_bytes
    reseal = test_native_metadata.NativeMetadataFormatTests.reseal
    native_bundle = test_native_metadata.NativeMetadataFormatTests.native_bundle
    write_row = test_native_metadata.NativeMetadataFormatTests.write_row

    def test_readonly_review_does_not_run_native_write_probe(self):
        root = self.native_bundle()
        with mock.patch.object(recovery, "require_native_host"), mock.patch.object(
            recovery, "_probe_native_storage", side_effect=AssertionError("review wrote probe")
        ):
            result = self.app.call(
                "preflight_restore",
                {
                    "bundle": str(root),
                    "output": str(self.base / "output"),
                    "native_metadata": "native",
                },
            )
        self.assertEqual(result["native_metadata"], "native")
        self.assertFalse((self.base / "output").exists())
        self.assertFalse(list(self.base.glob(".archivist-storage-check-*")))

    def test_native_capability_failure_precedes_payload_and_output(self):
        root = self.native_bundle()
        failure = OSError("target refused native stream creation")
        with mock.patch.object(recovery, "require_native_host"), mock.patch.object(
            recovery, "_native_member", side_effect=failure
        ), mock.patch.object(recovery, "verify_package") as verify:
            with self.assertRaises(OSError) as caught:
                reviewed_restore(root, self.base / "output", native_metadata="native")
        self.assertIs(caught.exception, failure)
        verify.assert_not_called()
        self.assertFalse((self.base / "output").exists())
        self.assertFalse(list(self.base.glob(".output.partial-*")))
        self.assertFalse(list(self.base.glob(".archivist-storage-check-*")))

    def test_stream_flush_readback_and_publication_probe_has_owned_cleanup(self):
        with test_native_collection.NativeOutputModel(self.base / "provider-model"):
            result = recovery.probe_storage(self.base, native_profiles=(recovery.WINDOWS_PROFILE,))
        self.assertTrue(result["cleanup_complete"])
        self.assertIn(
            recovery.WINDOWS_PROFILE + ":file-directory-native-create-flush-readback-publication",
            result["checks"],
        )
        self.assertFalse(list(self.base.glob(".archivist-storage-check-*")))

    def test_portable_and_discard_probe_do_not_require_native_write_api(self):
        for policy in ("portable", "discard"):
            with self.subTest(policy=policy), mock.patch.object(
                recovery, "_probe_native_storage", side_effect=AssertionError("native API invoked")
            ), mock.patch.object(
                recovery, "require_native_host", side_effect=AssertionError("native host required")
            ):
                result = recovery.probe_storage(
                    self.base, native_profiles=(recovery.WINDOWS_PROFILE,), native_policy=policy
                )
                self.assertTrue(result["cleanup_complete"])

    def test_known_incompatible_targets_require_explicit_representation(self):
        with mock.patch.object(recovery, "require_native_host"):
            for profile, filesystem in (
                (recovery.WINDOWS_PROFILE, {"driver": "fat32", "name": "FAT32"}),
                (recovery.WINDOWS_PROFILE, {"driver": "exfat", "name": "exFAT"}),
                (recovery.APPLE_PROFILE, {"driver": "smbfs", "name": "SMB"}),
            ):
                with self.subTest(profile=profile, filesystem=filesystem):
                    with self.assertRaisesRegex(recovery.RecoveryError, "portable"):
                        recovery.native_policy_check(
                            "native", (profile,), output=True, filesystem=filesystem
                        )
                    recovery.native_policy_check(
                        "portable", (profile,), output=True, filesystem=filesystem
                    )
