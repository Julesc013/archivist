"""Crash recovery uses only local receipts and a separately checked compressed base."""

from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
import errno
import io
import json
import os
import sqlite3
import unittest
from unittest import mock

from approval_helpers import approved_arguments, approved_call, reviewed_app
from test_core import Fixture
from archivist import cli, evidence, inventory, jobs, planning, ram_recovery, recovery, resources
from archivist.progress import Progress
from archivist.util import Problem


class ReplayStorage(unittest.TestCase):
    def frames(self, ids, limit=32 * 1024**2):
        from contextlib import closing
        from types import SimpleNamespace

        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE nodes(id INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO nodes VALUES (?)", [(node,) for node in ids])
            return ram_recovery._ReplayFiles(
                SimpleNamespace(db=db, memory_limit=limit * 8), "scan", len(ids)
            )

    def test_dense_high_ids_round_trip_full_values_and_never_alias_a_gap(self):
        end = 2**63 - 1
        ids = (end - 4, end - 3, end - 2, end)
        cache = self.frames(ids)
        expected = {}
        for key, mtime in zip(ids, (None, 0, -(2**63), end)):
            entry = ('字/🍂/\\".txt', b'["name","digest"]', end, end, mtime, "text/small")
            cache.remember(key, entry)
            expected[key] = entry
        cache.seal(len(ids))
        self.assertTrue(cache.ready)
        for key, entry in expected.items():
            self.assertEqual(cache.get(key), entry)
        for key in (end - 1, end - 5, end + 1):
            self.assertIsNone(cache.get(key))

    def test_exact_path_bytes_share_the_frame_and_escaped_names_stay_lossless(self):
        from archivist.util import canonical

        for path in ("photos/2025/pic.jpg", 'quote"/file', "b\\a", "a\nb", "字/🍂", "e\u0301"):
            frame = canonical([path, "d" * 64])
            exact = frame.startswith(path.encode(), 2)
            sizes = []
            for body in (frame, b"!" + frame[1:]):
                with self.subTest(path=path, frame=body):
                    cache = self.frames((7,))
                    entry = (path, body, 42, 1024, 0, "text/small")
                    cache.remember(7, entry)
                    cache.seal(1)
                    self.assertEqual(cache.get(7), entry)
                    sizes.append(cache.remaining)
            self.assertEqual(sizes[0] - sizes[1], len(path.encode()) if exact else 0)

    def test_long_names_can_fit_the_same_budget_without_changing_any_digest_bytes(self):
        from archivist.util import canonical

        ids = range(128)
        cache = self.frames(ids, 512 * len(ids))
        entries = []
        for i in ids:
            path = ("é" * 120 + "/") * 4 + f'file\\{i}"🍂.jpg'
            entry = (path, canonical([path, f"{i:064x}"]), i, 2048, -i, "photo/small")
            cache.remember(i, entry)
            entries.append(entry)
        cache.seal(len(ids))
        self.assertTrue(cache.ready)
        self.assertGreaterEqual(cache.remaining, 0)
        self.assertEqual([cache.get(i) for i in reversed(ids)], entries[::-1])

    def test_packing_is_optional_for_short_paths_and_pressure_releases_long_names(self):
        from archivist.util import canonical

        cache = self.frames((1, 2), 1024)
        entry = ("file", b"frame", 0, 0, None, "text/small")
        path = "é" * 2048
        big = (path, canonical([path, "a" * 64]), 0, 0, None, "text/small")
        with mock.patch.object(ram_recovery.zlib, "compress", side_effect=MemoryError) as pack:
            cache.remember(1, entry)
            pack.assert_not_called()
            cache.remember(2, big)
            pack.assert_called_once()
        self.assertIsNone(cache.files)
        cache.seal(2)
        self.assertFalse(cache.ready)

    def test_size_limit_counts_slots_and_records_and_abandons_partial_work(self):
        ids = (3, 7)
        entry = ("file", b"payload", 0, 0, None, "text/small")
        allowance = 65536
        cache = self.frames(ids, allowance)
        for i in ids:
            cache.remember(i, entry)
        cache.seal(2)
        self.assertTrue(cache.ready)
        used = allowance - cache.remaining
        for limit, ready in ((used, True), (used - 1, False)):
            cache = self.frames(ids, limit)
            for i in ids:
                cache.remember(i, entry)
            cache.seal(2)
            self.assertEqual(cache.ready, ready)
            if not ready:
                self.assertIsNone(cache.files)
        for first, second in ((3, 3), (3, 2), (3, 8)):
            cache = self.frames(ids)
            for i in (first, second):
                cache.remember(i, entry)
            cache.seal(2)
            self.assertIsNone(cache.files)
        for keys in ((), (1, 2**63 - 1), (0, ram_recovery.FRAME_ENTRIES)):
            self.assertIsNone(self.frames(keys).files)

    def test_pressure_during_fill_releases_slots_and_records_immediately(self):
        cache = self.frames((1, 2, 3))
        entry = ("file", b"frame", 0, 0, None, "text/small")
        cache.remember(1, entry)
        self.assertIsNotNone(cache.files)
        with mock.patch.object(resources, "window", return_value=resources.Window(0)):
            cache.remember(2, entry)
            self.assertIsNone(cache.files)
        cache.remember(3, entry)
        cache.seal(3)
        self.assertFalse(cache.ready)

    def test_unavailable_memory_for_sampling_releases_a_sealed_cache(self):
        cache = self.frames((1,))
        cache.remember(1, ("file", b"frame", 0, 0, None, "text/small"))
        cache.seal(1)
        self.assertTrue(cache.ready)
        with mock.patch.object(resources, "window", side_effect=MemoryError):
            cache.check_budget()
        self.assertFalse(cache.ready)
        self.assertIsNone(cache.files)

    def test_cache_pressure_falls_back_before_publication(self):
        cache = self.frames((1, 2))
        with mock.patch.object(ram_recovery.sys, "getsizeof", side_effect=MemoryError):
            cache.remember(1, ("file", b"frame", 0, 0, None, "text/small"))
        cache.seal(2)
        self.assertFalse(cache.ready)
        self.assertIsNone(cache.files)


class Checkpoints(Fixture):
    def setUp(self):
        super().setUp()
        self.file("group/a.txt", b"example" * 2048)
        self.file("group/nested/b.data", b"x" * 65536)
        self.save = self.base / "saved.ap2"
        self.journal = jobs.Journal(self.workspace)
        self.request = dict(root=str(self.source), retain=True, output=str(self.save))

    def tearDown(self):
        self.app.trials.close()
        super().tearDown()

    def run_job(self, action, **args):
        if action in ("export", "revise", "revert", "sample"):
            args = approved_arguments(self.app, action, args)
        row = self.journal.enqueue(self.app, action, args)
        p = Progress()
        p.job_id = row["id"]
        attempt = self.journal.claim(p.job_id, "test")
        result = self.app.call(action, args, p)
        self.journal.finish(p.job_id, attempt, "COMPLETE", p.state(), result)
        return result

    def reopen(self):
        self.app.trials.close()
        self.app = reviewed_app(self.workspace)

    def recover(self, value, **args):
        return self.app.call(
            "ram_plan", dict(retain=True, recover_job=value["checkpoint"]["job"], **args)
        )

    def restart_for_replay(self, value):
        self.reopen()
        supported = callable(getattr(sqlite3.Connection, "deserialize", None))
        current = self.app.call("ram_current", dict(recoveries=True))
        self.assertEqual(current["available"], supported)
        self.assertIn(value["checkpoint"]["job"], [r["job"] for r in current["recoveries"]])
        if not supported:
            self.assert_problem(
                "RAM_READER", "ram_plan", dict(retain=True, recover_job=value["checkpoint"]["job"])
            )
            self.assertEqual(self.app.call("ram_current"), {"retained": False})
        return supported

    def test_replay_reuses_only_file_facts_and_rechecks_every_assignment(self):
        first = self.run_job("export", **self.request)
        split = self.run_job(
            "revise", plan_id=first["plan_ref"], split=dict(package_id="P000001", after=1)
        )
        latest = self.run_job("revise", plan_id=split["plan_ref"], merge=["P000001", "P000003"])
        self.source.rename(self.base / "offline")
        if not self.restart_for_replay(latest):
            return

        # Even an equal-count change in the original package order must fail.
        replay_ids = planning.membership.replay_ids

        @contextmanager
        def reverse(*args):
            with replay_ids(*args) as rows:
                yield reversed(list(rows))

        with mock.patch.object(planning.membership, "replay_ids", reverse):
            with self.assertRaises(Problem) as changed:
                self.recover(latest)
            self.assertEqual(changed.exception.code, "PLAN_CHANGED")
        self.assertFalse(self.app.call("ram_current")["retained"])

        @contextmanager
        def substitute_directory(*args):
            with replay_ids(*args) as rows:
                yield [1, *list(rows)[1:]]

        with mock.patch.object(planning.membership, "replay_ids", substitute_directory):
            with self.assertRaises(Problem) as changed:
                self.recover(latest)
            self.assertEqual(changed.exception.code, "MEMBERSHIP")
        self.assertFalse(self.app.call("ram_current")["retained"])

        for limit, entries, cached in [(0, 100, False), (65536, 1, False), (65536, 100, True)]:
            with self.subTest(limit=limit, entries=entries), mock.patch.object(
                ram_recovery, "FRAME_LIMIT", limit
            ), mock.patch.object(ram_recovery, "FRAME_ENTRIES", entries), mock.patch.object(
                inventory, "node_digest", wraps=inventory.node_digest
            ) as digests:
                restored = self.recover(latest)
                files = [
                    call.args[0]["id"]
                    for call in digests.call_args_list
                    if call.args[0]["kind"] == "file"
                ]
                self.assertEqual(len(set(files)), 2)
                self.assertEqual(len(files) == 2, cached)
                self.assertEqual(restored["plan"]["fingerprint"], latest["plan"]["fingerprint"])
                with self.app.trials.access_plan(restored["plan_ref"], Progress()) as (store, _):
                    self.assertIsNone(store.replay_frames)
                self.reopen()

    def test_pressure_between_packages_switches_back_to_checked_inventory(self):
        first = self.run_job("export", **self.request)
        split = self.run_job(
            "revise", plan_id=first["plan_ref"], split=dict(package_id="P000001", after=1)
        )
        latest = self.run_job("revise", plan_id=split["plan_ref"], merge=["P000001", "P000003"])
        self.source.rename(self.base / "offline")
        if not self.restart_for_replay(latest):
            return

        cached = []
        replay = planning.membership.replay_ids
        ordered = planning.membership.ordered

        @contextmanager
        def release_after_stream(store, *args):
            with replay(store, *args) as rows:
                yield rows
            cached.append(store.replay_frames)

        @contextmanager
        def observe_inventory(store, *args):
            if cached:
                self.assertFalse(cached[0].ready)
                self.assertIsNone(cached[0].files)
            with ordered(store, *args) as rows:
                yield rows

        budget = ram_recovery._ReplayFiles.check_budget

        def lower_budget(cache):
            if cached:
                with mock.patch.object(resources, "window", return_value=resources.Window(0)):
                    return budget(cache)
            return budget(cache)

        with mock.patch.object(
            planning.membership, "replay_ids", release_after_stream
        ), mock.patch.object(planning.membership, "ordered", observe_inventory), mock.patch.object(
            ram_recovery._ReplayFiles, "check_budget", lower_budget
        ):
            result = self.recover(latest)
        self.assertEqual(len(cached), 1)
        self.assertIsNone(cached[0].files)
        self.assertEqual(result["plan"]["fingerprint"], latest["plan"]["fingerprint"])

    def test_replay_expands_only_the_current_selected_ids_in_order(self):
        for i in range(1024):
            self.file(f"group/source-{i:04}.txt", b"x")
        first = self.run_job("export", **self.request)
        with self.app.trials.access_plan(first["plan_ref"], Progress()) as (store, plan):
            ids = [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM nodes WHERE name LIKE 'source-%' ORDER BY id"
                )
            ]
            with self.assertRaisesRegex(Problem, "checked file cache"):
                with planning.membership.replay_ids(store, plan["id"], "P000001"):
                    self.fail("ordinary plans must read the inventory")
        split = self.run_job("revise", plan_id=first["plan_ref"], move=dict(node_ids=ids[::2]))
        latest = self.run_job("revise", plan_id=split["plan_ref"], move=dict(node_ids=ids[1::8]))
        self.source.rename(self.base / "offline")
        if not self.restart_for_replay(latest):
            return
        replay_ids = planning.membership.replay_ids
        visits = []

        @contextmanager
        def compare(store, plan_id, pid):
            with planning.membership.identities(store, plan_id, pid) as rows:
                expected = [r["id"] for r in rows]
            with replay_ids(store, plan_id, pid) as ordered:
                actual = list(ordered)
            self.assertEqual(actual, expected)
            visits.append(len(actual))
            yield iter(actual)

        with mock.patch.object(planning.membership, "replay_ids", compare):
            restored = self.recover(latest)
        self.assertIn(512, visits)
        self.assertEqual(restored["plan"]["fingerprint"], latest["plan"]["fingerprint"])

    def test_sample_replay_survives_edits_without_reopening_originals(self):
        saved = self.run_job("export", **self.request, policy=dict(codec="gzip"))
        package = dict(plan_id=saved["plan_ref"], package_id="P000001")
        args = dict(package, planned=True, trial=dict(codec="xz", level=2))
        with mock.patch("archivist.sampling.regular_source", side_effect=AssertionError):
            review = self.app.call("preflight_sample", args)
            self.assertEqual(review["arguments"], args)
            self.assertEqual(review["read_bytes"], 79872)
            self.assert_problem(
                "APPROVAL", "sample", dict(args, approval=review["approval"], max_bytes=4096)
            )
        report = self.run_job("sample", **args)
        live = self.app.call("ram_current")
        self.assertEqual(live["plan_ref"], saved["plan_ref"])
        self.assertEqual(self.app.trials.status()["plan_ref"], live["plan_ref"])
        self.assertNotEqual(live["project"], saved["project"])
        self.assertEqual(live["plan"]["fingerprint"], saved["plan"]["fingerprint"])
        self.assertFalse(live["saved"])
        self.assertEqual(live["checkpoint"]["samples"], 1)
        self.assertEqual(report["checkpoint"], live["checkpoint"])
        self.assert_problem("RAM_STALE", "ram_discard", dict(project=saved["project"]))
        self.assert_problem("APPROVAL", "sample", dict(args, approval=review["approval"]))
        self.assertEqual(self.app.call("estimates", package)["rows"][0]["sample_id"], report["id"])
        revision = self.run_job(
            "revise",
            plan_id=saved["plan_ref"],
            compression=dict(packages="all", codec="xz", level=2),
        )
        again = self.run_job(
            "sample", plan_id=revision["plan_ref"], package_id="P000001", planned=True
        )
        self.assertEqual(again["checkpoint"]["proposals"], 2)
        self.assertEqual(again["checkpoint"]["changes"], 3)
        self.assertEqual(again["checkpoint"]["samples"], 2)
        self.source.rename(self.base / "offline")
        if not self.restart_for_replay(again):
            return
        with mock.patch("archivist.sampling.regular_source", side_effect=AssertionError):
            restored = self.recover(again)
            self.assertEqual(restored["proposals"], 2)
            ref = dict(package, plan_id=restored["plan_ref"])
            self.assertIn(
                self.app.call("estimates", ref)["rows"][0]["sample_id"], [report["id"], again["id"]]
            )
            out = self.run_job(
                "export", project=restored["project"], output=str(self.base / "copy.ap2")
            )
            self.reopen()
            fresh = self.recover(out)
            self.assertEqual(
                self.app.call("estimates", dict(package, plan_id=fresh["plan_ref"]))["rows"][0][
                    "basis"
                ],
                "SAMPLED",
            )
        self.reopen()
        with self.journal.connection() as store:
            report["results"][0]["forecast_encoded_bytes"] += 1
            store.db.execute(
                "UPDATE jobs SET result=? WHERE id=?",
                (json.dumps(report), report["checkpoint"]["job"]),
            )
            store.db.commit()
        self.assert_problem(
            "RAM_HISTORY", "ram_plan", dict(retain=True, recover_job=again["checkpoint"]["job"])
        )

    def test_sample_failure_keeps_the_previous_project_and_approvals(self):
        held = self.app.call(
            "ram_plan", dict(root=str(self.source), retain=True, policy=dict(codec="gzip"))
        )
        args = dict(plan_id=held["plan_ref"], package_id="P000001", planned=True)
        approved = approved_arguments(self.app, "sample", args)
        with mock.patch.object(ram_recovery, "record", side_effect=MemoryError):
            failure = self.assert_problem("RAM_LIMIT", "sample", approved)
            self.assertIsInstance(failure.__cause__, MemoryError)
        self.assertEqual(self.app.call("ram_current"), held)
        self.assertEqual(
            self.app.call("estimates", dict(plan_id=held["plan_ref"], package_id="P000001"))[
                "rows"
            ][0]["basis"],
            "HEURISTIC",
        )
        old = self.source.rename(self.base / "previous")
        self.source.mkdir()
        self.assert_problem("SOURCE_ROOT_CHANGED", "sample", approved)
        self.assertEqual(self.app.call("ram_current"), held)
        self.source.rmdir()
        old.rename(self.source)
        self.assertTrue(self.app.call("sample", approved)["whole"])

    def test_offline_group_edits_replay_and_keep_stale_tabs_out(self):
        first = self.run_job("export", **self.request)
        self.source.rename(self.base / "absent")

        def groups(value):
            return self.app.call("packages", dict(plan_id=value["plan_ref"], kind="data"))[
                "packages"
            ]

        def edit(value, **changes):
            return self.run_job("revise", plan_id=value["plan_ref"], **changes)

        (group,) = groups(first)
        pid = group["id"]
        request = dict(plan_id=first["plan_ref"], package_id=pid)
        before = self.app.call("members", request)["rows"]
        self.assertEqual(len(before), 2)
        self.assertEqual(self.app.call("package", request)["id"], pid)
        self.assertEqual(self.app.call("estimates", request)["rows"][0]["package_id"], pid)
        split = edit(first, split=dict(package_id=pid, after=1))
        self.assert_problem("RAM_STALE", "members", request)
        self.assertEqual([r["file_count"] for r in groups(split)], [1, 1])
        locked = edit(split, lock=dict(packages=[pid], locked=True))
        self.assertTrue(groups(locked)[0]["locked"])
        self.assert_problem(
            "PACKAGE_LOCKED",
            "preflight_revise",
            dict(plan_id=locked["plan_ref"], codec_changes={pid: dict(codec="none")}),
        )
        self.assert_problem(
            "PACKAGE_LOCKED", "ram_plan", dict(project=locked["project"], policy={})
        )
        self.assert_problem(
            "PACKAGE_LOCKED",
            "preflight_revert",
            dict(plan_id=locked["plan_ref"], target_plan_id=split["plan"]["id"]),
        )
        changed = edit(locked, compression=dict(packages="all", codec="gzip", level=1))
        self.assertEqual([g["codec"] for g in groups(changed)], [group["codec"], "gzip"])
        diff = self.app.call(
            "plan_diff", dict(plan_id=locked["plan"]["id"], target_plan_id=changed["plan_ref"])
        )
        self.assertEqual(len(diff["rows"]), 1)
        undone = self.run_job(
            "revert", plan_id=changed["plan_ref"], target_plan_id=locked["plan"]["id"]
        )
        self.assertEqual(undone["plan"]["fingerprint"], locked["plan"]["fingerprint"])
        unlocked = edit(undone, lock=dict(packages=[pid], locked=False))
        merged = edit(unlocked, merge=[r["id"] for r in groups(unlocked)])
        moved = edit(merged, move=dict(node_ids=[before[0]["id"]], target=None))
        self.assertEqual(moved["proposals"], 8)
        self.assertFalse(moved["saved"])
        self.assertEqual(self.app.call("plans"), [])
        if not self.restart_for_replay(moved):
            return
        restored = self.recover(moved)
        self.assertEqual(restored["plan"]["fingerprint"], moved["plan"]["fingerprint"])
        self.assertEqual(restored["checkpoint"]["changes"], 7)
        self.assert_problem("RAM_STALE", "packages", dict(plan_id=moved["plan_ref"]))
        self.assertEqual([r["file_count"] for r in groups(restored)], [1, 1])
        continued = self.base / "attached"
        approved_call(self.app, "import", dict(project=restored["project"], output=str(continued)))
        copied = reviewed_app(continued)
        self.assertEqual(len(copied.call("plans")), 8)
        self.assertEqual(
            copied.call("packages", dict(plan_id=restored["plan"]["id"], kind="data"))["packages"],
            groups(restored),
        )

    def test_memory_edit_preview_rollback_and_frozen_authority(self):
        held = self.app.call("ram_plan", dict(root=str(self.source), retain=True))
        args = dict(
            plan_id=held["plan_ref"], compression=dict(packages="all", codec="gzip", level=3)
        )
        request = approved_arguments(self.app, "revise", args)
        self.assert_problem(
            "APPROVAL", "revise", dict(request, compression=dict(packages="all", codec="none"))
        )
        with mock.patch("archivist.trial.preview", side_effect=MemoryError):
            failure = self.assert_problem("RAM_LIMIT", "revise", request)
            self.assertIsInstance(failure.__cause__, MemoryError)
        self.assertEqual(self.app.call("ram_current"), held)
        changed = self.app.call("revise", request)
        self.assertEqual(changed["proposals"], 2)
        self.assert_problem("RAM_STALE", "revise", request)
        self.assert_problem(
            "RAM_SCOPE",
            "preflight_build",
            dict(plan_id=changed["plan_ref"], output=str(self.base / "build")),
        )

    def test_large_completed_result_defers_under_pressure_and_recovers_without_rewriting(self):
        first = self.run_job("export", **self.request)
        second = self.run_job("ram_plan", project=first["project"], policy=dict(group_depth=8))
        tip = second["checkpoint"]["job"]
        self.reopen()
        with self.journal.connection() as control:
            # A large optional report changes neither the recorded plan nor its checkpoint.
            row = control.one("SELECT result FROM jobs WHERE id=?", (tip,))
            report = json.dumps(dict(json.loads(row["result"]), notes="x" * (2**21 + 1)))
            control.db.execute("UPDATE jobs SET result=? WHERE id=?", (report, tip))
            control.commit()
            page = dict(recoveries=True)
            with mock.patch.object(
                ram_recovery.resources,
                "window",
                return_value=ram_recovery.resources.Window(128 << 20),
            ):
                result = ram_recovery.discover(control, page)
                self.assertEqual(
                    [x["job"] for x in result["recoveries"]], [tip, first["checkpoint"]["job"]]
                )
                self.assertEqual(result["deferred"], [])
                base, _, changes = ram_recovery.history(control, tip, Progress())
                self.assertEqual(base, first["checkpoint"])
                self.assertEqual(len(list(changes)), 1)
            with mock.patch.object(
                ram_recovery.resources,
                "window",
                return_value=ram_recovery.resources.Window(16 << 20),
            ):
                result = ram_recovery.discover(control, page)
                self.assertEqual(
                    [x["job"] for x in result["recoveries"]], [first["checkpoint"]["job"]]
                )
                self.assertEqual(result["deferred"], [tip])
                text = io.StringIO()
                with redirect_stdout(text):
                    cli.print_result(result)
                self.assertIn("Deferred", text.getvalue())
                self.assertIn(tip, text.getvalue())
                self.assertIn(first["checkpoint"]["job"], text.getvalue())
                with self.assertRaises(Problem) as insufficient:
                    ram_recovery.history(control, tip, Progress())
                self.assertEqual(insufficient.exception.code, "RAM_LIMIT")
            self.assertEqual(
                control.one("SELECT result FROM jobs WHERE id=?", (tip,))["result"], report
            )
            with mock.patch.object(
                ram_recovery.resources,
                "window",
                return_value=ram_recovery.resources.Window(128 << 20),
            ):
                self.assertEqual(ram_recovery.discover(control, page)["recoveries"][0]["job"], tip)
        if callable(getattr(sqlite3.Connection, "deserialize", None)):
            self.source.rename(self.base / "offline")
            restored = self.recover(second)
            self.assertEqual(restored["plan"]["fingerprint"], second["plan"]["fingerprint"])

    def test_only_explicit_local_saves_appear_and_discovery_never_opens_the_file(self):
        preview = self.run_job("ram_plan", root=str(self.source), retain=True)
        self.assertNotIn("checkpoint", preview)
        self.assertEqual(self.app.call("ram_current", dict(recoveries=True))["recoveries"], [])
        first = self.run_job("export", project=preview["project"], output=str(self.save))
        second = self.run_job("ram_plan", project=preview["project"], policy=dict(group_depth=15))
        self.save.rename(self.base / "absent")
        self.reopen()
        with mock.patch.object(
            ram_recovery, "no_links", side_effect=AssertionError
        ), mock.patch.object(ram_recovery, "PAGE", 1):
            results = self.app.call("ram_current", dict(recoveries=True))
            self.assertEqual(results["recoveries"][0]["job"], second["checkpoint"]["job"])
            older = self.app.call("ram_current", dict(recoveries=True, before=results["before"]))
            self.assertEqual(older["recoveries"][0]["path"], str(self.save))
            self.assertEqual(older["recoveries"][0]["job"], first["checkpoint"]["job"])
        self.assert_problem("RAM_OPTIONS", "ram_current", dict(recoveries=True, before=False))
        self.assert_problem(
            "RAM_OPTIONS", "ram_plan", dict(recover_job="x", retain=True, root=str(self.source))
        )
        self.assert_problem("RAM_OPTIONS", "ram_plan", dict(recover_job="x"))
        self.assert_problem("RAM_HISTORY", "ram_plan", dict(recover_job="unknown", retain=True))
        archive = self.base / "history.ap2"
        clone = self.base / "copy"
        approved_call(self.app, "export", dict(output=str(archive)))
        approved_call(self.app, "import", dict(input=str(archive), output=str(clone)))
        copied = reviewed_app(clone)
        self.assertEqual(copied.call("ram_current", dict(recoveries=True))["recoveries"], [])
        with self.assertRaises(Problem) as refused:
            copied.call("ram_plan", dict(retain=True, recover_job=first["checkpoint"]["job"]))
        self.assertEqual(refused.exception.code, "RAM_HISTORY")

    def shell(self, *params):
        with redirect_stdout(io.StringIO()):
            return cli.execute(
                ["--workspace", str(self.workspace), "--json", "--quiet", *params],
                session_app=self.app,
            )

    def test_shell_uses_one_edit_command_on_each_store_and_binds_replay(self):
        held = self.shell("ram-plan", str(self.source), "--retain")
        ref = held["plan_ref"]
        (group,) = self.shell("packages", ref, "--kind", "data")["packages"]
        self.assertEqual(len(self.shell("members", ref, group["id"])["rows"]), 2)
        self.shell("export", str(self.save), "--ram-project", held["project"], "--yes")
        edits = self.base / "edit.json"
        edits.write_text(json.dumps({"lock": {"packages": [group["id"]], "locked": True}}))
        changed = self.shell("edit", ref, "--changes", str(edits), "--yes")
        self.assertEqual(changed["checkpoint"]["changes"], 1)
        self.assertTrue(
            self.shell("packages", changed["plan_ref"], "--kind", "data")["packages"][0]["locked"]
        )
        self.assertEqual(
            self.shell("estimates", changed["plan_ref"], "--package", group["id"])["rows"][0][
                "package_id"
            ],
            group["id"],
        )
        self.reopen()
        with jobs.Store(self.workspace) as store:
            altered = dict(changed, revision={"action": "revise", "edit": {"merge": []}})
            store.db.execute(
                "UPDATE jobs SET result=? WHERE id=?",
                (json.dumps(altered), changed["checkpoint"]["job"]),
            )
            store.db.commit()
        self.assert_problem(
            "RAM_HISTORY", "ram_plan", dict(retain=True, recover_job=changed["checkpoint"]["job"])
        )
        self.assertEqual(self.app.call("ram_current"), {"retained": False})

    @mock.patch.object(ram_recovery, "MAX_CHANGES", 64)
    def test_interleaved_samples_and_changes_at_recovery_limit(self):
        value = self.run_job("export", **self.request, policy=dict(codec="gzip"))

        def measure(plan):
            return self.run_job(
                "sample",
                plan_id=plan["plan_ref"],
                package_id="P000001",
                planned=True,
                max_bytes=4096,
            )

        def measured_ids(plan):
            with self.app.trials.access_plan(plan["plan_ref"], Progress()) as (store, _):
                return {
                    row[0]
                    for row in store.db.execute(
                        "SELECT id FROM measurements WHERE id GLOB 'sample-*'"
                    )
                }

        ids = set()
        for i in range(16):
            parent = value["plan"]["id"]
            ids.add(measure(value)["id"])
            edited = self.run_job(
                "revise",
                plan_id=value["plan_ref"],
                compression=dict(packages="all", codec="gzip", level=1 + i % 3),
            )
            ids.add(measure(edited)["id"])
            value = self.run_job("revert", plan_id=edited["plan_ref"], target_plan_id=parent)
            self.assertEqual(value["checkpoint"]["changes"], 4 * (i + 1))
        self.assertEqual(value["checkpoint"]["samples"], 32)
        self.assertEqual(value["proposals"], 33)
        mark = value["checkpoint"]
        last = measure(value)
        self.assertNotIn("checkpoint", last)
        self.assertEqual(last["recovery_limit"], 64)
        with redirect_stdout(io.StringIO()) as rendered:
            cli.print_result(last)
        self.assertIn("Recovery limit reached", rendered.getvalue())
        live = self.app.call("ram_current")
        self.assertEqual(live["recovery_limit"], 64)
        self.assertNotIn("checkpoint", live)
        self.source.rename(self.base / "offline")
        fresh = self.run_job("export", project=live["project"], output=str(self.base / "all.ap2"))
        self.assertEqual(fresh["checkpoint"]["changes"], 0)
        if not self.restart_for_replay(fresh):
            return
        with mock.patch("archivist.sampling.regular_source", side_effect=AssertionError):
            recovered = self.recover(fresh)
            self.assertEqual(recovered["proposals"], 33)
            self.assertEqual(measured_ids(recovered), ids | {last["id"]})
            self.reopen()
            older = self.recover(value)
            self.assertEqual(older["checkpoint"], mark)
            self.assertEqual(older["plan"]["fingerprint"], value["plan"]["fingerprint"])
            self.assertEqual(older["proposals"], 33)
            self.assertEqual(measured_ids(older), ids)

    def test_shell_sample_records_an_offline_measurement_without_a_new_proposal(self):
        held = self.shell("ram-plan", str(self.source), "--retain", "--codec", "gzip")
        ref = held["plan_ref"]
        self.shell("export", str(self.save), "--ram-project", held["project"], "--yes")
        preview = self.shell("sample", ref, "P000001", "--review-only", "--max-bytes", "4KiB")
        self.assertEqual(preview["read_bytes"], 4096)
        report = self.shell("sample", ref, "P000001", "--max-bytes", "4KiB", "--yes")
        self.assertEqual(report["sample_bytes"], 4096)
        self.assertEqual(report["plan_ref"], ref)
        self.assertEqual(self.shell("ram-current")["project"], report["project"])
        self.source.rename(self.base / "offline")
        if not self.restart_for_replay(report):
            return
        later = self.recover(report)
        self.assertEqual(later["proposals"], 1)
        self.assertEqual(
            self.shell("estimates", later["plan_ref"], "--package", "P000001")["rows"][0][
                "sample_id"
            ],
            report["id"],
        )

    def test_shell_records_only_after_save_and_leaves_unrelated_jobs_queued(self):
        unrelated = self.journal.enqueue(self.app, "ram_plan", dict(root=str(self.source)))
        first = self.shell("ram-plan", str(self.source), "--retain")
        second = self.shell("ram-replan", first["project"], "--group-depth", "16")
        self.assertEqual(len(self.journal.list()), 1)
        anchor = self.shell("export", str(self.save), "--ram-project", second["project"], "--yes")
        change = self.shell("ram-replan", second["project"], "--group-depth", "4")
        self.assertEqual(change["checkpoint"]["base"], anchor["checkpoint"]["job"])
        self.reopen()
        entries = self.shell("ram-recoveries")
        self.assertEqual(len(entries["recoveries"]), 2)
        self.assertEqual(entries["recoveries"][0]["path"], str(self.save))
        self.assertEqual(self.journal.show(unrelated["id"])["state"], "QUEUED")
        if entries["available"]:
            self.source.rename(self.base / "offline")
            result = self.shell(
                "ram-recover", entries["recoveries"][0]["job"], "--ram-budget", "8MiB"
            )
            self.assertEqual(result["plan"]["fingerprint"], change["plan"]["fingerprint"])
            self.assertEqual(result["proposals"], 3)
        with self.assertRaises(Problem) as stopped:
            cli.execute(["ram-recover", "aaa", "--quiet"])
        self.assertEqual(stopped.exception.code, "RAM_SESSION")

    def test_relative_shell_paths_have_the_same_binding_before_and_after_journaling(self):
        original = os.getcwd()
        try:
            os.chdir(self.base)
            result = self.shell(
                "ram-plan", "source", "--retain", "--output", "first copy.ap2", "--yes"
            )
            self.assertEqual(result["export"]["path"], str(self.base / "first copy.ap2"))
            self.source.rename(self.base / "offline")
            saved = self.shell("export", "saved.ap2", "--ram-project", result["project"], "--yes")
            self.assertEqual(saved["path"], str(self.save))
            records = self.shell("ram-recoveries")["recoveries"]
            self.assertEqual(
                [r["path"] for r in records], [saved["path"], result["export"]["path"]]
            )
        finally:
            os.chdir(original)

    def test_queued_relative_summary_and_import_keep_the_reviewed_paths(self):
        first = self.shell(
            "ram-plan", str(self.source), "--retain", "--output", str(self.save), "--yes"
        )
        original = os.getcwd()
        try:
            os.chdir(self.base)
            for action, request in (
                (
                    "export_inventory",
                    dict(project=first["project"], output="tree.jsonl.gz", depth=1),
                ),
                ("import", dict(input="saved.ap2", output="imported")),
            ):
                self.run_job(action, **approved_arguments(self.app, action, request))
        finally:
            os.chdir(original)
        self.assertTrue((self.base / "tree.jsonl.gz").is_file())
        imported = reviewed_app(self.base / "imported")
        self.assertEqual(imported.call("plans")[0]["fingerprint"], first["plan"]["fingerprint"])
        self.assertFalse(imported.call("ram_current", dict(recoveries=True))["recoveries"])

    def test_review_of_a_relative_output_cannot_move_to_another_directory(self):
        first = self.shell("ram-plan", str(self.source), "--retain")
        original = os.getcwd()
        other = self.base / "other"
        other.mkdir()
        try:
            os.chdir(self.base)
            requested = dict(project=first["project"], output="saved.ap2")
            approval = self.app.call("preflight_export", requested)
            self.assertEqual(requested["output"], "saved.ap2")
            self.assertEqual(approval["arguments"]["output"], str(self.save))
            os.chdir(other)
            self.assert_problem(
                "APPROVAL", "export", dict(requested, approval=approval["approval"])
            )
            self.assertFalse(self.save.exists())
            self.assertFalse((other / "saved.ap2").exists())
        finally:
            os.chdir(original)

    def test_quit_and_interrupt_preserve_unsaved_work_until_an_explicit_choice(self):
        first = self.shell("ram-plan", str(self.source), "--retain")
        key = first["project"]
        inputs = ["quit", KeyboardInterrupt(), EOFError(), "ram-current", "ram-discard " + key, "q"]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("builtins.input", side_effect=inputs), mock.patch(
            "sys.stdin.isatty", return_value=True
        ), redirect_stdout(out), redirect_stderr(err):
            cli.shell(self.app, quiet=True)
        self.assertEqual(err.getvalue().count("ram-discard " + key), 3)
        self.assertIn("--ram-project " + key, err.getvalue())
        self.assertIn(key, out.getvalue())
        self.assertFalse(self.app.call("ram_current")["retained"])
        self.assertFalse(self.save.exists())

    def test_command_interrupt_returns_to_shell_and_closed_pipe_warns_once(self):
        first = self.shell("ram-plan", str(self.source), "--retain")
        err = io.StringIO()
        with mock.patch("builtins.input", side_effect=["ram-current", EOFError()]), mock.patch(
            "sys.stdin.isatty", return_value=False
        ), mock.patch.object(cli, "execute", side_effect=KeyboardInterrupt), redirect_stdout(
            io.StringIO()
        ), redirect_stderr(err):
            cli.shell(self.app)
        self.assertIn("Interrupted", err.getvalue())
        self.assertEqual(err.getvalue().count("Input closed"), 1)
        self.assertEqual(self.app.call("ram_current")["project"], first["project"])

    def test_read_during_final_commit_cannot_promise_or_lose_the_save(self):
        args = approved_arguments(self.app, "export", self.request)
        original = self.journal.finish

        def before_commit(*pos, **kwargs):
            pending = self.app.call("ram_current")
            self.assertTrue(pending["saved"] and pending["recovery_gap"])
            self.assertNotIn("checkpoint", pending)
            self.assertEqual(self.shell("ram-recoveries")["recoveries"], [])
            return original(*pos, **kwargs)

        with mock.patch.object(self.journal, "finish", before_commit):
            saved = self.journal.run_session(self.app, "export", args, Progress())
        live = self.app.call("ram_current")
        self.assertNotIn("recovery_gap", live)
        self.assertEqual(live["checkpoint"], saved["checkpoint"])

    def test_failed_journal_finish_breaks_recovery_until_next_verified_save(self):
        first = self.shell(
            "ram-plan", str(self.source), "--retain", "--output", str(self.save), "--yes"
        )
        self.source.rename(self.base / "offline")
        with mock.patch.object(
            jobs.Journal, "finish", side_effect=sqlite3.OperationalError("database or disk is full")
        ), self.assertRaisesRegex(sqlite3.OperationalError, "is full"):
            self.shell("ram-replan", first["project"], "--group-depth", "2")
        current = self.shell("ram-current")
        self.assertEqual(current["proposals"], 2)
        self.assertTrue(current["recovery_gap"])
        self.assertNotIn("checkpoint", current)
        self.journal.recover()
        third = self.shell("ram-replan", current["project"], "--group-depth", "3")
        self.assertTrue(third["recovery_gap"])
        self.assertNotIn("checkpoint", third)
        entries = self.shell("ram-recoveries")
        self.assertEqual(
            [row["job"] for row in entries["recoveries"]], [first["checkpoint"]["job"]]
        )
        fresh = self.shell(
            "export", str(self.base / "new.ap2"), "--ram-project", third["project"], "--yes"
        )
        self.assertNotIn("recovery_gap", self.shell("ram-current"))
        self.assertEqual(fresh["checkpoint"]["changes"], 0)
        if entries["available"]:
            self.reopen()
            self.assertEqual(self.recover(fresh)["proposals"], 3)

    def test_restore_more_than_sixty_four_changes_offline(self):
        result = self.run_job("export", **self.request)
        for i in range(66):
            result = self.run_job(
                "ram_plan", project=result["project"], policy={"group_depth": i % 2 + 1}
            )
        self.assertEqual(result["checkpoint"]["changes"], 66)
        self.source.rename(self.base / "offline")
        if self.restart_for_replay(result):
            replayed = self.recover(result)
            self.assertEqual(replayed["plan"]["fingerprint"], result["plan"]["fingerprint"])
            self.assertEqual(replayed["proposals"], 67)
            self.assertIsNone(self.app.trials.store.replay_frames)

    def test_shell_single_operation_saves_once_and_stops_at_change_bound(self):
        first = self.shell(
            "ram-plan", str(self.source), "--retain", "--output", str(self.save), "--yes"
        )
        self.assertTrue(first["saved"] and first["retained"])
        with mock.patch.object(ram_recovery, "MAX_CHANGES", 1):
            second = self.shell("ram-replan", first["project"], "--group-depth", "1")
            third = self.shell("ram-replan", second["project"], "--group-depth", "2")
            self.assertEqual(third["recovery_limit"], 1)
            self.assertNotIn("checkpoint", third)
            self.assertEqual(len(self.shell("ram-recoveries")["recoveries"]), 2)
            self.assertEqual(self.app.call("ram_current")["proposals"], 3)

    def test_first_save_failure_keeps_the_completed_scan_for_an_offline_retry(self):
        fault = OSError(errno.ENOSPC, "No space left")
        with mock.patch.object(evidence, "publish_new", side_effect=fault):
            failure = self.assert_approved_problem("OSError", "export", self.request)
        self.assertIs(failure.__cause__, fault)
        self.assertEqual(failure.detail["errno"], errno.ENOSPC)
        current = self.app.call("ram_current")
        self.assertFalse(current["saved"])
        self.assertNotIn("checkpoint", current)
        self.assertEqual(current["project"], failure.detail["retained_project"])
        self.assertFalse(self.save.exists())
        self.source.rename(self.base / "offline")
        with mock.patch.object(inventory, "scan_filesystem", side_effect=AssertionError):
            result = self.run_job(
                "export", project=current["project"], output=str(self.base / "new.ap2")
            )
            self.assertTrue(result["readback"])
            self.assertEqual(result["checkpoint"]["changes"], 0)
        self.assertTrue(self.app.call("ram_current")["saved"])

    def test_first_save_interrupted_during_scan_installs_nothing(self):
        p = Progress()
        p.cancelled.set()
        with self.assertRaises(Problem) as stopped:
            approved_call(self.app, "export", self.request, p)
        self.assertEqual(stopped.exception.code, "CANCELLED")
        self.assertFalse(self.app.call("ram_current")["retained"])

    def test_no_replacement_and_no_accidental_retention(self):
        self.assert_problem("RAM_OPTIONS", "preflight_export", dict(self.request, retain=1))
        approved = approved_arguments(self.app, "export", self.request)
        self.assert_problem(
            "APPROVAL", "export", {k: v for k, v in approved.items() if k != "retain"}
        )
        self.app.call("ram_plan", dict(root=str(self.source), retain=True))
        self.assert_problem("RAM_ACTIVE", "export", approved)
        self.assertFalse(self.save.exists())

    @unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "needs SQLite deserialize")
    def test_reopen_with_source_offline_and_replay_branched_changes(self):
        first = self.run_job("export", **self.request)
        original = self.app.call("forecast", {"project": first["project"]})
        second = self.run_job("ram_plan", project=first["project"], policy=dict(group_depth=2))
        third = self.run_job(
            "ram_plan",
            project=second["project"],
            policy=dict(codec="gzip", level=1),
            label="Use gzip",
        )
        self.source.rename(self.base / "offline")
        self.reopen()
        with mock.patch.object(
            inventory, "scan_filesystem", side_effect=AssertionError
        ), mock.patch.object(recovery, "temporary_database", side_effect=AssertionError):
            saved = self.recover(first)
            self.assertTrue(saved["saved"])
            self.assertNotEqual(saved["project"], first["project"])
            self.assertEqual(self.app.call("forecast", {"project": saved["project"]}), original)
            self.assert_problem("RAM_STALE", "forecast", {"project": first["project"]})
            self.assert_problem("RAM_STALE", "ram_discard", dict(project=first["project"]))
            self.assert_problem(
                "RAM_ACTIVE", "ram_plan", dict(retain=True, recover_job=first["checkpoint"]["job"])
            )
            self.reopen()
            restored = self.recover(third)
            self.assertFalse(restored["saved"])
            self.assertEqual(restored["scan"], first["scan"])
            self.assertEqual(restored["proposals"], 3)
            self.assertEqual(restored["packages"], third["packages"])
            self.assertEqual(restored["plan"]["label"], "Use gzip")
            self.assertEqual(restored["plan"]["fingerprint"], third["plan"]["fingerprint"])
            self.assertNotEqual(restored["plan"]["id"], third["plan"]["id"])
            self.assertIn(
                "archive_projection_bytes",
                self.app.call("forecast", {"project": restored["project"]})["compression"],
            )
            self.assertEqual(self.app.call("scans"), [])
            self.assertEqual(self.app.call("plans"), [])
            self.reopen()
            earlier = self.recover(second)
            fork = self.run_job("ram_plan", project=earlier["project"], policy=dict(group_depth=23))
            self.reopen()
            other = self.recover(fork, ram_budget=8 * 1024**2)
            self.assertEqual(other["proposals"], 3)
            self.assertEqual(other["plan"]["policy"]["group_depth"], 23)
            self.assertEqual(other["limit_per_database"], 8 * 1024**2)
            output = self.base / "fork.ap2"
            anchor = self.run_job("export", project=other["project"], output=str(output))
            self.assertEqual(anchor["checkpoint"]["changes"], 0)
            self.reopen()
            self.save.unlink()
            result = self.recover(anchor)
            self.assertEqual(result["plan"]["fingerprint"], fork["plan"]["fingerprint"])
            self.assertEqual(result["proposals"], 3)

    @unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "needs SQLite deserialize")
    def test_missing_changed_partial_and_cancelled_work_leave_an_empty_session(self):
        first = self.run_job("export", **self.request)
        second = self.run_job("ram_plan", project=first["project"], policy=dict(group_depth=8))
        self.reopen()
        params = dict(retain=True, recover_job=second["checkpoint"]["job"])
        data = self.save.read_bytes()
        self.save.unlink()
        self.assert_problem("MISSING_PATH", "ram_plan", params)
        self.save.write_bytes(data[:-1])
        self.assert_problem("RAM_SAVE_CHANGED", "ram_plan", params)
        self.save.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        self.assert_problem("RAM_SAVE_CHANGED", "ram_plan", params)
        self.save.write_bytes(data)
        self.assert_problem("RAM_LIMIT", "ram_plan", dict(params, ram_budget=1024))
        with mock.patch.object(
            ram_recovery.resources, "headroom", return_value=0
        ), mock.patch.object(ram_recovery, "bytearray", side_effect=AssertionError, create=True):
            self.assert_problem("RAM_LIMIT", "ram_plan", dict(params, ram_budget=1 << 30))
        with mock.patch.object(ram_recovery, "bytearray", side_effect=MemoryError(), create=True):
            self.assert_problem("RAM_LIMIT", "ram_plan", params)
        p = Progress()
        original = planning.create_plan

        def late_stop(*args, **kwargs):
            plan = original(*args, **kwargs)
            p.cancelled.set()
            return plan

        with mock.patch.object(planning, "create_plan", side_effect=late_stop), self.assertRaises(
            Problem
        ) as stopped:
            self.app.call("ram_plan", params, p)
        self.assertEqual(stopped.exception.code, "CANCELLED")
        self.assertFalse(self.app.call("ram_current")["retained"])
        with self.journal.connection() as store:
            store.db.execute(
                "UPDATE jobs SET state='INTERRUPTED' WHERE id=?", (first["checkpoint"]["job"],)
            )
            store.commit()
        self.assert_problem("RAM_HISTORY", "ram_plan", params)
        self.assertFalse(self.app.call("ram_current")["retained"])

    @unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "needs SQLite deserialize")
    def test_history_cannot_run_commands_or_silently_accept_different_decisions(self):
        first = self.run_job("export", **self.request)
        second = self.run_job("ram_plan", project=first["project"], policy=dict(group_depth=12))
        self.reopen()
        params = dict(retain=True, recover_job=second["checkpoint"]["job"])

        def change(value):
            with self.journal.connection() as store:
                store.db.execute(
                    "UPDATE jobs SET result=?,arguments=? WHERE id=?",
                    (
                        json.dumps(value),
                        '{"root":"do-not-read","approval":"fake"}',
                        params["recover_job"],
                    ),
                )
                store.commit()

        change(second)
        self.assertEqual(self.recover(second)["proposals"], 2)
        self.reopen()
        change(
            dict(
                second, checkpoint=dict(second["checkpoint"], previous=second["checkpoint"]["job"])
            )
        )
        self.assert_problem("RAM_HISTORY", "ram_plan", params)
        change(dict(second, plan=dict(second["plan"], policy={})))
        self.assert_problem("RAM_HISTORY", "ram_plan", params)
        change(
            dict(
                second,
                plan=dict(second["plan"], fingerprint="bad"),
                checkpoint=dict(second["checkpoint"], fingerprint="bad"),
            )
        )
        self.assert_problem("RAM_REPLAY", "ram_plan", params)
        self.assertFalse(self.app.call("ram_current")["retained"])
