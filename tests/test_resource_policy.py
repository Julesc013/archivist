"""Runtime sizing and growth at the boundary between private and saved data."""

import sqlite3
import unittest
from unittest.mock import patch

from test_core import Fixture
from archivist import resources

from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class ProjectRelease(Fixture):
    def test_only_after_closing_the_private_database(self):
        with patch.object(resources, "release_unused_memory") as release:
            with Store(self.workspace):
                pass
            with Store.in_memory(2 << 20) as store:

                def after_close():
                    with self.assertRaises(sqlite3.ProgrammingError):
                        store.db.execute("SELECT 1")

                release.side_effect = after_close
                store.release_caches()
                release.assert_not_called()
            release.assert_called_once_with()

    def test_reclaim_is_optional_even_on_a_failed_trial(self):
        import ctypes

        with patch.object(resources.sys, "platform", "linux"), patch.object(
            ctypes, "CDLL", side_effect=OSError("unavailable")
        ) as library:
            with self.assertRaisesRegex(ValueError, "primary"):
                with Store.in_memory(2 << 20):
                    raise ValueError("primary")
            library.assert_called_with(None)

    def test_allocator_hint_requires_platform_and_symbol(self):
        import ctypes

        with patch.object(ctypes, "CDLL") as library:
            with patch.object(resources.sys, "platform", "other"):
                resources.release_unused_memory()
            library.assert_not_called()
            with patch.object(resources.sys, "platform", "linux"):
                function = library.return_value["malloc_trim"]
                resources.release_unused_memory()
                function.assert_called_once_with(0)
                self.assertEqual(function.argtypes, [ctypes.c_size_t])
                library.return_value.__getitem__.side_effect = AttributeError
                resources.release_unused_memory()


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

    def test_encoder_scales_with_work_cpu_and_headroom(self):
        from archivist.native_command_recipes import zstd_encode

        with patch.object(resources, "_cpu_count", return_value=12):
            for amount in (None, 0, 64_000_000):
                with patch.object(resources, "headroom", return_value=amount):
                    self.assertEqual(resources.zstd_threads(1 << 40, 3), 1)
            with patch.object(resources, "headroom", return_value=4 * 10**15):
                self.assertEqual(resources.zstd_threads(1, 3), 1)
                self.assertEqual(resources.zstd_threads(64 << 20, 3), 4)
                self.assertEqual(resources.zstd_threads(1 << 40, 3), 12)
                self.assertEqual(resources.zstd_threads(1 << 40, 20), 1)
        self.assertIn("--single-thread", zstd_encode("zstd", 3, 1))
        self.assertIn("--single-thread", zstd_encode("zstd", 22, 8))
        self.assertIn("-T12", zstd_encode("zstd", 3, 12))

    def test_cpu_count_honours_ancestor_and_affinity(self):
        with patch.object(resources.sys, "platform", "linux"), patch.object(
            resources.os, "process_cpu_count", return_value=16, create=True
        ), patch.object(
            resources.os, "sched_getaffinity", return_value=set(range(8)), create=True
        ), patch.object(
            resources,
            "_read",
            side_effect=lambda path: {
                "/proc/self/cgroup": "0::/child",
                "/sys/fs/cgroup/cpu.max": "250000 100000",
                "/sys/fs/cgroup/child/cpu.max": "max 100000",
            }.get(str(path).replace(chr(92), "/"), ""),
        ):
            self.assertEqual(resources._cpu_count(), 2)

    def test_nested_cgroup_remaining_and_exhaustion(self):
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

    def test_legacy_controller_mounts_can_limit_a_modern_host(self):
        from archivist import recovery

        files = {
            "/proc/meminfo": "MemAvailable: 67108864 kB",
            "/proc/self/cgroup": "3:cpu,cpuacct:/team/a\n5:memory:/team/a:1\n0::/",
            "/limits/memory/memory.limit_in_bytes": str(512 << 20),
            "/limits/memory/memory.usage_in_bytes": str(448 << 20),
            "/limits/memory/a:1/memory.limit_in_bytes": str(256 << 20),
            "/limits/memory/a:1/memory.usage_in_bytes": str(16 << 20),
            "/limits/cpu/team/cpu.cfs_quota_us": "250000",
            "/limits/cpu/team/cpu.cfs_period_us": "100000",
            "/limits/cpu/team/a/cpu.cfs_quota_us": "-1",
            "/limits/cpu/team/a/cpu.cfs_period_us": "100000",
        }
        mounts = [
            ("/limits/cpu", ["", "", "", "/"], ["cgroup", "none", "rw,cpu,cpuacct"]),
            ("/limits/memory", ["", "", "", "/team"], ["cgroup", "none", "rw,memory"]),
        ]
        with patch.object(resources.sys, "platform", "linux"), patch.object(
            resources, "_read", lambda key: files.get(str(key).replace(chr(92), "/"), "")
        ), patch.object(recovery, "linux_mount_rows", return_value=mounts), patch.object(
            resources.os, "process_cpu_count", return_value=64, create=True
        ), patch.object(resources.os, "sched_getaffinity", return_value=set(range(8)), create=True):
            self.assertEqual(resources.headroom(), 64 << 20)
            self.assertEqual(resources._cpu_count(), 2)
            self.assertEqual(resources.zstd_threads(1 << 40, 3), 1)
            files["/limits/memory/memory.usage_in_bytes"] = str(520 << 20)
            self.assertEqual(resources.headroom(), 0)
            files["/limits/memory/memory.limit_in_bytes"] = str((1 << 63) - 4096)
            self.assertEqual(resources.headroom(), 240 << 20)
            with patch.object(recovery, "linux_mount_rows", side_effect=PermissionError()):
                self.assertEqual(resources.headroom(), 64 << 30)
                self.assertEqual(resources._cpu_count(), 8)
            files["/limits/memory/memory.limit_in_bytes"] = str(512 << 20)
            files["/proc/self/cgroup"] = "5:memory:/team/../other"
            self.assertEqual(resources.headroom(), 64 << 30)


