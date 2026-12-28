"""Real process lifetime, exact byte counts and optional Linux coordination."""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from archivist import claim_ledger as ledger

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import sys
from archivist import claim_ledger
account = claim_ledger.Ledger(sys.argv[1])
key = bytes.fromhex(sys.argv[2])
print("ready",flush=True)
sys.stdin.readline()
accepted = account.replace(key, int(sys.argv[3]), int(sys.argv[4]))
print("yes" if accepted else "no",flush=True)
sys.stdin.readline()
if accepted:
    account.replace(key,0,None)
"""


@unittest.skipIf(ledger.shm is None, "Requires Linux POSIX shared memory")
class SharedCapacity(unittest.TestCase):
    def setUp(self):
        self.name = "/archivist-test-" + uuid.uuid4().hex
        self.account = ledger.Ledger(self.name)
        self.key = ledger.identity("test", "pool")
        self.addCleanup(self.cleanup)
        if not self.account.replace(self.key, 1, 1) or self.account.error:
            self.skipTest("No usable POSIX shared memory on this host")
        self.account.replace(self.key, 0, None)

    def cleanup(self):
        for key in list(self.account.slots):
            self.account.replace(key, 0, None)
        with contextlib.suppress(FileNotFoundError):
            ledger.shm.shm_unlink(self.name)

    def assert_retired(self):
        self.assertIsNone(self.account.fd)
        self.assertEqual(self.account.slots, {})
        with self.assertRaises(FileNotFoundError):
            fd = ledger.shm.shm_open(self.name, os.O_RDONLY)
            os.close(fd)

    def worker(self, size, limit, *, script=CHILD, key=None):
        child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                self.name,
                (key or self.key).hex(),
                str(size),
                str(limit),
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )

        def finish():
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
            child.stdin.close()
            child.stdout.close()

        self.addCleanup(finish)
        self.assertEqual(child.stdout.readline().strip(), "ready")
        return child

    def start(self, child):
        child.stdin.write("\n")
        child.stdin.flush()
        result = child.stdout.readline().strip()
        self.assertIn(result, ("yes", "no"))
        return result == "yes"

    def test_simultaneous_ap2_save_and_snapshot_across_independent_workspaces(self):
        from archivist import evidence, resources, recovery, workspace_budget
        from archivist.progress import Progress
        from archivist.store import Store
        from archivist.util import Problem

        script = """
import sys
from pathlib import Path
from archivist import claim_ledger, resources, workspace_budget
claim_ledger.host = claim_ledger.Ledger(sys.argv[1])
with resources.image_claims.claim("ram") as image, workspace_budget.pending_write(
    Path(sys.argv[3]), role="scratch"
) as scratch:
    assert image.resize(1, 10)
    scratch(100)
    assert not claim_ledger.host.error
    print("ready",flush=True)
    sys.stdin.readline()
    scratch(0)
    print("yes",flush=True)
    sys.stdin.readline()
