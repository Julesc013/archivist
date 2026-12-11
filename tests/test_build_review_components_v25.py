from unittest import mock
from archivist import artifacts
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
