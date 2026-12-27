"""Replica lifecycle records new evidence without rewriting the original copy."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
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

    def test_one_bay_transfer_keeps_a_checked_intermediate_and_two_reviews(self):
        built, slot, first = self.copied()
        Path(built["path"]).rename(self.base / "staging-offline")
        buffer = approved_call(
            self.app, "destination", {"path": str(self.base / "intermediate"), "label": "Buffer"}
        )
        args = dict(bundle=first["path"], destination=buffer["id"])
        by_path = self.app.call("preflight_copy", args)
        args["source_replica_id"] = first["replica_id"]
        bound = self.app.call("preflight_copy", args)
        self.assertNotEqual(by_path["approval"], bound["approval"])
        self.assertEqual(by_path["selection_digest"], bound["selection_digest"])
        self.assertEqual(bound["source_replica"]["media_id"], "TAPE-A001")
        preview = self.app.describe_operation("copy", args)
        self.assertTrue(preview["command"]["copyable"], preview["blockers"])
        self.assertEqual(
            preview["command"]["decoded_intent"]["arguments"]["source_replica_id"],
            first["replica_id"],
        )
        with self.assertRaises(Problem) as error:
            self.app.call("copy", {**args, "approval": by_path["approval"]})
        self.assertEqual(error.exception.code, "APPROVAL")
        temp = self.app.call("copy", {**args, "approval": bound["approval"]})
        Path(slot["path"]).rename(self.base / "first-disk-offline")
        new = approved_call(
            self.app, "destination", {"path": slot["path"], "label": "B", "media_id": "B-002"}
        )
        self.assertNotEqual(slot["id"], new["id"])
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                "--yes",
                "copy",
                temp["path"],
                "--source-replica",
                temp["replica_id"],
                "--destination",
                new["id"],
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        copies = {row["destination_id"]: row for row in self.app.call("replicas")}
        self.assertEqual(len(copies), 3)
        self.assertTrue(Path(temp["path"]).is_dir())
        self.assertEqual(
            recovery.run(copies[new["id"]]["path"])["catalogue_sha256"],
            first["verification"]["catalogue_sha256"],
        )

    def test_stale_intermediate_does_not_write_another_copy(self):
        _, slot, first = self.copied()
        target = approved_call(
            self.app, "destination", {"path": str(self.base / "next"), "label": "Next"}
        )
        args = dict(
            bundle=first["path"], destination=target["id"], source_replica_id=first["replica_id"]
        )
        review = self.app.call("preflight_copy", args)
        marker = Path(slot["path"]) / ".ap20-destination.json"
        original = marker.read_bytes()
        marker.write_bytes(original + b" ")
        with self.assertRaises(Problem) as error:
            self.app.call("copy", {**args, "approval": review["approval"]})
        self.assertEqual(error.exception.code, "REPLICA_MEDIA_CHANGED")
        self.assertFalse(Path(review["target"]).parent.exists())
        marker.write_bytes(original)
        with self.assertRaises(Problem) as error:
            self.app.call("preflight_copy", {**args, "destination": slot["id"]})
        self.assertEqual(error.exception.code, "COPY_SAME_MEDIUM")

    def test_earlier_degraded_receipt_needs_a_new_check_before_copying(self):
        _, _, copied = self.copied()
        rid = copied["replica_id"]
        path = Path(copied["path"]) / "REPLICA.json"
        receipt = json.loads(path.read_bytes())
        receipt["verification"]["parity_state"] = "DEGRADED"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        with Store(self.workspace) as store:
            store.db.execute("UPDATE replicas SET detail=? WHERE id=?", (json.dumps(receipt), rid))
            store.db.commit()
        other = approved_call(
            self.app, "destination", {"path": str(self.base / "second"), "label": "B"}
        )
        args = dict(bundle=copied["path"], source_replica_id=rid, destination=other["id"])
        with self.assertRaises(Problem) as error:
            self.app.call("preflight_copy", args)
        self.assertEqual(error.exception.code, "REPLICA_CHECK_REQUIRED")
        before = self.app.call("replicas", {})[0]
        self.assertIsNone(before["last_check"])
        self.assertEqual(before["check_outcome"], "DEGRADED")
        approved_call(self.app, "replica_verify", {"replica_id": rid})
        after = self.app.call("replicas", {})[0]
        self.assertEqual(after["check_outcome"], "VERIFIED")
        self.assertEqual(after["detail"], receipt)
        self.app.call("preflight_copy", args)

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
        observed = self.app.call("replicas")[0]
        self.assertTrue(observed["readback_recorded"])
        self.assertEqual(observed["last_check"]["outcome"], "REVIEW")
        self.assertEqual(observed["last_check"]["operation_id"], history["rows"][0]["id"])
        self.assertEqual(observed["last_check"]["state"], "FAILED")
        other = approved_call(
            self.app, "destination", {"path": str(self.base / "second"), "label": "B"}
        )
        with self.assertRaises(Problem) as error:
            self.app.call(
                "preflight_copy",
                dict(
                    bundle=observed["path"],
                    destination=other["id"],
                    source_replica_id=observed["id"],
                ),
            )
        self.assertEqual(error.exception.code, "REPLICA_CHECK_REQUIRED")

    def test_last_check_is_offline_bound_to_one_copy_and_separate_from_lifecycle(self):
        built, first, copied = self.copied()
        other = approved_call(
            self.app, "destination", {"path": str(self.base / "second"), "label": "B"}
        )
        sibling = approved_call(
            self.app, "copy", {"bundle": built["path"], "destination": other["id"]}
        )
        rid = copied["replica_id"]
        before = self.app.call("replicas", {"destination_id": first["id"]})[0]
        self.assertIsNone(before["last_check"])
        with mock.patch("archivist.store.now", return_value="2020-01-01T00:00:00.000+00:00"):
            checked = approved_call(self.app, "replica_verify", {"replica_id": rid})
            with Store(self.workspace) as store:
                failure = store.operation("replica_verify", {"replica_id": rid})
                store.finish(failure, error={"code": "CANCELLED"})
                other_event = store.operation("replica_detached", {"replica_id": rid})
                store.finish(other_event, error={"code": "LTFS_REQUIRED"})
        Path(first["path"]).rename(self.base / "unplugged")
        rows = {
            row["id"]: row for row in self.app.call("replicas", {"build_id": before["build_id"]})
        }
        self.assertEqual(rows[rid]["last_check"]["operation_id"], failure)
        self.assertEqual(rows[rid]["last_check"]["outcome"], "REVIEW")
        self.assertIsNone(rows[sibling["replica_id"]]["last_check"])
        self.assertEqual(rows[rid]["detail"], before["detail"])
        with Store(self.workspace) as store:
            op = store.operation("replica_verify", {"replica_id": rid})
            store.finish(op, result=checked)
        self.assertEqual(
            self.app.call("replicas", {"destination_id": first["id"]})[0]["last_check"]["outcome"],
            "VERIFIED",
        )

    def test_global_and_replica_history_page_without_loading_oversized_results(self):
        _, _, copied = self.copied()
        rid = copied["replica_id"]
        args = {"replica_id": rid}
        with Store(self.workspace) as store:
            small = store.operation("replica_verify", args)
            store.finish(small, error={"code": "IO", "message": "disconnected"})
            large = store.operation("replica_verify", args)
            store.finish(large, result={"notes": "検査" * 4000})
        for action, query in (("replica_history", args), ("history", {})):
            with self.subTest(action=action):

                def page(offset=0):
                    result = self.app.call(action, {**query, "limit": 2, "offset": offset})
                    return result if action == "history" else result["rows"]

                original = page()
                self.assertEqual([r["id"] for r in original], [large, small])
                with mock.patch.object(
                    replicas.resources, "window", return_value=replicas.resources.Window(16 * 1024)
                ):
                    first, other = page()
                    self.assertTrue(first.get("details_omitted"))
                    self.assertEqual(first["arguments"], args)
                    self.assertIsNone(first["result"])
                    self.assertEqual(other, original[1])
                    self.assertEqual(page(1)[0], other)
                self.assertEqual(page(), original)

    def test_large_or_mismatched_latest_check_never_reverts_to_original_success(self):
        _, _, copied = self.copied()
        args = {"replica_id": copied["replica_id"]}
        checked = approved_call(self.app, "replica_verify", args)

        def latest():
            return self.app.call("replicas")[0]["last_check"]["outcome"]

        self.assertEqual(latest(), "VERIFIED")
        with mock.patch(
            "archivist.replicas.resources.window", return_value=replicas.resources.Window(0)
        ):
            self.assertEqual(latest(), "REVIEW")
        self.assertEqual(latest(), "VERIFIED")
        for change, wanted in (
            ({"verification": dict(checked["verification"], parity_state="DEGRADED")}, "DEGRADED"),
            ({"verification": dict(checked["verification"], catalogue_sha256="a" * 64)}, "REVIEW"),
            ({"replica_id": "another"}, "REVIEW"),
            ({"destination_id": "another"}, "REVIEW"),
            ({"verification": None}, "REVIEW"),
        ):
            with Store(self.workspace) as store:
                op = store.operation("replica_verify", args)
                store.finish(op, result={**checked, **change})
            self.assertEqual(latest(), wanted)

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
