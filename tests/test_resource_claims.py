"""Overlapping jobs must not each promise the same unallocated bytes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from archivist import resources


class CapacityTests(unittest.TestCase):
    def test_concurrent_admission_is_atomic_and_drops_idle_domains(self):
        # All contenders see the same free space. Hold every successful
        # reservation until the last contender has made its decision.
        capacity = resources.Capacity()
        ready = Barrier(8, timeout=5)

        def compete(_):
            with capacity.claim("disk") as claim:
                admitted = claim.resize(3, 10)
                ready.wait()
                return admitted

        with ThreadPoolExecutor(max_workers=8) as workers:
            self.assertEqual(sum(workers.map(compete, range(8))), 3)
        self.assertEqual(capacity.pending("disk"), 0)
        self.assertFalse(capacity._totals)

    def test_resize_accounts_only_outstanding_bytes_and_failed_growth_keeps_claim(self):
        capacity = resources.Capacity()
        with capacity.claim("A") as first, capacity.claim("A") as second:
            self.assertTrue(first.resize(8, 10))
            self.assertFalse(second.resize(3, 10))
            self.assertTrue(second.resize(2, 10))
            self.assertFalse(first.resize(9, 10))
            self.assertEqual(capacity.pending("A"), 10)
            with capacity.claim("B") as separate:
                self.assertTrue(separate.resize(10, 10))
            # Six bytes have reached disk. Live free space now reflects them.
            self.assertTrue(first.resize(2, 4))
            self.assertEqual(capacity.pending("A"), 4)
            with self.assertRaises(ValueError):
                first.resize(-1, 0)
        self.assertEqual(capacity.pending("A"), 0)

    def test_image_allowance_and_diagnostics_recover_after_cancellation(self):
        with patch.object(resources, "headroom", return_value=4000):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                with resources.image_claims.claim("ram") as claim:
                    self.assertTrue(claim.resize(1600, 2000))
                    report = resources.report()
                    self.assertEqual(report["pending_image_bytes"], 1600)
                    if report["can_serialize"]:
                        self.assertEqual(report["automatic_image_bytes"], 200)
                    raise RuntimeError("cancelled")
            self.assertEqual(resources.report()["pending_image_bytes"], 0)
        resources.window(fresh=True)
