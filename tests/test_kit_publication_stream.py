"""Control transfers must stay bounded and leave the public generation intact."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from archivist import kit_publication as publication
from archivist.util import Problem, hash_file


class PublicationTransfers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "SHA256SUMS"
        self.target = self.root / "public"
        self.source.write_bytes(b"a" * (1024 * 1024 + 3))
        self.target.write_bytes(b"original")

    def test_replacement_keeps_snapshot_and_uses_bounded_blocks(self):
        expected = hash_file(self.source)
        with patch.object(
            Path, "read_bytes", side_effect=AssertionError("whole-file read")
        ), patch.object(publication.resources, "transfer_bytes", return_value=8192) as allowance:
            publication.replace_file(self.source, self.target, expected)
            self.assertGreater(allowance.call_count, 128)
            self.assertEqual(publication._file_state(self.root, self.target.name), expected)
        self.assertEqual(hash_file(self.source), expected)
        self.assertEqual(hash_file(self.target), expected)

    def test_changed_snapshot_or_full_disk_removes_only_our_draft(self):
        sibling = self.root / "public.kit-unknown"
        sibling.write_bytes(b"unrelated")
        with self.assertRaises(Problem) as changed:
            publication.replace_file(self.source, self.target, "0" * 64)
        self.assertEqual(changed.exception.code, "KIT_TRANSACTION_CONFLICT")
        with patch.object(os, "fsync", side_effect=OSError("disk full")), self.assertRaisesRegex(
            OSError, "disk full"
        ):
            publication.replace_file(self.source, self.target, hash_file(self.source))
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertEqual(sibling.read_bytes(), b"unrelated")
        self.assertCountEqual(self.root.iterdir(), [self.source, self.target, sibling])

    def test_failed_rename_removes_only_this_attempts_verified_draft(self):
        sibling = self.root / "public.kit-unknown"
        sibling.write_bytes(b"keep")
        with patch.object(os, "replace", side_effect=OSError("rename failed")):
            with self.assertRaisesRegex(OSError, "rename failed"):
                publication.replace_file(self.source, self.target, hash_file(self.source))
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertEqual(sibling.read_bytes(), b"keep")
        self.assertCountEqual(self.root.iterdir(), [self.source, self.target, sibling])

    def test_rename_failure_does_not_unlink_a_substituted_file(self):
        other = self.root / "other"
        other.write_bytes(b"foreign")
        observed = []

        def fail(draft, destination):
            observed.append(draft)
            draft.rename(self.root / "moved")
            other.rename(draft)
            raise OSError("lost ownership")

        with patch.object(os, "replace", fail), self.assertRaisesRegex(OSError, "lost ownership"):
            publication.replace_file(self.source, self.target, hash_file(self.source))
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertEqual(observed[0].read_bytes(), b"foreign")
        self.assertEqual(hash_file(self.root / "moved"), hash_file(self.source))

    def test_streamed_seal_bytes_preserve_caller_order_and_stop_at_budget(self):
        target = self.root / "checksums"
        entries = [("β.json", "1" * 64), ("a.json", "2" * 64)]
        publication.write_seals(target, iter(entries))
        self.assertEqual(
            target.read_bytes(), ("1" * 64 + "  β.json\n" + "2" * 64 + "  a.json\n").encode()
        )
        with self.assertRaises(FileExistsError):
            publication.write_seals(target, entries)
        with patch.object(publication.recovery, "MAX_JSON", 20), self.assertRaisesRegex(
            publication.recovery.RecoveryError, "Oversized"
        ):
            publication.write_seals(target, entries, replace=True)
        self.assertEqual(len(target.read_bytes().splitlines()), 2)
        self.assertEqual(list(self.root.glob("checksums.kit-*")), [])
