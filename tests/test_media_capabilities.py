"""Published drive/media edges are operation-specific, conservative and fresh."""

import unittest
import test_core  # noqa: F401  # portable namespace bootstrap
from archivist import media_profiles


class MediaCapabilitiesTests(unittest.TestCase):
    def test_generations_do_not_use_an_universal_backwards_rule(self):
        for drive, media, read, write in (
            (7, "lto5", True, False),
            (7, "lto6", True, True),
            (7, "lto7", True, True),
            (7, "lto7-m8", False, False),
            (8, "lto6", False, False),
            (8, "lto7", True, True),
            (8, "lto7-m8", True, True),
            (8, "lto8", True, True),
            (9, "lto7", False, False),
            (9, "lto8", True, True),
            (10, "lto9", False, False),
            (10, "lto10-30", True, True),
            (10, "lto10-40", True, True),
        ):
            for operation, expected in (("read", read), ("write", write)):
                with self.subTest(drive=drive, media=media, operation=operation):
                    result = media_profiles.compatibility(drive, media, operation)
                    self.assertEqual(result["status"], "compatible" if expected else "incompatible")
                    self.assertFalse(result["physical_tape_qualified"])

    def test_unknowns_and_destructive_operations_do_not_gain_permission(self):
        for args in (
            (11, "lto10-30"),
            (7, "unknown"),
            (True, "lto7"),
            (8, "lto7-m8", "format"),
            (8, "lto8", "append"),
            (8, "lto8", "write", "unknown"),
        ):
            self.assertEqual(media_profiles.compatibility(*args)["status"], "unknown")

    def test_raw_legacy_read_is_separate_from_ltfs(self):
        self.assertEqual(media_profiles.compatibility(4, "lto3", "read")["status"], "incompatible")
        self.assertEqual(
            media_profiles.compatibility(4, "lto3", "read", "archivist-raw-v1")["status"],
            "compatible",
        )

    def test_m8_requires_density_evidence_not_barcode_guess(self):
        result = media_profiles.compatibility(8, "lto7-m8")
        self.assertTrue(result["barcode_is_not_density_proof"])
        self.assertTrue(result["recorded_density_must_be_observed"])
        media = {m["id"]: m for m in media_profiles.profiles()["media_types"]}
        self.assertEqual(media["lto7-m8"]["native_capacity"], 9_000_000_000_000)

    def test_fresh_profile_records_cannot_poison_registry(self):
        first = media_profiles.profiles()
        first["drives"][7]["operations"]["read"].append("lto10-40")
        first["media_types"][0]["native_capacity"] = 1
        later = media_profiles.profiles()
        self.assertNotIn("lto10-40", later["drives"][7]["operations"]["read"])
        self.assertEqual(later["media_types"][0]["native_capacity"], 1_500_000_000_000)
        self.assertTrue(all(p["hardware_compression_ratio"] == 1 for p in later["profiles"]))
