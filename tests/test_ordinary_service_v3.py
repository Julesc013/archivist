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

    def restore_args(self, container="tar", members=None):
        path = self.base / "original"
        writer = make_tar if container == "tar" else make_zip
        writer(path, [("dir/first", b"one"), ("second", b"two")])
        return {
            "format": container,
            "input": str(path),
            "output": str(self.base / "recovered"),
            "members": [] if members is None else members,
            "data_only": True,
        }

    def test_review_and_restore_have_exactly_two_archive_passes(self):
        from unittest.mock import patch
        from archivist import foreign_archive

        args = self.restore_args(members=["dir/first"])
        target = Path(args["output"])
        with patch.object(foreign_archive, "_inspect", wraps=foreign_archive._inspect) as inspect:
            review = self.app.call("preflight_archive_restore", args)
            self.assertFalse(target.exists())
            self.assertEqual(review["files"], 1)
            self.assertEqual([t["role"] for t in review["write_targets"]], ["restore"])
            result = self.app.call("archive_restore", {**args, "approval": review["approval"]})
            self.assertEqual(inspect.call_count, 2)
        self.assertEqual(result["state"], "DATA_READBACK_VERIFIED")
        self.assertEqual(result["selection_sha256"], review["selection_sha256"])
        self.assertEqual(result["bytes_read_back"], 3)
        self.assertEqual((target / "dir" / "first").read_bytes(), b"one")
        self.assertFalse((target / "second").exists())
        self.assert_problem("ARCHIVE_REVIEW", "preflight_archive_restore", args)

    def test_review_cannot_be_redirected_or_reused_for_a_changed_archive(self):
        args = self.restore_args()
        self.assert_problem(
            "METADATA_POLICY", "preflight_archive_restore", {**args, "data_only": False}
        )
        self.assert_problem(
            "ARCHIVE_OUTPUT",
            "preflight_archive_restore",
            {**args, "output": str(self.workspace / "recovered")},
        )
        self.assert_problem("APPROVAL_REQUIRED", "archive_restore", args)
        review = self.app.call("preflight_archive_restore", args)
        approved = {**args, "approval": review["approval"]}
        for patch in (
            {"members": ["second"]},
            {"output": str(self.base / "alternate")},
            {"approval": "bad"},
        ):
            self.assert_problem("APPROVAL", "archive_restore", {**approved, **patch})
        make_tar(Path(args["input"]), [("dir/first", b"ONE"), ("second", b"two")])
        self.assert_problem("ARCHIVE_RESTORE", "archive_restore", approved)
        self.assertFalse(Path(args["output"]).exists())
        self.assertFalse((self.base / "alternate").exists())
        self.assertFalse(list(self.base.glob(".*.partial-*")))

    def test_cli_and_replay_restore_zip_to_separate_new_trees(self):
        args = self.restore_args("zip")
        report = self.app.describe_operation("archive_restore", args)
        self.assertTrue(report["command"]["copyable"], report["blockers"])
        cli = Path(__file__).resolve().parents[1] / "archivist.py"
        alternate = self.base / "alternate"
        for argv, output in (
            (report["command"]["argv"], Path(args["output"])),
            (
                [
                    sys.executable,
                    str(cli),
                    "--workspace",
                    str(self.workspace),
                    "archive",
                    "restore",
                    args["input"],
                    "--to",
                    str(alternate),
                    "--format",
                    "zip",
                    "--data-only",
                ],
                alternate,
            ),
        ):
            result = json.loads(
                subprocess.check_output(argv + ["--yes", "--quiet", "--json"], cwd=self.base)
            )
            self.assertEqual(result["files"], 2)
            self.assertEqual((output / "dir" / "first").read_bytes(), b"one")
            self.assertEqual((output / "second").read_bytes(), b"two")

    def test_sync_failure_retains_publication_location_in_application_error(self):
        from unittest.mock import patch
        from archivist import recovery

        args = self.restore_args("zip")
        review = self.app.call("preflight_archive_restore", args)
        sync = recovery.sync_directory

        def fail_parent(path):
            if Path(path) == self.base:
                raise OSError("final parent sync failed")
            return sync(path)

        with patch.object(recovery, "sync_directory", side_effect=fail_parent):
            error = self.assert_problem(
                "ARCHIVE_RESTORE", "archive_restore", {**args, "approval": review["approval"]}
            )
        self.assertEqual(error.detail["published_path"], args["output"])
        self.assertEqual((Path(args["output"]) / "second").read_bytes(), b"two")
