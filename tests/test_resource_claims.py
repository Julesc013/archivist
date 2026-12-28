"""Overlapping jobs must not each promise the same unallocated bytes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from archivist import resources, claim_ledger


class CapacityTests(unittest.TestCase):
    def test_image_preview_and_admission_apply_the_same_two_ceilings(self):
        from archivist import evidence, ram_recovery
        from archivist.util import Problem

        class Serializer:
            def serialize(self):
                raise AssertionError("Admission must not allocate the database")

        db = Serializer()
        memory = resources.Window(80, 200)
        with patch.object(claim_ledger, "host") as host, patch.object(
            resources, "window", return_value=memory
        ):
            host.peers.return_value = 60
            host.replace.side_effect = lambda key, total, limit: (
                limit is None or total + 60 <= limit
            )
            with resources.image_claims.claim("ram") as ticket:
                self.assertTrue(evidence._use_ram_image(db, 20, False))
                self.assertFalse(evidence._use_ram_image(db, 21, False))
                self.assertTrue(evidence._use_ram_image(db, 20, False, ticket))
                self.assertFalse(evidence._use_ram_image(db, 21, False, ticket))
                self.assertEqual(ticket.amount, 40)
                self.assertTrue(evidence._use_ram_image(db, 40, True, ticket))
                with self.assertRaises(Problem):
                    ram_recovery._image_room(ticket, 41, 2)
                self.assertEqual(ticket.amount, 80)
                report = resources.report()
                self.assertEqual(report["local_pending_image_bytes"], 80)
                self.assertEqual(report["pending_image_bytes"], 140)
                self.assertEqual(report["shared_headroom_bytes"], 200)
                self.assertEqual(report["headroom_bytes"], 80)
            self.assertEqual(resources.image_claims.pending("ram"), 60)
            # The process still has 80 bytes, but another job now leaves
            # just 38 of the 100 bytes available to automatic work.
            host.peers.return_value = 62
            self.assertFalse(evidence._use_ram_image(db, 20, False))
            self.assertTrue(evidence._use_ram_image(db, 19, False))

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

    def test_delayed_progress_cannot_reopen_a_released_claim(self):
        capacity = resources.Capacity()
        with capacity.claim("pool") as prior:
            prior.resize(9, 10)
        with capacity.claim("pool") as current:
            current.resize(5, 10)
            with self.assertRaisesRegex(RuntimeError, "closed"):
                prior.resize(1, 10)
            self.assertEqual(capacity.pending("pool"), 5)
        self.assertEqual(capacity.pending("pool"), 0)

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

    @patch.object(claim_ledger, "host", None)
    def test_image_allowance_and_diagnostics_recover_after_cancellation(self):
        with patch.object(resources, "headroom", return_value=4000):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                with resources.image_claims.claim("ram") as claim:
                    self.assertTrue(claim.resize(1600, 2000))
                    report = resources.report()
                    self.assertEqual(report["pending_image_bytes"], 1600)
                    self.assertEqual(report["claim_coordination"]["scope"], "process")
                    self.assertIsNone(report["claim_coordination"]["last_error"])
                    if report["can_serialize"]:
                        self.assertEqual(report["automatic_image_bytes"], 200)
                    raise RuntimeError("cancelled")
            self.assertEqual(resources.report()["pending_image_bytes"], 0)
        resources.window(fresh=True)


class ImageTests(unittest.TestCase):
    def setUp(self):
        # Simulated headroom must be independent of unrelated test workers.
        local = patch.object(claim_ledger, "host", None)
        local.start()
        self.addCleanup(local.stop)

    def tearDown(self):
        self.assertEqual(resources.image_claims.pending("ram"), 0)
        resources.window(fresh=True)

    def test_strict_and_automatic_save_compete_for_temporary_copies(self):
        import sqlite3
        import tempfile
        from archivist import evidence, recovery
        from archivist.progress import Progress
        from archivist.store import Store
        from archivist.util import Problem

        if not hasattr(sqlite3.Connection, "serialize"):
            self.skipTest("Needs SQLite serialize")
        with Store.in_memory(8 << 20) as store, tempfile.TemporaryDirectory() as scratch:
            length = evidence.database_bytes(store.db)
            original = evidence._try_image

            def delayed(db):
                self.assertEqual(resources.image_claims.pending("ram"), length * 2)
                with recovery.scratch_scope(scratch), evidence._export_image(store, Progress()) as (
                    _,
                    _,
                    kind,
                ):
                    self.assertEqual(kind, "scratch")
                with patch.object(
                    resources, "headroom", return_value=length * 3
                ), self.assertRaises(Problem) as caught, evidence._export_image(
                    store, Progress(), memory_only=True
                ):
                    self.fail("A strict save cannot borrow promised memory")
                self.assertEqual(caught.exception.code, "RAM_IMAGE")
                return original(db)

            with patch.object(resources, "headroom", return_value=length * 4), patch.object(
                evidence, "_try_image", delayed
            ), evidence._export_image(store, Progress(), memory_only=True) as (_, _, kind):
                self.assertEqual(kind, "memory")

    def test_failure_releases_promise_before_scratch_fallback(self):
        from unittest.mock import Mock
        from archivist import evidence
        from archivist.progress import Progress
        from archivist.store import Store

        with Store.in_memory(8 << 20) as store:
            store.db = Mock(wraps=store.db, serialize=Mock(side_effect=MemoryError()))

            def scratch():
                self.assertEqual(resources.image_claims.pending("ram"), 0)
                raise OSError("scratch unavailable")

            with patch.object(resources, "headroom", return_value=128 << 20), patch.object(
                evidence.recovery, "scratch_directory", scratch
            ), self.assertRaisesRegex(OSError, "scratch unavailable"), evidence._export_image(
                store, Progress()
            ):
                self.fail("No image was available")


class DiskClaims(unittest.TestCase):
    def test_aliases_compete_until_bytes_reach_disk_and_other_pools_remain_free(self):
        from archivist import workspace_budget as budget
        from archivist.util import Problem

        def inspect(root, role):
            return {"filesystem": {"volume_id": root[0]}, "free_bytes": 1000}

        with patch.object(budget.storage_capabilities, "inspect_path", inspect), patch.object(
            budget, "available", return_value=1000
        ) as free:
            with budget.pending_write("A/first") as first:
                first(600)
                with budget.pending_write("A/alias", reserve=20) as alias:
                    alias(380)
                    with self.assertRaises(Problem):
                        alias(381)
                    with budget.pending_write("B/other") as other:
                        other(1000)
                free.return_value = 500
                first(100)
                with budget.pending_write("A/alias") as alias:
                    alias(400)
                    free.return_value = 499
                    with self.assertRaises(Problem):
                        first(100)
            self.assertFalse(budget.disk_claims._totals)
