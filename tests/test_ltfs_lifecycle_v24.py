"""Real replicas plus explicitly modelled native index/mount observations."""

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from archivist import ltfs_lifecycle as lifecycle, replicas
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class LifecycleReceiptTests(Fixture):
    def test_event_accepts_exact_byte_limit_and_rejects_oversized_or_invalid_evidence(self):
        with Store(self.workspace) as store:
            kind = "replica_finalize"
            ident = store.operation(kind, {})
            store.finish(ident, {})
            prefix = '{"name":"é'
            suffix = '"}'
            exact = prefix + "x" * (256 * 1024 - len((prefix + suffix).encode())) + suffix
            for value in (exact, exact.replace("é", "éx"), "[]", "{", None):
                with self.subTest(size=len(value) if value else 0):
                    store.db.execute("UPDATE operations SET result=? WHERE id=?", (value, ident))
                    if value == exact:
                        event = lifecycle._event(store, ident, kind)
                        self.assertEqual(event["result"], json.loads(exact))
                    else:
                        with self.assertRaises(Problem) as caught:
                            lifecycle._event(store, ident, kind)
                        self.assertEqual(caught.exception.code, "LTFS_EVIDENCE")


@unittest.skipUnless(sys.platform.startswith("linux"), "LTFS finalization adapter requires Linux")
class LTFSStateTests(Fixture):
    def setUp(self):
        super().setUp()
        self.file("Project/file.txt", b"readback before index finalization")
        self.built = self.build(self.plan())
        self.medium = self.base / "replica-medium"
        dest = approved_call(
            self.app, "destination", {"path": str(self.medium), "label": "Lifecycle model"}
        )
        args = {"bundle": self.built["path"], "destination": dest["id"]}
        review = self.app.call("preflight_copy", args)
        self.copied = self.app.call("copy", {**args, "approval": review["approval"]})
        self.replica_id = self.copied["replica_id"]
        with Store(self.app.workspace) as store:
            store.db.execute("UPDATE destinations SET kind='ltfs' WHERE id=?", (dest["id"],))
            store.commit()
        self.observation = {
            "volume_uuid": "01234567-89ab-cdef-0123-456789abcdef",
            "index_generation": 7,
            "read_only": False,
            "mount_path": str(self.medium),
            "mount_instance": {
                "boot_id": "model-boot",
                "mount_namespace": "900",
                "mount_id": "100",
                "device": "0:777",
            },
        }
        self.observer = mock.patch.object(
            lifecycle, "observe", side_effect=lambda path: copy.deepcopy(self.observation)
        )
        self.observer.start()
        self.addCleanup(self.observer.stop)
        self.sync = mock.patch.object(lifecycle.os, "setxattr", create=True)
        self.sync_call = self.sync.start()
        self.addCleanup(self.sync.stop)

    def finalize(self):
        args = {"replica_id": self.replica_id}
        review = self.app.call("preflight_replica_finalize", args)
        return self.app.call("replica_finalize", {**args, "approval": review["approval"]})

    def verify(self):
        args = {"replica_id": self.replica_id, "kind": "after_remount"}
        review = self.app.call("preflight_replica_verify", args)
        return self.app.call("replica_verify", {**args, "approval": review["approval"]})

    def eligibility(self):
        with Store(self.app.workspace) as store:
            return lifecycle.retention_evidence(store, replicas.preflight(store, self.replica_id))

    def test_mounted_readback_never_implies_index_or_remount_durability(self):
        row = self.app.call("replicas", {"limit": 1})[0]
        self.assertEqual(row["destination_kind"], "ltfs")
        verified = self.verify()
        self.assertEqual(verified["durability"]["level"], "MOUNTED_READBACK")
        with self.assertRaises(Problem) as caught:
            self.eligibility()
        self.assertEqual(caught.exception.code, "RETENTION_LTFS_DURABILITY")
        self.sync_call.assert_not_called()

    def test_finalization_then_observed_new_mount_and_full_readback_are_distinct(self):
        receipt = Path(self.copied["path"]) / "REPLICA.json"
        before = receipt.read_bytes()
        final = self.finalize()
        self.assertEqual(final["state"], "REPLICA_INDEX_FINALIZED")
        self.assertEqual(self.sync_call.call_args.args[1:], ("user.ltfs.sync", b"1"))
        self.assertEqual(self.verify()["durability"]["level"], "MOUNTED_READBACK")
        with self.assertRaises(Problem):
            self.eligibility()
        self.observation["mount_instance"].update(mount_id="101", device="0:778")
        self.observation["read_only"] = True
        verified = self.verify()
        self.assertEqual(verified["durability"]["level"], "POST_REMOUNT_READBACK")
        self.assertEqual(self.eligibility()["level"], "POST_REMOUNT_READBACK")
        self.assertFalse(verified["physical_tape_qualified"])
        self.assertEqual(receipt.read_bytes(), before)

    def test_stopped_absence_check_preserves_previous_readback(self):
        self.finalize()
        self.observation["mount_instance"].update(mount_id="102", device="0:778")
        self.verify()
        prior = self.eligibility()
        for code in ("CANCELLED", "PAUSED"):
            progress = Progress()

            def absent(instance, progress):
                getattr(progress, code.lower()).set()
                return True

            with self.subTest(code=code), mock.patch.object(
                lifecycle, "_mount_absent", side_effect=absent
            ):
                with self.assertRaises(Problem) as caught:
                    self.app.call("replica_detached", {"replica_id": self.replica_id}, progress)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(self.eligibility(), prior)

    def test_queued_detachment_cannot_follow_a_later_finalization(self):
        self.finalize()
        journal = Journal(self.app.workspace)
        request = {"replica_id": self.replica_id}
        queued = journal.enqueue(self.app, "replica_detached", request)
        self.assertEqual(request, {"replica_id": self.replica_id})
        self.finalize()
        with mock.patch.object(lifecycle, "_mount_absent", return_value=True) as absent:
            with self.assertRaises(Problem) as stale:
                self.app.call("replica_detached", journal.show(queued["id"])["arguments"])
            self.assertEqual(stale.exception.code, "LTFS_FINALIZATION_CHANGED")
            absent.assert_not_called()
            with self.assertRaises(Problem) as stale:
                journal.enqueue(self.app, "replica_detached", queued["arguments"])
            self.assertEqual(stale.exception.code, "LTFS_FINALIZATION_CHANGED")
            fresh = journal.enqueue(self.app, "replica_detached", request)
            self.app.call("replica_detached", fresh["arguments"])
            absent.assert_called_once()

    def test_explicit_absence_supports_a_reused_kernel_device_number(self):
        self.finalize()
        with mock.patch.object(lifecycle, "_mount_absent", return_value=False):
            with self.assertRaises(Problem) as caught:
                self.app.call("replica_detached", {"replica_id": self.replica_id})
        self.assertEqual(caught.exception.code, "LTFS_STILL_MOUNTED")
        with mock.patch.object(lifecycle, "_mount_absent", return_value=True):
            self.app.call("replica_detached", {"replica_id": self.replica_id})
        self.observation["mount_instance"]["mount_id"] = "101"
        self.assertEqual(self.verify()["durability"]["level"], "POST_REMOUNT_READBACK")
        self.assertEqual(self.eligibility()["level"], "POST_REMOUNT_READBACK")

    def test_new_namespace_alone_cannot_claim_a_remount(self):
        self.finalize()
        self.observation["mount_instance"].update(mount_namespace="901", mount_id="101")
        self.assertEqual(self.verify()["durability"]["level"], "MOUNTED_READBACK")

    def test_both_kernel_identifiers_can_be_reused_only_after_observed_absence(self):
        self.finalize()
        before = copy.deepcopy(self.observation["mount_instance"])
        self.assertEqual(self.verify()["durability"]["level"], "MOUNTED_READBACK")
        with mock.patch.object(lifecycle, "_mount_absent", return_value=True):
            self.app.call("replica_detached", {"replica_id": self.replica_id})
        self.assertEqual(self.observation["mount_instance"], before)
        self.assertEqual(self.verify()["durability"]["level"], "POST_REMOUNT_READBACK")
        self.assertEqual(self.eligibility()["level"], "POST_REMOUNT_READBACK")

    def test_older_index_and_different_volume_refuse(self):
        self.finalize()
        for field, value in (
            ("index_generation", 6),
            ("volume_uuid", "fedcba98-7654-3210-fedc-ba9876543210"),
        ):
            saved = self.observation[field]
            self.observation[field] = value
            with self.subTest(field=field), self.assertRaises(Problem) as caught:
                self.app.call(
                    "preflight_replica_verify",
                    {"replica_id": self.replica_id, "kind": "after_remount"},
                )
            self.assertEqual(caught.exception.code, "LTFS_INDEX")
            self.observation[field] = saved

    def test_sync_failure_or_lost_completion_never_creates_authority(self):
        self.sync_call.side_effect = OSError("model failed sync")
        with self.assertRaises(OSError):
            self.finalize()
        with Store(self.app.workspace) as store:
            self.assertIsNone(
                store.one("SELECT * FROM replica_lifecycle WHERE replica_id=?", (self.replica_id,))
            )
        self.sync_call.side_effect = None
        with mock.patch.object(
            lifecycle, "record_completed", side_effect=OSError("model journal failure")
        ):
            with self.assertRaises(OSError):
                self.finalize()
        with Store(self.app.workspace) as store:
            self.assertIsNone(
                store.one("SELECT * FROM replica_lifecycle WHERE replica_id=?", (self.replica_id,))
            )

    def test_readonly_or_changed_review_refuses_before_sync(self):
        args = {"replica_id": self.replica_id}
        review = self.app.call("preflight_replica_finalize", args)
        self.observation["mount_instance"]["mount_id"] = "101"
        with self.assertRaises(Problem):
            self.app.call("replica_finalize", {**args, "approval": review["approval"]})
        self.observation["read_only"] = True
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_replica_finalize", args)
        self.assertEqual(caught.exception.code, "LTFS_READ_ONLY")
        self.sync_call.assert_not_called()

    def test_later_finalization_invalidates_previous_post_remount_authority(self):
        self.finalize()
        self.observation["mount_instance"].update(mount_id="101", device="0:778")
        self.verify()
        self.eligibility()
        self.finalize()
        with self.assertRaises(Problem):
            self.eligibility()

    def test_retention_requires_lifecycle_but_accepts_readonly_verified_ltfs(self):
        args = {
            "build_id": self.built["build_id"],
            "action": "retire",
            "replica_ids": [self.replica_id],
            "minimum_copies": 1,
        }
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_staging_retire", args)
        self.assertEqual(caught.exception.code, "RETENTION_LTFS_DURABILITY")
        self.finalize()
        self.observation["mount_instance"].update(mount_id="101", device="0:778")
        self.observation["read_only"] = True
        self.verify()
        review = self.app.call("preflight_staging_retire", args)
        retired = self.app.call("staging_retire", {**args, "approval": review["approval"]})
        self.assertEqual(retired["state"], "RETIRED")
        self.assertTrue(Path(self.copied["path"]).is_dir())

    def test_large_lifecycle_receipt_keeps_exact_digest_and_explicit_bounded_preview(self):
        selected = ["pkg-" + str(value) for value in range(12000)]
        result = {
            "packages": selected,
            "verification": {
                "state": "CONTENTS_VERIFIED",
                "packages": len(selected),
                "members": len(selected),
                "results": [
                    {"package_id": value, "state": "CONTENTS_VERIFIED"} for value in selected
                ],
            },
        }
        compact = lifecycle.compact_post_remount(result)
        self.assertTrue(compact["packages_omitted"])
        self.assertEqual(len(compact["packages"]), 100)
        self.assertEqual(compact["package_count"], len(selected))
        encoded = json.dumps(
            result["verification"], ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
        self.assertEqual(
            compact["verification"]["complete_result_sha256"], hashlib.sha256(encoded).hexdigest()
        )
        self.assertLess(len(json.dumps(compact)), 10000)
