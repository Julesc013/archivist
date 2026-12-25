"""Exercise the recovery reader against actual published controls."""

from pathlib import Path
from unittest.mock import patch

from test_core import Fixture
from archivist import recovery
from archivist.util import hash_file, json_read, atomic_json


class KitChecks(Fixture):
    def setUp(self):
        super().setUp()
        self.file("example")
        self.root = Path(self.build()["path"])
        self.seals = self.root / "SHA256SUMS"
        self.index = self.root / "ARCHIVE.json"

    def test_required_optional_duplicate_and_unexpected_names(self):
        lines = self.seals.read_bytes().splitlines(keepends=True)
        html = next(line for line in lines if line.endswith(b"ARCHIVE.html\n"))
        lines.remove(html)
        self.seals.write_bytes(b"".join(lines))
        with self.assertRaisesRegex(recovery.RecoveryError, "missing required"):
            recovery.validate_kit(self.root)
        index = json_read(self.index)
        del index["human_manifest"]
        atomic_json(self.index, index)
        lines = [
            (hash_file(self.index) + "  ARCHIVE.json\n").encode()
            if line.endswith(b"ARCHIVE.json\n")
            else line
            for line in lines
        ]
        for extra in (html, b""):
            self.seals.write_bytes(b"".join(lines) + extra)
            self.assertEqual(recovery.validate_kit(self.root)["index"], index)
        for extra in (lines[0], html.replace(b"ARCHIVE.html", b"different.txt")):
            self.seals.write_bytes(b"".join(lines) + extra)
            with self.assertRaisesRegex(recovery.RecoveryError, "Unexpected or duplicate"):
                recovery.validate_kit(self.root)

    def test_cancel_and_detect_appended_checksums(self):
        def stop(phase, done, total, path):
            if phase == "Check recovery checksums":
                self.assertEqual(done, total)
                self.assertEqual(Path(path), self.seals)
                raise InterruptedError("cancel")

        with self.assertRaisesRegex(InterruptedError, "cancel"):
            recovery.validate_kit(self.root, progress=stop)

        def append(phase, *_):
            if phase == "Check recovery checksums":
                with self.seals.open("ab") as stream:
                    stream.write(b"extra\n")

        with self.assertRaisesRegex(recovery.RecoveryError, "seal list changed"):
            recovery.validate_kit(self.root, progress=append)

    def test_package_selection_deduplicates_requests_and_reports_missing(self):
        refs = json_read(self.index)["packages"]
        ref = refs[0]
        ident = ref["package_id"]
        for selection in (None, [], [ident, ident]):
            self.assertEqual(
                recovery.inspect(self.root, selection)[2], [ref] if selection else refs
            )
        with self.assertRaisesRegex(recovery.RecoveryError, "Unknown requested packages.*unknown"):
            recovery.inspect(self.root, [ident, "unknown"])

    def test_kit_decodes_only_the_bytes_it_hashed(self):
        refs = json_read(self.index)["packages"]
        paths = {self.index, *(self.root / ref["receipt"] for ref in refs)}
        seen = []
        original = Path.open

        def track(path, *args, **kwargs):
            if path in paths:
                seen.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", track):
            recovery.validate_kit(self.root)
        self.assertCountEqual(seen, paths)
        ref = refs[0]
        receipt = self.root / ref["receipt"]
        receipt.write_bytes(b"invalid JSON")
        with self.assertRaisesRegex(recovery.RecoveryError, "Recovery-kit checksum mismatch"):
            recovery.validate_kit(self.root)
        with self.assertRaisesRegex(recovery.RecoveryError, "Package receipt checksum mismatch"):
            recovery.validate_receipt(self.root, ref)

    def test_changed_length_and_strict_json(self):
        original = Path.open

        def grow(path, *args, **kwargs):
            with original(path, "ab") as stream:
                stream.write(b" ")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", grow), self.assertRaisesRegex(
            recovery.RecoveryError, "JSON changed"
        ):
            recovery.read_json(self.index)
        for value, reason in ((b'{"a":1,"a":2}', "Duplicate JSON"), (b"[Infinity]", "Nonfinite")):
            self.index.write_bytes(value)
            with self.assertRaisesRegex(recovery.RecoveryError, reason):
                recovery.read_json(self.index)
