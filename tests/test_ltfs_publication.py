"""Publication protocol regressions on disposable disk directories.

These tests inject interruptions and namespace changes. Native LTFS file-backend
qualification is separate; neither test category qualifies physical tape media.
"""

import errno
import hashlib
import json
import os
import sys
import unittest
from unittest import mock

from test_core import Fixture
from archivist import ltfs_publication as publication
from archivist.progress import Progress
from archivist.util import CHUNK, Problem, canonical


APPROVAL = "a" * 64
DESTINATION = "destination-fixture"


class CancelAfterChunk(Progress):
    def advance(self, amount, path=""):
        super().advance(amount, path)
        if self.name == "Append missing copy bytes":
            self.cancelled.set()


@unittest.skipUnless(
    sys.platform.startswith("linux"), "Mounted LTFS adapter currently requires Linux"
)
class PublicationTests(Fixture):
    def setUp(self):
        super().setUp()
        self.output = self.base / "copy"
        self.context = publication.reserve(self.output, APPROVAL, DESTINATION)

    def payload(self, data=b"preserve these bytes"):
        source = self.file("artifact.tar", data)
        expected = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        return source, self.output / "packages" / "one" / "artifact.tar", expected

    def incomplete(self):
        source, target, expected = self.payload(b"01234567" * (CHUNK // 4) + b"tail")
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, CancelAfterChunk(), self.context)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(target.stat().st_size, CHUNK)
        return source, target, expected

    def commit_bytes(self):
        hashes = {}
        for name in ("ARCHIVE.json", "SHA256SUMS", "REPLICA.json"):
            data = (name + " fixture\n").encode()
            publication.write_control(self.output / name, data, Progress(), self.context)
            hashes[name] = hashlib.sha256(data).hexdigest()
        return (
            canonical(
                {
                    "format": "AP20Commit/1",
                    "state": "COMMITTED",
                    "approval": APPROVAL,
                    "catalogue_sha256": hashes["ARCHIVE.json"],
                    "seal_sha256": hashes["SHA256SUMS"],
                    "copy_sha256": self.context.marker_sha256,
                    "replica_sha256": hashes["REPLICA.json"],
                }
            )
            + b"\n"
        )

    def test_reservation_reuses_exact_owned_transaction(self):
        second = publication.reserve(self.output, APPROVAL, DESTINATION)
        self.assertEqual(second, self.context)
        self.assertEqual(second.owner["state"], "INCOMPLETE")
        with self.assertRaises(Problem) as caught:
            publication.load(self.output, "b" * 64, DESTINATION)
        self.assertEqual(caught.exception.code, "COPY_OWNER")

    def test_foreign_directory_is_never_adopted(self):
        foreign = self.base / "foreign"
        foreign.mkdir()
        (foreign / "important").write_bytes(b"keep")
        with self.assertRaises(Problem) as caught:
            publication.reserve(foreign, APPROVAL, DESTINATION)
        self.assertEqual(caught.exception.code, "COPY_OWNER")
        self.assertEqual(sorted(p.name for p in foreign.iterdir()), ["important"])

    def test_unsupported_platform_fails_before_reservation(self):
        target = self.base / "unsupported"
        with mock.patch.object(
            publication,
            "capabilities",
            return_value={"available": False, "reason": "fixture unsupported"},
        ):
            with self.assertRaises(Problem) as caught:
                publication.reserve(target, APPROVAL, DESTINATION)
        self.assertEqual(caught.exception.code, "COPY_PLATFORM")
        self.assertFalse(target.exists())

    def test_completed_copy_reuses_same_inode_and_bytes(self):
        source, target, expected = self.payload()
        self.assertEqual(
            publication.checked_prefix(source, target, expected, Progress(), self.context), 0
        )
        first = publication.copy_object(source, target, expected, Progress(), self.context)
        before = target.stat()
        second = publication.copy_object(source, target, expected, Progress(), self.context)
        after = target.stat()
        self.assertEqual(first["written_bytes"], expected["size"])
        self.assertEqual(second["written_bytes"], 0)
        self.assertTrue(second["reused"])
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertEqual(
            publication.checked_prefix(source, target, expected, Progress(), self.context),
            expected["size"],
        )
        metadata = publication.metadata_bytes(self.context)
        actual = (self.output / "COPY.json").stat().st_size + sum(
            p.stat().st_size for p in (self.output / publication.LEDGER).iterdir()
        )
        self.assertEqual(metadata, actual)
        self.assertLessEqual(metadata, publication.metadata_budget(1))

    def test_cancelled_copy_resumes_only_missing_suffix(self):
        source, target, expected = self.incomplete()
        inode = target.stat().st_ino
        self.assertEqual(
            publication.checked_prefix(source, target, expected, Progress(), self.context), CHUNK
        )
        resumed = publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(resumed["prefix_bytes"], CHUNK)
        self.assertEqual(resumed["written_bytes"], expected["size"] - CHUNK)
        self.assertEqual(target.stat().st_ino, inode)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_mismatched_partial_never_receives_an_append(self):
        source, target, expected = self.incomplete()
        with target.open("r+b") as stream:
            stream.write(b"X")
        before = target.read_bytes()
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(target.read_bytes(), before)

    def test_overlong_partial_is_not_truncated(self):
        source, target, expected = self.incomplete()
        with target.open("ab") as stream:
            stream.write(b"x" * expected["size"])
        before = target.read_bytes()
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(target.read_bytes(), before)

    def test_identical_unclaimed_file_is_not_adopted(self):
        source, target, expected = self.payload()
        target.parent.mkdir(parents=True)
        target.write_bytes(source.read_bytes())
        before = target.stat()
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CLAIM")
        self.assertEqual(before.st_mtime_ns, target.stat().st_mtime_ns)
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_claim_cannot_authorize_a_replacement_inode(self):
        source, target, expected = self.incomplete()
        replacement = target.with_suffix(".foreign")
        replacement.write_bytes(target.read_bytes())
        os.replace(replacement, target)
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CLAIM")
        self.assertEqual(target.stat().st_size, CHUNK)

    def test_claimed_missing_file_is_not_silently_recreated(self):
        source, target, expected = self.incomplete()
        target.unlink()
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CLAIM")
        self.assertFalse(target.exists())

    def test_hard_link_to_owned_partial_blocks_further_writes(self):
        source, target, expected = self.incomplete()
        outside = self.base / "outside-hardlink"
        os.link(target, outside)
        before = outside.read_bytes()
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_OBJECT_TYPE")
        self.assertEqual(outside.read_bytes(), before)

    def test_symlink_parent_cannot_redirect_writes(self):
        source, target, expected = self.payload()
        outside = self.base / "outside"
        outside.mkdir()
        (self.output / "packages").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(Problem):
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(list(outside.iterdir()), [])

    def test_tampered_marker_blocks_copy(self):
        source, target, expected = self.payload()
        marker = self.output / "COPY.json"
        content = json.loads(marker.read_bytes())
        content["destination_id"] = "other"
        marker.write_bytes(canonical(content))
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_OWNER")
        self.assertFalse(target.exists())

    def test_marker_changed_during_write_is_detected(self):
        source, target, expected = self.payload()
        progress = Progress()
        original_advance = progress.advance

        def tamper(amount, path=""):
            original_advance(amount, path)
            if progress.name == "Append missing copy bytes":
                with (self.output / "COPY.json").open("ab") as stream:
                    stream.write(b" ")

        progress.advance = tamper
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, progress, self.context)
        self.assertEqual(caught.exception.code, "COPY_OWNER")
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_source_change_cannot_be_reported_as_successful_copy(self):
        source, target, expected = self.payload()
        before = source.stat()
        progress = Progress()
        original_advance = progress.advance
        changed = []

        def tamper(amount, path=""):
            original_advance(amount, path)
            if progress.name == "Append missing copy bytes":
                source.write_bytes(b"x" * expected["size"])
                # The sole short chunk is already hashed. This test exercises
                # the stat-change guard; fast same-size writes may otherwise
                # retain both timestamps within one filesystem clock tick.
                os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
                self.assertNotEqual(source.stat().st_mtime_ns, before.st_mtime_ns)
                changed.append(True)

        progress.advance = tamper
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, progress, self.context)
        self.assertEqual(caught.exception.code, "ARTIFACT_CHANGED")
        self.assertTrue(changed)
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_unread_source_change_is_refused_by_the_approved_content_digest(self):
        source, target, expected = self.payload(b"A" * (3 * CHUNK))
        before = source.stat()
        progress = Progress()
        original_advance = progress.advance
        changed = []

        def tamper(amount, path=""):
            original_advance(amount, path)
            if progress.name == "Append missing copy bytes" and not changed:
                # Change an unread suffix beyond the stream's read-ahead and
                # restore mtime. The copied-content digest must reject this
                # before relying on the source's post-read stat comparison.
                with source.open("r+b") as stream:
                    stream.seek(2 * CHUNK)
                    stream.write(b"X")
                os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
                changed.append(True)

        progress.advance = tamper
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, progress, self.context)
        self.assertEqual(caught.exception.code, "COPY_HASH")
        self.assertTrue(changed)
        self.assertNotEqual(hashlib.sha256(target.read_bytes()).hexdigest(), expected["sha256"])
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_parent_replacement_during_copy_is_detected_without_touching_replacement(self):
        source, target, expected = self.payload()
        progress = Progress()
        original_advance = progress.advance

        def replace_parent(amount, path=""):
            original_advance(amount, path)
            if progress.name == "Append missing copy bytes":
                target.parent.rename(self.base / "moved-owned-parent")
                target.parent.mkdir()
                target.write_bytes(b"foreign replacement must survive")

        progress.advance = replace_parent
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, progress, self.context)
        self.assertEqual(caught.exception.code, "COPY_CHANGED")
        self.assertEqual(target.read_bytes(), b"foreign replacement must survive")
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_ledger_replacement_during_copy_cannot_be_reported_as_success(self):
        source, target, expected = self.payload()
        progress = Progress()
        original_advance = progress.advance

        def replace_ledger(amount, path=""):
            original_advance(amount, path)
            if progress.name == "Append missing copy bytes":
                ledger = self.output / publication.LEDGER
                ledger.rename(self.base / "moved-owned-ledger")
                ledger.mkdir()

        progress.advance = replace_ledger
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, progress, self.context)
        self.assertEqual(caught.exception.code, "COPY_CHANGED")
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_data_fsync_failure_retains_reusable_owned_bytes(self):
        source, target, expected = self.payload()
        native_fsync = os.fsync

        def fail_payload(descriptor):
            if (
                target.exists()
                and os.fstat(descriptor).st_ino == target.stat().st_ino
                and target.stat().st_size
            ):
                raise OSError(errno.EIO, "fixture synchronization failure")
            return native_fsync(descriptor)

        with mock.patch.object(publication.os, "fsync", side_effect=fail_payload):
            with self.assertRaises(Problem) as caught:
                publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_IO")
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertFalse((self.output / "COMMIT.json").exists())
        reused = publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(reused["written_bytes"], 0)

    def test_interruption_before_claim_never_adopts_empty_file(self):
        source, target, expected = self.payload()
        with mock.patch.object(
            publication, "_exclusive_bytes", side_effect=OSError(errno.EIO, "claim unavailable")
        ):
            with self.assertRaises(Problem) as caught:
                publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_IO")
        self.assertEqual(target.stat().st_size, 0)
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CLAIM")
        self.assertEqual(target.stat().st_size, 0)

    def test_control_content_cannot_change_on_retry(self):
        control = self.output / "README.txt"
        publication.write_control(control, b"original", Progress(), self.context)
        with self.assertRaises(Problem) as caught:
            publication.write_control(control, b"modified", Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_CLAIM")
        self.assertEqual(control.read_bytes(), b"original")

    def test_commit_binds_controls_and_blocks_later_mutation(self):
        data = self.commit_bytes()
        target = self.output / "COMMIT.json"
        publication.write_control(target, data, Progress(), self.context)
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(
            json.loads((self.output / "COPY.json").read_bytes())["state"], "INCOMPLETE"
        )
        second = publication.write_control(target, data, Progress(), self.context)
        self.assertTrue(second["reused"])
        with self.assertRaises(Problem) as caught:
            publication.write_control(self.output / "extra", b"data", Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_COMMITTED")
        self.assertFalse((self.output / "extra").exists())

    def test_incomplete_commit_can_resume_but_blocks_other_writes(self):
        data = self.commit_bytes()
        target = self.output / "COMMIT.json"
        with mock.patch.object(publication, "CHUNK", 32):
            with self.assertRaises(Problem) as caught:
                publication.write_control(target, data, CancelAfterChunk(), self.context)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(target.stat().st_size, 32)
        with self.assertRaises(Problem) as caught:
            publication.write_control(self.output / "extra", b"data", Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_COMMITTED")
        resumed = publication.write_control(target, data, Progress(), self.context)
        self.assertEqual(resumed["prefix_bytes"], 32)
        self.assertEqual(target.read_bytes(), data)

    def test_bad_commit_does_not_create_a_commit_object(self):
        record = json.loads(self.commit_bytes())
        record["seal_sha256"] = "b" * 64
        with self.assertRaises(Problem) as caught:
            publication.write_control(
                self.output / "COMMIT.json", canonical(record), Progress(), self.context
            )
        self.assertEqual(caught.exception.code, "COPY_COMMIT")
        self.assertFalse((self.output / "COMMIT.json").exists())

    def test_maximum_file_limit_precedes_payload_creation(self):
        limited = publication.load(self.output, APPROVAL, DESTINATION, max_file=4096)
        source, target, expected = self.payload(b"x" * 4097)
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), limited)
        self.assertEqual(caught.exception.code, "DEST_FILE_LIMIT")
        self.assertFalse(target.exists())

    def test_reserved_and_traversing_paths_are_rejected(self):
        for target in (
            self.output / "COPY.json",
            self.output / publication.LEDGER / "fake",
            self.output / ".." / "escape",
        ):
            with self.subTest(target=str(target)), self.assertRaises(Problem):
                publication.write_control(target, b"bad", Progress(), self.context)

    def test_payload_digest_mismatch_retains_partial_without_success(self):
        source, target, expected = self.payload()
        expected["sha256"] = "0" * 64
        with self.assertRaises(Problem) as caught:
            publication.copy_object(source, target, expected, Progress(), self.context)
        self.assertEqual(caught.exception.code, "COPY_HASH")
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertFalse((self.output / "COMMIT.json").exists())
