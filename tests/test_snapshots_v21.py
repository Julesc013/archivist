"""Snapshot lifecycle guards with explicit simulated native responses.

These regressions are not native Btrfs qualification. The separate extension
qualifier exercises actual kernel snapshots on an owned loopback filesystem.
"""

import json
import shutil
import sqlite3
from contextlib import ExitStack, closing
from pathlib import Path
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import snapshots
from archivist.progress import Progress
from archivist.store import Store
from archivist.tooling import ToolResult
from archivist.util import Problem, no_links


SOURCE_UUID = "11111111-1111-1111-1111-111111111111"
SNAP_UUID = "22222222-2222-2222-2222-222222222222"
FS_UUID = "33333333-3333-3333-3333-333333333333"


def response(stdout=""):
    return ToolResult(("simulated-btrfs",), 0, stdout, "", "", "", 0)


class SnapshotTests(Fixture):
    def setUp(self):
        super().setUp()
        self.frozen = self.base / "owned-snapshot"
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(
            mock.patch.object(
                snapshots, "_tools", return_value={"btrfs": "btrfs", "findmnt": "findmnt"}
            )
        )
        self.stack.enter_context(
            mock.patch.object(
                snapshots, "_filesystem", return_value={"uuid": FS_UUID, "read_only": False}
            )
        )
        self.stack.enter_context(mock.patch.object(snapshots.snapshot_ioctl, "require_available"))
        self.nested = self.stack.enter_context(mock.patch.object(snapshots, "_no_nested"))
        self.read_only = True
        self.snapshot_uuid = SNAP_UUID
        self.snapshot_generation = 300
        self.source_generation = 299

        def identify(path, tools, progress=None):
            # macOS temporary roots may use the /var alias while the shared
            # application resolves it to /private/var before invoking adapters.
            frozen = Path(path) != no_links(self.source)
            return {
                "uuid": self.snapshot_uuid if frozen else SOURCE_UUID,
                "parent_uuid": SOURCE_UUID if frozen else "-",
                "subvolume_id": 257 if frozen else 256,
                "read_only": self.read_only if frozen else False,
                "creation_time": "fixture-time",
                "generation": self.snapshot_generation if frozen else self.source_generation,
                "creation_generation": 300 if frozen else 256,
            }

        self.stack.enter_context(mock.patch.object(snapshots, "_subvolume", side_effect=identify))

        def execute(argv, *args, **kwargs):
            if argv[1:3] == ["subvolume", "snapshot"]:
                shutil.copytree(argv[-2], argv[-1])
            elif argv[1:3] == ["subvolume", "delete"]:
                shutil.rmtree(argv[-1])
            return response()

        self.command = self.stack.enter_context(
            mock.patch.object(snapshots, "_query", side_effect=execute)
        )

        def remove_owned(record, progress=None, sync_only=False):
            if not sync_only:
                shutil.rmtree(Path(record["path"]))
            return response("native cleanup simulated")

        self.native_remove = self.stack.enter_context(
            mock.patch.object(snapshots.snapshot_ioctl, "remove", side_effect=remove_owned)
        )

    def create(self):
        with Store(self.workspace) as store:
            review = snapshots.preflight_create(store, self.source, self.frozen)
            return snapshots.create(store, self.source, self.frozen, Progress(), review["approval"])

    def test_snapshot_reuse_keeps_original_frozen_contents(self):
        self.file("data.txt", b"before")
        first = self.create()
        self.file("data.txt", b"after")
        second = self.create()
        self.assertEqual(first["id"], second["id"])
        self.assertTrue(second["reused"])
        self.assertEqual((Path(first["path"]) / "data.txt").read_bytes(), b"before")
        self.assertEqual((self.source / "data.txt").read_bytes(), b"after")

    def test_stale_approval_creates_nothing(self):
        with Store(self.workspace) as store:
            with self.assertRaises(Problem) as caught:
                snapshots.create(store, self.source, self.frozen, Progress(), "wrong")
        self.assertEqual(caught.exception.code, "APPROVAL")
        self.assertFalse(self.frozen.exists())
        self.command.assert_not_called()

    def test_remove_only_owned_snapshot_and_repeat_is_idempotent(self):
        self.file("data.txt", b"source")
        frozen = self.create()
        with Store(self.workspace) as store:
            review = snapshots.preflight_remove(store, frozen["id"])
            result = snapshots.remove(store, frozen["id"], Progress(), review["approval"])
            self.assertEqual(result["state"], "REMOVED")
            review = snapshots.preflight_remove(store, frozen["id"])
            repeated = snapshots.remove(store, frozen["id"], Progress(), review["approval"])
            self.assertEqual(repeated["state"], "REMOVED")
        self.assertFalse(self.frozen.exists())
        self.assertEqual((self.source / "data.txt").read_bytes(), b"source")

    def test_uuid_change_refuses_cleanup(self):
        frozen = self.create()
        self.snapshot_uuid = "44444444-4444-4444-4444-444444444444"
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.preflight_remove(store, frozen["id"])
        self.assertEqual(caught.exception.code, "SNAPSHOT_CHANGED")
        self.assertTrue((self.frozen / "root").is_dir())

    def test_writable_snapshot_is_rejected_for_scan_and_cleanup(self):
        frozen = self.create()
        self.read_only = False
        with Store(self.workspace) as store:
            for operation in (snapshots.inspect, snapshots.preflight_remove):
                with self.assertRaises(Problem) as caught:
                    operation(store, frozen["id"])
                self.assertEqual(caught.exception.code, "SNAPSHOT_CHANGED")

    def test_modified_then_refrozen_snapshot_is_not_the_same_frozen_source(self):
        frozen = self.create()
        self.snapshot_generation += 1
        self.assertTrue(self.read_only)
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.inspect(store, frozen["id"])
        self.assertEqual(caught.exception.code, "SNAPSHOT_CHANGED")

    def test_refrozen_at_final_check_never_publishes_a_completed_observation(self):
        self.file("first")
        frozen = self.create()
        check = snapshots.inspect
        visible = []

        def refreeze(store, snapshot_id, progress):
            if store.one("SELECT id FROM snapshots") is not None:
                # Independently inspect committed state at the last provider call.
                visible.append(reader.execute("SELECT state FROM snapshots").fetchall())
                self.snapshot_generation += 1
            return check(store, snapshot_id, progress)

        uri = (self.workspace / "workspace.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as reader:
            with mock.patch.object(snapshots, "inspect", side_effect=refreeze), self.assertRaises(
                Problem
            ) as caught:
                approved_call(
                    self.app,
                    "scan",
                    {"filesystem_snapshot_id": frozen["id"], "backend": "filesystem"},
                )
        self.assertEqual(caught.exception.code, "SNAPSHOT_CHANGED")
        self.assertEqual(len(visible), 1)
        self.assertIn(visible[0], ([], [("RUNNING",)]))
        self.assertEqual([row["state"] for row in self.app.call("scans")], ["FAILED"])

    def test_scan_receipt_and_reopen_retain_the_same_frozen_identity(self):
        self.file("data", b"frozen")
        frozen = self.create()
        result = approved_call(
            self.app, "scan", {"filesystem_snapshot_id": frozen["id"], "backend": "filesystem"}
        )
        self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(
            result["filesystem_snapshot"]["snapshot_identity"], frozen["snapshot_identity"]
        )
        self.assertIn("Btrfs", result["consistency"])
        with Store(self.workspace) as store:
            row = store.need("snapshots", result["snapshot_id"])
            self.assertEqual(
                json.loads(row["provenance"])["filesystem_snapshot"], result["filesystem_snapshot"]
            )

    def test_live_source_activity_does_not_invalidate_atomic_snapshot_approval(self):
        with Store(self.workspace) as store:
            review = snapshots.preflight_create(store, self.source, self.frozen)
            self.source_generation += 1
            result = snapshots.create(
                store, self.source, self.frozen, Progress(), review["approval"]
            )
        self.assertEqual(result["state"], "READY")
        self.assertEqual(result["snapshot_identity"]["generation"], self.snapshot_generation)

    def test_unsupported_cleanup_prevents_creating_a_snapshot(self):
        with mock.patch.object(
            snapshots.snapshot_ioctl,
            "require_available",
            side_effect=Problem("SNAPSHOT_CLEANUP_UNSUPPORTED", "fixture unsupported"),
        ):
            with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
                snapshots.preflight_create(store, self.source, self.frozen)
        self.assertEqual(caught.exception.code, "SNAPSHOT_CLEANUP_UNSUPPORTED")
        self.assertFalse(self.frozen.exists())
        self.command.assert_not_called()

    def test_explicit_removal_of_scanned_owned_snapshot_preserves_original_source(self):
        original = self.file("data.txt", b"original source")
        approved_call(self.app, "scan", {"root": str(self.source), "backend": "filesystem"})
        frozen = self.create()
        approved_call(
            self.app, "scan", {"filesystem_snapshot_id": frozen["id"], "backend": "filesystem"}
        )
        args = {"snapshot_id": frozen["id"]}
        review = self.app.call("preflight_snapshot_remove", args)
        self.assertEqual([target["role"] for target in review["write_targets"]], ["snapshot"])
        result = self.app.call("snapshot_remove", {**args, "approval": review["approval"]})
        self.assertEqual(result["state"], "REMOVED")
        self.assertFalse(self.frozen.exists())
        self.assertEqual(original.read_bytes(), b"original source")

    def test_owned_snapshot_cleanup_never_grants_original_source_writes(self):
        original = self.file("data.txt", b"original source")
        approved_call(self.app, "scan", {"root": str(self.source), "backend": "filesystem"})
        frozen = self.create()
        approved_call(
            self.app, "scan", {"filesystem_snapshot_id": frozen["id"], "backend": "filesystem"}
        )
        args = {"snapshot_id": frozen["id"]}
        review = self.app.call("preflight_snapshot_remove", args)
        self.native_remove.side_effect = lambda *a, **kw: original.write_bytes(b"must not write")
        with self.assertRaises(Problem) as caught:
            self.app.call("snapshot_remove", {**args, "approval": review["approval"]})
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertEqual(original.read_bytes(), b"original source")
        self.assertTrue(self.frozen.exists())

    def test_interruption_after_native_delete_retries_durability_before_marker_cleanup(self):
        frozen = self.create()
        native = self.native_remove.side_effect
        calls = []

        def interrupted(record, progress=None, sync_only=False):
            calls.append(sync_only)
            result = native(record, progress, sync_only=sync_only)
            if not sync_only:
                raise Problem("SNAPSHOT_REMOVE", "fixture interruption before sync")
            return result

        self.native_remove.side_effect = interrupted
        with Store(self.workspace) as store:
            review = snapshots.preflight_remove(store, frozen["id"])
            with self.assertRaises(Problem):
                snapshots.remove(store, frozen["id"], Progress(), review["approval"])
            self.assertTrue((self.frozen / snapshots.MARKER).exists())
            retry = snapshots.preflight_remove(store, frozen["id"])
            result = snapshots.remove(store, frozen["id"], Progress(), retry["approval"])
        self.assertEqual(result["state"], "REMOVED")
        self.assertEqual(calls, [False, True])
        self.assertFalse(self.frozen.exists())

    def test_unowned_container_file_prevents_cleanup(self):
        frozen = self.create()
        extra = self.frozen / "not-owned.txt"
        extra.write_bytes(b"keep me")
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.preflight_remove(store, frozen["id"])
        self.assertEqual(caught.exception.code, "SNAPSHOT_CONTAINER_CHANGED")
        self.assertEqual(extra.read_bytes(), b"keep me")

    def test_marker_tamper_prevents_cleanup(self):
        frozen = self.create()
        marker = self.frozen / snapshots.MARKER
        data = json.loads(marker.read_text())
        data["source_uuid"] = SNAP_UUID
        marker.write_text(json.dumps(data))
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.preflight_remove(store, frozen["id"])
        self.assertEqual(caught.exception.code, "SNAPSHOT_OWNER")

    def test_record_corruption_cannot_redirect_the_scan_path(self):
        frozen = self.create()
        record_path = self.workspace / snapshots.RECORDS / (frozen["id"] + ".json")
        record = json.loads(record_path.read_text())
        record["path"] = str(self.source)
        record_path.write_text(json.dumps(record))
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.inspect(store, frozen["id"])
        self.assertEqual(caught.exception.code, "SNAPSHOT_RECORD")

    def test_failed_command_retains_owned_partial_and_allows_explicit_cleanup(self):
        self.command.side_effect = Problem("SNAPSHOT_TOOL_FAILED", "fixture failure")
        with Store(self.workspace) as store:
            review = snapshots.preflight_create(store, self.source, self.frozen)
            with self.assertRaises(Problem) as caught:
                snapshots.create(store, self.source, self.frozen, Progress(), review["approval"])
            ident = caught.exception.detail["snapshot_id"]
            rows = snapshots.list_snapshots(store)["rows"]
            self.assertEqual(rows[0]["state"], "FAILED")
            self.assertTrue((self.frozen / snapshots.MARKER).is_file())
            review = snapshots.preflight_remove(store, ident)
            snapshots.remove(store, ident, Progress(), review["approval"])
        self.assertFalse(self.frozen.exists())

    def test_nested_subvolume_refusal_precedes_mutation(self):
        self.nested.side_effect = Problem("SNAPSHOT_NESTED", "fixture nested subvolume")
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.preflight_create(store, self.source, self.frozen)
        self.assertEqual(caught.exception.code, "SNAPSHOT_NESTED")
        self.assertFalse(self.frozen.exists())

    def test_snapshot_ids_cannot_traverse_workspace(self):
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            snapshots.inspect(store, "../../foreign")
        self.assertEqual(caught.exception.code, "SNAPSHOT_ID")

    def test_incomplete_cleanup_can_resume_without_marker(self):
        frozen = self.create()
        with Store(self.workspace) as store:
            record = snapshots._load(store, frozen["id"])
            record["state"] = "REMOVING"
            snapshots._save(store, record)
            shutil.rmtree(self.frozen / "root")
            (self.frozen / snapshots.MARKER).unlink()
            review = snapshots.preflight_remove(store, frozen["id"])
            result = snapshots.remove(store, frozen["id"], Progress(), review["approval"])
        self.assertEqual(result["state"], "REMOVED")
        self.assertFalse(self.frozen.exists())
