"""Opt-in metadata and PAR2 interoperability, failure, and recovery contracts."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
from pathlib import Path
from unittest import mock
import unittest

from test_core import Fixture
from approval_helpers import approved_call, reviewed_restore
from archivist import artifacts, capacity, parity, preservation, recovery, tooling
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, hash_file, json_read


class ExtendedFixture(Fixture):
    def extended_build(self, plan=None, **options):
        plan = plan or self.plan()
        output = self.base / "build"
        with Store(self.workspace) as store:
            review = artifacts.preflight_build(store, plan["id"], output, Progress(), **options)
            return artifacts.build(
                store, plan["id"], output, Progress(), review["approval"], **options
            )

    def receipt(self, bundle, kind="data"):
        index = json_read(bundle / "ARCHIVE.json")
        for reference in index["packages"]:
            receipt = json_read(bundle / reference["receipt"])
            if (receipt["logical_bytes"] > 0) == (kind == "data"):
                return reference, receipt
        self.fail("Fixture has no requested package")


class UserXattrTests(ExtendedFixture):
    def setUp(self):
        super().setUp()
        if not all(hasattr(os, name) for name in ("getxattr", "setxattr", "listxattr")):
            self.skipTest("Native user-xattr API unavailable")
        probe = self.file("probe")
        try:
            os.setxattr(probe, "user.probe", b"yes")
            descriptor = os.open(probe, os.O_RDONLY)
            try:
                os.listxattr(descriptor)
            finally:
                os.close(descriptor)
        except (OSError, TypeError) as exc:
            self.skipTest("Native filesystem/descriptor user-xattr access unavailable: " + str(exc))
        probe.unlink()

    def make_source(self):
        value = b"binary\0\xff\xfe\nvalue"
        file = self.file("project/data.bin", b"payload" * 50)
        os.setxattr(file, "user.binary", value)
        os.setxattr(file, "user.empty", b"")
        os.setxattr(file.parent, "user.project", b"project metadata")
        return file, value

    def test_independent_extended_restore_and_binary_tar_oracle(self):
        file, value = self.make_source()
        built = self.extended_build(preservation=preservation.XATTRS)
        bundle = Path(built["path"])
        index = json_read(bundle / "ARCHIVE.json")
        self.assertEqual(index["format"], "AP20Archive/2")
        namespace = index["sources"][0]["namespace"]
        oracle = self.base / "tar-oracle"
        oracle.mkdir()
        if shutil.which("tar"):
            version = subprocess.run(["tar", "--version"], capture_output=True, text=True)
            if "GNU tar" in version.stdout:
                for reference in index["packages"]:
                    receipt = json_read(bundle / reference["receipt"])
                    result = subprocess.run(
                        [
                            "tar",
                            "--xattrs",
                            "--xattrs-include=user.*",
                            "-xf",
                            str(bundle / receipt["artifact"]),
                            "-C",
                            str(oracle),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    os.getxattr(oracle / namespace / "project/data.bin", "user.binary"), value
                )
                self.assertEqual(
                    os.getxattr(oracle / namespace / "project", "user.project"), b"project metadata"
                )
        shutil.rmtree(self.source)
        shutil.rmtree(self.workspace)
        out = self.base / "standalone"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(bundle / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(bundle),
                "--to",
                str(out),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertFalse(result["metadata_loss"])
        self.assertEqual((out / namespace / "project/data.bin").read_bytes(), b"payload" * 50)
        self.assertEqual(os.getxattr(out / namespace / "project/data.bin", "user.binary"), value)
        self.assertEqual(os.getxattr(out / namespace / "project/data.bin", "user.empty"), b"")
        self.assertEqual(
            os.getxattr(out / namespace / "project", "user.project"), b"project metadata"
        )

    def test_xattr_changes_during_read_reject_package(self):
        file, _ = self.make_source()
        plan = self.plan()
        original = artifacts.HashReader.read
        changed = False

        def changing(reader, size=-1):
            nonlocal changed
            data = original(reader, size)
            if not changed:
                os.setxattr(file, "user.binary", b"changed")
                changed = True
            return data

        with mock.patch.object(artifacts.HashReader, "read", changing):
            with self.assertRaises(Problem) as caught:
                self.extended_build(plan, preservation=preservation.XATTRS)
        self.assertEqual(caught.exception.code, "SOURCE_XATTR_CHANGED")
        self.assertFalse((self.base / "build/ARCHIVE.json").exists())

    def test_unsupported_restore_requires_explicit_metadata_loss(self):
        self.make_source()
        bundle = self.extended_build(preservation=preservation.XATTRS)["path"]
        with mock.patch.object(
            os, "setxattr", side_effect=OSError("filesystem does not support xattrs")
        ):
            with self.assertRaisesRegex(recovery.RecoveryError, "Cannot restore user xattrs"):
                reviewed_restore(bundle, self.base / "failed")
            result = reviewed_restore(bundle, self.base / "bytes-only", discard_xattrs=True)
        self.assertTrue(result["metadata_loss"])
        self.assertTrue(
            all(item["user_xattrs"]["state"] == "DISCARDED" for item in result["results"])
        )
        self.assertFalse((self.base / "failed").exists())

    def test_pax_xattr_disagreement_is_rejected(self):
        self.make_source()
        bundle = Path(self.extended_build(preservation=preservation.XATTRS)["path"])
        reference, receipt = self.receipt(bundle)
        manifest = list(recovery.manifest_rows(bundle / receipt["manifest"]))
        with tarfile.open(bundle / receipt["artifact"]) as archive:
            entry = archive.next()
        entry.pax_headers["SCHILY.xattr.user.binary"] = "tampered"
        with self.assertRaisesRegex(recovery.RecoveryError, "xattrs differ"):
            recovery.validate_member_metadata(entry, manifest[0], preservation.XATTRS)

    def test_resume_cannot_change_profile_or_parity(self):
        self.make_source()
        plan = self.plan()
        self.extended_build(plan, preservation=preservation.XATTRS)
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            artifacts.preflight_build(store, plan["id"], self.base / "build", Progress())
        self.assertEqual(caught.exception.code, "OUTPUT_OPTIONS")

    def test_metadata_capacity_measures_actual_attributes_and_binds_review(self):
        file, _ = self.make_source()
        plan = self.plan()
        with Store(self.workspace) as store:
            review = artifacts.preflight_build(
                store, plan["id"], self.base / "build", Progress(), preservation=preservation.XATTRS
            )
            metadata = review["extended_metadata_review"]
            self.assertEqual(metadata["user_xattrs"], 3)
            self.assertLess(sum(metadata["package_bytes"].values()), metadata["members"] * 3000)
            os.setxattr(file, "user.binary", b"changed before approval")
            with self.assertRaises(Problem) as caught:
                artifacts.build(
                    store,
                    plan["id"],
                    self.base / "build",
                    Progress(),
                    review["approval"],
                    preservation=preservation.XATTRS,
                )
        self.assertEqual(caught.exception.code, "APPROVAL")
        self.assertFalse((self.base / "build").exists())

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_compressed_xattrs_and_parity_share_independent_reader(self):
        _, value = self.make_source()
        codecs = ["gzip"] + (["zstd"] if shutil.which("zstd") else [])
        for codec in codecs:
            with self.subTest(codec=codec):
                plan = self.plan(codec=codec)
                output = self.base / ("combined-" + codec)
                options = {"preservation": preservation.XATTRS, "parity_percent": 5}
                with Store(self.workspace) as store:
                    review = artifacts.preflight_build(
                        store, plan["id"], output, Progress(), **options
                    )
                    artifacts.build(
                        store, plan["id"], output, Progress(), review["approval"], **options
                    )
                recovered = self.base / ("combined-restored-" + codec)
                result = reviewed_restore(output, recovered)
                self.assertEqual(result["parity_state"], "VERIFIED")
                self.assertEqual(
                    os.getxattr(next(recovered.rglob("data.bin")), "user.binary"), value
                )


class ParityTests(ExtendedFixture):
    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_measured_allocation_and_disk_copy_include_every_sidecar(self):
        self.file("payload.bin", bytes(range(256)) * 100)
        plan = self.plan()
        bundle = Path(self.extended_build(plan, parity_percent=10)["path"])
        index = json_read(bundle / "ARCHIVE.json")
        expected = 0
        sidecar_bytes = 0
        for reference in index["packages"]:
            receipt = json_read(bundle / reference["receipt"])
            objects = recovery.package_objects(receipt, reference)
            expected += sum((bundle / item["path"]).stat().st_size for item in objects)
            sidecar_bytes += sum(item["bytes"] for item in receipt["sidecars"])
        allocation = self.app.call(
            "allocate",
            {
                "plan_id": plan["id"],
                "bundle": str(bundle),
                "media": [{"id": "one", "capacity": 100_000_000}],
            },
        )
        self.assertEqual(
            sum(item["package_bytes"] for item in allocation["package_footprints"]), expected
        )
        self.assertEqual(
            sum(item["sidecar_bytes"] for item in allocation["package_footprints"]), sidecar_bytes
        )
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "disk"), "label": "Parity copy"}
        )
        args = {"bundle": str(bundle), "destination": destination["id"]}
        review = self.app.call("preflight_copy", args)
        self.assertEqual(review["actual_payload_bytes"], expected)
        result = self.app.call("copy", {**args, "approval": review["approval"]})
        copied = Path(result["path"])
        self.assertEqual(recovery.run(copied)["parity_state"], "VERIFIED")
        for reference in index["packages"]:
            receipt = json_read(bundle / reference["receipt"])
            for item in recovery.package_objects(receipt):
                self.assertEqual(hash_file(copied / item["path"]), item["sha256"])

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_real_par2_corruption_repair_and_independent_restore(self):
        data = bytes(range(256)) * 512
        self.file("payload.bin", data)
        bundle = Path(self.extended_build(parity_percent=10)["path"])
        reference, receipt = self.receipt(bundle)
        self.assertEqual(receipt["format"], "AP20Package/2")
        self.assertEqual(len(receipt["sidecars"]), 2)
        self.assertEqual(
            recovery.sidecar_status(bundle, receipt, required=True)["state"], "VERIFIED"
        )
        self.assertGreater(sum(item["bytes"] for item in receipt["sidecars"]), 0)
        scratch = self.base / "repair-copy"
        shutil.copytree(bundle, scratch)
        damaged = scratch / receipt["artifact"]
        with damaged.open("r+b") as stream:
            stream.seek(4096)
            stream.write(b"corrupted bytes")
        with self.assertRaisesRegex(recovery.RecoveryError, "Archive checksum"):
            recovery.run(scratch)
        manifest = scratch / receipt["manifest"]
        with manifest.open("r+b") as stream:
            stream.write(b"bad")
        fixed = subprocess.run(
            [
                shutil.which("par2"),
                "repair",
                "-q",
                "-q",
                "-m256",
                "-t2",
                "-T1",
                "--",
                "recovery.par2",
            ],
            cwd=damaged.parent,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(fixed.returncode, 0, fixed.stdout + fixed.stderr)
        self.assertEqual(hash_file(damaged), receipt["artifact_sha256"])
        self.assertEqual(hash_file(manifest), receipt["manifest_sha256"])
        shutil.rmtree(self.source)
        shutil.rmtree(self.workspace)
        output = self.base / "recovered"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(scratch / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(scratch),
                "--to",
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(next(output.rglob("payload.bin")).read_bytes(), data)

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_missing_parity_keeps_intact_payload_decodable_and_is_visible(self):
        self.file("payload.bin", b"payload" * 200)
        bundle = Path(self.extended_build(parity_percent=5)["path"])
        reference, receipt = self.receipt(bundle)
        sidecar = bundle / receipt["sidecars"][0]["path"]
        previous = self.app.call("artifact_locations")
        sidecar.write_bytes(bytes(sidecar.stat().st_size))
        self.assert_problem("ARTIFACT_PARITY", "register_artifacts", {"bundle": str(bundle)})
        self.assertEqual(previous, self.app.call("artifact_locations"))
        sidecar.unlink()
        result = reviewed_restore(bundle, self.base / "restored")
        self.assertEqual(result["parity_state"], "DEGRADED")
        self.assertEqual(
            next((self.base / "restored").rglob("payload.bin")).read_bytes(), b"payload" * 200
        )
        with self.assertRaisesRegex(recovery.RecoveryError, "sidecars are absent"):
            recovery.sidecar_status(bundle, receipt, required=True)

    def test_missing_par2_fails_before_output_creation(self):
        self.file("data")
        plan = self.plan()
        with mock.patch("archivist.parity.shutil.which", return_value=None):
            with self.assertRaises(Problem) as caught:
                self.extended_build(plan, parity_percent=5)
        self.assertEqual(caught.exception.code, "PAR2_MISSING")
        self.assertFalse((self.base / "build").exists())

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_actual_tool_failure_retains_partial_without_committing(self):
        self.file("data", b"data")
        runner = tooling.run_tool

        def failing_child(argv, **kwargs):
            return runner(
                [
                    sys.executable,
                    "-c",
                    "import sys; sys.stderr.write('injected storage error'); sys.exit(9)",
                ],
                **kwargs,
            )

        with mock.patch.object(tooling, "run_tool", side_effect=failing_child):
            with self.assertRaises(Problem) as caught:
                self.extended_build(parity_percent=5)
        self.assertEqual(caught.exception.code, "PAR2_CREATE_FAILED")
        self.assertEqual(caught.exception.detail["evidence"]["returncode"], 9)
        self.assertFalse((self.base / "build/ARCHIVE.json").exists())
        self.assertTrue(list((self.base / "build").rglob("*.partial-*")))

    @unittest.skipUnless(shutil.which("par2"), "External par2cmdline unavailable")
    def test_cancellation_during_native_parity_child_is_reaped(self):
        self.file("data", b"data")
        runner = tooling.run_tool
        evidence = []

        def waiting_child(argv, **kwargs):
            timer = threading.Timer(0.1, kwargs["progress"].cancelled.set)
            timer.start()
            try:
                return runner([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)
            except Problem as exc:
                evidence.append(exc.detail.get("tool_result"))
                raise
            finally:
                timer.cancel()
                timer.join()

        with mock.patch.object(tooling, "run_tool", side_effect=waiting_child):
            with self.assertRaises(Problem) as caught:
                self.extended_build(parity_percent=5)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(len(evidence), 1)
        self.assertIsNotNone(evidence[0]["returncode"])
        self.assertNotEqual(evidence[0]["returncode"], 0)
        self.assertFalse((self.base / "build/ARCHIVE.json").exists())

    def test_snapshot_provenance_without_owned_evidence_cannot_authorize_build(self):
        self.file("data", b"data")
        observation = self.scan()
        plan = self.plan(observation["snapshot_id"])
        record = {
            "id": "fsnap-" + "0" * 16,
            "path": str(self.source),
            "source": str(self.source),
            "filesystem_uuid": "fake",
            "source_identity": {},
            "snapshot_identity": {},
            "created_at": "2026-12-02",
            "consistency": "claimed-read-only",
        }
        with Store(self.workspace) as store:
            provenance = json.loads(
                store.need("snapshots", observation["snapshot_id"])["provenance"]
            )
            provenance["filesystem_snapshot"] = record
            store.db.execute(
                "UPDATE snapshots SET provenance=? WHERE id=?",
                (canonical(provenance).decode(), observation["snapshot_id"]),
            )
            store.commit()
            with self.assertRaises(Problem):
                artifacts.preflight_build(store, plan["id"], self.base / "build", Progress())
        self.assertFalse((self.base / "build").exists())


class ExtensionContracts(unittest.TestCase):
    def test_xattr_bounds_namespace_and_binary_encoding(self):
        value = b"\x00\xff\n"
        encoded = base64.b64encode(value).decode("ascii")
        self.assertEqual(recovery.xattr_values({"user.binary": encoded}), {"user.binary": value})
        self.assertEqual(
            recovery.xattr_pax({"user.binary": encoded})["SCHILY.xattr.user.binary"].encode(
                "utf-8", "surrogateescape"
            ),
            value,
        )
        for attrs in (
            {"security.selinux": "YQ=="},
            {"user.bad=name": ""},
            {"user.a": "invalid"},
            {"user.a": base64.b64encode(b"x" * (recovery.MAX_XATTR_BYTES + 1)).decode("ascii")},
        ):
            with self.subTest(attrs=list(attrs)), self.assertRaises(recovery.RecoveryError):
                recovery.xattr_values(attrs)

    def test_feature_negotiation_rejects_undeclared_or_unknown_extensions(self):
        base = {"format": "AP20Archive/1", "preservation": preservation.BASE}
        self.assertEqual(recovery.format_features(base, "Archive"), preservation.BASE)
        for doc in (
            {**base, "preservation": preservation.XATTRS},
            {**base, "required_features": ["future-feature"]},
            {**base, "format": "AP20Archive/2"},
            {**base, "parity_percent": True},
        ):
            with self.subTest(doc=doc), self.assertRaises(recovery.RecoveryError):
                recovery.format_features(doc, "Archive")

    def test_sidecars_are_charged_and_invalid_inventory_rejected(self):
        footprint = capacity.package_footprint(
            100, 20, 10, sidecar_bytes=50, largest_sidecar_bytes=40
        )
        self.assertEqual(footprint["package_bytes"], 180)
        self.assertEqual(footprint["largest_sidecar_bytes"], 40)
        with self.assertRaises(Problem):
            capacity.package_footprint(100, sidecar_bytes=20, largest_sidecar_bytes=30)
        receipt = {
            "artifact": "p/payload.tar",
            "artifact_bytes": 100,
            "artifact_sha256": "0" * 64,
            "manifest": "p/members.jsonl.gz",
            "manifest_bytes": 20,
            "manifest_sha256": "1" * 64,
            "parity_percent": 5,
            "sidecars": [
                {"path": "../recovery.par2", "bytes": 10, "sha256": "2" * 64, "role": "par2-index"}
            ],
        }
        with self.assertRaises(recovery.RecoveryError):
            recovery.package_objects(receipt)

    def test_parity_percentage_is_bounded_integer(self):
        for invalid in (-1, 101, 5.5, True, "5"):
            with self.subTest(invalid=invalid), self.assertRaises(Problem):
                parity.check_options(invalid)
        self.assertEqual(parity.check_options(0), 0)
        self.assertEqual(parity.estimate_bytes(100, 0), 0)


if __name__ == "__main__":
    unittest.main()
