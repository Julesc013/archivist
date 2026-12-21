"""Operator handoffs retain exact build options, source scope and evidence boundaries."""

from approval_helpers import approved_call
import contextlib
import gzip
import io
import json
from pathlib import Path
from unittest import mock

from test_core import Fixture
from archivist import cli, content_signatures, media_profiles
from archivist.util import Problem


class WorkflowV22Tests(Fixture):
    def test_cli_reconnects_verified_staging_without_original_sources(self):
        self.file("project/readme.txt", b"recover without the original disk")
        built = self.build()
        original = Path(built["path"])
        helper = (original / "RESTORE.py").read_bytes()
        catalogue = (original / "ARCHIVE.json").read_bytes()
        parent = self.base / "reconnected-staging"
        parent.mkdir()
        relocated = parent / "archive-set"
        original.rename(relocated)
        self.source.rename(self.base / "source-offline")
        with contextlib.redirect_stdout(io.StringIO()):
            result = cli.execute(
                [
                    "--workspace",
                    str(self.workspace),
                    "--quiet",
                    "--json",
                    "build-rebind",
                    built["build_id"],
                    "--path",
                    str(relocated),
                    "--yes",
                ]
            )
        self.assertEqual(result["state"], "STAGING_REBOUND")
        self.assertEqual(Path(result["path"]).resolve(), relocated.resolve())
        self.assertEqual((relocated / "RESTORE.py").read_bytes(), helper)
        self.assertEqual((relocated / "ARCHIVE.json").read_bytes(), catalogue)
        resumed = self.app.call("build_resume", {"build_id": built["build_id"]})
        self.assertEqual(Path(resumed["path"]).resolve(), relocated.resolve())

    def test_resume_options_are_read_from_owned_marker_with_sources_offline(self):
        self.file("project/readme.txt", b"keep the full project")
        built = self.build()
        self.source.rename(self.base / "source-offline")
        with mock.patch(
            "archivist.recovery.verify_package", side_effect=AssertionError("No payload read")
        ):
            result = self.app.call("build_resume", {"build_id": built["build_id"]})
        self.assertEqual(result["path"], built["path"])
        self.assertEqual(result["preservation"], "logical-files-v1")
        self.assertEqual(result["parity_percent"], 0)
        self.assertFalse(result["payload_verified"])
        self.assertEqual(len(result["completed_package_ids"]), built["packages"])

    def test_resume_refuses_a_build_marker_from_another_record(self):
        self.file("file.txt")
        built = self.build()
        marker_path = Path(built["path"]) / "BUILD.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        marker["id"] = "build-other"
        marker_path.write_text(json.dumps(marker), encoding="utf-8")
        with self.assertRaises(Problem) as caught:
            self.app.call("build_resume", {"build_id": built["build_id"]})
        self.assertEqual(caught.exception.code, "BUILD_IDENTITY")

    def test_inspection_and_media_profiles_do_not_create_a_cli_workspace(self):
        absent = self.base / "must-stay-absent"
        with contextlib.redirect_stdout(io.StringIO()):
            result = cli.execute(
                ["--workspace", str(absent), "--json", "inspect-storage", str(self.source)]
            )
            profiles = cli.execute(["--workspace", str(absent), "--json", "media-profiles"])
        self.assertFalse(absent.exists())
        self.assertTrue(result["requested_exists"])
        self.assertEqual(profiles, self.app.call("media_profiles"))
        lto7 = next(p for p in profiles["profiles"] if p["id"] == "lto7")
        self.assertEqual(lto7["capacity"], 6_000_000_000_000)
        self.assertEqual(lto7["hardware_compression_ratio"], 1.0)
        self.assertFalse(profiles["physical_tape_qualified"])

    def test_media_profile_callers_cannot_mutate_subsequent_defaults(self):
        first = media_profiles.profiles()
        first["profiles"][0]["capacity"] = 1
        self.assertEqual(media_profiles.profiles()["profiles"][0]["capacity"], 1_500_000_000_000)

    def test_sample_identifies_a_compressed_header_despite_text_filename_without_changing_plan(
        self,
    ):
        self.file("misnamed.txt", gzip.compress(b"text " * 10000, mtime=0))
        plan = self.plan()
        package = next(
            p
            for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if p["kind"] == "data"
        )
        before = self.app.call("package", {"plan_id": plan["id"], "package_id": package["id"]})
        report = approved_call(
            self.app,
            "sample",
            {"plan_id": plan["id"], "package_id": package["id"], "max_bytes": 1024},
        )
        hints = report["content_signatures"]
        self.assertEqual(hints[0]["format"], "gzip")
        self.assertEqual(hints[0]["extension_class"], "text")
        self.assertLessEqual(hints[0]["bytes_inspected"], 4096)
        self.assertEqual(
            before, self.app.call("package", {"plan_id": plan["id"], "package_id": package["id"]})
        )

    def test_signature_hints_are_bounded_and_unknown_is_not_a_compression_claim(self):
        self.assertEqual(content_signatures.inspect_prefix(b"\x00binary")["kind"], "unknown")
        self.assertEqual(content_signatures.inspect_prefix(b"BZh0bad")["kind"], "text")
        self.assertEqual(content_signatures.inspect_prefix(b"BZh9anything")["format"], "bzip2")
        result = content_signatures.inspect_prefix(b"t" * 4096 + b"\x00compressed")
        self.assertEqual(result["bytes_inspected"], 4096)
        self.assertEqual(result["kind"], "text")
        self.assertIn("unexamined", result["basis"])

    def test_worker_failure_survives_operation_journal_failure(self):
        primary = Problem("SOURCE_DISCONNECTED", "Source disk disappeared")
        from archivist.application import Application
        from archivist.store import Store

        with mock.patch.object(Application, "_write", side_effect=primary), mock.patch.object(
            Store, "finish", side_effect=OSError("Evidence disk full")
        ):
            with self.assertRaises(Problem) as caught:
                self.app.call("verify", {"bundle": str(self.base / "unused")})
        self.assertIs(caught.exception, primary)
        self.assertEqual(primary.detail["operation_journal_errors"][0]["step"], "journal")

    def test_restore_review_file_limit_is_read_only_and_does_not_split_members(self):
        from archivist import storage_capabilities

        self.file("large.bin", b"one complete file" * 1024)
        built = self.build()
        output = self.base / "restore-to-small-file-volume"
        report = storage_capabilities.inspect_path(self.base, "restore")
        report["max_file_bytes"] = 1024
        with mock.patch.object(storage_capabilities, "inspect_path", return_value=report):
            with self.assertRaises(Problem) as caught:
                self.app.call("preflight_restore", {"bundle": built["path"], "output": str(output)})
        self.assertEqual(caught.exception.code, "RESTORE_FILE_LIMIT")
        self.assertFalse(output.exists())
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])
