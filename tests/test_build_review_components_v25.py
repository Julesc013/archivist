from unittest import mock
from archivist import artifacts, native_storage
from archivist.util import Problem
from archivist.progress import Progress
from archivist.store import Store
from test_core import Fixture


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
                    self.assertFalse(output.exists())
