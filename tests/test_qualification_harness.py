"""Regression coverage for qualification failures, not hardware simulation claims."""

import importlib.util
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_core  # noqa: F401 -- Portable package bootstrap.


def load_script(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ltfs = load_script("qualify_ltfs")
fixture = load_script("prepare_ltfs_fixture")


class QualificationHarnessTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "LTFS publication requires Linux")
    def test_resume_uses_fresh_application_approval_and_stable_copy_ownership(self):
        # Real disposable-directory publication checks the harness accounting;
        # the application dispatch here is modeled, not native FUSE evidence.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive, target = root / "bundle", root / "copy"
            archive.mkdir()
            artifact = archive / "artifact.tar"
            data = b"01234567" * (ltfs.CHUNK // 4) + b"tail"
            artifact.write_bytes(data)
            raw_approval, initial_approval, resumed_approval = (value * 64 for value in "abc")
            destination = "destination-fixture"
            expected = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            review = {"target": str(target), "approval": initial_approval}
            resumed = {**review, "approval": resumed_approval}
            accepted = []

            class ReviewedApplication:
                def call(self, action, arguments, progress=None):
                    if action == "preflight_copy":
                        return resumed
                    if action != "copy":
                        raise AssertionError("Unexpected harness operation")
                    accepted.append(arguments["approval"])
                    context = ltfs.ltfs_publication.reserve(target, raw_approval, destination)
                    ltfs.ltfs_publication.copy_object(
                        artifact, target / artifact.name, expected, progress, context
                    )
                    return {"state": "COPY_READBACK"}

            receipt = {"artifact_bytes": len(data), "artifact_sha256": expected["sha256"]}
            evidence = {}
            with mock.patch.object(
                ltfs.recovery, "inspect", return_value=(archive, {"packages": ["one"]}, None)
            ), mock.patch.object(
                ltfs.recovery, "validate_receipt", return_value=(receipt, artifact, None)
            ):
                result = ltfs.cancelled_copy(
                    ReviewedApplication(),
                    {"bundle": str(archive), "destination": destination},
                    review,
                    evidence,
                )
            self.assertEqual(result["state"], "COPY_READBACK")
            self.assertEqual(accepted, [initial_approval, resumed_approval])
            recorded = evidence["cancellation_resume"]
            self.assertEqual(recorded["copy_approval"], raw_approval)
            self.assertEqual(recorded["application_approval"], initial_approval)
            self.assertEqual(recorded["resume_application_approval"], resumed_approval)
            self.assertEqual((target / artifact.name).read_bytes(), data)

    def test_primary_failure_survives_cleanup_failure(self):
        evidence = {}

        def cleanup():
            raise RuntimeError("daemon finalization exited 1")

        with self.assertRaisesRegex(RuntimeError, "original mount failure"):
            with ltfs.preserving_cleanup(cleanup, evidence):
                raise RuntimeError("original mount failure")
        self.assertEqual(evidence["cleanup_errors"], ["daemon finalization exited 1"])
        with self.assertRaisesRegex(RuntimeError, "finalization exited 1"):
            with ltfs.preserving_cleanup(cleanup, evidence):
                pass

    def test_live_mount_keeps_owned_fixture_without_masking_failure(self):
        evidence = {}
        with tempfile.TemporaryDirectory() as parent:
            with mock.patch.object(ltfs, "is_mounted", return_value=True):
                with self.assertRaisesRegex(RuntimeError, "copy failed"):
                    with ltfs.owned_cartridge(parent, evidence) as base:
                        raise RuntimeError("copy failed")
            self.assertTrue(base.is_dir())
            self.assertEqual(evidence["retained_fixture"], str(base))
            self.assertIn("mount remains active", evidence["cleanup_errors"][0])

    def test_repair_log_cannot_be_reported_as_clean_remount(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "daemon.log"
            path.write_bytes(b"LTFS17235I Writing index (Reason: Recovery, 3 files)\n")
            with self.assertRaisesRegex(RuntimeError, "repair the index"):
                ltfs.inspect_daemon_log(path)
            path.write_bytes(b"LTFS11034I Volume unmounted successfully\n")
            self.assertEqual(ltfs.inspect_daemon_log(path)["size"], path.stat().st_size)

    def test_fixture_patch_refuses_different_source_and_preserves_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            header = source / fixture.HEADER
            header.parent.mkdir(parents=True)
            raw = b"unverified source\n" + fixture.OLD
            header.write_bytes(raw)
            result = mock.Mock(stdout=fixture.UPSTREAM_COMMIT + "\n")
            with mock.patch.object(fixture.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "preimage differs"):
                    fixture.prepare(source, source / "build.json")
            self.assertEqual(header.read_bytes(), raw)
            self.assertFalse((source / "build.json").exists())


if __name__ == "__main__":
    unittest.main()
