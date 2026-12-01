"""Release preparation rejects failed/stale evidence and changed qualified bytes."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archivist import __version__
from scripts import prepare_release


class ReleasePreparationTests(unittest.TestCase):
    def fixture(self, root):
        inputs = root / "inputs"
        commit = "a" * 40

        def write(name, value):
            path = inputs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(value, dict):
                value = {"source_commit": commit, "product_version": __version__, **value}
            path.write_text(json.dumps(value), encoding="utf-8")

        write(
            "tests-linux/native-validation.json",
            {
                "source_commit": commit,
                "product_version": __version__,
                "run": 1,
                "failed": 0,
                "errors": 0,
            },
        )
        for engine in ("chromium", "firefox", "webkit"):
            write(
                "browser-" + engine + "/native/gui-validation.json",
                {
                    "status": "PASS",
                    "browser": engine,
                    "browser_version": "fixture",
                },
            )
        write(
            "browser-chromium/fallback/gui-validation.json",
            {
                "status": "PASS",
                "forced_dialog_fallback": True,
            },
        )
        qualified = inputs / "qualified-distributions"
        artifacts = []
        for name, directory in (
            ("portable.zip", "dist"),
            ("portable.tar.gz", "dist"),
            ("installed.whl", "python-distribution-check"),
            ("source.tar.gz", "python-distribution-check"),
        ):
            path = qualified / directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic distribution gate fixture: " + name.encode("ascii"))
            artifacts.append(
                {"file": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            )
        write(
            "qualified-distributions/dist/build-receipt.json",
            {
                "version": __version__,
                "artifacts": artifacts[:2],
            },
        )
        write(
            "qualified-distributions/python-distribution-check/qualification.json",
            {
                "state": "PASS",
                "product_version": __version__,
                "artifacts": artifacts[2:],
            },
        )
        write(
            "python38-distribution-proof/qualification.json",
            {
                "state": "PASS",
                "product_version": __version__,
            },
        )
        write(
            "qualified-distributions/packaging-validation.json",
            [
                {
                    "isolated_launcher": "PASS",
                    "source_commit": commit,
                    "product_version": __version__,
                    "archive": row["file"],
                    "sha256": row["sha256"],
                }
                for row in artifacts[:2]
            ],
        )
        write(
            "extension-everything/extension-validation/everything.json",
            {
                "state": "PASS",
                "qualification": "native-live-everything",
                "version": "fixture",
                "checks": ["native fixture check " + str(i) for i in range(5)],
                "executables": {"Everything.exe": "a" * 64, "es.exe": "b" * 64},
            },
        )
        write(
            "extension-btrfs/btrfs.json",
            {
                "state": "PASS",
                "format": "ArchivistBtrfsQualification/1",
                "success": True,
                "cleanup_complete": True,
                "checks": [
                    {"name": "native fixture check " + str(i), "status": "PASS"} for i in range(10)
                ],
            },
        )
        write(
            "extension-ltfs/ltfs.json",
            {
                "state": "PASS",
                "qualification": "native-ltfs-file-backend",
                "dummy_io": False,
                "physical_tape_qualification": "NOT_PERFORMED",
                "checks": ["native fixture check " + str(i) for i in range(9)],
            },
        )
        write(
            "extension-scaling/scaling.json",
            {
                "state": "PASS",
                "million_only": True,
                "implementation_frozen": True,
                "source_unchanged_during_run": True,
                "working_tree_still_matches_tested_snapshot": True,
                "temporary_root_exists_after_cleanup": False,
                "tested_source_sha256": {"source/__init__.py": "c" * 64},
                "runs": [
                    {
                        "status": "COMPLETE",
                        "fixture": {"expected_files": 1_000_000},
                        "directory_cache_probe": {"entry_count": 1126},
                        "measurement": {
                            "counts": {"files": 1_000_000, "directories": 1126},
                            "recorded_members": 1_001_126,
                            "invariants": {
                                name: True
                                for name in (
                                    "counts_match_fixture",
                                    "membership_covers_each_file_and_directory",
                                    "exact_once_reported",
                                    "package_query_totals_match_plan",
                                    "expected_last_page_count",
                                    "acquisition_complete",
                                    "plan_ready",
                                )
                            },
                            "queries": {
                                name: {}
                                for name in (
                                    "first_package_page",
                                    "last_package_page",
                                    "package_detail",
                                    "first_member_page",
                                    "review_page",
                                    "estimate_page",
                                    "duplicate_coverage",
                                )
                            },
                        },
                    }
                ],
            },
        )
        (root / "CHANGELOG.md").write_text("## [" + __version__ + "]\nFixture release.\n")
        return inputs, commit

    def test_changed_distribution_is_rejected_before_assets_are_created(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            (inputs / "qualified-distributions/dist/portable.zip").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_stale_commit_evidence_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, _ = self.fixture(root)
            with self.assertRaisesRegex(ValueError, "different commit"):
                prepare_release.prepare(
                    inputs, root / "out", "b" * 40, "https://example.invalid/run"
                )
            self.assertFalse((root / "out").exists())

    def test_success_seals_all_assets_and_retains_exact_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            with mock.patch.object(prepare_release, "ROOT", root):
                receipt = prepare_release.prepare(
                    inputs, root / "out", commit, "https://example.invalid/run"
                )
            self.assertEqual(receipt["source_commit"], commit)
            self.assertEqual(receipt["physical_tape_qualification"], "NOT_PERFORMED")
            self.assertEqual(
                set(receipt["extension_qualifications"]), {"everything", "btrfs", "ltfs", "scaling"}
            )
            out = root / "out"
            sealed = set()
            for line in (out / "SHA256SUMS").read_text().splitlines():
                expected, name = line.split("  ", 1)
                self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), expected)
                sealed.add(name)
            self.assertEqual(sealed, {path.name for path in out.iterdir()} - {"SHA256SUMS"})
            self.assertIn(commit, (root / "release-notes.md").read_text())
