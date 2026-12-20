"""Schema-four fleet evidence migrates transactionally and never transfers authority."""

import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, reviewed_app
from archivist import schema
from archivist.application import Application
from archivist.store import Store
from archivist.util import APP_ID, Problem, canonical, hash_file


class WorkspaceFourTests(Fixture):
    def old_workspace(self):
        root = self.base / "schema-three"
        root.mkdir()
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            db.executescript((Path(__file__).parent / "fixtures/workspace-v3.sql").read_text())
            db.execute("PRAGMA application_id=" + str(APP_ID))
            db.execute("PRAGMA user_version=3")
            db.execute("INSERT INTO meta VALUES ('collection_id','collection-preserved-three')")
            db.execute(
                "INSERT INTO operations VALUES ('operation-historical','replica_verify','COMPLETE','then','then','{}','{}',NULL)"
            )
            db.commit()
            identity = schema.logical_digest(db)
        return root, identity

    def test_schema_three_upgrade_preserves_verified_backup_and_original_evidence(self):
        root, identity = self.old_workspace()
        reviewed_app(root)
        with Store(
            root, workspace_approval=Application.review_workspace(root)["approval"]
        ) as store:
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            self.assertEqual(
                store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
                "collection-preserved-three",
            )
            self.assertEqual(store.one("SELECT id FROM operations")["id"], "operation-historical")
            for name in (
                "archive_catalogues",
                "archive_batches",
                "archive_batch_items",
                "archive_lineage",
                "replica_lifecycle",
                "frozen_selections",
                "frozen_selection_members",
            ):
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0], 0)
            self.assertIsNone(store.db.execute("PRAGMA foreign_key_check").fetchone())
        backup = root / "migrations/workspace-v3.sqlite"
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(schema.logical_digest(db), identity)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
        receipt = json.loads((root / "migrations/workspace-v3.json").read_text())
        self.assertEqual((receipt["from_schema"], receipt["to_schema"]), (3, schema.SCHEMA_VERSION))
        self.assertEqual(receipt["sha256"], hash_file(backup))
        before = backup.read_bytes()
        reviewed_app(root)
        self.assertEqual(backup.read_bytes(), before)

    def test_interrupted_upgrade_rolls_back_and_reuses_original_backup(self):
        root, identity = self.old_workspace()

        def fail(script):
            yield "CREATE TABLE interrupted_fleet(value TEXT)"
            raise RuntimeError("fleet migration interruption")

        with mock.patch.object(schema, "statements", fail):
            with self.assertRaisesRegex(RuntimeError, "fleet migration"):
                reviewed_app(root)
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), identity)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
        backup = root / "migrations/workspace-v3.sqlite"
        before = hash_file(backup)
        reviewed_app(root)
        self.assertEqual(hash_file(backup), before)

    def test_corrupt_schema_three_backup_is_retained_and_upgrade_refused(self):
        root, identity = self.old_workspace()
        with mock.patch.object(schema, "statements", side_effect=RuntimeError("stop")):
            with self.assertRaises(RuntimeError):
                reviewed_app(root)
        backup = root / "migrations/workspace-v3.sqlite"
        backup.write_bytes(b"foreign bytes deliberately retained")
        with self.assertRaises((Problem, sqlite3.DatabaseError)):
            reviewed_app(root)
        self.assertEqual(backup.read_bytes(), b"foreign bytes deliberately retained")
        with closing(sqlite3.connect(root / "workspace.sqlite")) as db:
            self.assertEqual(schema.logical_digest(db), identity)

    def test_schema_three_evidence_import_remains_readable_then_upgrades(self):
        root, _ = self.old_workspace()
        database = root / "workspace.sqlite"
        bundle = self.base / "old-evidence.ap20"
        descriptor = {
            "format": "AP20Workspace/3",
            "workspace_schema": 3,
            "database": "workspace.sqlite",
            "bytes": database.stat().st_size,
            "sha256": hash_file(database),
        }
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.writestr("FORMAT.json", canonical(descriptor))
            archive.write(database, "workspace.sqlite")
        imported = self.base / "old-import"
        approved_call(self.app, "import", {"input": str(bundle), "output": str(imported)})
        reviewed_app(imported)
        with Store(
            imported, workspace_approval=Application.review_workspace(imported)["approval"]
        ) as store:
            self.assertEqual(
                store.db.execute("PRAGMA user_version").fetchone()[0], schema.SCHEMA_VERSION
            )
            self.assertEqual(store.one("SELECT id FROM operations")["id"], "operation-historical")
        self.assertTrue((imported / "migrations/workspace-v3.sqlite").exists())

    def test_export_import_revokes_batch_and_lifecycle_authority_but_preserves_evidence(self):
        self.file("data", b"data")
        plan = self.plan()
        destination = approved_call(
            self.app, "destination", {"path": str(self.base / "disk"), "label": "Disk"}
        )
        with Store(
            self.workspace,
            workspace_approval=Application.review_workspace(self.workspace)["approval"],
        ) as store:
            store.db.execute(
                "INSERT INTO archive_catalogues VALUES ('cat',?,'external-build','external-plan',?,'external-root','{}','VERIFIED','then','then','{}')",
                ("a" * 64, "b" * 64),
            )
            store.db.execute(
                "INSERT INTO archive_batches VALUES ('batch','then','Batch',?,'{}','RUNNING','then',1,'{}')",
                ("c" * 64,),
            )
            store.db.execute(
                "INSERT INTO archive_batch_items VALUES ('batch',0,'external-build',?,?,'RUNNING',1,'then',NULL,NULL)",
                ("a" * 64, destination["id"]),
            )
            store.db.execute(
                "INSERT INTO replicas VALUES ('replica-fixture','external-build',?,'replica-path','COPY_READBACK','then','{}')",
                (destination["id"],),
            )
            store.db.execute(
                "INSERT INTO operations VALUES ('op-finalized','replica_finalize','COMPLETE','then','then','{}','{}',NULL)"
            )
            store.db.execute(
                "INSERT INTO replica_lifecycle VALUES ('replica-fixture','op-finalized',NULL,NULL,'then')"
            )
            store.db.execute(
                "INSERT INTO archive_lineage VALUES ('lineage','cat','replica-fixture','batch','op-finalized','REPLICATION','then','{}')"
            )
            package = store.one(
                "SELECT id FROM packages WHERE plan_id=? ORDER BY id", (plan["id"],)
            )["id"]
            store.db.execute(
                "INSERT INTO frozen_selections VALUES ('selection',?,?,?,1,'then','{}')",
                (plan["id"], plan["fingerprint"], "d" * 64),
            )
            store.db.execute(
                "INSERT INTO frozen_selection_members VALUES ('selection',?,?)",
                (plan["id"], package),
            )
            store.commit()
        bundle = self.base / "fleet.ap20"
        exported = approved_call(self.app, "export", {"output": str(bundle)})
        self.assertEqual(exported["format"], "AP20Workspace/" + str(schema.SCHEMA_VERSION))
        imported = self.base / "fleet-import"
        approved_call(self.app, "import", {"input": str(bundle), "output": str(imported)})
        with Store(
            imported, workspace_approval=Application.review_workspace(imported)["approval"]
        ) as store:
            batch = store.one("SELECT * FROM archive_batches")
            self.assertEqual((batch["state"], batch["local_authority"]), ("INTERRUPTED", 0))
            self.assertEqual(
                store.one("SELECT state FROM archive_batch_items")["state"], "INTERRUPTED"
            )
            self.assertEqual(
                store.one("SELECT state FROM archive_catalogues")["state"], "HISTORICAL"
            )
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM replica_lifecycle").fetchone()[0], 0
            )
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM archive_lineage").fetchone()[0], 1
            )
            self.assertEqual(
                store.one("SELECT state FROM operations WHERE id='op-finalized'")["state"],
                "COMPLETE",
            )
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM frozen_selection_members").fetchone()[0], 1
            )
            self.assertIsNone(store.db.execute("PRAGMA foreign_key_check").fetchone())
