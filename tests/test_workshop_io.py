"""Disposable file-level failures at the package I/O boundaries."""

import errno
from pathlib import Path
from unittest import mock

from archivist import artifacts, recovery
from archivist.store import Store
from approval_helpers import approved_call, reviewed_restore
from test_core import Fixture


class WorkshopBuildTests(Fixture):
    def exercise_fault(self, operation, error=None):
        # Require several transfers so the fault lands after real payload I/O.
        block = bytes(range(256))
        contents = block * (2 * artifacts.CHUNK // len(block) + 2)
        original = self.file("Records/input.bin", contents)
        plan = self.plan(target=len(contents), maximum=2 * len(contents))
        interrupted = []
        owner = artifacts.HashReader if operation == "read" else artifacts.CountWriter
        transfer = getattr(owner, operation)

        def inject(stream, amount):
            if stream.done and not interrupted:
                interrupted.append(stream.done)
                if error is None:
                    return b""
                raise OSError(error, "injected workshop fault")
            return transfer(stream, amount)

        with mock.patch.object(owner, operation, inject):
            with self.assertRaises(OSError) as caught:
                self.build(plan)
        self.assertEqual(len(interrupted), 1)
        self.assertGreater(interrupted[0], 0)
        self.assertLess(interrupted[0], len(contents))
        if error is not None:
            self.assertEqual(caught.exception.errno, error)
        else:
            self.assertIn("unexpected end", str(caught.exception).lower())
        self.assertEqual(original.read_bytes(), contents)
        self.assertFalse((self.base / "build" / "ARCHIVE.json").exists())
        with Store(self.workspace, create=False) as store:
            attempts = store.rows("SELECT state FROM builds WHERE plan_id=?", (plan["id"],))
            self.assertEqual([row["state"] for row in attempts], ["INTERRUPTED"])
        completed = self.build(plan)
        self.assertEqual(completed["state"], "COMPLETE")
        self.assertEqual(recovery.run(completed["path"])["logical_bytes"], len(contents))
        restored = self.base / "recovered"
        reviewed_restore(completed["path"], restored)
        self.assertEqual([p.read_bytes() for p in restored.rglob("input.bin")], [contents])
        self.assertEqual(original.read_bytes(), contents)

    def test_input_eio_interrupts_and_allows_reviewed_retry(self):
        self.exercise_fault("read", errno.EIO)

    def test_input_early_eof_interrupts_and_allows_reviewed_retry(self):
        self.exercise_fault("read")

    def test_stage_full_interrupts_and_allows_reviewed_retry(self):
        self.exercise_fault("write", errno.ENOSPC)

    def test_offline_folder_source_allows_copy_of_sealed_stage(self):
        data = b"source detached after sealing" * 1024
        self.file("Records/data.txt", data)
        stage = self.build(self.plan(codec="gzip"))
        self.assertEqual(recovery.run(stage["path"])["logical_bytes"], len(data))
        detached = self.base / "detached"
        self.source.rename(detached)
        medium = self.base / "medium"
        medium.mkdir()
        destination = approved_call(
            self.app, "destination", {"path": str(medium), "kind": "disk", "label": "Disk"}
        )
        result = approved_call(
            self.app, "copy", {"bundle": stage["path"], "destination": destination["id"]}
        )
        self.assertEqual(result["state"], "COPY_READBACK")
        self.assertEqual(result["verification"]["state"], "CONTENTS_VERIFIED")
        self.assertTrue((Path(result["path"]) / "ARCHIVE.json").is_file())
        self.assertFalse(self.source.exists())
        self.assertEqual((detached / "Records/data.txt").read_bytes(), data)
