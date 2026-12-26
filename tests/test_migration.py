"""Read-only migration of evidence produced by the actual old application."""

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
from unittest import mock
from test_core import Fixture, ROOT
from approval_helpers import external_change
from receipt_helpers import interrupt_write
from archivist import evidence
from archivist.inventory import InventoryBuilder
from archivist.progress import Progress
from archivist.jobs import Journal
from archivist.store import Store
from archivist.util import Problem, hash_file, streamed_digest


class LegacyMigrationTests(Fixture):
    def test_streamed_membership_digest_preserves_original_order_and_newline(self):
        value = [{"size": 1, "path": "Z/🍂\\folder"}, {"path": "a/é", "size": 2}]
        raw = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        self.assertEqual(
            streamed_digest(value, sort_keys=False, newline=True), hashlib.sha256(raw).hexdigest()
        )

    def test_template_iteration_can_stop_without_decoding_the_rest(self):
        progress = Progress()
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE packages(ord INTEGER PRIMARY KEY, template TEXT)")
        db.executemany("INSERT INTO packages VALUES (?, ?)", [(2, "invalid"), (1, '{"id":1}')])
        rows = evidence._legacy_templates(db, progress)
        self.assertEqual(next(rows), {"id": 1})
        progress.cancelled.set()
        with self.assertRaises(Problem) as stopped:
            next(rows)
        self.assertEqual(stopped.exception.code, "CANCELLED")

    def test_actual_v13_fixture_preserves_files_and_reuses_identity(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        before = {
            p.relative_to(old).as_posix(): hash_file(p) for p in old.rglob("*") if p.is_file()
        }
        result = self.app.call("migrate", {"input": str(old)})
        self.assertEqual(len(result["inventories"]), 1)
        self.assertEqual(len(result["plans"]), 1)
        sid = result["inventories"][0]["snapshot_id"]
        pid = result["plans"][0]["plan_id"]
        with Store(self.workspace) as db:
            scan = db.need("snapshots", sid)
            self.assertTrue(
                json.loads(db.need("sources", scan["source_id"])["identity"])["unbound"]
            )
            files = [
                (db.path(r["id"]), r["size"])
                for r in db.rows(
                    "SELECT id,size FROM observed_nodes WHERE snapshot_id=? AND kind='file'", (sid,)
                )
            ]
            assigned = db.db.execute(
                "SELECT count(*) FROM owned_members m JOIN nodes n ON n.id=m.node_id WHERE m.plan_id=? AND n.kind='file'",
                (pid,),
            ).fetchone()[0]
        self.assertEqual(files, [("Photos/note.txt", 15)])
        self.assertEqual(assigned, 1)
        self.assertEqual(self.app.call("packages", {"plan_id": pid})["plan"]["counts"]["files"], 1)
        again = self.app.call("migrate", {"input": str(old)})
        self.assertTrue(again["inventories"][0]["reused"])
        self.assertTrue(again["plans"][0]["reused"])
        self.assertEqual(
            before,
            {p.relative_to(old).as_posix(): hash_file(p) for p in old.rglob("*") if p.is_file()},
        )
        self.plan(sid)

    def test_import_does_not_probe_or_bind_the_old_source_path(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        descriptor = next(old.glob("*/inventory.json"))
        recorded = Path(json.loads(descriptor.read_bytes())["root"])
        is_dir = Path.is_dir

        def check(path):
            if path == recorded:
                self.fail("Migration looked up a recorded source path")
            return is_dir(path)

        with mock.patch.object(Path, "is_dir", check):
            self.app.call("migrate", {"input": str(old)})
        with Store(self.workspace) as store:
            row = store.one("SELECT identity FROM sources")
            self.assertEqual(json.loads(row["identity"]), {"unbound": True, "legacy": True})

    def test_cancel_after_reference_insert_cannot_leave_a_completed_inventory(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        args = {"input": str(old)}
        interrupt_write(self, "migrate", args, "INSERT INTO legacy_refs", "CANCELLED")
        with Store(self.workspace) as store:
            self.assertEqual(store.rows("SELECT * FROM legacy_refs"), [])
            self.assertEqual(store.rows("SELECT id FROM snapshots WHERE state!='FAILED'"), [])
            self.assertEqual(store.rows("SELECT id FROM plans"), [])
        result = self.app.call("migrate", args)
        self.assertFalse(result["inventories"][0]["reused"])
        self.assertFalse(result["plans"][0]["reused"])

    def test_plan_reference_failure_preserves_only_the_completed_inventory(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        args = {"input": str(old)}
        operation = Store.operation

        def fail_plan(store, kind, arguments):
            ident = operation(store, kind, arguments)
            store.db.execute(
                "CREATE TEMP TRIGGER fail_ref BEFORE INSERT ON legacy_refs "
                "WHEN NEW.kind='plan' BEGIN SELECT RAISE(ABORT, 'lost plan receipt'); END"
            )
            return ident

        with mock.patch.object(Store, "operation", fail_plan), self.assertRaisesRegex(
            sqlite3.IntegrityError, "lost plan receipt"
        ):
            self.app.call("migrate", args)
        with Store(self.workspace) as store:
            self.assertEqual(store.rows("SELECT kind FROM legacy_refs"), [{"kind": "inventory"}])
            self.assertEqual(store.rows("SELECT id FROM plans"), [])
        result = self.app.call("migrate", args)
        self.assertTrue(result["inventories"][0]["reused"])
        self.assertFalse(result["plans"][0]["reused"])
        self.assertEqual(len(self.app.call("plans")), 1)

    def test_a_retry_rechecks_both_seals_and_the_previously_imported_content(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        args = {"input": str(old)}
        before = self.app.call("migrate", args)
        for name in ("inventory.json", "inventory.sqlite", "plan.json", "plan.sqlite"):
            with self.subTest(name=name):
                file = next(old.rglob(name))
                seals = file.parent / "SHA256SUMS.json"
                original, original_seals = file.read_bytes(), seals.read_bytes()
                try:
                    file.write_bytes(original + b" ")
                    self.assert_problem("LEGACY_HASH", "migrate", args)
                    # A new valid seal still cannot adopt different evidence as the old item.
                    seals.write_text(
                        json.dumps({**json.loads(original_seals), name: hash_file(file)})
                    )
                    self.assert_problem("LEGACY_COLLISION", "migrate", args)
                finally:
                    file.write_bytes(original)
                    seals.write_bytes(original_seals)
        after = self.app.call("migrate", args)
        for collection, key in (("inventories", "snapshot_id"), ("plans", "plan_id")):
            self.assertEqual(after[collection][0][key], before[collection][0][key])
            self.assertTrue(after[collection][0]["reused"])

    def test_descriptor_change_after_conversion_cannot_publish_that_inventory(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        descriptor = next(old.glob("*/inventory.json"))
        finish = InventoryBuilder.finish

        def changed(builder, **kwargs):
            result = finish(builder, **kwargs)
            external_change(lambda: descriptor.write_bytes(descriptor.read_bytes() + b" "))
            return result

        with mock.patch.object(InventoryBuilder, "finish", changed):
            self.assert_problem("LEGACY_CHANGED", "migrate", {"input": str(old)})
        with Store(self.workspace) as store:
            self.assertEqual(store.rows("SELECT * FROM legacy_refs"), [])
            self.assertEqual(store.rows("SELECT id FROM snapshots WHERE state!='FAILED'"), [])

    def test_a_queued_migration_refuses_even_a_byte_identical_replacement(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        journal = Journal(self.workspace)
        args = {"input": str(old)}
        job = journal.enqueue(self.app, "migrate", args)
        db = next(old.rglob("plan.sqlite"))
        shutil.copy2(db.rename(self.base / "first.sqlite"), db)
        self.assert_problem("LEGACY_CHANGED", "migrate", journal.show(job["id"])["arguments"])
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.app.call("plans"), [])
        self.assertNotIn("expected_legacy", args)
        self.app.call("migrate", journal.enqueue(self.app, "migrate", args)["arguments"])

    def test_legacy_tampering_is_rejected_before_migration(self):
        old = self.base / "old-results"
        shutil.copytree(ROOT / "tests/fixtures/legacy-v13", old)
        descriptor = next(old.glob("*/inventory.json"))
        descriptor.write_text(descriptor.read_text() + " ")
        self.assert_problem("LEGACY_HASH", "migrate", {"input": str(old)})

    def test_explicit_source_id_cannot_silently_bind_another_root(self):
        self.scan()
        source_id = self.app.call("scans")[0]["source_id"]
        other = self.base / "other"
        other.mkdir()
        self.assert_approved_problem(
            "SOURCE_BINDING",
            "scan",
            {"root": str(other), "source_id": source_id, "backend": "filesystem"},
        )

    def test_indexed_hash_request_is_not_silently_ignored(self):
        self.assert_approved_problem(
            "INDEX_HASH_MODE",
            "scan",
            {"root": str(self.source), "backend": "everything", "hash_files": True},
        )
