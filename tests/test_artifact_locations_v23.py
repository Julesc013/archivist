"""Measured multi-root allocation must retain every physical copy group."""

import json
import shutil
from pathlib import Path
import threading
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change
from archivist import artifact_locations, recovery
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class ArtifactLocationTests(Fixture):
    def staged_pair(self):
        self.file("First/file.txt", b"first bytes")
        first = self.scan()
        second_root = self.base / "source-two"
        second_root.mkdir()
        (second_root / "second.txt").write_bytes(b"second bytes")
        second = approved_call(
            self.app, "scan", {"root": str(second_root), "backend": "filesystem"}
        )
        plan = approved_call(
            self.app,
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

    def test_collection_accounts_for_each_kit_and_rolls_back_failed_placements(self):
        from archivist.capacity import COPY_SET_ALLOWANCE_BYTES

        plan, packages, roots = self.staged_pair()
        for kind in ("disk", "ltfs"):
            with self.subTest(kind=kind):

                def allocate(media):
                    return self.app.call(
                        "collection_allocate", {"plan_id": plan["id"], "media": media}
                    )

                all_space = dict(id="all", kind=kind, capacity=1 << 29)
                (combined,) = allocate([all_space])["media"]
                self.assertEqual(len(combined["copy_groups"]), len(roots))
                self.assertEqual(
                    combined["set_allowance_bytes"], len(roots) * COPY_SET_ALLOWANCE_BYTES
                )
                self.assertGreater(combined["recovery_kit_bytes"], 0)
                self.assertEqual(combined["protocol_metadata_bytes"] > 0, kind == "ltfs")
                self.assertEqual(
                    combined["used"],
                    sum(
                        combined[k]
                        for k in (
                            "package_bytes",
                            "set_allowance_bytes",
                            "recovery_kit_bytes",
                            "protocol_metadata_bytes",
                        )
                    ),
                )
                self.assertEqual(
                    combined["directory_metadata_package_ids"],
                    sorted(p["id"] for p in packages if p["kind"] == "directories"),
                )
                small = dict(all_space, id="small", capacity=combined["used"] - 1)
                refused = dict(all_space, id="refused", max_file=1)
                split = allocate([refused, small, all_space])
                self.assertFalse(split["unallocated"])
                empty, first, last = split["media"]
                self.assertEqual(
                    (empty["used"], empty["packages"], empty["copy_groups"]), (0, [], [])
                )
                self.assertEqual(first["used"] + last["used"], combined["used"])
                self.assertEqual(first["set_allowance_bytes"], COPY_SET_ALLOWANCE_BYTES)
                self.assertEqual(last["set_allowance_bytes"], COPY_SET_ALLOWANCE_BYTES)
                self.assertEqual(sorted(first["packages"] + last["packages"]), combined["packages"])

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

    def test_registration_rejects_replacement_between_readback_and_recording(self):
        self.file("file.txt", b"same packages, separate seals")
        plan = self.plan()
        builds = [self.build(plan, output=str(self.base / folder)) for folder in ("a", "b")]
        self.assertEqual(builds[0]["verified_package_ids"], builds[1]["verified_package_ids"])
        self.assertNotEqual(builds[0]["catalogue_sha256"], builds[1]["catalogue_sha256"])
        roots = [Path(build["path"]) for build in builds]
        query = {"plan_id": plan["id"]}
        before = self.app.call("artifact_locations", query)
        run = recovery.run

        def swap():
            # Keep the same directory identity while replacing its generation.
            shutil.copytree(roots[1], roots[0], dirs_exist_ok=True)

        def swap_after_readback(*args, **kwargs):
            report = run(*args, **kwargs)
            external_change(swap)
            return report

        with mock.patch.object(recovery, "run", swap_after_readback):
            with self.assertRaises(Problem) as refused:
                self.app.call("register_artifacts", {"bundle": str(roots[0])})
        self.assertEqual(refused.exception.code, "ARTIFACT_CHANGED")
        self.assertEqual(self.app.call("artifact_locations", query), before)

    def test_same_control_bytes_on_a_replacement_directory_need_new_readback(self):
        self.file("file.txt", b"unchanged length")
        root = Path(self.build()["path"])
        before = self.app.call("artifact_locations")
        moved = self.base / "moved"
        run = recovery.run

        def swap():
            root.rename(moved)
            shutil.copytree(moved, root)

        def swap_after_readback(*args, **kwargs):
            report = run(*args, **kwargs)
            external_change(swap)
            return report

        with mock.patch.object(recovery, "run", swap_after_readback):
            self.assert_problem("ARTIFACT_CHANGED", "register_artifacts", {"bundle": str(root)})
        self.assertEqual(self.app.call("artifact_locations"), before)
        self.assertTrue(
            self.app.call("register_artifacts", {"bundle": str(root)})["registered_packages"]
        )

    def test_registration_rolls_back_all_rows_if_seal_changes_during_insert(self):
        self.file("file.txt", b"read back before recording")
        built = self.build()
        seal = Path(built["path"]) / "SHA256SUMS"
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM artifact_locations")
            store.commit()
        stamp = artifact_locations.now
        calls = []

        def change_last():
            calls.append(stamp())
            if len(calls) == len(built["verified_package_ids"]):
                external_change(lambda: seal.write_bytes(seal.read_bytes() + b"\n"))
            return calls[-1]

        with mock.patch.object(artifact_locations, "now", change_last):
            with self.assertRaises(Problem) as refused:
                self.app.call("register_artifacts", {"bundle": built["path"]})
        self.assertEqual(refused.exception.code, "ARTIFACT_CHANGED")
        self.assertGreater(len(calls), 1)
        self.assertEqual(self.app.call("artifact_locations"), [])

    def test_queued_register_checks_attached_control_files_after_inspection(self):
        self.file("contents", b"portable")
        root = Path(self.build()["path"])
        prior = self.app.call("artifact_locations")
        job = Journal(self.workspace).enqueue(self.app, "register_artifacts", {"bundle": str(root)})
        seal = root / "SHA256SUMS"
        original = recovery.inspect_kit

        def replace():
            removed = seal.rename(self.base / "previous-seal")
            shutil.copy2(removed, seal)

        def inspect(*args, **kwargs):
            result = original(*args, **kwargs)
            external_change(replace)
            return result

        with mock.patch.object(recovery, "inspect_kit", inspect), mock.patch.object(
            recovery, "run", side_effect=AssertionError("started payload read")
        ):
            self.assert_problem("ARCHIVE_SELECTION_CHANGED", "register_artifacts", job["arguments"])
        self.assertEqual(self.app.call("artifact_locations"), prior)

    def test_registration_survives_concurrent_journal_write_before_first_location_insert(self):
        self.file("document.txt", b"recorded artifact bytes")
        built = self.build()
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM artifact_locations")
            store.commit()
        journal = Journal(self.workspace)
        arguments = {"bundle": built["path"]}
        row = journal.enqueue(self.app, "register_artifacts", arguments)
        attempt = journal.claim(row["id"], "location-journal-fixture")
        ready, finished = threading.Event(), threading.Event()
        failures = []
        progress = Progress()
        observed = progress.state()

        def checkpoint():
            try:
                if not ready.wait(10):
                    raise AssertionError("Registration did not reach its record timestamp")
                journal.checkpoint(row["id"], attempt, observed)
            except BaseException as error:
                failures.append(error)
            finally:
                finished.set()

        original_now = artifact_locations.now

        def interleaved_timestamp():
            # Synchronize a real, separate journal connection just before the
            # record is written. No SQL response or transaction is simulated.
            ready.set()
            if not finished.wait(10):
                raise AssertionError("Concurrent journal checkpoint did not return")
            return original_now()

        worker = threading.Thread(target=checkpoint, daemon=True)
        worker.start()
        try:
            with mock.patch.object(artifact_locations, "now", interleaved_timestamp):
                result = self.app.call("register_artifacts", arguments, progress)
        finally:
            ready.set()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertTrue(result["registered_packages"])
        progress.finish()
        journal.finish(row["id"], attempt, "COMPLETE", progress.state(), result, None)
        self.assertEqual(journal.show(row["id"])["state"], "COMPLETE")
        recorded = self.app.call("artifact_locations")
        self.assertEqual(
            {item["package_id"] for item in recorded}, set(result["registered_packages"])
        )
