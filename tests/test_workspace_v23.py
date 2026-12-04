"""Real schema-one upgrades and execution-authority revocation on transfer."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, reviewed_app
from archivist import compat, schema
from archivist.application import Application
from archivist.store import Store
from archivist.util import APP_ID, Problem, canonical, hash_file


class WorkspaceMigrationTests(Fixture):
    def schema_two_workspace(self):
        root = self.base / "schema-two"
        root.mkdir()
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            db.executescript((Path(__file__).parent / "fixtures/workspace-v2.sql").read_text())
            db.execute("PRAGMA application_id=" + str(APP_ID))
            db.execute("PRAGMA user_version=2")
            db.execute("INSERT INTO meta VALUES ('collection_id','collection-development')")
            db.execute(
                "INSERT INTO plans VALUES ('plan-old','Old','now','{}','fingerprint',NULL,'READY','{}','{}')"
            )
            db.execute(
                "INSERT INTO builds VALUES ('build-old','plan-old','old-path','COMPLETE','now','now',?)",
                (canonical({"packages": 2, "catalogue_sha256": "a" * 64}).decode(),),
            )
            db.execute(
                "INSERT INTO replicas VALUES ('replica-old','build-old',NULL,'replica-path','COPY_READBACK','now','{}')"
            )
            db.execute(
                "INSERT INTO operations VALUES ('op-old','replica_verify','FAILED','now','now',?,NULL,'{}')",
                (canonical({"replica_id": "replica-old"}).decode(),),
            )
            db.commit()
            expected = schema.logical_digest(db)
        return root, expected

    def test_development_schema_two_upgrade_keeps_generation_and_exact_replica_event(self):
        root, expected = self.schema_two_workspace()
        app = reviewed_app(root)
        with Store(
            root, workspace_approval=Application.review_workspace(root)["approval"]
        ) as store:
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            self.assertEqual(
                store.one("SELECT catalogue_sha256 FROM build_generations")["catalogue_sha256"],
                "a" * 64,
            )
            self.assertEqual(
                store.one("SELECT operation_id FROM replica_verification_events")["operation_id"],
                "op-old",
            )
        with closing(sqlite3.connect(root / "migrations/workspace-v2.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), expected)
        self.assertEqual(
            app.call("replica_history", {"replica_id": "replica-old"})["rows"][0]["state"], "FAILED"
        )

    def test_development_schema_two_interruption_rolls_back_and_reuses_backup(self):
        root, expected = self.schema_two_workspace()

        def interrupt(script):
            yield "CREATE TABLE interrupted_history(value TEXT)"
            raise RuntimeError("history migration interrupted")

        with mock.patch.object(schema, "statements", interrupt):
            with self.assertRaisesRegex(RuntimeError, "history migration"):
                reviewed_app(root)
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), expected)
        before = hash_file(root / "migrations/workspace-v2.sqlite")
        reviewed_app(root)
        self.assertEqual(before, hash_file(root / "migrations/workspace-v2.sqlite"))

    def old_workspace(self):
        path = self.base / "legacy"
        path.mkdir()
        db = sqlite3.connect(path / "workspace.sqlite")
        db.executescript((Path(__file__).parent / "fixtures/workspace-v1.sql").read_text())
        db.execute("PRAGMA application_id=" + str(APP_ID))
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO meta VALUES ('collection_id','collection-legacy')")
        db.execute("INSERT INTO meta VALUES ('created','2025-01-01T00:00:00Z')")
        db.execute("INSERT INTO settings VALUES ('appearance','\"dark\"')")
        db.execute(
            "INSERT INTO destinations VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "dest-old",
                "Old disk",
                str(self.base / "disk"),
                "disk",
                canonical({"marker_sha256": "a" * 64}).decode(),
                1000000,
                None,
                0,
                1,
            ),
        )
        db.commit()
        identity = schema.logical_digest(db)
        db.close()
        return path, identity

    def test_upgrade_keeps_old_evidence_and_verified_standalone_backup(self):
        root, expected = self.old_workspace()
        app = reviewed_app(root)
        self.assertEqual(app.call("preferences")["appearance"], "dark")
        with Store(
            root, workspace_approval=Application.review_workspace(root)["approval"]
        ) as store:
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            self.assertEqual(
                store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
                "collection-legacy",
            )
            self.assertEqual(store.one("SELECT id FROM volumes")["id"], "dest-old")
            self.assertEqual(
                store.one("SELECT volume_id FROM volume_attachments")["volume_id"], "dest-old"
            )
        backup = root / "migrations/workspace-v1.sqlite"
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(schema.logical_digest(db), expected)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        receipt = json.loads((root / "migrations/workspace-v1.json").read_text())
        self.assertEqual(receipt["sha256"], hash_file(backup))
        before = backup.read_bytes()
        reviewed_app(root)
        self.assertEqual(before, backup.read_bytes())

    def test_direct_store_requires_coordinated_migration(self):
        root, _ = self.old_workspace()
        with self.assertRaises(Problem) as caught:
            Store(root, workspace_approval=Application.review_workspace(root)["approval"])
        self.assertEqual(caught.exception.code, "WORKSPACE_MIGRATION")
        self.assertFalse((root / "migrations").exists())

    def test_mid_ddl_failure_rolls_back_then_retry_uses_same_backup(self):
        root, expected = self.old_workspace()

        def fail(script):
            yield "CREATE TABLE incomplete_upgrade(value TEXT)"
            raise RuntimeError("injected migration interruption")

        with mock.patch.object(schema, "statements", fail):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                reviewed_app(root)
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), expected)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        before = hash_file(root / "migrations/workspace-v1.sqlite")
        reviewed_app(root)
        self.assertEqual(hash_file(root / "migrations/workspace-v1.sqlite"), before)

    def test_changed_backup_is_never_replaced_on_retry(self):
        root, _ = self.old_workspace()
        with mock.patch.object(schema, "statements", side_effect=RuntimeError("stop")):
            with self.assertRaises(RuntimeError):
                reviewed_app(root)
        backup = root / "migrations/workspace-v1.sqlite"
        backup.write_bytes(b"corrupt backup deliberately retained")
        with self.assertRaises((Problem, sqlite3.DatabaseError)):
            reviewed_app(root)
        self.assertEqual(backup.read_bytes(), b"corrupt backup deliberately retained")
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)

    def test_export_import_preserves_evidence_but_revokes_jobs_and_attachments(self):
        root, _ = self.old_workspace()
        app = reviewed_app(root)
        with Store(
            root, workspace_approval=Application.review_workspace(root)["approval"]
        ) as store:
            store.db.execute(
                "INSERT INTO jobs(id,action,arguments,settings_origins,intent_digest,state,created,updated) "
                "VALUES ('job-transfer','build','{}','{}','digest','QUEUED','now','now')"
            )
            store.commit()
        bundle = self.base / "evidence.ap20"
        approved_call(app, "export", {"output": str(bundle)})
        target = self.base / "imported"
        approved_call(app, "import", {"input": str(bundle), "output": str(target)})
        with Store(
            target, workspace_approval=Application.review_workspace(target)["approval"]
        ) as store:
            self.assertEqual(store.one("SELECT state FROM jobs")["state"], "INTERRUPTED")
            self.assertEqual(store.one("SELECT enabled FROM destinations")["enabled"], 0)
            self.assertIsNotNone(store.one("SELECT detached FROM volume_attachments")["detached"])


class JournalCompatibilityTests(Fixture):
    def test_upstream_backport_boundaries_do_not_cover_unfixed_minor_versions(self):
        for version in ((3, 31, 0), (3, 44, 5), (3, 45, 9), (3, 50, 6), (3, 51, 2)):
            self.assertFalse(compat.wal_concurrency_safe(version), version)
        for version in ((3, 44, 6), (3, 50, 7), (3, 51, 3), (3, 53, 1)):
            self.assertTrue(compat.wal_concurrency_safe(version), version)

    def test_old_runtime_uses_checked_full_rollback_journal(self):
        with mock.patch.object(compat.sqlite3, "sqlite_version_info", (3, 40, 1)):
            with Store(
                self.base / "compatibility",
                workspace_approval=Application.review_workspace(self.base / "compatibility")[
                    "approval"
                ],
            ) as store:
                self.assertEqual(store.db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                self.assertEqual(store.db.execute("PRAGMA synchronous").fetchone()[0], 2)
