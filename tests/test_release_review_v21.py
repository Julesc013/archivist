"""Concrete release-review regressions for restore approval and cancellation."""

import errno
import json
import os
from pathlib import Path
import unittest

from test_core import Fixture
from approval_helpers import reviewed_restore
from archivist import recovery
from archivist.progress import Progress
from archivist.util import Problem


class RestoreReleaseReviewTests(Fixture):
    def archive(self):
        self.file("project/notes.txt", b"source content that must remain independently recoverable")
        return self.build()["path"]

    def test_cancelled_restore_review_stops_without_returning_approval(self):
        bundle = self.archive()
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as raised:
            self.app.call(
                "preflight_restore",
                {"bundle": bundle, "output": str(self.base / "restored")},
                progress,
            )
        self.assertEqual(raised.exception.code, "CANCELLED")
        self.assertFalse((self.base / "restored").exists())

    def test_restore_approval_rejects_replaced_output_parent(self):
        bundle = self.archive()
        parent = self.base / "restore-medium"
        parent.mkdir()
        args = {"bundle": bundle, "output": str(parent / "restored")}
        review = self.app.call("preflight_restore", args)
        # Moving the old directory aside models a mount/volume replacement
        # without relying on privileged mounts or destructive device actions.
        parent.rename(self.base / "old-restore-medium")
        parent.mkdir()
        with self.assertRaises(Problem) as raised:
            self.app.call("restore", {**args, "approval": review["approval"]})
        self.assertEqual(raised.exception.code, "APPROVAL")
        self.assertFalse(Path(args["output"]).exists())

    def test_restore_refuses_an_offline_recorded_source_path(self):
        bundle = self.archive()
        self.source.rename(self.base / "offline-source")
        args = {"bundle": bundle, "output": str(self.source)}
        with self.assertRaises(Problem) as raised:
            review = self.app.call("preflight_restore", args)
            self.app.call("restore", {**args, "approval": review["approval"]})
        self.assertEqual(raised.exception.code, "RESTORE_SOURCE")
        self.assertFalse(self.source.exists())

    def test_standalone_restore_refuses_publication_after_parent_changes_during_readback(self):
        bundle = self.archive()
        parent, previous = self.base / "restore-medium", self.base / "previous-medium"
        parent.mkdir()
        output = parent / "restored"
        changed = False

        def replace_during_readback(phase, done, total, path):
            nonlocal changed
            # Payload hashing happens after the owned partial is reserved but
            # before a destination file is opened, including on Windows.
            if (
                not changed
                and phase == "Check archive"
                and list(parent.glob(".restored.partial-*"))
            ):
                parent.rename(previous)
                parent.mkdir()
                changed = True

        with self.assertRaisesRegex(recovery.RecoveryError, "destination parent changed"):
            reviewed_restore(bundle, output, progress=replace_during_readback)
        self.assertTrue(changed, "Fixture must replace the parent during actual reader work")
        self.assertFalse(output.exists())
        self.assertFalse((previous / "restored").exists())
        self.assertTrue(list(previous.glob(".restored.partial-*")))

    @unittest.skipUnless(
        os.name == "posix" and all(hasattr(os, name) for name in ("setxattr", "getxattr")),
        "Native POSIX user-xattr fixture requires the host APIs",
    )
    def test_extended_profile_tar_bound_covers_actual_binary_xattrs(self):
        path = self.file("data", b"x" * 6000)
        try:
            os.setxattr(path, "user.sample", (bytes(range(256)) * 12)[:3000])
        except OSError as exc:
            if exc.errno in (errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
                self.skipTest("Fixture filesystem does not support user xattrs")
            raise
        plan = self.plan()
        report = self.app.call(
            "estimates", {"plan_id": plan["id"], "preservation": "posix-user-xattrs-v1"}
        )
        built = self.build(plan, preservation="posix-user-xattrs-v1")
        root = Path(built["path"])
        index = json.loads((root / "ARCHIVE.json").read_text(encoding="utf-8"))
        estimates = {row["package_id"]: row for row in report["rows"]}
        for ref in index["packages"]:
            receipt = json.loads((root / ref["receipt"]).read_text(encoding="utf-8"))
            self.assertGreaterEqual(
                estimates[ref["package_id"]]["conservative_tar_bytes"], receipt["tar_bytes"]
            )
