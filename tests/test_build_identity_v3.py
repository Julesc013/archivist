"""A distributed development build keeps its identity outside Git."""

import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from archivist import _version as build
from scripts import prepare_release
from scripts.release_channel import requested_channel

SHA = "0123456789abcdef" * 2 + "12345678"
ALPHA = "3.0.0-alpha.g0123456789ab"


class BuildIdentity(unittest.TestCase):
    def test_product_package_and_publication_are_separate(self):
        self.assertEqual(build.product_version("3.0.0-alpha", SHA), ALPHA)
        self.assertEqual(build.package_version(ALPHA), "3.0.0a0+g0123456789ab")
        self.assertEqual(build.product_version("3.0.0-beta.1", SHA), "3.0.0-beta.1")
        self.assertEqual(build.product_version("3.0.0", SHA), "3.0.0")
        with mock.patch.object(prepare_release, "__commit__", SHA):
            self.assertEqual(prepare_release.assembly_channel(ALPHA, SHA), "development")
            with self.assertRaises(ValueError):
                prepare_release.assembly_channel(ALPHA, SHA[:-1] + "0")
            with self.assertRaises(ValueError):
                prepare_release.assembly_channel(ALPHA + ".dirty", SHA)
        for marker in ("[release]", "[prerelease]", ""):
            with self.assertRaises(ValueError):
                requested_channel(ALPHA, marker)

    def test_detached_copy_ignores_ambient_ci_and_neighbouring_repository(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"GITHUB_SHA": SHA}):
            root = Path(tmp)
            (root / ".git").mkdir()
            with mock.patch.object(build, "STAMP", "$" + "Format:%H$"):
                self.assertEqual(build.revision(root / "copy"), "unknown")
                with mock.patch("subprocess.check_output", side_effect=FileNotFoundError):
                    self.assertEqual(build.revision(root), "unknown")
                with mock.patch(
                    "subprocess.check_output", return_value=b"# branch.oid (initial)\n"
                ):
                    self.assertEqual(build.revision(root), "unknown")
            self.assertEqual(build.product_version("3.0.0-alpha", "unknown"), "3.0.0-alpha.unknown")
            with self.assertRaises(ValueError):
                build.freeze(b"", "bad revision")

    @unittest.skipUnless(shutil.which("git"), "Git checkout fixture requires Git")
    def test_real_checkout_changes_dirty_flag_and_freezes_without_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "source"
            source.mkdir()
            path = source / "_version.py"
            # Also runnable from an already stamped portable kit.
            data = Path(build.__file__).read_bytes()
            marker = b"$" + b"Format:%H$"

            data = re.sub(rb'^STAMP = ".*"$', b'STAMP = "' + marker + b'"', data, flags=re.M)
            path.write_bytes(data)
            (root / ".gitattributes").write_text("source/_version.py export-subst\n")

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=Fixture",
                        "-c",
                        "user.email=fixture@example.invalid",
                        "-c",
                        "commit.gpgSign=false",
                        "-c",
                        "core.autocrlf=false",
                        *args,
                    ],
                    cwd=root,
                    env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
                )

            git("init", "-q")
            git("add", ".")
            git("commit", "-qm", "first")
            first = git("rev-parse", "HEAD").decode().strip()
            self.assertEqual(runpy.run_path(str(path))["REVISION"], first)
            (source / "new.py").write_bytes(b"# new\n")
            self.assertEqual(runpy.run_path(str(path))["REVISION"], first + ".dirty")
            git("add", ".")
            self.assertEqual(runpy.run_path(str(path))["REVISION"], first + ".dirty")
            git("commit", "-qm", "second")
            second = git("rev-parse", "HEAD").decode().strip()
            self.assertNotEqual(first, second)
            self.assertEqual(runpy.run_path(str(path))["REVISION"], second)
            frozen = build.freeze(data, first)
            self.assertEqual(build.freeze(frozen, second), frozen)
            self.assertIn(frozen, git("archive", "--format=tar", "HEAD~1"))
            path.write_bytes(frozen)
            with mock.patch(
                "subprocess.check_output", side_effect=AssertionError("unexpected Git")
            ):
                self.assertEqual(runpy.run_path(str(path))["__commit__"], first)
