"""Independent 7-Zip 25.01 controls. No Archivist writer is used to create these archives.

7zz a -t7z -m0=Copy (or LZMA2) -ms=off -mhc=off -mmt=1 -mtm=off -mta=off
-mtc=off -mtr=off out.7z safe.txt [empty more]. Contents x, empty and abcdef.
"""

import binascii
import io
import struct
from unittest import mock

import test_recovery_v2 as legacy
from test_core import Fixture
from archivist import recovery
from archivist.util import atomic_json, json_read

COPY = bytes.fromhex(
    "377abcaf271c0004c68ba615010000000000000034000000000000005021459e7801040600010901"
    "00070b01000101000c0100080a018316dc8c0000050111130073006100660065002e007400780074"
    "0000000000"
)
LZMA2 = bytes.fromhex(
    "377abcaf271c000489ae2fca050000000000000044000000000000008f923b6e0100007800010406"
    "0001090500070b010001212101000c0100080a018316dc8c00000501190c00000000000000000000"
    "000011130073006100660065002e0074007800740000000000"
)
MULTI = bytes.fromhex(
    "377abcaf271c0004d823ecaf0f000000000000006a000000000000005e603e240100056162636465"
    "660001000078000104060002090a0500070b0200012121010001212101000c060100080a01ef398e"
    "4b8316dc8c000005030e01800f0180190b000000000000000000000011290065006d007000740079"
    "0000006d006f0072006500000073006100660065002e0074007800740000000000"
)
EMPTY = bytes.fromhex(
    "377abcaf271c00043d4dad9900000000000000001e0000000000000058139de40105010e01800f01"
    "8019020000110d0065006d0070007400790000000000"
)


ENCODED_TREE = bytes.fromhex(
    "377abcaf271c0004736d32969a0000000000000022000000000000006e5a3a7d0100046b6e6f776e"
    "0001000662626262626262000000813307ae31a9462bea777a90f8d15aae907375850dc4fa6afe4c"
    "22ca11830b57e3c8af099b74c718afa1bf32283efc43189925748ad13984ee4ae419ad74a3941151"
    "4c86d387b182f43a242a05c5305af4a7b4463e34fdb29d7b33e48afbac93ccbe44f1c72cf315786d"
    "c5082b07b9a13d4bc5c4d6c37ca50bb190c9916090c6f42000001706140109808600070b01000123"
    "030101055d001000000c80ea0a014be124760000"
)


PLAIN_TREE = bytes.fromhex(
    "377abcaf271c00047c60e7af1400000000000000ea000000000000004be124760100046b6e6f776e"
    "000100066262626262626200010406000209090b00070b0200012121010001212101000c05070008"
    "0a01021ec67a59218009000005050e01e00f0120190b000000000000000000000011650074007200"
    "65006500000074007200650065002f0065006d00700074007900000074007200650065002f006200"
    "6c0061006e006b00000074007200650065002f006900740065006d002e0074007800740000007400"
    "7200650065002f00740077006f000000142a0100c39690f6c891dd0125398ff6c891dd01c39690f6"
    "c891dd01c39690f6c891dd01c39690f6c891dd01151601001080ed411080ed412080a4812080a481"
    "2080a4810000"
)


def reframe(packed, header):
    start = struct.pack("<QQI", len(packed), len(header), binascii.crc32(header))
    return COPY[:8] + struct.pack("<I", binascii.crc32(start)) + start + packed + header


def read(data, method=None):
    result = {}
    with recovery.SevenArchive(io.BytesIO(data), len(data), method) as archive:
        for info in archive.infolist():
            with archive.open(info) as member:
                result[info["name"]] = member.read(1024)
    return result


class IndependentReader(Fixture):
    reseal = legacy.RecoveryV2Tests.reseal

    def test_native_7zip_archives_and_manifest_recovery(self):
        self.assertEqual(read(EMPTY), {"empty": b""})
        self.assertEqual(read(MULTI), {"safe.txt": b"x", "empty": b"", "more": b"abcdef"})
        for codec, data, level in (("7z-copy", COPY, 0), ("7z-lzma2", LZMA2, 6)):
            root = legacy.RecoveryV2Tests.bundle(self, codec, data)
            (root / "payload.tar").rename(root / "payload.7z")
            receipt = json_read(root / "receipt.json")
            del receipt["tar_bytes"]
            receipt.update(
                format="AP20Package/2",
                required_features=["7z-nonsolid-v1"],
                codec=codec,
                level=level,
                artifact="payload.7z",
            )
            atomic_json(root / "receipt.json", receipt)
            index = json_read(root / "ARCHIVE.json")
            index.update(
                format="AP20Archive/2",
                required_features=["7z-nonsolid-v1"],
                seven_payloads=True,
                helper_capabilities=["7z-nonsolid-v1"],
            )
            atomic_json(root / "ARCHIVE.json", index)
            self.reseal(root)

            def verify():
                reference = recovery.validate_kit(root)["index"]["packages"][0]
                return recovery.verify_package(root, reference)

            self.assertEqual(verify()["state"], "CONTENTS_VERIFIED")
            receipt["codec"], receipt["level"] = ("7z-copy", 0) if level else ("7z-lzma2", 6)
            atomic_json(root / "receipt.json", receipt)
            self.reseal(root)
            with self.assertRaisesRegex(recovery.RecoveryError, "method differs"):
                verify()
            index["helper_capabilities"] = []
            atomic_json(root / "ARCHIVE.json", index)
            self.reseal(root)
            with self.assertRaisesRegex(recovery.RecoveryError, "declare 7z"):
                verify()

    def test_headers_checked_before_decoding(self):
        with mock.patch.object(recovery, "MAX_SEVEN_HEADER", 10):
            with self.assertRaisesRegex(recovery.RecoveryError, "extent"):
                read(COPY)
        for i in range(len(COPY)):
            with self.assertRaises(recovery.RecoveryError):
                read(COPY[:i])
        with self.assertRaisesRegex(recovery.RecoveryError, "CRC"):
            read(COPY[:32] + b"y" + COPY[33:])
        with self.assertRaisesRegex(recovery.RecoveryError, "checksum"):
            read(COPY[:-1] + b"!")

    def test_unsupported_forms_and_names_are_refused_even_with_valid_crcs(self):
        header = LZMA2[37:]
        for old, new in (
            (b"\x21\x21\x01\0", b"\x21\x21\x01\x1d"),
            (b"\x21\x21", b"\x21\x23"),
            (b"\x08\x0a", b"\x08\x0d"),
            (b"\x0c\x01", b"\x0c\x02"),
            (b"s\0a\0f\0", b".\0.\0/\0"),
            (b"\x01\x04", b"\x17\x04"),
            (b"\x11\x13\0", b"\x11\x13\x01"),
        ):
            self.assertIn(old, header)
            with self.subTest(field=old), self.assertRaises(recovery.RecoveryError):
                read(reframe(LZMA2[32:37], header.replace(old, new, 1)))
        for length in (4, 6):
            block = (LZMA2[32:37] + b"X")[:length]
            with self.assertRaises(recovery.RecoveryError):
                read(reframe(block, header.replace(b"\x09\x05", bytes([9, length]), 1)))

    def test_duplicates_and_undeclared_directories_are_not_ordinary_files(self):
        for old, new in (
            (b"\x0f\x01\x80", b"\x0f\x01\x00"),
            ("more".encode("utf-16le"), "empty".encode("utf-16le")),
        ):
            header = MULTI[47:].replace(old, new, 1)
            if len(new) > len(old):
                header = header.replace(b"\x11\x29", b"\x11\x2b")
            with self.assertRaises(recovery.RecoveryError):
                read(reframe(MULTI[32:47], header))


