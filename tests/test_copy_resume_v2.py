"""Byte reservations for interrupted replicas at an exact configured capacity."""

import json
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from archivist import capacity, recovery
from archivist.util import Problem


class CopyResumeV2Tests(Fixture):
    def interrupted_copy(self, *, before_publication=False):
        self.file("Project/file.bin", b"x" * 4096)
        plan = self.plan()
        built = self.build(plan)
        allocation = self.app.call(
            "allocate", {"plan_id": plan["id"], "media": [{"id": "one", "capacity": 100_000_000}]}
        )
        needed = allocation["media"][0]["used"]
        media = self.base / "medium"
        media.mkdir()
        destination = approved_call(
            self.app,
            "destination",
            {"path": str(media), "kind": "disk", "label": "Exact budget", "capacity": needed},
        )
        arguments = {"bundle": built["path"], "destination": destination["id"]}
        review = self.app.call("preflight_copy", arguments)
        self.assertEqual(review["estimated_additional_bytes"], needed)
        final = Path(review["target"])
        partial = final.with_name("." + final.name + ".partial")
        if before_publication:
            publish = recovery.publish_new

            def interrupt(source, target):
                if Path(target) == final:
                    raise OSError("Injected publication interruption")
                return publish(source, target)

            boundary = mock.patch.object(recovery, "publish_new", side_effect=interrupt)
        else:
            boundary = mock.patch.object(
                recovery, "run", side_effect=OSError("Injected readback interruption")
            )
        with boundary, self.assertRaisesRegex(OSError, "Injected"):
            self.app.call("copy", {**arguments, "approval": review["approval"]})
        self.assertFalse(final.exists())
        self.assertTrue(partial.is_dir())
        self.assertEqual(self.app.call("replicas"), [])
        return arguments, review, partial, final

    def test_exact_capacity_retry_credits_validated_objects_and_kit(self):
        arguments, initial, partial, final = self.interrupted_copy()
        self.assertEqual(json.loads((partial / "COPY.json").read_text())["state"], "INCOMPLETE")
        review = self.app.call("preflight_copy", arguments)
        breakdown = review["capacity_breakdown"]
        self.assertEqual(breakdown["package_bytes"], 0)
        self.assertGreater(breakdown["completed_package_bytes"], 0)
        self.assertGreater(breakdown["validated_metadata_credit_bytes"], 0)
        self.assertEqual(review["estimated_additional_bytes"], review["configured_remaining_bytes"])
        self.assertEqual(initial["approval"], review["approval"])
        result = self.app.call("copy", {**arguments, "approval": review["approval"]})
        self.assertTrue(final.is_dir())
        self.assertFalse(partial.exists())
        self.assertEqual(result["state"], "COPY_READBACK")
        self.assertEqual(result["verification"]["state"], "CONTENTS_VERIFIED")
        self.assertEqual(len(self.app.call("replicas")), 1)

    def test_changed_completed_payload_gets_no_credit_or_overwrite(self):
        arguments, _, partial, final = self.interrupted_copy()
        root, _, refs = recovery.inspect(partial)
        receipt, artifact, _ = recovery.validate_receipt(root, refs[0], hash_payload=False)
        original = artifact.read_bytes()
        changed = bytes([original[0] ^ 1]) + original[1:]
        artifact.write_bytes(changed)
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", arguments)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(artifact.read_bytes(), changed)
        self.assertEqual(artifact.stat().st_size, receipt["artifact_bytes"])
        self.assertFalse(final.exists())
        self.assertEqual(self.app.call("replicas"), [])

    def test_changed_sealed_helper_cannot_receive_metadata_credit(self):
        arguments, _, partial, final = self.interrupted_copy()
        helper = partial / "RESTORE.py"
        changed = helper.read_bytes() + b"\n# changed after interrupted copy\n"
        helper.write_bytes(changed)
        with self.assertRaisesRegex(recovery.RecoveryError, "Recovery-kit checksum mismatch"):
            self.app.call("preflight_copy", arguments)
        self.assertEqual(helper.read_bytes(), changed)
        self.assertFalse(final.exists())

    def test_copy_shortfalls_are_independent_and_exact_beyond_64_bits(self):
        required = 500 * 10**18 + 17
        breakdown = dict(required_bytes=required)
        space = dict(observed_free_bytes=required - 1, pending_write_bytes=3)
        with self.assertRaises(Problem) as caught:
            capacity.require_copy_space(breakdown, space, -5, 128)
        error = caught.exception
        self.assertEqual(error.code, "DEST_SPACE")
        self.assertIn("short by 1 B.", str(error))
        self.assertIn("configured destination budget", str(error))
        self.assertEqual(error.detail["configured_shortfall_bytes"], required + 5)
        self.assertEqual(error.detail["observed_shortfall_bytes"], 1)
        self.assertEqual(error.detail["pending_write_bytes"], 3)
        self.assertEqual(error.detail["destination_reserve_bytes"], 128)
        space["observed_free_bytes"] = required
        capacity.require_copy_space(breakdown, space, required, 128)
        capacity.require_copy_space(breakdown, space, None, 128)

    def test_orphan_temporary_bytes_remain_charged(self):
        arguments, _, partial, final = self.interrupted_copy()
        orphan = partial / ".payload.tar.partial-unfinished"
        orphan.write_bytes(b"orphan bytes")
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", arguments)
        self.assertEqual(caught.exception.code, "DEST_CAPACITY")
        detail = caught.exception.detail
        self.assertEqual(detail["observed_shortfall_bytes"], 0)
        self.assertEqual(detail["configured_shortfall_bytes"], len(b"orphan bytes"))
        self.assertEqual(detail["available"] + len(b"orphan bytes"), detail["required"])
        self.assertGreater(detail["capacity_breakdown"]["completed_package_bytes"], 0)
        self.assertEqual(orphan.read_bytes(), b"orphan bytes")
        self.assertFalse(final.exists())

    def test_completed_partial_receipt_still_requires_new_readback(self):
        arguments, _, partial, final = self.interrupted_copy(before_publication=True)
        self.assertEqual(json.loads((partial / "COPY.json").read_text())["state"], "COMPLETE")
        self.assertTrue((partial / "REPLICA.json").is_file())
        review = self.app.call("preflight_copy", arguments)
        self.assertEqual(review["estimated_additional_bytes"], review["configured_remaining_bytes"])
        with mock.patch.object(recovery, "run", wraps=recovery.run) as checked:
            result = self.app.call("copy", {**arguments, "approval": review["approval"]})
        self.assertEqual(checked.call_count, 1)
        self.assertTrue(final.is_dir())
        self.assertEqual(result["verification"]["state"], "CONTENTS_VERIFIED")
        self.assertEqual(len(self.app.call("replicas")), 1)

    def test_partial_ownership_marker_must_match_current_approval(self):
        arguments, _, partial, final = self.interrupted_copy()
        marker = partial / "COPY.json"
        state = json.loads(marker.read_text())
        state["approval"] = "0" * 64
        marker.write_text(json.dumps(state) + "\n")
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", arguments)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertFalse(final.exists())

    def stop_stream(self, request="PAUSE"):
        from archivist.progress import Progress

        self.file("Music/track.bin", bytes(range(256)) * 10240)
        plan = self.plan()
        built = self.build(plan)
        allocation = self.app.call(
            "allocate", {"plan_id": plan["id"], "media": [{"id": "one", "capacity": 100_000_000}]}
        )
        media = self.base / "medium"
        media.mkdir()
        destination = approved_call(
            self.app,
            "destination",
            {
                "path": str(media),
                "kind": "disk",
                "label": "Full medium",
                "capacity": allocation["media"][0]["used"],
            },
        )
        args = {"bundle": built["path"], "destination": destination["id"]}
        initial = self.app.call("preflight_copy", args)
        progress = Progress()
        advance = progress.advance

        def stop(amount, path=""):
            advance(amount, path)
            if progress.name == "Copy archive object" and progress.done == 1024**2:
                (progress.paused if request == "PAUSE" else progress.cancelled).set()

        progress.advance = stop
        with self.assertRaises(Problem) as stopped:
            self.app.call("copy", dict(args, approval=initial["approval"]), progress=progress)
        self.assertEqual(stopped.exception.code, "PAUSED" if request == "PAUSE" else "CANCELLED")
        final = Path(initial["target"])
        self.assertFalse(final.exists())
        self.assertEqual(self.app.call("replicas"), [])
        (fragment,) = [p for p in media.rglob("*.partial-*") if p.is_file()]
        self.assertEqual(fragment.stat().st_size, 1024**2)
        return args, initial, fragment, final

    def test_reviewed_pause_reuses_only_checked_bytes_at_exact_capacity(self):
        args, initial, fragment, final = self.stop_stream()
        old = fragment.stat()
        review = self.app.call("preflight_copy", args)
        self.assertEqual(initial["approval"], review["approval"])
        self.assertEqual(review["estimated_additional_bytes"], review["configured_remaining_bytes"])
        self.assertEqual(review["capacity_breakdown"]["checked_prefix_bytes"], 1024**2)
        result = self.app.call("copy", dict(args, approval=review["approval"]))
        self.assertEqual(result["state"], "COPY_READBACK")
        self.assertEqual(result["verification"]["state"], "CONTENTS_VERIFIED")
        self.assertFalse(fragment.exists())
        self.assertEqual(list(final.parent.rglob("*.partial-*")), [])
        self.assertTrue(any(f.stat().st_ino == old.st_ino for f in final.rglob("payload.tar")))
        self.assertEqual(len(self.app.call("replicas")), 1)

    def test_cancelled_copy_rejects_changed_prefix_without_truncation(self):
        args, initial, fragment, final = self.stop_stream("CANCEL")
        original = fragment.read_bytes()
        changed = bytes([original[0] ^ 1]) + original[1:]
        fragment.write_bytes(changed)
        for action in ("preflight_copy", "copy"):
            with self.assertRaises(Problem) as caught:
                self.app.call(
                    action,
                    args
                    if action == "preflight_copy"
                    else dict(args, approval=initial["approval"]),
                )
            self.assertEqual(caught.exception.code, "COPY_CONFLICT")
            self.assertEqual(fragment.read_bytes(), changed)
        self.assertFalse(final.exists())

    def test_matching_bytes_on_a_replacement_are_not_owned(self):
        args, initial, fragment, final = self.stop_stream()
        moved = fragment.with_name("original-fragment")
        fragment.rename(moved)
        fragment.write_bytes(moved.read_bytes())
        with self.assertRaises(Problem) as caught:
            self.app.call("copy", dict(args, approval=initial["approval"]))
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(fragment.read_bytes(), moved.read_bytes())
        self.assertFalse(final.exists())

    def test_legacy_unclaimed_stream_never_enters_final_replica(self):
        args, _, partial, final = self.interrupted_copy()
        legacy = partial / ".payload.tar.partial-1234abcd"
        legacy.write_bytes(b"")
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", args)
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertTrue(legacy.is_file())
        self.assertFalse(final.exists())

    def test_repeated_pauses_extend_one_stream_and_require_readback(self):
        from archivist.progress import Progress

        args, initial, fragment, final = self.stop_stream()
        progress = Progress()
        advance = progress.advance

        def stop_again(amount, path=""):
            advance(amount, path)
            if progress.name == "Copy archive object" and progress.done == 1024**2:
                progress.paused.set()

        progress.advance = stop_again
        with self.assertRaises(Problem) as stopped:
            self.app.call("copy", dict(args, approval=initial["approval"]), progress=progress)
        self.assertEqual(stopped.exception.code, "PAUSED")
        self.assertEqual(fragment.stat().st_size, 2 * 1024**2)
        review = self.app.call("preflight_copy", args)
        self.assertEqual(review["capacity_breakdown"]["checked_prefix_bytes"], 2 * 1024**2)
        with mock.patch.object(recovery, "run", wraps=recovery.run) as checked:
            result = self.app.call("copy", dict(args, approval=initial["approval"]))
        self.assertEqual(checked.call_count, 1)
        self.assertEqual(result["state"], "COPY_READBACK")
        self.assertTrue(final.exists())
        self.assertFalse(fragment.exists())

    def test_cancel_during_prefix_review_does_not_write(self):
        from archivist.progress import Progress

        args, initial, fragment, final = self.stop_stream()
        progress = Progress()
        advance = progress.advance
        original = fragment.read_bytes()

        def stop(amount, path=""):
            advance(amount, path)
            if progress.name == "Check interrupted copy":
                progress.cancelled.set()

        progress.advance = stop
        with self.assertRaises(Problem) as stopped:
            self.app.call("copy", dict(args, approval=initial["approval"]), progress=progress)
        self.assertEqual(stopped.exception.code, "CANCELLED")
        self.assertEqual(fragment.read_bytes(), original)
        self.assertFalse(final.exists())

    def test_changed_stream_token_cannot_select_another_path(self):
        args, initial, fragment, final = self.stop_stream()
        marker = final.with_name("." + final.name + ".partial") / "COPY.json"
        state = json.loads(marker.read_text())
        state["stream"]["token"] = "../unexpected"
        marker.write_text(json.dumps(state))
        original = fragment.read_bytes()
        with self.assertRaises(Problem) as stopped:
            self.app.call("copy", dict(args, approval=initial["approval"]))
        self.assertEqual(stopped.exception.code, "COPY_CONFLICT")
        self.assertEqual(fragment.read_bytes(), original)
        self.assertFalse(final.exists())

    def test_single_chunk_pause_retains_complete_object_without_stream_checkpoint(self):
        from archivist.progress import Progress
        from archivist.disk_stream import DiskStream
        from archivist.util import hash_file

        source = self.base / "single"
        source.write_bytes(b"s" * 1024**2)
        work = self.base / "incoming"
        work.mkdir()
        marker = {"state": "INCOMPLETE"}
        target = work / "file"
        progress = Progress()
        advance = progress.advance

        def request(amount, path=""):
            advance(amount, path)
            progress.paused.set()

        progress.advance = request
        with mock.patch("archivist.disk_stream.atomic_json") as checkpoint, self.assertRaises(
            Problem
        ) as stopped:
            DiskStream(work).transfer(
                source,
                target,
                {"size": source.stat().st_size, "sha256": hash_file(source)},
                progress,
                marker,
            )
        self.assertEqual(stopped.exception.code, "PAUSED")
        self.assertEqual(target.read_bytes(), source.read_bytes())
        checkpoint.assert_not_called()
        self.assertNotIn("stream", marker)

    def test_claimed_file_hardlink_never_receives_an_append(self):
        import os

        args, initial, fragment, final = self.stop_stream()
        other = self.base / "also-visible"
        try:
            os.link(fragment, other)
        except (OSError, NotImplementedError):
            self.skipTest("Hard links unavailable on this fixture volume")
        before = other.read_bytes()
        with self.assertRaises(Problem) as caught:
            self.app.call("copy", dict(args, approval=initial["approval"]))
        self.assertEqual(caught.exception.code, "COPY_CONFLICT")
        self.assertEqual(other.read_bytes(), before)
        self.assertFalse(final.exists())
