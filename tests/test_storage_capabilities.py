"""Storage observations do not turn a filesystem name into a safety guarantee."""

from __future__ import annotations

import ctypes
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from archivist import ltfs_lifecycle, recovery, snapshots, storage_capabilities as storage
from archivist.progress import Progress
from archivist.util import Problem


class LinuxMountTableTests(unittest.TestCase):
    host = {"boot_id": "test", "mount_namespace": "5"}
    instance = {**host, "mount_id": "81", "device": "9:1"}
    root = b"1 0 8:0 / / rw - ext4 /dev/test rw\n"

    def query(self, path, table, progress=None):
        with mock.patch.object(
            snapshots, "_query", return_value=mock.Mock(stdout="")
        ), mock.patch.object(recovery, "open", return_value=io.BytesIO(table), create=True):
            snapshots._no_nested(Path(path), {"btrfs": "fixture"}, progress)

    def absent(self, table, progress=None):
        with mock.patch.object(ltfs_lifecycle, "_host", return_value=self.host), mock.patch.object(
            recovery, "open", return_value=io.BytesIO(table), create=True
        ):
            return ltfs_lifecycle._mount_absent(self.instance, progress)

    def test_large_mount_table_reaches_last_containing_mount_and_reused_device(self):
        options = b"rw," + b"a" * 8192
        table = self.root + b"".join(
            b"%d 1 8:2 / /other/%d rw - ext4 /dev/test %s\n" % (n, n, options)
            for n in range(1000, 2024)
        )
        self.assertGreater(len(table), 8 * 1024 * 1024)
        self.assertTrue(self.absent(table))
        self.query("/source", table)
        table += b"91 1 9:1 / /source/tape rw - fuse.ltfs /dev/test ro\n"
        with mock.patch.object(recovery, "open", return_value=io.BytesIO(table), create=True):
            result = recovery._linux_filesystem("/source/tape/file", "9:1", mount_id="91")
        self.assertEqual(result["mount_id"], "91")
        self.assertTrue(result["read_only"])
        self.assertFalse(self.absent(table))
        with self.assertRaises(Problem) as nested:
            self.query("/source", table)
        self.assertEqual(nested.exception.code, "SNAPSHOT_NESTED_MOUNT")

    def test_nonbreaking_space_is_part_of_a_mount_name(self):
        path = "/source\u00a0disk"
        table = self.root + f"91 1 9:1 / {path}/child rw - ext4 /dev/test rw\n".encode()
        with mock.patch.object(recovery, "open", return_value=io.BytesIO(table), create=True):
            result = recovery._linux_filesystem(path + "/child", "9:1")
        self.assertEqual(result["mount_path"], path + "/child")
        with self.assertRaises(Problem) as nested:
            self.query(path, table)
        self.assertEqual(nested.exception.code, "SNAPSHOT_NESTED_MOUNT")

    def test_missing_or_truncated_mounts_never_establish_absence(self):
        for table in (b"", self.root[:-1], self.root + b"x 1 9:2 / /source rw\n"):
            with self.subTest(size=len(table)):
                with self.assertRaises(Problem) as missing:
                    self.absent(table)
                self.assertEqual(missing.exception.code, "LTFS_MOUNTS")
                with self.assertRaises(Problem) as nested:
                    self.query("/source", table)
                self.assertEqual(nested.exception.code, "SNAPSHOT_MOUNTS")

    def test_cancellation_survives_mount_enumeration(self):
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as missing:
            self.absent(self.root, progress)
        self.assertEqual(missing.exception.code, "CANCELLED")
        with self.assertRaises(Problem) as nested:
            self.query("/source", self.root, progress)
        self.assertEqual(nested.exception.code, "CANCELLED")