class OrdinarySeven(Fixture):
    # 7zz 25.01 a -t7z -m0=lzma2 -ms=off -mmt=1 [ -mhc=off ] archive.7z tree
    def test_native_7zip_metadata_and_compressed_header_are_ordinary_input_only(self):
        for i, data in enumerate((PLAIN_TREE, ENCODED_TREE)):
            path = self.base / f"tree{i}.7z"
            path.write_bytes(data)
            args = dict(input=str(path))
            self.assertEqual(self.app.call("archive_open", args)["total"], 5)
            self.assertEqual(self.app.call("archive_verify", args)["bytes_hashed"], 12)
            out = self.base / f"files-{i}"
            args.update(format="7z", data_only=True, output=str(out))
            review = self.app.call("preflight_archive_restore", args)
            self.app.call("archive_restore", dict(args, approval=review["approval"]))
            self.assertTrue((out / "tree/empty").is_dir())
            self.assertEqual((out / "tree/blank").read_bytes(), b"")
            self.assertEqual((out / "tree/item.txt").read_bytes(), b"known")
            self.assertEqual((out / "tree/two").read_bytes(), b"bbbbbbb")
            with self.assertRaises(recovery.RecoveryError):
                recovery.SevenArchive(io.BytesIO(data), len(data), "7z-lzma2")

    def test_encoded_header_limits_and_conflicting_directory_evidence(self):
        header = ENCODED_TREE[186:]
        for old, new in (
            (b"\x5d\0\x10\0\0", b"\x5d\0\0\0\x20"),
            (b"\x0c\x80\xea", b"\x0c\x80\xe9"),
            (b"\x06\x14", b"\x06\x13"),
        ):
            self.assertIn(old, header)
            with self.assertRaises(recovery.RecoveryError):
                read(reframe(ENCODED_TREE[32:186], header.replace(old, new)))
        with mock.patch.object(recovery, "MAX_SEVEN_HEADER", 200), self.assertRaisesRegex(
            recovery.RecoveryError, "Oversized"
        ):
            read(ENCODED_TREE)
        with self.assertRaises(recovery.RecoveryError):
            read(ENCODED_TREE[:55] + b"X" + ENCODED_TREE[56:])
        for attrs in (b"\x20\x80\xed\x41", b"\x10\x84\xed\x41", b"\x10\x80\xed\xa1"):
            changed = PLAIN_TREE[52:].replace(b"\x10\x80\xed\x41", attrs, 1)
            with self.assertRaisesRegex(recovery.RecoveryError, "reparse|object type"):
                read(reframe(PLAIN_TREE[32:52], changed))

    def test_detect_verify_and_extract_one_member_without_decoding_neighbours(self):
        path = self.base / "unnamed"
        path.write_bytes(MULTI)
        args = dict(input=str(path))
        listing = self.app.call("archive_open", args)
        self.assertEqual(listing["container"], "7z")
        self.assertEqual(listing["total"], 3)
        self.assertEqual(self.app.call("archive_verify", args)["bytes_hashed"], 7)
        # Corrupt a different independently packed member. The full verification
        # must fail. The selected file still has unambiguous bounds and CRC.
        path.write_bytes(MULTI[:35] + b"X" + MULTI[36:])
        self.assert_problem("ARCHIVE_READ", "archive_verify", args)
        out = self.base / "selected"
        args.update(format="7z", data_only=True, members=["safe.txt"], output=str(out))
        review = self.app.call("preflight_archive_restore", args)
        self.assertFalse(out.exists())
        self.app.call("archive_restore", dict(args, approval=review["approval"]))
        self.assertEqual([p.name for p in out.iterdir()], ["safe.txt"])
        self.assertEqual((out / "safe.txt").read_bytes(), b"x")
