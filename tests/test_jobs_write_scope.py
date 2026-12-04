"""Background control storage retains its separately approved write boundary."""

from test_core import Fixture
from archivist import workspace_access
from archivist.jobs import Coordinator, Journal
from archivist.util import Problem


class JobWriteScopeTests(Fixture):
    owner = "coordinator-0123456789abcdef"

    def replace_workspace(self):
        self.workspace.rename(self.base / "original-workspace")
        self.workspace.mkdir()

    def assert_denied(self, callback, code="WRITE_ACCESS_REQUIRED"):
        with self.assertRaises(Problem) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_heartbeat_without_current_control_approval_creates_nothing(self):
        workspace_access.revoke(self.workspace)
        self.assert_denied(
            lambda: Journal(self.workspace).publish_observation(self.owner, []),
            "WORKSPACE_APPROVAL_REQUIRED",
        )
        self.assertFalse((self.workspace / "job-live.json").exists())
        self.assertEqual(list(self.workspace.glob("job-live.json.partial-*")), [])

    def test_heartbeat_refuses_replaced_control_directory_before_mutation(self):
        self.replace_workspace()
        self.assert_denied(lambda: Journal(self.workspace).publish_observation(self.owner, []))
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_job_binding_refuses_replaced_control_directory_before_mutation(self):
        self.replace_workspace()
        row = {
            "id": "task-0123456789abcdef",
            "intent_digest": "0" * 64,
            "control_generation": 1,
            "attempt_count": 0,
            "state": "QUEUED",
            "control": None,
        }
        self.assert_denied(lambda: Journal(self.workspace).publish_binding(row))
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_journal_body_cannot_mutate_unapproved_source(self):
        target = self.source / "callback-leak"
        with Journal(self.workspace).connection():
            self.assert_denied(lambda: target.write_bytes(b"not control state"))
        self.assertFalse(target.exists())

    def test_control_lock_needs_current_approval_before_creation(self):
        workspace_access.revoke(self.workspace)

        def acquire():
            with Journal(self.workspace).control_lock():
                self.fail("Unapproved control lock was acquired")

        self.assert_denied(acquire, "WORKSPACE_APPROVAL_REQUIRED")
        self.assertFalse((self.workspace / ".job-controls.lock").exists())

    def test_new_coordinator_refuses_revoked_authority_before_lock_creation(self):
        workspace_access.revoke(self.workspace)
        self.assert_denied(lambda: Coordinator(self.app), "WORKSPACE_APPROVAL_REQUIRED")
        self.assertFalse((self.workspace / ".jobs.lock").exists())

    def test_new_coordinator_refuses_replaced_control_directory(self):
        self.replace_workspace()
        self.assert_denied(lambda: Coordinator(self.app))
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_revocation_still_allows_shutdown_to_release_owned_descriptor(self):
        coordinator = Coordinator(self.app)
        workspace_access.revoke(self.workspace)
        coordinator.close()
        self.assertFalse(coordinator._monitor.is_alive())
        self.assertTrue(coordinator._released)
        self.assertFalse((self.workspace / "job-live.json").exists())

    def test_approved_heartbeat_preserves_normal_publication(self):
        journal = Journal(self.workspace)
        journal.publish_observation(self.owner, [])
        self.assertEqual(journal.live_observation()["owner"], self.owner)
        self.assertEqual(list(self.workspace.glob("job-live.json.partial-*")), [])