class AutomaticBudgets(Fixture):
    def setUp(self):
        super().setUp()
        # Synthetic headroom and outstanding promises must describe one host.
        # Concurrent real trials belong to the separate shared-ledger tests.
        ledger = patch.object(resources, "image_claims", resources.Capacity())
        ledger.start()
        self.addCleanup(ledger.stop)

    def test_work_and_scratch_databases_share_live_cache_sizing(self):
        with patch.object(resources, "window", return_value=resources.Window(64_000_000)), Store(
            self.workspace
        ) as store:
            first = store.db.execute("PRAGMA cache_size").fetchone()[0]
            self.assertEqual(first, -(resources.Window(64_000_000).cache // 1024))
            for room in (64_000_000, 1 << 20, 4 * 10**15, 0):
                with self.subTest(room=room), patch.object(
                    resources, "window", return_value=resources.Window(room)
                ), store.temporary_database("cache-price-") as scratch:
                    expected = -max(1, min((1 << 31) - 1, resources.Window(room).cache // 1024))
                    self.assertEqual(scratch.execute("PRAGMA cache_size").fetchone()[0], expected)
                    self.assertEqual(scratch.execute("PRAGMA temp_store").fetchone()[0], 2)
            self.assertEqual(store.db.execute("PRAGMA cache_size").fetchone()[0], first)
        self.assertFalse(list(self.workspace.glob("cache-price-*")))

    def test_open_workspace_reprices_at_commit_and_drops_idle_pages_under_pressure(self):
        with patch.object(
            resources, "window", return_value=resources.Window(16 * 10**9)
        ) as live, Store(self.workspace) as store:
            statements = []
            store.db.set_trace_callback(statements.append)
            for available in (15 * 10**9, 64 * 10**6, 0, 4 * 10**9):
                statements.clear()
                live.return_value = resources.Window(available)
                store.commit()
                hint = -store.db.execute("PRAGMA cache_size").fetchone()[0]
                if available == 15 * 10**9:
                    self.assertFalse(any("cache_size=" in s for s in statements))
                else:
                    self.assertEqual(hint, max(1, live.return_value.cache // 1024))
                self.assertEqual("PRAGMA shrink_memory" in statements, available in (64 * 10**6, 0))
            with patch.object(resources, "configure_cache", side_effect=sqlite3.OperationalError):
                store.db.execute("CREATE TEMP TABLE witness(value INTEGER)")
                store.db.execute("INSERT INTO witness VALUES (1)")
                store.commit()
                self.assertFalse(store.db.in_transaction)
                self.assertEqual(store.db.execute("SELECT value FROM witness").fetchone()[0], 1)

    def test_scan_and_export_reprice_without_approval_drift(self):
        self.file("doc/sample")
        args = dict(root=str(self.source), output=str(self.base / "save.ap2"))
        with patch.object(resources, "headroom", return_value=64_000_000):
            review = self.app.call("preflight_export", args)
        with patch.object(resources, "headroom", return_value=4 * 10**15):
            newer = self.app.call("preflight_export", args)
            self.assertEqual(review["approval"], newer["approval"])
            self.assertGreater(newer["limit_per_database"], review["limit_per_database"])
            value = self.app.call("export", dict(args, approval=review["approval"]))
            self.assertTrue(value["export"]["readback"])
            self.assertGreater(value["limit_per_database"], 8 << 30)
            self.assertLess(value["database_bytes"], 1 << 20)

    @unittest.skipUnless(hasattr(sqlite3.Connection, "serialize"), "needs SQLite serialize")
    def test_strict_export_stops_on_known_shortfall_and_keeps_project(self):
        from archivist import evidence

        self.file("item")
        result = self.app.call("ram_plan", dict(root=str(self.source), retain=True))
        project = result["project"]
        path = self.base / "small.ap2"
        args = dict(project=project, output=str(path), no_disk_scratch=True)
        needed = 2 * result["database_bytes"]
        with patch.object(resources, "headroom", return_value=needed):
            with resources.image_claims.claim("ram") as peer:
                self.assertTrue(peer.resize(1, needed))
                self.assert_problem("RAM_IMAGE", "preflight_export", args)
            review = self.app.call("preflight_export", args)
        with patch.object(resources, "headroom", return_value=needed - 1), patch.object(
            evidence, "_try_image", side_effect=AssertionError
        ), patch.object(evidence, "_database_draft", side_effect=AssertionError):
            self.assert_problem("RAM_IMAGE", "export", dict(args, approval=review["approval"]))
        self.assertFalse(path.exists())
        self.assertEqual(self.app.call("ram_current")["project"], project)
        with patch.object(resources, "headroom", return_value=None):
            self.assertTrue(
                self.app.call("export", dict(args, approval=review["approval"]))["readback"]
            )

    def test_large_overrides_are_lazy(self):
        self.file("leaf")
        value = self.app.call(
            "ram_plan", dict(root=str(self.source), ram_budget=9 << 30, queue_bytes=2 << 30)
        )
        self.assertEqual(value["limit_per_database"], 9 << 30)
        self.assertEqual(value["queue_bytes"], 2 << 30)

    def test_large_desktop_media_reach_frozen_allocation_as_exact_bytes(self):
        from archivist import web

        self.file("doc/sample")
        plan = self.plan()
        cap = 8 * 10**21 + 1
        medium = dict(
            id="001",
            kind="disk",
            capacity=str(cap),
            occupied="1",
            max_file=str(cap - 1),
            reserve="0.001%",
        )
        raw = dict(plan_id=plan["id"], media=[dict(medium, id=str(i).zfill(3)) for i in range(300)])
        args = web.desktop_arguments("freeze_allocation", raw)
        self.assertEqual(web.desktop_arguments("plan_review", raw), args)
        self.assertEqual(web.desktop_arguments("preflight_export_review", raw), args)
        self.assertEqual(web.desktop_arguments("export_review", raw), args)
        result = self.app.call("freeze_allocation", args)
        self.assertEqual(len(result["media"]), 300)
        row = result["media"][1]
        self.assertEqual(row["id"], "001")
        self.assertEqual(row["capacity"], cap)
        self.assertEqual(row["max_file"], cap - 1)
        self.assertEqual(row["reserve"], 8 * 10**16)
        self.assertEqual(row["usable"], cap - 1 - 8 * 10**16)
        self.assertEqual(web.desktop_values(row)["capacity"], str(cap))
        self.assertEqual(raw["media"][0]["reserve"], "0.001%")
        for value in (cap, 0.5, True, "-1", "100%", "nan", "1e9%"):
            with self.subTest(value=value), self.assertRaises(Problem):
                web.desktop_arguments(
                    "freeze_allocation", dict(media=[dict(medium, reserve=value)])
                )
        self.assertEqual(
            web.desktop_arguments("allocate", {"media": [dict(capacity=15, reserve="10%")]})[
                "media"
            ][0]["reserve"],
            2,
        )

    def test_disk_spool_override_is_bounded_and_result_is_identical(self):
        for i in range(40):
            self.file("folder-%d/item" % i)
        narrow = self.scan(queue_bytes=20)
        large = self.scan(queue_bytes=1 << 30)
        self.assertEqual(narrow["fingerprint"], large["fingerprint"])
        self.assertEqual(narrow["counts"]["frontier_spilled"], 1)
        self.assertEqual(large["counts"]["frontier_spilled"], 0)

    def test_existing_cache_releases_entries_on_pressure(self):
        from archivist.path_cache import PathCache

        with patch.object(resources, "window", return_value=resources.Window(1 << 30)):
            cache = PathCache()
            for i in range(1023):
                cache[i] = str(i)
            self.assertGreater(len(cache), 0)
        with patch.object(resources, "window", return_value=resources.Window(0)):
            cache[1024] = "drop"
            self.assertEqual(len(cache), 0)

    def test_retained_save_can_change_route_without_changing_consent(self):
        from archivist import evidence

        self.file("dir/sub/item")
        result = self.app.call("ram_plan", dict(root=str(self.source), retain=True))
        store = self.app.trials.store
        self.assertFalse(store._paths)
        store._paths[1234] = "discard when idle"
        args = dict(project=result["project"], output=str(self.base / "retained.ap2"))
        with patch.object(resources, "headroom", return_value=4 * 10**15):
            first = self.app.call("preflight_export", args)
        self.assertFalse(store._paths)
        if hasattr(sqlite3.Connection, "serialize"):
            self.assertEqual(first["save_space"]["initial_image"], "memory")
        with patch.object(resources, "headroom", return_value=0), patch.object(
            evidence, "_try_image", side_effect=AssertionError
        ):
            final = self.app.call("preflight_export", args)
            self.assertEqual(first["approval"], final["approval"])
            self.assertEqual(final["save_space"]["initial_image"], "scratch")
            saved = self.app.call("export", dict(args, approval=first["approval"]))
            self.assertEqual(saved["database_image"], "scratch")
        self.assertFalse(list(self.base.rglob(".ap20-export-*")))
        self.app.call("ram_discard", dict(project=result["project"]))
        self.assertIsNone(self.app.trials.store)
        with self.assertRaises(sqlite3.ProgrammingError):
            store.db.execute("SELECT 1")

    def test_automatic_and_explicit_measurement_bind_exact_source_regions(self):
        self.file("sample", b"x" * 2048)
        plan = self.plan()
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True)
        with patch.object(resources, "headroom", return_value=64_000_000):
            first = self.app.call("preflight_sample", args)
        with patch.object(resources, "headroom", return_value=4 * 10**15):
            second = self.app.call("preflight_sample", args)
            self.assertEqual(first["approval"], second["approval"])
            self.assertGreater(second["read_allowance_bytes"], first["read_allowance_bytes"])
            self.assertEqual(second["read_bytes"], 2048)
            changed = self.app.call("preflight_sample", dict(args, max_bytes=1024))
            self.assertNotEqual(changed["approval"], second["approval"])
            explicit = self.app.call("preflight_sample", dict(args, max_bytes=128 << 20))
            self.assertEqual(explicit["read_bytes"], 2048)
            self.assertEqual(
                self.app.call("sample", dict(args, approval=first["approval"]))["sample_bytes"],
                2048,
            )


class SelectionTotals(unittest.TestCase):
    def test_checked_receipts_can_exceed_a_single_object_and_signed_sum(self):
        from contextlib import closing
        from archivist import recovery

        # Model the manifest walk without allocating payloads or huge file lists.
        def full_package(*args, selection=None):
            self.assertIsNone(selection)
            return recovery.MAX_BYTES, 1

        n = 32769
        with closing(sqlite3.connect(":memory:")) as db, patch.object(
            recovery, "validate_receipt", lambda *args, **kw: ({}, None, None)
        ), patch.object(recovery, "prepare_manifest_paths", full_package):
            profiles, total, count = recovery.prepare_paths(None, range(n), db)
        self.assertEqual(count, n)
        self.assertEqual(profiles, {recovery.BASE_PROFILE})
        self.assertEqual(total, n * recovery.MAX_BYTES)
        self.assertGreater(total, 2**63)
        self.assertGreaterEqual(recovery.MAX_SELECTION_BYTES, 8 * 10**21)

    def test_partial_large_plan_requires_a_matching_helper_and_no_missing_rows(self):
        from archivist import recovery

        ref = dict(package_id="P000001", receipt="receipt.json", receipt_sha256="e" * 64)
        index = dict(
            format="AP20Archive/1",
            packages=[ref],
            planned_packages=30_000_000,
            scope="PARTIAL_PLAN",
        )
        with self.assertRaises(recovery.RecoveryError):
            recovery.catalogue_references(index)
        index["helper_capabilities"] = list(recovery.HELPER_CAPABILITIES)
        self.assertEqual(recovery.catalogue_references(index), [ref])
        for field, value in (("planned_packages", 2**63), ("scope", "COMPLETE_PLAN")):
            with self.assertRaises(recovery.RecoveryError):
                recovery.catalogue_references({**index, field: value})

    def test_summary_crosses_signed_total_with_individually_valid_sizes(self):
        from archivist.survey import Summary

        summary = Summary(dict(snapshot_id="offline", depth=0, mix=False), None, Progress())
        for i in range(1000):
            summary.file(str(i), 8 * 10**18)
        self.assertEqual(summary.total["logical_bytes"], 8 * 10**21)
        self.assertGreater(summary.total["tar_member_budget"], 8 * 10**21)


class TransferPressure(unittest.TestCase):
    def test_slow_consumer_memory_pressure_and_short_reads_preserve_bytes(self):
        import io
        from types import SimpleNamespace
        from archivist import recovery

        data = bytes(range(256)) * 2048
        requests = []
        clock = [0.0]

        class Reader(io.BytesIO):
            def read(self, n):
                requests.append(n)
                return super().read(13 if len(requests) == 4 else n)

        from unittest.mock import patch

        output = bytearray()
        with patch.object(recovery, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            for block in recovery.transfer_blocks(
                Reader(data), lambda: 4096 if len(requests) >= 3 else 512 * 1024
            ):
                output.extend(block)
                if len(requests) == 2:
                    clock[0] += 1
        self.assertEqual(requests[:3], [65536, 131072, 65536])
        self.assertEqual(max(requests[3:]), 4096)
        self.assertEqual(output, data)

    def test_unknown_host_reports_no_speculative_image(self):
        with patch.object(resources, "headroom", return_value=None):
            report = resources.report()
        self.assertIsNone(report["headroom_bytes"])
        self.assertEqual(report["automatic_image_bytes"], 0)
        self.assertGreater(report["transfer_hint_bytes"], 0)
        resources.window(fresh=True)
