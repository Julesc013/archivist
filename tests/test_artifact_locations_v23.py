"""Measured multi-root allocation must retain every physical copy group."""

import json
from pathlib import Path

from test_core import Fixture
from approval_helpers import approved_call
from archivist import recovery


class ArtifactLocationTests(Fixture):
    def staged_pair(self):
        self.file("First/file.txt", b"first bytes")
        first = self.scan()
        second_root = self.base / "source-two"
        second_root.mkdir()
        (second_root / "second.txt").write_bytes(b"second bytes")
        second = self.app.call("scan", {"root": str(second_root), "backend": "filesystem"})
        plan = self.app.call(
            "plan",
            {
                "snapshots": [first["snapshot_id"], second["snapshot_id"]],
                "policy": {"minimum": 0, "target": 2000000, "maximum": 4000000, "codec": "none"},
            },
        )
        rows = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        roots = []
        for i, scan in enumerate((first, second)):
            selected = [
                p["id"]
                for p in rows
                if p["snapshot_id"] == scan["snapshot_id"] and p["kind"] == "data"
            ]
            result = self.build(
                plan, output=str(self.base / ("stage-" + str(i))), packages=selected
            )
            self.assertEqual(result["state"], "PARTIAL_PLAN")
            self.assertIsNone(result["artifact_locations"].get("state"), result)
            roots.append(Path(result["path"]))
        return plan, rows, roots

    def test_aggregate_all_roots_and_copy_each_measured_group(self):
        plan, packages, roots = self.staged_pair()
        locations = self.app.call("artifact_locations", {"plan_id": plan["id"]})
        self.assertEqual(len(locations), len(packages))
        report = self.app.call(
            "collection_allocate",
            {
                "plan_id": plan["id"],
                "media": [{"id": "Disk", "capacity": 32 * 1024 * 1024}],
            },
        )
        self.assertEqual(report["unallocated"], [])
        medium = report["media"][0]
        self.assertEqual(len(medium["copy_groups"]), 2)
        self.assertEqual({g["bundle"] for g in medium["copy_groups"]}, set(map(str, roots)))
        self.assertEqual(medium["used"], sum(g["required_bytes"] for g in medium["copy_groups"]))
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "final-disk"), "label": "Final"}
        )
        for group in medium["copy_groups"]:
            args = {
                "bundle": group["bundle"],
                "packages": group["packages"],
                "expected_plan_id": plan["id"],
                "destination": destination["id"],
            }
            review = self.app.call("preflight_copy", args)
            result = self.app.call("copy", {**args, "approval": review["approval"]})
            self.assertEqual(result["state"], "COPY_READBACK")

    def test_offline_staging_is_not_measured_available_capacity(self):
        plan, _, roots = self.staged_pair()
        first_ids = {
            r["package_id"] for r in json.loads((roots[0] / "ARCHIVE.json").read_text())["packages"]
        }
        roots[0].rename(self.base / "removed-disk")
        report = self.app.call(
            "collection_allocate",
            {
                "plan_id": plan["id"],
                "media": [{"id": "Disk", "capacity": 32 * 1024 * 1024}],
            },
        )
        self.assertEqual(set(report["unbuilt_or_unavailable"]), first_ids)
        self.assertEqual(set(report["unallocated"]), first_ids)
        self.assertEqual(len(report["unavailable_roots"]), 1)

    def test_two_sets_need_two_recovery_kits_and_allowances(self):
        plan, _, _ = self.staged_pair()
        report = self.app.call(
            "collection_allocate",
            {
                "plan_id": plan["id"],
                "media": [{"id": "Too small", "capacity": 6 * 1024 * 1024}],
            },
        )
        self.assertTrue(report["unallocated"])
        self.assertEqual(len(report["media"][0]["copy_groups"]), 1)

    def test_external_registration_requires_fresh_full_payload_readback(self):
        plan, _, roots = self.staged_pair()
        result = self.app.call("register_artifacts", {"bundle": str(roots[0])})
        self.assertTrue(result["registered_packages"])
        index = json.loads((roots[0] / "ARCHIVE.json").read_text())
        receipt = recovery.read_json(roots[0] / index["packages"][0]["receipt"])
        path = roots[0] / receipt["artifact"]
        with path.open("r+b") as stream:
            stream.seek(10)
            stream.write(b"corrupt")
        with self.assertRaises(recovery.RecoveryError):
            self.app.call("register_artifacts", {"bundle": str(roots[0])})
        self.assertEqual(len(self.app.call("artifact_locations", {"plan_id": plan["id"]})), 4)
