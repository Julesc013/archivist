"""Target limits and distinct output directories precede archive payload reads."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_restore
import test_recovery_v2
from archivist import recovery


class RestoreNameTests(Fixture):
    bundle = test_recovery_v2.RecoveryV2Tests.bundle
    tar_bytes = test_recovery_v2.RecoveryV2Tests.tar_bytes
    reseal = test_recovery_v2.RecoveryV2Tests.reseal

    def test_known_component_limit_refuses_before_probe_or_payload(self):
        archive = self.bundle()
        facts = {**recovery.filesystem_facts(self.base), "name_max": {"value": 7, "unit": "bytes"}}
        with mock.patch.object(recovery, "filesystem_facts", return_value=facts), mock.patch.object(
            recovery, "probe_storage", side_effect=AssertionError("write probe ran too early")
        ), mock.patch.object(
            recovery, "verify_package", side_effect=AssertionError("payload read too early")
        ):
            with self.assertRaisesRegex(recovery.RecoveryError, "component limit"):
                reviewed_restore(archive, self.base / "out")
        self.assertFalse((self.base / "out").exists())
        self.assertFalse(list(self.base.glob(".out.partial-*")))

    def test_application_review_carries_observed_limits_into_the_reader(self):
        archive = self.bundle()
        facts = {**recovery.filesystem_facts(self.base), "name_max": {"value": 1, "unit": "bytes"}}
        output = self.base / "destination"
        with mock.patch.object(recovery, "filesystem_facts", return_value=facts):
            with self.assertRaisesRegex(recovery.RecoveryError, "component limit"):
                self.app.call("preflight_restore", {"bundle": str(archive), "output": str(output)})
        self.assertFalse(output.exists())

    def paths(self, name):
        db = sqlite3.connect("")
        self.addCleanup(db.close)
        recovery.create_path_table(db)
        db.execute("INSERT INTO paths VALUES (?,?, 'file', 1, 0, 0, 384)", (name, name.casefold()))
        return db

    def test_utf16_limits_count_surrogate_pairs_not_utf8_or_codepoints(self):
        db = self.paths("😀😀😀")
        facts = {"driver": "NTFS", "name_max": {"value": 6, "unit": "UTF-16 code units"}}
        report = recovery.check_destination_paths(db, facts, self.base / "out")
        self.assertEqual(report["component_limit"], facts["name_max"])
        facts["name_max"]["value"] = 5
        with self.assertRaisesRegex(recovery.RecoveryError, "component limit"):
            recovery.check_destination_paths(db, facts, self.base / "out")

    def test_utf8_limit_and_unknown_encoding_are_not_confused(self):
        db = self.paths("ééé")
        facts = {"driver": "ext4", "name_max": {"value": 5, "unit": "bytes"}}
        with self.assertRaisesRegex(recovery.RecoveryError, "component limit"):
            recovery.check_destination_paths(db, facts, self.base / "out")
        facts["name_max"] = {"value": 5, "unit": "native limit; encoding unit unverified"}
        report = recovery.check_destination_paths(db, facts, self.base / "out")
        self.assertFalse(report["component_limit_checked"])

    def test_linux_native_name_units_are_not_mislabeled_as_utf8_bytes(self):
        # ntfs3 and hfsplus expose 255 native Unicode units through statvfs.
        # This name needs only 100 units but 300 UTF-8 bytes. Other FUSE/native
        # charset adapters cannot be assigned byte semantics from their label.
        db = self.paths("界" * 100)
        for driver in ("ntfs3", "ntfs", "hfsplus", "hfs", "fuseblk", "fuse.ltfs"):
            with self.subTest(driver=driver), mock.patch.object(
                recovery, "sys", SimpleNamespace(platform="linux")
            ), mock.patch.object(
                recovery, "_linux_mount_identity", return_value=("7", "8:9")
            ), mock.patch.object(
                recovery, "_linux_filesystem", return_value={"driver": driver}
            ), mock.patch.object(
                recovery.os,
                "statvfs",
                return_value=SimpleNamespace(f_flag=0, f_namemax=255),
                create=True,
            ):
                facts = recovery.filesystem_facts(self.base)
                report = recovery.check_destination_paths(db, facts, self.base / "out")
                self.assertEqual(facts["name_max"]["value"], 255)
                self.assertFalse(report["component_limit_checked"])

    def test_linux_observed_byte_limit_remains_enforced(self):
        db = self.paths("界" * 100)
        with mock.patch.object(
            recovery, "sys", SimpleNamespace(platform="linux")
        ), mock.patch.object(
            recovery, "_linux_mount_identity", return_value=("7", "8:9")
        ), mock.patch.object(
            recovery, "_linux_filesystem", return_value={"driver": "ext4"}
        ), mock.patch.object(
            recovery.os,
            "statvfs",
            return_value=SimpleNamespace(f_flag=0, f_namemax=255),
            create=True,
        ):
            facts = recovery.filesystem_facts(self.base)
        self.assertEqual(facts["name_max"], {"value": 255, "unit": "bytes"})
        with self.assertRaisesRegex(recovery.RecoveryError, "component limit"):
            recovery.check_destination_paths(db, facts, self.base / "out")

    def test_total_path_limit_reserves_the_terminating_null_byte(self):
        output = self.base / "out"
        db = self.paths("ééé")
        encoded_size = len(str(output / "ééé").encode("utf-8"))
        facts = {"driver": "ext4", "path_max": {"value": encoded_size + 1, "unit": "bytes"}}
        report = recovery.check_destination_paths(db, facts, output)
        self.assertTrue(report["path_limit_checked"])
        facts["path_max"]["value"] = encoded_size
        with self.assertRaisesRegex(recovery.RecoveryError, "total path limit"):
            recovery.check_destination_paths(db, facts, output)

    def test_owned_work_path_is_checked_even_when_final_path_fits(self):
        output = self.base / "out"
        partial = self.base / ".out.partial-00000000"
        db = self.paths("file")
        facts = {
            "driver": "ext4",
            "path_max": {"value": len(str(partial / "file")), "unit": "bytes"},
        }
        recovery.check_destination_paths(db, facts, output)
        with self.assertRaisesRegex(recovery.RecoveryError, "total path limit"):
            recovery.check_destination_paths(db, facts, output, alternate_outputs=(partial,))

    def test_new_ancestor_names_and_control_paths_receive_the_same_limits(self):
        output = self.base / "out"
        db = self.paths("file")
        facts = {"driver": "ext4", "name_max": {"value": 7, "unit": "bytes"}}
        for field in ("alternate_outputs", "control_paths"):
            with self.subTest(field=field), self.assertRaisesRegex(
                recovery.RecoveryError, "component limit"
            ):
                recovery.check_destination_paths(
                    db, facts, output, **{field: (self.base / "too-long-ancestor" / "data",)}
                )

    def test_fat_forbidden_names_are_refused_on_non_windows_hosts_too(self):
        for name in ("bad:name", "trailing.", "COM1.txt", "NUL"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(recovery.RecoveryError, "destination filesystem"):
                    recovery.check_destination_paths(
                        self.paths(name), {"driver": "vfat"}, self.base / "out"
                    )

    def archive_with_directories(self):
        (self.source / "left").mkdir()
        (self.source / "right").mkdir()
        self.file("ordinary", b"kept")
        return Path(self.build()["path"])

    def aliased_directories(self):
        actual = recovery.directory_identity
        remembered = []

        def identity(path):
            result = actual(path)
            if any(".partial-" in part or ".archivist-restore-" in part for part in path.parts):
                if path.name == "left":
                    remembered[:] = [result]
                elif path.name == "right" and remembered:
                    return remembered[0]
            return result

        return mock.patch.object(recovery, "directory_identity", identity)

    def test_native_directory_alias_refuses_before_decoding_payload(self):
        archive = self.archive_with_directories()
        with self.aliased_directories(), mock.patch.object(
            recovery, "verify_package", wraps=recovery.verify_package
        ) as decoded:
            with self.assertRaisesRegex(recovery.RecoveryError, "directory names collide"):
                reviewed_restore(archive, self.base / "out")
            decoded.assert_not_called()
        self.assertFalse((self.base / "out").exists())

    def test_collection_directory_alias_refuses_before_decoding_payload(self):
        archive = self.archive_with_directories()
        args = {"bundles": [str(archive)], "output": str(self.base / "out")}
        review = self.app.call("preflight_collection_restore", args)
        with self.aliased_directories(), mock.patch.object(
            recovery, "verify_package", wraps=recovery.verify_package
        ) as decoded:
            with self.assertRaisesRegex(recovery.RecoveryError, "directory names collide"):
                self.app.call("collection_restore", {**args, "approval": review["approval"]})
            decoded.assert_not_called()
        self.assertFalse((self.base / "out").exists())

    def test_collection_published_missing_directory_is_never_recreated(self):
        archive = self.archive_with_directories()
        output = self.base / "out"
        args = {"bundles": [str(archive)], "output": str(output)}
        review = self.app.call("preflight_collection_restore", args)
        result = self.app.call("collection_restore", {**args, "approval": review["approval"]})
        missing = next(output.rglob("left"))
        missing.rmdir()
        args["session"] = result["session"]
        review = self.app.call("preflight_collection_restore", args)
        with self.assertRaisesRegex(recovery.RecoveryError, "was not recreated"):
            self.app.call("collection_restore", {**args, "approval": review["approval"]})
        self.assertFalse(missing.exists())

    def test_collection_equivalent_file_names_do_not_share_one_native_identity(self):
        self.file("left.txt", b"same bytes")
        self.file("right.txt", b"same bytes")
        archive = Path(self.build()["path"])
        output = self.base / "out"
        args = {"bundles": [str(archive)], "output": str(output)}
        review = self.app.call("preflight_collection_restore", args)
        actual = Path.stat

        def observed(path, *args, **kwargs):
            value = actual(path, *args, **kwargs)
            if path.name == "right.txt" and any(
                ".archivist-restore-" in part for part in path.parts
            ):
                other = actual(path.with_name("left.txt"))
                fields = {key: getattr(value, key) for key in dir(value) if key.startswith("st_")}
                fields.update(st_dev=other.st_dev, st_ino=other.st_ino)
                return SimpleNamespace(**fields)
            return value

        with mock.patch.object(Path, "stat", observed):
            with self.assertRaisesRegex(recovery.RecoveryError, "file names collide"):
                self.app.call("collection_restore", {**args, "approval": review["approval"]})
        self.assertFalse(output.exists())

    def test_replaced_empty_directory_prevents_final_publication(self):
        archive = self.archive_with_directories()
        original = recovery.verify_package
        replaced = []

        def replace(*args, **kwargs):
            result = original(*args, **kwargs)
            output = args[3]
            target = next(output.rglob("left"), None) if output else None
            if target is not None and not replaced:
                target.rename(self.base / "retained-directory")
                target.mkdir()
                replaced.append(target)
            return result

        with mock.patch.object(recovery, "verify_package", replace):
            with self.assertRaisesRegex(recovery.RecoveryError, "directory identity changed"):
                reviewed_restore(archive, self.base / "out")
        self.assertTrue(replaced)
        self.assertFalse((self.base / "out").exists())
