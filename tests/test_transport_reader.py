"""The transport reader stands alone and rejects ambiguous/corrupt framing."""

import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import unittest
from test_core import Fixture
from archivist import transport_reader as reader


def tar_bytes(files, extra=None):
    target = io.BytesIO()
    with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in files:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if extra is not None:
            archive.addfile(extra)
    return target.getvalue()


def records():
    objects = {
        "ARCHIVE.json": b"{}",
        "README.txt": b"Recovery instructions",
        "RESTORE.py": b"# inert fixture",
        "SHA256SUMS": b"fixture",
    }
    group = {
        "format": "ArchivistTransportGroup/1",
        "required_features": [],
        "objects": [
            {"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in sorted(objects.items())
        ],
    }
    group["group_id"] = hashlib.sha256(reader.canonical(group)).hexdigest()
    bootstrap = {
        "format": "ArchivistTransportVolume/1",
        "required_features": [],
        "set_id": "a" * 32,
        "volume_id": "b" * 32,
        "sequence": 1,
        "record_bytes": reader.CHUNK,
        "groups": [group["group_id"]],
    }
    return objects, group, bootstrap


def image(root):
    root.mkdir()
    tape = root / "tape"
    tape.mkdir()
    objects, group, bootstrap = records()
    (root / "DEVICE.json").write_bytes(
        reader.canonical({"format": "ArchivistTapeImage/1", "volume_id": "b" * 32})
    )
    files = [
        tar_bytes([("VOLUME.json", reader.canonical(bootstrap))]),
        tar_bytes(
            [("GROUP.json", reader.canonical(group))]
            + [("archive/" + name, data) for name, data in sorted(objects.items())]
        ),
    ]
    terminal = {
        "format": "ArchivistTransportTerminal/1",
        "required_features": [],
        "set_id": "a" * 32,
        "volume_id": "b" * 32,
        "sequence": 1,
        "bootstrap_sha256": hashlib.sha256(files[0]).hexdigest(),
        "state": "COMPLETE",
        "groups": [
            {
                "group_id": group["group_id"],
                "tape_file": 1,
                "bytes": len(files[1]),
                "sha256": hashlib.sha256(files[1]).hexdigest(),
            }
        ],
    }
    files.append(tar_bytes([("TERMINAL.json", reader.canonical(terminal))]))
    for pos, data in enumerate(files):
        (tape / ("%06d.tar" % pos)).write_bytes(data)
        mark = {
            "format": "ArchivistTapeFilemark/1",
            "position": pos,
            "volume_id": "b" * 32,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        (tape / ("%06d.mark.json" % pos)).write_bytes(reader.canonical(mark))
    return objects, group


class TransportReaderTests(Fixture):
    def test_independent_reader_extracts_without_installed_package(self):
        path = self.base / "image"
        objects, group = image(path)
        script = self.base / "READ_TAPE.py"
        shutil.copyfile(reader.__file__, script)
        target = self.base / "recovered"
        shutil.rmtree(self.workspace)
        shutil.rmtree(self.source)
        process = subprocess.run(
            [sys.executable, "-I", str(script), str(path), "--output", str(target)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        report = json.loads(process.stdout)
        self.assertEqual(report["state"], "READBACK_VERIFIED")
        self.assertFalse(report["physical_tape_qualified"])
        for name, expected in objects.items():
            self.assertEqual((target / group["group_id"] / name).read_bytes(), expected)
        self.assertFalse(self.workspace.exists())

    def test_positive_short_reads_are_assembled_before_parsing(self):
        class ShortRead(io.BytesIO):
            def read(self, count=-1):
                return super().read(min(count, 7))

        data = tar_bytes([("README.txt", b"abc" * 1000)])
        found = []
        result = reader.read_tar(
            ShortRead(data),
            len(data),
            lambda name, size, stream: found.append((name, stream.exact(size))),
        )
        self.assertEqual(found, [("README.txt", b"abc" * 1000)])
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())

    def test_incomplete_terminal_keeps_complete_groups_and_refuses_append(self):
        path = self.base / "image"
        _, group = image(path)
        (path / "tape/000002.mark.json").unlink()
        result = reader.inspect_volume(path)
        self.assertEqual(result["state"], "INCOMPLETE")
        self.assertEqual(result["groups"][0]["group_id"], group["group_id"])
        self.assertFalse(result["append_allowed"])
        self.assertTrue(result["issues"])

    def test_wrong_medium_is_rejected_even_if_a_label_were_reused(self):
        path = self.base / "image"
        image(path)
        with self.assertRaisesRegex(reader.TransportError, "Wrong loaded volume"):
            reader.inspect_volume(path, expected_volume="c" * 32)

    def test_corrupt_group_is_not_advertised_as_recoverable(self):
        path = self.base / "image"
        image(path)
        tape_file = path / "tape/000001.tar"
        data = tape_file.read_bytes().replace(b"Recovery instructions", b"Changed  instructions")
        tape_file.write_bytes(data)
        result = reader.inspect_volume(path)
        self.assertEqual(result["state"], "INCOMPLETE")
        self.assertEqual(result["groups"], [])
        self.assertIn("checksum", result["issues"][0]["message"])

    def test_traversal_links_and_trailing_archives_are_rejected(self):
        for name in ("../escape", "/absolute", "C:/drive", "CON", "a/../escape"):
            data = tar_bytes([(name, b"x")])
            with self.subTest(name=name), self.assertRaises(reader.TransportError):
                reader.read_tar(
                    io.BytesIO(data), len(data), lambda name, size, stream: stream.exact(size)
                )
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "outside"
        data = tar_bytes([], extra=link)
        with self.assertRaisesRegex(reader.TransportError, "links"):
            reader.read_tar(
                io.BytesIO(data), len(data), lambda name, size, stream: stream.exact(size)
            )
        data = tar_bytes([("first", b"1")]) + tar_bytes([("second", b"2")])
        with self.assertRaisesRegex(reader.TransportError, "after TAR"):
            reader.read_tar(
                io.BytesIO(data), len(data), lambda name, size, stream: stream.exact(size)
            )

    def test_unknown_features_and_duplicate_records_are_rejected(self):
        _, group, _ = records()
        group["required_features"] = ["future-encryption"]
        with self.assertRaisesRegex(reader.TransportError, "features"):
            reader.group_document(group)
        with self.assertRaisesRegex(reader.TransportError, "Duplicate"):
            reader.document(b'{"a":1,"a":2}')

    def test_existing_recovery_output_is_never_replaced(self):
        path = self.base / "image"
        image(path)
        output = self.base / "output"
        output.mkdir()
        sentinel = output / "existing"
        sentinel.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            reader.inspect_volume(path, output=output)
        self.assertEqual(sentinel.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
