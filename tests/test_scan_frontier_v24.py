"""Bound traversal memory without changing recorded membership or exclusions."""

import io
import os
import tracemalloc
from pathlib import Path
from unittest import mock

from test_core import Fixture
from archivist import inventory
from archivist.path_cache import PathCache
from archivist.progress import Progress
from archivist.store import Store
from archivist.traversal import DirectoryFrontier
from archivist.util import Problem


class FrontierTests(Fixture):
    def test_source_prefix_is_outside_the_relative_path_budget(self):
        with mock.patch("archivist.traversal.MAX_PATH_BYTES", 11):
            with DirectoryFrontier(self.base) as frontier:
                frontier.bind_root(self.source)
                frontier.append(self.source)
                with self.assertRaisesRegex(Problem, "selected source"):
                    frontier.append(self.base / "other" / "tree")
                with mock.patch.object(
                    Path, "relative_to", side_effect=AssertionError("prefix walk")
                ):
                    frontier.append(self.source / "abcde" / "12345")
                self.assertEqual(frontier.pop(), self.source / "abcde" / "12345")
                self.assertEqual(frontier.pop(), self.source)
                with self.assertRaises(Problem):
                    frontier.append(self.source / "abcde" / "123456")
                frontier.append(self.source / ".." / "sibling")
                with self.assertRaisesRegex(Problem, "Invalid relative directory"):
                    frontier.pop()

    def test_out_of_space_queuing_child_fails_scan_instead_of_reporting_bad_source(self):
        self.file("tree/leaf")
        with mock.patch.object(
            inventory,
            "DirectoryFrontier",
            side_effect=lambda root: DirectoryFrontier(root, memory_bytes=5),
        ), mock.patch.object(DirectoryFrontier, "_spill", side_effect=OSError("full")):
            with self.assertRaises(Problem) as failure:
                self.scan()
        self.assertEqual(failure.exception.code, "SCAN_FRONTIER")
        with Store(self.workspace) as store:
            self.assertEqual(store.one("SELECT state FROM snapshots")["state"], "FAILED")
            self.assertEqual(store.rows("SELECT * FROM issues"), [])

    def test_spill_keeps_lifo_unicode_for_large_frontier(self):
        with DirectoryFrontier(self.base, memory_bytes=65536) as frontier:
            for index in range(20000):
                frontier.append(self.source / ("Directory-α-" + str(index) + "x" * 80))
            self.assertTrue(frontier.spilled)
            self.assertEqual(frontier.peak_entries, 20000)
            self.assertGreater(frontier.peak_bytes, 2_000_000)
            for index in range(19999, -1, -1):
                self.assertEqual(
                    frontier.pop(), self.source / ("Directory-α-" + str(index) + "x" * 80)
                )
            self.assertFalse(frontier)
            self.assertEqual(frontier.bytes, 0)
        self.assertEqual(list(self.base.glob("archivist-scan-*")), [])

    def test_pending_frontier_memory_stays_bounded_when_queue_grows_fivefold(self):
        # Older pathlib versions resize the process-wide intern table when
        # creating path objects. That allocation depends on unrelated imports
        # and is not queue storage. Measure with incrementally generated path
        # strings, keeping every pending record alive in the frontier so that
        # retaining their contents in memory would still fail this bound.
        prefix = os.fspath(self.source) + os.sep
        tracemalloc.start()
        try:
            with DirectoryFrontier(self.base, memory_bytes=65536) as frontier:
                for index in range(20000):
                    frontier.append(prefix + "Directory-α-" + str(index) + "x" * 80)
                first_current = tracemalloc.get_traced_memory()[0]
                for index in range(20000, 100000):
                    frontier.append(prefix + "Directory-α-" + str(index) + "x" * 80)
                current, peak = tracemalloc.get_traced_memory()
                self.assertTrue(frontier.spilled)
                self.assertEqual(frontier.count, 100000)
                self.assertEqual(frontier.peak_entries, 100000)
                self.assertGreater(frontier.peak_bytes, 10_000_000)
                self.assertLess(peak, 2 * 1024 * 1024)
                self.assertLess(current - first_current, frontier.memory_bytes)
        finally:
            tracemalloc.stop()
        self.assertEqual(list(self.base.glob("archivist-scan-*")), [])

    def test_corrupt_frontier_length_refuses_before_unbounded_read(self):
        with DirectoryFrontier(self.base) as frontier:
            frontier.append(Path("small"))
            frontier.stream.seek(-4, os.SEEK_END)
            frontier.stream.write(b"\xff" * 4)
            with self.assertRaises(Problem) as caught:
                frontier.pop()
            self.assertEqual(caught.exception.code, "SCAN_FRONTIER")

    def test_close_failure_retains_primary_operation_failure(self):
        frontier = DirectoryFrontier(self.base)
        frontier.stream.close()
        frontier.stream = mock.Mock()
        frontier.stream.close.side_effect = OSError("secondary close")
        primary = Problem("CANCELLED", "primary cancellation")
        with self.assertRaises(Problem) as caught:
            with frontier:
                raise primary
        self.assertIs(caught.exception, primary)
        self.assertIn("secondary close", primary.frontier_cleanup_errors[0])

    def test_short_frontier_write_is_never_success(self):
        with DirectoryFrontier(self.base) as frontier:
            frontier.stream.close()

            class Short(io.BytesIO):
                def write(self, data):
                    return super().write(data[:1])

            frontier.stream = Short()
            with self.assertRaises(Problem):
                frontier.append(Path("directory"))
            self.assertEqual(frontier.count, 0)

    def test_real_wide_scan_spills_without_changing_hashes_or_membership(self):
        for index in range(80):
            self.file("folder-" + str(index) + "/data", b"bounded tree")
        original = DirectoryFrontier
        with mock.patch.object(
            inventory,
            "DirectoryFrontier",
            side_effect=lambda root: original(root, memory_bytes=128),
        ):
            spilled = self.scan(hash_files=True)
        normal = self.scan(hash_files=True)
        self.assertEqual(spilled["fingerprint"], normal["fingerprint"])
        self.assertEqual(spilled["counts"]["files"], 80)
        self.assertEqual(spilled["counts"]["frontier_spilled"], 1)
        self.assertEqual(spilled["counts"]["frontier_peak_entries"], 80)
        self.assertEqual(list(self.workspace.glob("archivist-scan-*")), [])

    def test_reconciliation_reads_evicted_parent_eligibility_from_sqlite(self):
        with Store(self.workspace) as store:
            builder = inventory.InventoryBuilder(
                store, str(self.source), "Excluded topology", "fixture", {}, Progress()
            )
            builder.add("", "directory")
            for index in range(20):
                builder.add("Excluded-" + str(index), "directory", eligible=False)
            for index in range(20):
                builder.add("Excluded-" + str(index) + "/child", "file", size=1)
            with mock.patch.object(
                inventory, "PathCache", side_effect=lambda: PathCache(max_entries=2, max_bytes=256)
            ):
                result = builder.finish()
            self.assertEqual(result["counts"]["eligible_files"], 0)
            self.assertEqual(
                store.db.execute(
                    "SELECT COUNT(*) FROM nodes WHERE kind='file' AND eligible=0"
                ).fetchone()[0],
                20,
            )
