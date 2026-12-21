"""Reader-first checks for explicit ordinary TAR payload header profiles."""

import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import unittest

from test_core import Fixture
from archivist import analytics, planning, recovery
from archivist.store import Store
from archivist.util import json_read, Problem


class HeaderProfiles(unittest.TestCase):
    def test_independent_reader_rejects_substitution_and_extensions(self):
        for dialect, writer, name in (
            ("gnu", tarfile.GNU_FORMAT, "g/" + "q" * 150),
            ("ustar", tarfile.USTAR_FORMAT, "u" * 85 + "/" + "z" * 40),
            ("pax", tarfile.PAX_FORMAT, "p" * 180),
        ):
            info = tarfile.TarInfo(name)
            info.mtime = 100
            header = info.tobuf(format=writer, encoding="utf-8") + bytes(1024)
            for kind, reader in (
                ("ustar", recovery.UstarPayloadInfo),
                ("gnu", recovery.GnuPayloadInfo),
            ):

                def parse():
                    with tarfile.open(fileobj=io.BytesIO(header), mode="r|", tarinfo=reader) as tar:
                        self.assertEqual(tar.next().name, name)

                if kind != dialect:
                    with self.assertRaises(recovery.RecoveryError):
                        parse()
                else:
                    parse()

    def test_legacy_seconds_are_never_used_to_relax_pax_equality(self):
        entry = tarfile.TarInfo("f")
        entry.mtime = -1
        row = {"name": "f", "kind": "file", "mtime_ns": -1, "mode": entry.mode}
        recovery.validate_member_metadata(entry, row, tar_format="gnu")
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_member_metadata(entry, row)
        entry.mtime = 0
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_member_metadata(entry, row, tar_format="gnu")

    def test_legacy_feature_must_be_declared_and_understood(self):
        feature = recovery.TAR_HEADER_FEATURE
        base = dict(
            format="AP20Archive/2",
            tar_format="gnu",
            required_features=[feature],
            helper_capabilities=[feature],
        )
        recovery.format_features(base, "Archive")
        for patch in (
            {"required_features": []},
            {"helper_capabilities": []},
            {"tar_format": "v7"},
            {"preservation": recovery.XATTR_PROFILE},
        ):
            with self.assertRaises(recovery.RecoveryError):
                recovery.format_features({**base, **patch}, "Archive")


class TarWriters(Fixture):
    def test_ustar_exact_field_limits_and_gnu_base256(self):
        accepted = "a" * 155 + "/" + "b" * 100
        planning.check_legacy_header("ustar", accepted, 2**33 - 1, (2**33) * 10**9 - 1)
        for name, size, mtime in [
            (accepted, 2**33, 0),
            ("n", 0, -1),
            ("n", 0, 2**33 * 10**9),
            ("a" * 156 + "/b", 0, 0),
            ("a/" + "é" * 51, 0, 0),
            ("q" * 101, 0, 0),
        ]:
            with self.assertRaises(Problem) as exc:
                planning.check_legacy_header("ustar", name, size, mtime)
            self.assertEqual(exc.exception.code, "TAR_LIMIT")
            planning.check_legacy_header("gnu", name, size, mtime)

    def test_saved_inventory_refuses_illegal_tar_in_new_plan_and_zip_edit(self):
        self.file("q" * 101)
        sid = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        with self.assertRaises(Problem) as exc:
            self.plan(sid, tar_format="ustar")
        self.assertEqual(exc.exception.code, "TAR_LIMIT")
        plan = self.plan(sid, codec="zip-store", tar_format="ustar")
        self.assert_approved_problem(
            "TAR_LIMIT",
            "revise",
            {"plan_id": plan["id"], "compression": {"packages": "all", "codec": "gzip"}},
        )
        self.assert_problem(
            "TAR_FORMAT", "preflight_plan", {"snapshots": [sid], "policy": {"tar_format": "v7"}}
        )
        self.assertNotIn("tar_format", planning.Policy().record())

    def test_calibration_does_not_confuse_gnu_headers_with_pax(self):
        self.file("item", b"sample" * 1000)
        sid = self.scan()["snapshot_id"]
        gnu = self.plan(sid, codec="gzip", tar_format="gnu")
        pax = self.plan(sid, codec="gzip")
        self.build(gnu)
        with Store(self.workspace) as store:
            for plan, expected in [(gnu, 1), (pax, 0)]:
                report = analytics.estimates(store, plan["id"])
                self.assertEqual(sum(r["sample_count"] for r in report["rows"]), expected)

    def test_legacy_profiles_require_ordinary_files(self):
        self.file("abc")
        plan = self.plan(tar_format="gnu")
        self.assert_problem(
            "TAR_PROFILE",
            "preflight_build",
            {
                "plan_id": plan["id"],
                "output": str(self.base / "bad"),
                "preservation": recovery.XATTR_PROFILE,
            },
        )
        self.assertFalse((self.base / "bad").exists())

    def _roundtrip(self, dialect, codec, name):
        data = b"independent opening and recovery" * 100
        path = self.file(name, data)
        stamp = 1_660_000_001_987_654_300
        os.utime(path, ns=(stamp, stamp))
        expected_stamp = path.stat().st_mtime_ns
        plan = self.plan(tar_format=dialect, codec=codec)
        root = Path(self.build(plan)["path"])
        index = recovery.validate_kit(root)["index"]
        self.assertEqual(index["tar_format"], dialect)
        self.assertEqual(self.build(plan)["state"], "COMPLETE")
        namespace = index["sources"][0]["namespace"]
        checked = []
        for ref in index["packages"]:
            receipt = json_read(root / ref["receipt"])
            if "tar_format" not in receipt:
                continue
            self.assertEqual(receipt["tar_format"], dialect)
            artifact = root / receipt["artifact"]
            with tarfile.open(artifact, "r:*", encoding="utf-8") as tar:
                entry = tar.next()
                self.assertEqual(entry.mtime, expected_stamp // 10**9)
                self.assertEqual(entry.name, namespace + "/" + name)
                self.assertEqual(tar.extractfile(entry).read(), data)
                checked.append(entry.name)
            if shutil.which("tar") and sys.platform.startswith("linux"):
                self.assertEqual(
                    subprocess.check_output(["tar", "-xOf", str(artifact)], timeout=30), data
                )
        self.assertEqual(checked, [namespace + "/" + name])
        for folder in (self.source, self.workspace):
            shutil.rmtree(folder)
        out = self.base / "out"
        run = subprocess.run(
            [
                sys.executable,
                "-I",
                str(root / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(root),
                "--to",
                str(out),
            ],
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        restored = out / namespace / name
        self.assertEqual(restored.read_bytes(), data)
        self.assertEqual(restored.stat().st_mtime_ns, expected_stamp)

    def test_ustar_split_prefix_gzip_and_standalone_restore(self):
        self._roundtrip("ustar", "gzip", "a" * 59 + "/" + "川" * 21)

    def test_gnu_longname_and_standalone_restore(self):
        self._roundtrip("gnu", "none", "p/" + "x" * 111)
