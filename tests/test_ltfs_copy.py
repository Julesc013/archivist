"""Shared LTFS transaction service exercised on an explicitly simulated mount.

Only mount identification is substituted. All copying, ownership, capacity,
readback, sealed helpers and recovery operations use their production code.
Actual LTFS/FUSE semantics are qualified separately by scripts/qualify_ltfs.py.
"""

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from test_ltfs_publication import CancelAfterChunk
from archivist import catalogue_format, destinations, ltfs_publication, recovery
from archivist.store import Store
from archivist.util import Problem, canonical, hash_file, root_identity


@unittest.skipUnless(
    sys.platform.startswith("linux"), "Mounted LTFS adapter currently requires Linux"
)
class LTFSServiceTests(Fixture):
    def setUp(self):
        super().setUp()
        native_identity = destinations.mount_identity

        def simulated_mount(path, kind):
            if kind == "ltfs":
                return {**root_identity(path), "fixture": "simulated-ltfs-on-local-disk"}
            return native_identity(path, kind)

        self.mount = mock.patch.object(destinations, "mount_identity", side_effect=simulated_mount)
        self.mount.start()
        self.addCleanup(self.mount.stop)
        self.file("Project/file.bin", b"source archive data\n" * 256)
        self.plan_record = self.plan()
        self.built = self.build(self.plan_record)
        self.bundle = Path(self.built["path"])
        self.destination = self.register("tape-one")
        self.arguments = {"bundle": str(self.bundle), "destination": self.destination["id"]}

    def register(self, name, kind="ltfs", capacity=None):
        path = self.base / name
        path.mkdir(exist_ok=True)
        return approved_call(
            self.app,
            "destination",
            {
                "path": str(path),
                "label": name,
                "kind": kind,
                "experimental": kind == "ltfs",
                "capacity": capacity,
            },
        )

    def copy(self, arguments=None):
        arguments = arguments or self.arguments
        review = self.app.call("preflight_copy", arguments)
        return self.app.call("copy", {**arguments, "approval": review["approval"]})

    def interrupted_readback(self):
        first = self.app.call("preflight_copy", self.arguments)
        self.register("tape-one", capacity=first["estimated_additional_bytes"])
        review = self.app.call("preflight_copy", self.arguments)
        with mock.patch.object(
            recovery, "run", side_effect=OSError("fixture interrupted readback")
        ):
            with self.assertRaisesRegex(OSError, "fixture interrupted"):
                self.app.call("copy", {**self.arguments, "approval": review["approval"]})
        target = Path(review["target"])
        self.assertTrue(target.is_dir())
        self.assertFalse((target / "COMMIT.json").exists())
        self.assertEqual(self.app.call("replicas"), [])
        return review, target

    def test_paged_copy_commits_exact_wire_digest_and_resumes(self):
        with mock.patch.object(catalogue_format, "_fits_inline", return_value=False):
            _, root = self.interrupted_readback()
            first = self.copy()
            self.assertTrue(self.copy()["reused"])
        index = recovery.validate_kit(root)["index"]
        self.assertIsInstance(index["packages"], recovery.PackagePages)
        self.assertEqual(
            first["verification"]["catalogue_sha256"], hash_file(root / "ARCHIVE.json")
        )
        self.assertEqual(first["verification"]["publication_state"], "COMMITTED")

    def test_exact_capacity_readback_retry_and_idempotent_identity(self):
        initial, target = self.interrupted_readback()
        with self.assertRaisesRegex(recovery.RecoveryError, "Incomplete exclusive-copy"):
            recovery.run(target)
        retry = self.app.call("preflight_copy", self.arguments)
        self.assertEqual(retry["approval"], initial["approval"])
        self.assertEqual(retry["capacity_breakdown"]["package_bytes"], 0)
        self.assertGreater(retry["capacity_breakdown"]["validated_metadata_credit_bytes"], 0)
        self.assertEqual(retry["estimated_additional_bytes"], retry["configured_remaining_bytes"])
        first = self.copy()
        self.assertEqual(first["state"], "COPY_READBACK")
        self.assertEqual(first["verification"]["publication_state"], "COMMITTED")
        current = self.app.call("replicas")[0]
        self.assertEqual(current["check_outcome"], "VERIFIED")
        self.assertEqual(current["last_check"]["outcome"], "VERIFIED")
        self.assertNotIn("parity_state", current["detail"]["verification"])
        immutable = {
            name: (target / name).read_bytes()
            for name in ("COPY.json", "REPLICA.json", "COMMIT.json")
        }
        second = self.copy()
        self.assertTrue(second["reused"])
        self.assertEqual(first["replica_id"], second["replica_id"])
        self.assertEqual(len(self.app.call("replicas")), 1)
        self.assertEqual(self.app.call("replicas")[0]["last_check"]["outcome"], "VERIFIED")
        self.assertEqual(immutable, {name: (target / name).read_bytes() for name in immutable})

    def test_native_cancellation_harness_uses_real_partial_payload(self):
        from test_qualification_harness import ltfs

        self.file("Project/file.bin", bytes(range(256)) * 4096)
        built = self.build(self.plan(), output=str(self.base / "cancellation-build"))
        args = {"bundle": built["path"], "destination": self.destination["id"]}
        review = self.app.call("preflight_copy", args)
        evidence = {}
        copied = ltfs.cancelled_copy(self.app, args, review, evidence)
        self.assertEqual(copied["state"], "COPY_READBACK")
        observed = evidence["cancellation_resume"]
        self.assertGreater(observed["prefix_bytes"], 0)
        self.assertLess(observed["prefix_bytes"], observed["artifact_bytes"])
        self.assertEqual(
            observed["resumed_bytes"], observed["artifact_bytes"] - observed["prefix_bytes"]
        )
        self.assertEqual(observed["inode_before"], observed["inode_after"])

    def test_incomplete_standalone_reader_refuses_restore(self):
        _, target = self.interrupted_readback()
        output = self.base / "must-not-exist"
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(target / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(target),
                "--to",
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("COMMIT.json", result.stderr)
        self.assertFalse(output.exists())

    def test_corrupt_owned_prefix_is_preserved_and_receives_no_credit(self):
        _, target = self.interrupted_readback()
        index = json.loads((target / "ARCHIVE.json").read_bytes())
        _, artifact, _ = recovery.validate_receipt(target, index["packages"][0], hash_payload=False)
        with artifact.open("r+b") as stream:
            stream.write(b"broken")
        damaged = artifact.read_bytes()
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", self.arguments)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(artifact.read_bytes(), damaged)
        self.assertFalse((target / "COMMIT.json").exists())

    def test_partial_commit_resumes_without_replacing_immutable_controls(self):
        review = self.app.call("preflight_copy", self.arguments)
        self.register("tape-one", capacity=review["estimated_additional_bytes"])
        self.assert_problem("APPROVAL", "copy", dict(self.arguments, approval=review["approval"]))
        self.assertFalse(Path(review["target"]).exists())
        refreshed = self.app.call("preflight_copy", self.arguments)
        self.assertEqual(refreshed["selection_digest"], review["selection_digest"])
        self.assertNotEqual(refreshed["approval"], review["approval"])
        review = refreshed
        native_control = ltfs_publication.write_control

        def interrupt_commit(target, data, progress, context):
            if Path(target).name == "COMMIT.json":
                with mock.patch.object(ltfs_publication, "CHUNK", 32):
                    return native_control(target, data, CancelAfterChunk(), context)
            return native_control(target, data, progress, context)

        with mock.patch.object(ltfs_publication, "write_control", side_effect=interrupt_commit):
            with self.assertRaises(Problem) as caught:
                self.app.call("copy", {**self.arguments, "approval": review["approval"]})
        self.assertEqual(caught.exception.code, "CANCELLED")
        target = Path(review["target"])
        commit = target / "COMMIT.json"
        self.assertEqual(commit.stat().st_size, 32)
        inode = commit.stat().st_ino
        receipt = (target / "REPLICA.json").read_bytes()
        retry = self.app.call("preflight_copy", self.arguments)
        self.assertEqual(retry["estimated_additional_bytes"], retry["configured_remaining_bytes"])
        result = self.copy()
        self.assertEqual(result["verification"]["publication_state"], "COMMITTED")
        self.assertEqual(commit.stat().st_ino, inode)
        self.assertEqual((target / "REPLICA.json").read_bytes(), receipt)
        self.assertEqual(recovery.run(target)["publication_state"], "COMMITTED")

    def test_copy_of_copy_negotiates_destination_protocol(self):
        first = self.copy()
        first_root = Path(first["path"])
        first_index = json.loads((first_root / "ARCHIVE.json").read_bytes())
        disk = self.register("disk-copy", "disk")
        disk_result = self.copy({"bundle": str(first_root), "destination": disk["id"]})
        disk_root = Path(disk_result["path"])
        disk_index = json.loads((disk_root / "ARCHIVE.json").read_bytes())
        self.assertNotIn("publication", disk_index)
        self.assertNotIn("copy_approval", disk_index)
        self.assertNotIn("exclusive-copy-v1", disk_index.get("required_features", []))
        self.assertFalse((disk_root / "COMMIT.json").exists())
        self.assertEqual(recovery.run(disk_root)["state"], "CONTENTS_VERIFIED")
        tape = self.register("tape-two")
        tape_result = self.copy({"bundle": str(first_root), "destination": tape["id"]})
        tape_root = Path(tape_result["path"])
        tape_index = json.loads((tape_root / "ARCHIVE.json").read_bytes())
        self.assertEqual(tape_index["publication"], "exclusive-copy-v1")
        self.assertNotEqual(tape_index["copy_approval"], first_index["copy_approval"])
        self.assertNotEqual(tape_result["replica_id"], first["replica_id"])
        self.assertEqual(recovery.run(tape_root)["publication_state"], "COMMITTED")

    def test_reader_without_declared_capability_fails_before_media_write(self):
        index_path = self.bundle / "ARCHIVE.json"
        index = json.loads(index_path.read_bytes())
        index.pop("helper_capabilities", None)
        index_path.write_bytes(canonical(index) + b"\n")
        seal = self.bundle / "SHA256SUMS"
        names = [line.split("  ", 1)[1] for line in seal.read_text().splitlines()]
        seal.write_text(
            "".join(hash_file(self.bundle / name) + "  " + name + "\n" for name in names)
        )
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", self.arguments)
        self.assertEqual(caught.exception.code, "LTFS_READER_CAPABILITY")
        self.assertFalse((Path(self.destination["path"]) / destinations.DATA).exists())
        disk = self.register("legacy-disk", "disk")
        result = self.copy({"bundle": str(self.bundle), "destination": disk["id"]})
        self.assertEqual(result["state"], "COPY_READBACK")

    def test_committed_copy_reconciles_catalogue_after_interruption(self):
        review = self.app.call("preflight_copy", self.arguments)
        with mock.patch.object(
            destinations, "reconcile_replica", side_effect=OSError("fixture catalogue interruption")
        ):
            with self.assertRaisesRegex(OSError, "fixture catalogue"):
                self.app.call("copy", {**self.arguments, "approval": review["approval"]})
        target = Path(review["target"])
        receipt = json.loads((target / "REPLICA.json").read_bytes())
        self.assertEqual(self.app.call("replicas"), [])
        result = self.copy()
        self.assertTrue(result["reused"])
        self.assertTrue(result["catalogue_reconciled"])
        self.assertEqual(result["replica_id"], receipt["id"])
        with Store(self.workspace) as store:
            self.assertEqual(len(store.rows("SELECT * FROM replicas")), 1)

    def test_standalone_recovery_after_source_build_and_catalogue_removal(self):
        copied = self.copy()
        target = Path(copied["path"])
        original = (self.source / "Project/file.bin").read_bytes()
        shutil.rmtree(self.source)
        shutil.rmtree(self.bundle)
        shutil.rmtree(self.workspace)
        output = self.base / "independent-restore"
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(target / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(target),
                "--to",
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["publication_state"], "COMMITTED")
        self.assertEqual(next(output.rglob("file.bin")).read_bytes(), original)
