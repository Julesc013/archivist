"""Replica lifecycle records new evidence without rewriting the original copy."""

import json
import shutil
from pathlib import Path

from test_core import Fixture
from approval_helpers import approved_call
from archivist import recovery, replicas
from archivist.store import Store
from archivist.util import Problem, hash_file


class ReplicaLifecycleTests(Fixture):
    def copied(self):
        self.file("project/data.txt", b"independent copy")
        built = self.build()
        media = self.base / "media-a"
        destination = approved_call(
            self.app,
            "destination",
            {
                "path": str(media),
                "label": "Copy A",
                "media_id": "TAPE-A001",
            },
        )
        args = {"bundle": built["path"], "destination": destination["id"]}
        review = self.app.call("preflight_copy", args)
        copied = self.app.call("copy", {**args, "approval": review["approval"]})
        return built, destination, copied

    def test_only_bound_readback_evidence_can_mark_a_copy_as_checked(self):
        _, _, result = self.copied()
        with Store(self.workspace) as store:
            row = store.one("SELECT * FROM replicas WHERE id=?", (result["replica_id"],))
        self.assertTrue(replicas.describe(row)["readback_recorded"])
        receipt = json.loads(row["detail"])
        verification = receipt["verification"]
        for changed in (
            dict(row, state="WRITTEN_UNCHECKED"),
            dict(row, build_id="another-build"),
            dict(row, destination_id="another-medium"),
            dict(row, id="another-replica"),
            *(
                dict(row, detail=json.dumps(value))
                for value in (
                    None,
                    dict(receipt, format="AP20Replica/2"),
                    dict(receipt, state="PENDING"),
                    dict(receipt, verification=None),
                    dict(receipt, verification=dict(verification, state="PENDING")),
                    dict(receipt, verification=dict(verification, catalogue_sha256="")),
                )
            ),
        ):
            self.assertFalse(replicas.describe(changed)["readback_recorded"])

    def test_verification_after_relocation_retains_original_receipt_and_binding(self):
        _, destination, copied = self.copied()
        original = Path(copied["path"])
        seal = hash_file(original / "REPLICA.json")
        moved = self.base / "reconnected"
        Path(destination["path"]).rename(moved)
        location = moved / original.parent.name / original.name
        shutil.rmtree(self.source)
        args = {
            "replica_id": copied["replica_id"],
            "path": str(location),
            "kind": "after_remount",
            "note": "Fixture relocation; no physical tape",
        }
        review = self.app.call("preflight_replica_verify", args)
        result = self.app.call("replica_verify", {**args, "approval": review["approval"]})
        self.assertEqual(result["state"], "REPLICA_VERIFIED")
        self.assertEqual(result["media_id"], "TAPE-A001")
        self.assertEqual(result["context_basis"], "operator_declared")
        self.assertFalse(result["physical_tape_qualified"])
        self.assertEqual(hash_file(location / "REPLICA.json"), seal)
        history = self.app.call("replica_history", {"replica_id": copied["replica_id"]})
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["rows"][0]["state"], "COMPLETE")
        self.assertEqual(history["rows"][0]["kind"], "replica_verify")
        with Store(self.workspace) as store:
            self.assertEqual(
                store.need("destinations", destination["id"])["path"], destination["path"]
            )
            self.assertEqual(
                store.one("SELECT state FROM replicas WHERE id=?", (copied["replica_id"],))[
                    "state"
                ],
                "COPY_READBACK",
            )

    def test_changed_marker_refuses_verification_and_does_not_rebind(self):
        _, destination, copied = self.copied()
        marker = Path(destination["path"]) / ".ap20-destination.json"
        value = json.loads(marker.read_text())
        value["media_id"] = "A-DIFFERENT-CARTRIDGE"
        marker.write_text(json.dumps(value))
        self.assert_problem(
            "REPLICA_MEDIA_CHANGED",
            "preflight_replica_verify",
            {
                "replica_id": copied["replica_id"],
            },
        )

    def test_corruption_is_recorded_as_failed_event_not_verified_replica(self):
        _, _, copied = self.copied()
        args = {"replica_id": copied["replica_id"]}
        review = self.app.call("preflight_replica_verify", args)
        root = Path(copied["path"])
        _, _, refs = recovery.inspect(root)
        receipt, payload, _ = recovery.validate_receipt(root, refs[0], hash_payload=False)
        with payload.open("r+b") as stream:
            stream.seek(2048)
            stream.write(b"damaged")
        with self.assertRaises(recovery.RecoveryError):
            self.app.call("replica_verify", {**args, "approval": review["approval"]})
        history = self.app.call("replica_history", args)
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["rows"][0]["state"], "FAILED")

    def test_re_registration_cannot_relabel_an_existing_media_marker(self):
        _, destination, _ = self.copied()
        with self.assertRaises(Problem) as raised:
            approved_call(
                self.app,
                "destination",
                {"path": destination["path"], "label": "Copy B", "media_id": "TAPE-B002"},
            )
        self.assertEqual(raised.exception.code, "MEDIA_ID_CHANGED")

    def test_stale_review_refuses_altered_context_and_history_paginates(self):
        _, _, copied = self.copied()
        args = {"replica_id": copied["replica_id"]}
        review = self.app.call("preflight_replica_verify", args)
        self.assert_problem(
            "APPROVAL",
            "replica_verify",
            {
                **args,
                "kind": "independent_readback",
                "approval": review["approval"],
            },
        )
        for _ in range(2):
            self.app.call("replica_verify", {**args, "approval": review["approval"]})
        result = self.app.call("replica_history", {**args, "limit": 1, "offset": 1})
        self.assertEqual(result["total"], 3)
        self.assertEqual(len(result["rows"]), 1)
