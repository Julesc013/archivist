"""Read-only limits and owned execution probes precede payload writes."""

import os
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, reviewed_restore
from archivist import artifacts, recovery, storage_probe
from archivist.progress import Progress
from archivist.util import Problem


class StoragePreflightTests(Fixture):
    def facts(self, **changes):
        original = recovery.filesystem_facts
        value = original(self.base)
        value.update(changes)

        # Model the output volume, not the separately mounted evidence workspace.
        def observed(path):
            if Path(path).resolve() == self.app.workspace.resolve():
                return original(path)
            return value

        return mock.patch.object(recovery, "filesystem_facts", side_effect=observed)

    def test_build_preflight_checks_file_limit_without_writes_or_compression_credit(self):
        self.file("large.txt", b"compressible\n" * 100000)
        plan = self.plan(codec="gzip")
        output = self.base / "build"
        with self.facts(max_file_bytes=512000), mock.patch.object(storage_probe, "probe") as probe:
            self.assert_problem(
                "STAGING_FILE_LIMIT",
                "preflight_build",
                {"plan_id": plan["id"], "output": str(output)},
            )
        probe.assert_not_called()
        self.assertFalse(output.exists())

    def test_staging_readonly_rejected_during_readonly_review(self):
        self.file("x")
        plan = self.plan()
        with self.facts(read_only=True):
            self.assert_problem(
                "STAGING_READ_ONLY",
                "preflight_build",
                {"plan_id": plan["id"], "output": str(self.base / "build")},
            )
        self.assertFalse((self.base / "build").exists())

    def test_new_probe_cleans_its_own_files_and_preserves_neighbours(self):
        parent = self.base / "disk"
        parent.mkdir()
        neighbour = parent / "operator-data"
        neighbour.write_bytes(b"must remain")
        report = storage_probe.probe(parent, "staging", Progress())
        self.assertEqual(report["state"], "PASSED")
        self.assertTrue(report["cleanup_complete"])
        self.assertIn("no-replace-refuses-existing-directory", report["checks"])
        self.assertEqual(list(parent.iterdir()), [neighbour])
        self.assertEqual(neighbour.read_bytes(), b"must remain")

    def test_unsupported_publication_fails_before_payload_build_and_cleans_probe(self):
        self.file("x")
        plan = self.plan()
        args = {"plan_id": plan["id"], "output": str(self.base / "build")}
        review = self.app.call("preflight_build", args)
        self.assertEqual(review["storage_inspection"]["role"], "staging")
        with mock.patch.object(
            recovery,
            "publish_new",
            side_effect=recovery.RecoveryError("Filesystem lacks exclusive rename"),
        ), mock.patch.object(artifacts, "build_package") as build:
            with self.assertRaisesRegex(recovery.RecoveryError, "exclusive rename"):
                self.app.call("build", {**args, "approval": review["approval"]})
        build.assert_not_called()
        self.assertFalse(Path(args["output"]).exists())
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])

    def test_probe_cancellation_preserves_original_problem_and_cleans_owned_fixture(self):
        progress = Progress()
        original = recovery.publish_new

        def cancel_after_publication(source, destination):
            result = original(source, destination)
            progress.cancelled.set()
            return result

        with mock.patch.object(recovery, "publish_new", cancel_after_publication):
            with self.assertRaises(Problem) as caught:
                storage_probe.probe(self.base, "staging", progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])

    def test_generic_probe_refuses_ltfs_without_creating_fixture(self):
        with self.facts(driver="fuse.ltfs"):
            with self.assertRaises(Problem) as caught:
                storage_probe.probe(self.base, "destination")
        self.assertEqual(caught.exception.code, "STORAGE_LTFS")
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])

    def copy_args(self):
        self.file("data.bin", b"a" * 200000)
        built = self.build()
        medium = approved_call(
            self.app,
            "destination",
            {"path": str(self.base / "disk"), "label": "disk", "max_file": 10_000_000},
        )
        return {"bundle": built["path"], "destination": medium["id"]}

    def test_full_staging_path_charges_private_directory_receipt_and_terminator(self):
        self.file("outer/group/data")
        plan = self.plan(group_depth=2, outer_depth=2)
        output = self.base / "store"
        page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
        layout = next(iter(page["layout"].values()))
        folder = output / layout
        temporary = folder.with_name("." + folder.name + ".partial-00000000")
        size = len(os.fsencode(temporary / "receipt.json.partial-00000000"))
        args = dict(plan_id=plan["id"], output=str(output))
        with self.facts(path_max={"value": size, "unit": "bytes"}):
            self.assert_problem("ARCHIVE_LAYOUT", "preflight_build", args)
        with self.facts(path_max={"value": size + 1, "unit": "bytes"}):
            self.assertTrue(self.app.call("preflight_build", args)["approval"])
        self.assertFalse(output.exists())

    def test_copy_path_checks_unpublished_tree_before_any_replica_is_created(self):
        args = self.copy_args()
        root = Path(args["bundle"])
        index = recovery.read_json(root / "ARCHIVE.json")
        longest = max(len(ref["receipt"]) for ref in index["packages"])
        directory = self.base / "disk" / "AP20-archives"
        bound = len(os.fsencode(directory / ("replica-" + "0" * 20))) + 1 + longest + 5
        with self.facts(path_max={"value": bound, "unit": "bytes"}):
            self.assert_problem("ARCHIVE_LAYOUT", "preflight_copy", args)
        self.assertFalse(directory.exists())

    def test_disk_copy_charges_the_scratch_sibling_component(self):
        args = self.copy_args()
        size = len(".replica-" + "0" * 20 + ".partial-" + "0" * 32)
        with self.facts(name_max={"value": size - 1, "unit": "bytes"}):
            self.assert_problem("ARCHIVE_LAYOUT", "preflight_copy", args)
        with self.facts(name_max={"value": size, "unit": "bytes"}):
            self.assertTrue(self.app.call("preflight_copy", args)["approval"])
        self.assertFalse((self.base / "disk" / "AP20-archives").exists())

    def test_native_copy_file_limit_cannot_be_relaxed_by_configuration(self):
        args = self.copy_args()
        with self.facts(max_file_bytes=100000):
            self.assert_problem("DEST_FILE_LIMIT", "preflight_copy", args)
        self.assertFalse((self.base / "disk" / "AP20-archives").exists())

    def test_allocation_plan_handoff_rejects_different_valid_archive_set(self):
        args = self.copy_args()
        self.assert_problem(
            "COPY_PLAN_CHANGED", "preflight_copy", {**args, "expected_plan_id": "wrong-plan"}
        )
        review = self.app.call("preflight_copy", args)
        self.assertTrue(review["plan_id"])
        self.assertEqual(review["storage_inspection"]["role"], "destination")
        self.assert_problem(
            "COPY_PLAN_CHANGED",
            "copy",
            {**args, "expected_plan_id": "wrong-plan", "approval": review["approval"]},
        )
        self.assertFalse((self.base / "disk" / "AP20-archives").exists())

    def test_standalone_restore_refuses_expanded_file_limit_before_partial(self):
        self.file("data.bin", b"x" * 200000)
        root = Path(self.build()["path"])
        output = self.base / "restored"
        with self.facts(max_file_bytes=100000):
            with self.assertRaisesRegex(recovery.RecoveryError, "per-file limit"):
                reviewed_restore(root, output)
        self.assertFalse(output.exists())
        self.assertEqual(list(self.base.glob(".restored.partial-*")), [])

    def test_standalone_native_limit_cannot_be_relaxed_by_application(self):
        self.file("data.bin", b"x" * 200000)
        root = Path(self.build()["path"])
        with self.facts(max_file_bytes=100000):
            with self.assertRaisesRegex(recovery.RecoveryError, "per-file limit"):
                reviewed_restore(root, self.base / "restored", _max_file_bytes=1_000_000)

    def test_standalone_restore_refuses_readonly_before_partial(self):
        self.file("x")
        root = Path(self.build()["path"])
        with self.facts(read_only=True):
            with self.assertRaisesRegex(recovery.RecoveryError, "read-only"):
                reviewed_restore(root, self.base / "restored")
        self.assertEqual(list(self.base.glob(".restored.partial-*")), [])

    def test_standalone_probe_refuses_unsupported_publication_before_payload_read(self):
        self.file("x")
        root = Path(self.build()["path"])
        with mock.patch.object(
            recovery, "publish_new", side_effect=recovery.RecoveryError("No exclusive publication")
        ), mock.patch.object(recovery, "verify_package") as verify:
            with self.assertRaisesRegex(recovery.RecoveryError, "exclusive publication"):
                reviewed_restore(root, self.base / "restored")
        verify.assert_not_called()
        self.assertFalse((self.base / "restored").exists())
        self.assertEqual(list(self.base.glob(".restored.partial-*")), [])
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])

    def test_probe_detects_unsafe_overwriting_rename(self):
        def overwrite(source, destination):
            if destination.exists():
                destination.rmdir()
            os.rename(source, destination)

        with mock.patch.object(recovery, "publish_new", overwrite):
            with self.assertRaisesRegex(recovery.RecoveryError, "replaced an existing"):
                recovery.probe_storage(self.base)
        self.assertEqual(list(self.base.glob(".archivist-storage-check-*")), [])

    def test_probe_never_removes_unrecognised_entries_or_masks_original_failure(self):
        failure = OSError("primary publication error")

        def changed_fixture(source, destination):
            (destination.parent / "unrecognised.txt").write_bytes(b"retain this")
            raise failure

        with mock.patch.object(recovery, "publish_new", changed_fixture):
            with self.assertRaises(OSError) as caught:
                recovery.probe_storage(self.base)
        self.assertIs(caught.exception, failure)
        retained = Path(failure.storage_probe_retained_path)
        self.assertEqual((retained / "unrecognised.txt").read_bytes(), b"retain this")
        self.assertIn("Unexpected entry", failure.storage_probe_cleanup_error)
