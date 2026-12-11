"""Pure fixture checks; never write a host's apt configuration."""

import importlib.util
from pathlib import Path
import unittest
from unittest import mock


script = Path(__file__).resolve().parents[1] / ".github/scripts/configure_apt_sources.py"
spec = importlib.util.spec_from_file_location("ci_apt_sources", script)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class AptSourceTests(unittest.TestCase):
    def test_runner_entry_point_refuses_non_actions_environment(self):
        with mock.patch.dict("os.environ", {"GITHUB_ACTIONS": "false", "RUNNER_OS": "Linux"}):
            with mock.patch.object(helper, "normalize_sources") as normalize:
                with self.assertRaises(SystemExit):
                    helper.main()
                normalize.assert_not_called()

    def test_one_line_signed_ubuntu_kept_vendor_feed_excluded(self):
        source = (
            "deb [signed-by=/usr/share/keyrings/ubuntu.gpg] https://azure.archive.ubuntu.com/ubuntu noble main\n"
            "deb [signed-by=/usr/share/keyrings/microsoft.gpg] https://packages.microsoft.com/ubuntu/24.04/prod noble main\n"
            "# existing disabled item https://packages.microsoft.com/ubuntu/24.04/prod\n"
        )
        result = helper.rewrite_source(source, "sources.list")
        self.assertIn(
            "deb [signed-by=/usr/share/keyrings/ubuntu.gpg] https://archive.ubuntu.com/ubuntu noble main",
            result,
        )
        self.assertIn("# Archivist qualification: unused vendor feed disabled: deb", result)
        self.assertIn("# existing disabled item", result)
        self.assertEqual(helper.rewrite_source(result, "sources.list"), result)

    def test_deb822_vendor_stanza_disabled_without_altering_ubuntu_signatures(self):
        ubuntu = "Types: deb\nURIs: https://archive.ubuntu.com/ubuntu\nSuites: noble\nSigned-By: /usr/share/keyrings/ubuntu.gpg"
        vendor = "Types: deb\nURIs: https://packages.microsoft.com/ubuntu/24.04/prod\nSuites: noble\nEnabled: yes\nSigned-By: /usr/share/keyrings/microsoft.gpg\n"
        result = helper.rewrite_source(ubuntu + "\n\n" + vendor, "ubuntu.sources")
        self.assertTrue(result.startswith(ubuntu + "\n\n"))
        self.assertIn("Enabled: no\nSigned-By: /usr/share/keyrings/microsoft.gpg", result)
        self.assertEqual(helper.rewrite_source(result, "ubuntu.sources"), result)

    def test_deb822_continuation_and_mixed_sources_keep_other_uris(self):
        source = "Types: deb\nURIs: https://packages.microsoft.com/ubuntu/24.04/prod\n https://archive.ubuntu.com/ubuntu\nSuites: noble\nSigned-By: /usr/share/keyrings/ubuntu.gpg\n"
        result = helper.rewrite_source(source, "mixed.sources")
        self.assertIn("URIs: https://archive.ubuntu.com/ubuntu\n", result)
        self.assertNotIn("packages.microsoft.com", result)
        self.assertIn("Signed-By: /usr/share/keyrings/ubuntu.gpg", result)

    def test_mirrorlist_rewrite_does_not_apply_deb822_or_list_filters(self):
        source = "http://azure.archive.ubuntu.com/ubuntu\nhttps://security.ubuntu.com/ubuntu\n"
        self.assertEqual(
            helper.rewrite_source(source, "apt-mirrors.txt"),
            "https://archive.ubuntu.com/ubuntu\nhttps://security.ubuntu.com/ubuntu\n",
        )
