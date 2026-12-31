from unittest import mock
from archivist import artifacts, native_storage
from archivist.util import Problem
from archivist.progress import Progress
from archivist.store import Store
from test_core import Fixture
from approval_helpers import approved_call


class BuildReviewComponentTests(Fixture):
    def test_capacity_movement_and_identity_drift_are_distinct(self):
        self.file("example", b"fixture")
        plan = self.plan()
        parent = self.base / "stage-parent"
        parent.mkdir()
        output = str(parent / "stage")
        original = artifacts.shutil.disk_usage
        with Store(self.workspace) as store:
            first = artifacts.preflight_build(store, plan["id"], output, Progress())

            def changed_free(path):
                current = original(path)
                return type(current)(current.total, current.used + 1024, current.free - 1024)

            with mock.patch.object(artifacts.shutil, "disk_usage", side_effect=changed_free):
                capacity = artifacts.preflight_build(store, plan["id"], output, Progress())
            self.assertEqual(first["approval"], capacity["approval"])
            self.assertEqual(first["approval_components"], capacity["approval_components"])
            parent.rename(self.base / "prior-stage-parent")
            parent.mkdir()
            drift = artifacts.preflight_build(store, plan["id"], output, Progress())
            self.assertNotEqual(first["approval"], drift["approval"])
            changed = [
                key
                for key in first["approval_components"]
                if first["approval_components"][key] != drift["approval_components"][key]
            ]
            self.assertIn("staging_location", changed)
            self.assertIn("storage_binding", changed)

    def test_pool_visibility_change_revokes_build_approval_in_both_directions(self):
        self.file("file.dat", b"control")
        plan = self.plan(codec="none")
        output = self.base / "new"
        observed = {
            "id": "apfs:00000000-0000-0000-0000-000000000000",
            "basis": "simulated",
            "available_bytes": None,
            "shared": True,
            "constraints": {},
            "state": "OBSERVED",
            "issues": [],
        }
        missing = dict(observed, id=None, state="UNKNOWN", issues=["unavailable"])
        with Store(self.workspace) as store:
            args = (store, plan["id"], str(output), Progress())
            with mock.patch.object(native_storage, "allocation_pool", return_value=observed):
                first = artifacts.preflight_build(*args)
            with mock.patch.object(native_storage, "allocation_pool", return_value=missing):
                second = artifacts.preflight_build(*args)
            before, after = first["approval_components"], second["approval_components"]
            changed = [key for key in before if before[key] != after[key]]
            self.assertEqual(changed, ["storage_binding"])
            for previous, current, pool in ((first, second, missing), (second, first, observed)):
                with self.subTest(state=pool["state"]):
                    with mock.patch.object(native_storage, "allocation_pool", return_value=pool):
                        with self.assertRaises(Problem) as error:
                            artifacts.build(*args, previous["approval"])
                    self.assertEqual(error.exception.code, "APPROVAL")
                    self.assertEqual(
                        error.exception.detail["current_approval_components"],
                        current["approval_components"],
                    )
                    fields = error.exception.detail["current_storage_fields"]
                    self.assertEqual("allocation_pool" in fields, bool(pool["id"]))
                    self.assertNotIn(str(output.parent), str(fields))
                    self.assertEqual(error.exception.detail["current_pool_issues"], pool["issues"])
                    self.assertFalse(output.exists())

    def test_application_reports_current_storage_without_a_second_probe_on_refusal(self):
        self.file("data.txt")
        plan = self.plan()
        args = {"plan_id": plan["id"], "output": str(self.base / "set")}
        with mock.patch.object(
            native_storage, "allocation_pool", wraps=native_storage.allocation_pool
        ) as inspect:
            with self.assertRaises(Problem) as error:
                self.app.call("build", {**args, "approval": "expired"})
        self.assertEqual(error.exception.code, "APPROVAL")
        self.assertIn("filesystem", error.exception.detail["current_storage_fields"])
        self.assertEqual(inspect.call_count, 1)
        self.assertFalse((self.base / "set").exists())

    def test_fixture_reports_a_lost_pool_with_no_retry_or_output(self):
        self.file("data.txt")
        plan = self.plan()
        output = self.base / "set"
        found = dict(
            id="apfs:fixture", available_bytes=None, shared=True, state="OBSERVED", issues=[]
        )
        lost = dict(found, id=None, state="UNKNOWN", issues=["Native tool timed out"])
        with mock.patch.object(
            native_storage, "allocation_pool", side_effect=[found, lost]
        ) as inspect:
            with self.assertRaises(Problem) as error:
                approved_call(self.app, "build", {"plan_id": plan["id"], "output": str(output)})
        self.assertEqual(error.exception.code, "APPROVAL")
        self.assertEqual(error.exception.detail["changed_storage_fields"], ["allocation_pool"])
        self.assertEqual(error.exception.detail["current_pool_issues"], lost["issues"])
        self.assertEqual(inspect.call_count, 2)
        self.assertFalse(output.exists())
