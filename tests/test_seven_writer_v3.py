"""Non-solid streams are independently seekable and externally extractable."""

import hashlib
import io
import shutil
import subprocess
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from archivist import recovery, seven
from archivist.util import Problem


class WriterTests(unittest.TestCase):
    def test_unsigned_boundaries(self):
        for value in [0, 1, 2**64 - 1] + [2**n + d for n in range(1, 64) for d in (-1, 0, 1)]:
            parser = recovery._SevenHeader.__new__(recovery._SevenHeader)
            parser.pos = 0
            parser.data = seven.uint(value)
            self.assertEqual(parser.uint(), value)
            self.assertEqual(parser.pos, len(parser.data))

    def encode(self, level, files):
        raw = io.BytesIO()
        writer = seven.Writer(raw, "7z-lzma2" if level else "7z-copy", level)
        for key, data in files.items():
            writer.add(key, len(data), io.BytesIO(data))
        writer.finish()
        return raw.getvalue()

    def test_seek_in_reverse_order_and_interleaved_empty_files(self):
        for level in range(10):
            files = {
                "δ/😀.txt": b"text" * 48000,
                "zero": b"",
                "a": b"x",
                **{str(i): b"" for i in range(137)},
                "last": bytes(range(256)) * 7,
            }
            data = self.encode(level, files)
            archive = recovery.SevenArchive(io.BytesIO(data), len(data))
            self.assertEqual([e["name"] for e in archive.infolist()], list(files))
            for entry in reversed(archive.infolist()):
                with archive.open(entry) as stream:
                    self.assertEqual(
                        b"".join(iter(lambda: stream.read(1333), b"")), files[entry["name"]]
                    )

    def test_checked_entry_views_are_independent_and_respect_utf16_boundaries(self):
        files = {"aĀ刀/📷.raw": b"1", "zero-Ā": b"", "qĀĀé": b"two"}
        data = self.encode(0, files)
        with recovery.SevenArchive(io.BytesIO(data), len(data)) as archive:
            entries = archive.infolist()
            self.assertEqual([e["name"] for e in entries[::-1]], list(reversed(files)))
            first = entries[0]
            first["offset"] = -1
            first["metadata"]["attributes"] = 0
            self.assertEqual(entries[0]["metadata"], {})
            with archive.open(entries[0]) as stream:
                self.assertEqual(stream.read(10), b"1")
            with self.assertRaises(IndexError):
                entries[-len(entries) - 1]

    def test_repeated_last_name_is_rejected_before_returning_an_entry(self):
        raw = io.BytesIO()
        writer = seven.Writer(raw, "7z-copy", 0)
        for name in ("first", "second", "first"):
            writer.add(name, 1, io.BytesIO(b"x"))
        writer.finish()
        with self.assertRaisesRegex(recovery.RecoveryError, "Duplicate 7z member"):
            recovery.SevenArchive(raw, raw.tell())

    def test_short_input_and_header_overrun(self):
        with self.assertRaisesRegex(Problem, "shorter"):
            seven.Writer(io.BytesIO(), "7z-copy", 0).add("a", 2, io.BytesIO(b"x"))
        with mock.patch.object(recovery, "MAX_SEVEN_HEADER", 160), self.assertRaises(Problem):
            self.encode(1, {"a": b"file"})

    @unittest.skipUnless(shutil.which("7zz") or shutil.which("7z"), "External 7-Zip unavailable")
    def test_external_extractor_across_every_level(self):
        exe = shutil.which("7zz") or shutil.which("7z")
        files = {
            "a/data.bin": hashlib.shake_256(b"abc").digest(120000),
            "zero": b"",
            "notes.txt": b"line" * 4000,
        }
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for level in range(10):
                source = root / "archive.7z"
                source.write_bytes(self.encode(level, files))
                out = root / str(level)
                subprocess.run(
                    [exe, "x", "-bd", "-o" + str(out), str(source)],
                    check=True,
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(
                    {
                        p.relative_to(out).as_posix(): p.read_bytes()
                        for p in out.rglob("*")
                        if p.is_file()
                    },
                    files,
                )
