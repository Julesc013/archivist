"""Rotating media at one endpoint must preserve identity and recovery history."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, reviewed_app
from archivist import destinations, volumes
from archivist.store import Store
from archivist.util import Problem, locked


class VolumeAttachmentTests(Fixture):
    def register(self, path, label="Disk", **options):
        return approved_call(
            self.app, "destination", {"path": str(path), "label": label, **options}
        )

    def test_two_media_rotate_through_one_endpoint_without_overwriting_identity(self):
        endpoint = self.base / "mount"
        first = self.register(endpoint, "First", media_id="A")
        endpoint.rename(self.base / "detached-first")
        second = self.register(endpoint, "Second", media_id="B")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(self.app.call("destinations")), 2)
        with Store(self.workspace) as store:
            with self.assertRaises(Problem) as caught:
                destinations.check_destination(store, first["id"])
            self.assertEqual(caught.exception.code, "DEST_CHANGED")
            self.assertEqual(
                destinations.check_destination(store, second["id"])[0]["id"], second["id"]
            )
        endpoint.rename(self.base / "detached-second")
        (self.base / "detached-first").rename(endpoint)
        rebound = self.register(endpoint, "First again", media_id="A")
        self.assertEqual(rebound["id"], first["id"])
        history = self.app.call("volume_history", {"volume_id": first["id"]})
        self.assertEqual(len(history), 2)
        self.assertIsNone(history[0]["detached"])
        self.assertIsNotNone(history[1]["detached"])
        rows = {row["id"]: row for row in self.app.call("volumes")}
        self.assertEqual(rows[first["id"]]["availability"], "ATTACHED")
        self.assertEqual(rows[second["id"]]["availability"], "OFFLINE_OR_CHANGED")

    def test_destinations_follow_requested_page_and_stabilize_repeated_labels(self):
        with Store(self.workspace) as store:
            store.db.executemany(
                "INSERT INTO destinations(id,label,path,kind,identity,reserve) VALUES (?,?,?,'disk',?,0)",
                [
                    (
                        f"d-{i:04}",
                        "Repeated",
                        str(self.base / str(i)),
                        json.dumps({"media_id": str(i)}),
                    )
                    for i in reversed(range(1021))
                ],
            )
            store.commit()
        rows = self.app.call("destinations")
        self.assertEqual(len(rows), 100)
        for offset in range(100, 1100, 100):
            rows.extend(self.app.call("destinations", {"limit": 100, "offset": offset}))
        self.assertEqual([int(row["media_id"]) for row in rows], list(range(1021)))
        self.assertEqual(self.app.call("destinations", {"offset": 1021}), [])

    def test_reconnection_requires_fresh_copy_review_but_reuses_checked_replica(self):
        self.file("one.bin", b"verified data")
        built = self.build()
        bay = self.base / "mount"
        disk = self.register(bay, media_id="A")
        args = {"bundle": built["path"], "destination": disk["id"]}
        review = self.app.call("preflight_copy", args)
        prior = dict(args, approval=review["approval"])
        saved = self.app.call("copy", prior)
        bay.rename(self.base / "A")
        self.register(bay, media_id="B")
        self.assert_problem("DEST_CHANGED", "copy", prior)
        bay.rename(self.base / "B")
        (self.base / "A").rename(bay)
        self.register(bay, media_id="A")
        self.assert_problem("APPROVAL", "copy", prior)
        result = approved_call(self.app, "copy", args)
        self.assertTrue(result["reused"])
        self.assertEqual(result["replica_id"], saved["replica_id"])
        self.assertEqual(result["path"], saved["path"])

    def test_reconnection_expires_a_staging_review_without_moving_the_set(self):
        self.file("entry", b"retained")
        plan = self.plan()
        bay = self.base / "mount"
        disk = self.register(bay, media_id="A")
        pool = self.app.call(
            "staging_pool_save",
            {"label": "Bay", "members": [{"destination_id": disk["id"]}]},
        )
        args = dict(pool_id=pool["id"], plan_id=plan["id"])
        review = self.app.call("preflight_staging_build", args)
        bay.rename(self.base / "A")
        self.register(bay, media_id="B")
        bay.rename(self.base / "B")
        (self.base / "A").rename(bay)
        self.register(bay, media_id="A")
        self.assert_problem("APPROVAL", "staging_build", dict(args, approval=review["approval"]))
        self.assertEqual(self.app.call("staging_reservations"), [])
        output = Path(review["placements"][0]["output"])
        self.assertFalse(output.exists())
        built = approved_call(self.app, "staging_build", args)
        self.assertEqual(built["state"], "VERIFIED")
        self.assertEqual(Path(built["sets"][0]["path"]), output)

    def test_single_bay_copy_via_bounded_spool_resumes_after_another_disk_visit(self):
        payload = b"retained input" * 2048
        self.file("tree/data.bin", payload)
        built = self.build()
        bay = self.base / "mount"
        first = self.register(bay, media_id="A")
        original = approved_call(
            self.app, "copy", dict(bundle=built["path"], destination=first["id"])
        )
        shutil.rmtree(self.source)
        shutil.rmtree(built["path"])
        spool = self.base / "spool"
        dest = self.register(spool, media_id="spool")
        args = dict(bundle=original["path"], destination=dest["id"])
        needed = self.app.call("preflight_copy", args)["estimated_additional_bytes"]
        self.register(spool, media_id="spool", capacity=needed - 1)
        self.assert_problem("DEST_CAPACITY", "preflight_copy", args)
        self.assertFalse((spool / destinations.DATA).exists())
        self.register(spool, media_id="spool", capacity=needed)
        staged = approved_call(self.app, "copy", args)
        self.assertEqual(staged["state"], "COPY_READBACK")

        bay.rename(self.base / "A")
        target = self.register(bay, media_id="B")
        args = dict(bundle=staged["path"], destination=target["id"])
        review = self.app.call("preflight_copy", args)
        prior = dict(args, approval=review["approval"])
        with mock.patch.object(
            destinations.recovery, "run", side_effect=OSError("lost readback")
        ), self.assertRaisesRegex(OSError, "lost readback"):
            self.app.call("copy", prior)
        self.assertFalse(Path(review["target"]).exists())
        bay.rename(self.base / "B")
        (self.base / "A").rename(bay)
        self.register(bay, media_id="A")
        self.assert_problem("DEST_CHANGED", "copy", prior)
        bay.rename(self.base / "A")
        (self.base / "B").rename(bay)
        self.register(bay, media_id="B")
        self.assert_problem("APPROVAL", "copy", prior)
        refreshed = self.app.call("preflight_copy", args)
        self.assertEqual(refreshed["target"], review["target"])
        self.assertEqual(refreshed["capacity_breakdown"]["package_bytes"], 0)
        result = self.app.call("copy", dict(args, approval=refreshed["approval"]))
        self.assertEqual(result["state"], "COPY_READBACK")
        spool.rename(self.base / "offline-spool")
        self.workspace.rename(self.base / "offline-project")
        folder = Path(result["path"])
        restored = self.base / "restored"
        read = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(folder / "RESTORE.py"),
                str(folder),
                "--scratch",
                str(self.standalone_scratch()),
                "--to",
                str(restored),
                "--yes",
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=90,
        )
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertEqual([f.read_bytes() for f in restored.rglob("data.bin")], [payload])
        self.assertEqual(list(self.standalone_scratch().iterdir()), [])

    def test_marker_survives_failed_database_registration_and_retry_reconciles_it(self):
        path = self.base / "disk"
        with mock.patch.object(volumes, "attach", side_effect=RuntimeError("lost database write")):
            with self.assertRaisesRegex(RuntimeError, "lost database"):
                self.register(path)
        marker = path / destinations.MARKER
        original = marker.read_bytes()
        self.assertEqual(self.app.call("destinations"), [])
        row = self.register(path)
        self.assertEqual(row["id"], json.loads(original)["id"])
        self.assertEqual(marker.read_bytes(), original)
        self.assertEqual(len(self.app.call("volume_history", {"volume_id": row["id"]})), 1)

    def test_live_copied_marker_cannot_claim_second_independent_medium(self):
        path = self.base / "first"
        row = self.register(path)
        copy = self.base / "clone"
        shutil.copytree(path, copy)
        self.assert_approved_problem(
            "DEST_CLONE", "destination", {"path": str(copy), "label": "clone"}
        )
        self.assertEqual(len(self.app.call("volumes")), 1)
        self.assertEqual(self.app.call("destinations")[0]["id"], row["id"])

    def test_identical_registration_is_idempotent_and_marker_cannot_change_kind(self):
        path = self.base / "disk"
        first = self.register(path)
        again = self.register(path, "Updated label")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.app.call("volume_history", {"volume_id": first["id"]})), 1)
        marker = path / destinations.MARKER
        record = json.loads(marker.read_text())
        record["label"] = "changed sealed marker"
        marker.write_text(json.dumps(record))
        self.assert_approved_problem(
            "DEST_CHANGED", "destination", {"path": str(path), "label": "Changed"}
        )

    def test_reading_current_workspace_does_not_need_active_payload_writer_lock(self):
        with locked(self.workspace / ".writer.lock"):
            other = reviewed_app(self.workspace)
            self.assertEqual(other.call("volumes"), [])
