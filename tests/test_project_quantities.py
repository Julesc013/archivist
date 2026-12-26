"""Independent integer and storage checks at the AP2/10 to AP2/11 boundary."""

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from archivist import quantities, schema, workspace_budget
from archivist.store import Store
from archivist.util import MAX_AGGREGATE, Problem
from test_core import Fixture


class ExactAmounts(unittest.TestCase):
    def test_sql_affinity_preserves_integers_and_every_low_bit_at_zettabyte_scale(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE sample(amount INTEGER NOT NULL)")
            for number in (0, 2**53 + 1, 2**63 - 1, 2**63, 8 * 10**21 + 1, MAX_AGGREGATE):
                db.execute("INSERT INTO sample VALUES (?)", (quantities.encode(number),))
                kind, raw = db.execute(
                    "SELECT typeof(amount), amount FROM sample ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                self.assertEqual(kind, "integer" if number < 2**63 else "blob")
                self.assertEqual(quantities.decode(raw), number)
        for value in (True, -1, 1.5, str(2**63), MAX_AGGREGATE + 1):
            with self.subTest(value=value), self.assertRaises(Problem):
                quantities.encode(value)
        for value in (None, True, 1.0, "1", -1, b"1", bytes(16), bytes([255]) * 16):
            with self.subTest(value=value), self.assertRaises(Problem):
                quantities.decode(value)


class ProjectUpgrade(Fixture):
    def test_prior_version_is_backed_up_and_unchanged_on_failure(self):
        with Store(self.workspace) as store:
            store.db.execute("PRAGMA user_version=10")
            store.commit()
        with patch.object(schema, "_finish_upgrade", side_effect=OSError("late error")):
            with self.assertRaisesRegex(OSError, "late error"):
                Store(self.workspace, migrate=True)
        old = self.workspace / "migrations" / "workspace-v10.sqlite"
        for path in (old, self.workspace / "workspace.sqlite"):
            with closing(sqlite3.connect(path)) as database:
                self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], 10)
        with Store(self.workspace, migrate=True) as store:
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 12)
        with closing(sqlite3.connect(old)) as database:
            self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], 10)

    @patch("archivist.claim_ledger.host", None)
    def test_schema_ten_charges_one_image_and_bookkeeping_alongside_other_writers(self):
        with Store(self.workspace) as store:
            store.db.execute("PRAGMA user_version=10")
            store.commit()
            length = schema.database_bytes(store.db)
        needed = length + workspace_budget.bookkeeping(length)
        folder = self.workspace / "migrations"
        with patch.object(
            workspace_budget, "available", return_value=needed
        ), workspace_budget.pending_write(self.workspace) as other:
            other(1)
            with self.assertRaises(Problem) as failure:
                Store(self.workspace, migrate=True)
            self.assertEqual(failure.exception.code, "MIGRATION_SPACE")
            self.assertEqual(list(folder.iterdir()), [])
            other(0)
            with Store(self.workspace, migrate=True) as upgraded:
                self.assertEqual(upgraded.db.execute("PRAGMA user_version").fetchone()[0], 12)
        self.assertTrue((folder / "workspace-v10.sqlite").is_file())
        self.assertFalse(workspace_budget.disk_claims._totals)

    def test_failed_upgrade_discards_only_its_own_unverified_copy(self):
        with Store(self.workspace) as store:
            store.db.execute("PRAGMA user_version=10")
            store.commit()
        folder = self.workspace / "migrations"
        folder.mkdir(exist_ok=True)
        retained = folder / ".workspace-v10-previous.partial"
        retained.write_bytes(b"retain")
        with patch.object(schema, "_check_backup", side_effect=OSError("readback failed")):
            with self.assertRaisesRegex(OSError, "readback failed"):
                Store(self.workspace, migrate=True)
        self.assertEqual(list(folder.iterdir()), [retained])
        self.assertEqual(retained.read_bytes(), b"retain")
        with Store(self.workspace, migrate=True) as store:
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 12)

    def test_older_layout_refuses_wide_values_and_new_layout_refuses_rounding(self):
        self.file("file")
        self.scan()
        with Store(self.workspace) as store:
            for value, version in ((1.25, 11), (bytes(16), 11), (quantities.encode(2**64), 10)):
                store.db.execute("UPDATE nodes SET total_cost=? WHERE parent IS NULL", (value,))
                with self.subTest(value=value), self.assertRaises(Problem) as refused:
                    quantities.check(store.db, version)
                self.assertEqual(refused.exception.code, "QUANTITY")
                store.db.rollback()