class StorageCapabilityTests(Fixture):
    def test_capacity_domains_use_volume_identity_and_conservative_unknowns(self):
        a = {
            "filesystem": {"volume_id": "volume-guid", "source": "first-name"},
            "identity": {"platform": "win32", "device": "11", "inode": "1"},
        }
        b = {
            "filesystem": {"volume_id": "volume-guid", "source": "second-name"},
            "identity": {"platform": "win32", "device": "12", "inode": "2"},
        }
        self.assertEqual(storage.capacity_domain(a), storage.capacity_domain(b))
        a["filesystem"].update(driver="btrfs", source="/dev/shared")
        b["filesystem"].update(driver="btrfs", source="/dev/shared", volume_id="subvolume-2")
        self.assertEqual(storage.capacity_domain(a), storage.capacity_domain(b))
        self.assertEqual(
            storage.capacity_domain({"identity": {"inode": "1"}}),
            storage.capacity_domain({"identity": {"inode": "2"}}),
        )
        b["filesystem"]["source"] = "/dev/independent"
        self.assertNotEqual(storage.capacity_domain(a), storage.capacity_domain(b))

    def test_inspection_of_planned_output_is_read_only_and_bound_to_ancestor(self):
        requested = self.base / "planned" / "archive"
        before = sorted(str(path) for path in self.base.iterdir())
        result = storage.inspect_path(requested, "staging")
        self.assertEqual(Path(result["existing_ancestor"]).resolve(), self.base.resolve())
        self.assertFalse(result["requested_exists"])
        self.assertEqual(result["observation_scope"], "nearest_existing_ancestor")
        self.assertIn("ANCESTOR_ONLY", [warning["code"] for warning in result["warnings"]])
        self.assertEqual(result["atomic_no_replace"], "not_probed")
        self.assertGreater(result["total_bytes"], 0)
        self.assertEqual(before, sorted(str(path) for path in self.base.iterdir()))
        self.assertNotIn("free_bytes", result["binding"])
        self.assertNotIn("observed_at", result["binding"])
        json.dumps(result)

    def test_existing_file_and_invalid_role_are_not_directory_capabilities(self):
        path = self.base / "regular"
        path.write_bytes(b"content")
        with self.assertRaises(Problem) as error:
            storage.inspect_path(path)
        self.assertEqual(error.exception.code, "STORAGE_DIR")
        with self.assertRaises(Problem) as error:
            storage.inspect_path(self.base, "erase")
        self.assertEqual(error.exception.code, "STORAGE_ROLE")
        with self.assertRaises(Problem):
            storage.inspect_path("")

    def test_link_path_is_not_followed_for_inspection(self):
        link = self.base / "link"
        try:
            link.symlink_to(self.base, target_is_directory=True)
        except OSError as exc:
            self.skipTest("Fixture host cannot create directory links: " + str(exc))
        with self.assertRaises(Problem) as error:
            storage.inspect_path(link)
        self.assertEqual(error.exception.code, "LINK_PATH")

    def test_linux_mountinfo_longest_component_and_escape_decoding(self):
        table = self.base / "mountinfo"
        table.write_text(
            "10 1 8:1 / / rw,relatime - ext4 /dev/root rw\n"
            "11 10 8:2 / /media/disk\\040one ro,nosuid - vfat /dev/sdb1 rw\n"
            "12 10 8:3 / /media/disk\\040one-other rw - exfat /dev/sdc1 rw\n"
            "13 11 8:4 /folder\\134name /media/disk\\040one/nested rw - ntfs3 /dev/sdd1 rw\n",
            encoding="utf-8",
        )
        result = recovery._linux_filesystem("/media/disk one/files", "8:2", table)
        self.assertEqual(result["driver"], "vfat")
        self.assertEqual(result["mount_path"], "/media/disk one")
        self.assertTrue(result["read_only"])
        nested = recovery._linux_filesystem("/media/disk one/nested/files", "8:4", table)
        self.assertEqual(nested["driver"], "ntfs3")
        self.assertEqual(nested["mount_root"], "/folder\\name")
        with self.assertRaisesRegex(ValueError, "identities disagree"):
            recovery._linux_filesystem("/media/disk one/nested/files", "8:2", table)

    def test_mountinfo_incomplete_or_oversized_data_cannot_be_a_support_claim(self):
        table = self.base / "mountinfo"
        table.write_text("incomplete mount row\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            recovery._linux_filesystem("/", mountinfo=table)
        table.write_text("x" * 65537, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bounded inspection"):
            recovery._linux_filesystem("/", mountinfo=table)

    def test_btrfs_virtual_subvolume_device_requires_matching_descriptor_mount(self):
        table = self.base / "btrfs-mountinfo"
        table.write_text(
            "10 1 8:1 / / rw - ext4 /dev/root rw\n"
            "11 10 0:49 / /mnt/btrfs rw - btrfs /dev/loop7 rw\n"
            "12 10 0:49 /snapshot /mnt/bound ro - btrfs /dev/loop7 rw\n",
            encoding="utf-8",
        )
        result = recovery._linux_filesystem(
            "/mnt/btrfs/subvolume/file", "0:51", table, mount_id="11"
        )
        self.assertEqual(result["driver"], "btrfs")
        self.assertEqual(result["volume_id"], "0:49")
        self.assertEqual(result["path_device"], "0:51")
        self.assertEqual(result["mount_match"], "descriptor-mount-id")
        bound = recovery._linux_filesystem("/mnt/bound/file", "0:52", table, mount_id="12")
        self.assertEqual(bound["mount_root"], "/snapshot")
        self.assertTrue(bound["read_only"])
        with self.assertRaisesRegex(ValueError, "identities disagree"):
            recovery._linux_filesystem("/mnt/btrfs/subvolume/file", "0:51", table)
        with self.assertRaises(ValueError):
            recovery._linux_filesystem("/mnt/bound/file", "0:52", table, mount_id="11")
        with self.assertRaisesRegex(ValueError, "identities disagree"):
            recovery._linux_filesystem("/ordinary/file", "8:99", table, mount_id="10")

    def _native_facts(self, driver, readonly=False):
        return {
            "driver": driver,
            "basis": "fixture-native-volume-query",
            "mount_path": str(self.base),
            "source": "fixture-volume",
            "volume_id": "fixture-volume-identity",
            "read_only": readonly,
        }

    def _facts_for_driver(self, driver, readonly=False):
        # Resolve the real host's approved aliases before changing platform
        # dispatch; a mocked Windows platform must not disable macOS /var rules.
        root = self.base.resolve()
        with mock.patch.object(recovery.sys, "platform", "win32"), mock.patch.object(
            recovery, "_windows_filesystem", return_value=self._native_facts(driver, readonly)
        ):
            return recovery.filesystem_facts(root)

    def test_fat_family_has_exact_byte_limit_but_unknown_caps_are_not_invented(self):
        for driver in ("FAT", "FAT32", "vfat", "msdos", "msdosfs"):
            with self.subTest(driver=driver):
                facts = self._facts_for_driver(driver)
                self.assertEqual(facts["max_file_bytes"], 2**32 - 1)
                self.assertFalse(facts["case_sensitive"])
        for driver in ("exFAT", "NTFS", "ntfs3", "ext4", "btrfs", "xfs", "apfs"):
            with self.subTest(driver=driver):
                self.assertIsNone(self._facts_for_driver(driver)["max_file_bytes"])
        self.assertEqual(self._facts_for_driver("ntfs3")["name"], "ntfs")
        self.assertEqual(self._facts_for_driver("ntfs3")["driver"], "ntfs3")

    def test_generic_fuseblk_is_not_inferred_to_be_ntfs(self):
        facts = self._facts_for_driver("fuseblk")
        self.assertEqual(facts["name"], "unknown")
        self.assertEqual(facts["driver"], "fuseblk")
        self.assertIsNone(facts["max_file_bytes"])
        self.assertTrue(facts["issues"])

    def test_missing_native_metadata_is_an_explicit_unknown(self):
        root = self.base.resolve()
        with mock.patch.object(recovery.sys, "platform", "unsupported-fixture"):
            facts = recovery.filesystem_facts(root)
        self.assertEqual(facts["name"], "unknown")
        self.assertEqual(facts["basis"], "unavailable")
        self.assertIsNone(facts["max_file_bytes"])
        self.assertTrue(facts["issues"])

    def test_known_limits_cannot_be_overridden_by_larger_user_limits(self):
        observed = {"max_file_bytes": 2**32 - 1}
        self.assertEqual(storage.effective_file_limit(None, observed), 2**32 - 1)
        self.assertEqual(storage.effective_file_limit(10**12, observed), 2**32 - 1)
        self.assertEqual(storage.effective_file_limit(1024, observed), 1024)
        self.assertEqual(storage.effective_file_limit(0, observed), 0)
        self.assertIsNone(storage.effective_file_limit(None, {"max_file_bytes": None}))
        with self.assertRaises(Problem):
            storage.effective_file_limit(True, observed)

    def test_exfat_and_read_only_volume_are_explained_without_blanket_support(self):
        facts = self._facts_for_driver("exfat", readonly=True)
        with mock.patch.object(recovery, "filesystem_facts", return_value=facts):
            result = storage.inspect_path(self.base, "staging")
        self.assertTrue(result["read_only"])
        self.assertIsNone(result["max_file_bytes"])
        codes = {item["code"] for item in result["warnings"]}
        self.assertIn("READ_ONLY", codes)
        self.assertIn("LIMITED_FILESYSTEM_METADATA", codes)
        self.assertNotIn("FILE_SIZE_LIMIT", codes)

    def test_linux_apple_driver_does_not_imply_native_metadata_fidelity(self):
        for driver in ("hfs", "hfsplus"):
            facts = self._facts_for_driver(driver, readonly=True)
            facts["basis"] = "/proc/self/mountinfo"
            with self.subTest(driver=driver):
                with mock.patch.object(recovery, "filesystem_facts", return_value=facts):
                    result = storage.require_role(self.base, "source")
                codes = {item["code"] for item in result["warnings"]}
                self.assertIn("LINUX_APPLE_METADATA_LIMIT", codes)
                self.assertEqual("HFSPLUS_WRITE_QUALIFICATION" in codes, driver == "hfsplus")
        facts["basis"] = "Darwin statfs64"
        with mock.patch.object(recovery, "filesystem_facts", return_value=facts):
            result = storage.inspect_path(self.base, "source")
        self.assertNotIn(
            "LINUX_APPLE_METADATA_LIMIT", {item["code"] for item in result["warnings"]}
        )

    def test_changed_directory_during_inspection_is_refused(self):
        real_identity = storage.root_identity(self.base)
        changed = {**real_identity, "inode": "other"}
        with mock.patch.object(storage, "root_identity", side_effect=[real_identity, changed]):
            with self.assertRaises(Problem) as error:
                storage.inspect_path(self.base)
        self.assertEqual(error.exception.code, "STORAGE_CHANGED")

    def test_current_native_host_query_has_a_named_basis(self):
        result = storage.inspect_path(self.base)
        if sys.platform not in ("win32", "darwin") and not sys.platform.startswith("linux"):
            self.skipTest("No native inspection adapter on this host")
        self.assertNotEqual(result["filesystem"]["basis"], "unavailable", result)
        self.assertTrue(result["filesystem"]["driver"], result)
        self.assertIsInstance(result["read_only"], bool)

    def test_darwin_name_limit_does_not_invent_a_byte_encoding_contract(self):
        native = {"driver": "apfs", "case_sensitive": False, "basis": "fixture"}
        with mock.patch.object(recovery.sys, "platform", "darwin"):
            with mock.patch.object(recovery, "_darwin_filesystem", return_value=native):
                with mock.patch.object(recovery.os, "statvfs", create=True) as query:
                    query.return_value.f_namemax = 255
                    query.return_value.f_flag = 0
                    facts = recovery.filesystem_facts(self.base.resolve())
        self.assertFalse(facts["case_sensitive"])
        self.assertEqual(facts["name_max"]["value"], 255)
        self.assertNotEqual(facts["name_max"]["unit"], "bytes")

    @unittest.skipUnless(sys.platform == "darwin", "Darwin volume capabilities require macOS")
    def test_darwin_case_capability_matches_actual_owned_name_lookup(self):
        path = self.base.resolve() / "capability-case-test"
        path.mkdir()
        (path / "lowercase").write_bytes(b"owned fixture")
        native = recovery._darwin_case_sensitive(path)
        self.assertIsInstance(native, bool)
        self.assertEqual(native, not (path / "LOWERCASE").exists())

    @unittest.skipUnless(sys.platform == "darwin", "Darwin header ABI oracle requires macOS")
    def test_darwin_attribute_layout_matches_compiler_headers(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("Native Darwin header oracle requires an installed C compiler")
        code = (
            "#include <sys/attr.h>\n#include <stddef.h>\n#include <stdio.h>\n"
            'int main(void) { printf("%zu %zu %zu %u %u %u %u\\n", '
            "sizeof(struct attrlist), offsetof(struct attrlist, volattr), "
            "sizeof(vol_capabilities_attr_t), ATTR_BIT_MAP_COUNT, "
            "ATTR_VOL_INFO | ATTR_VOL_CAPABILITIES, VOL_CAPABILITIES_FORMAT, "
            "VOL_CAP_FMT_CASE_SENSITIVE); return 0; }\n"
        )
        with tempfile.TemporaryDirectory(dir=self.base) as temporary:
            root = Path(temporary)
            source, binary = root / "attrs.c", root / "attrs"
            source.write_text(code, encoding="ascii")
            subprocess.run(
                [compiler, str(source), "-o", str(binary)],
                check=True,
                timeout=30,
                capture_output=True,
            )
            result = subprocess.run(
                [str(binary)], check=True, timeout=10, capture_output=True, text=True
            )
        attributes, capabilities = recovery._darwin_attribute_types()
        self.assertEqual(
            [int(value) for value in result.stdout.split()],
            [
                ctypes.sizeof(attributes),
                attributes.volume.offset,
                ctypes.sizeof(capabilities) - 4,
                5,
                0x80020000,
                0,
                0x100,
            ],
        )

    @unittest.skipUnless(sys.platform == "darwin", "Darwin header ABI oracle requires macOS")
    def test_darwin_native_statfs_layout_matches_compiler_headers(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("Native Darwin header oracle requires an installed C compiler")
        code = (
            "#include <sys/mount.h>\n#include <stddef.h>\n#include <stdio.h>\n"
            'int main(void) { printf("%zu %zu %zu %zu %zu %zu\\n", '
            "sizeof(struct statfs), offsetof(struct statfs, f_fsid), "
            "offsetof(struct statfs, f_flags), offsetof(struct statfs, f_fstypename), "
            "offsetof(struct statfs, f_mntonname), offsetof(struct statfs, f_mntfromname)); "
            "return 0; }\n"
        )
        with tempfile.TemporaryDirectory(dir=self.base) as temporary:
            root = Path(temporary)
            source, binary = root / "statfs.c", root / "statfs"
            source.write_text(code, encoding="ascii")
            subprocess.run(
                [compiler, str(source), "-o", str(binary)],
                check=True,
                timeout=30,
                capture_output=True,
            )
            result = subprocess.run(
                [str(binary)], check=True, timeout=10, capture_output=True, text=True
            )
        structure = recovery._darwin_statfs_type()
        expected = [
            ctypes.sizeof(structure),
            structure.fsid.offset,
            structure.flags.offset,
            structure.driver.offset,
            structure.mount_path.offset,
            structure.source.offset,
        ]
        self.assertEqual([int(value) for value in result.stdout.split()], expected)


if __name__ == "__main__":
    unittest.main()
