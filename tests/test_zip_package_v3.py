"""Independent containers first. Seal each receipt before asking the kit to read it."""

import io
import stat
import struct
import zipfile
from unittest import mock

import test_recovery_v2 as legacy
from test_core import Fixture
from archivist import recovery
from archivist.util import atomic_json, json_read


class ZipReaderTests(Fixture):
    reseal = legacy.RecoveryV2Tests.reseal

    def example(
        self,
        label="example",
        *,
        codec="zip-store",
        data=b"x",
        name="safe.txt",
        bits=stat.S_IFREG | 0o600,
        method=None,
        force=False,
    ):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", allowZip64=True) as z:
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = bits << 16
            entry.compress_type = (
                (zipfile.ZIP_DEFLATED if codec == "zip-deflate" else zipfile.ZIP_STORED)
                if method is None
                else method
            )
            with z.open(entry, "w", force_zip64=force) as file:
                file.write(data)
        root = legacy.RecoveryV2Tests.bundle(self, label, buffer.getvalue())
        (root / "payload.tar").rename(root / "payload.zip")
        receipt = json_read(root / "receipt.json")
        del receipt["tar_bytes"]
        receipt.update(
            format="AP20Package/2",
            required_features=["zip-payload-v1"],
            codec=codec,
            artifact="payload.zip",
        )
        atomic_json(root / "receipt.json", receipt)
        index = json_read(root / "ARCHIVE.json")
        index.update(
            format="AP20Archive/2",
            required_features=["zip-payload-v1"],
            helper_capabilities=["zip-payload-v1"],
            zip_payloads=True,
        )
        atomic_json(root / "ARCHIVE.json", index)
        self.reseal(root)
        return root

    def verify(self, root, output=None):
        index = recovery.validate_kit(root)["index"]
        return recovery.verify_package(root, index["packages"][0], output=output)

    def test_store_deflate_and_forced_zip64_readback(self):
        for codec in ("zip-store", "zip-deflate"):
            for force in (False, True):
                label = codec + str(force)
                root = self.example(label, codec=codec, force=force)
                out = self.base / ("restored-" + label)
                out.mkdir()
                self.assertEqual(self.verify(root, out)["state"], "CONTENTS_VERIFIED")
                self.assertEqual((out / "safe.txt").read_bytes(), b"x")

    def test_sealed_container_must_match_manifest_and_recipe(self):
        for label, options, message in (
            ("content", dict(data=b"y"), "content checksum"),
            ("name", dict(name="other.txt"), "sequence"),
            ("kind", dict(bits=stat.S_IFDIR | 0o600), "metadata"),
            ("method", dict(method=zipfile.ZIP_DEFLATED), "method"),
            ("length", dict(data=b""), "metadata"),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(recovery.RecoveryError, message):
                self.verify(self.example(label, **options))

    def test_no_silent_downgrade_or_fictitious_tar_size(self):
        for label, doc, changes, message in (
            ("reader", "ARCHIVE", dict(helper_capabilities=[]), "declare ZIP support"),
            ("feature", "receipt", dict(required_features=[]), "features"),
            ("tar", "receipt", dict(tar_bytes=10240), "TAR length"),
            ("count", "receipt", dict(member_count=65537), "ZIP member count"),
            ("profile", "receipt", dict(preservation=recovery.XATTR_PROFILE), "logical-files"),
        ):
            root = self.example(label)
            path = root / (doc + ".json")
            atomic_json(path, {**json_read(path), **changes})
            self.reseal(root)
            with self.subTest(label=label), self.assertRaisesRegex(recovery.RecoveryError, message):
                self.verify(root)

    def test_metadata_budget_precedes_central_directory_allocation(self):
        root = self.example()
        with mock.patch.object(recovery, "MAX_ZIP_CENTRAL", 24), self.assertRaisesRegex(
            recovery.RecoveryError, "metadata read"
        ):
            self.verify(root)

    def small_zip64(self):
        # Make the standard writer emit real ZIP64 sizes and offsets in a
        # tiny artifact, including an empty member with only an extended offset.
        entries = [("one", b"0" * 256), ("写真/📷", b""), ("last", b"1" * 300)]
        path = self.base / "test.zip"
        with mock.patch.object(zipfile, "ZIP64_LIMIT", 100):
            with zipfile.ZipFile(path, "w", allowZip64=True) as archive:
                for name, body in entries:
                    info = zipfile.ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | 0o600) << 16
                    archive.writestr(info, body)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual([(x.filename, archive.read(x)) for x in archive.infolist()], entries)
        return path, entries

    @staticmethod
    def read_members(path, entries):
        receipt = dict(
            artifact_bytes=path.stat().st_size, member_count=len(entries), codec="zip-store"
        )
        expected = (
            dict(kind="file", name=name, mtime_ns=0, mode=0o600, size=len(body))
            for name, body in entries
        )
        return [
            (row["name"], member.read())
            for row, member in recovery._zip_rows(path, receipt, expected)
        ]

    def test_central_sizes_offsets_and_utf8_without_retaining_a_member_index(self):
        path, entries = self.small_zip64()
        with path.open("rb") as stream:
            budget = recovery.MetadataBudget(stream, path.stat().st_size, 8192, 16384)
            with recovery._PackageZip(budget) as archive:
                self.assertEqual(
                    [entry.filename for entry in archive.entries()], [name for name, _ in entries]
                )
                self.assertEqual(archive.infolist(), [])
                self.assertEqual(archive.NameToInfo, {})
        self.assertEqual(self.read_members(path, entries), entries)

    def test_optional_extra_does_not_displace_extended_sizes(self):
        other = struct.pack("<HH3s", 0xCAFE, 3, b"abc")
        offsets = struct.pack("<HHQ", 1, 8, 2**40)
        for extra in (other + offsets, offsets + other):
            self.assertEqual(recovery._zip_sizes(extra, 2, 2, 0xFFFFFFFF), [2, 2, 2**40])
        for extra in (other, offsets * 2, offsets[:-1], other[:3]):
            with self.assertRaises(recovery.RecoveryError):
                recovery._zip_sizes(extra, 2, 2, 0xFFFFFFFF)

    def test_inconsistent_zip64_records_never_complete(self):
        path, entries = self.small_zip64()
        data = path.read_bytes()
        central = data.index(b"PK\x01\x02")
        end64 = data.index(b"PK\x06\x06")
        locator = data.index(b"PK\x06\x07")
        for field, location, fmt, value in (
            ("first offset", central + 42, "<I", 1),
            ("extension length", central + 46 + 3 + 2, "<H", 7),
            ("disk", central + 34, "<H", 1),
            ("entry count", end64 + 32, "<Q", 2),
            ("local overlap", central + 46 + 3 + 4 + 8, "<Q", 257),
            ("locator", locator + 8, "<Q", end64 - 1),
            ("trailing comment", len(data) - 2, "<H", 1),
        ):
            with self.subTest(field=field):
                mutated = bytearray(data)
                struct.pack_into(fmt, mutated, location, value)
                path.write_bytes(mutated)
                with self.assertRaises(recovery.RecoveryError):
                    self.read_members(path, entries)

    def test_dos_time_clamps_and_rounds_without_local_timezone(self):
        self.assertEqual(recovery.zip_time(-(2**63) + 1), (1980, 1, 1, 0, 0, 0))
        self.assertEqual(recovery.zip_time(2**63 - 1), (2107, 12, 31, 23, 59, 58))
        self.assertEqual(recovery.zip_time(1700000001999999999), (2023, 11, 14, 22, 13, 20))
