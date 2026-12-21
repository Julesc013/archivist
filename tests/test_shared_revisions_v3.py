"""Revisions retain physical membership and independently verifiable logical scope."""

import sqlite3
from contextlib import closing

from approval_helpers import approved_call, reviewed_app
from archivist import schema
from archivist.store import Store
from test_core import Fixture
from legacy_inventory import legacy_nodes


class SharedRevisionTests(Fixture):
    def test_schema_four_upgrade_preserves_original_members_and_backup(self):
        self.file("group/one")
        plan = self.plan()
        database = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(database)) as db:
            legacy_nodes(db, 4)
            fingerprint = schema.logical_digest(db)
            original = db.execute("SELECT * FROM members ORDER BY node_id").fetchall()
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            self.assertEqual(store.need("plans", plan["id"])["fingerprint"], plan["fingerprint"])
            self.assertEqual(
                [tuple(r) for r in store.db.execute("SELECT * FROM plan_members ORDER BY node_id")],
                original,
            )
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM shared_packages").fetchone()[0], 0
            )
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v4.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), fingerprint)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)

    def test_fresh_store_uses_one_membership_primary_tree_and_one_package_index(self):
        plan, _ = self.groups()
        with Store(self.workspace) as store:
            ddl = store.one("SELECT sql FROM sqlite_master WHERE name='members' AND type='table'")
            self.assertIn("WITHOUT ROWID", ddl["sql"])
            self.assertEqual(
                [
                    r["name"]
                    for r in store.rows(
                        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='members'"
                    )
                ],
                ["package_members"],
            )
            self.assertEqual(store.one("PRAGMA integrity_check")["integrity_check"], "ok")
            self.assertEqual(store.rows("PRAGMA foreign_key_check"), [])
            with self.assertRaises(sqlite3.IntegrityError):
                store.db.execute(
                    "INSERT INTO members SELECT * FROM members WHERE plan_key=(SELECT id FROM plan_keys WHERE plan_id=?) LIMIT 1",
                    (plan["id"],),
                )

    def groups(self):
        for group in ("alpha", "beta", "gamma"):
            for i in range(5):
                self.file(f"{group}/{i}.txt", ("%s-%d" % (group, i)).encode())
        plan = self.plan()
        groups = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        payload = [p["id"] for p in groups if p["kind"] == "data"]
        return plan, payload

    def test_codec_and_revert_never_read_leaf_values_or_chain_references(self):
        from archivist import planning
        from archivist.progress import Progress

        base, ids = self.groups()
        self.source.rename(self.base / "offline")
        with Store(self.workspace) as store:
            # SQLite probes the child FK index (plan_id, package_id) for
            # every *new* parent key. Keep FK enforcement enabled. Deny all
            # node or member ID reads and check every explicit SQL statement.
            statements = []

            def reject_leaf_reads(action, table, column, *args):
                if action == sqlite3.SQLITE_READ and (
                    table == "nodes"
                    or (table == "members" and column not in ("plan_key", "package_key"))
                ):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            store.db.set_trace_callback(statements.append)
            store.db.set_authorizer(reject_leaf_reads)
            revisions = []
            current = base
            for level in (1, 2, 3):
                current = planning.revise_plan(
                    store,
                    current["id"],
                    Progress(),
                    codec_changes={ids[0]: {"codec": "gzip", "level": level}},
                )
                revisions.append(current)
            restored = planning.revert_plan(store, current["id"], base["id"], Progress())
            self.assertEqual(restored["fingerprint"], base["fingerprint"])
            self.assertNotRegex(
                "\n".join(statements).lower(), r"\b(?:from|join|into|update)\s+(?:plan_)?members\b"
            )
            self.assertEqual(store.db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        with Store(self.workspace) as store:
            for revised in revisions + [restored]:
                self.assertEqual(
                    store.one(
                        "SELECT count(*) n FROM owned_members WHERE plan_id=?", (revised["id"],)
                    )["n"],
                    0,
                )
                self.assertEqual(
                    store.one(
                        "SELECT count(*) n FROM plan_members WHERE plan_id=?", (revised["id"],)
                    )["n"],
                    19,
                )
                self.assertEqual(
                    store.one(
                        "SELECT COUNT(*) n FROM shared_packages WHERE plan_id=? AND owner_id=?",
                        (revised["id"], base["id"]),
                    )["n"],
                    4,
                )
        diff = self.app.call("plan_diff", {"plan_id": base["id"], "target_plan_id": current["id"]})
        self.assertEqual(diff["total"], 5)
        self.assertTrue(all(r["change"] == "ENCODING_CHANGED" for r in diff["rows"]))

    def test_move_shares_untouched_packages_and_survives_handoff_export_and_restore(self):
        from approval_helpers import reviewed_restore
        from archivist import handoff
        from archivist.progress import Progress

        base, ids = self.groups()
        first = self.app.call("members", {"plan_id": base["id"], "package_id": ids[0]})["rows"][0]
        child = approved_call(
            self.app,
            "revise",
            {"plan_id": base["id"], "move": {"node_ids": [first["id"]], "target": ids[1]}},
        )
        changed = approved_call(
            self.app,
            "revise",
            {"plan_id": child["id"], "codec_changes": {ids[1]: {"codec": "gzip"}}},
        )
        with Store(self.workspace) as store:
            self.assertEqual(
                store.one("SELECT COUNT(*) n FROM owned_members WHERE plan_id=?", (child["id"],))[
                    "n"
                ],
                10,
            )
            self.assertEqual(
                store.one("SELECT COUNT(*) n FROM owned_members WHERE plan_id=?", (changed["id"],))[
                    "n"
                ],
                0,
            )
            self.assertEqual(
                store.one(
                    "SELECT COUNT(DISTINCT node_id) n FROM plan_members WHERE plan_id=?",
                    (changed["id"],),
                )["n"],
                19,
            )
        self.assertEqual(
            self.app.call("plan_diff", {"plan_id": base["id"], "target_plan_id": child["id"]})[
                "total"
            ],
            1,
        )
        for pid, n in zip(ids, [4, 6, 5]):
            self.assertEqual(
                self.app.call("members", {"plan_id": changed["id"], "package_id": pid})["total"], n
            )
        exported = self.base / "plan.jsonl"
        approved_call(
            self.app, "handoff_export", {"plan_id": changed["id"], "output": str(exported)}
        )
        self.assertEqual(handoff.inspect(exported, Progress())["counts"]["files"], 15)
        self.build(changed)
        self.source.rename(self.base / "offline")
        restored = self.base / "restored"
        reviewed_restore(self.base / "build", restored)
        self.assertEqual(
            sorted(p.read_bytes() for p in restored.rglob("*.txt")),
            sorted(p.read_bytes() for p in (self.base / "offline").rglob("*.txt")),
        )

    def test_build_rechecks_the_physical_owner(self):
        base, ids = self.groups()
        child = approved_call(
            self.app,
            "revise",
            {"plan_id": base["id"], "codec_changes": {ids[0]: {"codec": "gzip"}}},
        )
        with Store(self.workspace) as store:
            store.db.execute(
                "DELETE FROM members WHERE package_key=(SELECT id FROM owner_keys WHERE plan_id=? AND package_id=?)",
                (base["id"], ids[1]),
            )
            store.commit()
        from archivist.util import Problem

        with self.assertRaises(Problem) as caught:
            self.build(child)
        self.assertIn(caught.exception.code, ("COVERAGE", "PLAN_CHANGED"))
        self.assertFalse((self.base / "build").exists())

    def test_merge_revert_and_new_group_keep_their_own_scope(self):
        from archivist import planning
        from archivist.progress import Progress

        base, ids = self.groups()
        with Store(self.workspace) as store:
            merged = planning.revise_plan(store, base["id"], Progress(), merge=ids[:2])
            self.assertEqual(merged["counts"]["packages"], 3)
            node = store.one(
                "SELECT node_id FROM plan_members WHERE plan_id=? AND package_id=? LIMIT 1",
                (merged["id"], ids[0]),
            )["node_id"]
            split = planning.revise_plan(store, merged["id"], Progress(), move={"node_ids": [node]})
            self.assertEqual(split["counts"]["packages"], 4)
            undo = planning.revert_plan(store, split["id"], merged["id"], Progress())
            self.assertEqual(undo["fingerprint"], merged["fingerprint"])
            for plan in (base, merged, split, undo):
                result = planning.finalize(
                    store, plan["id"], planning.Policy(**plan["policy"]), Progress(), persist=False
                )
                self.assertEqual(result["fingerprint"], plan["fingerprint"])
                self.assertEqual(
                    store.one(
                        "SELECT COUNT(DISTINCT node_id) n FROM plan_members WHERE plan_id=?",
                        (plan["id"],),
                    )["n"],
                    19,
                )

    def test_equal_count_substitution_cannot_be_frozen_into_an_edit(self):
        from archivist import planning
        from archivist.progress import Progress
        from archivist.util import Problem

        base, ids = self.groups()
        with Store(self.workspace) as store:
            nodes = [
                store.one(
                    "SELECT max(node_id) node FROM owned_members WHERE plan_id=? AND package_id=?",
                    (base["id"], old),
                )["node"]
                for old in ids[:2]
            ]
            for node, new in zip(nodes, ids[1::-1]):
                store.db.execute(
                    "UPDATE members SET package_key=(SELECT id FROM owner_keys WHERE package_id=? AND plan_id=?) WHERE plan_key=(SELECT id FROM plan_keys WHERE plan_id=?) AND node_id=?",
                    (new, base["id"], base["id"], node),
                )
            store.commit()
            with self.assertRaises(Problem) as failure:
                planning.revise_plan(store, base["id"], Progress(), merge=ids[:2])
            self.assertEqual(failure.exception.code, "PLAN_CHANGED")
            self.assertEqual(store.one("SELECT count(*) n FROM plans")["n"], 1)
            self.assertEqual(store.one("SELECT count(*) n FROM shared_packages")["n"], 0)

    def test_comparison_ignores_unchanged_members_and_pages_across_moves(self):
        from archivist import catalogue, planning
        from archivist.progress import Progress

        base, ids = self.groups()
        with Store(self.workspace) as store:
            changed = planning.revise_plan(
                store, base["id"], Progress(), codec_changes={ids[0]: {"codec": "gzip"}}
            )
            moved = planning.revise_plan(store, changed["id"], Progress(), merge=ids[1:])
            diff = catalogue.diff_plans(
                store, base["id"], moved["id"], limit=3, offset=4, exact_total=True
            )
            self.assertEqual(diff["total"], 10)
            self.assertEqual(len(diff["rows"]), 3)
            whole = catalogue.diff_plans(store, base["id"], moved["id"])
            self.assertEqual(diff["rows"], whole["rows"][4:7])
            self.assertCountEqual(
                [r["change"] for r in whole["rows"]], ["MOVED"] * 5 + ["ENCODING_CHANGED"] * 5
            )

            # Duplicating untouched data must not add a per-file pass to an undo diff.
            def undo_steps(plan, child):
                restored = planning.revert_plan(store, child["id"], plan["id"], Progress())
                steps = []

                def count():
                    steps.append(1)
                    return 0

                store.db.set_progress_handler(count, 100)
                try:
                    self.assertEqual(
                        catalogue.diff_plans(store, plan["id"], restored["id"])["total"], 0
                    )
                finally:
                    store.db.set_progress_handler(None, 0)
                return len(steps)

            small_steps = undo_steps(base, moved)
        for i in range(200):
            self.file(f"alpha/extra-{i}")
        large = self.plan()
        with Store(self.workspace) as store:
            changed = planning.revise_plan(
                store, large["id"], Progress(), codec_changes={ids[0]: {"codec": "gzip"}}
            )
            self.assertLessEqual(undo_steps(large, changed), small_steps + 2)
            other = catalogue.diff_plans(store, base["id"], large["id"], exact_total=True)
            self.assertEqual(other["total"], 19 + 219)
            self.assertCountEqual(
                [r["change"] for r in other["rows"]], ["REMOVED"] * 19 + ["ADDED"] * 81
            )

    def test_diff_cursor_pages_match_independent_move_and_codec_truth(self):
        base, ids = self.groups()
        a, b = ids[:2]
        original = self.app.call("members", {"plan_id": base["id"], "package_id": a})["rows"]
        move = original[2]["id"]
        child = approved_call(
            self.app, "revise", {"plan_id": base["id"], "move": {"node_ids": [move], "target": b}}
        )
        final = approved_call(
            self.app, "revise", {"plan_id": child["id"], "codec_changes": {a: {"codec": "gzip"}}}
        )
        args = {"plan_id": base["id"], "target_plan_id": final["id"], "limit": 2}
        one = self.app.call("plan_diff", args)
        self.assertIsNone(one["total"])
        cursor = one["next_cursor"]
        self.assertTrue(cursor)
        two = self.app.call("plan_diff", dict(args, cursor=cursor, exact_total=True))
        self.assertEqual((two["offset"], two["total"]), (2, 5))
        last = self.app.call("plan_diff", dict(args, cursor=two["next_cursor"]))
        self.assertEqual((last["offset"], last["total"], last["next_cursor"]), (4, 5, None))
        actual = one["rows"] + two["rows"] + last["rows"]
        self.assertEqual([r["id"] for r in actual], [r["id"] for r in original])
        for row in actual:
            self.assertEqual(row["before_package"], a)
            self.assertEqual(row["after_package"], b if row["id"] == move else a)
            self.assertEqual(row["change"], "MOVED" if row["id"] == move else "ENCODING_CHANGED")
        for change in (
            dict(cursor=""),
            dict(cursor=cursor + "0"),
            dict(cursor=cursor, offset=1),
            dict(cursor=cursor, target_plan_id=child["id"]),
            dict(cursor=cursor, plan_id=final["id"], target_plan_id=base["id"]),
        ):
            self.assert_problem("PAGE_CURSOR", "plan_diff", dict(args, **change))
        self.assert_problem("PAGE", "plan_diff", dict(args, exact_total="false"))

    def test_changed_page_skips_unchanged_windows_and_unrelated_observation_gaps(self):
        from archivist import catalogue, planning
        from archivist.progress import Progress
        from archivist.util import Problem

        for i in range(2200):
            self.file(f"bulk/f{i:04}")
        self.file("other/f")
        before = self.plan(target=20_000_000, maximum=40_000_000)
        data = self.app.call("packages", {"plan_id": before["id"], "kind": "data"})["packages"]
        heavy = next(p for p in data if p["file_count"] == 2200)
        other = next(p for p in data if p["file_count"] == 1)
        row = self.app.call(
            "members",
            {"plan_id": before["id"], "package_id": heavy["id"], "limit": 500, "offset": 2000},
        )["rows"][-1]
        with Store(self.workspace) as store:
            child = planning.revise_plan(
                store,
                before["id"],
                Progress(),
                move={"node_ids": [row["id"]], "target": other["id"]},
            )
            commands = []
            store.db.set_trace_callback(commands.append)
            page = catalogue.diff_plans(store, before["id"], child["id"], limit=1)
            store.db.set_trace_callback(None)
            self.assertEqual(page["rows"], [])
            self.assertIsNone(page["total"])
            self.assertTrue(page["next_cursor"])
            page = catalogue.diff_plans(
                store, before["id"], child["id"], limit=1, cursor=page["next_cursor"]
            )
            self.assertEqual([r["id"] for r in page["rows"]], [row["id"]])
            self.assertEqual(page["total"], 1)
            self.assertFalse(
                any("OFFSET" in sql.upper() or "COUNT(" in sql.upper() for sql in commands)
            )
            stopped = Progress()
            stopped.cancelled.set()
            with self.assertRaises(Problem) as cancelled:
                catalogue.diff_plans(store, before["id"], child["id"], progress=stopped)
            self.assertEqual(cancelled.exception.code, "CANCELLED")
            # An unrelated snapshot can have a very different ID range.
            store.db.execute(
                "INSERT INTO nodes(id,snapshot_key,parent,name,kind,eligible) SELECT ?,snapshot_key,id,'gap','file',0 FROM nodes WHERE parent IS NULL LIMIT 1",
                (2**53 + 13,),
            )
            store.commit()
        after = self.plan(target=20_000_000, maximum=40_000_000)
        args = {"plan_id": before["id"], "target_plan_id": after["id"], "limit": 551}
        page = self.app.call("plan_diff", args)
        for _ in range(3):
            page = self.app.call("plan_diff", dict(args, cursor=page["next_cursor"]))
        self.assertEqual(len(page["rows"]), 551)
        more = self.app.call("plan_diff", dict(args, cursor=page["next_cursor"], limit=3))
        self.assertTrue(all(r["id"] > 2**53 and r["change"] == "ADDED" for r in more["rows"]))
        next_page = self.app.call("plan_diff", dict(args, cursor=more["next_cursor"]))
        for _ in range(3):
            next_page = self.app.call("plan_diff", dict(args, cursor=next_page["next_cursor"]))
        self.assertEqual(next_page["total"], 4408)
        self.assertEqual(len(next_page["rows"]), 548)