class LargeMedia(Fixture):
    def test_register_edit_export_and_import_large_capacity_without_granting_authority(self):
        from approval_helpers import approved_call, reviewed_app

        cap = 8 * 10**21 + 1
        amounts = dict(capacity=cap, max_file=cap - 2, reserve=10**20 + 3)
        args = dict(path=str(self.base / "disk"), label="future", **amounts)
        review = self.app.call("preflight_destination", args)
        self.assert_problem(
            "APPROVAL", "destination", dict(args, capacity=cap - 1, approval=review["approval"])
        )
        dest = approved_call(self.app, "destination", args)
        pool = self.app.call(
            "staging_pool_save",
            dict(label="pool", members=[dict(destination_id=dest["id"], reserve=cap - 4)]),
        )
        self.assertEqual(pool["members"][0]["reserve"], cap - 4)
        path = str(self.base / "large.ap2")
        approved_call(self.app, "export", dict(output=path))
        copied = self.base / "copied"
        approved_call(self.app, "import", dict(input=path, output=str(copied)))
        for app, enabled in ((self.app, 1), (reviewed_app(copied), 0)):
            for op in ("destinations", "volumes"):
                row = app.call(op)[0]
                self.assertEqual(row["enabled"], enabled)
                self.assertEqual({k: row[k] for k in amounts}, amounts)
            self.assertEqual(app.call("staging_pools")[0]["members"][0]["reserve"], cap - 4)
        with Store(self.workspace) as store:
            row = store.need("destinations", dest["id"])
            self.assertEqual({k: row[k] for k in amounts}, amounts)
        # Reducing the configured limits puts compact integers back in the row.
        approved_call(self.app, "destination", dict(args, capacity=1000, reserve=0, max_file=900))
        self.assertEqual(self.app.call("destinations")[0]["capacity"], 1000)

    def test_bad_or_absent_reserve_cannot_create_a_marker(self):
        target = self.base / "absent"
        for value in (True, None, -1, 1.5, MAX_AGGREGATE + 1):
            with self.subTest(value=value):
                self.assert_problem(
                    "CAPACITY",
                    "preflight_destination",
                    dict(path=str(target), label="bad", reserve=value),
                )
                self.assertFalse(target.exists())

    def test_cli_and_desktop_decode_exact_bytes_only_for_typed_fields(self):
        from archivist import cli, web

        cap = 8 * 10**21 + 1
        args = cli.parser().parse_args(
            [
                "dest",
                "001",
                "--label",
                "005",
                "--capacity",
                "8.000000000000000000001ZB",
                "--max-file",
                str(cap - 1),
                "--reserve",
                "100EB",
            ]
        )
        raw = dict(
            path="001", label="005", capacity=str(cap), max_file=str(cap - 1), reserve=str(10**20)
        )
        for op in ("preflight_destination", "destination"):
            result = web.desktop_arguments(op, raw)
            self.assertEqual(result, {key: getattr(args, key) for key in raw})
            with self.assertRaises(Problem):
                web.desktop_arguments(op, dict(raw, capacity=cap))
        self.assertEqual(raw["capacity"], str(cap))
        member = dict(destination_id="001", reserve=str(cap))
        self.assertEqual(
            web.desktop_arguments("staging_pool_save", {"members": [member]})["members"],
            [dict(destination_id="001", reserve=cap)],
        )
