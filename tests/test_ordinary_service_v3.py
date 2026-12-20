"""Shared application contracts for independent ordinary archives."""

import json
from pathlib import Path
import subprocess
import sys

from test_core import Fixture
from test_foreign_archive_v3 import digest, make_tar, make_zip


class OrdinaryServiceTests(Fixture):
    def test_verify_uses_the_selected_bytes_and_all_listing_metadata(self):
        path = self.base / "input with spaces"
        entries = [("path/é", b"payload"), ("unselected", b"other")]
        make_tar(path, entries)
        args = {"input": str(path), "members": ["path/é"]}
        observed = self.app.call("archive_verify", args)
        self.assertEqual(observed["state"], "READ_COMPLETE")
        self.assertEqual(
            observed["hashes"],
            [{"path": "path/é", "bytes": 7, "observed_sha256": digest(b"payload")}],
        )
        match = {**args, "expect_sha256": observed["selection_sha256"]}
        self.assertEqual(self.app.call("archive_verify", match)["state"], "REFERENCE_MATCH")
        # PAX records here contain no payload checksum. A same-length change
        # outside the selection is deliberately outside the content proof.
        make_tar(path, [entries[0], ("unselected", b"OTHER")])
        self.assertEqual(self.app.call("archive_verify", match)["state"], "REFERENCE_MATCH")
        make_tar(path, [("path/é", b"PAYLOAD"), entries[1]])
        self.assert_problem("ARCHIVE_MISMATCH", "archive_verify", match)
        self.assert_problem("ARCHIVE_DIGEST", "archive_verify", {**args, "expect_sha256": "0"})
        for invalid in ("a", ["a", "a"], [{}], [""]):
            self.assert_problem("ARCHIVE_SELECTION", "archive_verify", {**args, "members": invalid})
        self.assert_problem("ARCHIVE_READ", "archive_verify", {**args, "members": ["missing"]})

    def test_zip_receipt_is_bounded_but_every_file_is_read(self):
        path = self.base / "input"
        make_zip(path, [(str(i), b"example") for i in range(105)])
        report = self.app.call("archive_verify", {"input": str(path)})
        self.assertEqual(report["files_hashed"], 105)
        self.assertEqual(report["bytes_hashed"], 735)
        self.assertEqual(report["hashes_omitted"], 5)
        self.assertEqual(len(report["hashes"]), 100)
        data = path.read_bytes()
        path.write_bytes(data.replace(b"example", b"CORRUPT"))
        self.assert_problem("ARCHIVE_READ", "archive_verify", {"input": str(path)})

    def test_direct_cli_uses_no_project_and_copied_invocation_matches(self):
        path = self.base / "input"
        make_zip(path, [("a", b"one"), ("other", b"two")])
        args = {"input": str(path), "format": "auto", "members": ["a"]}
        report = self.app.describe_operation("archive_verify", args)
        self.assertTrue(report["command"]["copyable"], report["blockers"])
        cli = Path(__file__).resolve().parents[1] / "archivist.py"
        work = self.base / "unused"
        expected = self.app.call("archive_verify", args)
        for argv in (
            [
                sys.executable,
                str(cli),
                "--workspace",
                str(work),
                "archive",
                "verify",
                str(path),
                "--member=a",
            ],
            report["command"]["argv"] + ["--yes"],
        ):
            actual = json.loads(
                subprocess.check_output(argv + ["--json", "--quiet"], cwd=self.base)
            )
            self.assertEqual(actual, expected)
            self.assertFalse(work.exists())
