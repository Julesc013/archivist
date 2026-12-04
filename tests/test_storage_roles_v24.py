"""Known role incompatibilities refuse before creating any owned control files."""

from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_app
from archivist import recovery, storage_capabilities
from archivist.store import Store
from archivist.util import Problem


class StorageRoleTests(Fixture):
    def native_model(self, **changes):
        facts = recovery.filesystem_facts(self.base)
        facts.update(changes)
        return mock.patch.object(recovery, "filesystem_facts", return_value=facts)

    def test_application_refuses_ltfs_before_any_initialization_artifact(self):
        target = self.base / "new-workspace"
        with self.native_model(driver="fuse.ltfs"):
            with self.assertRaises(Problem) as caught:
                reviewed_app(target)
        self.assertEqual(caught.exception.code, "WORKSPACE_LTFS")
        self.assertFalse(target.exists())

    def test_store_refuses_readonly_before_directory_or_database_creation(self):
        target = self.base / "new-store"
        with self.native_model(read_only=True):
            with self.assertRaises(Problem) as caught:
                Store(target)
        self.assertEqual(caught.exception.code, "WORKSPACE_READ_ONLY")
        self.assertFalse(target.exists())

    def test_existing_workspace_changed_to_ltfs_is_not_opened(self):
        before = (self.app.workspace / "workspace.sqlite").read_bytes()
        with self.native_model(driver="fuse.ltfs"), mock.patch(
            "archivist.store.sqlite3.connect"
        ) as connect:
            with self.assertRaises(Problem) as caught:
                Store(self.app.workspace)
        self.assertEqual(caught.exception.code, "WORKSPACE_LTFS")
        connect.assert_not_called()
        self.assertEqual((self.app.workspace / "workspace.sqlite").read_bytes(), before)

    def test_disk_kind_on_ltfs_refuses_before_marker(self):
        target = self.base / "tape"
        target.mkdir()
        original = recovery.filesystem_facts

        def observed(path):
            facts = original(path)
            if Path(path).resolve() == target.resolve():
                facts.update(driver="fuse.ltfs")
            return facts

        with mock.patch.object(recovery, "filesystem_facts", side_effect=observed):
            self.assert_approved_problem(
                "DEST_LTFS_KIND", "destination", {"path": str(target), "label": "Tape"}
            )
        self.assertEqual(list(target.iterdir()), [])

    def test_readonly_archive_source_is_allowed_without_files(self):
        before = set(self.base.iterdir())
        with self.native_model(driver="fuse.ltfs", read_only=True):
            report = storage_capabilities.require_role(self.base, "archive_source")
        self.assertTrue(report["read_only"])
        self.assertEqual(set(self.base.iterdir()), before)

    def test_unknown_format_keeps_unknown_instead_of_blanket_refusal(self):
        with self.native_model(driver="unknown", name="unknown", read_only=None):
            report = storage_capabilities.require_role(self.base, "workspace")
        self.assertEqual(report["filesystem"]["name"], "unknown")

    def test_ltfs_optin_only_applies_to_replica_roles(self):
        with self.native_model(driver="fuse.ltfs"):
            self.assertEqual(
                storage_capabilities.require_role(self.base, "replica", ltfs=True)["role"],
                "replica",
            )
            for role in ("workspace", "scratch", "staging", "restore"):
                with self.subTest(role=role), self.assertRaises(Problem):
                    storage_capabilities.require_role(self.base, role, ltfs=True)
