"""Mixed-quality pool observations never add capacity or deletion authority.

Files, archives and copies are real temporary-file workflows. Only the reported
pool identities are modeled; these cases are not native APFS/ZFS qualification.
"""

from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from archivist import storage_capabilities
from archivist.store import Store
from archivist.util import Problem


class MixedPoolAccountingTests(Fixture):
    def prepare(self, count=2):
        self.file("data.txt", b"pool accounting fixture")
        built = self.build()
        targets = [
            approved_call(
                self.app,
                "destination",
                {"path": str(self.base / ("target-%d" % n)), "label": str(n)},
            )
            for n in range(count)
        ]
        return built, targets

    def observations(self, targets, *, known=True, free_bytes=None):
        original = storage_capabilities.inspect_path
        unknown_root = Path(targets[-1]["path"]) if not known else None

        def inspect(path, role="source", **kwargs):
            report = original(path, role, **kwargs)
            report["filesystem"]["driver"] = "apfs"
            value = Path(path).resolve()
            missing = unknown_root is not None and (
                value == unknown_root or unknown_root in value.parents
            )
            report["allocation_pool"] = {
                "id": None if missing else "apfs:modeled-shared-container",
                "state": "UNKNOWN" if missing else "OBSERVED",
                "issues": ["injected bounded native-query failure"] if missing else [],
            }
            if free_bytes is not None:
                report["free_bytes"] = free_bytes
            return report

        return mock.patch.object(storage_capabilities, "inspect_path", inspect)

    def test_mixed_known_and_unknown_staging_members_do_not_publish_a_pool(self):
        _, targets = self.prepare()
        with self.observations(targets, known=False), self.assertRaises(Problem) as caught:
            self.app.call(
                "staging_pool_save",
                {
                    "label": "Mixed observations",
                    "members": [{"destination_id": d["id"]} for d in targets],
                },
            )
        self.assertEqual(caught.exception.code, "STORAGE_POOL_UNKNOWN")
        with Store(self.workspace) as store:
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM staging_pools")["n"], 0)

    def test_unknown_sibling_has_no_extra_batch_capacity(self):
        built, targets = self.prepare()
        planned = self.app.call(
            "batch_plan",
            {"copies": [{"bundle": built["path"], "destination": d["id"]} for d in targets]},
        )
        with self.observations(targets, known=False):
            review = self.app.call("preflight_batch_copy", {"manifest": planned["manifest"]})
        items = review["items"]
        self.assertEqual([item["state"] for item in items], ["READY", "FAILED"])
        self.assertEqual(items[1]["error"]["code"], "STORAGE_POOL_UNKNOWN")
        self.assertNotIn("capacity_domain", items[1])
        self.assertEqual(len(review["remaining_by_capacity_domain"]), 1)

    def test_known_siblings_cannot_spend_the_same_pool_free_bytes_twice(self):
        built, targets = self.prepare()
        planned = self.app.call(
            "batch_plan",
            {"copies": [{"bundle": built["path"], "destination": d["id"]} for d in targets]},
        )
        ordinary = self.app.call("preflight_batch_copy", {"manifest": planned["manifest"]})
        required = max(item["required_bytes"] for item in ordinary["items"])
        with self.observations(targets, free_bytes=required + 1024):
            limited = self.app.call("preflight_batch_copy", {"manifest": planned["manifest"]})
        self.assertEqual([item["state"] for item in limited["items"]], ["READY", "WAITING"])
        self.assertEqual(limited["items"][1]["error"]["code"], "BATCH_CAPACITY")
        self.assertEqual(len(limited["remaining_by_capacity_domain"]), 1)

    def test_unknown_sibling_replica_cannot_authorize_staging_retirement(self):
        built, targets = self.prepare(count=1)
        arguments = {"bundle": built["path"], "destination": targets[0]["id"]}
        review = self.app.call("preflight_copy", arguments)
        copied = self.app.call("copy", {**arguments, "approval": review["approval"]})
        with self.observations(targets, known=False), self.assertRaises(Problem) as caught:
            self.app.call(
                "preflight_staging_retire",
                {
                    "build_id": built["build_id"],
                    "replica_ids": [copied["replica_id"]],
                    "minimum_copies": 1,
                    "action": "retire",
                },
            )
        self.assertEqual(caught.exception.code, "STORAGE_POOL_UNKNOWN")
        self.assertTrue(Path(built["path"]).is_dir())
        self.assertTrue(Path(copied["path"]).is_dir())
        self.assertFalse(list(self.base.glob("*.archivist-retire-*")))

    def test_single_copy_remains_usable_with_unknown_pool_observation(self):
        built, targets = self.prepare(count=1)
        arguments = {"bundle": built["path"], "destination": targets[0]["id"]}
        with self.observations(targets, known=False):
            inspected = self.app.call("storage_inspect", {"path": targets[0]["path"]})
            self.assertEqual(inspected["allocation_pool"]["state"], "UNKNOWN")
            reviewed = self.app.call("preflight_copy", arguments)
            copied = self.app.call("copy", {**arguments, "approval": reviewed["approval"]})
        self.assertEqual(copied["state"], "COPY_READBACK")
