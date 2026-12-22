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
