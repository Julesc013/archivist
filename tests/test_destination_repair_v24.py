"""Repair only a known empty legacy registration; all tape facts are modeled."""

import contextlib
import json
import os
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import external_change
from approval_helpers import approved_call
from archivist import destinations, recovery, volumes
from archivist.store import Store


class DestinationRepairTests(Fixture):
    def setUp(self):
        super().setUp()
        self.path = self.base / "legacy-empty-tape"
        self.dest = approved_call(
            self.app,
            "destination",
            {"path": str(self.path), "label": "Legacy tape", "media_id": "TAPE-TEST"},
        )
        self.args = {"destination": self.dest["id"], "kind": "ltfs", "experimental": True}

    @contextlib.contextmanager
    def ltfs(self):
        facts = recovery.filesystem_facts
        identity = destinations.mount_identity

        def observed(path):
            value = facts(path)
            if Path(path).resolve() == self.path.resolve():
                value.update(driver="fuse.ltfs", name="ltfs")
            return value

        def mounted(path, kind):
            value = identity(path, "disk")
            if kind == "ltfs":
                value["mount"] = {
                    "target": str(self.path),
                    "source": "owned-file-model",
                    "fstype": "fuse.ltfs",
                }
            return value

        with mock.patch.object(
            recovery, "filesystem_facts", side_effect=observed
        ), mock.patch.object(destinations, "mount_identity", side_effect=mounted):
            yield

    def current(self):
        with Store(self.app.workspace) as store:
            return store.need("destinations", self.dest["id"]), store.one(
                "SELECT * FROM volumes WHERE id=?", (self.dest["id"],)
            )

    def test_preflight_is_readonly_and_repair_keeps_original_marker(self):
        marker = self.path / destinations.MARKER
        original = marker.read_bytes()
        before = self.current()
        with self.ltfs():
            review = self.app.call("preflight_destination_repair", self.args)
            self.assertEqual(self.current(), before)
            self.assertEqual(marker.read_bytes(), original)
            result = self.app.call(
                "destination_repair", {**self.args, "approval": review["approval"]}
            )
            self.assertEqual(result["state"], "REGISTRATION_CORRECTED")
            with Store(self.app.workspace) as store:
                dest, path = destinations.check_destination(store, self.dest["id"])
                history = volumes.history(store, self.dest["id"])
            self.assertEqual(dest["kind"], "ltfs")
            self.assertEqual(path.resolve(), self.path.resolve())
            self.assertEqual(len(history), 2)
            self.assertEqual(sum(item["detached"] is None for item in history), 1)
        self.assertEqual(marker.read_bytes(), original)
        self.assertEqual(list(self.path.iterdir()), [marker])
        self.assertEqual(self.current()[1]["recording_format"], "ltfs")

    def test_populated_or_foreign_directory_refuses_without_mutation(self):
        foreign = self.path / "operator-file"
        foreign.write_bytes(b"keep")
        before = self.current()
        with self.ltfs():
            self.assert_problem("DEST_REPAIR_POPULATED", "preflight_destination_repair", self.args)
        self.assertEqual(self.current(), before)
        self.assertEqual(foreign.read_bytes(), b"keep")

    def test_recorded_replica_refuses_even_when_files_are_offline(self):
        with Store(self.app.workspace) as store:
            store.db.execute(
                "INSERT INTO replicas VALUES ('historical',NULL,?,'offline','COPY_READBACK','fixture','{}')",
                (self.dest["id"],),
            )
            store.commit()
        with self.ltfs():
            self.assert_problem("DEST_REPAIR_REFERENCED", "preflight_destination_repair", self.args)

    def test_stale_review_and_new_files_refuse(self):
        with self.ltfs():
            review = self.app.call("preflight_destination_repair", self.args)
            with Store(self.app.workspace) as store:
                store.db.execute(
                    "UPDATE destinations SET label='changed' WHERE id=?", (self.dest["id"],)
                )
                store.commit()
            self.assert_problem(
                "APPROVAL",
                "destination_repair",
                {**self.args, "approval": review["approval"]},
            )
            (self.path / "arrived-after-review").mkdir()
            self.assert_problem(
                "DEST_REPAIR_POPULATED",
                "destination_repair",
                {**self.args, "approval": review["approval"]},
            )
        self.assertEqual(self.current()[0]["kind"], "disk")

    def test_attachment_failure_rolls_back_all_catalogue_changes(self):
        before = self.current()
        with self.ltfs():
            review = self.app.call("preflight_destination_repair", self.args)
            with mock.patch.object(
                volumes, "attach", side_effect=OSError("injected attachment failure")
            ):
                with self.assertRaisesRegex(OSError, "injected attachment"):
                    self.app.call(
                        "destination_repair", {**self.args, "approval": review["approval"]}
                    )
        self.assertEqual(self.current(), before)

    def test_wrong_filesystem_and_missing_optin_refuse(self):
        self.assert_problem("NOT_LTFS", "preflight_destination_repair", self.args)
        self.assert_problem(
            "LTFS_UNQUALIFIED", "preflight_destination_repair", {**self.args, "experimental": False}
        )
        self.assert_problem("APPROVAL_REQUIRED", "destination_repair", self.args)

    def test_file_arriving_during_catalogue_change_rolls_back_and_is_retained(self):
        before = self.current()
        attach = volumes.attach

        def arrival(*args):
            external_change(lambda: (self.path / "concurrent-arrival").write_bytes(b"retain"))
            return attach(*args)

        with self.ltfs():
            review = self.app.call("preflight_destination_repair", self.args)
            with mock.patch.object(volumes, "attach", side_effect=arrival):
                self.assert_problem(
                    "DEST_REPAIR_POPULATED",
                    "destination_repair",
                    {**self.args, "approval": review["approval"]},
                )
        self.assertEqual(self.current(), before)
        self.assertEqual((self.path / "concurrent-arrival").read_bytes(), b"retain")

    def test_hardlinked_marker_is_not_repaired(self):
        os.link(self.path / destinations.MARKER, self.base / "marker-alias")
        with self.ltfs():
            self.assert_problem("DEST_REPAIR_MARKER", "preflight_destination_repair", self.args)

    def test_changed_marker_or_root_is_not_adopted(self):
        marker = self.path / destinations.MARKER
        record = json.loads(marker.read_text())
        record["label"] = "foreign"
        marker.write_text(json.dumps(record))
        with self.ltfs():
            self.assert_problem("DEST_CHANGED", "preflight_destination_repair", self.args)
