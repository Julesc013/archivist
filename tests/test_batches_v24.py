"""Real copy/readback batches, stopped processes, external native-object models."""

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_call, reviewed_app, reviewed_restore
from test_native_capture import NativeCaptureModel
from archivist import batches, cli, parity, recovery, resources
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, digest, hash_file


class BatchTests(Fixture):
    def targets(self, count=2, app=None):
        app = app or self.app
        return [
            approved_call(
                app, "destination", {"path": str(self.base / ("target-%d" % i)), "label": str(i)}
            )
            for i in range(count)
        ]

    def ready(self, copies, app=None, **kw):
        return (app or self.app).call("batch_plan", {"copies": copies, **kw})

    def run_batch(self, plan=None, app=None, progress=None, **identity):
        app = app or self.app
        if plan is not None:
            identity = {"manifest": plan["manifest"]}
        review = app.call("preflight_batch_copy", identity)
        return app.call("batch_copy", {**identity, "approval": review["approval"]}, progress)

    def fixture_plan(self, count=2):
        self.file("nested/data", b"ordinary batch payload")
        built = self.build()
        targets = self.targets(count)
        plan = self.ready(
            [{"bundle": built["path"], "destination": target["id"]} for target in targets]
        )
        return built, targets, plan

    def invoke(self, *args):
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--yes",
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                *args,
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )

    def test_history_retains_attempts_and_reopens_oversized_details_without_skipping_rows(self):
        _, _, plan = self.fixture_plan()
        ident, manifest = plan["batch_id"], plan["manifest"]
        failure = {"code": "IO", "message": "失敗" * 700}
        result = {"path": "restored", "replica_id": "copy"}
        with Store(self.workspace) as store:
            batches._ensure(store, manifest)
            for ordinal in (0, 1):
                operation = batches._start_item(store, ident, ordinal)
                batches._item_state(
                    store,
                    ident,
                    ordinal,
                    "FAILED" if ordinal else "COMPLETE",
                    result=None if ordinal else result,
                    error=failure if ordinal else None,
                    operation_id=operation,
                )
            full = batches.history(store, ident)
            self.assertEqual(full["rows"][0]["error"], failure)
            needed = sum(
                len(canonical(row[key]))
                for row in full["rows"]
                for key in ("arguments", "result", "error")
                if row[key] is not None
            )
            with mock.patch.object(resources, "window", return_value=resources.Window(1024 * 16)):
                reduced = batches.history(store, ident)
                self.assertEqual(reduced["total"], 2)
                large, small = reduced["rows"]
                self.assertEqual(large["arguments"]["ordinal"], 1)
                self.assertEqual(large["state"], "FAILED")
                self.assertTrue(large["details_omitted"])
                self.assertIsNone(large["error"])
                self.assertEqual(small, full["rows"][1])
                self.assertEqual(batches.history(store, ident, 1, 1)["rows"], [small])
            with mock.patch.object(
                resources, "window", return_value=resources.Window(16 * (needed - 1))
            ):
                capped = batches.history(store, ident)
                self.assertTrue(any(row.get("details_omitted") for row in capped["rows"]))
            with mock.patch.object(resources, "window", return_value=resources.Window(16 * needed)):
                self.assertEqual(batches.history(store, ident), full)
            self.assertFalse(store.db.in_transaction)

    def test_reopening_and_retry_budget_the_saved_results_separately_from_errors(self):
        _, _, plan = self.fixture_plan()
        manifest = plan["manifest"]
        ident = manifest["id"]
        result = {"replica_id": "copy", "verification": {"detail": "例" * 4096}}
        error = {"message": "é" * 2048}
        retry_bytes = len(canonical(manifest)) + len(canonical(result))
        report_bytes = retry_bytes + len(canonical(error))

        def room(size):
            window = resources.Window(size * 16)
            self.assertEqual(window.queue, size)
            return mock.patch.object(resources, "window", return_value=window)

        with Store(self.workspace) as store:
            batches._ensure(store, manifest)
            batches._item_state(store, ident, 0, "COMPLETE", result=result)
            batches._item_state(store, ident, 1, "RUNNING", error=error)
            with room(report_bytes - 1):
                reduced = batches.get(store, ident)
                self.assertTrue(reduced["details_omitted"])
                self.assertTrue(reduced["needs_reconciliation"])
                self.assertEqual(reduced["items"], [])
            with room(report_bytes):
                opened = batches.get(store, ident)
                self.assertEqual(opened["items"][1]["error"], error)
                self.assertEqual(opened["items"][0]["result"]["replica_id"], "copy")
            with room(retry_bytes - 1), mock.patch.object(batches, "_item_review") as review:
                with self.assertRaises(Problem) as refused:
                    batches.preflight(store, Progress(), batch_id=ident)
                self.assertEqual(refused.exception.code, "BATCH_LIMIT")
                self.assertEqual(refused.exception.detail["requested_bytes"], retry_bytes)
                review.assert_not_called()
                self.assertTrue(batches.cancel(store, ident)["details_omitted"])
            with room(retry_bytes), mock.patch.object(
                batches, "_item_review", return_value={"mode": "verify", "review": {}}
            ) as review:
                batches.preflight(store, Progress(), batch_id=ident)
                self.assertEqual(review.call_count, 2)
                self.assertEqual(set(review.call_args_list[0][0][2]), {"ordinal", "result"})
            self.assertFalse(store.db.in_transaction)
            restored = batches.get(store, ident)
            self.assertEqual(restored["state"], "CANCELLED")
            self.assertEqual(restored["items"][0]["state"], "COMPLETE")
            self.assertEqual(restored["items"][1]["error"], error)

    def test_large_manifest_uses_current_room_and_can_still_be_cancelled_when_it_shrinks(self):
        self.file("nested/data", b"one real verified input")
        built = self.build()
        count = 1600
        copies = [{"bundle": built["path"], "destination": f"disk-{i}"} for i in range(count)]
        high, low = resources.Window(256 * resources.MIB), resources.Window(4 * resources.MIB)
        with Store(self.workspace) as store:
            # Offline registration records. No synthetic target receives a copy.
            store.db.executemany(
                "INSERT INTO destinations(id,label,path,kind,identity,reserve) VALUES (?,?,?,'disk',?,0)",
                [
                    (
                        item["destination"],
                        "Disk",
                        str(self.base / item["destination"]),
                        json.dumps({"marker_sha256": "a" * 64, "media_id": item["destination"]}),
                    )
                    for item in copies
                ],
            )
            store.commit()
            with mock.patch.object(resources, "window", return_value=high):
                manifest = batches.plan(store, copies, Progress())["manifest"]
                size = len(canonical(manifest))
                self.assertGreater(size, resources.MIB)
                saved = self.base / "replication.json"
                saved.write_bytes(canonical(manifest))
                self.assertEqual(cli._batch_input(saved), manifest)
                self.assertEqual(len(manifest["items"]), count)
                self.assertEqual(batches._manifest(store, manifest)[0], manifest)
                batches._ensure(store, manifest)
            ident = manifest["id"]
            with mock.patch.object(resources, "window", return_value=low):
                with self.assertRaises(Problem) as refused:
                    batches._manifest(store, batch_id=ident)
                self.assertEqual(refused.exception.code, "BATCH_LIMIT")
                self.assertEqual(refused.exception.detail["requested_bytes"], size)
                with self.assertRaises(Problem) as refused:
                    cli._batch_input(saved)
                self.assertEqual(refused.exception.code, "BATCH_LIMIT")
                with self.assertRaises(Problem) as refused:
                    batches.plan(store, copies, Progress())
                self.assertEqual(refused.exception.code, "BATCH_LIMIT")
                row = batches.cancel(store, ident)
                self.assertTrue(row["details_omitted"])
                self.assertEqual(row["state"], "CANCELLED")
            with mock.patch.object(resources, "window", return_value=high):
                restored = batches.get(store, ident)
                self.assertEqual(restored["manifest"], manifest)
                self.assertEqual(saved.read_bytes(), canonical(manifest))
                self.assertEqual(len(restored["items"]), count)
                self.assertTrue(all(row["state"] == "CANCELLED" for row in restored["items"]))

    def test_two_targets_full_readback_and_offline_source_retry_do_not_duplicate(self):
        built, targets, plan = self.fixture_plan()
        source = Path(built["path"])
        before = {
            p.relative_to(source).as_posix(): hash_file(p) for p in source.rglob("*") if p.is_file()
        }
        snapshots = []
        progress = Progress(snapshots.append)
        result = self.run_batch(plan, progress=progress)
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual([x["state"] for x in result["items"]], ["COMPLETE", "COMPLETE"])
        self.assertEqual(
            progress.state()["batch"],
            {
                "id": result["id"],
                "target_index": 2,
                "total": 2,
                "completed": 2,
                "destination_id": targets[-1]["id"],
            },
        )
        self.assertTrue(
            any(
                row.get("batch")
                and row["batch"]["target_index"] == 1
                and row["batch"]["completed"] == 1
                and row["batch"]["destination_id"] == targets[0]["id"]
                for row in snapshots
            )
        )
        replicas = [x["result"]["replica_id"] for x in result["items"]]
        for item in result["items"]:
            target = Path(item["result"]["path"])
            for reference in recovery.read_json(source / "ARCHIVE.json")["packages"]:
                receipt = recovery.read_json(source / reference["receipt"])
                for obj in recovery.package_objects(receipt, reference):
                    self.assertEqual(hash_file(target / obj["path"]), before[obj["path"]])
        source.rename(self.base / "source-archive-offline")
        repeated = self.run_batch(batch_id=result["id"])
        self.assertEqual(repeated["state"], "COMPLETE")
        self.assertEqual([x["result"]["replica_id"] for x in repeated["items"]], replicas)
        self.assertTrue(all(x["result"]["reused"] for x in repeated["items"]))
        self.assertEqual([x["attempts"] for x in repeated["items"]], [2, 2])
        with Store(self.workspace) as store:
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM replicas").fetchone()[0], 2)
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM archive_lineage").fetchone()[0], 2
            )
            self.assertIsNone(store.db.execute("PRAGMA foreign_key_check").fetchone())
        history = self.app.call("batch_history", {"batch_id": result["id"]})
        self.assertEqual(history["total"], 4)
        self.assertTrue(all(row["state"] == "COMPLETE" for row in history["rows"]))

    def test_partial_target_failure_keeps_success_and_retries_exact_remaining_work(self):
        self.file("one", b"one")
        first = self.build(output=str(self.base / "first"))
        other = self.base / "source-two"
        other.mkdir()
        (other / "two").write_bytes(b"two")
        scan = approved_call(self.app, "scan", {"root": str(other), "backend": "filesystem"})
        second = self.build(self.plan(sid=scan["snapshot_id"]), output=str(self.base / "second"))
        targets = self.targets()
        plan = self.ready(
            [
                {"bundle": first["path"], "destination": targets[0]["id"]},
                {"bundle": second["path"], "destination": targets[1]["id"]},
            ]
        )
        original = batches.destinations.copy

        def offline(store, bundle, destination, *args, **kw):
            if destination == targets[1]["id"]:
                raise Problem("DEST_OFFLINE", "Controlled disconnection after review")
            return original(store, bundle, destination, *args, **kw)

        progress = Progress()
        with mock.patch.object(batches.destinations, "copy", offline):
            partial = self.run_batch(plan, progress=progress)
        self.assertEqual((partial["state"], partial["execution_state"]), ("PARTIAL", "WAITING"))
        self.assertIn("review this batch ID again", partial["next_action"])
        self.assertEqual([x["state"] for x in partial["items"]], ["COMPLETE", "WAITING"])
        self.assertEqual(
            progress.state()["batch"],
            {
                "id": partial["id"],
                "target_index": 2,
                "total": 2,
                "completed": 1,
                "destination_id": targets[-1]["id"],
            },
        )
        first_id = partial["items"][0]["result"]["replica_id"]
        Path(first["path"]).rename(self.base / "first-offline")
        finished = self.run_batch(batch_id=partial["id"])
        self.assertEqual(finished["state"], "COMPLETE")
        self.assertEqual(finished["items"][0]["result"]["replica_id"], first_id)
        self.assertTrue(finished["items"][0]["result"]["reused"])

    def test_process_death_after_copy_publication_reconciles_without_second_replica(self):
        _, _, plan = self.fixture_plan()
        review = self.app.call("preflight_batch_copy", {"manifest": plan["manifest"]})
        payload = self.base / "crash-arguments.json"
        payload.write_text(
            json.dumps({"manifest": plan["manifest"], "approval": review["approval"]})
        )
        program = """
import json, os, sys
from archivist import batches
from archivist.application import Application
original = batches.destinations.copy
def die(*args, **kw):
    original(*args, **kw)
    os._exit(91)
batches.destinations.copy = die
Application(sys.argv[1], workspace_approval=Application.review_workspace(sys.argv[1])["approval"]).call('batch_copy', json.load(open(sys.argv[2])))
"""
        crash = subprocess.run(
            [sys.executable, "-c", program, str(self.workspace), str(payload)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(crash.returncode, 91, crash.stdout + crash.stderr)
        stopped = self.app.call("batch", {"batch_id": plan["batch_id"]})
        self.assertTrue(stopped["needs_reconciliation"])
        self.assertEqual(stopped["items"][0]["state"], "RUNNING")
        with Store(self.workspace) as store:
            committed = store.rows("SELECT * FROM replicas")
        self.assertEqual(len(committed), 1)
        catalogue = hash_file(Path(committed[0]["path"]) / "ARCHIVE.json")
        result = self.run_batch(batch_id=plan["batch_id"])
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(result["items"][0]["result"]["replica_id"], committed[0]["id"])
        self.assertEqual(hash_file(Path(committed[0]["path"]) / "ARCHIVE.json"), catalogue)
        history = self.app.call("batch_history", {"batch_id": plan["batch_id"]})
        self.assertEqual(history["total"], 3)
        self.assertEqual(
            sorted(x["state"] for x in history["rows"]), ["COMPLETE", "COMPLETE", "INTERRUPTED"]
        )

    def test_adopted_apple_and_windows_stream_objects_migrate_unchanged_and_restore_portably(self):
        for ordinal, profile in enumerate((recovery.APPLE_PROFILE, recovery.WINDOWS_PROFILE)):
            with self.subTest(profile=profile):
                self.file("data.bin", b"ordinary bytes")
                stream_name = "com.apple.ResourceFork" if ordinal == 0 else "details"
                body = b"native body" * 100003
                streams = {"data.bin": {stream_name: body}}
                with NativeCaptureModel(self.source, profile, streams):
                    built = self.build(
                        preservation=profile, output=str(self.base / ("native-%d" % ordinal))
                    )
                source = Path(built["path"])
                app = reviewed_app(self.base / ("external-%d" % ordinal))
                adopted = app.call("catalogue_adopt", {"bundle": str(source)})
                target = approved_call(
                    app,
                    "destination",
                    {"path": str(self.base / ("native-target-%d" % ordinal)), "label": profile},
                )
                offline = self.base / ("native-offline-%d" % ordinal)
                source.rename(offline)
                plan = self.ready(
                    [{"catalogue_id": adopted["catalogue_id"], "destination": target["id"]}],
                    app=app,
                    purpose="migrate",
                )
                unavailable = app.call("preflight_batch_copy", {"manifest": plan["manifest"]})
                self.assertEqual(unavailable["ready"], 0)
                offline.rename(source)
                result = self.run_batch(plan, app=app)
                self.assertEqual(result["state"], "COMPLETE")
                copied = Path(result["items"][0]["result"]["path"])
                native_count = 0
                for ref in recovery.read_json(source / "ARCHIVE.json")["packages"]:
                    receipt = recovery.read_json(source / ref["receipt"])
                    for obj in recovery.package_objects(receipt, ref):
                        self.assertEqual(
                            hash_file(source / obj["path"]), hash_file(copied / obj["path"])
                        )
                        native_count += obj["role"] == "native-streams"
                self.assertGreater(native_count, 0)
                output = self.base / ("portable-%d" % ordinal)
                restored = reviewed_restore(copied, output, native_metadata="portable")
                self.assertEqual(restored["state"], "RESTORED_VERIFIED")
                self.assertTrue(
                    any(p.is_file() and p.read_bytes() == body for p in output.rglob("*"))
                )
                with Store(app.workspace) as store:
                    self.assertEqual(
                        store.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0], 0
                    )
                    lineage = store.one("SELECT * FROM archive_lineage")
                    self.assertEqual(lineage["operation"], "REPLICATION")
                    self.assertEqual(json.loads(lineage["detail"])["transformation"], "none")

    def test_shared_capacity_is_not_counted_once_per_target_directory(self):
        _, _, plan = self.fixture_plan()
        original = batches.destinations.preflight_copy

        def constrained(*args, **kw):
            review = original(*args, **kw)
            review["estimated_additional_bytes"] = 6_000_000
            review["observed_free_bytes"] = 10_000_000
            review["storage_inspection"]["free_bytes"] = 10_000_000
            return review

        with mock.patch.object(batches.destinations, "preflight_copy", constrained):
            review = self.app.call("preflight_batch_copy", {"manifest": plan["manifest"]})
        self.assertEqual((review["ready"], review["waiting"]), (1, 1))
        self.assertEqual(review["items"][1]["error"]["code"], "BATCH_CAPACITY")
        self.assertEqual(len(review["remaining_by_capacity_domain"]), 1)

    def test_unapproved_tampered_and_duplicate_intent_is_refused_before_execution(self):
        built, targets, plan = self.fixture_plan(1)
        self.assert_problem("APPROVAL_REQUIRED", "batch_copy", {"manifest": plan["manifest"]})
        self.assertEqual(self.app.call("batches")["total"], 0)
        item = {"bundle": built["path"], "destination": targets[0]["id"]}
        self.assert_problem("BATCH_DUPLICATE", "batch_plan", {"copies": [item, item]})
        changed = copy.deepcopy(plan["manifest"])
        changed["items"][0]["intent"]["bundle"] = "relative-source"
        element = changed["items"][0]
        element["id"] = "item-" + digest({k: v for k, v in element.items() if k != "id"})[:24]
        self.assert_problem("BATCH_FORMAT", "preflight_batch_copy", {"manifest": changed})
        result = self.run_batch(plan)
        changed = copy.deepcopy(plan["manifest"])
        changed["label"] = "changed intent"
        self.assert_problem("BATCH_CHANGED", "preflight_batch_copy", {"manifest": changed})
        self.assertEqual(self.app.call("batch", {"batch_id": result["id"]})["state"], "COMPLETE")

    def test_changed_seal_invalidates_review_and_corrupt_payload_cannot_complete(self):
        built, _, plan = self.fixture_plan(1)
        source = Path(built["path"])
        review = self.app.call("preflight_batch_copy", {"manifest": plan["manifest"]})
        catalogue = source / "ARCHIVE.json"
        before = catalogue.read_bytes()
        catalogue.write_bytes(before + b" ")
        self.assert_problem(
            "APPROVAL", "batch_copy", {"manifest": plan["manifest"], "approval": review["approval"]}
        )
        self.assertEqual(self.app.call("batches")["total"], 0)
        catalogue.write_bytes(before)
        index = recovery.read_json(catalogue)
        receipt = recovery.read_json(source / index["packages"][0]["receipt"])
        archive = source / receipt["artifact"]
        data = archive.read_bytes()
        archive.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaises(Problem) as failed:
            self.run_batch(plan)
        self.assertEqual(failed.exception.code, "BATCH_FAILED")
        row = self.app.call("batch", {"batch_id": plan["batch_id"]})
        self.assertEqual(row["state"], "FAILED")
        self.assertEqual(row["items"][0]["state"], "FAILED")
        with Store(self.workspace) as store:
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM replicas").fetchone()[0], 0)

    def test_retry_never_counts_one_readback_for_two_targets(self):
        built, targets, plan = self.fixture_plan()
        done = self.run_batch(plan)
        Path(built["path"]).rename(self.base / "source-offline")
        Path(targets[1]["path"]).rename(self.base / "target-offline")
        self.refuse_swapped_result(done)

    def equal_size_selections(self):
        self.file("first/data", b"alpha")
        self.file("second/data", b"bravo")
        built = self.build(self.plan(target=10_240, maximum=100_000))
        root, _, refs = recovery.inspect(built["path"])
        payload = []
        for ref in refs:
            _, _, manifest = recovery.validate_receipt(root, ref, hash_payload=False)
            if any(row["kind"] == "file" for row in recovery.manifest_rows(manifest)):
                payload.append(ref["package_id"])
        self.assertEqual(len(payload), 2)
        dest = self.targets(1)[0]["id"]
        return [dict(bundle=str(root), destination=dest, packages=[p]) for p in payload]

    def test_retry_binds_two_equal_size_selections_on_the_same_target(self):
        copies = self.equal_size_selections()
        done = self.run_batch(self.ready(copies))
        Path(copies[0]["bundle"]).rename(self.base / "source-offline")
        self.refuse_swapped_result(done)

    def test_readable_sibling_kit_does_not_satisfy_the_reviewed_copy(self):
        first, second = self.equal_size_selections()
        left = Path(approved_call(self.app, "copy", first)["path"])
        right = Path(approved_call(self.app, "copy", second)["path"])
        saved = right.rename(self.base / "saved")
        shutil.copytree(left, right)
        for name in ("REPLICA.json", "COPY.json"):
            shutil.copyfile(saved / name, right / name)
        # The archive is internally consistent but contains the wrong package.
        self.assertEqual(recovery.run(right)["selected_package_ids"], first["packages"])
        with self.assertRaises(Problem) as error:
            approved_call(self.app, "copy", second)
        self.assertEqual(error.exception.code, "COPY_CATALOGUE_CHANGED")
        self.assertEqual(recovery.run(right)["selected_package_ids"], first["packages"])
        copies = {Path(row["path"]): row for row in self.app.call("replicas")}
        self.assertIsNone(copies[left]["last_check"])
        self.assertEqual(copies[right]["last_check"]["outcome"], "REVIEW")
        right.rename(self.base / "wrong-copy")
        saved.rename(right)
        self.assertTrue(approved_call(self.app, "copy", second)["reused"])
        copies = {Path(row["path"]): row for row in self.app.call("replicas")}
        self.assertEqual(copies[right]["last_check"]["outcome"], "VERIFIED")

    def test_reconciliation_requires_the_original_receipt_to_match_fresh_readback(self):
        built, targets, _ = self.fixture_plan(count=1)
        args = {"bundle": built["path"], "destination": targets[0]["id"]}
        review = self.app.call("preflight_copy", args)
        with mock.patch.object(batches.destinations, "reconcile_replica", return_value=False):
            approved_call(self.app, "copy", args)
        receipt_path = Path(review["target"]) / "REPLICA.json"
        original = receipt_path.read_bytes()
        receipt = json.loads(original)
        receipt["verification"]["catalogue_sha256"] = "0" * 64
        receipt_path.write_bytes(canonical(receipt))
        with self.assertRaises(Problem) as error:
            approved_call(self.app, "copy", args)
        self.assertEqual(error.exception.code, "REPLICA_RECEIPT")
        self.assertEqual(self.app.call("replicas"), [])
        receipt_path.write_bytes(original)
        reused = approved_call(self.app, "copy", args)
        self.assertTrue(reused["catalogue_reconciled"])
        self.assertEqual(reused["replica_id"], receipt["id"])

    def refuse_swapped_result(self, done):
        self.assertEqual(done["state"], "COMPLETE")
        first, second = [row["result"]["replica_id"] for row in done["items"]]
        self.assertNotEqual(first, second)
        ident = done["id"]
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE archive_batch_items SET result=(SELECT result FROM archive_batch_items "
                "WHERE batch_id=? AND ordinal=0) WHERE batch_id=? AND ordinal=1",
                (ident, ident),
            )
            store.commit()
        review = self.app.call("preflight_batch_copy", {"batch_id": ident})
        self.assertEqual([r["state"] for r in review["items"]], ["READY", "FAILED"])
        self.assertEqual(review["items"][1]["error"]["code"], "BATCH_RESULT_CHANGED")
        with self.assertRaises(Problem) as failure:
            self.run_batch(batch_id=ident)
        self.assertEqual(failure.exception.code, "BATCH_FAILED")
        self.assertEqual(self.app.call("batch", {"batch_id": ident})["state"], "PARTIAL")
        self.assertEqual({r["id"] for r in self.app.call("replicas")}, {first, second})

    def test_completed_target_corruption_is_not_replaced_on_retry(self):
        _, _, plan = self.fixture_plan(1)
        done = self.run_batch(plan)
        root = Path(done["items"][0]["result"]["path"])
        receipt_path = recovery.read_json(root / "ARCHIVE.json")["packages"][0]["receipt"]
        artifact = root / recovery.read_json(root / receipt_path)["artifact"]
        data = artifact.read_bytes()
        artifact.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        changed_hash = hash_file(artifact)
        with self.assertRaises(Problem) as failed:
            self.run_batch(batch_id=done["id"])
        self.assertEqual(failed.exception.code, "BATCH_FAILED")
        self.assertEqual(hash_file(artifact), changed_hash)
        item = self.app.call("batch", {"batch_id": done["id"]})["items"][0]
        self.assertEqual(item["result"]["replica_id"], done["items"][0]["result"]["replica_id"])
        self.assertEqual(item["state"], "FAILED")

    def degraded_parity_retry(self, corrupt):
        self.file("payload", b"ordinary archive bytes")
        original_check = parity.check_options

        def modeled_parity(folder, artifact, manifest, relative_folder, percent, progress, **kw):
            # This regression exercises sealed-object closure, not PAR2 coding.
            # The native PAR2 tests separately exercise actual tool output.
            result = []
            for name, role in (
                ("recovery.par2", "par2-index"),
                ("recovery.vol0+1.par2", "par2-volume"),
            ):
                target = folder / name
                target.write_bytes(("modeled sealed " + role).encode())
                result.append(
                    {
                        "path": relative_folder + "/" + name,
                        "role": role,
                        "bytes": target.stat().st_size,
                        "sha256": hash_file(target),
                    }
                )
            return result

        with mock.patch.object(
            parity,
            "check_options",
            side_effect=lambda percent, **kw: original_check(percent, require_tool=False),
        ), mock.patch.object(parity, "create", modeled_parity):
            built = self.build(parity_percent=5)
        target = self.targets(1)[0]
        plan = self.ready([{"bundle": built["path"], "destination": target["id"]}])
        result = self.run_batch(plan)
        item = result["items"][0]
        copied = Path(item["result"]["path"])
        index = recovery.read_json(copied / "ARCHIVE.json")
        receipt = recovery.read_json(copied / index["packages"][0]["receipt"])
        sidecar = copied / receipt["sidecars"][0]["path"]
        before = sidecar.read_bytes()
        if corrupt:
            sidecar.write_bytes(b"X" * len(before))
        else:
            sidecar.unlink()
        # A direct retry (also the path after publication but before the batch
        # journal commit) must enforce the same contract as a recorded retry.
        with self.assertRaises(Problem) as direct:
            approved_call(self.app, "copy", {"bundle": built["path"], "destination": target["id"]})
        self.assertEqual(direct.exception.code, "COPY_REPLICA_DEGRADED")
        replica_id = item["result"]["replica_id"]
        events = self.app.call("replica_history", {"replica_id": replica_id})
        self.assertEqual([(e["kind"], e["state"]) for e in events["rows"]], [("copy", "FAILED")])
        self.assertEqual(self.app.call("replicas")[0]["last_check"]["outcome"], "REVIEW")
        Path(built["path"]).rename(self.base / "source-offline")
        self.assertEqual(recovery.run(copied)["parity_state"], "DEGRADED")
        with self.assertRaises(Problem) as error:
            self.run_batch(batch_id=result["id"])
        self.assertEqual(error.exception.code, "BATCH_FAILED")
        failed = self.app.call("batch", {"batch_id": result["id"]})
        self.assertEqual(failed["items"][0]["state"], "FAILED")
        self.assertEqual(failed["items"][0]["error"]["code"], "BATCH_REPLICA_DEGRADED")
        events = self.app.call("replica_history", {"replica_id": replica_id})
        self.assertEqual(events["rows"][0]["kind"], "batch_item")
        self.assertEqual(events["rows"][0]["state"], "FAILED")
        self.assertEqual(failed["items"][0]["result"]["replica_id"], item["result"]["replica_id"])
        self.assertEqual(
            sidecar.read_bytes() if sidecar.exists() else None,
            b"X" * len(before) if corrupt else None,
        )
        sidecar.write_bytes(before)
        retried = self.run_batch(batch_id=result["id"])
        self.assertEqual(retried["state"], "COMPLETE")
        self.assertEqual(self.app.call("replicas")[0]["last_check"]["outcome"], "VERIFIED")

    def test_completed_target_missing_parity_cannot_complete_batch_retry(self):
        self.degraded_parity_retry(False)

    def test_completed_target_changed_parity_cannot_complete_batch_retry(self):
        self.degraded_parity_retry(True)

    def test_controlled_cancel_keeps_completed_target_and_allows_reviewed_retry(self):
        _, _, plan = self.fixture_plan()
        progress = Progress()
        original = batches.destinations.copy

        def cancel_after_publication(*args, **kw):
            result = original(*args, **kw)
            progress.cancelled.set()
            return result

        with mock.patch.object(batches.destinations, "copy", cancel_after_publication):
            with self.assertRaises(Problem) as cancelled:
                self.run_batch(plan, progress=progress)
        self.assertEqual(cancelled.exception.code, "CANCELLED")
        row = self.app.call("batch", {"batch_id": plan["batch_id"]})
        self.assertEqual(row["state"], "CANCELLED")
        self.assertEqual([x["state"] for x in row["items"]], ["COMPLETE", "CANCELLED"])
        self.assertTrue(Path(row["items"][0]["result"]["path"]).is_dir())
        self.assertEqual(self.run_batch(batch_id=row["id"])["state"], "COMPLETE")

    def test_primary_copy_failure_survives_secondary_journal_failure(self):
        _, _, plan = self.fixture_plan(1)
        original = batches._item_state

        def fail_record(store, batch_id, ordinal, state, **kw):
            if state == "FAILED":
                raise OSError("controlled journal failure")
            return original(store, batch_id, ordinal, state, **kw)

        with mock.patch.object(
            batches.destinations, "copy", side_effect=Problem("PRIMARY", "copy failed")
        ), mock.patch.object(batches, "_item_state", fail_record):
            with self.assertRaises(Problem) as failure:
                self.run_batch(plan)
        self.assertEqual(failure.exception.code, "PRIMARY")
        self.assertIn("controlled journal", failure.exception.detail["batch_journal_error"])
        self.assertEqual(
            self.app.call("batch", {"batch_id": plan["batch_id"]})["state"], "INTERRUPTED"
        )

    def test_imported_batch_evidence_cannot_execute(self):
        _, _, plan = self.fixture_plan(1)
        result = self.run_batch(plan)
        archive = self.base / "batch.ap20"
        approved_call(self.app, "export", {"output": str(archive)})
        output = self.base / "imported"
        approved_call(self.app, "import", {"input": str(archive), "output": str(output)})
        imported = reviewed_app(output)
        shown = imported.call("batch", {"batch_id": result["id"]})
        self.assertEqual(shown["local_authority"], 0)
        self.assertTrue(shown["items"][0]["result"]["lineage_id"])
        with self.assertRaises(Problem) as refused:
            imported.call("preflight_batch_copy", {"batch_id": result["id"]})
        self.assertEqual(refused.exception.code, "BATCH_IMPORTED")

    def test_cli_direct_wait_and_queued_completion_have_explicit_outcomes(self):
        built, _, plan = self.fixture_plan(1)
        manifest = self.base / "manifest.json"
        manifest.write_text(json.dumps(plan))
        source = Path(built["path"])
        offline = self.base / "offline"
        source.rename(offline)
        waiting = self.invoke("batch", "copy", "--manifest", str(manifest), "--yes")
        self.assertEqual(waiting.returncode, 3, waiting.stdout + waiting.stderr)
        row = json.loads(waiting.stdout)
        self.assertEqual(row["execution_state"], "WAITING")
        self.assertEqual(json.loads(waiting.stderr)["error"]["code"], "BATCH_WAITING")
        offline.rename(source)
        arguments = self.base / "queued.json"
        arguments.write_text(json.dumps({"batch_id": row["id"]}))
        copied = self.invoke(
            "jobs", "submit", "batch_copy", "--arguments", str(arguments), "--yes", "--run"
        )
        self.assertEqual(copied.returncode, 0, copied.stdout + copied.stderr)
        self.assertEqual(json.loads(copied.stdout)["state"], "COMPLETE")
        inspected = self.invoke("batch", "show", row["id"])
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self.assertEqual(json.loads(inspected.stdout)["state"], "COMPLETE")
