"""Stable and pre-stable publication must agree with the package and operator intent."""

import unittest

from archivist import package_version
from scripts.release_channel import release_channel, requested_channel


class ReleaseChannelTests(unittest.TestCase):
    def test_semver_and_python_names(self):
        for version, distribution, channel, marker in [
            ("2.4.4", "2.4.4", "stable", "[release]"),
            ("2.5.0-rc.1", "2.5.0rc1", "prerelease", "[prerelease]"),
            ("3.0.0-beta.1", "3.0.0b1", "prerelease", "[prerelease]"),
            ("3.0.0-beta.2", "3.0.0b2", "prerelease", "[prerelease]"),
            ("3.0.0-beta.12", "3.0.0b12", "prerelease", "[prerelease]"),
            ("3.0.0-rc.1", "3.0.0rc1", "prerelease", "[prerelease]"),
            ("3.0.0", "3.0.0", "stable", "[release]"),
        ]:
            with self.subTest(version=version):
                self.assertEqual(distribution, package_version(version))
                self.assertEqual(channel, release_channel(version))
                self.assertEqual(channel, requested_channel(version, "publish\n\n" + marker))
                other = "[release]" if marker == "[prerelease]" else "[prerelease]"
                for invalid in (other, "", marker + " " + other):
                    with self.assertRaises(ValueError):
                        requested_channel(version, invalid)

    def test_unknown_and_ambiguous_versions_are_never_stable(self):
        for version in (
            "v3.0.0",
            "03.0.0",
            "3.0",
            "3.0.0-rc",
            "3.0.0-rc.0",
            "3.0.0-beta",
            "3.0.0-beta.0",
            "3.0.0-beta.01",
            "3.0.0b1",
            "3.0.0-beta.1+local",
            "3.0.0-alpha.1",
            "3.0.0-beta.1\n",
            "3.0.0-rc.1.2",
            "3.0.0-BETA.1",
        ):
            with self.subTest(version=version), self.assertRaises(ValueError):
                release_channel(version)