"""
        with tempfile.TemporaryDirectory() as base, patch.object(ledger, "host", self.account):
            first = Path(base) / "first"
            second = Path(base) / "second"
            first.mkdir()
            second.mkdir()
            child = self.worker(first, 0, script=script)
            self.assertEqual(resources.image_claims.pending("ram"), 1)
            with patch.object(workspace_budget, "available", return_value=109):
                with workspace_budget.pending_write(second, role="destination") as check:
                    check(9)
                    with self.assertRaises(Problem):
                        check(10)
                    self.assertTrue(self.start(child))
                    check(109)
            with Store.in_memory(8 << 20) as store, recovery.scratch_scope(second):
                length = evidence.database_bytes(store.db)
                with patch.object(resources, "headroom", return_value=4 * length):
                    with evidence._export_image(store, Progress()) as (_, _, kind):
                        self.assertEqual(kind, "scratch")
                with patch.object(resources, "headroom", return_value=2 * length):
                    with self.assertRaises(Problem), evidence._export_image(
                        store, Progress(), memory_only=True
                    ):
                        self.fail("Strict image creation overcommitted memory")
                self.assertEqual(list(second.iterdir()), [])
                child.stdin.write("\n")
                child.stdin.flush()
                self.assertEqual(child.wait(timeout=10), 0)
                self.assertEqual(resources.image_claims.pending("ram"), 0)
                if hasattr(store.db, "serialize"):
                    with patch.object(resources, "headroom", return_value=4 * length):
                        with evidence._export_image(store, Progress()) as (_, _, kind):
                            self.assertEqual(kind, "memory")
            resources.window(fresh=True)
            self.assert_retired()

    def test_peer_reservations_use_shared_room_and_not_local_address_space(self):
        from archivist import resources, sampling

        # Another process holds 32 MiB. This process has 8 MiB left under
        # its own address-space limit. Only the host budget is shared.
        unit = 1 << 20
        child = self.worker(32 * unit, 64 * unit, key=ledger.identity("image", "ram"))
        self.assertTrue(self.start(child))
        self.addCleanup(resources.window, fresh=True)
        with patch.object(ledger, "host", self.account), patch.object(
            resources, "_address_room", return_value=8 * unit
        ), patch.object(resources, "_linux", return_value=[128 * unit]) as host:
            room = resources.window(fresh=True)
            self.assertEqual(room.available, 8 * unit)
            self.assertEqual(room.image, 2 * unit)
            self.assertEqual(sampling._trial_room(), 4 * unit)
            with resources.image_claims.claim("ram") as first:
                self.assertTrue(first.resize(3 * unit, room.memory_limit()))
                self.assertEqual(sampling._trial_room(), unit)
                with resources.image_claims.claim("ram") as second:
                    self.assertFalse(second.resize(unit + 1, room.memory_limit()))
                    self.assertTrue(second.resize(unit, room.memory_limit()))
                # Reduced host headroom must still include both promises.
                host.return_value = [70 * unit]
                tight = resources.window(fresh=True)
                self.assertEqual(tight.image, 0)
                self.assertEqual(sampling._trial_room(), 0)
                self.assertFalse(first.resize(3 * unit + 1, tight.memory_limit()))
                self.assertEqual(first.amount, 3 * unit)
                self.assertTrue(first.resize(3 * unit, tight.memory_limit()))
            self.assertEqual(resources.image_claims.pending("ram"), 32 * unit)
        child.stdin.write("\n")
        child.stdin.flush()
        self.assertEqual(child.wait(timeout=10), 0)
        self.assert_retired()

    def test_competing_processes_and_abrupt_exit(self):
        workers = [self.worker(4, 10) for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as threads:
            accepted = list(threads.map(self.start, workers))
        self.assertEqual(sum(accepted), 2)
        self.assertEqual(self.account.peers(self.key), 8)
        self.assertFalse(self.account.replace(self.key, 3, 10))
        self.assertTrue(self.account.replace(self.key, 2, 10))
        killed = workers[accepted.index(True)]
        killed.kill()
        killed.wait(timeout=10)
        self.assertEqual(self.account.peers(self.key), 4)
        self.assertTrue(self.account.replace(self.key, 6, 10))
        for child in workers:
            if child is not killed:
                child.stdin.write("\n")
                child.stdin.flush()
                self.assertEqual(child.wait(timeout=10), 0)
        self.assertEqual(self.account.peers(self.key), 0)
        self.account.replace(self.key, 0, None)
        self.assert_retired()

    def test_no_read_side_effects_and_reuse_after_last_owner_dies(self):
        amount = 8 * 10**21 + 1
        self.assertEqual(self.account.peers(self.key), 0)
        self.assert_retired()
        child = self.worker(amount, amount)
        self.assertTrue(self.start(child))
        self.assertEqual(self.account.peers(self.key), amount)
        other = ledger.identity("test", "other")
        self.assertTrue(self.account.replace(other, amount, amount))
        self.assertFalse(self.account.replace(self.key, 1, amount))
        self.account.replace(other, 0, None)
        child.kill()
        child.wait(timeout=10)
        self.assertEqual(self.account.peers(self.key), 0)
        self.assertTrue(self.account.replace(self.key, amount, amount))
        self.account.replace(self.key, 0, None)
        self.assert_retired()

    def test_unavailable_shared_memory_leaves_no_open_descriptor(self):
        with patch.object(ledger.shm, "shm_open", side_effect=PermissionError):
            self.assertTrue(self.account.replace(self.key, 10, 10))
            self.assertIsNone(self.account.fd)
            self.assertEqual(self.account.error, "PermissionError")
        from archivist import resources

        with patch.object(ledger, "host", self.account):
            diagnostic = resources.report()["claim_coordination"]
            self.assertIn("same-user", diagnostic["scope"])
            self.assertEqual(diagnostic["last_error"], "PermissionError")
        self.assert_retired()

    def test_unrecognised_objects_survive(self):
        fd = ledger.shm.shm_open(self.name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, b"not a budget")
            self.assertTrue(self.account.replace(self.key, 10, 10))
            self.assertIsNotNone(self.account.error)
            self.assertEqual(os.pread(fd, 20, 0), b"not a budget")
            self.assertEqual(os.fstat(fd).st_nlink, 1)
        finally:
            os.close(fd)

    def test_foreign_empty_object_is_never_adopted(self):
        fd = ledger.shm.shm_open(self.name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            self.assertTrue(self.account.replace(self.key, 1, 10))
            self.assertEqual(self.account.error, "OSError")
            self.assertEqual(os.fstat(fd).st_size, 0)
            self.assertEqual(os.fstat(fd).st_nlink, 1)
            self.assertIsNone(self.account.fd)
        finally:
            os.close(fd)

    def test_failed_initialization_does_not_strand_an_empty_object(self):
        with patch.object(ledger, "_write", side_effect=OSError("full")):
            self.assertTrue(self.account.replace(self.key, 1, 10))
            self.assertEqual(self.account.error, "OSError")
        self.assert_retired()
        self.assertFalse(self.account.replace(self.key, 11, 10))
        self.assertFalse(self.account.replace(self.key, 1 << 128, None))
        self.assert_retired()

    def test_busy_peer_cannot_be_bypassed_and_release_remains_possible(self):
        self.assertTrue(self.account.replace(self.key, 3, 10))
        child = self.worker(
            0,
            0,
            script="""
