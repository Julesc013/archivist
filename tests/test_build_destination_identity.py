"""A drive/path replacement cannot redirect an approved retained build."""

from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change
from archivist import artifacts, recovery
from archivist.util import Problem, json_read


class BuildDestinationIdentityTests(Fixture):
    def args(self):
        self.file("data.bin", b"source bytes remain unchanged")
        plan = self.plan()
        stage = self.base / "staging"
        stage.mkdir()
        return {"plan_id": plan["id"], "output": str(stage / "set")}

    def test_offline_set_leaves_its_recorded_path_reserved_until_reconnection(self):
        args = self.args()
        result = approved_call(self.app, "build", args)
        output = Path(args["output"])
        unplugged = output.with_name("unplugged")
        output.rename(unplugged)
        # An empty path on a replacement disk is not a new build slot.
        self.assert_problem("STAGING_CHANGED", "preflight_build", args)
        self.assertFalse(output.exists())
        replacements = dict(args, output=str(output.with_name("second-set")))
        second = approved_call(self.app, "build", replacements)
        self.assertNotEqual(result["build_id"], second["build_id"])
        Path(replacements["output"]).rename(output)
        self.assert_problem("STAGING_CHANGED", "preflight_build", args)
        self.assertEqual(json_read(output / "BUILD.json")["id"], second["build_id"])
        output.rename(replacements["output"])
        unplugged.rename(output)
        resumed = approved_call(self.app, "build", args)
        self.assertEqual(resumed["build_id"], result["build_id"])
        self.assertEqual(len(self.app.call("builds")), 2)

    def test_approved_staging_ancestor_replacement_requires_new_review(self):
        args = self.args()
        stage = Path(args["output"]).parent
        review = self.app.call("preflight_build", args)
        stage.rename(self.base / "disconnected-staging")
        stage.mkdir()
        new = self.app.call("preflight_build", args)
        self.assertNotEqual(review["approval"], new["approval"])
        self.assert_problem("APPROVAL", "build", {**args, "approval": review["approval"]})
        self.assertEqual(list(stage.iterdir()), [])

    def test_deep_missing_output_binds_existing_ancestor_and_resumes(self):
        args = self.args()
        args["output"] = str(Path(args["output"]) / "one" / "two")
        review = self.app.call("preflight_build", args)
        self.assertEqual(
            Path(review["staging_location"]["path"]).resolve(), (self.base / "staging").resolve()
        )
        first = self.app.call("build", {**args, "approval": review["approval"]})
        second_review = self.app.call("preflight_build", args)
        self.assertNotEqual(review["approval"], second_review["approval"])
        second = self.app.call("build", {**args, "approval": second_review["approval"]})
        self.assertEqual(first["build_id"], second["build_id"])
        self.assertEqual(recovery.run(args["output"])["state"], "CONTENTS_VERIFIED")

    def test_replaced_output_after_readback_does_not_publish_or_write_marker(self):
        args = self.args()
        output = Path(args["output"])
        saved = output.with_name("detached-set")
        review = self.app.call("preflight_build", args)
        original = artifacts.recovery.verify_package
        swapped = []

        def replace_after_readback(*positional, **keywords):
            result = original(*positional, **keywords)
            if not swapped:
                external_change(lambda: (output.rename(saved), output.mkdir()))
                swapped.append(True)
            return result

        with mock.patch.object(artifacts.recovery, "verify_package", replace_after_readback):
            self.assert_problem(
                "STAGING_CHANGED", "build", {**args, "approval": review["approval"]}
            )
        self.assertEqual(list(output.iterdir()), [])
        self.assertTrue(list(saved.rglob("payload.tar")))
        self.assertFalse((saved / "ARCHIVE.json").exists())
        self.assertEqual(self.app.call("builds")[0]["state"], "INTERRUPTED")

    def test_failed_interruption_record_preserves_primary_build_failure(self):
        args = self.args()
        review = self.app.call("preflight_build", args)
        original = artifacts.atomic_json
        failure = OSError("original encoder ran out of space")

        def failed_interruption_record(path, value):
            if value.get("state") == "INTERRUPTED":
                raise OSError("no room for interruption record")
            return original(path, value)

        with mock.patch.object(artifacts, "build_package", side_effect=failure), mock.patch.object(
            artifacts, "atomic_json", failed_interruption_record
        ):
            with self.assertRaises(OSError) as caught:
                self.app.call("build", {**args, "approval": review["approval"]})
        self.assertIs(caught.exception, failure)
        self.assertIn("no room", " ".join(failure.build_cleanup_errors))
        self.assertEqual(self.app.call("builds")[0]["state"], "INTERRUPTED")
        self.assertEqual(json_read(Path(args["output"]) / "BUILD.json")["state"], "RUNNING")

    def test_unselected_registered_source_reserves_its_output_path_even_offline(self):
        self.file("a.txt")
        plan = self.plan()
        unrelated = self.base / "another-source"
        unrelated.mkdir()
        (unrelated / "keep.txt").write_bytes(b"other source")
        approved_call(self.app, "scan", {"root": str(unrelated), "backend": "filesystem"})
        args = {"plan_id": plan["id"], "output": str(unrelated / "archives")}
        self.assert_problem("OUTPUT_OVERLAP", "preflight_build", args)
        unrelated.rename(self.base / "disconnected-other-source")
        self.assert_problem("OUTPUT_OVERLAP", "preflight_build", args)
        self.assertFalse(unrelated.exists())
        permitted = {**args, "output": str(self.base / "staging")}
        review = self.app.call("preflight_build", permitted)
        result = self.app.call("build", {**permitted, "approval": review["approval"]})
        self.assertEqual(result["state"], "COMPLETE")

    def test_build_marker_catches_replacement_even_when_stat_identity_is_reused(self):
        args = self.args()
        output = Path(args["output"])
        review = self.app.call("preflight_build", args)
        original = recovery.verify_package
        replaced = []

        def replace_output(*positional, **keywords):
            result = original(*positional, **keywords)
            if not replaced:
                external_change(
                    lambda: (output.rename(output.with_name("detached-set")), output.mkdir())
                )
                replaced.append(True)
            return result

        with mock.patch.object(artifacts, "check_staging_location"), mock.patch.object(
            recovery, "verify_package", replace_output
        ):
            with self.assertRaises(Problem) as caught:
                self.app.call("build", {**args, "approval": review["approval"]})
        self.assertEqual(caught.exception.code, "MISSING_PATH")
        self.assertEqual(list(output.iterdir()), [])
        self.assertEqual(self.app.call("builds")[0]["state"], "INTERRUPTED")
