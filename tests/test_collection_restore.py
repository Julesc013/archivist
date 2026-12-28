"""Owned multi-set restore, missing media and actual interruption boundaries."""

import contextlib
import faulthandler
import io
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_call, reviewed_app
from archivist import catalogue_format, cli, recovery, collection_restore
from archivist.progress import Progress
from archivist.jobs import Coordinator
from archivist.util import Problem, hash_file


class CollectionRestoreTests(Fixture):
    def test_review_accounts_for_more_than_a_thousand_offline_roots(self):
        self.prepare_sets()
        absent = [str(self.base / f"absent-{i}") for i in range(1001)]
        review = self.app.call(
            "preflight_collection_restore",
            {"bundles": absent + [str(self.sets[0])], "output": str(self.output)},
        )
        self.assertEqual(review["offline_roots"], absent)
        self.assertFalse(review["can_complete"])
        self.assertFalse(self.output.exists())

    def test_zero_space_preflight_refuses_before_session_creation(self):
        self.prepare_sets()
        usage = shutil.disk_usage(self.base)
        with mock.patch.object(
            collection_restore.shutil, "disk_usage", return_value=usage._replace(free=0)
        ):
            with self.assertRaises(Problem) as error:
                self.app.call(
                    "preflight_collection_restore",
                    {
                        "bundles": [str(root) for root in self.sets],
                        "output": str(self.output),
                    },
                )
        self.assertEqual(error.exception.code, "RESTORE_SPACE")
        self.assertFalse(error.exception.detail["capacity_ready"])
        self.assertTrue(error.exception.detail["coverage_complete"])
        self.assertGreater(error.exception.detail["capacity"]["required_now_bytes"], 0)
        self.assertFalse(list(self.base.glob(".restored.archivist-restore-*")))
        self.assertFalse(self.output.exists())

    def test_review_distinguishes_unknown_future_coverage_from_available_capacity(self):
        self.prepare_sets()
        review = self.app.call(
            "preflight_collection_restore",
            {
                "bundles": [str(self.sets[0])],
                "output": str(self.output),
            },
        )
        self.assertFalse(review["coverage_complete"])
        self.assertTrue(review["capacity_ready"])
        self.assertFalse(review["can_complete"])
        self.assertFalse(review["capacity"]["future_coverage_bytes_known"])
        self.assertEqual(review["capacity"]["verified_reusable_bytes"], 0)
        self.assertEqual(
            review["capacity"]["available_expanded_bytes_to_write"], len(b"source one")
        )

    def test_resume_capacity_credits_only_freshly_verified_existing_bytes(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        self.sets[0].rename(self.base / "detached-first-set")
        args = {"bundles": [str(self.sets[1])], "session": waiting["session"]}
        review = self.app.call("preflight_collection_restore", args)
        capacity = review["capacity"]
        self.assertTrue(review["coverage_complete"])
        self.assertEqual(capacity["verified_reusable_bytes"], len(b"source one"))
        self.assertEqual(capacity["available_expanded_bytes_to_write"], len(b"source two"))
        self.assertEqual(capacity["remaining_known_expanded_bytes"], len(b"source two"))
        self.assertGreater(capacity["manifest_cache_bytes"], 0)
        self.assertGreater(capacity["session_state_allowance_bytes"], 0)
        file = next((Path(waiting["session"]) / "data").rglob("one.txt"))
        file.write_bytes(b"corrupted!")
        with self.assertRaises(Problem) as error:
            self.app.call("preflight_collection_restore", args)
        self.assertEqual(error.exception.code, "RESTORE_MEMBER_CHANGED")
        self.assertEqual(file.read_bytes(), b"corrupted!")

    def test_collection_estimates_follow_volume_and_database_geometry(self):
        self.prepare_sets()
        args = {"bundles": [str(path) for path in self.sets], "output": str(self.output)}
        costs = []
        for unit in (512, 65536):
            with mock.patch.object(recovery, "allocation_unit", return_value=(unit, "fixture")):
                review = self.app.call("preflight_collection_restore", args)
            cost = review["capacity"]
            costs.append(cost)
            self.assertEqual(cost["allocation_unit_bytes"], unit)
            self.assertGreater(cost["session_page_bytes"], 0)
            self.assertEqual(cost["expanded_allocation_bytes"], 2 * unit)
            for field in (
                "required_now_bytes",
                "manifest_cache_bytes",
                "directory_allowance_bytes",
                "session_state_allowance_bytes",
                "reserve_bytes",
            ):
                self.assertGreater(cost[field], 0)
                self.assertEqual(cost[field] % unit, 0)
            self.assertFalse(self.output.exists())
            self.assertFalse(Path(review["session"]).exists())
        self.assertLess(costs[0]["required_now_bytes"], costs[1]["required_now_bytes"])
        self.assertLess(costs[1]["required_now_bytes"], 16 * 1024**2)

    def test_capacity_uses_expanded_bytes_and_refuses_one_byte_below_review_requirement(self):
        content = b"z" * (4 * 1024 * 1024)
        self.file("compressed.bin", content)
        built = self.build(
            self.plan(codec="gzip", target=8 * 1024 * 1024, maximum=16 * 1024 * 1024)
        )
        args = {"bundles": [built["path"]], "output": str(self.base / "expanded")}
        review = self.app.call("preflight_collection_restore", args)
        self.assertEqual(review["capacity"]["available_expanded_bytes_to_write"], len(content))
        usage = shutil.disk_usage(self.base)
        with mock.patch.object(
            collection_restore.shutil,
            "disk_usage",
            return_value=usage._replace(free=review["capacity"]["required_now_bytes"] - 1),
        ):
            with self.assertRaises(Problem) as error:
                self.app.call("preflight_collection_restore", args)
        self.assertEqual(error.exception.code, "RESTORE_SPACE")
        self.assertFalse((self.base / "expanded").exists())

    def test_space_lost_after_review_and_probe_refuses_before_payload_or_session(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        original_probe, original_usage = recovery.probe_storage, shutil.disk_usage
        shrunk = []

        def probe(*args, **kwargs):
            result = original_probe(*args, **kwargs)
            shrunk.append(True)
            return result

        def usage(path):
            result = original_usage(path)
            return result._replace(free=0) if shrunk else result

        with mock.patch.object(recovery, "probe_storage", probe), mock.patch.object(
            collection_restore.shutil, "disk_usage", usage
        ), mock.patch.object(
            recovery, "verify_package", side_effect=AssertionError("payload read too early")
        ):
            with self.assertRaises(Problem) as error:
                self.app.call("collection_restore", {**args, "approval": review["approval"]})
        self.assertEqual(error.exception.code, "RESTORE_SPACE")
        self.assertTrue(shrunk)
        self.assertFalse(list(self.base.glob(".restored.archivist-restore-*")))
        self.assertFalse(self.output.exists())

    def prepare_sets(self):
        self.file("A/one.txt", b"source one")
        self.second = self.base / "second-source"
        self.second.mkdir()
        (self.second / "two.txt").write_bytes(b"source two")
        first_scan = self.scan()
        second_scan = approved_call(
            self.app, "scan", {"root": str(self.second), "backend": "filesystem"}
        )
        plan = approved_call(
            self.app,
            "plan",
            {
                "snapshots": [first_scan["snapshot_id"], second_scan["snapshot_id"]],
                "policy": {
                    "minimum": 0,
                    "target": 2_000_000,
                    "maximum": 4_000_000,
                    "codec": "none",
                },
            },
        )
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        self.sets = []
        for number, snapshot in enumerate((first_scan, second_scan)):
            output = self.base / ("set-" + str(number))
            chosen = [
                row["id"] for row in packages if row["snapshot_id"] == snapshot["snapshot_id"]
            ]
            args = {"plan_id": plan["id"], "output": str(output), "packages": chosen}
            review = self.app.call("preflight_build", args)
            args["approval"] = review["approval"]
            try:
                self.app.call("build", args)
            except Problem as error:
                if error.code != "APPROVAL" or "current_approval_components" not in error.detail:
                    raise
                prior = review["approval_components"]
                current = error.detail["current_approval_components"]
                keys = prior.keys() | current.keys()
                changed = sorted(key for key in keys if prior.get(key) != current.get(key))
                self.fail(f"Set {number} build approval changed during setup in {changed}")
            self.sets.append(output)
        self.output = self.base / "restored"
        self.plan_record = plan
        return self.sets

    def run_restore(self, roots=None, session=None, app=None, progress=None, **options):
        app = app or self.app
        args = {
            "bundles": [str(root) for root in (self.sets if roots is None else roots)],
            "output": str(self.output),
            **options,
        }
        if session:
            args["session"] = str(session)
        review = app.call("preflight_collection_restore", args)
        result = app.call("collection_restore", {**args, "approval": review["approval"]}, progress)
        return result, review

    def member_name(self, number):
        root = self.sets[number]
        index = json.loads((root / "ARCHIVE.json").read_bytes())
        for ref in index["packages"]:
            receipt = json.loads((root / ref["receipt"]).read_bytes())
            for row in recovery.manifest_rows(root / receipt["manifest"]):
                if row["kind"] == "file":
                    return row["name"]
        self.fail("Fixture has no file")

    def test_member_selection_survives_media_change_and_cannot_widen(self):
        self.prepare_sets()
        first, second = self.member_name(0), self.member_name(1)
        waiting, review = self.run_restore([self.sets[0]], member_paths=[second])
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.assertEqual(review["logical_bytes_available"], 0)
        self.assertEqual(waiting["member_paths"], [second])
        self.assertFalse((Path(waiting["session"]) / "data" / first).exists())
        self.assertFalse(self.output.exists())
        self.sets[0].rename(self.base / "offline")
        self.assert_problem(
            "RESTORE_SESSION_IDENTITY",
            "preflight_collection_restore",
            {
                "session": waiting["session"],
                "bundles": [str(self.sets[1])],
                "member_paths": [first, second],
            },
        )
        result, final = self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(final["logical_bytes_available"], len(b"source two"))
        self.assertEqual(result["scope"], "PARTIAL_PLAN")
        self.assertEqual(result["member_paths"], [second])
        self.assertFalse((self.output / first).exists())
        self.assertEqual((self.output / second).read_bytes(), b"source two")

    def test_absent_request_fails_before_publication_when_last_set_arrives(self):
        self.prepare_sets()
        requested = self.member_name(0)
        waiting, _ = self.run_restore(
            [self.sets[0]], member_paths=[requested, requested + ".other"]
        )
        with self.assertRaisesRegex((Problem, recovery.RecoveryError), "absent"):
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertFalse(self.output.exists())
        self.assertEqual(
            (Path(waiting["session"]) / "data" / requested).read_bytes(), b"source one"
        )

    def test_two_disks_two_archive_sets_restore_without_source_or_old_workspace(self):
        self.prepare_sets()
        self.source.rename(self.base / "offline-source")
        self.second.rename(self.base / "offline-second")
        new_app = reviewed_app(self.base / "clean-workspace")
        result, review = self.run_restore(app=new_app)
        self.assertTrue(review["can_complete"])
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(result["scope"], "COMPLETE_PLAN")
        files = {path.name: path.read_bytes() for path in self.output.rglob("*") if path.is_file()}
        self.assertEqual(files, {"one.txt": b"source one", "two.txt": b"source two"})
        self.assertEqual(result["packages"], review["expected_packages"])

    def test_paged_session_resumes_with_first_set_detached(self):
        with mock.patch.object(catalogue_format, "_fits_inline", return_value=False):
            self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.sets[0].rename(self.base / "offline")
        result, _ = self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(next(self.output.rglob("one.txt")).read_bytes(), b"source one")
        self.assertEqual(next(self.output.rglob("two.txt")).read_bytes(), b"source two")

    def test_missing_ranges_compare_numerically_without_guessing_unseen_media(self):
        state = {
            "intent": {"collection": {"collection_id": "archive", "plan_id": "plan"}},
            "rows": {"P1000000": {"root": "/old", "receipt": {"source_namespace": "data"}}},
            "absent_ranges": [["P999999", "P999999"], ["P1000001", "P1000000000000"]],
            "offline_roots": [],
            "groups": None,
        }
        request = collection_restore._media_request
        self.assertEqual(
            request(state, {"P1000000"}, 999999000002)["next_media"]["package_id"], "P999999"
        )
        state["absent_ranges"].pop(0)
        target = request(state, {"P1000000"}, 999999000001)["next_media"]
        self.assertEqual(target["last_seen_root"], "/old")
        self.assertEqual(target["source_namespace"], "data")
        state["absent_ranges"].clear()
        unknown = request(state, set(), 2)
        self.assertEqual(unknown["next_media"], {"collection_id": "archive", "plan_id": "plan"})
        self.assertNotIn("next_media", request(state, set(), 0))

    def test_directory_groups_resume_across_two_detached_paged_sets(self):
        with mock.patch.object(
            catalogue_format, "_expanded_header_bytes", return_value=recovery.MAX_JSON + 1
        ), mock.patch.object(catalogue_format, "_fits_inline", return_value=False):
            self.prepare_sets()
        index = recovery.validate_kit(self.sets[0])["index"]
        self.assertIn("directory_metadata_groups", index)
        waiting, review = self.run_restore([self.sets[0]])
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.assertTrue(review["missing_payload_ranges"])
        self.assertEqual(review["missing_payload_ranges"], waiting["missing_payload_ranges"])
        target = waiting["next_media"]
        self.assertEqual(target, review["next_media"])
        self.assertEqual(target["collection_id"], index["collection_id"])
        self.assertEqual(target["plan_id"], index["plan_id"])
        self.assertEqual(
            target["source_namespace"],
            recovery.DirectoryGroups(index).namespace(target["package_id"]),
        )
        self.assertNotIn("last_seen_root", target)
        for machine in (True, False):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                cli.print_result(waiting, machine=machine)
            if machine:
                self.assertEqual(json.loads(output.getvalue())["next_media"], target)
            else:
                self.assertIn(target["package_id"], output.getvalue())
                self.assertIn("--session", output.getvalue())
        self.assertFalse(self.output.exists())
        self.sets[0].rename(self.base / "offline-set")
        restored, review = self.run_restore([self.sets[1]], Path(waiting["session"]))
        self.assertTrue(review["can_complete"])
        self.assertNotIn("next_media", review)
        self.assertNotIn("next_media", restored)
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        self.assertEqual(next(self.output.rglob("one.txt")).read_bytes(), b"source one")
        self.assertEqual(next(self.output.rglob("two.txt")).read_bytes(), b"source two")

    def test_reverify_rejects_another_set_at_the_old_path_and_accepts_relocation(self):
        self.prepare_sets()
        first, second = self.sets
        record = self.app.call("catalogue_adopt", {"bundle": str(first), "label": "Cartridge A"})
        key = {"catalogue_id": record["catalogue_id"]}
        original = self.app.call("catalogue", key)
        other = self.app.call("catalogue_adopt", {"bundle": str(second)})
        before = self.app.call("catalogues")
        moved = first.rename(self.base / "new-location")
        second.rename(first)
        with mock.patch.object(
            recovery, "run", side_effect=AssertionError("wrong medium")
        ), self.assertRaises(Problem) as error:
            self.app.call("catalogue_adopt", {**key, "bundle": str(first)})
        self.assertEqual(error.exception.code, "CATALOGUE_MISMATCH")
        self.assertEqual(self.app.call("catalogues"), before)
        self.assertEqual(self.app.call("catalogue", key), original)
        self.assertNotEqual(other["catalogue_id"], record["catalogue_id"])
        result = self.app.call("catalogue_adopt", {**key, "bundle": str(moved)})
        self.assertTrue(result["reused"])
        refreshed = self.app.call("catalogue", key)
        self.assertEqual(refreshed["root"], str(moved))
        self.assertEqual(refreshed["detail"]["label"], "Cartridge A")

    def test_offline_catalogue_selection_binds_plan_without_requiring_the_same_location(self):
        self.prepare_sets()
        adopted = self.app.call("catalogue_adopt", {"bundle": str(self.sets[0])})
        ids = [adopted["catalogue_id"]]
        original = self.sets[0].rename(self.base / "detached-original")
        args = {"bundles": [str(self.sets[1])], "output": str(self.output), "catalogue_ids": ids}
        review = self.app.call("preflight_collection_restore", args)
        self.assertEqual(
            review["catalogue_bindings"][0]["catalogue_sha256"], adopted["catalogue_sha256"]
        )
        with self.assertRaises(Problem) as error:
            self.app.call(
                "collection_restore",
                {**args, "catalogue_ids": None, "approval": review["approval"]},
            )
        self.assertEqual(error.exception.code, "APPROVAL")
        self.assertFalse(Path(review["session"]).exists())
        other = Path(self.build()["path"])
        with self.assertRaises(Problem) as error:
            self.app.call("preflight_collection_restore", {**args, "bundles": [str(other)]})
        self.assertEqual(error.exception.code, "CATALOGUE_SELECTION")
        waiting = self.app.call("collection_restore", {**args, "approval": review["approval"]})
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        complete, _ = self.run_restore([original], session=waiting["session"])
        self.assertTrue(complete["published"])

    def test_changed_set_after_approval_cannot_replace_the_reviewed_packages(self):
        self.prepare_sets()
        args = {"bundles": [str(self.sets[0])], "output": str(self.output)}
        review = collection_restore.preflight(**args)
        check = collection_restore.require
        rotated = []

        def replace_medium(ok, code, *details, **kwargs):
            check(ok, code, *details, **kwargs)
            if code == "APPROVAL" and not rotated:
                self.sets[0].rename(self.base / "first-detached")
                self.sets[1].rename(self.sets[0])
                rotated.append(True)

        with mock.patch.object(collection_restore, "require", replace_medium):
            with self.assertRaises(Problem) as error:
                collection_restore.restore(**args, approval=review["approval"])
        self.assertTrue(rotated)
        self.assertEqual(error.exception.code, "COLLECTION_MEDIA_CHANGED")
        self.assertFalse(self.output.exists())
        self.assertFalse(Path(review["session"]).exists())

    def test_one_cartridge_at_a_time_keeps_verified_bytes_and_applies_directories_last(self):
        self.prepare_sets()
        waiting, first_review = self.run_restore([self.sets[0]])
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.assertFalse(self.output.exists())
        self.assertGreater(waiting["missing_packages"], 0)
        self.assertTrue(first_review["missing_package_ids"])
        target = waiting["next_media"]
        self.assertIn(target["package_id"], first_review["missing_package_ids"])
        self.assertEqual(first_review["next_media"], target)
        session = Path(waiting["session"])
        file = next((session / "data").rglob("one.txt"))
        inode = file.stat().st_ino
        self.sets[0].rename(self.base / "detached-set")
        phases = []
        progress = Progress(lambda state: phases.append(state["phase"]))
        result, _ = self.run_restore([self.sets[1]], session, progress=progress)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        restored = next(self.output.rglob("one.txt"))
        self.assertEqual(restored.stat().st_ino, inode)
        self.assertEqual(restored.read_bytes(), b"source one")
        self.assertIn("Apply directory metadata last", phases)
        self.assertTrue(any(row.get("reused") for row in result["results"]))

    def test_mismatching_existing_owned_file_is_retained_and_never_overwritten(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        file = next((Path(waiting["session"]) / "data").rglob("one.txt"))
        file.write_bytes(b"manually changed")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_MEMBER_CHANGED")
        self.assertEqual(file.read_bytes(), b"manually changed")
        self.assertFalse(self.output.exists())

    def test_foreign_entry_in_private_session_is_retained_and_blocks_publication(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        foreign = Path(waiting["session"]) / "data" / "foreign.txt"
        foreign.write_bytes(b"keep")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_FOREIGN_ENTRY")
        self.assertEqual(foreign.read_bytes(), b"keep")
        self.assertFalse(self.output.exists())

    def test_final_path_cannot_be_an_arbitrary_existing_directory(self):
        self.prepare_sets()
        self.output.mkdir()
        file = self.output / "unrelated"
        file.write_bytes(b"keep")
        with self.assertRaises(Problem) as error:
            self.run_restore()
        self.assertEqual(error.exception.code, "RESTORE_OUTPUT")
        self.assertEqual(file.read_bytes(), b"keep")

    def test_different_immutable_plans_cannot_be_combined(self):
        self.prepare_sets()
        other_plan = self.plan()
        other = self.build(other_plan, output=str(self.base / "other-build"))
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[0], Path(other["path"])])
        self.assertEqual(error.exception.code, "COLLECTION_IDENTITY")
        self.assertFalse(self.output.exists())

    def test_duplicate_replica_roots_restore_each_package_once(self):
        self.prepare_sets()
        duplicate = self.base / "replica"
        shutil.copytree(self.sets[0], duplicate)
        result, review = self.run_restore([self.sets[0], duplicate, self.sets[1]])
        self.assertEqual(result["packages"], self.plan_record["counts"]["packages"])
        self.assertEqual(
            len(review["selected_package_ids"]), len(set(review["selected_package_ids"]))
        )

    def test_retained_work_is_visible_without_reuse_credit_or_second_space_charge(self):
        self.prepare_sets()
        waiting, initial = self.run_restore([self.sets[0]])
        empty = {"files": 0, "logical_bytes": 0, "allocated_bytes": 0, "complete": True}
        self.assertEqual(initial["capacity"]["retained_partials"], empty)
        self.assertEqual(waiting["retained_partials"], empty)
        session = Path(waiting["session"])
        work = session / "work"
        args = {"bundles": [str(self.sets[1])], "session": str(session)}
        before = self.app.call("preflight_collection_restore", args)["capacity"]
        names = ["member-" + "1" * 32, "native-" + "2" * 32, "manifest-" + "3" * 16]
        for index, name in enumerate(names):
            (work / (name + ".partial")).write_bytes(b"x" * index)
        (work / "unrelated.partial").write_bytes(b"leave me alone")
        snapshot = {p.name: p.read_bytes() for p in work.iterdir()}
        blocks = [getattr((work / (name + ".partial")).stat(), "st_blocks", None) for name in names]
        expected = {
            "files": 3,
            "logical_bytes": 3,
            "allocated_bytes": None if None in blocks else sum(blocks) * 512,
            "complete": True,
        }
        repeated, _ = self.run_restore([self.sets[0]], session)
        self.assertEqual(repeated["state"], "WAITING_MEDIA")
        self.assertEqual(repeated["retained_partials"], expected)
        complete, review = self.run_restore([self.sets[1]], session)
        self.assertEqual(complete["state"], "RESTORED_VERIFIED")
        self.assertEqual(complete["retained_partials"], expected)
        self.assertEqual(review["capacity"]["retained_partials"], expected)
        for key in ("verified_reusable_bytes", "required_now_bytes"):
            self.assertEqual(review["capacity"][key], before[key])
        self.assertEqual({p.name: p.read_bytes() for p in work.iterdir()}, snapshot)

    def test_sparse_partial_reports_observed_allocation_without_reading_the_file(self):
        work = self.base / "work"
        work.mkdir()
        state = {"marker": {}, "session": self.base}
        path = work / ("member-" + "4" * 32 + ".partial")
        with path.open("xb") as stream:
            stream.truncate(8 * 1024**2)
        info = path.stat()
        with mock.patch.object(Path, "open", side_effect=AssertionError("read payload")):
            result = collection_restore._retained_partials(state, Progress())
        self.assertEqual(result["logical_bytes"], info.st_size)
        self.assertEqual(
            result["allocated_bytes"], info.st_blocks * 512 if hasattr(info, "st_blocks") else None
        )
        add = collection_restore.add_allocated_bytes
        self.assertEqual(add(0, mock.Mock(st_blocks=0)), 0)
        self.assertIsNone(add(4096, object()))
        self.assertIsNone(add(None, mock.Mock(st_blocks=2)))

    def test_partial_observation_is_shallow_and_reports_incomplete_accounting(self):
        work = self.base / "work"
        work.mkdir()
        state = {"marker": {}, "session": self.base}
        progress = Progress()
        nested = work / ("member-" + "a" * 32 + ".partial")
        nested.mkdir()
        (nested / ("member-" + "d" * 32 + ".partial")).write_bytes(b"unrelated")
        if os.name == "posix":
            original = self.base / "outside"
            original.write_bytes(b"other file")
            (work / ("native-" + "b" * 32 + ".partial")).symlink_to(original)
            os.link(original, work / ("member-" + "c" * 32 + ".partial"))
        observe = collection_restore._retained_partials
        unknown = {"files": 0, "logical_bytes": 0, "allocated_bytes": None, "complete": False}
        self.assertEqual(observe(state, progress), unknown)
        with mock.patch.object(os, "scandir", side_effect=PermissionError):
            self.assertEqual(observe(state, progress), unknown)
        progress.cancelled.set()
        with self.assertRaises(Problem) as error:
            observe(state, progress)
        self.assertEqual(error.exception.code, "CANCELLED")

    def test_interrupted_member_is_not_published_and_explicit_retry_reuses_owned_session(self):
        self.file("large.bin", b"x" * (3 * 1024 * 1024))
        plan = self.plan(maximum=8 * 1024 * 1024, target=4 * 1024 * 1024)
        build = self.build(plan)
        self.sets = [Path(build["path"])]
        self.output = self.base / "restored"
        progress = Progress()
        progress.control_poll = lambda: (
            "CANCEL" if progress.name == "Restore" and progress.done > 0 else None
        )
        with self.assertRaises(Problem) as error:
            self.run_restore(progress=progress)
        self.assertEqual(error.exception.code, "CANCELLED")
        self.assertFalse(self.output.exists())
        sessions = list(self.base.glob(".restored.archivist-restore-*"))
        self.assertEqual(len(sessions), 1)
        (fragment,) = (sessions[0] / "work").glob("*.partial")
        self.assertFalse(list((sessions[0] / "data").rglob("large.bin")))
        result, retry = self.run_restore()
        info = fragment.stat()
        observed = {
            "files": 1,
            "logical_bytes": info.st_size,
            "allocated_bytes": info.st_blocks * 512 if hasattr(info, "st_blocks") else None,
            "complete": True,
        }
        self.assertEqual(retry["capacity"]["retained_partials"], observed)
        self.assertEqual(result["retained_partials"], observed)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(
            hash_file(next(self.output.rglob("large.bin"))), hash_file(self.source / "large.bin")
        )

    def test_process_exit_after_verified_member_publication_recovers_owned_session(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "restore-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import recovery
original=recovery.verify_package
def crash(*args, **kwargs):
    result=original(*args, **kwargs)
    if kwargs.get('_transactional_work') is not None:
        os._exit(51)
    return result
recovery.verify_package=crash
app=Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        crashed = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments)],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(crashed.returncode, 51, crashed.stderr)
        self.assertFalse(self.output.exists())
        before = {
            path.relative_to(Path(review["session"]) / "data").as_posix(): path.stat().st_ino
            for path in (Path(review["session"]) / "data").rglob("*")
            if path.is_file()
        }
        self.assertTrue(before)
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        for relative, inode in before.items():
            self.assertEqual((self.output / relative).stat().st_ino, inode)

    def test_initialization_process_death_keeps_retry_path_usable(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "initialize-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import collection_restore
original=collection_restore.atomic_json
def crash(path, value):
    original(path, value)
    if Path(path).name == 'SESSION.json':
        os._exit(52)
collection_restore.atomic_json=crash
app=Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments)],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 52, result.stderr)
        self.assertFalse(Path(review["session"]).exists())
        leftovers = list(self.base.glob(".restored.archivist-restore-*.initializing-*"))
        self.assertEqual(len(leftovers), 1)
        self.assertTrue((leftovers[0] / "SESSION.json").is_file())
        saved = (leftovers[0] / "SESSION.json").read_bytes()
        restored, _ = self.run_restore()
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        self.assertEqual((leftovers[0] / "SESSION.json").read_bytes(), saved)

    def test_process_death_after_initialized_session_publication_resumes(self):
        self.prepare_sets()
        args = {"bundles": [str(root) for root in self.sets], "output": str(self.output)}
        review = self.app.call("preflight_collection_restore", args)
        arguments = self.base / "initialized-args.json"
        arguments.write_text(json.dumps({**args, "approval": review["approval"]}))
        script = """
import json, os, sys
from pathlib import Path
from archivist.application import Application
from archivist import recovery
original=recovery.publish_new
expected=Path(sys.argv[3]).resolve()
def crash(source, destination):
    original(source, destination)
    if Path(destination).resolve() == expected:
        os._exit(53)
recovery.publish_new=crash
app=Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
app.call('collection_restore', json.loads(Path(sys.argv[2]).read_text()))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.workspace), str(arguments), review["session"]],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 53, result.stderr)
        session = Path(review["session"])
        marker = (session / "SESSION.json").read_bytes()
        self.assertTrue((session / "session.sqlite").is_file())
        self.assertFalse(self.output.exists())
        restored, _ = self.run_restore()
        self.assertEqual(restored["state"], "RESTORED_VERIFIED")
        self.assertEqual((session / "SESSION.json").read_bytes(), marker)

    def test_publish_before_final_receipt_reconciles_without_overwrite(self):
        self.prepare_sets()
        actual = recovery.publish_new

        def fail_after_publish(source, destination):
            actual(source, destination)
            if Path(destination).resolve() == self.output.resolve():
                raise OSError("after final directory publication")

        with mock.patch("archivist.recovery.publish_new", side_effect=fail_after_publish):
            with self.assertRaises(OSError):
                self.run_restore()
        self.assertTrue(self.output.is_dir())
        before = {
            str(path): (path.stat().st_ino, hash_file(path))
            for path in self.output.rglob("*")
            if path.is_file()
        }
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertTrue(result["metadata_application"]["read_only_reconciliation"])
        self.assertGreater(result["metadata_application"]["timestamps_checked"], 0)
        self.assertEqual(
            before,
            {
                str(path): (path.stat().st_ino, hash_file(path))
                for path in self.output.rglob("*")
                if path.is_file()
            },
        )

    def test_interrupted_restrictive_metadata_can_be_reapplied_in_private_session(self):
        self.file("read-only.txt", b"retained")
        os.chmod(self.source / "read-only.txt", 0o400)
        plan = self.plan()
        self.sets = [Path(self.build(plan)["path"])]
        self.output = self.base / "restored"
        original = collection_restore._apply_metadata

        def stop_after_metadata(*args):
            original(*args)
            raise OSError("after restrictive metadata")

        with mock.patch.object(collection_restore, "_apply_metadata", stop_after_metadata):
            with self.assertRaisesRegex(OSError, "restrictive metadata"):
                self.run_restore(permissions=True)
        self.assertFalse(self.output.exists())
        result, _ = self.run_restore(permissions=True)
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        target = next(self.output.rglob("read-only.txt"))
        self.assertEqual(target.read_bytes(), b"retained")
        self.assertEqual(target.stat().st_mode & 0o200, 0)

    def test_published_retry_reports_metadata_change_and_repeats_parent_flush(self):
        self.prepare_sets()
        completed, _ = self.run_restore()
        target = next(self.output.rglob("one.txt"))
        original_inode = target.stat().st_ino
        changed_mtime = 1_500_000_000_000_000_000
        os.utime(target, ns=(changed_mtime, changed_mtime))
        with mock.patch.object(
            collection_restore, "fsync_dir", wraps=collection_restore.fsync_dir
        ) as flushed:
            repeated, _ = self.run_restore(session=completed["session"])
        self.assertEqual(repeated["state"], "RESTORED_VERIFIED")
        report = repeated["metadata_application"]
        self.assertTrue(report["read_only_reconciliation"])
        self.assertFalse(repeated["xattrs_discarded"])
        self.assertEqual(report["state"], "DEGRADED")
        self.assertGreaterEqual(report["timestamp_mismatches"], 1)
        self.assertEqual(target.stat().st_ino, original_inode)
        self.assertEqual(target.stat().st_mtime_ns, changed_mtime)
        flushed.assert_called()
        # Windows may retain RUNNER~1 while resolve() expands runneradmin;
        # macOS can similarly expand its protected /var alias. Check the actual
        # directory identity reached by the real flush, not a path spelling.
        self.assertTrue(
            any(Path(call.args[0]).samefile(self.output.parent) for call in flushed.call_args_list),
            "Published retry did not repeat the output-parent flush",
        )

    def prepare_attributed_collection(self):
        if os.name != "posix" or not hasattr(os, "setxattr"):
            self.skipTest("POSIX user attributes are unavailable on this host")
        source = self.file("attributed.txt", b"retained")
        try:
            os.setxattr(source, "user.archivist-test", b"original")
        except OSError as error:
            self.skipTest("Fixture filesystem does not support user attributes: " + str(error))
        self.sets = [Path(self.build(self.plan(), preservation="posix-user-xattrs-v1")["path"])]
        self.output = self.base / "restored"
        return source

    def test_discarded_attributes_remain_visible_on_collection_retry(self):
        source = self.prepare_attributed_collection()
        result, _ = self.run_restore(discard_xattrs=True)
        repeated, _ = self.run_restore(session=result["session"])
        for report in (result, repeated):
            self.assertEqual(report["state"], "RESTORED_VERIFIED")
            self.assertTrue(report["xattrs_discarded"])
            self.assertTrue(report["metadata_loss"])
        target = next(self.output.rglob("attributed.txt"))
        self.assertEqual(target.read_bytes(), b"retained")
        self.assertNotIn("user.archivist-test", os.listxattr(target))
        self.assertEqual(os.getxattr(source, "user.archivist-test"), b"original")

    def test_published_retry_refuses_changed_user_attributes_without_repairing_them(self):
        self.prepare_attributed_collection()
        completed, _ = self.run_restore()
        target = next(self.output.rglob("attributed.txt"))
        self.assertEqual(os.getxattr(target, "user.archivist-test"), b"original")
        os.setxattr(target, "user.archivist-test", b"changed")
        with self.assertRaises(Problem) as error:
            self.run_restore(session=completed["session"])
        self.assertEqual(error.exception.code, "RESTORE_METADATA_CHANGED")
        self.assertEqual(os.getxattr(target, "user.archivist-test"), b"changed")
        self.assertEqual(target.read_bytes(), b"retained")

    def test_cancellation_during_manifest_cache_retains_usable_session(self):
        self.prepare_sets()
        progress = Progress()
        progress.control_poll = lambda: (
            "CANCEL" if progress.name == "Cache checked manifest" else None
        )
        with self.assertRaises(Problem) as error:
            self.run_restore(progress=progress)
        self.assertEqual(error.exception.code, "CANCELLED")
        self.assertFalse(self.output.exists())
        sessions = list(self.base.glob(".restored.archivist-restore-*"))
        self.assertEqual(len(sessions), 1)
        self.assertTrue(list((sessions[0] / "work").glob("manifest*.partial")))
        result, _ = self.run_restore()
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(result["retained_partials"]["files"], 1)

    def test_cached_manifest_tampering_is_detected_before_resume(self):
        self.prepare_sets()
        waiting, _ = self.run_restore([self.sets[0]])
        cache = next((Path(waiting["session"]) / "manifests").glob("*.gz"))
        cache.write_bytes(b"tampered")
        with self.assertRaises(Problem) as error:
            self.run_restore([self.sets[1]], waiting["session"])
        self.assertEqual(error.exception.code, "RESTORE_SESSION")

    def test_waiting_restore_is_not_reported_as_completed_job(self):
        self.prepare_sets()
        args = {"bundles": [str(self.sets[0])], "output": str(self.output)}
        args["approval"] = self.app.call("preflight_collection_restore", args)["approval"]
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit("collection_restore", args)
            record = coordinator.items[ident]
            future = record["future"]
            try:
                # This real workflow probes native storage, caches manifests,
                # extracts and rereads bytes, then journals its waiting state.
                # The outcome has no five-second storage-performance contract.
                future.result(timeout=60)
            except FutureTimeout as error:
                if future.done() and future.exception() is error:
                    raise
                # Diagnose a real stall before close() requests cancellation;
                # no database read or coordinator lock is needed for this dump.
                faulthandler.dump_traceback(file=sys.stderr)
                self.fail(
                    "Collection restore did not stop within 60 seconds: state={!r}, phase={!r}".format(
                        record["row"]["state"], record["progress"].name
                    )
                )
            row = coordinator.list(ident)[0]
            self.assertEqual(row["state"], "WAITING")
            self.assertEqual(row["result"]["state"], "WAITING_MEDIA")
            self.assertIn("Attach", row["wait_reason"])
            self.assertEqual(self.app.call("history")[0]["state"], "WAITING")
        finally:
            coordinator.close()
