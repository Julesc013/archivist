"""Durable queue, cross-process ownership and explicit restart boundaries."""

import os
import json
import contextlib
import io
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

from test_core import Fixture, ROOT
from approval_helpers import approved_arguments, approved_call, external_change, reviewed_app
from archivist.jobs import STOPPED, Coordinator, Journal
from archivist.progress import Progress
from archivist.cli import execute, parser
from archivist.store import Store
from archivist.util import Problem, digest, no_links


class JobTests(Fixture):
    def wait(self, app, ident, states=("COMPLETE",), timeout=5, *, idle_timeout=None):
        now = time.monotonic()
        deadline = now + timeout
        limit = deadline
        previous = None
        row = None
        while now < limit:
            row = app.call("job", {"job_id": ident})
            if row["state"] in states:
                return row
            if row["state"] in STOPPED:
                break
            if idle_timeout is not None:
                # Heartbeats and elapsed time alone do not prove forward progress.
                progress = row.get("progress") or {}
                checkpoint = (
                    row["state"],
                    progress.get("phase"),
                    progress.get("done"),
                    (progress.get("overall") or {}).get("done"),
                )
                if checkpoint != previous:
                    previous = checkpoint
                    limit = min(deadline, now + idle_timeout)
            time.sleep(0.02)
            now = time.monotonic()
        self.fail("Job did not reach {}: {}".format(states, row))

    def wait_for_build(self, app, ident):
        # A shared Intel Mac was already verifying recovery checksums at 30s.
        # Keep the original stall budget and a separate total time bound.
        return self.wait(app, ident, timeout=90, idle_timeout=30)

    def test_build_wait_requires_completion_and_bounded_activity(self):
        def active(done, elapsed=0):
            return {"state": "RUNNING", "progress": {"done": done, "elapsed_seconds": elapsed}}

        complete = {"state": "COMPLETE"}
        for name, ticks, rows, ok in (
            ("slow", [0, 24, 43], [active(1), active(2), complete], True),
            ("heartbeat", [0, 24, 30], [active(1), active(1, 24)], False),
            ("overall bound", [0, 25, 50, 75, 90], [active(n) for n in range(4)], False),
            ("stopped", [0, 1], [active(1), {"state": "FAILED"}], False),
        ):
            with self.subTest(name=name), mock.patch(__name__ + ".time") as clock:
                clock.monotonic.side_effect = ticks
                app = mock.Mock()
                app.call.side_effect = rows
                if ok:
                    self.assertIs(self.wait_for_build(app, "task"), complete)
                else:
                    with self.assertRaisesRegex(AssertionError, "Job did not reach"):
                        self.wait_for_build(app, "task")
                self.assertEqual(app.call.call_count, len(rows))

    def enqueue_scan(self, key=None):
        return self.app.call(
            "job_submit",
            {
                "action": "scan",
                "arguments": approved_arguments(
                    self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
                ),
                "idempotency_key": key,
            },
        )

    def test_job_control_and_completion_do_not_select_intent_or_receipt(self):
        journal = Journal(self.workspace)
        queued = self.enqueue_scan()["id"]
        active = self.enqueue_scan()["id"]
        connection = journal.connection
        reads = set()

        def observe(operation, table, column, *_):
            if operation == sqlite3.SQLITE_READ and table == "jobs":
                reads.add(column)
            return sqlite3.SQLITE_OK

        @contextlib.contextmanager
        def monitor(*args, **kwargs):
            with connection(*args, **kwargs) as store:
                store.db.set_authorizer(observe)
                yield store

        result = {"report": "a" * (2 << 20)}
        with mock.patch.object(journal, "connection", monitor):
            journal.control(queued, "CANCEL")
            attempt = journal.claim(active, "worker")
            self.assertIsNotNone(attempt)
            journal.finish(active, attempt, "COMPLETE", Progress().state(), result)
            self.assertFalse(journal.control(active, "CANCEL")["cancel_requested"])
            journal.recover()
        self.assertIn("state", reads)
        self.assertFalse(reads.intersection({"arguments", "settings_origins", "result"}), reads)
        self.assertEqual(journal.show(active)["result"], result)
        self.assertEqual(journal.show(queued)["state"], "CANCELLED")

    def test_queued_intent_survives_new_application_and_keeps_id(self):
        self.file("kept.txt", b"durable")
        job = self.enqueue_scan()
        self.assertEqual(job["state"], "QUEUED")
        reopened = reviewed_app(self.workspace)
        coordinator = Coordinator(reopened)
        try:
            done = self.wait(reopened, job["id"])
            self.assertEqual(done["attempt_count"], 1)
            self.assertEqual(done["result"]["counts"]["eligible_files"], 1)
            self.assertTrue(done["progress"]["finished"])
        finally:
            coordinator.close()
        self.assertEqual(reviewed_app(self.workspace).call("job", {"job_id": job["id"]}), done)

    def test_unattended_archive_jobs_refuse_replacements_across_restart(self):
        self.file("document.txt", b"original")
        plan = self.plan()
        root = Path(self.build(plan)["path"])
        before = self.app.call("artifact_locations")
        journal = Journal(self.workspace)
        for action, part in (
            ("catalogue_adopt", None),
            ("register_artifacts", "ARCHIVE.json"),
            ("verify", "SHA256SUMS"),
            ("freeze_allocation", "ARCHIVE.json"),
            ("calibrate", None),
        ):
            with self.subTest(action=action):
                arguments = {"bundle": str(root)}
                if action == "freeze_allocation":
                    arguments.update(
                        plan_id=plan["id"], media=[{"id": "copy", "capacity": 1 << 26}]
                    )
                job = journal.enqueue(self.app, action, arguments)
                self.assertNotIn("expected_archive", arguments)
                # Even a byte-identical copy is a different attachment.
                if part is None:
                    removed = root.rename(self.base / ("disconnected-" + action))
                    shutil.copytree(removed, root)
                else:
                    removed = (root / part).rename(self.base / ("old-header-" + action))
                    shutil.copy2(removed, root / part)
                reopened = reviewed_app(self.workspace)
                with self.assertRaises(Problem) as stale:
                    journal.enqueue(reopened, action, job["arguments"])
                self.assertEqual(stale.exception.code, "ARCHIVE_SELECTION_CHANGED")
                coordinator = Coordinator(reopened)
                try:
                    result = self.wait(reopened, job["id"], states=("FAILED", "COMPLETE"))
                    self.assertEqual(result["state"], "FAILED")
                    self.assertEqual(result["error"]["code"], "ARCHIVE_SELECTION_CHANGED")
                finally:
                    coordinator.close()
                self.assertEqual(reopened.call("catalogues")["total"], 0)
                self.assertEqual(reopened.call("artifact_locations"), before)
        # A fresh selection of the new medium still works.
        selected = journal.enqueue(reopened, "catalogue_adopt", arguments)
        coordinator = Coordinator(reopened)
        try:
            self.wait(reopened, selected["id"], timeout=30)
            self.assertEqual(reopened.call("catalogues")["total"], 1)
        finally:
            coordinator.close()

    def test_last_read_replacement_does_not_publish_verification_or_calibration(self):
        from archivist import intent_files, recovery

        self.file("sample.txt", b"same bytes" * 2048)
        built = self.build()
        root = Path(built["path"])
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM measurements")
            store.commit()
        for action, call in (("verify", "run"), ("calibrate", "verify_package")):
            with self.subTest(action=action):
                expected = intent_files.archive_selection(str(root))
                original = getattr(recovery, call)

                def swap():
                    old = self.base / ("old-sums-" + action)
                    if not old.exists():
                        (root / "SHA256SUMS").rename(old)
                        shutil.copy2(old, root / "SHA256SUMS")

                def replace_after_read(*args, **kwargs):
                    result = original(*args, **kwargs)
                    external_change(swap)
                    return result

                with mock.patch.object(recovery, call, side_effect=replace_after_read):
                    with self.assertRaises(Problem) as stale:
                        self.app.call(action, dict(bundle=str(root), expected_archive=expected))
                self.assertEqual(stale.exception.code, "ARCHIVE_SELECTION_CHANGED")
                with Store(self.workspace) as store:
                    self.assertFalse(store.db.execute("SELECT 1 FROM measurements").fetchone())
        measured = self.app.call("calibrate", dict(bundle=str(root)))
        self.assertTrue(measured["payload_verified"])
        self.assertGreater(measured["recorded"], 0)

    def test_stop_at_last_read_prevents_success_and_discards_provisional_measurements(self):
        from archivist import recovery

        self.file("sample.txt", b"one package" * 2048)
        root = self.build()["path"]
        with Store(self.workspace) as store:
            store.db.execute("DELETE FROM measurements")
            store.commit()
        for action, call in (("verify", "run"), ("calibrate", "verify_package")):
            with self.subTest(action=action):
                progress = Progress()
                original = getattr(recovery, call)

                def stop_after_read(*args, **kwargs):
                    result = original(*args, **kwargs)
                    progress.cancelled.set()
                    return result

                with mock.patch.object(recovery, call, side_effect=stop_after_read):
                    with self.assertRaises(Problem) as stopped:
                        self.app.call(action, dict(bundle=root), progress)
                self.assertEqual(stopped.exception.code, "CANCELLED")
                with Store(self.workspace) as store:
                    self.assertFalse(store.db.execute("SELECT 1 FROM measurements").fetchone())

    def test_duplicate_desktop_acknowledgement_never_reloads_arguments_or_results(self):
        args = {"paths": ["unchanged"]}
        key = "completed request"
        journal = Journal(self.workspace)
        job = journal.enqueue(self.app, "verify", args, key)
        attempt = journal.claim(job["id"], "worker")
        receipt = {"payload": "x" * (2 << 20)}
        journal.finish(job["id"], attempt, "COMPLETE", Progress().state(), receipt)
        coordinator = Coordinator(self.app)
        connection = coordinator.journal.connection
        reads = set()

        def observe(operation, table, column, *_):
            if operation == sqlite3.SQLITE_READ and table == "jobs":
                reads.add(column)
            return sqlite3.SQLITE_OK

        @contextlib.contextmanager
        def monitor(*args, **kwargs):
            with connection(*args, **kwargs) as store:
                store.db.set_authorizer(observe)
                yield store

        try:
            with mock.patch.object(coordinator.journal, "connection", monitor):
                self.assertEqual(coordinator.submit("verify", args, idempotency_key=key), job["id"])
                with self.assertRaises(Problem) as caught:
                    coordinator.submit("verify", {"paths": ["changed"]}, idempotency_key=key)
        finally:
            coordinator.close()
        self.assertEqual(caught.exception.code, "IDEMPOTENCY_CONFLICT")
        self.assertIn("intent_digest", reads)
        self.assertFalse(reads.intersection({"arguments", "settings_origins", "result"}), reads)
        self.assertEqual(journal.show(job["id"])["result"], receipt)

    def test_completed_job_defers_only_the_oversized_receipt_and_can_reopen(self):
        from archivist import resources

        journal = Journal(self.workspace)
        key = "large result"
        job = self.enqueue_scan(key)
        attempt = journal.claim(job["id"], "worker")
        result = {"state": "DONE", "report": "x" * (2 << 20)}
        journal.finish(job["id"], attempt, "COMPLETE", Progress().state(), result)
        self.addCleanup(resources.window, fresh=True)
        with mock.patch.object(resources, "headroom", return_value=128 << 20) as available:
            resources.window(fresh=True)
            available.return_value = 8 << 20
            for record in (
                journal.show(job["id"]),
                journal.lookup(key)["job"],
                self.enqueue_scan(key),
            ):
                self.assertEqual(record["state"], "COMPLETE")
                self.assertEqual(record["attempt_count"], 1)
                self.assertEqual(record["arguments"], job["arguments"])
                self.assertTrue(record["result_omitted"])
                self.assertGreater(record["result_bytes"], 2 << 20)
                self.assertNotIn("result", record)
            with mock.patch.object(sqlite3, "sqlite_version_info", (3, 31, 0)):
                legacy = journal.show(job["id"])
                self.assertEqual(legacy["result_bytes"], record["result_bytes"])
                self.assertTrue(legacy["result_omitted"])
            self.assertFalse(journal.reconcile(self.app, job["id"])["may_retry"])
            available.return_value = 128 << 20
            reopened = journal.show(job["id"])
            self.assertNotIn("result_omitted", reopened)
            self.assertEqual(reopened["result"], result)

    def test_control_poller_keeps_only_the_claim_identity(self):
        row = self.enqueue_scan()
        journal = Journal(self.workspace)
        poll = journal.poller(row, row["control_generation"])
        with mock.patch.object(journal, "inbox", return_value=None) as read:
            self.assertIsNone(poll())
        read.assert_called_once_with(
            {"id": row["id"], "intent_digest": row["intent_digest"]}, row["control_generation"]
        )

    def test_idempotent_enqueue_and_conflicting_intent(self):
        first = self.enqueue_scan("browser-request-1")
        second = self.enqueue_scan("browser-request-1")
        self.assertEqual(first["id"], second["id"])
        self.assert_problem(
            "IDEMPOTENCY_CONFLICT",
            "job_submit",
            {
                "action": "scan",
                "arguments": {"root": "other", "approval": first["arguments"]["approval"]},
                "idempotency_key": "browser-request-1",
            },
        )
        self.assertEqual(len(self.app.call("jobs")), 1)

    def test_job_admission_and_restart_follow_available_memory(self):
        from archivist import resources

        class Worker:
            workspace = self.workspace
            executed = []

            def call(self, action, arguments, progress):
                self.executed.append(arguments["paths"])
                return {"seen": len(arguments["paths"])}

        app = Worker()
        journal = Journal(self.workspace)
        batch = {"paths": ["entry/" + "x" * 128] * 8192}
        self.addCleanup(resources.window, fresh=True)
        with mock.patch.object(resources, "headroom", return_value=8 << 20) as free:
            with self.assertRaises(Problem) as small:
                journal.enqueue(app, "verify", batch)
            self.assertEqual(small.exception.code, "REQUEST_SIZE")
            self.assertEqual(journal.list(), [])
            free.return_value = 128 << 20
            job = journal.enqueue(app, "verify", batch)
            self.assertEqual(job["arguments"], batch)
            free.return_value = 8 << 20
            coordinator = Coordinator(app)
            try:
                waited = coordinator.list(job["id"])[0]
                deadline = time.monotonic() + 10
                while waited["state"] in ("RUNNING", "QUEUED") and time.monotonic() < deadline:
                    time.sleep(0.02)
                    waited = coordinator.list(job["id"])[0]
                self.assertEqual(waited["state"], "WAITING")
                self.assertEqual(waited["error"]["code"], "JOB_MEMORY")
                self.assertTrue(waited["arguments_omitted"])
                self.assertNotIn("arguments", waited)
                self.assertEqual(app.executed, [])
                with self.assertRaises(Problem) as stopped:
                    journal.resume(app, job["id"])
                self.assertEqual(stopped.exception.code, "JOB_MEMORY")
                free.return_value = 128 << 20
                self.assertEqual(
                    journal.resume(app, job["id"])["intent_digest"], job["intent_digest"]
                )
                done = self.wait(self.app, job["id"], timeout=10)
                self.assertEqual(done["arguments"], batch)
                self.assertEqual(done["result"], {"seen": len(batch["paths"])})
                self.assertEqual(app.executed, [batch["paths"]])
            finally:
                coordinator.close()

    def test_effective_arguments_are_deep_frozen_with_provenance(self):
        class Configured:
            workspace = self.workspace
            resolve_arguments = True

            def call(self, action, args):
                return {
                    "arguments": {"root": "fixed", "nested": [1], "approval": "fixture-model-only"},
                    "settings_revision": 7,
                    "origins": {"acquisition.backend": "workspace"},
                }

        journal = Journal(self.workspace)
        row = journal.enqueue(Configured(), "scan", {})
        row["arguments"]["nested"].append(99)
        saved = journal.show(row["id"])
        self.assertEqual(
            saved["arguments"],
            {
                "root": str(no_links(Path("fixed"), missing_ok=True)),
                "nested": [1],
                "approval": "fixture-model-only",
            },
        )
        self.assertEqual(saved["settings_revision"], 7)
        self.assertEqual(saved["settings_origins"]["acquisition.backend"], "workspace")

    def test_relative_restore_intent_survives_retry_and_worker_with_different_cwd(self):
        self.file("document.txt", b"original reviewed contents")
        self.build()
        other = self.base / "different-cwd"
        other.mkdir()
        (other / "build").mkdir()
        (other / "build" / "foreign.txt").write_bytes(b"do not inspect or replace")
        arguments = self.base / "restore-arguments.json"
        arguments.write_text(json.dumps({"bundle": "build", "output": "restored"}))
        command = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--yes",
            "--workspace",
            str(self.workspace),
            "--json",
            "--quiet",
            "jobs",
        ]
        queued = subprocess.run(
            command + ["submit", "restore", "--arguments", str(arguments), "--yes"],
            cwd=str(self.base),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(queued.returncode, 0, queued.stderr)
        row = json.loads(queued.stdout)
        expected = {
            "bundle": str(no_links(self.base / "build")),
            "output": str(no_links(self.base / "restored", missing_ok=True)),
        }
        self.assertEqual({key: row["arguments"][key] for key in expected}, expected)
        journal = Journal(self.workspace)
        journal.claim(row["id"], "stopped-before-restoration")
        journal.recover()
        retried = subprocess.run(
            command + ["resume", row["id"]],
            cwd=str(other),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(retried.returncode, 0, retried.stderr)
        resumed = json.loads(retried.stdout)
        self.assertEqual(resumed["arguments"], row["arguments"])
        self.assertEqual(resumed["intent_digest"], row["intent_digest"])
        executed = subprocess.run(
            command + ["run"],
            cwd=str(other),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(executed.returncode, 0, executed.stderr)
        done = self.app.call("job", {"job_id": row["id"]})
        self.assertEqual(done["state"], "COMPLETE", done)
        self.assertEqual(done["attempt_count"], 2)
        restored = list((self.base / "restored").rglob("document.txt"))
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].read_bytes(), b"original reviewed contents")
        self.assertFalse((other / "restored").exists())
        self.assertEqual(
            (other / "build" / "foreign.txt").read_bytes(), b"do not inspect or replace"
        )

    def test_nested_collection_and_transport_paths_are_frozen_without_changing_ids(self):
        journal = Journal(self.workspace)
        root = Path.cwd()
        cases = (
            (
                "preflight_collection_restore",
                {
                    "bundles": ["staged/a", "staged/b"],
                    "output": "restore",
                    "session": None,
                    "packages": ["P000001"],
                },
                {
                    "bundles": [str(root / "staged/a"), str(root / "staged/b")],
                    "output": str(root / "restore"),
                    "session": None,
                    "packages": ["P000001"],
                    "native_metadata": "native",
                },
            ),
            (
                "transport_write",
                {
                    "bundles": ["staged/a"],
                    "media": [
                        {
                            "id": "tape/name",
                            "path": "images/one",
                            "capacity": 100000,
                            "volume_id": "a" * 32,
                        }
                    ],
                    "approval": "kept-approval",
                },
                {
                    "bundles": [str(root / "staged/a")],
                    "media": [
                        {
                            "id": "tape/name",
                            "path": str(root / "images/one"),
                            "capacity": 100000,
                            "volume_id": "a" * 32,
                        }
                    ],
                    "approval": "kept-approval",
                },
            ),
            (
                "preflight_transport_read",
                {"image": "images/one", "output": "decoded", "expected_volume": "b" * 32},
                {
                    "image": str(root / "images/one"),
                    "output": str(root / "decoded"),
                    "expected_volume": "b" * 32,
                },
            ),
        )
        for action, args, expected in cases:
            with self.subTest(action=action):
                original = json.loads(json.dumps(args))
                row = journal.enqueue(self.app, action, args)
                self.assertEqual(row["arguments"], expected)
                self.assertEqual(args, original)

    def test_delayed_health_probe_cannot_follow_a_replaced_device_node(self):
        from archivist import health
        from test_health_v21 import result

        args = {"device": "/dev/example"}
        journal = Journal(self.workspace)
        with mock.patch.object(
            health, "_device_node", return_value="first"
        ) as node, mock.patch.object(
            health.shutil, "which", return_value="smartctl"
        ), mock.patch.object(
            health,
            "run_tool",
            side_effect=[result("smartctl 7.5"), result('{"smart_status":{"passed":true}}')],
        ) as run:
            job = journal.enqueue(self.app, "drive_health", args)
            run.assert_not_called()
            node.return_value = "replacement"
            reopened = reviewed_app(self.workspace)
            coordinator = Coordinator(reopened)
            try:
                stopped = self.wait(reopened, job["id"], states=("FAILED", "COMPLETE"))
                self.assertEqual(stopped["state"], "FAILED")
                self.assertEqual(stopped["error"]["code"], "HEALTH_CHANGED")
            finally:
                coordinator.close()
            run.assert_not_called()
            with self.assertRaises(Problem) as stale:
                journal.enqueue(reopened, "drive_health", job["arguments"])
            self.assertEqual(stale.exception.code, "HEALTH_CHANGED")
            fresh = journal.enqueue(reopened, "drive_health", args)
            coordinator = Coordinator(reopened)
            try:
                self.wait(reopened, fresh["id"])
            finally:
                coordinator.close()
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args[0][0][-1], args["device"])

    def test_connected_fit_retains_the_selected_attachment_until_the_worker_starts(self):
        self.file("sample", b"planned")
        plan = self.plan()
        self.build(plan)
        bay = self.base / "bay"
        first = approved_call(self.app, "destination", dict(path=str(bay), label="Copy"))
        args = dict(plan_id=plan["id"], collection=True, media=[dict(destination_id=first["id"])])
        journal = Journal(self.workspace)
        job = journal.enqueue(self.app, "freeze_allocation", args)
        preview = journal.enqueue(
            self.app, "collection_allocate", dict(plan_id=plan["id"], media=args["media"])
        )
        self.assertEqual(
            preview["arguments"]["expected_attachments"], job["arguments"]["expected_attachments"]
        )
        self.assertNotIn("expected_attachments", args)
        moved = bay.rename(self.base / "other-bay")
        current = approved_call(self.app, "destination", dict(path=str(moved), label="Copy"))
        self.assertEqual(current["id"], first["id"])
        reopened = reviewed_app(self.workspace)
        coordinator = Coordinator(reopened)
        try:
            for queued in (job, preview):
                stale = self.wait(reopened, queued["id"], states=("FAILED", "COMPLETE"))
                self.assertEqual(stale["state"], "FAILED")
                self.assertEqual(stale["error"]["code"], "DEST_CHANGED")
            with Store(self.workspace) as store:
                self.assertIsNone(store.one("SELECT 1 FROM frozen_selections"))
            with self.assertRaises(Problem) as retry:
                journal.enqueue(reopened, "freeze_allocation", job["arguments"])
            self.assertEqual(retry.exception.code, "DEST_CHANGED")
            ident = coordinator.submit("freeze_allocation", args)
            fresh = self.wait(reopened, ident)
            self.assertNotEqual(fresh["intent_digest"], job["intent_digest"])
            report = fresh["result"]
            self.assertTrue(report["media"][0]["copy_groups"][0]["copy_ready"])
        finally:
            coordinator.close()

    def test_queued_pool_save_cannot_follow_a_new_attachment_of_the_same_volume(self):
        bay = self.base / "bay"

        def register(media_id):
            return approved_call(
                self.app, "destination", dict(path=str(bay), label=media_id, media_id=media_id)
            )

        first = register("A")
        args = dict(label="Stage", members=[dict(destination_id=first["id"])])
        journal = Journal(self.workspace)
        job = journal.enqueue(self.app, "staging_pool_save", args)
        self.assertNotIn("expected_attachments", args)
        bay.rename(self.base / "disk-a")
        register("B")
        bay.rename(self.base / "disk-b")
        (self.base / "disk-a").rename(bay)
        self.assertEqual(register("A")["id"], first["id"])
        reopened = reviewed_app(self.workspace)
        with self.assertRaises(Problem) as stale:
            journal.enqueue(reopened, "staging_pool_save", job["arguments"])
        self.assertEqual(stale.exception.code, "STAGING_CHANGED")
        coordinator = Coordinator(reopened)
        try:
            stopped = self.wait(reopened, job["id"], states=("FAILED", "COMPLETE"))
            self.assertEqual(stopped["state"], "FAILED")
            self.assertEqual(stopped["error"]["code"], "STAGING_CHANGED")
        finally:
            coordinator.close()
        with Store(self.workspace) as store:
            self.assertIsNone(store.one("SELECT id FROM staging_pools"))
        fresh = journal.enqueue(reopened, "staging_pool_save", args)
        self.assertNotEqual(
            fresh["arguments"]["expected_attachments"], job["arguments"]["expected_attachments"]
        )
        coordinator = Coordinator(reopened)
        try:
            saved = self.wait(reopened, fresh["id"], states=("FAILED", "COMPLETE"))
            self.assertEqual(saved["state"], "COMPLETE")
            self.assertEqual(saved["result"]["members"][0]["volume_id"], first["id"])
        finally:
            coordinator.close()

    def test_foreign_efu_root_and_configuration_names_are_not_host_paths(self):
        journal = Journal(self.workspace)
        root = r"E:\\Offline Archive"
        listing = self.efu([])
        previous = Path.cwd()
        try:
            os.chdir(self.base)
            args = approved_arguments(self.app, "import_efu", {"input": listing.name, "root": root})
            imported = journal.enqueue(self.app, "import_efu", args)
        finally:
            os.chdir(previous)
        self.assertEqual(imported["arguments"]["root"], root)
        self.assertEqual(imported["arguments"]["input"], str(listing))
        disk = approved_call(
            self.app, "destination", dict(path=str(self.base / "disk"), label="Registered")
        )
        pool = {
            "label": "relative/label",
            "members": [{"destination_id": disk["id"], "subdir": "relative/staging"}],
        }
        queued = journal.enqueue(self.app, "staging_pool_save", pool)["arguments"]
        self.assertRegex(queued.pop("expected_attachments"), r"^[0-9a-f]{64}$")
        self.assertEqual(queued, pool)
        settings = {
            "changes": {"tools.everything.executable": "tools/es.exe"},
            "expected_revision": 0,
        }
        settings = approved_arguments(self.app, "settings_update", settings)
        self.assertEqual(
            journal.enqueue(self.app, "settings_update", settings)["arguments"], settings
        )

    def test_explicit_tool_path_freezes_but_unknown_path_command_stays_a_token(self):
        journal = Journal(self.workspace)
        selected = self.base / "tool-bin" / "es.exe"
        selected.parent.mkdir()
        selected.write_bytes(b"test-only resolver identity; never executed")
        with mock.patch("archivist.jobs.shutil.which", return_value=str(selected)) as resolver:
            row = journal.enqueue(
                self.app,
                "scan",
                {"root": str(self.source), "es": "es.exe", "approval": "fixture-path-freeze-only"},
            )
            resolver.assert_called_once_with("es.exe")
        self.assertEqual(row["arguments"]["es"], str(no_links(selected)))
        with mock.patch("archivist.jobs.shutil.which", return_value=None):
            row = journal.enqueue(
                self.app,
                "scan",
                {
                    "root": str(self.source),
                    "es": "missing-es.exe",
                    "approval": "fixture-path-freeze-only",
                },
            )
        self.assertEqual(row["arguments"]["es"], "missing-es.exe")
        row = journal.enqueue(
            self.app,
            "scan",
            {
                "root": str(self.source),
                "es": "tools/es.exe",
                "approval": "fixture-path-freeze-only",
            },
        )
        self.assertEqual(row["arguments"]["es"], str(Path.cwd() / "tools/es.exe"))

    def test_job_freezing_rejects_user_link_instead_of_adopting_its_target(self):
        link = self.base / "linked-source"
        try:
            os.symlink(str(self.source), str(link), target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Creating a directory symlink requires an unavailable host capability")
        self.assert_problem(
            "LINK_PATH", "job_submit", {"action": "scan", "arguments": {"root": str(link)}}
        )
        self.assertEqual(self.app.call("jobs"), [])

    def test_no_second_coordinator_can_recover_or_steal_live_attempt(self):
        coordinator = Coordinator(self.app)
        try:
            with self.assertRaises(Problem) as error:
                Coordinator(reviewed_app(self.workspace))
            self.assertEqual(error.exception.code, "BUSY")
        finally:
            coordinator.close()
        replacement = Coordinator(self.app)
        replacement.close()

    def test_rollback_journal_scan_build_and_busy_progress_are_safe(self):
        from archivist.compat import workspace_journal_mode

        self.file("rollback.txt", b"safe rollback journal" * 100)
        with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
            self.assertEqual(workspace_journal_mode(), "delete")
            app = reviewed_app(self.base / "rollback-workspace")
            journal = Journal(app.workspace)
            scan_job = journal.enqueue(
                app,
                "scan",
                approved_arguments(
                    app, "scan", {"root": str(self.source), "backend": "filesystem"}
                ),
            )
            coordinator = Coordinator(app)
            try:
                scan = self.wait(app, scan_job["id"])["result"]
                plan = approved_call(
                    app,
                    "plan",
                    {
                        "snapshots": [scan["snapshot_id"]],
                        "policy": {
                            "minimum": 0,
                            "target": 2_000_000,
                            "maximum": 4_000_000,
                            "codec": "none",
                        },
                    },
                )
                args = {"plan_id": plan["id"], "output": str(self.base / "rollback-build")}
                args["approval"] = app.call("preflight_build", args)["approval"]
                build = journal.enqueue(app, "build", args)
                row = self.wait_for_build(app, build["id"])
                self.assertFalse(
                    any(
                        event["code"] == "PROGRESS_OBSERVER_FAILED"
                        for event in row["progress"]["events"]
                    )
                )
                self.assertEqual(row["result"]["state"], "COMPLETE")
            finally:
                coordinator.close()
            with Store(app.workspace) as store:
                self.assertEqual(store.db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                self.assertEqual(store.db.execute("PRAGMA synchronous").fetchone()[0], 2)
                self.assertEqual(store.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_new_client_can_cancel_a_real_writer_in_another_process(self):
        script = """
import sys, time
from pathlib import Path
from archivist.application import Application
from archivist.jobs import Coordinator
app=Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
def payload(store, action, args, progress):
    progress.phase('Controlled writer fixture')
    print('RUNNING', flush=True)
    while True:
        progress.check()
        time.sleep(0.01)
app._write=payload
coordinator=Coordinator(app)
try:
    args={'root':sys.argv[2], 'backend':'filesystem'}
    args['approval']=app.call('preflight_scan', args)['approval']
    ident=coordinator.submit('scan', args)
    print(ident, flush=True)
    while coordinator.busy():
        time.sleep(0.02)
finally:
    coordinator.close()
"""
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(self.workspace), str(self.source)],
            cwd=str(ROOT),
            env=dict(os.environ, PYTHONPATH=str(ROOT)),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            lines = [process.stdout.readline().strip(), process.stdout.readline().strip()]
            self.assertIn("RUNNING", lines)
            ident = next(line for line in lines if line.startswith("task-"))
            independent_client = reviewed_app(self.workspace)
            self.assertTrue(
                independent_client.call("job_cancel", {"job_id": ident})["cancel_requested"]
            )
            _, error = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(
                independent_client.call("job", {"job_id": ident})["state"], "CANCELLED"
            )
            self.assertEqual(independent_client.call("history")[0]["state"], "CANCELLED")
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_job_arguments_match_the_complete_parser(self):
        complete = parser()
        jobs = parser(jobs_only=True)
        for args in (
            ["list"],
            ["list", "--limit", "9", "--offset", "4"],
            ["events", "id", "--after", "10"],
            ["submit", "scan", "--arguments", "input.json", "--idempotency-key", "k", "--run"],
            ["run", "--watch"],
            *([action, "id"] for action in ("show", "follow", "cancel", "pause", "resume")),
            ["retry", "id"],
            ["reconcile", "id"],
            *(
                [action, "id", "--expected-generation", "2", "--expected-state", "PAUSED"]
                for action in ("pause", "cancel", "retry", "resume", "reconcile")
            ),
        ):
            with self.subTest(args=args):
                argv = ["jobs", *args]
                self.assertEqual(complete.parse_args(argv), jobs.parse_args(argv))

    def test_cli_generation_matches_the_service_and_stop_only_route(self):
        ident = self.enqueue_scan()["id"]

        def control(action, generation, state):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                execute(
                    [
                        "--yes",
                        "--workspace",
                        str(self.workspace),
                        "--json",
                        "jobs",
                        action,
                        ident,
                        "--expected-generation",
                        str(generation),
                        "--expected-state",
                        state,
                    ]
                )
            return json.loads(output.getvalue())

        self.assertTrue(control("pause", 1, "QUEUED")["pause_requested"])
        self.assertEqual(control("reconcile", 1, "PAUSED")["control_generation"], 1)
        self.assertEqual(control("retry", 1, "PAUSED")["control_generation"], 2)
        for action in ("cancel", "pause", "retry", "reconcile"):
            with self.subTest(action=action), self.assertRaises(Problem) as raised:
                control(action, 1, "QUEUED")
            self.assertEqual(raised.exception.code, "JOB_CHANGED")
        self.assertTrue(control("cancel", 2, "QUEUED")["cancel_requested"])

    def test_cli_control_interrupts_exclusive_sql_without_waiting_for_its_transaction(self):
        script = """
import sys, time, sqlite3
from pathlib import Path
sqlite3.sqlite_version_info=(3,40,1)
from archivist.application import Application
from archivist.jobs import Coordinator
app=Application(Path(sys.argv[1]), workspace_approval=Application.review_workspace(Path(sys.argv[1]))["approval"])
def payload(store, action, args, progress):
    store.db.execute('BEGIN EXCLUSIVE')
    print('EXCLUSIVE', flush=True)
    try:
        store.db.execute('WITH RECURSIVE n(x) AS (SELECT 0 UNION ALL SELECT x+1 FROM n '
                         'WHERE x<1000000000) SELECT sum(x) FROM n').fetchone()
    except sqlite3.OperationalError as exc:
        if 'interrupt' in str(exc).lower():
            print('QUERY_INTERRUPTED', flush=True)
        raise
app._write=payload
coordinator=Coordinator(app)
try:
    args={'root':sys.argv[2], 'backend':'filesystem'}
    args['approval']=app.call('preflight_scan', args)['approval']
    ident=coordinator.submit('scan', args)
    print(ident, flush=True)
    while coordinator.busy():
        time.sleep(0.02)
finally:
    coordinator.close()
"""
        workspace = self.base / "exclusive-workspace"
        environment = dict(os.environ, PYTHONPATH=str(ROOT))
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(workspace), str(self.source)],
            cwd=str(ROOT),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            lines = [process.stdout.readline().strip(), process.stdout.readline().strip()]
            self.assertIn("EXCLUSIVE", lines)
            ident = next(line for line in lines if line.startswith("task-"))
            control_script = """
import sys, time
start = time.monotonic()
import sqlite3
sqlite3.sqlite_version_info = (3, 40, 1)
from archivist.cli import main
loaded = time.monotonic()
main()
sent = time.monotonic()
print(f"imports={loaded-start:.3f}s control={sent-loaded:.3f}s", file=sys.stderr)
for module in ('_version', 'trial', 'inventory', 'planning', 'compression',
               'media_profiles', 'preservation', 'membership', 'cli_arguments'):
    if 'archivist.' + module in sys.modules:
        raise AssertionError('Unrelated startup work during cancellation: ' + module)
"""
            started = time.monotonic()
            control = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    control_script,
                    "--yes",
                    "--workspace",
                    str(workspace),
                    "--json",
                    "jobs",
                    "cancel",
                    ident,
                ],
                cwd=str(ROOT),
                env=environment,
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(control.returncode, 0, control.stderr)
            self.assertTrue(json.loads(control.stdout)["cancel_requested"])
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 3, f"CLI took {elapsed:.3f}s including {control.stderr}")
            remaining, error = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 0, error)
            self.assertIn("QUERY_INTERRUPTED", remaining)
            with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
                app = reviewed_app(workspace)
                row = app.call("job", {"job_id": ident})
                self.assertEqual(row["state"], "CANCELLED")
                self.assertEqual(row["error"]["code"], "CANCELLED")
                self.assertEqual(app.call("history")[0]["state"], "CANCELLED")
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_inbox_survives_uncommitted_sql_and_stale_generation_cannot_cancel_retry(self):
        with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
            app = reviewed_app(self.base / "inbox-workspace")
            journal = Journal(app.workspace)
            row = journal.enqueue(
                app,
                "scan",
                approved_arguments(
                    app, "scan", {"root": str(self.source), "backend": "filesystem"}
                ),
            )
            journal.claim(row["id"], "terminated-fixture")
            with Store(app.workspace) as writer:
                writer.db.execute("BEGIN EXCLUSIVE")
                with self.assertRaises(Problem) as stale:
                    journal.control(row["id"], "CANCEL", expected_generation=2)
                self.assertEqual(stale.exception.code, "JOB_CHANGED")
                accepted = journal.control(
                    row["id"], "CANCEL", expected_generation=1, expected_state="QUEUED"
                )
                self.assertEqual(accepted["acceptance"], "DURABLE_INBOX")
                self.assertLess(journal.inbox_path(row["id"]).stat().st_size, 16384)
                writer.db.rollback()
            coordinator = Coordinator(app)
            try:
                stopped = self.wait(app, row["id"], ("INTERRUPTED",))
                self.assertEqual(stopped["control_generation"], 1)
                app.call("job_resume", {"job_id": row["id"]})
                done = self.wait(app, row["id"])
                self.assertEqual(done["control_generation"], 2)
                self.assertEqual(done["attempt_count"], 2)
                events = app.call("job_events", {"job_id": row["id"]})["events"]
                self.assertEqual(sum(event["kind"] == "CANCEL_REQUESTED" for event in events), 1)
            finally:
                coordinator.close()

    def test_imported_jobs_cannot_regain_execution_authority_by_resume(self):
        row = self.enqueue_scan()
        exported = self.base / "jobs.ap20"
        imported = self.base / "imported-jobs"
        approved_call(self.app, "export", {"output": str(exported)})
        approved_call(self.app, "import", {"input": str(exported), "output": str(imported)})
        app = reviewed_app(imported)
        saved = app.call("job", {"job_id": row["id"]})
        self.assertFalse(saved["local_authority"])
        with self.assertRaises(Problem) as error:
            app.call("job_resume", {"job_id": row["id"]})
        self.assertEqual(error.exception.code, "JOB_REVIEW")
        self.assertIn("new local job", str(error.exception))

    def test_real_process_death_is_interrupted_and_never_replayed(self):
        job = self.enqueue_scan()
        script = """
import sys, time
from pathlib import Path
from archivist.application import Application
from archivist.jobs import Journal
from archivist.util import locked
workspace=Path(sys.argv[1])
Application(workspace, workspace_approval=Application.review_workspace(workspace)['approval'])
with locked(workspace/'.jobs.lock'):
    journal=Journal(workspace)
    journal.claim(sys.argv[2], 'process-death-fixture')
    print('claimed', flush=True)
    time.sleep(60)
"""
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(self.workspace), job["id"]],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(process.stdout.readline().strip(), "claimed")
            process.kill()
            process.communicate(timeout=5)
            coordinator = Coordinator(reviewed_app(self.workspace))
            try:
                row = self.wait(self.app, job["id"], ("INTERRUPTED",))
                self.assertEqual(row["attempts"][0]["state"], "INTERRUPTED")
                time.sleep(0.1)
                self.assertEqual(self.app.call("scans"), [])
                self.app.call("job_resume", {"job_id": job["id"]})
                done = self.wait(self.app, job["id"])
                self.assertEqual(done["attempt_count"], 2)
                self.assertEqual(len(self.app.call("scans")), 1)
            finally:
                coordinator.close()
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=5)

    def test_cross_client_running_pause_is_durable_and_not_completion(self):
        started = threading.Event()

        class Payload:
            workspace = self.workspace

            def call(self, action, args, progress):
                started.set()
                progress.phase("Fixture", None, "entries")
                while True:
                    progress.advance(1)
                    time.sleep(0.01)

        coordinator = Coordinator(Payload())
        try:
            ident = coordinator.submit(
                "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
            self.assertTrue(started.wait(2))
            reviewed_app(self.workspace).call("job_pause", {"job_id": ident})
            row = self.wait(self.app, ident, ("PAUSED",))
            self.assertEqual(row["error"]["code"], "PAUSED")
            self.assertTrue(row["progress"]["finished"])
            self.assertEqual(row["attempts"][0]["state"], "PAUSED")
        finally:
            coordinator.close()

    def test_delayed_controls_and_retry_cannot_target_a_later_queue_generation(self):
        job = self.enqueue_scan()
        ident = job["id"]
        ref = dict(job_id=ident, expected_generation=job["control_generation"])
        self.app.call("job_pause", ref)
        report = self.app.call("job_reconcile", ref)
        # Pause and retry twice before claim. Neither the attempt count nor
        # the stopped state can distinguish these two reviews.
        self.app.call("job_resume", ref)
        self.app.call("job_pause", dict(job_id=ident))
        before = self.app.call("job", dict(job_id=ident))
        self.assertEqual((report["state"], report["attempt_count"]), ("PAUSED", 0))
        self.assertEqual((before["state"], before["attempt_count"]), ("PAUSED", 0))
        self.assert_problem("JOB_CHANGED", "job_resume", ref)
        self.assert_problem("JOB_CHANGED", "job_reconcile", ref)
        self.assert_problem("JOB_CHANGED", "job_cancel", ref)
        self.assertEqual(self.app.call("job", dict(job_id=ident)), before)
        current = dict(job_id=ident, expected_generation=before["control_generation"])
        self.app.call("job_resume", current)
        self.assert_problem("JOB_CHANGED", "job_pause", current)
        row = self.app.call("job", dict(job_id=ident))
        self.assertEqual(row["state"], "QUEUED")
        self.assertEqual(row["control_generation"], 3)
        self.assertEqual(report["control_generation"], 1)

    def test_another_client_can_requeue_and_pause_during_retry_review(self):
        ident = self.enqueue_scan()["id"]
        ref = {"job_id": ident}
        self.app.call("job_pause", ref)
        journal = Journal(self.workspace)
        stale = journal.reconcile(self.app, ident)
        self.app.call("job_resume", ref)
        self.app.call("job_pause", ref)
        with mock.patch.object(journal, "reconcile", return_value=stale), self.assertRaises(
            Problem
        ) as caught:
            journal.resume(self.app, ident)
        self.assertEqual(caught.exception.code, "JOB_CHANGED")
        current = journal.show(ident)
        self.assertEqual((current["control_generation"], current["state"]), (2, "PAUSED"))

    def test_a_delayed_stop_cannot_abandon_an_already_stopped_job(self):
        job = self.enqueue_scan()
        ref = dict(job_id=job["id"], expected_generation=1, expected_state="QUEUED")
        self.app.call("job_pause", ref)
        self.assert_problem("JOB_CHANGED", "job_cancel", ref)
        for generation in (0, -1, True, None, "1"):
            self.assert_problem(
                "JOB_CONTROL", "job_cancel", dict(job_id=job["id"], expected_generation=generation)
            )
        self.assert_problem("JOB_CONTROL", "job_cancel", dict(job_id=job["id"], expected_state=""))
        paused = dict(ref, expected_state="PAUSED")
        self.assertTrue(self.app.call("job_cancel", paused)["cancel_requested"])

    def test_paused_queued_job_never_claimed_until_explicit_resume(self):
        job = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": job["id"]})
        coordinator = Coordinator(self.app)
        try:
            time.sleep(0.1)
            row = self.app.call("job", {"job_id": job["id"]})
            self.assertEqual((row["state"], row["attempt_count"]), ("PAUSED", 0))
            self.app.call("job_resume", {"job_id": job["id"]})
            self.assertEqual(self.wait(self.app, job["id"])["attempt_count"], 1)
        finally:
            coordinator.close()

    def test_cancellation_can_finish_a_paused_job_without_erasing_evidence(self):
        row = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": row["id"]})
        result = self.app.call("job_cancel", {"job_id": row["id"]})
        self.assertTrue(result["cancel_requested"])
        saved = self.app.call("job", {"job_id": row["id"]})
        self.assertEqual(saved["state"], "CANCELLED")
        self.assertTrue(saved["progress"]["cancel_requested"])
        self.assertEqual(saved["arguments"], row["arguments"])

    def test_retention_reconciliation_exempts_only_its_job_and_interrupted_cancel_releases_pins(
        self,
    ):
        import test_retention_v23 as retention_fixture

        retention_fixture.RetentionTests.prepare(self, copies=1)
        journal = Journal(self.workspace)
        args = {
            "build_id": self.built["build_id"],
            "action": "retire",
            "replica_ids": self.replica_ids,
            "minimum_copies": 1,
        }
        with self.domains:
            args["approval"] = self.app.call("preflight_staging_retire", args)["approval"]
            first = journal.enqueue(self.app, "staging_retire", args)
            second = journal.enqueue(self.app, "staging_retire", args)
            for row in (first, second):
                journal.claim(row["id"], "previous-coordinator")
            journal.recover()
            blocked = journal.reconcile(self.app, first["id"])
            self.assertFalse(blocked["may_retry"])
            self.assertEqual(blocked["error"]["code"], "RETENTION_BUSY")
            self.assertEqual(
                {job["id"] for job in blocked["error"]["detail"]["jobs"]}, {second["id"]}
            )
            before = journal.show(second["id"])
            cancelled = self.app.call("job_cancel", {"job_id": second["id"]})
            self.assertTrue(cancelled["cancel_requested"])
            after = journal.show(second["id"])
            self.assertEqual(after["state"], "CANCELLED")
            for field in ("arguments", "intent_digest", "attempts", "result", "error"):
                self.assertEqual(after[field], before[field], field)
            admitted = journal.reconcile(self.app, first["id"])
            self.assertTrue(admitted["may_retry"], admitted)
            self.assertTrue(admitted["approval_matches"])
            self.app.call("job_cancel", {"job_id": first["id"]})
            self.assertEqual(journal.show(first["id"])["state"], "CANCELLED")
            events = self.app.call("job_events", {"job_id": second["id"]})["events"]
            terminal = [event for event in events if event["kind"] == "CANCELLED"]
            self.assertEqual(len(terminal), 1)
            self.assertEqual(terminal[0]["data"]["previous_state"], "INTERRUPTED")
            self.app.call("job_cancel", {"job_id": second["id"]})
            self.assertEqual(
                self.app.call("job_events", {"job_id": second["id"]})["events"], events
            )
            # Fresh review and a new intent can proceed. The abandoned attempts
            # are audit evidence; a coordinator does not automatically replay them.
            review_args = {key: value for key, value in args.items() if key != "approval"}
            args["approval"] = self.app.call("preflight_staging_retire", review_args)["approval"]
            replacement = journal.enqueue(self.app, "staging_retire", args)
            coordinator = Coordinator(self.app)
            try:
                # Native Windows qualification observed fresh checkpoints and
                # 119 phase events at the old ten-second cutoff. This real
                # replica readback needs a bounded I/O wait, not a speed claim;
                # wait() retains the full last job/progress row on failure.
                result = self.wait(self.app, replacement["id"], timeout=60)
                self.assertEqual(result["result"]["state"], "RETIRED")
            finally:
                coordinator.close()
            for old in (first, second):
                saved = journal.show(old["id"])
                self.assertEqual((saved["state"], saved["attempt_count"]), ("CANCELLED", 1))
        self.assertFalse(self.root.exists())
        self.assertTrue(self.replica_roots[0].is_dir())

    def test_abandoning_interrupted_native_intent_preserves_evidence_and_never_enables_retry(self):
        journal = Journal(self.workspace)
        row = journal.enqueue(
            self.app,
            "tape_write",
            {
                "image": str(self.base / "unwritten-image"),
                "device": "/dev/nst0",
                "approval": "unexecuted-fixture",
            },
        )
        journal.claim(row["id"], "stopped-fixture-no-device-opened")
        journal.recover()
        before = journal.show(row["id"])
        self.app.call("job_cancel", {"job_id": row["id"]})
        after = journal.show(row["id"])
        self.assertEqual(after["state"], "CANCELLED")
        self.assertEqual(after["attempts"], before["attempts"])
        self.assertEqual(after["error"], before["error"])
        with mock.patch.object(
            self.app, "call", side_effect=AssertionError("No native operation may run")
        ):
            report = journal.reconcile(self.app, row["id"])
            self.assertFalse(report["may_retry"])
            self.assertFalse(report["automatic_replay"])
            with self.assertRaises(Problem) as failed:
                journal.resume(self.app, row["id"])
            self.assertEqual(failed.exception.code, "JOB_REVIEW")
        self.assertEqual(journal.show(row["id"])["attempt_count"], 1)
        self.assertFalse((self.base / "unwritten-image").exists())

    def test_explicit_interrupted_cancel_survives_sql_lock_and_retains_prior_stop_request(self):
        with mock.patch("archivist.compat.sqlite3.sqlite_version_info", (3, 40, 1)):
            app = reviewed_app(self.base / "interrupted-control-workspace")
            journal = Journal(app.workspace)
            row = journal.enqueue(
                app, "scan", approved_arguments(app, "scan", {"root": str(self.source)})
            )
            journal.claim(row["id"], "terminated-fixture")
            journal.control(row["id"], "CANCEL")
            journal.recover()
            interrupted = journal.show(row["id"])
            self.assertEqual(interrupted["state"], "INTERRUPTED")
            with Store(app.workspace) as writer:
                writer.db.execute("BEGIN EXCLUSIVE")
                result = journal.control(row["id"], "CANCEL")
                self.assertEqual(result["acceptance"], "DURABLE_INBOX")
                self.assertEqual(result["state"], "CANCELLED")
                writer.db.rollback()
            with Store(app.workspace) as store:
                self.assertEqual(
                    store.one("SELECT state FROM jobs WHERE id=?", (row["id"],))["state"],
                    "INTERRUPTED",
                )
            # A restarted owner imports the durable abandonment even though its
            # SQL receipt could not be written by the requesting process.
            journal.recover()
            abandoned = journal.show(row["id"])
            self.assertEqual(abandoned["state"], "CANCELLED")
            self.assertEqual(abandoned["error"], interrupted["error"])
            self.assertEqual(abandoned["attempts"], interrupted["attempts"])
            events = app.call("job_events", {"job_id": row["id"]})["events"]
            self.assertEqual(
                [
                    event["data"]["observed_state"]
                    for event in events
                    if event["kind"] == "CANCEL_REQUESTED"
                ],
                ["RUNNING", "INTERRUPTED"],
            )
            self.assertEqual(sum(event["kind"] == "CANCELLED" for event in events), 1)

    def test_failed_workspace_switch_does_not_publish_binding_or_steal_owner(self):
        other = reviewed_app(self.base / "other-workspace")
        first, second = Coordinator(self.app), Coordinator(other)
        try:
            publish = mock.Mock()
            with first.lock, self.assertRaises(Problem):
                first.switch_app(other, publish)
            publish.assert_not_called()
            self.assertIs(first.app, self.app)
            with first.lock:
                first.switch_app(reviewed_app(self.workspace), publish)
            publish.assert_called_once()
        finally:
            first.close()
            second.close()

    def test_cli_job_file_tracks_headroom_and_reads_only_the_observed_length(self):
        from archivist import resources
        from archivist.cli import execute_jobs

        path = self.base / "selection.json"
        path.write_bytes(b"\xef\xbb\xbf" + b" " * 65536 + b'{"paths":["one"]}')
        options = dict(job_command="submit", arguments=str(path), action="verify", run=False)
        self.addCleanup(resources.window, fresh=True)
        with mock.patch.object(resources, "headroom", return_value=1 << 20) as free:
            with self.assertRaises(Problem) as small:
                execute_jobs(self.app, options.copy(), None)
            self.assertEqual(small.exception.code, "REQUEST_SIZE")
            self.assertEqual(self.app.call("jobs"), [])
            # A naive read(allowance) could try to allocate hundreds of TB.
            free.return_value = 4 * 10**15
            job = execute_jobs(self.app, options.copy(), None)
            self.assertEqual(job["arguments"], {"paths": ["one"]})
            path.write_text('{"paths":[],"paths":["two"]}', encoding="utf-8")
            with self.assertRaises(Problem) as duplicate:
                execute_jobs(self.app, options.copy(), None)
            self.assertEqual(duplicate.exception.code, "JSON_DUPLICATE")
            self.assertEqual(len(self.app.call("jobs")), 1)

    def test_cli_subprocess_submission_follow_and_control_share_the_queue(self):
        self.file("cli.txt", b"CLI")
        arguments = self.base / "args.json"
        arguments.write_text(json.dumps({"root": str(self.source), "backend": "filesystem"}))
        base = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--yes",
            "--workspace",
            str(self.workspace),
            "--json",
            "--quiet",
            "jobs",
        ]
        queued = subprocess.run(
            base + ["submit", "scan", "--arguments", str(arguments)],
            capture_output=True,
            text=True,
            check=True,
        )
        row = json.loads(queued.stdout)
        self.assertEqual(row["state"], "QUEUED")
        selection = subprocess.run(
            base + ["list", "--job-id", "unknown", "--job-id", row["id"]],
            capture_output=True,
            text=True,
            check=True,
        )
        (summary,) = json.loads(selection.stdout)
        self.assertEqual((summary["id"], summary["state"]), (row["id"], "QUEUED"))
        self.assertNotIn("arguments", summary)
        subprocess.run(base + ["run"], capture_output=True, text=True, check=True)
        followed = subprocess.run(
            base + ["follow", row["id"]], capture_output=True, text=True, check=True
        )
        done = json.loads(followed.stdout)
        self.assertEqual(done["state"], "COMPLETE")
        self.assertEqual(done["result"]["counts"]["eligible_files"], 1)
        self.assertEqual(done["id"], row["id"])

    def test_cli_jsonl_progress_is_separate_from_final_json(self):
        self.file("example", b"data")
        row = self.enqueue_scan()
        coordinator = Coordinator(self.app)
        try:
            self.wait(self.app, row["id"])
        finally:
            coordinator.close()
        output, events = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(events):
            execute(
                [
                    "--yes",
                    "--workspace",
                    str(self.workspace),
                    "--json",
                    "--progress-jsonl",
                    "jobs",
                    "follow",
                    row["id"],
                ]
            )
        self.assertEqual(json.loads(output.getvalue())["state"], "COMPLETE")
        records = [json.loads(line) for line in events.getvalue().splitlines()]
        self.assertTrue(any(record["type"] == "job_event" for record in records))
        self.assertTrue(any(record["type"] == "progress" for record in records))

    def test_cli_write_job_does_not_bypass_approval_when_noninteractive(self):
        self.file("example", b"data")
        plan = self.plan()
        args_path = self.base / "build-args.json"
        args_path.write_text(
            json.dumps({"plan_id": plan["id"], "output": str(self.base / "build")})
        )
        output = io.StringIO()
        with mock.patch("sys.stdin.isatty", return_value=False), contextlib.redirect_stderr(output):
            with self.assertRaises(Problem) as failure:
                execute(
                    [
                        "--workspace",
                        str(self.workspace),
                        "jobs",
                        "submit",
                        "build",
                        "--arguments",
                        str(args_path),
                    ]
                )
        self.assertEqual(failure.exception.code, "WORKSPACE_APPROVAL_REQUIRED")
        self.assertEqual(self.app.call("jobs"), [])
        self.assertFalse((self.base / "build").exists())

    def test_changed_build_requires_fresh_review_with_its_original_selection(self):
        self.file("a/one", b"a" * 48000)
        self.file("b/two", b"b" * 48000)
        plan = self.plan(target=60000, maximum=80000)
        output = self.base / "staging"
        packages = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        ids = [r["id"] for r in packages if r["kind"] == "data"]
        self.assertEqual(len(ids), 2)
        args = dict(output=str(output), plan_id=plan["id"], packages=[ids[0]])
        frozen = approved_arguments(self.app, "build", args)
        journal = Journal(self.workspace)
        row = journal.enqueue(self.app, "build", frozen)
        journal.claim(row["id"], "crashed")
        # Simulate an output created by this attempt before terminal journalling.
        self.app.call("build", frozen)
        journal.recover()
        report = journal.reconcile(self.app, row["id"])
        self.assertFalse(report["may_retry"])
        self.assertEqual(report["next_action"], "review_build")
        self.assertEqual(report["build_arguments"]["packages"], [ids[0]])
        self.assertNotIn("approval", report["build_arguments"])
        self.assert_problem("JOB_REVIEW", "job_resume", dict(job_id=row["id"]))
        self.assertEqual(journal.show(row["id"])["state"], "INTERRUPTED")
        self.assertEqual(journal.show(row["id"])["arguments"]["approval"], frozen["approval"])
        new = self.app.call("preflight_build", report["build_arguments"])
        self.assertIn(ids[0], new["packages"])
        self.assertNotIn(ids[1], new["packages"])
        self.assertNotEqual(new["approval"], frozen["approval"])

    def test_reconciliation_returns_full_review_and_records_only_its_digest_and_decision(self):
        journal = Journal(self.workspace)
        row = journal.enqueue(self.app, "build", {"plan_id": "p", "approval": "old"})
        journal.claim(row["id"], "crashed")
        journal.recover()
        review = {"approval": "replacement", "packages": ["package-%05d" % i for i in range(20000)]}
        client = mock.Mock()
        client.call.return_value = review
        report = journal.reconcile(client, row["id"])
        self.assertEqual(report["review"], review)
        self.assertFalse(report["may_retry"])
        events = journal.events(row["id"])["events"]
        summary = next(event["data"] for event in events if event["kind"] == "RECONCILED")
        self.assertEqual(summary["review_sha256"], digest(review))
        self.assertFalse(summary["approval_matches"])
        self.assertNotIn("review", summary)
        self.assertLess(len(json.dumps(summary)), 1024)

    def test_changed_approval_during_reconcile_never_mutates_frozen_intent(self):
        journal = Journal(self.workspace)
        row = journal.enqueue(self.app, "build", {"plan_id": "p", "approval": "old"})
        journal.claim(row["id"], "crashed")
        journal.recover()

        class Changed:
            workspace = self.workspace

            def call(self, action, args, progress=None):
                return {"approval": "new"}

        report = journal.reconcile(Changed(), row["id"])
        self.assertFalse(report["may_retry"])
        with self.assertRaises(Problem) as failure:
            journal.resume(Changed(), row["id"])
        self.assertEqual(failure.exception.code, "JOB_REVIEW")
        self.assertEqual(journal.show(row["id"])["arguments"]["approval"], "old")

    def test_waiting_capacity_failure_exposes_action_and_attempt_history(self):
        class Full:
            workspace = self.workspace

            def call(self, action, args, progress):
                raise Problem("STAGING_SPACE", "Insufficient free space")

        coordinator = Coordinator(Full())
        try:
            ident = coordinator.submit(
                "scan", approved_arguments(self.app, "scan", {"root": str(self.source)})
            )
            row = self.wait(self.app, ident, ("WAITING",))
            self.assertIn("Free staging", row["wait_reason"])
            self.assertEqual(row["attempts"][0]["error"]["code"], "STAGING_SPACE")
        finally:
            coordinator.close()

    def test_bounded_cursor_reports_history_without_duplicate_events(self):
        job = self.enqueue_scan()
        self.app.call("job_pause", {"job_id": job["id"]})
        first = self.app.call("job_events", {"job_id": job["id"], "limit": 1})
        self.assertEqual(len(first["events"]), 1)
        self.assertTrue(first["has_more"])
        second = self.app.call(
            "job_events", {"job_id": job["id"], "after": first["next_cursor"], "limit": 1}
        )
        self.assertEqual(second["events"][0]["kind"], "PAUSE_REQUESTED")
        self.assertFalse(second["has_more"])
        self.assertGreater(second["next_cursor"], first["next_cursor"])

    def test_failed_executor_submission_keeps_durable_queued_intent(self):
        coordinator = Coordinator(self.app)
        try:
            with coordinator.lock, mock.patch.object(
                coordinator.executor, "submit", side_effect=RuntimeError("fixture refusal")
            ):
                with self.assertRaises(RuntimeError):
                    coordinator.submit(
                        "scan",
                        approved_arguments(
                            self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
                        ),
                    )
                row = self.app.call("jobs")[0]
                self.assertEqual(row["state"], "QUEUED")
            self.wait(self.app, row["id"])
        finally:
            coordinator.close()

    def test_sqlite_cancellation_preserves_reason_and_removes_handler(self):
        progress = Progress()
        connection = sqlite3.connect(":memory:")
        try:
            progress.cancelled.set()
            with self.assertRaises(Problem) as failure:
                with progress.sqlite(connection):
                    connection.execute(
                        "WITH RECURSIVE n(x) AS (SELECT 0 UNION ALL SELECT x+1 "
                        "FROM n WHERE x<1000000) SELECT sum(x) FROM n"
                    ).fetchone()
            self.assertEqual(failure.exception.code, "CANCELLED")
            self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
        finally:
            connection.close()

    def test_real_build_recovery_keeps_original_artifact_protocol(self):
        self.file("document.txt", b"source payload")
        plan = self.plan()
        args = {"plan_id": plan["id"], "output": str(self.base / "build")}
        args["approval"] = self.app.call("preflight_build", args)["approval"]
        job = self.app.call("job_submit", {"action": "build", "arguments": args})
        coordinator = Coordinator(self.app)
        try:
            row = self.wait_for_build(self.app, job["id"])
            self.assertEqual(row["result"]["state"], "COMPLETE")
            with Store(self.workspace) as store:
                steps = store.rows("SELECT state FROM job_steps WHERE job_id=?", (job["id"],))
            self.assertTrue(steps)
            self.assertTrue(all(step["state"] == "ENDED" for step in steps))
            self.app.call("verify", {"bundle": args["output"]})
        finally:
            coordinator.close()
