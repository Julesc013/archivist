"""Real process lifetime, exact byte counts and optional Linux coordination."""

from concurrent.futures import ThreadPoolExecutor
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

from archivist import claim_ledger as ledger

ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import sys
from archivist import claim_ledger
account = claim_ledger.Ledger(sys.argv[1])
key = claim_ledger.identity("test", sys.argv[2])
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

    def worker(self, size, limit):
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", CHILD, self.name, "pool", str(size), str(limit)],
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
