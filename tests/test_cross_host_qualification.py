"""Owned ZIP attacks and a real tiny corpus exercise the release qualifier itself."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile

from archivist import __version__, recovery
from archivist.util import Problem, canonical
from scripts import patch_release_support as gate
from scripts import qualify_cross_host as cross
from test_core import Fixture
import test_native_metadata


class CrossHostCorpusBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="archivist-cross-attacks-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.commit = "a" * 40
        helper = b"not executed by extraction"
        self.body = helper
        digest = hashlib.sha256(helper).hexdigest()
        self.manifest = {
            "format": "ArchivistCrossHostCorpus/2",
            "source_commit": self.commit,
            "source_head_sha": self.commit,
            "source_tree_sha": "b" * 40,
            "source_dirty": False,
            "development_only": True,
            "product_version": __version__,
            "host": "linux",
            "source_refusals": [
                {
                    "scenario": "case-collision",
                    "state": "PASS",
                    "code": "SOURCE_ERRORS",
                    "reason_code": "PORTABLE_COLLISION",
                    "output_created": False,
                    "source_payload_unchanged": True,
                }
            ],
            "entries": [],
            "files": [],
        }
        for name, profile in (
            ("ordinary", recovery.BASE_PROFILE),
            ("xattrs", recovery.XATTR_PROFILE),
            ("mixed", recovery.BASE_PROFILE),
        ):
            fixture = {
                "profile": profile,
                "namespace": "owned-source",
                "files": {
                    "plain.txt": {
                        "bytes": len(helper),
                        "sha256": digest,
                        "mtime_ns": 0,
                        "mode": 0o600,
                    }
                },
                "directories": [""],
                "metadata": {},
            }
            if name == "xattrs":
                fixture["xattr"] = {
                    "path": "plain.txt",
                    "name": "user.archivist-cross-host",
                    "value_hex": "00ff",
                }
            self.manifest["entries"].append(
                {
                    "name": name,
                    "archive": "sets/" + name,
                    "fixture": fixture,
                    "helper_sha256": digest,
                }
            )
            self.manifest["files"].append(
                {"name": "sets/" + name + "/RESTORE.py", "bytes": len(helper), "sha256": digest}
            )

    def archive(self, manifest=None, *, raw=None, extra=None, mode=None, body=None):
        document = self.manifest if manifest is None else manifest
        path = self.root / ("corpus-" + str(len(list(self.root.glob("*.zip")))) + ".zip")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("CORPUS.json", canonical(document) if raw is None else raw)
                for index, row in enumerate(document.get("files", self.manifest["files"])):
                    info = zipfile.ZipInfo(row["name"])
                    if mode is not None and index == 0:
                        info.create_system = 3
                        info.external_attr = mode << 16
                    archive.writestr(info, self.body if body is None else body)
                if extra:
                    archive.writestr(extra, b"unlisted")
        return path

    def rejected_before_output(self, archive, *, code=None):
        target = self.root / "uncreated"
        with self.assertRaises(Problem) as error:
            cross.extract(archive, target, self.commit)
        if code:
            self.assertEqual(error.exception.code, code)
        self.assertFalse(target.exists())

    def test_valid_inventory_extracts_only_declared_bytes(self):
        target = self.root / "valid"
        result = cross.extract(self.archive(), target, self.commit)
        self.assertEqual(result["source_commit"], self.commit)
        self.assertEqual((target / "sets/ordinary/RESTORE.py").read_bytes(), self.body)
        self.assertEqual(len([path for path in target.rglob("*") if path.is_file()]), 3)

    def test_untrusted_zip_paths_aliases_and_special_members_refuse_before_writes(self):
        for name in (
            "../escape",
            "/absolute",
            "sets/ordinary/../escape",
            "sets/ordinary/CON",
            "sets/ordinary/trailing.",
            "sets/ordinary/C:stream",
            "sets\\ordinary\\escape",
            "sets/ordinary/control\nname",
            "sets/ordinary/RESTORE.py",
            "sets/ordinary/restore.PY",
            "sets/ordinary/RESTORE.py/child",
        ):
            with self.subTest(name=name):
                self.rejected_before_output(self.archive(extra=name))
        for mode in (stat.S_IFLNK | 0o777, stat.S_IFIFO | 0o600, stat.S_IFDIR | 0o700):
            with self.subTest(mode=mode):
                self.rejected_before_output(self.archive(mode=mode), code="CROSS_MEMBER")
        self.assertFalse((self.root / "escape").exists())

    def test_json_duplicates_nonfinite_wrong_shapes_and_inventory_types_refuse(self):
        for raw in (
            b"[]",
            b"null",
            b'{"format":"first","format":"second"}',
            b'{"value":NaN}',
            b"\xff",
        ):
            with self.subTest(raw=raw):
                self.rejected_before_output(self.archive(raw=raw), code="CROSS_MANIFEST")
        mutations = (
            lambda d: d.update(entries=[]),
            lambda d: d["entries"].pop(),
            lambda d: d.update(source_head_sha="c" * 40),
            lambda d: d.update(source_dirty="false"),
            lambda d: d["files"][0].update(bytes=True),
            lambda d: d["files"][0].update(bytes=-1),
            lambda d: d["files"][0].update(sha256="wrong"),
            lambda d: d["entries"][0].update(fixture=[]),
            lambda d: d["entries"][0]["fixture"].update(namespace="../escape"),
            lambda d: d["entries"][0]["fixture"].update(
                metadata={
                    "": {
                        "attributes": {},
                        "streams": {"../escape": {"bytes": 0, "sha256": "0" * 64}},
                    }
                }
            ),
            lambda d: d["entries"][0]["fixture"].update(
                metadata={"": {"attributes": {"name": "not base64!"}, "streams": {}}}
            ),
            lambda d: d.update(source_refusals=[]),
        )
        for mutation in mutations:
            document = copy.deepcopy(self.manifest)
            mutation(document)
            with self.subTest(document=document):
                self.rejected_before_output(self.archive(document))

    def test_hash_length_and_expanded_budgets_are_enforced(self):
        document = copy.deepcopy(self.manifest)
        document["files"][0]["bytes"] += 1
        self.rejected_before_output(self.archive(document), code="CROSS_LENGTH")
        archive = self.archive(body=b"x" * len(self.body))
        with self.assertRaises(Problem) as error:
            cross.extract(archive, self.root / "owned-partial", self.commit)
        self.assertEqual(error.exception.code, "CROSS_HASH")
        self.assertFalse((self.root / "escape").exists())
        archive = self.archive()
        with mock.patch.object(cross, "MAX_CORPUS_BYTES", 1):
            self.rejected_before_output(archive, code="CROSS_LIMIT")
        with mock.patch.object(cross, "MAX_MEMBERS", 1):
            self.rejected_before_output(archive, code="CROSS_MEMBER")

    def test_mixed_recovery_rejects_extra_missing_and_wrong_kind(self):
        fixture = self.manifest["entries"][0]["fixture"]
        root = self.root / fixture["namespace"]
        root.mkdir()
        with self.assertRaises(Problem):
            cross._check_mixed_tree(self.root, fixture)
        file = root / "plain.txt"
        file.write_bytes(self.body)
        cross._check_mixed_tree(self.root, fixture)
        extra = root / "unexpected"
        extra.mkdir()
        with self.assertRaises(Problem):
            cross._check_mixed_tree(self.root, fixture)
        extra.rmdir()
        file.unlink()
        file.mkdir()
        with self.assertRaises(Problem):
            cross._check_mixed_tree(self.root, fixture)

    def test_mixed_payload_checks_actual_method_size_and_count_before_restore(self):
        path = self.root / "payload.zip"
        with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("fixture/name", b"A" * 3000)
        receipt = dict(codec="zip-deflate", member_count=1, logical_bytes=3000)
        self.assertEqual(cross._mixed_zip_bytes(path, receipt), 3000)
        for change in (dict(codec="zip-store"), dict(logical_bytes=0), dict(member_count=2)):
            with self.subTest(change=change), self.assertRaises(Problem):
                cross._mixed_zip_bytes(path, {**receipt, **change})
        with mock.patch.object(cross, "MAX_MIXED_BYTES", 2999), self.assertRaises(Problem):
            cross._mixed_zip_bytes(path, receipt)

    def test_mixed_seven_limits_stream_size_method_and_crc_before_restore(self):
        import io
        from archivist import seven

        path = self.root / "payload.7z"
        with path.open("w+b") as raw:
            writer = seven.Writer(raw, "7z-copy", 0)
            writer.add("fixture/file", 3000, io.BytesIO(b"A" * 3000))
            writer.finish()
        receipt = dict(codec="7z-copy", member_count=1, logical_bytes=3000)
        self.assertEqual(cross._mixed_seven_bytes(path, receipt), 3000)
        for change in (dict(codec="7z-lzma2"), dict(member_count=2), dict(logical_bytes=2999)):
            with self.subTest(change=change), self.assertRaises(Problem):
                cross._mixed_seven_bytes(path, {**receipt, **change})
        with path.open("r+b") as raw:
            raw.seek(32)
            raw.write(b"B")
        with self.assertRaisesRegex(Problem, "Invalid nested"):
            cross._mixed_seven_bytes(path, receipt)

    def test_helper_mismatch_refuses_before_any_child_process(self):
        bundle = self.root / "bundle"
        bundle.mkdir()
        (bundle / "RESTORE.py").write_bytes(b"raise RuntimeError('untrusted')")
        with mock.patch.object(
            cross.subprocess, "run", side_effect=AssertionError("Untrusted child executed")
        ):
            with self.assertRaises(Problem) as error:
                cross._restore(bundle, self.root / "output", self.root / "scratch")
        self.assertEqual(error.exception.code, "CROSS_HELPER")

    def test_native_compatibility_refusal_requires_exact_reason_and_no_publication(self):
        # JSON escaping must not make the wrong-destination attack a no-op on
        # any host (Windows paths also contain escaped backslashes).
        destination = self.root / "output-\u2603"
        bundle, scratch = self.root / "archive", self.root / "scratch"
        bundle.mkdir()
        # Only the consent prelude is exercised in this diagnostic fixture.
        (bundle / "ARCHIVE.json").write_bytes(b"{}\n")
        scratch.mkdir()
        review = {
            "scratch": str(scratch),
            "scratch_identity": recovery.directory_identity(scratch),
            "restore": recovery.write_review(bundle, destination),
            "archive_read_only": str(bundle),
            "os_read_only_changed": False,
        }
        prelude = json.dumps(review, indent=2) + "\n"
        wrong_destination = copy.deepcopy(review)
        wrong_destination["restore"]["output"] = str(self.root / "other")
        wrong_destination_prelude = json.dumps(wrong_destination, indent=2) + "\n"
        self.assertNotEqual(wrong_destination_prelude, prelude)
        for profile, reason in (
            (
                recovery.APPLE_PROFILE,
                "Apple forks require native macOS APIs; choose portable or discard recovery explicitly",
            ),
            (
                recovery.WINDOWS_PROFILE,
                "Windows ADS require native Windows APIs; choose portable or discard recovery explicitly",
            ),
        ):
            diagnostic = "ERROR: " + reason + "\n"
            process = subprocess.CompletedProcess([], 1, "", prelude + diagnostic)
            self.assertEqual(cross._native_refusal(process, destination, profile)["state"], "PASS")
            for bad in (
                subprocess.CompletedProcess([], 1, "", prelude + "ERROR: unsupported checksum"),
                subprocess.CompletedProcess([], 2, "", process.stderr),
                subprocess.CompletedProcess([], 0, "", process.stderr),
                subprocess.CompletedProcess([], 1, '{"state":"RESTORED_VERIFIED"}', process.stderr),
                subprocess.CompletedProcess([], 1, "", diagnostic),
                subprocess.CompletedProcess([], 1, "", "unexpected text\n" + process.stderr),
                subprocess.CompletedProcess([], 1, "", process.stderr + "unexpected text\n"),
                subprocess.CompletedProcess([], 1, "", "{}\n" + diagnostic),
                subprocess.CompletedProcess(
                    [],
                    1,
                    "",
                    json.dumps({**review, "os_read_only_changed": True}) + "\n" + diagnostic,
                ),
                subprocess.CompletedProcess(
                    [],
                    1,
                    "",
                    wrong_destination_prelude + diagnostic,
                ),
            ):
                with self.subTest(profile=profile, stderr=bad.stderr, returncode=bad.returncode):
                    with self.assertRaises(Problem):
                        cross._native_refusal(bad, destination, profile)
            destination.mkdir()
            with self.assertRaises(Problem):
                cross._native_refusal(process, destination, profile)
            destination.rmdir()
            partial = self.root / ("." + destination.name + ".partial-unexpected")
            partial.mkdir()
            with self.assertRaises(Problem):
                cross._native_refusal(process, destination, profile)
            partial.rmdir()

    def test_independent_metadata_oracle_reports_loss_without_claiming_fidelity(self):
        fixture = self.manifest["entries"][0]["fixture"]
        target = self.root / "output" / fixture["namespace"]
        target.mkdir(parents=True)
        (target / "plain.txt").write_bytes(self.body)
        oracle = cross._ordinary_metadata(target.parent, fixture)
        self.assertEqual(oracle["fields_checked"], 2)
        self.assertEqual(oracle["state"], "DEGRADED")
        self.assertTrue(oracle["mismatches"])


class CrossHostStandaloneRefusalTests(Fixture):
    # Synthetic sealed native metadata exercises the real isolated reader CLI;
    # this does not claim native capture or native API qualification.
    bundle = test_native_metadata.NativeMetadataFormatTests.bundle
    tar_bytes = test_native_metadata.NativeMetadataFormatTests.tar_bytes
    reseal = test_native_metadata.NativeMetadataFormatTests.reseal
    native_bundle = test_native_metadata.NativeMetadataFormatTests.native_bundle
    write_row = test_native_metadata.NativeMetadataFormatTests.write_row

    def test_actual_isolated_reader_refusal_includes_review_and_qualifies(self):
        profile = recovery.WINDOWS_PROFILE if sys.platform != "win32" else recovery.APPLE_PROFILE
        bundle = self.native_bundle(profile)
        destination = self.base / "refused-output"
        original = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in bundle.iterdir()
            if path.is_file()
        }
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(bundle / "RESTORE.py"),
                str(bundle),
                "--to",
                str(destination),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                "--permissions",
                "--native-metadata",
                "native",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 1, process.stdout + process.stderr)
        self.assertTrue(process.stderr.startswith("{\n"), process.stderr)
        self.assertEqual(
            cross._native_refusal(process, destination, profile)["outcome"],
            "EXPLICIT_NATIVE_REFUSAL",
        )
        self.assertEqual(
            original,
            {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in bundle.iterdir()
                if path.is_file()
            },
        )


@unittest.skipUnless(
    sys.platform.startswith("linux"), "Actual Linux corpus requires Linux xattr APIs"
)
class CrossHostActualLinuxTests(unittest.TestCase):
    def test_owned_linux_corpus_restores_with_independent_oracles_and_explicit_provenance(self):
        with tempfile.TemporaryDirectory(prefix="archivist-cross-real-") as td:
            area = Path(td)
            created = cross.create(area / "cross-host-linux.zip", allow_dirty=True)
            report = cross.verify(
                area, area / "report.json", allow_dirty=True, expected_hosts=("linux",)
            )
            self.assertEqual(created["state"], "PASS")
            self.assertEqual(report["state"], "PASS")
            self.assertTrue(created["development_only"])
            self.assertTrue(report["development_only"])
            self.assertTrue(report["source_unchanged_during_run"])
            self.assertTrue(report["cleanup_complete"])
            self.assertFalse(report["hardware_qualified"])
            self.assertEqual(
                {row["scenario"] for row in report["cells"]}, {"ordinary", "xattrs", "mixed"}
            )
            self.assertEqual(len(report["cells"]), 3)
            mixed = next(row for row in report["cells"] if row["scenario"] == "mixed")
            self.assertEqual(
                mixed["data_codecs"], ["7z-copy", "7z-lzma2", "none", "zip-deflate", "zip-store"]
            )
            self.assertEqual(mixed["oracle"]["directories"], 6)
            self.assertEqual(mixed["oracle"]["ordinary_files"], 7)
            self.assertEqual(mixed["selection"]["ordinary_files"], 5)
            self.assertEqual(mixed["selection"]["logical_bytes"], 184120)
            self.assertTrue(mixed["selection"]["exact_tree"])
            with self.assertRaises(ValueError):
                gate._cross_cell({k: v for k, v in mixed.items() if k != "selection"}, sys.platform)
            for row in report["cells"]:
                # Exercise the independent release validator against real reader output.
                self.assertEqual(gate._cross_cell(row, sys.platform), row["ordinary_metadata"])
                self.assertEqual(row["outcome"], "RESTORED_VERIFIED")
                self.assertEqual(row["ordinary_metadata"]["state"], "VERIFIED")
                self.assertEqual(
                    row["ordinary_metadata"]["fields_checked"],
                    14 if row["scenario"] == "mixed" else 10,
                )
            self.assertEqual(
                report["corpora"][0]["source_refusals"][0]["reason_code"], "PORTABLE_COLLISION"
            )
            self.assertEqual(json.loads((area / "report.json").read_text())["state"], "PASS")
            sentinel = (area / "report.json").read_bytes()
            with self.assertRaises(Problem):
                cross.verify(
                    area, area / "report.json", allow_dirty=True, expected_hosts=("linux",)
                )
            self.assertEqual((area / "report.json").read_bytes(), sentinel)


if __name__ == "__main__":
    unittest.main()
