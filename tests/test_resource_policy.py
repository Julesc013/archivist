"""Runtime sizing and growth at the boundary between private and saved data."""

import sqlite3
import unittest

from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


@unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "SQLite image support")
class ReopenedStore(unittest.TestCase):
    def test_copy_releases_loader_and_keeps_verified_pages(self):
        with Store.in_memory(2 << 20) as source:
            image = bytearray(source.db.serialize())
            expected = list(source.db.iterdump())
        # Exercise the copy even on small hosts. Only the pages used are allocated.
        with Store.in_memory(2 << 30, image=image) as store:
            self.assertEqual(len(image), 0)
            self.assertEqual(expected, list(store.db.iterdump()))
            page = store.db.execute("PRAGMA page_size").fetchone()[0]
            count = store.db.execute("PRAGMA max_page_count").fetchone()[0]
            self.assertEqual(count * page, 2 << 30)
            self.assertFalse(store.db.execute("PRAGMA database_list").fetchone()[2])
            store.db.execute("INSERT INTO meta VALUES ('probe','growing')")

    def test_cancel_copy_before_install(self):
        with Store.in_memory(2 << 20) as source:
            image = source.db.serialize()
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as caught:
            Store.in_memory(2 << 20, image=image, progress=progress)
        self.assertEqual(caught.exception.code, "CANCELLED")


class ResourceWindow(unittest.TestCase):
    def test_scale_and_failed_measurement(self):
        from archivist.resources import Window

        budgets = [Window(size) for size in (0, 64_000_000, 1 << 30, 4 * 10**15)]
        for name in ("database", "cache", "queue", "image"):
            values = [getattr(b, name) for b in budgets]
            self.assertEqual(values, sorted(set(values)))
        self.assertEqual(Window(None).image, 0)
        self.assertLess(Window(None).database, 64_000_000)
        self.assertLess(budgets[-1].cache, budgets[-1].working // 16)

    def test_nested_cgroup_remaining_and_exhaustion(self):
        from unittest.mock import patch
        from archivist import resources

        files = {
            "/proc/meminfo": "MemAvailable: 100000 kB",
            "/proc/self/cgroup": "0::/group/child",
            "/sys/fs/cgroup/group/memory.current": "9000",
            "/sys/fs/cgroup/group/memory.high": "12000",
            "/sys/fs/cgroup/group/child/memory.current": "6000",
            "/sys/fs/cgroup/group/child/memory.max": "20000",
        }
        with patch.object(resources.sys, "platform", "linux"), patch.object(
            resources, "_read", lambda key: files.get(str(key).replace(chr(92), "/"), "")
        ):
            self.assertEqual(resources.headroom(), 3000)
            files["/sys/fs/cgroup/group/memory.high"] = "8000"
            self.assertEqual(resources.headroom(), 0)
