"""A cache can change space and CPU, never recovery or membership semantics."""

import hashlib
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import inventory, planning
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical


class IndexTests(Fixture):
    def test_reusing_a_row_does_not_skip_the_first_parent_check(self):
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            store.observed_path(dict(id=10, parent=10, name="cycle", kind="directory"))
        self.assertEqual(caught.exception.code, "PARENT_CYCLE")

    def test_browse_and_members_reuse_the_observed_rows_for_paths(self):
        names = {f"folder/part-{i}.txt" for i in range(100)}
        for name in names:
            self.file(name)
        sid = self.scan()["snapshot_id"]
        directory = self.app.call("browse", {"snapshot_id": sid})["rows"][0]["id"]
        pid = self.plan(sid)["id"]
        package = self.app.call("packages", {"plan_id": pid, "kind": "data"})["packages"][0]
        self.source.rename(self.base / "offline")
        for action, args in (
            ("browse", dict(snapshot_id=sid, node_id=directory)),
            ("members", dict(plan_id=pid, package_id=package["id"])),
        ):
            with self.subTest(action=action):
                counts = []
                for limit in (1, len(names)):
                    with Store(self.workspace) as store:
                        queries = []
                        store.db.set_trace_callback(queries.append)
                        rows = self.app._read(store, action, dict(args, limit=limit), Progress())[
                            "rows"
                        ]
                        self.assertEqual(len(rows), limit)
                        counts.append(len(queries))
                self.assertEqual({row["path"] for row in rows}, names)
                self.assertEqual({row["extension"] for row in rows}, {"txt"})
                self.assertEqual(
                    counts[0], counts[1], "Siblings should reuse their shared ancestors"
                )

    def test_cached_and_derived_fingerprints_share_one_offline_contract(self):
        self.file("leaf.txt", b"one")
        self.file("nested/zero", b"")
        (self.source / "empty").mkdir()
        with Store(self.workspace) as store:
            snapshots = [
                inventory.scan_filesystem(
                    store, self.source, "fixture", Progress(), cache_fingerprints=flag
                )
                for flag in (False, True)
            ]
            self.assertEqual(snapshots[0]["fingerprint"], snapshots[1]["fingerprint"])
            for flag, result in zip((False, True), snapshots):
                for row in store.ordered_nodes(result["snapshot_id"]):
                    if row["kind"] == "directory":
                        self.assertEqual(len(row["digest"]), 32)
                    else:
                        self.assertEqual(row["digest"] is not None, flag)
                        expected = hashlib.sha256(
                            canonical(
                                {
                                    k: row[k]
                                    for k in (
                                        "name",
                                        "kind",
                                        "size",
                                        "mtime_ns",
                                        "ctime_ns",
                                        "mode",
                                        "attributes",
                                        "eligible",
                                        "sha256",
                                        "inferred",
                                    )
                                }
                            )
                        ).digest()
                        self.assertEqual(inventory.node_digest(row), expected)
        self.source.rename(self.base / "offline")
        plan = self.plan(snapshots[0]["snapshot_id"])
        with Store(self.workspace) as store:
            with mock.patch.object(
                inventory, "regular_source", side_effect=AssertionError("source read")
            ):
                before = planning.finalize(
                    store, plan["id"], planning.Policy(minimum=0), Progress(), persist=False
                )
                for row in store.ordered_nodes(snapshots[0]["snapshot_id"]):
                    if row["kind"] == "file":
                        store.db.execute(
                            "UPDATE nodes SET digest=? WHERE id=?",
                            (inventory.node_digest(row), row["id"]),
                        )
                after = planning.finalize(
                    store, plan["id"], planning.Policy(minimum=0), Progress(), persist=False
                )
            self.assertEqual(before, after)
            store.db.rollback()

    def test_missing_directory_digest_or_bad_cache_is_never_a_leaf(self):
        for row in ({"kind": "directory", "digest": None}, {"kind": "file", "digest": b"short"}):
            with self.assertRaises(Problem) as error:
                inventory.node_digest(row)
            self.assertEqual(error.exception.code, "NODE_DIGEST")

    def test_excluded_ancestor_resets_early_totals_including_empty_files(self):
        with Store(self.workspace) as store:
            b = inventory.InventoryBuilder(
                store,
                str(self.source),
                "test",
                "fixture",
                {"cache_fingerprints": False},
                Progress(),
            )
            b.add("parent/file.txt", "file", 100)
            b.add("parent/empty", "file", 0)
            b.add("parent", "directory", eligible=False)
            b.finish()
            for row in store.ordered_nodes(b.id):
                self.assertFalse(
                    any(
                        row[key]
                        for key in ("total_bytes", "total_cost", "total_files", "text_bytes")
                    )
                )

    def test_all_eight_combinations_only_hash_opens_source_and_all_restore(self):
        from contextlib import nullcontext
        from itertools import product
        from pathlib import Path
        from approval_helpers import reviewed_restore

        self.file("alpha.TXT", b"abc")
        self.file("nested/zero")
        self.file(".hidden.bin", b"")
        (self.source / "empty").mkdir()
        reports = {}
        for ordinal, (hashed, fingerprints, extensions) in enumerate(
            product((False, True), repeat=3)
        ):
            choices = dict(
                hash_files=hashed, cache_fingerprints=fingerprints, cache_extensions=extensions
            )
            with self.subTest(**choices):
                with (
                    nullcontext()
                    if hashed
                    else mock.patch.object(
                        inventory, "regular_source", side_effect=AssertionError("source read")
                    )
                ):
                    scan = self.scan(**choices)
                sid = scan["snapshot_id"]
                report = self.app.call("types", {"snapshot_id": sid})
                listing = self.app.call("browse", {"snapshot_id": sid})
                self.assertEqual(
                    next(row for row in listing["rows"] if row["name"] == "alpha.TXT")["extension"],
                    "txt",
                )
                for key, value in choices.items():
                    self.assertIs(listing["scan"]["provenance"][key], value)
                self.assertEqual(report["total"], 2)
                self.assertEqual(
                    reports.setdefault(hashed, (scan["fingerprint"], report)),
                    (scan["fingerprint"], report),
                )
                with Store(self.workspace) as store:
                    rows = store.rows(
                        "SELECT * FROM observed_nodes WHERE snapshot_id=? AND kind='file'", (sid,)
                    )
                    self.assertEqual(len(rows), 3)
                    self.assertEqual(
                        sum(row["digest"] is not None for row in rows), 3 * fingerprints
                    )
                    self.assertEqual(sum(row["sha256"] is not None for row in rows), 3 * hashed)
                    self.assertEqual(sum(bool(row["extension"]) for row in rows), int(extensions))
                plan = self.plan(sid)
                build = self.build(plan, output=str(self.base / ("set-%s" % ordinal)))
                output = self.base / ("out-%s" % ordinal)
                medium = self.base / ("medium-%s" % ordinal)
                medium.mkdir()
                destination = approved_call(
                    self.app,
                    "destination",
                    {"kind": "disk", "label": "Replica", "path": str(medium)},
                )
                with mock.patch.object(
                    inventory,
                    "regular_source",
                    side_effect=AssertionError("source read during copy"),
                ):
                    copy = approved_call(
                        self.app,
                        "copy",
                        {"bundle": build["path"], "destination": destination["id"]},
                    )
                self.assertEqual(copy["state"], "COPY_READBACK")
                self.assertEqual(copy["verification"]["state"], "CONTENTS_VERIFIED")
                reviewed_restore(Path(copy["path"]), output=output)
                (namespace,) = output.iterdir()
                self.assertEqual((namespace / "alpha.TXT").read_bytes(), b"abc")
                self.assertEqual((namespace / "nested/zero").read_bytes(), b"hello")
                self.assertEqual((namespace / ".hidden.bin").read_bytes(), b"")
                self.assertTrue((namespace / "empty").is_dir())
        self.assertNotEqual(reports[True][0], reports[False][0])

    def test_explicit_false_wins_and_cache_changes_invalidate_review(self):
        from archivist.cli import parser

        args = {"root": str(self.source)}
        reviewed = self.app.call("preflight_scan", args)
        for key, default in (("cache_extensions", True), ("cache_fingerprints", False)):
            self.assertIs(reviewed["arguments"][key], default)
            self.assert_problem("SETTINGS_VALUE", "preflight_scan", {**args, key: 1})
            self.assert_problem(
                "APPROVAL", "scan", {**args, key: not default, "approval": reviewed["approval"]}
            )
        approved_call(
            self.app,
            "settings_update",
            {
                "changes": {
                    "defaults.scan.cache_extensions": False,
                    "defaults.scan.cache_fingerprints": True,
                },
                "expected_revision": 0,
            },
        )
        cli_args = vars(
            parser().parse_args(
                ["scan", str(self.source), "--no-cache-fingerprints", "--hash-files"]
            )
        )
        cli_args.pop("command")
        options = self.app.call("preflight_scan", cli_args)["arguments"]
        self.assertFalse(options["cache_fingerprints"])
        self.assertFalse(options["cache_extensions"])
        forced = self.app.call("preflight_scan", dict(cli_args, cache_extensions=True))
        self.assertTrue(forced["arguments"]["cache_extensions"])
        self.assertTrue(options["hash_files"])
        self.assertEqual(self.app.describe_operation("scan", cli_args)["arguments"], options)

    def test_cached_leaf_is_inserted_at_final_width_and_rehashed_after_exclusion(self):
        with Store(self.workspace) as store:
            b = inventory.InventoryBuilder(
                store, str(self.source), "test", "fixture", {"cache_fingerprints": True}, Progress()
            )
            first = b.add("later-excluded/file", "file", 3)
            keep = b.add("keep", "file", 2)
            b.add("later-excluded", "directory", eligible=False)
            before = {row["id"]: row["digest"] for row in store.ordered_nodes(b.id)}
            self.assertEqual(len(before[first]), 32)
            self.assertEqual(len(before[keep]), 32)
            b.finish()
            after = {row["id"]: row for row in store.ordered_nodes(b.id)}
            self.assertEqual(before[keep], after[keep]["digest"])
            self.assertNotEqual(before[first], after[first]["digest"])
            self.assertEqual(after[first]["digest"], inventory.metadata_hash(after[first]).digest())

    def test_type_totals_stay_exact_when_a_single_suffix_or_many_flushes_exceed_int64(self):
        from contextlib import closing
        import sqlite3
        from types import SimpleNamespace
        from archivist import analytics

        # Exercise the report projection with legal file sizes, without writing payload.
        half = 1 << 62
        total = 8 * 10**21 + 1
        count, remainder = divmod(total, half)
        cases = {
            "a": [half, half],
            "b": [half, half + 1],
            "c": [2 * half - 1],
            "d": [half] * count + [remainder],
            "e": [half + 1, half],
        }
        with closing(sqlite3.connect(":memory:")) as db, Store(self.workspace) as owner:
            db.execute(
                "CREATE TABLE observed_nodes(extension, size, class, eligible, kind, snapshot_id)"
            )
            db.executemany(
                "INSERT INTO observed_nodes VALUES(?,?,'other',1,'file','scan')",
                ((suffix, size) for suffix, sizes in cases.items() for size in sizes),
            )
            store = SimpleNamespace(
                db=db,
                need=lambda *_: {"provenance": "{}"},
                temporary_database=owner.temporary_database,
            )
            expected = [(k, sum(cases[k])) for k in ("d", "b", "e", "a", "c")]
            for budget in (0, 1024, 1 << 20):
                with self.subTest(budget=budget), mock.patch.object(
                    analytics, "_type_budget", return_value=budget
                ):
                    result = analytics.file_types(store, "scan", Progress(), 5, 0)
                    self.assertEqual(result["total"], 5)
                    self.assertEqual(
                        [(x["extension"], x["bytes"]) for x in result["rows"]], expected
                    )
                    self.assertTrue(all(type(x["bytes"]) is int for x in result["rows"]))

    def test_type_report_uses_available_memory_and_releases_groups_during_pressure(self):
        from contextlib import closing
        import sqlite3
        from types import SimpleNamespace
        from archivist import analytics, recovery, resources

        with closing(sqlite3.connect(":memory:")) as db, Store(self.workspace) as owner:
            db.execute(
                "CREATE TABLE observed_nodes(extension, size, class, eligible, kind, snapshot_id)"
            )
            db.executemany(
                "INSERT INTO observed_nodes VALUES(?,1,'other',1,'file','scan')",
                ((str(i),) for i in range(5000)),
            )
            store = SimpleNamespace(
                db=db,
                need=lambda *_: {"provenance": "{}"},
                temporary_database=owner.temporary_database,
            )
            with mock.patch.object(
                resources, "window", return_value=resources.Window(1 << 34)
            ), mock.patch.object(
                recovery, "temporary_database", side_effect=AssertionError("No scratch needed")
            ):
                expected = analytics.file_types(store, "scan", Progress(), 5, 4095)
                self.assertEqual(expected["total"], 5000)
            progress = Progress()
            check = progress.check
            with mock.patch.object(
                analytics, "_type_budget", return_value=8 << 20
            ) as allowance, mock.patch.object(
                recovery, "temporary_database", wraps=recovery.temporary_database
            ) as scratch:

                def shrink():
                    check()
                    if allowance.called:
                        allowance.return_value = 32 << 10

                progress.check = shrink
                self.assertEqual(analytics.file_types(store, "scan", progress, 5, 4095), expected)
                scratch.assert_called_once()
            self.assertFalse(list(self.workspace.glob("archivist-types-*")))

    def test_private_type_report_never_opens_disk_scratch_on_pressure(self):
        from archivist import analytics, recovery

        self.file("file.txt", b"content")
        with Store.in_memory(8 << 20) as store:
            scan = inventory.scan_filesystem(store, self.source, "private", Progress())
            with mock.patch.object(analytics, "_type_budget", return_value=0), mock.patch.object(
                recovery,
                "temporary_database",
                side_effect=AssertionError("Unexpected disk scratch"),
            ):
                result = analytics.file_types(store, scan["snapshot_id"], Progress(), 5, 0)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["rows"][0]["bytes"], 7)

    def test_diverse_type_pages_cross_spills_and_preserve_equal_size_order(self):
        from archivist import analytics, recovery
        import sqlite3

        for i, suffix in enumerate(
            ["TXT", "txt", "gz", "new", "gz", "", "csv", "日本語", "tar", "jpg", "zip"]
        ):
            self.file(f"item-{i}." + suffix if suffix else "bare", b"hi")
        for cache in (True, False):
            scan = self.scan(cache_extensions=cache)
            args = {"snapshot_id": scan["snapshot_id"]}
            # Independent reference groups the raw names instead of trusting the new code.
            with Store(self.workspace) as store:
                reference = store.rows(
                    "SELECT CASE WHEN instr(name,'.')=0 THEN '' ELSE lower(substr(name,instr(name,'.')+1)) END AS extension,class,count(*) files,sum(size) bytes,sum(eligible=0) excluded FROM observed_nodes WHERE snapshot_id=? AND kind='file' GROUP BY 1,2 ORDER BY bytes DESC,extension",
                    (scan["snapshot_id"],),
                )
            self.assertEqual(self.app.call("types", args)["rows"], reference)
            with mock.patch.object(analytics, "_type_budget", return_value=1024):
                for offset in (0, 1, 4, 8, 20):
                    page = self.app.call("types", dict(args, limit=3, offset=offset))
                    self.assertEqual(page["total"], len(reference))
                    self.assertEqual(page["rows"], reference[offset : offset + 3])
                with mock.patch.object(
                    recovery, "temporary_database", side_effect=sqlite3.OperationalError("no space")
                ):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "no space"):
                        self.app.call("types", args)
            self.assertEqual(list(self.workspace.glob("archivist-types-*")), [])
        self.assertEqual(self.app.call("scans")[0]["state"], "COMPLETE")
