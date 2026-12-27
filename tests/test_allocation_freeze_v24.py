"""Exact allocation references remain bounded, atomic and review-dependent."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_call, external_change
import test_artifact_locations_v23 as locations_fixture
from archivist import selections
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, digest


class FrozenAllocationTests(Fixture):
    staged_pair = locations_fixture.ArtifactLocationTests.staged_pair
    media = [{"id": "Copy disk", "capacity": 64 * 1024 * 1024}]

    def counts(self):
        with Store(self.workspace) as store:
            return tuple(
                store.db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                for table in ("frozen_selections", "frozen_selection_members")
            )

    def frozen(self, plan, **values):
        return self.app.call(
            "freeze_allocation", {"plan_id": plan["id"], "media": self.media, **values}
        )

    def test_ordinary_allocation_is_read_only_and_estimates_cannot_handoff(self):
        self.file("data", b"contents")
        plan = self.plan()
        ordinary = self.app.call("allocate", {"plan_id": plan["id"], "media": self.media})
        self.assertEqual(self.counts(), (0, 0))
        frozen = self.frozen(plan)
        group = frozen["media"][0]
        self.assertEqual(group["packages"], ordinary["media"][0]["packages"])
        self.assertEqual(group["selection_state"], "FROZEN")
        self.assertFalse(group["copy_ready"])
        binding = group["allocation_binding"]
        self.assertEqual(binding["measurement_basis"], "estimated")
        self.assertIsNone(binding["source_bundle"])
        self.assertFalse(binding["execution_approved"])
        self.assertFalse(binding["payload_verified"])
        self.assertEqual(
            binding["binding_sha256"],
            digest({k: v for k, v in binding.items() if k != "binding_sha256"}),
        )
        descriptor = self.app.call("operations", {"name": "freeze_allocation"})["operations"][0]
        self.assertFalse(descriptor["read_only"])
        self.assertTrue(descriptor["queueable"])
        self.assertFalse(descriptor["approval_required"])

    def test_measured_reference_requires_current_review_and_copies_exact_group(self):
        self.file("data", b"archive contents")
        plan = self.plan()
        built = self.build(plan)
        report = self.frozen(plan, bundle=built["path"])
        group = report["media"][0]
        self.assertTrue(group["copy_ready"])
        self.assertEqual(group["allocation_binding"]["source_bundle"], built["path"])
        self.assertEqual(group["selection"]["plan_fingerprint"], plan["fingerprint"])
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "copy"), "label": "Copy"}
        )
        args = {
            "bundle": built["path"],
            "selection": group["selection"],
            "expected_plan_id": plan["id"],
            "destination": destination["id"],
        }
        self.assert_problem("APPROVAL_REQUIRED", "copy", args)
        review = self.app.call("preflight_copy", args)
        result = self.app.call("copy", {**args, "approval": review["approval"]})
        self.assertEqual(result["state"], "COPY_READBACK")
        self.assertEqual(result["selection"], group["selection"])
        self.assertEqual(set(review["packages"]), set(group["packages"]))

    def test_bad_media_return_structured_errors_instead_of_starting_measurement(self):
        self.file("thing")
        plan = self.plan()
        for media in ([{}], [None], [{"id": []}], [{"id": "", "capacity": 512}], True):
            with self.subTest(media=media):
                for action in ("allocate", "collection_allocate", "freeze_allocation"):
                    self.assert_problem("MEDIA", action, dict(plan_id=plan["id"], media=media))

    def test_registered_fit_checks_shared_space_reserve_and_attachment_before_copy(self):
        self.file("sample", b"data")
        plan = self.plan()
        self.build(plan)
        disks = [
            approved_call(
                self.app,
                "destination",
                dict(
                    path=str(self.base / label),
                    label=label,
                    capacity=32 * 1024**2,
                    reserve=1024,
                    max_file=10 * 1024**2,
                ),
            )
            for label in ["left", "right"]
        ]
        media = [dict(destination_id=d["id"]) for d in disks]
        args = dict(plan_id=plan["id"], media=media, collection=True)
        self.assert_problem("SHARED_CAPACITY", "freeze_allocation", args)
        self.assert_problem(
            "MEDIA", "freeze_allocation", dict(args, media=[dict(media[0], capacity=1)])
        )
        args["media"] = media[:1]
        preview = self.app.call("collection_allocate", dict(plan_id=plan["id"], media=media[:1]))
        self.assertEqual(self.counts(), (0, 0))
        self.assertNotIn("batch_copies", preview)
        self.assertNotIn("selection", preview["media"][0]["copy_groups"][0])
        self.assert_problem("MEDIA", "freeze_allocation", dict(args, collection=False))
        self.assert_problem("MEDIA", "freeze_allocation", dict(args, media=media[:1] * 2))
        report = self.app.call("freeze_allocation", args)
        result = report["media"][0]
        for key in ("attachment_id", "destination_id", "used", "usable", "max_file", "packages"):
            self.assertEqual(preview["media"][0][key], result[key])
        self.assertEqual(result["destination_id"], disks[0]["id"])
        self.assertEqual(result["usable"], 32 * 1024**2 - 1024)
        self.assertEqual(result["max_file"], 10 * 1024**2)
        group = result["copy_groups"][0]
        self.assertTrue(group["copy_ready"])
        self.assertFalse(group["allocation_binding"]["execution_approved"])
        self.assertEqual(self.app.call("replicas"), [])
        # A changed marker invalidates the next fit. It never authorizes the first write.
        from archivist.destinations import MARKER

        (self.base / "left" / MARKER).write_bytes(b"replacement")
        self.assert_problem("DEST_CHANGED", "freeze_allocation", args)
        self.assertEqual(self.app.call("replicas"), [])

    def test_connected_fit_feeds_cli_batch_review_and_refuses_a_changed_attachment_or_archive(self):
        plan, _, roots = self.staged_pair()
        path = self.base / "disk"
        target = approved_call(self.app, "destination", dict(path=str(path), label="Copies"))
        args = dict(plan_id=plan["id"], media=[dict(destination_id=target["id"])], collection=True)
        report = self.app.call("freeze_allocation", args)
        copies = report["batch_copies"]
        self.assertEqual({item["bundle"] for item in copies}, set(map(str, roots)))
        self.assertEqual({item["destination"] for item in copies}, {target["id"]})
        filepath = self.base / "fit.json"
        filepath.write_bytes(canonical(report))
        from test_batches_v24 import BatchTests

        command = BatchTests.invoke(self, "batch", "plan", "--copies", str(filepath))
        self.assertEqual(command.returncode, 0, command.stderr)
        manifest = json.loads(command.stdout)["manifest"]
        filepath.write_bytes(canonical(dict(report, batch_copies=copies[:1])))
        shortened = BatchTests.invoke(self, "batch", "plan", "--copies", str(filepath))
        self.assertNotEqual(shortened.returncode, 0)
        self.assertIn("BATCH_ITEMS", shortened.stderr + shortened.stdout)
        self.assertEqual(
            [item["intent"]["selection"] for item in manifest["items"]],
            [copy["selection"] for copy in copies],
        )
        self.assert_problem("APPROVAL_REQUIRED", "batch_copy", dict(manifest=manifest))
        path = path.rename(self.base / "moved")
        approved_call(self.app, "destination", dict(path=str(path), label="Copies"))
        self.assert_problem("DEST_CHANGED", "batch_plan", dict(copies=copies))
        fresh = self.app.call("freeze_allocation", args)["batch_copies"]
        seal = roots[0] / "SHA256SUMS"
        shutil.copy2(seal.rename(self.base / "old-seal"), seal)
        self.assert_problem("ARCHIVE_SELECTION_CHANGED", "batch_plan", dict(copies=fresh))
        self.assertEqual(self.app.call("replicas"), [])
        roots[0].rename(self.base / "unplugged")
        incomplete = self.app.call("freeze_allocation", args)
        self.assertTrue(incomplete["unallocated"])
        self.assertEqual(incomplete["batch_copies"], [])
        self.assertTrue(incomplete["media"][0]["copy_groups"][0]["copy_ready"])

    def test_collection_references_bind_each_complete_source_group_and_deduplicate(self):
        plan, packages, roots = self.staged_pair()
        report = self.frozen(plan, collection=True)
        groups = report["media"][0]["copy_groups"]
        self.assertEqual(report["batch_copies"], [])
        self.assertEqual(len(groups), 2)
        self.assertEqual(
            {g["allocation_binding"]["source_bundle"] for g in groups}, set(map(str, roots))
        )
        self.assertTrue(all(g["copy_ready"] for g in groups))
        self.assertEqual(sum(g["selection"]["package_count"] for g in groups), len(packages))
        refs = {g["selection"]["selection_digest"] for g in groups}
        self.assertEqual(len(refs), 2)
        before = self.counts()
        again = self.frozen(plan, collection=True)
        self.assertEqual(before, self.counts())
        self.assertEqual(
            refs, {g["selection"]["selection_digest"] for g in again["media"][0]["copy_groups"]}
        )

    def test_replaced_archive_rolls_back_new_references_for_explicit_discovered_and_split_sets(
        self,
    ):
        plan, _, roots = self.staged_pair()
        original = selections.freeze_members
        for case, values in (
            ("explicit", {"bundle": str(roots[0])}),
            ("discovered", {}),
            ("collection", {"collection": True}),
        ):
            with self.subTest(case=case):
                before = self.counts()
                swapped = []

                def swap():
                    for root in roots:
                        path = root / "SHA256SUMS"
                        old = path.rename(self.base / (root.name + "-old-" + case))
                        shutil.copy2(old, path)
                        swapped.append(old)

                def replace_after_freeze(*args, **kwargs):
                    receipt = original(*args, **kwargs)
                    if not swapped:
                        external_change(swap)
                    return receipt

                with mock.patch.object(
                    selections, "freeze_members", side_effect=replace_after_freeze
                ):
                    with self.assertRaises(Problem) as stale:
                        self.frozen(plan, **values)
                self.assertTrue(swapped)
                self.assertEqual(stale.exception.code, "ARCHIVE_SELECTION_CHANGED")
                self.assertEqual(self.counts(), before)
        self.assertEqual(len(self.frozen(plan, collection=True)["media"][0]["copy_groups"]), 2)

    def synthetic_members(self, plan):
        with Store(self.workspace) as store:
            row = store.one("SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],))
            columns, template = tuple(row), list(row.values())
            ident = columns.index("id")

            def rows():
                for number in range(12000):
                    value = template.copy()
                    value[ident] = "synthetic-%06d" % number
                    yield value

            store.db.executemany(
                "INSERT INTO packages VALUES(" + ",".join("?" for _ in columns) + ")", rows()
            )
            store.commit()
            return [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM packages WHERE plan_id=? ORDER BY id", (plan["id"],)
                )
            ]

    def test_large_arbitrary_group_uses_rows_and_bounded_preview_without_client_id_limit(self):
        self.file("data", b"seed")
        plan = self.plan()
        ids = self.synthetic_members(plan)
        # The allocator output is modeled; persistence, digesting, closure,
        # receipt resolution and SQL membership all run against real SQLite.
        modeled = {
            "media": [
                {
                    "id": "Large bin",
                    "packages": ids,
                    "used": 12345,
                    "metadata_completeness": "complete",
                    "payload_package_ids": ids[1:],
                }
            ],
            "unallocated": [],
            "measurement": {"basis": "estimated"},
            "package_footprints": [{"package_id": ident} for ident in ids],
        }
        with mock.patch("archivist.allocation_freeze.planning.allocate_plan", return_value=modeled):
            report = self.frozen(plan)
        group = report["media"][0]
        self.assertEqual(group["packages_count"], len(ids))
        self.assertEqual(group["packages_omitted"], len(ids) - 100)
        self.assertEqual(len(group["packages"]), 100)
        self.assertEqual(len(group["payload_package_ids"]), 100)
        self.assertEqual(len(report["package_footprints"]), 100)
        self.assertLess(len(canonical(group["selection"])), 1024)
        self.assertEqual(self.counts(), (1, len(ids)))
        with Store(self.workspace) as store:
            receipt, resolved = selections.resolve(store, group["selection"], Progress())
        self.assertEqual(receipt, group["selection"])
        self.assertEqual(resolved, ids)

    def test_group_membership_and_saved_receipt_changes_fail_closed(self):
        self.file("data", b"contents")
        plan = self.plan()
        receipt = self.frozen(plan)["media"][0]["selection"]
        ident = receipt["criteria"]["selection_id"]
        with Store(self.workspace) as store:
            for sql, values, code in (
                (
                    "DELETE FROM frozen_selection_members WHERE selection_id=? AND package_id=(SELECT MIN(package_id) FROM frozen_selection_members WHERE selection_id=?)",
                    (ident, ident),
                    "SELECTION_CHANGED",
                ),
                (
                    "UPDATE frozen_selections SET receipt='{}' WHERE id=?",
                    (ident,),
                    "SELECTION_CHANGED",
                ),
                (
                    "UPDATE frozen_selections SET receipt=? WHERE id=?",
                    (" " * (selections.MAX_BYTES + 1), ident),
                    "SELECTION_REFERENCE",
                ),
                (
                    "UPDATE frozen_selections SET receipt='[' WHERE id=?",
                    (ident,),
                    "SELECTION_REFERENCE",
                ),
                (
                    "UPDATE frozen_selections SET plan_fingerprint=? WHERE id=?",
                    ("f" * 64, ident),
                    "SELECTION_PLAN",
                ),
            ):
                with self.subTest(sql=sql):
                    store.db.execute("SAVEPOINT altered")
                    store.db.execute(sql, values)
                    with self.assertRaises(Problem) as changed:
                        selections.resolve(store, receipt, Progress())
                    self.assertEqual(changed.exception.code, code)
                    store.db.execute("ROLLBACK TO altered")
                    store.db.execute("RELEASE altered")
        self.assert_problem(
            "SELECTION_REFERENCE",
            "package_selection",
            {"plan_id": plan["id"], "criteria": {"selection_id": "missing"}},
        )
        self.assert_problem(
            "SELECTION_CRITERIA",
            "package_selection",
            {"plan_id": plan["id"], "criteria": {"selection_id": ident, "kind": "data"}},
        )

    def test_incomplete_group_is_never_broadened_after_capacity_planning(self):
        self.file("data", b"contents")
        plan = self.plan()
        with Store(self.workspace) as store:
            ident = store.one(
                "SELECT id FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],)
            )["id"]
            for ids, code in (
                ([ident], "SELECTION_CLOSURE"),
                ([ident, ident], "SELECTION_MEMBERS"),
                (["unknown"], "SELECTION_MEMBERS"),
            ):
                with self.subTest(ids=ids), self.assertRaises(Problem) as rejected:
                    selections.freeze_members(store, plan["id"], ids, Progress())
                self.assertEqual(rejected.exception.code, code)
            store.db.rollback()
        self.assertEqual(self.counts(), (0, 0))

    def test_failure_after_first_group_rolls_back_all_new_references(self):
        plan, _, _ = self.staged_pair()
        original = selections.freeze_members
        count = 0

        def fail_second(*args):
            nonlocal count
            count += 1
            if count == 2:
                raise Problem("CANCELLED", "Cancellation fixture between groups")
            return original(*args)

        with mock.patch(
            "archivist.allocation_freeze.selections.freeze_members", side_effect=fail_second
        ):
            self.assert_problem(
                "CANCELLED",
                "freeze_allocation",
                {"plan_id": plan["id"], "media": self.media, "collection": True},
            )
        self.assertEqual(count, 2)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(len(self.frozen(plan, collection=True)["media"][0]["copy_groups"]), 2)

    def test_empty_bin_has_no_receipt_and_cli_explicit_flag_uses_shared_service(self):
        self.file("data", b"contents")
        plan = self.plan()
        report = self.app.call(
            "freeze_allocation",
            {"plan_id": plan["id"], "media": [{"id": "Too small", "capacity": 1}]},
        )
        self.assertEqual(report["media"][0]["selection_state"], "EMPTY")
        self.assertNotIn("selection", report["media"][0])
        self.assertEqual(self.counts(), (0, 0))
        media_path = self.base / "media.json"
        media_path.write_text(json.dumps(self.media), encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--yes",
                "--workspace",
                str(self.workspace),
                "--json",
                "--quiet",
                "allocate",
                plan["id"],
                "--media",
                str(media_path),
                "--freeze-selections",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["format"], "ArchivistFrozenAllocation/1")
        self.assertEqual(self.counts()[0], 1)

    def test_queue_freezes_bundle_path_and_retains_receipt_without_payload_authority(self):
        from archivist.jobs import Coordinator, Journal

        self.file("data", b"contents")
        plan = self.plan()
        built = self.build(plan)
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit(
                "freeze_allocation",
                {"plan_id": plan["id"], "media": self.media, "bundle": built["path"]},
            )
            coordinator.items[ident]["future"].result(timeout=20)
            row = Journal(self.workspace).show(ident)
            self.assertEqual(row["state"], "COMPLETE", row.get("error"))
            self.assertEqual(row["arguments"]["bundle"], str(Path(built["path"]).resolve()))
            self.assertTrue(row["result"]["media"][0]["copy_ready"])
            self.assertFalse(row["result"]["media"][0]["allocation_binding"]["execution_approved"])
        finally:
            coordinator.close()
