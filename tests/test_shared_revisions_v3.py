"""Revisions retain physical membership and independently verifiable logical scope."""

import sqlite3
from contextlib import closing

from approval_helpers import reviewed_app
from archivist import schema
from archivist.store import Store
from test_core import Fixture


class SharedRevisionTests(Fixture):
    def test_schema_four_upgrade_preserves_original_members_and_backup(self):
        self.file("group/one")
        plan = self.plan()
        database = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(database)) as db:
            db.execute("DROP TABLE shared_packages")
            db.execute("PRAGMA user_version=4")
            db.commit()
            fingerprint = schema.logical_digest(db)
            original = db.execute("SELECT * FROM members ORDER BY node_id").fetchall()
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 5)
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
                    or (table == "members" and column not in ("plan_id", "package_id"))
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
                    store.one("SELECT count(*) n FROM members WHERE plan_id=?", (revised["id"],))[
                        "n"
                    ],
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
        from approval_helpers import approved_call, reviewed_restore
        from archivist import handoff
        from archivist.progress import Progress

        base, ids = self.groups()
        first = self.app.call("members", {"plan_id": base["id"], "package_id": ids[0]})["rows"][0]
        child = self.app.call(
            "revise", {"plan_id": base["id"], "move": {"node_ids": [first["id"]], "target": ids[1]}}
        )
        changed = self.app.call(
            "revise", {"plan_id": child["id"], "codec_changes": {ids[1]: {"codec": "gzip"}}}
        )
        with Store(self.workspace) as store:
            self.assertEqual(
                store.one("SELECT COUNT(*) n FROM members WHERE plan_id=?", (child["id"],))["n"], 10
            )
            self.assertEqual(
                store.one("SELECT COUNT(*) n FROM members WHERE plan_id=?", (changed["id"],))["n"],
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
        child = self.app.call(
            "revise", {"plan_id": base["id"], "codec_changes": {ids[0]: {"codec": "gzip"}}}
        )
        with Store(self.workspace) as store:
            store.db.execute(
                "DELETE FROM members WHERE plan_id=? AND package_id=?", (base["id"], ids[1])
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
                    "SELECT max(node_id) node FROM members WHERE plan_id=? AND package_id=?",
                    (base["id"], old),
                )["node"]
                for old in ids[:2]
            ]
            for node, new in zip(nodes, ids[1::-1]):
                store.db.execute(
                    "UPDATE members SET package_id=? WHERE plan_id=? AND node_id=?",
                    (new, base["id"], node),
                )
            store.commit()
            with self.assertRaises(Problem) as failure:
                planning.revise_plan(store, base["id"], Progress(), merge=ids[:2])
            self.assertEqual(failure.exception.code, "PLAN_CHANGED")
            self.assertEqual(store.one("SELECT count(*) n FROM plans")["n"], 1)
            self.assertEqual(store.one("SELECT count(*) n FROM shared_packages")["n"], 0)