import os, sys
from archivist import claim_ledger as ledger
fd = ledger.shm.shm_open(sys.argv[1], os.O_RDWR)
assert ledger._take(fd, 0)
print("ready", flush=True)
sys.stdin.readline()
os.close(fd)
""",
        )
        self.assertFalse(self.account.replace(self.key, 4, 10))
        self.assertEqual(self.account.error, "TimeoutError")
        self.assertTrue(self.account.replace(self.key, 0, None))
        self.assertIsNone(self.account.fd)
        child.stdin.write("\n")
        child.stdin.flush()
        self.assertEqual(child.wait(timeout=10), 0)
        self.assertEqual(self.account.peers(self.key), 0)
        self.assertTrue(self.account.replace(self.key, 10, 10))
        self.account.replace(self.key, 0, None)
        self.assert_retired()

    def test_forked_child_sees_parent_only_as_peer(self):
        from archivist import resources

        with patch.object(ledger, "host", self.account), resources.image_claims.claim(
            "ram"
        ) as parent:
            self.assertTrue(parent.resize(7, 8))
            pid = os.fork()
            if not pid:
                result = 1
                try:
                    parent.close()
                    with resources.image_claims.claim("ram") as child:
                        if (
                            resources.image_claims.pending("ram") == 7
                            and not child.resize(2, 8)
                            and child.resize(1, 8)
                        ):
                            result = 0
                finally:
                    os._exit(result)
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
            self.assertEqual(resources.image_claims.pending("ram"), 7)
        self.assert_retired()

    def test_release_and_slot_reuse_inside_approved_workspace(self):
        from archivist import write_access

        second = ledger.identity("test", "second")
        with tempfile.TemporaryDirectory() as folder:
            review = write_access.review_targets(
                [{"path": str(Path(folder).resolve()), "role": "destination"}]
            )
            with write_access.authorized_scope(review, review["approval"]):
                self.assertTrue(self.account.replace(self.key, 1, 2))
                self.assertTrue(self.account.replace(second, 1, 2))
                length = os.fstat(self.account.fd).st_size
                for i in range(5):
                    self.assertTrue(self.account.replace(second, 0, None))
                    second = ledger.identity("test", str(i))
                    self.assertTrue(self.account.replace(second, 1, 2))
                    self.assertEqual(os.fstat(self.account.fd).st_size, length)
                self.account.replace(second, 0, None)
                self.account.replace(self.key, 0, None)
            self.assert_retired()
            self.assertEqual(list(Path(folder).iterdir()), [])
