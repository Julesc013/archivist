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
                        "directory_cache_probe": {
                            "entries": 1126,
                            "cache_limits": {
                                "max_entries": 8192,
                                "max_key_value_bytes": 8388608,
                                "accounted_key_value_bytes": 113094,
                            },
                        },
                        "measurement": {
                            "memory": {"after_plan": {"peak_rss_bytes": 40431616}},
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
                                name: {
                                    "seconds": 0.01,
                                    "rows_returned": 100,
                                    "response_kind": "page",
                                }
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

    def test_each_native_extension_is_required(self):
        for name in ("everything", "btrfs", "ltfs", "scaling"):
            with self.subTest(extension=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                next((inputs / ("extension-" + name)).rglob(name + ".json")).unlink()
                with self.assertRaisesRegex(ValueError, "exactly one " + name):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_all_evidence_classes_are_bound_to_commit_and_product_version(self):
        reports = (
            "browser-chromium/native/gui-validation.json",
            "browser-firefox/native/gui-validation.json",
            "browser-webkit/native/gui-validation.json",
            "browser-chromium/fallback/gui-validation.json",
            "qualified-distributions/dist/build-receipt.json",
            "qualified-distributions/packaging-validation.json",
            "qualified-distributions/python-distribution-check/qualification.json",
            "python38-distribution-proof/qualification.json",
            "extension-everything/extension-validation/everything.json",
            "extension-btrfs/btrfs.json",
            "extension-ltfs/ltfs.json",
            "extension-scaling/scaling.json",
        )
        for report in reports:
            for field, invalid, error in (
                ("source_commit", "b" * 40, "different commit"),
                ("product_version", "0.0.1", "version mismatch"),
            ):
                with self.subTest(
                    report=report, field=field
                ), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    inputs, commit = self.fixture(root)
                    path = inputs / report
                    row = json.loads(path.read_text())
                    (row[0] if isinstance(row, list) else row)[field] = invalid
                    path.write_text(json.dumps(row))
                    with self.assertRaisesRegex(ValueError, error):
                        prepare_release.prepare(
                            inputs, root / "out", commit, "https://example.invalid/run"
                        )
                    self.assertFalse((root / "out").exists())

    def test_pass_label_cannot_hide_missing_native_work_or_cleanup(self):
        changes = (
            ("everything", "checks", [], "coverage"),
            ("everything", "executables", {}, "identities"),
            ("btrfs", "success", False, "incomplete"),
            ("btrfs", "cleanup_complete", False, "cleanup"),
            ("ltfs", "dummy_io", True, "physical tape"),
            ("ltfs", "physical_tape_qualification", "PASS", "physical tape"),
            ("scaling", "million_only", False, "million-entry"),
            ("scaling", "source_unchanged_during_run", False, "source identity"),
            ("scaling", "working_tree_still_matches_tested_snapshot", False, "source identity"),
            ("scaling", "temporary_root_exists_after_cleanup", True, "cleanup"),
        )
        for name, field, value, error in changes:
            with self.subTest(
                extension=name, field=field
            ), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = next((inputs / ("extension-" + name)).rglob(name + ".json"))
                row = json.loads(path.read_text())
                row[field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, error):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_million_entry_report_requires_counts_invariants_and_query_evidence(self):
        for field, value in (
            ("counts", {"files": 999_999, "directories": 1126}),
            ("recorded_members", 1_000_000),
            ("invariants", {}),
            ("queries", {}),
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs, commit = self.fixture(root)
                path = inputs / "extension-scaling/scaling.json"
                row = json.loads(path.read_text())
                row["runs"][0]["measurement"][field] = value
                path.write_text(json.dumps(row))
                with self.assertRaisesRegex(ValueError, "invariants are incomplete"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
                self.assertFalse((root / "out").exists())

    def test_duplicate_extension_reports_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "extension-btrfs/btrfs.json"
            extra = path.parent / "old/btrfs.json"
            extra.parent.mkdir()
            extra.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError, "exactly one btrfs"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_portable_probe_must_cover_the_actual_built_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            path = inputs / "qualified-distributions/packaging-validation.json"
            rows = json.loads(path.read_text())
            rows[0]["sha256"] = "0" * 64
            path.write_text(json.dumps(rows))
            with self.assertRaisesRegex(ValueError, "qualified bytes"):
                prepare_release.prepare(inputs, root / "out", commit, "https://example.invalid/run")
            self.assertFalse((root / "out").exists())

    def test_missing_changelog_refuses_before_output_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, commit = self.fixture(root)
            (root / "CHANGELOG.md").write_text("# No current entry\n")
            with mock.patch.object(prepare_release, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "Changelog"):
                    prepare_release.prepare(
                        inputs, root / "out", commit, "https://example.invalid/run"
                    )
            self.assertFalse((root / "out").exists())

    def test_duplicate_json_fields_are_not_silently_overridden(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            path.write_text('{"state":"FAIL","state":"PASS"}')
            with self.assertRaisesRegex(ValueError, "Duplicate evidence field"):
                prepare_release.read(path)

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
