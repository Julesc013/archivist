"""Workspace encoding controls against the previous physical row format."""

import hashlib
import sqlite3
from contextlib import closing
from unittest.mock import patch

from approval_helpers import reviewed_app
from archivist import evidence, node_schema, schema
from archivist.store import Store
from archivist.util import Problem
from legacy_inventory import legacy_nodes
from test_core import Fixture


class CompactNodesTests(Fixture):
    def test_local_id_boundaries_and_reopen(self):
        self.file("same.dat", b"content")
        digest = hashlib.sha256(b"content").digest()
        for key in (1, 127, 128, 32767, 32768, 2**32 + 1):
            with self.subTest(key=key):
                with Store(self.workspace) as store:
                    previous = store.db.execute("SELECT max(id) FROM observation_keys").fetchone()[
                        0
                    ]
                    if previous and previous != key - 1:
                        # Move the last observation to the preceding key, preserving its binding.
                        store.db.execute("PRAGMA defer_foreign_keys=ON")
                        store.db.execute(
                            "UPDATE observation_keys SET id=? WHERE id=?", (key - 1, previous)
                        )
                        store.db.execute(
                            "UPDATE nodes SET snapshot_key=? WHERE snapshot_key=?",
                            (key - 1, previous),
                        )
                        store.commit()
                snap = self.scan(hash_files=True)
                with Store(self.workspace) as store:
                    raw = store.db.execute(
                        "SELECT n.snapshot_key,n.sha256 FROM nodes n JOIN observation_keys k ON "
                        "n.snapshot_key=k.id WHERE n.kind='file' AND k.snapshot_id=?",
                        (snap["snapshot_id"],),
                    ).fetchone()
                    self.assertEqual(tuple(raw), (key, digest))
                    self.assertEqual(
                        list(store.ordered_nodes(snap["snapshot_id"]))[-1]["sha256"], digest.hex()
                    )
                    evidence.check_database(store.db)

    def test_schema_five_reopen_preserves_all_fields_and_plan(self):
        self.file("folder/ü", b"text")
        self.file("empty", b"")
        for hashed in (False, True):
            for fingerprints in (False, True):
                for extensions in (False, True):
                    scan = self.scan(
                        hash_files=hashed,
                        cache_fingerprints=fingerprints,
                        cache_extensions=extensions,
                    )
        plan = self.plan(scan["snapshot_id"])
        db_path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(db_path)) as db:
            legacy_nodes(db, 5)
            old = db.execute("SELECT * FROM nodes ORDER BY id").fetchall()
            self.assertEqual(len(old[0]), 22)
            before = schema.logical_digest(db)
        self.source.rename(self.base / "offline")
        # Interrupt after conversion but before publishing a new schema.
        convert = node_schema.compact

        def interrupt(db):
            convert(db)
            raise RuntimeError("interrupted")

        with patch.object(node_schema, "compact", side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                reviewed_app(self.workspace)
        with closing(sqlite3.connect(db_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
            self.assertEqual(schema.logical_digest(db), before)
        reviewed_app(self.workspace)
        with Store(self.workspace) as store:
            self.assertEqual(store.db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(
                [
                    tuple(row)
                    for row in store.db.execute("SELECT * FROM observed_nodes ORDER BY id")
                ],
                old,
            )
            self.assertEqual(store.need("plans", plan["id"])["fingerprint"], plan["fingerprint"])
            evidence.check_database(store.db)
        with closing(sqlite3.connect(self.workspace / "migrations/workspace-v5.sqlite")) as backup:
            self.assertEqual(schema.logical_digest(backup), before)
        (self.base / "offline").rename(self.source)
        self.assertEqual(self.build(plan)["state"], "COMPLETE")

    def test_reject_malformed_prior_hash_without_downgrade(self):
        self.file("one")
        self.scan(hash_files=True)
        path = self.workspace / "workspace.sqlite"
        with closing(sqlite3.connect(path)) as db:
            legacy_nodes(db, 5)
            db.execute("UPDATE nodes SET sha256=? WHERE kind='file'", ("F" * 64,))
            db.commit()
            before = schema.logical_digest(db)
        with self.assertRaises(Problem) as err:
            reviewed_app(self.workspace)
        self.assertEqual(err.exception.code, "MIGRATION_HASH")
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(schema.logical_digest(db), before)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)

    def test_invalid_hash_types_and_lengths_refused(self):
        self.file("x")
        self.scan()
        with Store(self.workspace) as store:
            for value in ("f" * 64, bytes(31), bytes(33), b"", 42):
                with self.assertRaises(sqlite3.IntegrityError):
                    store.db.execute("UPDATE nodes SET sha256=? WHERE kind='file'", (value,))
        for value in (b"a" * 32, 123, "a" * 63, "Z" * 64, "AA" * 32, " "):
            with self.assertRaises(Problem):
                node_schema.encode_hash(value)

    def test_storage_identity_does_not_round_or_rewrite_observed_values(self):
        self.file("name")
        scan = self.scan()
        with Store(self.workspace) as store:
            db = store.db
            node = store.one("SELECT id FROM nodes WHERE kind='file'")["id"]
            for raw in (0, 123, 2**63 - 1, -(2**63), 2**63, 2**128 - 1, "009", "42a", None):
                value = node_schema.identity(raw)
                db.execute("UPDATE nodes SET device=?, inode=? WHERE id=?", (value, value, node))
                physical = db.execute(
                    "SELECT device,inode FROM nodes WHERE id=?", (node,)
                ).fetchone()
                expected = (
                    raw if raw is None or type(raw) is int and -(2**63) <= raw < 2**63 else str(raw)
                )
                self.assertEqual(tuple(physical), (expected, expected))
                public = next(
                    r for r in store.ordered_nodes(scan["snapshot_id"]) if r["id"] == node
                )
                self.assertEqual(public["device"], None if raw is None else str(raw))
                self.assertEqual(public["inode"], public["device"])
            db.rollback()
        self.assertEqual(self.build(self.plan(scan["snapshot_id"]))["state"], "COMPLETE")

    def test_shared_child_key_and_partial_directory_index(self):
        self.file("folder/text")
        for i in range(300):
            self.file(f"{i:04}.bin")
        for _ in range(2):
            sid = self.scan()["snapshot_id"]
            with Store(self.workspace) as store:
                root = store.one(
                    "SELECT id FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL", (sid,)
                )["id"]
                for query, index in (
                    (
                        "SELECT * FROM observed_nodes WHERE parent=? AND kind='directory' AND eligible=1 ORDER BY name",
                        "node_children",
                    ),
                    (
                        "SELECT id FROM nodes WHERE parent=? AND kind='file' AND eligible=1 AND name>'01' ORDER BY name LIMIT 20",
                        "node_name",
                    ),
                ):
                    detail = " ".join(
                        row[3] for row in store.db.execute("EXPLAIN QUERY PLAN " + query, (root,))
                    )
                    self.assertIn(index, detail)
                    self.assertNotIn("TEMP B-TREE", detail)
                detail = " ".join(
                    r[3]
                    for r in store.db.execute(
                        "EXPLAIN QUERY PLAN SELECT id FROM observed_nodes WHERE snapshot_id=? AND kind='directory' AND eligible=1 ORDER BY id",
                        (sid,),
                    )
                )
                self.assertIn("node_folders", detail)
                self.assertNotIn("TEMP B-TREE", detail)
                self.assertEqual(
                    store.one("SELECT count(*) AS n FROM nodes WHERE parent=?", (root,))["n"], 301
                )
                self.assertEqual(
                    store.one(
                        "SELECT count(*) AS n FROM observed_nodes WHERE snapshot_id=?", (sid,)
                    )["n"],
                    303,
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    store.db.execute(
                        "INSERT INTO nodes(snapshot_key,parent,name,kind,eligible) SELECT snapshot_key, parent, name, kind, 1 FROM nodes WHERE parent=? LIMIT 1",
                        (root,),
                    )
