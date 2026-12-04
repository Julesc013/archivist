"""Rotating media at one endpoint must preserve identity and recovery history."""

import json
import shutil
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
