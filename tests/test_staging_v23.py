"""Retained multi-disk staging with current identity and shared-space accounting."""

import json
import sqlite3
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change
from receipt_helpers import interrupt_write
from archivist import build_service, staging
from archivist.store import Store
from archivist.util import Problem


class StagingPoolTests(Fixture):
    def test_hundreds_of_staging_paths_preserve_both_overlap_directions_and_aliases(self):
        paths = [dict(root=str(self.base / f"disk-{i}" / "stage")) for i in range(500)]
        staging._check_roots(paths)
        for tail in (
            paths[10],
            dict(root=str(self.base / "disk-15")),
            dict(root=str(self.base / "disk-25" / "stage" / "nested")),
        ):
            with self.assertRaises(Problem) as caught:
                staging._check_roots(paths + [tail])
            self.assertEqual(caught.exception.code, "STAGING_OVERLAP")
        with mock.patch.object(staging.recovery, "native_path_identity", return_value=(1, 2, 3)):
            with self.assertRaises(Problem):
                staging._check_roots(paths[:2])

    def test_plan_review_keeps_hundreds_of_media_in_one_selection(self):
        from archivist import review

        self.file("small")
        plan = self.plan()
        media = [dict(id=f"item-{i}", capacity=10**9, reserve=0, occupied=0) for i in range(300)]
        with Store(self.workspace) as store:
            result = review.plan_review(store, plan["id"], media=media)
        self.assertEqual(len(result["media"]), 300)

    def test_release_checks_all_claims_before_changing_any(self):
        ids = [str(i) for i in range(1001)]
        store = mock.Mock()
        store.one.side_effect = lambda sql, args: {
            "state": "BUILDING" if args[0] == ids[-1] else "FAILED"
        }
        with self.assertRaises(Problem):
            staging.release_reservations(store, ids)
        store.db.execute.assert_not_called()
        store.one.side_effect = None
        store.one.return_value = {"state": "FAILED"}
        result = staging.release_reservations(store, ids)
        self.assertEqual(result["released"], ids)
        self.assertFalse(result["files_deleted"])
        self.assertEqual(store.db.execute.call_count, len(ids))

    def completed_single_disk_pool(self):
        plan, pool, disks = self.plan_and_pool()
        approved_call(self.app, "destination", {"path": disks[0]["path"], "label": "Single stage"})
        pool = self.app.call(
            "staging_pool_save",
            {
                "pool_id": pool["id"],
                "expected_revision": pool["revision"],
                "label": "Single stage",
                "members": [{"destination_id": disks[0]["id"]}],
            },
        )
        args = {"pool_id": pool["id"], "plan_id": plan["id"]}
        review = self.app.call("preflight_staging_build", args)
        result = self.app.call("staging_build", {**args, "approval": review["approval"]})
        return plan, pool, args, result

    def test_edit_rechecks_earlier_media_after_inspecting_the_whole_pool(self):
        _, pool, disks = self.plan_and_pool()
        marker = Path(disks[0]["path"]) / staging.destinations.MARKER
        original = staging._check_roots

        def change_attachment(members):
            original(members)
            external_change(lambda: marker.write_bytes(marker.read_bytes() + b" "))

        args = {
            "pool_id": pool["id"],
            "expected_revision": pool["revision"],
            "label": "New label",
            "members": [{"destination_id": d["id"]} for d in disks],
        }
        with mock.patch.object(staging, "_check_roots", change_attachment):
            self.assert_problem("DEST_CHANGED", "staging_pool_save", args)
        with Store(self.workspace) as store:
            self.assertEqual(staging.get_pool(store, pool["id"]), pool)

    def test_edit_cannot_move_a_pending_claim_to_another_domain_at_the_same_path(self):
        _, pool, _, _ = self.completed_single_disk_pool()
        with Store(self.workspace) as store:
            store.db.execute("UPDATE staging_reservations SET state='FAILED'")
            store.commit()
        args = {
            "pool_id": pool["id"],
            "expected_revision": pool["revision"],
            "label": "New pool",
            "members": [{"destination_id": pool["members"][0]["volume_id"]}],
        }
        with mock.patch.object(staging, "capacity_domain", return_value="changed"):
            self.assert_problem("STAGING_RESERVED", "staging_pool_save", args)
        with Store(self.workspace) as store:
            self.assertEqual(staging.get_pool(store, pool["id"]), pool)

    def test_stop_during_quota_walk_never_turns_a_member_into_an_offline_disk(self):
        _, pool, _ = self.plan_and_pool()
        with Store(self.workspace) as store:
            for code in ("CANCELLED", "PAUSED"):
                with mock.patch.object(
                    staging.destinations, "tree_size", side_effect=Problem(code, "fixture")
                ), self.assertRaises(Problem) as caught:
                    staging._members(store, pool, "other", staging.Progress())
                self.assertEqual(caught.exception.code, code)

    def test_cancelled_renewal_preserves_original_claims_until_placements_are_pinned(self):
        _, _, args, _ = self.completed_single_disk_pool()
        review = self.app.call("preflight_staging_build", args)
        before = self.app.call("staging_reservations")
        interrupt_write(
            self,
            "staging_build",
            {**args, "approval": review["approval"]},
            "UPDATE staging_reservations SET id=",
            "CANCELLED",
        )
        self.assertEqual(self.app.call("staging_reservations"), before)

    def test_failed_receipt_cannot_partially_verify_a_staging_set(self):
        _, _, args, result = self.completed_single_disk_pool()
        archive = Path(result["sets"][0]["path"]) / "ARCHIVE.json"
        original = archive.read_bytes()
        operation = Store.operation
        review = self.app.call("preflight_staging_build", args)

        def fail_second(store, kind, arguments):
            ident = operation(store, kind, arguments)
            store.db.execute(
                "CREATE TEMP TRIGGER fail_second BEFORE UPDATE OF state ON staging_reservations "
                "WHEN NEW.state='VERIFIED' AND EXISTS "
                "(SELECT 1 FROM staging_reservations WHERE state='VERIFIED') "
                "BEGIN SELECT RAISE(ABORT, 'lost set receipt'); END"
            )
            return ident

        with mock.patch.object(Store, "operation", fail_second), self.assertRaisesRegex(
            sqlite3.IntegrityError, "lost set receipt"
        ):
            self.app.call("staging_build", {**args, "approval": review["approval"]})
        claims = self.app.call("staging_reservations")
        self.assertGreater(len(claims), 1)
        self.assertEqual({r["state"] for r in claims}, {"FAILED"})
        retry = self.app.call("preflight_staging_build", args)
        result = self.app.call("staging_build", {**args, "approval": retry["approval"]})
        self.assertEqual(result["sets"][0]["state"], "VERIFIED_EXISTING")
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual({r["state"] for r in self.app.call("staging_reservations")}, {"VERIFIED"})

    def test_existing_packages_cannot_claim_a_different_preservation_profile(self):
        _, _, args, result = self.completed_single_disk_pool()
        original = (Path(result["sets"][0]["path"]) / "ARCHIVE.json").read_bytes()
        self.assert_problem(
            "RESUME_OPTIONS",
            "preflight_staging_build",
            {**args, "preservation": "posix-user-xattrs-v1"},
        )
        self.assertEqual(original, (Path(result["sets"][0]["path"]) / "ARCHIVE.json").read_bytes())

    def test_subset_reverification_does_not_complete_unselected_reservations(self):
        plan, _, args, _ = self.completed_single_disk_pool()
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        selected = next(p for p in packages if p["kind"] == "data")
        other_ids = {p["id"] for p in packages if p["snapshot_id"] != selected["snapshot_id"]}
        # A crash may leave committed reservation intent before any worker runs.
        with Store(self.workspace) as store:
            store.db.execute("UPDATE staging_reservations SET state='RESERVED'")
            store.commit()
        before = {
            r["id"]: r
            for r in self.app.call("staging_reservations")
            if r["package_id"] in other_ids
        }
        args = {**args, "packages": [selected["id"]]}
        review = self.app.call("preflight_staging_build", args)
        self.app.call("staging_build", {**args, "approval": review["approval"]})
        after = {
            r["id"]: r
            for r in self.app.call("staging_reservations")
            if r["package_id"] in other_ids
        }
        self.assertTrue(before)
        self.assertEqual(before, after)

    def test_subset_failure_does_not_change_unselected_reservations(self):
        plan, _, args, _ = self.completed_single_disk_pool()
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        selected = next(p for p in packages if p["kind"] == "data")
        other_ids = {p["id"] for p in packages if p["snapshot_id"] != selected["snapshot_id"]}
        with Store(self.workspace) as store:
            store.db.execute("UPDATE staging_reservations SET state='RESERVED'")
            store.commit()
        before = {
            r["id"]: r
            for r in self.app.call("staging_reservations")
            if r["package_id"] in other_ids
        }
        args = {**args, "packages": [selected["id"]]}
        review = self.app.call("preflight_staging_build", args)
        with mock.patch.object(
            staging.recovery, "run", side_effect=Problem("CANCELLED", "fixture")
        ):
            self.assert_problem(
                "CANCELLED", "staging_build", {**args, "approval": review["approval"]}
            )
        after = {
            r["id"]: r
            for r in self.app.call("staging_reservations")
            if r["package_id"] in other_ids
        }
        self.assertEqual(before, after)

    def plan_and_pool(self):
        self.file("first.txt", b"a" * 100000)
        first = self.scan()
        root = self.base / "source-two"
        root.mkdir()
        (root / "second.txt").write_bytes(b"b" * 100000)
        second = approved_call(self.app, "scan", {"root": str(root), "backend": "filesystem"})
        plan = approved_call(
            self.app,
            "plan",
            {
                "snapshots": [first["snapshot_id"], second["snapshot_id"]],
                "policy": {"minimum": 0, "target": 2000000, "maximum": 4000000, "codec": "none"},
            },
        )
        disks = [
            approved_call(self.app, "destination", {"path": str(self.base / name), "label": name})
            for name in ("disk-a", "disk-b")
        ]
        pool = self.app.call(
            "staging_pool_save",
            {"label": "Working disks", "members": [{"destination_id": d["id"]} for d in disks]},
        )
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        one = next(p["id"] for p in packages if p["kind"] == "data")
        quote = self.app.call(
            "staging_allocate", {"pool_id": pool["id"], "plan_id": plan["id"], "packages": [one]}
        )
        cap = quote["placements"][0]["used"] + 8192
        for disk in disks:
            approved_call(
                self.app,
                "destination",
                {"path": disk["path"], "label": disk["label"], "capacity": cap},
            )
        return plan, pool, disks

    @staticmethod
    def distinct_domains(report):
        """Model distinct attached filesystems; all payload I/O is real temp-disk I/O."""
        return "disk-a" if "disk-a" in report["requested_path"] else "disk-b"

    def test_real_same_filesystem_paths_do_not_multiply_capacity(self):
        plan, pool, _ = self.plan_and_pool()
        report = self.app.call("staging_allocate", {"pool_id": pool["id"], "plan_id": plan["id"]})
        self.assertTrue(report["unallocated"])
        self.assertEqual(len(report["remaining_by_capacity_domain"]), 1)

    def test_unavailable_pool_during_recheck_is_distinct_from_full_storage(self):
        plan, pool, _ = self.plan_and_pool()
        args = dict(pool_id=pool["id"], plan_id=plan["id"])
        args["packages"] = self.app.call("staging_allocate", args)["placements"][0]["packages"]
        review = self.app.call("preflight_staging_build", args)
        missing = Problem("STORAGE_POOL_UNKNOWN", "Fixture", issues=["no observation"])
        with mock.patch.object(staging, "capacity_domain", side_effect=missing):
            error = self.assert_problem(
                "STAGING_CAPACITY", "staging_build", dict(args, approval=review["approval"])
            )
        self.assertIn("STORAGE_POOL_UNKNOWN", str(error))
        self.assertEqual(len(error.detail["offline"]), 2)
        for member in error.detail["offline"]:
            self.assertEqual(member["error"], missing.record())
        self.assertEqual(self.app.call("staging_reservations"), [])
        retried = self.app.call("preflight_staging_build", args)
        self.assertEqual(retried["unallocated"], [])

    def test_staging_prices_inflight_project_writes_once_across_aliases(self):
        from archivist import workspace_budget

        # The free-space value below is synthetic. Pair it with private claims
        # so real exports on the same filesystem cannot move its one-byte boundary.
        isolated = mock.patch.object(workspace_budget, "disk_claims", workspace_budget.Capacity())
        isolated.start()
        self.addCleanup(isolated.stop)
        plan, pool, _ = self.plan_and_pool()
        args = dict(pool_id=pool["id"], plan_id=plan["id"])
        selection = self.app.call("staging_allocate", args)["placements"][0]["packages"]
        args["packages"] = selection
        initial = self.app.call("preflight_staging_build", args)
        needed = initial["placements"][0]["used"]
        domain = initial["placements"][0]["capacity_domain"]
        inspect = staging.storage_capabilities.inspect_path

        def report(*args, **kwargs):
            return dict(inspect(*args, **kwargs), free_bytes=needed + 1000)

        with mock.patch.object(
            staging.storage_capabilities, "inspect_path", report
        ), workspace_budget.disk_claims.claim(domain) as pending:
            self.assertTrue(pending.resize(1001, needed + 1000))
            error = self.assert_problem("STAGING_CAPACITY", "preflight_staging_build", args)
            self.assertEqual(error.detail["offline"], [])
            self.assertIn("free space", str(error))
            self.assertTrue(pending.resize(1000, needed + 1000))
            result = self.app.call("staging_allocate", args)
            self.assertEqual(result["remaining_by_capacity_domain"], {domain: 0})
            self.assertFalse(result["unallocated"])
        self.assertEqual(
            self.app.call("preflight_staging_build", args)["approval"], initial["approval"]
        )

    def test_copy_and_connected_fit_share_staging_and_pending_write_claims(self):
        from archivist import workspace_budget

        plan, pool, _ = self.plan_and_pool()
        args = dict(plan_id=plan["id"], pool_id=pool["id"])
        group = self.app.call("staging_allocate", args)["placements"][0]
        with mock.patch.object(build_service, "build", side_effect=Problem("CANCELLED", "stop")):
            self.assert_approved_problem(
                "CANCELLED", "staging_build", dict(args, packages=group["packages"])
            )
        held = self.app.call("staging_reservations")
        reserved = sum(row["bytes"] for row in held)
        self.assertGreater(reserved, 0)
        bundle = self.build(plan)["path"]
        dest = approved_call(
            self.app, "destination", dict(path=str(self.base / "final"), label="Final", reserve=137)
        )
        copy = dict(bundle=bundle, destination=dest["id"])
        fit = dict(plan_id=plan["id"], collection=True, media=[dict(destination_id=dest["id"])])
        before = self.app.call("preflight_copy", copy)
        required = before["estimated_additional_bytes"]
        free = reserved + required + 137 + 500
        inspect = staging.storage_capabilities.inspect_path

        def limited(path, role="source", **kwargs):
            report = inspect(path, role, **kwargs)
            return dict(report, free_bytes=free) if role == "destination" else report

        ledger = workspace_budget.Capacity()
        with mock.patch.object(workspace_budget, "disk_claims", ledger), mock.patch.object(
            staging.storage_capabilities, "inspect_path", limited
        ), ledger.claim(group["capacity_domain"]) as pending:
            self.assertTrue(pending.resize(500, free))
            exact = self.app.call("preflight_copy", copy)
            self.assertEqual(exact["observed_free_bytes"], required)
            self.assertEqual(exact["staging_reserved_bytes"], reserved)
            self.assertEqual(exact["pending_write_bytes"], 500)
            self.assertEqual(
                self.app.call("freeze_allocation", fit)["media"][0]["usable"], required
            )
            manifest = self.app.call("batch_plan", {"copies": [copy]})["manifest"]
            self.assertEqual(
                self.app.call("preflight_batch_copy", dict(manifest=manifest))["ready"], 1
            )
            self.assertTrue(pending.resize(501, free))
            failure = self.assert_problem(
                "DEST_SPACE", "copy", dict(copy, approval=before["approval"])
            )
            self.assertEqual(failure.detail["free"], required - 1)
            self.assertEqual(failure.detail["observed_shortfall_bytes"], 1)
            self.assertEqual(failure.detail["configured_shortfall_bytes"], 0)
            self.assertEqual(failure.detail["staging_reserved_bytes"], reserved)
            self.assertEqual(failure.detail["pending_write_bytes"], 501)
            self.assertIn("short by 1 B.", str(failure))
            self.assertEqual(
                self.app.call("preflight_batch_copy", dict(manifest=manifest))["waiting"], 1
            )
            self.assertEqual(
                self.app.call("freeze_allocation", fit)["media"][0]["usable"], required - 1
            )
            self.assertEqual(self.app.call("replicas"), [])
            self.app.call("staging_release", dict(reservation_ids=[row["id"] for row in held]))
            self.assertEqual(
                self.app.call("preflight_copy", copy)["observed_free_bytes"],
                required + reserved - 1,
            )

    def test_other_plan_reservations_do_not_overflow_sqlite_sum(self):
        plan, pool, _ = self.plan_and_pool()
        args = dict(pool_id=pool["id"], plan_id=plan["id"])
        selected = self.app.call("staging_allocate", args)["placements"][0]["packages"]
        with mock.patch.object(build_service, "build", side_effect=Problem("CANCELLED", "stop")):
            self.assert_approved_problem(
                "CANCELLED", "staging_build", dict(args, packages=selected)
            )
        with Store(self.workspace) as store:
            count = store.db.execute("UPDATE staging_reservations SET bytes=?", (2**62,)).rowcount
            self.assertGreaterEqual(count, 2)
            store.commit()
            from archivist.progress import Progress

            available, _, remaining = staging._members(store, pool, "other", Progress())
            self.assertEqual(list(remaining.values()), [0])
            self.assertEqual(available[0]["other_reservations"], count * 2**62)

    def test_interrupted_subset_keeps_its_space_across_same_filesystem_aliases(self):
        plan, pool, _ = self.plan_and_pool()
        first, other = [
            p["id"]
            for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if p["kind"] == "data"
        ]
        args = {"pool_id": pool["id"], "plan_id": plan["id"], "packages": [first]}
        sibling = {**args, "packages": [other]}
        self.assertFalse(self.app.call("staging_allocate", sibling)["unallocated"])
        review = self.app.call("preflight_staging_build", args)
        with mock.patch.object(build_service, "build", side_effect=Problem("CANCELLED", "stop")):
            self.assert_problem(
                "CANCELLED", "staging_build", {**args, "approval": review["approval"]}
            )
        held = self.app.call("staging_reservations")
        self.assertEqual({row["state"] for row in held}, {"FAILED"})
        expected = sum(row["bytes"] for row in held)
        self.assertEqual(expected, review["placements"][0]["used"])
        for state in ("RESERVED", "BUILDING", "FAILED"):
            with self.subTest(state=state):
                with Store(self.workspace) as store:
                    store.db.execute("UPDATE staging_reservations SET state=?", (state,))
                    store.commit()
                blocked = self.app.call("staging_allocate", sibling)
                self.assertIn(other, blocked["unallocated"])
                self.assertEqual(blocked["retained_plan_reservation_bytes"], expected)
                self.assert_problem("STAGING_CAPACITY", "preflight_staging_build", sibling)
                retry = self.app.call("preflight_staging_build", args)
                self.assertEqual(retry["approval"], review["approval"])
                self.assertEqual(retry["retained_plan_reservation_bytes"], 0)
                self.assertEqual(
                    retry["remaining_by_capacity_domain"], review["remaining_by_capacity_domain"]
                )
        self.assertEqual(self.app.call("staging_reservations"), held)
        self.app.call("staging_release", {"reservation_ids": [row["id"] for row in held]})
        freed = self.app.call("staging_allocate", sibling)
        self.assertFalse(freed["unallocated"])
        self.assertEqual(freed["retained_plan_reservation_bytes"], 0)

    def test_pinned_set_retries_at_exact_capacity_with_a_single_set_allowance(self):
        plan, pool, disks = self.plan_and_pool()
        args = {"pool_id": pool["id"], "plan_id": plan["id"]}

        def capacity(disk, limit):
            approved_call(
                self.app,
                "destination",
                {"path": disk["path"], "label": disk["label"], "capacity": limit},
            )

        for disk in disks:
            capacity(disk, None)
        initial = self.app.call("staging_allocate", args)
        self.assertFalse(initial["unallocated"])
        self.assertEqual(len(initial["placements"]), 1)
        amount = initial["placements"][0]["used"]
        for disk in disks:
            occupied = staging.destinations.tree_size(Path(disk["path"]))
            capacity(disk, occupied + amount)
        review = self.app.call("preflight_staging_build", args)
        self.assertEqual(list(review["remaining_by_capacity_domain"].values()), [0])
        with mock.patch.object(build_service, "build", side_effect=Problem("CANCELLED", "stop")):
            self.assert_problem(
                "CANCELLED", "staging_build", {**args, "approval": review["approval"]}
            )
        held = self.app.call("staging_reservations")
        self.assertEqual(sum(row["bytes"] for row in held), amount)
        retry = self.app.call("preflight_staging_build", args)
        self.assertEqual(retry["retained_plan_reservation_bytes"], 0)
        self.assertEqual(retry["approval"], review["approval"])
        self.assertEqual(list(retry["remaining_by_capacity_domain"].values()), [0])

    def test_other_pool_reservations_count_even_for_the_same_plan(self):
        plan, pool, disks = self.plan_and_pool()
        other = self.app.call(
            "staging_pool_save",
            {
                "label": "Independent placement",
                "members": [{"destination_id": disks[0]["id"], "subdir": "Other-staging"}],
            },
        )
        package = next(
            p["id"]
            for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if p["kind"] == "data"
        )
        args = {"pool_id": pool["id"], "plan_id": plan["id"], "packages": [package]}
        before = self.app.call("staging_allocate", args)
        self.assertFalse(before["unallocated"])
        with Store(self.workspace) as store:
            store.db.execute(
                "INSERT INTO staging_reservations VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    "reserve-other-pool",
                    other["id"],
                    disks[0]["id"],
                    plan["id"],
                    package,
                    before["placements"][0]["used"],
                    "RESERVED",
                    "now",
                    "now",
                    "{}",
                ),
            )
            store.commit()
        after = self.app.call("staging_allocate", args)
        self.assertTrue(after["unallocated"])

    def test_explicit_placement_binds_approval_and_follows_the_whole_group(self):
        with mock.patch.object(staging, "capacity_domain", self.distinct_domains):
            plan, pool, disks = self.plan_and_pool()
            args = {"pool_id": pool["id"], "plan_id": plan["id"]}
            data = self.app.call("packages", dict(plan_id=plan["id"], kind="data"))["packages"]
            first, second = [row["id"] for row in data]
            a, b = [disk["id"] for disk in disks]
            for invalid in ("bad", [[first]], [[first, "missing"]], [[first, a], [first, b]]):
                self.assert_problem(
                    "STAGING_ASSIGNMENT", "staging_allocate", dict(args, assignments=invalid)
                )
            forced = dict(args, assignments=[[first, b], [second, b]])
            self.assertTrue(self.app.call("staging_allocate", forced)["unallocated"])
            self.assert_problem("STAGING_CAPACITY", "preflight_staging_build", forced)
            original = self.app.call("preflight_staging_build", args)
            pins = dict(args, assignments=[[first, b]])
            explanation = self.app.describe_operation("staging_build", pins)
            self.assertTrue(explanation["command"]["copyable"], explanation["blockers"])
            intent = explanation["command"]["decoded_intent"]
            self.assertEqual(intent["arguments"]["assignments"], pins["assignments"])
            review = self.app.call("preflight_staging_build", pins)
            placed = {row["volume_id"]: row["packages"] for row in review["placements"]}
            self.assertIn(first, placed[b])
            self.assertIn(second, placed[a])
            self.assertEqual(len(placed[b]), 2)  # Includes the source's directory metadata.
            self.assert_problem(
                "APPROVAL", "staging_build", dict(pins, approval=original["approval"])
            )
            self.assertEqual(self.app.call("staging_reservations"), [])
            built = self.app.call("staging_build", dict(pins, approval=review["approval"]))
            self.assertEqual(built["state"], "VERIFIED")
            self.assert_problem(
                "STAGING_RESERVATION", "staging_allocate", dict(args, assignments=[[first, a]])
            )

    def test_two_capacity_domains_build_and_independently_verify_complete_sets(self):
        with mock.patch.object(staging, "capacity_domain", self.distinct_domains):
            plan, pool, _ = self.plan_and_pool()
            args = {"pool_id": pool["id"], "plan_id": plan["id"]}
            review = self.app.call("preflight_staging_build", args)
            self.assertEqual(len(review["placements"]), 2)
            result = self.app.call("staging_build", {**args, "approval": review["approval"]})
            self.assertEqual(result["state"], "VERIFIED")
            self.assertEqual(len(result["sets"]), 2)
            for item in result["sets"]:
                checked = self.app.call("verify", {"bundle": item["path"]})
                self.assertEqual(checked["state"], "CONTENTS_VERIFIED")
            self.assertEqual(
                {r["state"] for r in self.app.call("staging_reservations")}, {"VERIFIED"}
            )
            self.assertEqual(len(self.app.call("artifact_locations", {"plan_id": plan["id"]})), 4)
            # Verified stages remain usable when the original disks are removed.
            self.source.rename(self.base / "offline-first")
            (self.base / "source-two").rename(self.base / "offline-second")
            review = self.app.call("preflight_staging_build", args)
            self.assertTrue(all(not row["build_packages"] for row in review["placements"]))
            again = self.app.call("staging_build", {**args, "approval": review["approval"]})
            self.assertEqual(again["state"], "VERIFIED")

    def test_interruption_keeps_pins_and_resumes_without_overwriting_verified_bytes(self):
        with mock.patch.object(staging, "capacity_domain", self.distinct_domains):
            plan, pool, _ = self.plan_and_pool()
            args = {"pool_id": pool["id"], "plan_id": plan["id"]}
            review = self.app.call("preflight_staging_build", args)
            original = build_service.build
            count = [0]

            def interrupt(store, progress, **kw):
                count[0] += 1
                if count[0] == 2:
                    raise Problem("CANCELLED", "Injected interruption before second disk")
                return original(store, progress, **kw)

            with mock.patch.object(build_service, "build", interrupt):
                self.assert_problem(
                    "CANCELLED", "staging_build", {**args, "approval": review["approval"]}
                )
            before = self.app.call("staging_reservations")
            self.assertEqual({r["state"] for r in before}, {"VERIFIED", "FAILED"})
            fresh = self.app.call("preflight_staging_build", args)
            self.assertEqual(
                [(r["volume_id"], r["packages"]) for r in fresh["placements"]],
                [(r["volume_id"], r["packages"]) for r in review["placements"]],
            )
            finished = self.app.call("staging_build", {**args, "approval": fresh["approval"]})
            self.assertEqual(finished["state"], "VERIFIED")
            current = self.app.call("staging_reservations")
            self.assertEqual(len(before), len(current))
            stale = next(row["id"] for row in before if row["state"] == "FAILED")
            self.assert_problem(
                "STAGING_RESERVATION",
                "staging_release",
                {"reservation_ids": [next(r["id"] for r in current if r["id"] != stale), stale]},
            )
            self.assertEqual(self.app.call("staging_reservations"), current)
            self.assertTrue({r["id"] for r in current}.isdisjoint(r["id"] for r in before))

    def test_changed_pool_revision_refuses_old_build_approval(self):
        with mock.patch.object(staging, "capacity_domain", self.distinct_domains):
            plan, pool, disks = self.plan_and_pool()
            args = {"pool_id": pool["id"], "plan_id": plan["id"]}
            review = self.app.call("preflight_staging_build", args)
            self.app.call(
                "staging_pool_save",
                {
                    "pool_id": pool["id"],
                    "expected_revision": pool["revision"],
                    "label": "Changed",
                    "members": [{"destination_id": d["id"]} for d in disks],
                },
            )
            self.assert_problem(
                "APPROVAL", "staging_build", {**args, "approval": review["approval"]}
            )
            self.assertTrue(
                all(not (Path(d["path"]) / "Archivist-staging").exists() for d in disks)
            )

    def test_staging_metadata_changes_are_atomic_with_operation_receipts(self):
        _, pool, _, _ = self.completed_single_disk_pool()
        claims = self.app.call("staging_reservations")
        self.assertGreater(len(claims), 1)
        edit = dict(
            pool_id=pool["id"],
            expected_revision=pool["revision"],
            members=[{"destination_id": row["volume_id"]} for row in pool["members"]],
            label="Changed name",
        )
        release = dict(reservation_ids=[row["id"] for row in claims])
        for action, args, statement in (
            ("staging_pool_save", edit, "INSERT INTO staging_pools"),
            ("staging_release", release, "UPDATE staging_reservations"),
        ):
            for state in ("FAILED", "CANCELLED", "PAUSED"):
                with self.subTest(action=action, state=state):
                    interrupt_write(self, action, args, statement, state)
                    with Store(self.workspace) as store:
                        self.assertEqual(staging.get_pool(store, pool["id"]), pool)
                        self.assertEqual(staging.reservations(store), claims)

    def test_release_changes_reservations_only_and_requires_valid_state(self):
        with mock.patch.object(staging, "capacity_domain", self.distinct_domains):
            plan, pool, _ = self.plan_and_pool()
            args = {"pool_id": pool["id"], "plan_id": plan["id"]}
            review = self.app.call("preflight_staging_build", args)
            result = self.app.call("staging_build", {**args, "approval": review["approval"]})
            roots = [Path(item["path"]) for item in result["sets"]]
            hashes = [json.loads((root / "ARCHIVE.json").read_text()) for root in roots]
            ids = [r["id"] for r in self.app.call("staging_reservations")]
            released = self.app.call("staging_release", {"reservation_ids": ids})
            self.assertFalse(released["files_deleted"])
            self.assertEqual(
                hashes, [json.loads((root / "ARCHIVE.json").read_text()) for root in roots]
            )
