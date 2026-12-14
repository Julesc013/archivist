"""Offline fixtures for the post-publication readback gate."""

import json
from pathlib import Path
import tempfile
import unittest

from archivist import __version__
from scripts.check_downloads import ASSETS, sha256, verify


class PublishedDownloadsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.commit = "1" * 40
        self.run = "https://example.invalid/run/1"
        for name in ASSETS:
            (self.root / name).write_bytes(name.encode("ascii"))
        self.receipt = self.root / "release-receipt.json"
        self.receipt.write_text(
            json.dumps(
                {
                    "version": __version__,
                    "product_version": __version__,
                    "source_commit": self.commit,
                    "release_channel": "prerelease" if "-rc." in __version__ else "stable",
                    "workflow_run": self.run,
                }
            ),
            encoding="utf-8",
        )
        self.manifest = self.root / "SHA256SUMS"
        self.lines = [sha256(self.root / name) + "  " + name + "\n" for name in sorted(ASSETS)]
        self.manifest.write_text("".join(self.lines), encoding="ascii")
        self.anchor = sha256(self.manifest)

    def check(self):
        return verify(self.root, self.anchor, self.commit, self.run)

    def test_sealed_published_assets_and_changed_bytes(self):
        self.assertEqual(len(self.check()["sha256"]), 8)
        (self.root / "qualification-evidence.zip").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "asset mismatch"):
            self.check()

    def test_wrong_source_or_run_fails(self):
        with self.assertRaisesRegex(ValueError, "receipt"):
            verify(self.root, self.anchor, "2" * 40, self.run)
        with self.assertRaisesRegex(ValueError, "receipt"):
            verify(self.root, self.anchor, self.commit, self.run + "2")

    def test_replaced_manifest_and_unexpected_entries(self):
        self.manifest.write_text("".join(reversed(self.lines)), encoding="ascii")
        with self.assertRaisesRegex(ValueError, "publishing job"):
            self.check()
        for lines in [self.lines[:-1], self.lines + self.lines[:1], ["0" * 64 + "  ../other\n"]]:
            with self.subTest(lines=lines):
                self.manifest.write_text("".join(lines), encoding="ascii")
                self.anchor = sha256(self.manifest)
                with self.assertRaisesRegex(ValueError, "manifest"):
                    self.check()

    def test_unlisted_or_missing_asset_fails(self):
        extra = self.root / "other"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "eight"):
            self.check()
        extra.unlink()
        self.receipt.unlink()
        with self.assertRaisesRegex(ValueError, "eight"):
            self.check()
