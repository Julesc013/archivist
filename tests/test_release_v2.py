"""Reject unsealed distribution code before any extracted launcher is executed."""

import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts.check_release import verify
from scripts import build_release
from scripts.release_support import extract_plain_tar


class ReleaseSealTests(unittest.TestCase):
    def test_launcher_report_binds_observed_version_bytes_and_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            contents = b'raise RuntimeError("must not execute")\n'
            archive = self.archive(
                Path(temp), hashlib.sha256(contents).hexdigest() + "  archivist.py\n"
            )
            response = mock.Mock(returncode=0, stdout=json.dumps({"version": "2.1.0"}), stderr="")
            with mock.patch.dict(os.environ, {"GITHUB_SHA": "a" * 40}):
                with mock.patch("scripts.check_release.subprocess.run", return_value=response):
                    report = verify(archive)
            self.assertEqual(report["source_commit"], "a" * 40)
            self.assertEqual(report["product_version"], "2.1.0")
            self.assertEqual(report["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_portable_receipts_retain_provenance_without_changing_repeated_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "archivist.py"
            source.write_bytes(b"# owned release input\n")
            with mock.patch.object(build_release, "ROOT", root), mock.patch.object(
                build_release, "inputs", return_value=[source]
            ):
                with mock.patch.dict(os.environ, {"GITHUB_SHA": "c" * 40}), mock.patch.object(
                    build_release, "__commit__", "c" * 40
                ):
                    first = build_release.build(root / "first", build_release.DEFAULT_EPOCH)
                    second = build_release.build(root / "second", build_release.DEFAULT_EPOCH)
            self.assertEqual(first["source_commit"], "c" * 40)
            self.assertEqual(first["product_version"], build_release.__version__)
            self.assertEqual(first, second)
            for row in first["artifacts"]:
                self.assertEqual(
                    (root / "first" / row["file"]).read_bytes(),
                    (root / "second" / row["file"]).read_bytes(),
                )

    def test_build_cannot_claim_another_ci_revision(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(
            os.environ, {"GITHUB_SHA": "c" * 40}
        ), mock.patch.object(build_release, "__commit__", "a" * 40):
            output = Path(temp) / "out"
            with self.assertRaisesRegex(ValueError, "CI commit"):
                build_release.build(output, build_release.DEFAULT_EPOCH)
            self.assertFalse(output.exists())

    def test_tar_links_and_traversal_are_refused_before_any_write(self):
        for kind, name in (
            (tarfile.SYMTYPE, "safe/link"),
            (tarfile.REGTYPE, "../escape"),
            (tarfile.REGTYPE, "C:escape"),
        ):
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as temp:
                    root = Path(temp)
                    encoded = io.BytesIO()
                    with tarfile.open(fileobj=encoded, mode="w") as archive:
                        entry = tarfile.TarInfo(name)
                        entry.type = kind
                        entry.linkname = "/outside" if kind == tarfile.SYMTYPE else ""
                        archive.addfile(entry)
                    encoded.seek(0)
                    with tarfile.open(fileobj=encoded, mode="r") as archive:
                        with self.assertRaises(ValueError):
                            extract_plain_tar(archive, root / "new")
                    self.assertEqual(list((root / "new").iterdir()), [])

    def test_zip_drive_relative_path_is_not_a_release_member(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "unsafe.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("C:escape", b"x")
            with mock.patch("scripts.check_release.subprocess.run") as run:
                with self.assertRaises(ValueError):
                    verify(path)
                run.assert_not_called()

    def archive(self, root, seal, extra=False):
        path = root / "candidate.zip"
        with zipfile.ZipFile(path, "w") as out:
            out.writestr("candidate/archivist.py", b'raise RuntimeError("must not execute")\n')
            out.writestr("candidate/SHA256SUMS", seal)
            if extra:
                out.writestr("candidate/unsealed.py", b"pass\n")
        return path

    def test_empty_seal_rejects_before_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = self.archive(Path(temp), "")
            with mock.patch("scripts.check_release.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "exactly all source files"):
                    verify(archive)
                run.assert_not_called()

    def test_extra_unsealed_file_rejects_before_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            sha = hashlib.sha256(b'raise RuntimeError("must not execute")\n').hexdigest()
            archive = self.archive(Path(temp), sha + "  archivist.py\n", extra=True)
            with mock.patch("scripts.check_release.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "exactly all source files"):
                    verify(archive)
                run.assert_not_called()

    def test_duplicate_checksum_entry_rejects_before_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            sha = hashlib.sha256(b'raise RuntimeError("must not execute")\n').hexdigest()
            archive = self.archive(Path(temp), (sha + "  archivist.py\n") * 2)
            with mock.patch("scripts.check_release.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "Unsafe seal path"):
                    verify(archive)
                run.assert_not_called()
