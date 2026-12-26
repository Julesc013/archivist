"""A distributed development build keeps its identity outside Git."""

import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from archivist import _version as build
from scripts import prepare_release
from scripts.release_channel import requested_channel

SHA = "0123456789abcdef" * 2 + "12345678"
ALPHA = "3.0.0-alpha.g0123456789ab"


class BuildIdentity(unittest.TestCase):
    def test_assembly_requires_the_clean_checkout_even_for_numbered_builds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "release"
            for version in (ALPHA, "3.0.0-beta.1", "3.0.0-rc.1", "3.0.0"):
                with mock.patch.object(prepare_release, "__version__", version):
                    for revision in (SHA[:-1] + "0", SHA + ".dirty", "unknown"):
                        with self.subTest(version=version, revision=revision):
                            with mock.patch.object(prepare_release, "REVISION", revision):
                                with self.assertRaisesRegex(ValueError, "clean source revision"):
                                    prepare_release.prepare(
                                        root, output, SHA, "https://example.invalid"
                                    )
                            self.assertFalse(output.exists())

    def test_product_package_and_publication_are_separate(self):
        self.assertEqual(build.product_version("3.0.0-alpha", SHA), ALPHA)
        self.assertEqual(build.package_version(ALPHA), "3.0.0a0+g0123456789ab")
        self.assertEqual(build.product_version("3.0.0-beta.1", SHA), "3.0.0-beta.1")
        self.assertEqual(build.product_version("3.0.0", SHA), "3.0.0")
        with mock.patch.object(prepare_release, "REVISION", SHA):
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

    def test_reused_build_backend_does_not_cache_a_previous_revision(self):
        from importlib import metadata

        try:
            major = int(metadata.version("setuptools").split(".")[0])
            metadata.version("wheel")
        except metadata.PackageNotFoundError:
            self.skipTest("Optional Python build dependencies unavailable")
        if major < 61 or major >= 85:
            self.skipTest("Requires the supported setuptools build range")
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            for name in ("setup.py", "pyproject.toml", "README.md", "LICENSE"):
                shutil.copyfile(root / name, project / name)
            source = project / "source"
            source.mkdir()
            for name in ("__init__.py", "_version.py"):
                shutil.copyfile(root / "source" / name, source / name)
            # One backend process, same build directory, different stamped inputs.
            script = r"""
from pathlib import Path
import re, tarfile, zipfile
from setuptools.build_meta import build_sdist, build_wheel
source = Path("source/_version.py")
out = Path("out").resolve()
out.mkdir()
for digit in ("a", "b"):
    text = re.sub(r'^STAMP = .*$', 'STAMP = "' + digit * 40 + '"', source.read_text(), flags=re.M)
    text = re.sub(r'^BASE_VERSION = .*$', 'BASE_VERSION = "3.0.0-alpha"', text, flags=re.M)
    source.write_text(text)
    expected = "3.0.0a0+g" + digit * 12
    wheel, sdist = build_wheel(str(out)), build_sdist(str(out))
    assert expected in wheel and expected in sdist, (expected, wheel, sdist)
    with zipfile.ZipFile(out/wheel) as archive:
        version = archive.read("archivist/_version.py")
        metadata = archive.read(next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA")))
        assert ("Version: " + expected).encode() in metadata.splitlines()
    with tarfile.open(out/sdist) as archive:
        member = next(m for m in archive if m.name.endswith("/source/_version.py"))
        assert archive.extractfile(member).read() == version
    assert (digit * 40).encode() in version and source.read_text() == text
"""
            result = subprocess.run(
                [sys.executable, "-B", "-c", script],
                cwd=project,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stdout[-1600:].decode(errors="replace"))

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
