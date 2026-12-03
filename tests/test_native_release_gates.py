"""Native Apple/Windows cells cannot disappear behind an aggregate PASS."""

import json
import tempfile
from pathlib import Path
from unittest import TestCase

import test_release_preparation as fixtures
from scripts import prepare_release


class NativeReleaseGateTests(TestCase):
    def fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            inputs, _ = fixtures.ReleasePreparationTests().fixture(Path(temporary))
            return json.loads(
                (
                    inputs / "extension-native-filesystems-macos-15/native-filesystems.json"
                ).read_text()
            )

    def test_each_missing_native_cell_blocks_release(self):
        for index in range(8):
            row = self.fixture()
            del row["filesystems"][index]
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "cells"):
                prepare_release.native_filesystem_evidence(row, "macos-15")

    def test_encrypted_disk_wrapper_is_not_volume_encryption_evidence(self):
        row = self.fixture()
        encrypted = next(cell for cell in row["filesystems"] if "encrypted" in cell["format"])
        encrypted["native_encryption"] = {"encrypted_disk_image": True}
        with self.assertRaisesRegex(ValueError, "volume encryption"):
            prepare_release.native_filesystem_evidence(row, "macos-15")

    def test_uncompleted_cleanup_and_unobserved_pool_refuse(self):
        for field, value in (
            ("cleanup_complete", False),
            ("initial_inspection", {"filesystem": {"driver": "apfs"}, "case_sensitive": False}),
        ):
            row = self.fixture()
            row["filesystems"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                prepare_release.native_filesystem_evidence(row, "macos-15")
