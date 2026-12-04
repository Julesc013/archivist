"""Exercise the Actions APT rewrite on owned files, never the host's APT setup."""

from pathlib import Path, PurePosixPath
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/configure-apt.sh"


class ConfigureAptTests(unittest.TestCase):
    def configure_owned(self, root):
        # Execute the actual embedded rewrite, with every absolute Path mapped
        # beneath this test's owned root. No shell, sudo or apt command runs.
        source = SCRIPT.read_text(encoding="utf-8").split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]

        def owned_path(name):
            logical = PurePosixPath(name)
            self.assertTrue(logical.is_absolute())
            self.assertNotIn("..", logical.parts)
            return root.joinpath(*logical.parts[1:])

        with mock.patch("pathlib.Path", owned_path):
            exec(compile(source, str(SCRIPT), "exec"), {})

    def test_observed_mirror_file_indirection_is_rewritten_without_changing_signed_sources(self):
        with tempfile.TemporaryDirectory(prefix="archivist-apt-mirrors-") as temporary:
            root = Path(temporary)
            apt = root / "etc/apt"
            apt.mkdir(parents=True)
            sources = apt / "sources.list"
            # The cancelled Ubuntu 22.04 jobs read this exact mirror-list URI
            # and selected Azure for these suites; full host files were not logged.
            original_sources = "".join(
                "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] "
                "mirror+file:/etc/apt/apt-mirrors.txt "
                + suite
                + " main restricted universe multiverse\n"
                for suite in ("jammy", "jammy-updates", "jammy-backports", "jammy-security")
            )
            sources.write_text(original_sources, encoding="utf-8")
            mirrors = apt / "apt-mirrors.txt"
            original_mirrors = (
                "http://azure.archive.ubuntu.com/ubuntu\tpriority:1\n"
                "https://archive.ubuntu.com/ubuntu\tpriority:2\n"
                "https://security.ubuntu.com/ubuntu\tpriority:3\n"
            )
            mirrors.write_text(original_mirrors, encoding="utf-8")
            self.configure_owned(root)
            self.assertEqual(sources.read_text(encoding="utf-8"), original_sources)
            self.assertEqual(
                mirrors.read_text(encoding="utf-8"),
                original_mirrors.replace(
                    "http://azure.archive.ubuntu.com/ubuntu", "https://archive.ubuntu.com/ubuntu"
                ),
            )
            self.configure_owned(root)
            self.assertEqual(sources.read_text(encoding="utf-8"), original_sources)
            self.assertNotIn("azure.archive.ubuntu.com", mirrors.read_text(encoding="utf-8"))

    def test_direct_list_and_deb822_rewrites_preserve_other_repository_fields(self):
        with tempfile.TemporaryDirectory(prefix="archivist-apt-sources-") as temporary:
            root = Path(temporary)
            parts = root / "etc/apt/sources.list.d"
            parts.mkdir(parents=True)
            originals = {
                parts / "ubuntu.list": (
                    "deb [signed-by=/keyring.gpg] https://azure.archive.ubuntu.com/ubuntu/ "
                    "jammy-security main\n"
                ),
                parts / "ubuntu.sources": (
                    "Types: deb\nURIs: http://azure.archive.ubuntu.com/ubuntu\n"
                    "Suites: noble noble-updates noble-security\nComponents: main universe\n"
                    "Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n"
                ),
                parts / "unrelated.list": (
                    "deb https://packages.microsoft.com/ubuntu/22.04/prod jammy main\n"
                    "deb https://azure.archive.ubuntu.com/ubuntu-other jammy main\n"
                ),
            }
            for path, content in originals.items():
                path.write_text(content, encoding="utf-8")
            self.configure_owned(root)
            for path, content in originals.items():
                expected = content
                if path.name != "unrelated.list":
                    expected = content.replace(
                        "https://azure.archive.ubuntu.com/ubuntu",
                        "https://archive.ubuntu.com/ubuntu",
                    ).replace(
                        "http://azure.archive.ubuntu.com/ubuntu",
                        "https://archive.ubuntu.com/ubuntu",
                    )
                self.assertEqual(path.read_text(encoding="utf-8"), expected)
            self.assertFalse((root / "etc/apt/apt-mirrors.txt").exists())


if __name__ == "__main__":
    unittest.main()
