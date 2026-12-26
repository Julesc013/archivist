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


def records(portable=False):
    objects = {
        "ARCHIVE.json": b"{}",
        "README.txt": b"Recovery instructions",
        "RESTORE.py": b"# inert fixture",
        "SHA256SUMS": b"fixture",
    }
    if portable:
        objects["package/recovery.vol0+100.par2"] = b"parity fixture"
    group = {
        "format": "ArchivistTransportGroup/1",
        "required_features": [reader.PATH_FEATURE] if portable else [],
        "objects": [
            {"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            for name, data in sorted(objects.items())
        ],
    }
    group["group_id"] = hashlib.sha256(reader.canonical(group)).hexdigest()
    bootstrap = {
        "format": "ArchivistTransportVolume/1",
        "required_features": group["required_features"],
        "set_id": "a" * 32,
        "volume_id": "b" * 32,
        "sequence": 1,
        "record_bytes": reader.CHUNK,
        "groups": [group["group_id"]],
    }
    return objects, group, bootstrap


def image(root, portable=False, bootstrap_features=None, terminal_features=None, groups=None):
    root.mkdir()
    tape = root / "tape"
    tape.mkdir()
    objects, group, bootstrap = records(portable)
    if groups is not None:
        bootstrap["groups"] = groups
    if bootstrap_features is not None:
        bootstrap["required_features"] = bootstrap_features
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
        "required_features": bootstrap["required_features"]
        if terminal_features is None
        else terminal_features,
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
    def test_pax_portable_paths_and_size_keep_exact_regular_file_contents(self):
        names = [
            "archive/Small App/receipt.json",
            "archive/日本語/receipt.json",
            "archive/" + "a" * 120 + "/artifact.tar",
            "archive/package/recovery.vol000+100.par2",
        ]
        for name in names:
            for explicit_size in (False, True):
                target = io.BytesIO()
                with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as archive:
                    info = tarfile.TarInfo(name)
                    info.size = 3
                    if explicit_size:
                        info.pax_headers["size"] = "3"
                    archive.addfile(info, io.BytesIO(b"abc"))
                data = target.getvalue()
                found = []
                reader.read_tar(
                    io.BytesIO(data),
                    len(data),
                    lambda path, size, stream: found.append((path, stream.exact(size))),
                )
                self.assertEqual(found, [(name, b"abc")])

    def test_pax_paths_do_not_bypass_traversal_devices_or_portable_bounds(self):
        for name in (
            "../日本語",
            "/日本語",
            "C:/日本語",
            "a\\日本語",
            "a/../日本語",
            "COM².txt",
            "folder/LPT³",
            "CONIN$",
            "nul .txt",
            "trailing ",
            "trailing.",
            "a/stream:ads",
            "control\nname",
            "a" * 256,
            "a/" * (reader.MAX_PATH_BYTES // 2) + "end",
        ):
            data = tar_bytes([(name, b"x")])
            with self.subTest(name=name[:50]), self.assertRaises(reader.TransportError):
                reader.read_tar(
                    io.BytesIO(data), len(data), lambda path, size, stream: stream.exact(size)
                )
        for fields in ({"path": "safe", "linkpath": "../outside"}, {"GNU.sparse.map": "0,3"}):
            target = io.BytesIO()
            with tarfile.open(fileobj=target, mode="w", format=tarfile.PAX_FORMAT) as archive:
                info = tarfile.TarInfo("safe")
                info.size, info.pax_headers = 3, fields
                archive.addfile(info, io.BytesIO(b"abc"))
            data = target.getvalue()
            with self.assertRaisesRegex(reader.TransportError, "Unsupported PAX extension"):
                reader.read_tar(
                    io.BytesIO(data), len(data), lambda path, size, stream: stream.exact(size)
                )

    def test_duplicate_pax_paths_and_invalid_utf8_are_rejected(self):
        def record(value):
            length = len(value) + 3
            while True:
                data = str(length).encode() + b" " + value + b"\n"
                if len(data) == length:
                    return data
                length = len(data)

        for payload in (record(b"path=safe") * 2, record(b"path=\xff")):
            info = tarfile.TarInfo("PaxHeader")
            info.type, info.size = tarfile.XHDTYPE, len(payload)
            data = (
                info.tobuf()
                + payload
                + b"\0" * ((-len(payload)) % 512)
                + tar_bytes([("safe", b"x")])
            )
            with self.assertRaises(reader.TransportError):
                reader.read_tar(
                    io.BytesIO(data), len(data), lambda path, size, stream: stream.exact(size)
                )

    def test_portable_object_paths_require_the_declared_reader_feature(self):
        _, group, _ = records()
        group["objects"].append(
            {"path": "package/recovery.vol0+100.par2", "bytes": 0, "sha256": "0" * 64}
        )
        group["objects"].sort(key=lambda item: item["path"])
        group["group_id"] = hashlib.sha256(
            reader.canonical({key: value for key, value in group.items() if key != "group_id"})
        ).hexdigest()
        with self.assertRaisesRegex(reader.TransportError, "declared reader feature"):
            reader.group_document(group)
        group["required_features"] = [reader.PATH_FEATURE]
        group["group_id"] = hashlib.sha256(
            reader.canonical({key: value for key, value in group.items() if key != "group_id"})
        ).hexdigest()
        reader.group_document(group)

    def test_volume_group_and_terminal_reader_features_must_agree(self):
        for label, options, message in (
            ("group", {"bootstrap_features": []}, "absent from the volume bootstrap"),
            ("terminal", {"terminal_features": []}, "differ from the volume bootstrap"),
        ):
            with self.subTest(record=label):
                path = self.base / (label + "-features")
                image(path, portable=True, **options)
                report = reader.inspect_volume(path)
                self.assertEqual(report["state"], "INCOMPLETE")
                self.assertIn(message, report["issues"][0]["message"])
        path = self.base / "consistent-features"
        image(path, portable=True)
        self.assertEqual(reader.inspect_volume(path)["state"], "READBACK_VERIFIED")

    def test_no_output_for_wrong_first_group_or_unsupported_bootstrap(self):
        for label, options, message in (
            ("wrong", {"groups": ["a" * 64]}, "Wrong group"),
            ("undeclared", {"bootstrap_features": []}, "absent from the volume bootstrap"),
            ("future", {"bootstrap_features": ["future-protection-v1"]}, "features"),
        ):
            with self.subTest(label=label):
                path = self.base / label
                output = self.base / (label + "-restored")
                image(path, portable=True, **options)
                approval = reader.write_review(path, output)["approval"]
                if label == "future":
                    with self.assertRaisesRegex(reader.TransportError, message):
                        reader.inspect_volume(path, output=output, write_approval=approval)
                else:
                    result = reader.inspect_volume(path, output=output, write_approval=approval)
                    self.assertEqual(result["state"], "INCOMPLETE")
                    self.assertIn(message, result["issues"][0]["message"])
                    self.assertEqual(result["groups"], [])
                    self.assertEqual(len(result["missing_group_ids"]), 1)
                self.assertFalse(output.exists(), list(output.glob("*")))

    def test_unexpected_second_group_retains_only_the_verified_prefix(self):
        path = self.base / "two"
        other = self.base / "other"
        output = self.base / "restored"
        _, first, _ = records()
        expected = ["a" * 64, "c" * 64]
        image(path, groups=[first["group_id"], *expected], bootstrap_features=[reader.PATH_FEATURE])
        _, different = image(other, portable=True)
        src, dst = other / "tape", path / "tape"
        marker = json.loads((src / "000001.mark.json").read_bytes())
        marker["position"] = 2
        (dst / "000002.mark.json").write_bytes(reader.canonical(marker))
        shutil.copyfile(src / "000001.tar", dst / "000002.tar")
        approval = reader.write_review(path, output)["approval"]
        report = reader.inspect_volume(path, output=output, write_approval=approval)
        self.assertEqual(report["state"], "INCOMPLETE")
        self.assertEqual(report["missing_group_ids"], expected)
        self.assertIn("Wrong group", report["issues"][0]["message"])
        self.assertEqual([g["group_id"] for g in report["groups"]], [first["group_id"]])
        self.assertFalse((output / different["group_id"]).exists())
        self.assertEqual(list(output.iterdir()), [output / first["group_id"]])
        self.assertEqual((output / first["group_id"] / "ARCHIVE.json").read_bytes(), b"{}")

    def test_independent_reader_extracts_without_installed_package(self):
        path = self.base / "image"
        objects, group = image(path)
        script = self.base / "READ_TAPE.py"
        shutil.copyfile(reader.__file__, script)
        target = self.base / "recovered"
        shutil.rmtree(self.workspace)
        shutil.rmtree(self.source)
        process = subprocess.run(
            [sys.executable, "-I", str(script), str(path), "--output", str(target), "--yes"],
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

    def test_sparse_and_unpaired_positions_cannot_hide_an_uncertain_tail(self):
        path = self.base / "image"
        _, group = image(path)
        tape = path / "tape"
        for tail, reason in (
            ("999999.tar", "Noncontiguous"),
            ("000003.tar", "Missing"),
            ("000003.mark.json", "Invalid transport JSON"),
        ):
            with self.subTest(tail=tail):
                extra = tape / tail
                extra.touch()
                try:
                    report = reader.inspect_volume(path)
                    self.assertEqual(report["state"], "INCOMPLETE")
                    self.assertEqual(
                        [item["group_id"] for item in report["groups"]], [group["group_id"]]
                    )
                    self.assertEqual(report["missing_group_ids"], [])
                    self.assertIn(reason, report["issues"][0]["message"])
                finally:
                    extra.unlink()
        self.assertEqual(reader.inspect_volume(path)["state"], "READBACK_VERIFIED")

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
        review = reader.write_review(path, output)
        output.mkdir()
        sentinel = output / "existing"
        sentinel.write_bytes(b"keep")
        with self.assertRaisesRegex(reader.TransportError, "new directory"):
            reader.inspect_volume(path, output=output, write_approval=review["approval"])
        self.assertEqual(sentinel.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
