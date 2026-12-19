"""Cross-interface and capacity outcomes for the consolidated feature release."""

import contextlib
import io
import json
import sys
import unittest
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call
from archivist import cli, destinations
from archivist.application import diagnose_runtime
from archivist.util import Problem, root_identity
from archivist.web import Tasks


class V21OperationsTests(Fixture):
    def test_explicit_media_identity_remains_visible_while_medium_is_offline(self):
        path = self.base / "disk"
        registered = approved_call(
            self.app,
            "destination",
            {"path": str(path), "label": "Offsite", "media_id": "OFFSITE-001"},
        )
        path.rename(self.base / "unplugged")
        with mock.patch.object(
            destinations,
            "mount_identity",
            side_effect=AssertionError("Offline list must not probe media"),
        ):
            result = self.app.call("destinations")
        self.assertEqual(result[0]["media_id"], "OFFSITE-001")
        self.assertEqual(result[0]["path"], registered["path"])

    def test_heavy_read_runs_as_cancellable_task_without_journalling_a_write(self):
        self.file("one.txt", b"equal")
        self.file("two.txt", b"equal")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        before = len(self.app.call("history"))
        tasks = Tasks(self.app)
        try:
            ident = tasks.submit("duplicates", {"plan_id": plan["id"]})
            tasks.items[ident]["future"].result(timeout=15)
            record = tasks.list(ident)[0]
            self.assertEqual(record["state"], "COMPLETE")
            self.assertEqual(record["result"]["coverage"]["hashed_files"], 2)
            self.assertTrue(record["progress"]["finished"])
            with self.assertRaises(Problem):
                tasks.submit("status", {})
        finally:
            tasks.close()
        self.assertEqual(len(self.app.call("history")), before)

    def test_offline_source_cannot_be_recreated_as_a_destination(self):
        self.file("important.bin", b"preserve")
        self.scan()
        self.source.rename(self.base / "unplugged-source")
        with self.assertRaises(Problem) as caught:
            approved_call(
                self.app, "destination", {"path": str(self.source), "label": "Unsafe reuse"}
            )
        self.assertEqual(caught.exception.code, "DEST_SOURCE")
        self.assertFalse(self.source.exists())

    def test_copy_rechecks_sources_added_after_destination_registration(self):
        self.file("important.bin", b"preserve")
        built = self.build()
        medium_path = self.base / "disk"
        medium = approved_call(self.app, "destination", {"path": str(medium_path), "label": "Disk"})
        approved_call(self.app, "scan", {"root": str(medium_path), "backend": "filesystem"})
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_copy", {"bundle": built["path"], "destination": medium["id"]})
        self.assertEqual(caught.exception.code, "DEST_SOURCE")
        self.assertFalse((medium_path / destinations.DATA).exists())

    def test_optional_diagnostics_never_query_a_device_or_create_workspace(self):
        absent = self.base / "uncreated"
        with mock.patch(
            "archivist.health.inspect", side_effect=AssertionError("No implicit device queries")
        ):
            report = diagnose_runtime(absent)
        self.assertFalse(absent.exists())
        self.assertIn("posix-user-xattrs-v1", report["capabilities"]["preservation_profiles"])
        self.assertEqual({"par2", "health"}, set(report["optional_tools"]))

    def test_human_cli_estimates_and_duplicates_show_evidence_not_empty_file_rows(self):
        self.file("one.txt", b"equal")
        self.file("two.txt", b"equal")
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        for command, label in (
            ("estimates", "HEURISTIC"),
            ("duplicates", "Recorded hash coverage"),
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                cli.execute(
                    ["--yes", "--workspace", str(self.workspace), "--quiet", command, plan["id"]]
                )
            self.assertIn(label, output.getvalue())
        target = self.base / "review.json"
        with contextlib.redirect_stdout(io.StringIO()):
            cli.execute(
                [
                    "--yes",
                    "--workspace",
                    str(self.workspace),
                    "--quiet",
                    "review",
                    plan["id"],
                    "--output",
                    str(target),
                ]
            )
        self.assertEqual(json.loads(target.read_text())["plan"]["id"], plan["id"])

    def test_unbuilt_extended_allocation_charges_pax_and_manifest_limits_without_sources(self):
        self.file("project/one.bin", b"x")
        plan = self.plan()
        self.source.rename(self.base / "offline-source")
        args = {"plan_id": plan["id"], "media": [{"id": "disk", "capacity": 100000000}]}
        base = self.app.call("allocate", args)
        extended = self.app.call("allocate", {**args, "preservation": "posix-user-xattrs-v1"})
        extra = sum(row["extended_total_allowance_bytes"] for row in extended["package_footprints"])
        self.assertGreater(extra, 0)
        self.assertEqual(extended["media"][0]["used"] - base["media"][0]["used"], extra)
        review = self.app.call("plan_review", {**args, "preservation": "posix-user-xattrs-v1"})
        self.assertEqual(review["media"][0]["used"], extended["media"][0]["used"])

    def test_extended_allocation_never_uses_a_baseline_build_as_a_measured_forecast(self):
        self.file("one.bin", b"x")
        plan = self.plan()
        built = self.build(plan)
        args = {
            "plan_id": plan["id"],
            "media": [{"id": "disk", "capacity": 100000000}],
            "preservation": "posix-user-xattrs-v1",
        }
        result = self.app.call("allocate", args)
        self.assertEqual(result["measurement"]["basis"], "estimated")
        self.assertTrue(result["measurement"]["ignored_profile_mismatch_packages"])
        self.assertTrue(all(row["basis"] == "estimated" for row in result["package_footprints"]))
        with self.assertRaises(Problem) as caught:
            self.app.call("allocate", {**args, "bundle": built["path"]})
        self.assertEqual(caught.exception.code, "ALLOCATION_PROFILE")

    @unittest.skipUnless(sys.platform.startswith("linux"), "LTFS writer uses Linux capabilities")
    def test_measured_ltfs_allocation_and_copy_preflight_charge_same_protocol_bytes(self):
        self.file("project/one.bin", b"x" * 4096)
        plan = self.plan()
        built = self.build(plan)
        native = destinations.mount_identity

        def identified(path, kind):
            return (
                {**root_identity(path), "fixture": "local-protocol-accounting"}
                if kind == "ltfs"
                else native(path, kind)
            )

        path = self.base / "ltfs-fixture"
        path.mkdir()
        with mock.patch.object(destinations, "mount_identity", side_effect=identified):
            medium = approved_call(
                self.app,
                "destination",
                {"path": str(path), "label": "Fixture", "kind": "ltfs", "experimental": True},
            )
            allocation = self.app.call(
                "allocate",
                {
                    "plan_id": plan["id"],
                    "media": [{"id": medium["id"], "kind": "ltfs", "capacity": 100000000}],
                },
            )
            review = self.app.call(
                "preflight_copy", {"bundle": built["path"], "destination": medium["id"]}
            )
        self.assertFalse(allocation["unallocated"])
        self.assertEqual(allocation["media"][0]["used"], review["estimated_additional_bytes"])
        self.assertEqual(
            allocation["media"][0]["protocol_metadata_bytes"],
            review["capacity_breakdown"]["protocol_metadata_bytes"],
        )
        self.assertGreater(review["capacity_breakdown"]["protocol_metadata_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
