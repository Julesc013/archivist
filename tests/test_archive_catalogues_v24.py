"""Fresh-workspace archive adoption verifies bytes and keeps external IDs external."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from test_core import Fixture, ROOT
from approval_helpers import reviewed_app
from archivist import archive_catalogues, catalogue_format, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, hash_file


class ArchiveCatalogueTests(Fixture):
    def external_set(self):
        self.file("folder/file", b"independent archive contents")
        self.file("empty/.keep", b"")
        built = self.build()
        root = Path(built["path"])
        original = {
            str(path.relative_to(root)): hash_file(path)
            for path in root.rglob("*")
            if path.is_file()
        }
        self.workspace.rename(self.base / "unavailable-original-workspace")
        return root, original, reviewed_app(self.base / "fresh-workspace")

    def test_paged_catalogue_stays_browsable_without_media(self):
        with patch.object(catalogue_format, "_fits_inline", return_value=False):
            root, before, app = self.external_set()
        adopted = app.call("catalogue_adopt", {"bundle": str(root)})
        root.rename(self.base / "removed")
        args = {"catalogue_id": adopted["catalogue_id"]}
        shown = app.call("catalogue", args)
        self.assertEqual(shown["catalogue_sha256"], before["ARCHIVE.json"])
        self.assertTrue(shown["detail"]["catalogue_header_only"])
        self.assertNotIn("packages", shown["detail"]["catalogue"])
        page = app.call("catalogue_packages", dict(args, limit=1))
        self.assertEqual(page["total"], adopted["packages"])
        self.assertEqual(len(page["rows"]), 1)
        self.assertFalse(page["source_accessed"])

    def test_fresh_workspace_adoption_is_read_only_and_does_not_fabricate_local_plans(self):
        root, before, app = self.external_set()
        result = app.call("catalogue_adopt", {"bundle": str(root), "label": "Independent set"})
        self.assertEqual(result["state"], "CATALOGUE_VERIFIED")
        self.assertFalse(result["source_modified"])
        self.assertFalse(result["local_source_plan_created"])
        self.assertEqual(
            before,
            {
                str(path.relative_to(root)): hash_file(path)
                for path in root.rglob("*")
                if path.is_file()
            },
        )
        with Store(app.workspace) as store:
            for name in ("sources", "snapshots", "plans", "packages", "builds"):
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0], 0)
            self.assertEqual(
                store.db.execute("SELECT COUNT(*) FROM archive_catalogues").fetchone()[0], 1
            )
            self.assertIsNone(store.db.execute("PRAGMA foreign_key_check").fetchone())
        root.rename(self.base / "offline-archive")
        page = app.call("catalogue_packages", {"catalogue_id": result["catalogue_id"], "limit": 1})
        self.assertFalse(page["source_accessed"])
        self.assertEqual(len(page["rows"]), 1)
        self.assertGreater(page["total"], 1)
        self.assertTrue(page["rows"][0]["objects"])
        shown = app.call("catalogue", {"catalogue_id": result["catalogue_id"]})
        self.assertEqual(shown["detail"]["label"], "Independent set")
        self.assertEqual(shown["catalogue_sha256"], before["ARCHIVE.json"])

    def test_adoption_is_idempotent_but_every_refresh_reads_the_payload(self):
        root, _, app = self.external_set()
        first = app.call("catalogue_adopt", {"bundle": str(root)})
        second = app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertEqual(first["catalogue_id"], second["catalogue_id"])
        self.assertTrue(second["reused"])
        index = json.loads((root / "ARCHIVE.json").read_text())
        receipt = recovery.read_json(root / index["packages"][0]["receipt"])
        artifact = root / receipt["artifact"]
        with artifact.open("r+b") as stream:
            stream.seek(32)
            stream.write(b"corrupted")
        with self.assertRaises(recovery.RecoveryError):
            app.call("catalogue_adopt", {"bundle": str(root)})
        shown = app.call("catalogue", {"catalogue_id": first["catalogue_id"]})
        self.assertEqual(shown["state"], "HISTORICAL")
        self.assertEqual(shown["detail"]["verification"]["state"], "CONTENTS_VERIFIED")
        self.assertEqual(app.call("catalogues")["total"], 1)

    def test_indexed_adoption_matches_full_verification_and_decodes_only_one_page(self):
        root, _, app = self.external_set()
        with recovery.scratch_scope(self.standalone_scratch()):
            expected = catalogue_format.verification_record(recovery.run(root))
        adopted = app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertEqual(adopted["verification"], expected)
        args = {"catalogue_id": adopted["catalogue_id"]}
        details = app.call("catalogue", args)["detail"]
        self.assertNotIn("packages", details)
        self.assertNotIn("packages", details["catalogue"])
        self.assertEqual(details["package_count"], adopted["packages"])
        expected_rows = app.call("catalogue_packages", args)["rows"]
        root.rename(self.base / "detached")
        with patch.object(
            archive_catalogues, "_decode", wraps=archive_catalogues._decode
        ) as decode:
            page = app.call("catalogue_packages", dict(args, offset=1, limit=1))
            self.assertEqual(page["rows"], expected_rows[1:2])
            self.assertEqual(decode.call_count, 1)
            self.assertFalse(
                app.call("catalogue_packages", dict(args, offset=len(expected_rows)))["rows"]
            )
            self.assertEqual(decode.call_count, 1)

    def test_failed_refresh_rolls_back_partial_package_replacement(self):
        root, _, app = self.external_set()
        adopted = app.call("catalogue_adopt", {"bundle": str(root), "label": "original"})
        args = {"catalogue_id": adopted["catalogue_id"]}
        header = app.call("catalogue", args)
        rows = app.call("catalogue_packages", args)

        def fail_after_first(opened, packages, progress, append):
            append(dict(rows["rows"][0], codec="changed"))
            raise Problem("TEST_STOP", "Stop mid-index")

        with patch.object(archive_catalogues, "_measure", fail_after_first), self.assertRaises(
            Problem
        ):
            app.call("catalogue_adopt", {"bundle": str(root), "label": "replacement"})
        self.assertEqual(app.call("catalogue", args), dict(header, state="HISTORICAL"))
        self.assertEqual(app.call("catalogue_packages", args), dict(rows, state="HISTORICAL"))

    def test_schema_eleven_catalogue_pages_remain_available_until_refresh(self):
        root, _, app = self.external_set()
        adopted = app.call("catalogue_adopt", {"bundle": str(root)})
        args = {"catalogue_id": adopted["catalogue_id"]}
        header = app.call("catalogue", args)["detail"]
        original = app.call("catalogue_packages", args)
        header["packages"] = original["rows"]
        del header["package_count"]
        with sqlite3.connect(app.workspace / "workspace.sqlite") as db:
            db.execute("DROP TABLE archive_catalogue_packages")
            db.execute("UPDATE archive_catalogues SET detail=?", (json.dumps(header),))
            db.execute("PRAGMA user_version=11")
        db.close()
        detached = root.rename(self.base / "detached")
        app = reviewed_app(app.workspace)
        self.assertEqual(app.call("catalogue_packages", args), original)
        detached.rename(root)
        again = app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertTrue(again["reused"])
        self.assertNotIn("packages", app.call("catalogue", args)["detail"])
        self.assertEqual(app.call("catalogue_packages", args), original)

    def test_failed_first_readback_cannot_create_verified_catalogue(self):
        root, _, app = self.external_set()
        index = recovery.read_json(root / "ARCHIVE.json")
        receipt = recovery.read_json(root / index["packages"][0]["receipt"])
        path = root / receipt["artifact"]
        data = path.read_bytes()
        path.write_bytes(b"broken" + data[6:])
        with self.assertRaises(recovery.RecoveryError):
            app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertEqual(app.call("catalogues")["total"], 0)

    def test_cancellation_preserves_source_and_does_not_create_catalogue(self):
        root, before, app = self.external_set()
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as cancelled:
            app.call("catalogue_adopt", {"bundle": str(root)}, progress)
        self.assertEqual(cancelled.exception.code, "CANCELLED")
        self.assertEqual(app.call("catalogues")["total"], 0)
        self.assertEqual(hash_file(root / "ARCHIVE.json"), before["ARCHIVE.json"])

    def test_source_recipe_includes_metadata_and_all_declared_objects(self):
        self.file("data", b"ordinary payload")
        built = self.build()
        root = Path(built["path"])
        index = recovery.read_json(root / "ARCHIVE.json")
        payload = next(iter(index["directory_metadata_dependencies"]))
        with Store(self.workspace) as store:
            descriptor, _, records = archive_catalogues.source_recipe(
                store, str(root), [payload], Progress()
            )
        expected = {payload, *index["directory_metadata_dependencies"][payload]}
        self.assertEqual(set(descriptor["packages"]), expected)
        self.assertEqual(descriptor["object_count"], sum(len(row["objects"]) for row in records))
        self.assertTrue(
            all(any(obj["role"] == "receipt" for obj in row["objects"]) for row in records)
        )
        self.assertGreater(descriptor["package_object_bytes"], 0)
        self.assertEqual(descriptor["metadata_completeness"], "complete")

    def test_cli_adoption_and_offline_listing_share_the_backend(self):
        root, _, app = self.external_set()
        argv = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--yes",
            "--workspace",
            str(app.workspace),
            "--json",
            "--quiet",
            "catalogue",
        ]
        adopted = subprocess.run(
            argv + ["adopt", str(root)], capture_output=True, text=True, timeout=20
        )
        self.assertEqual(adopted.returncode, 0, adopted.stderr)
        ident = json.loads(adopted.stdout)["catalogue_id"]
        root.rename(self.base / "offline-archive")
        shown = subprocess.run(
            argv + ["packages", ident, "--limit", "1"], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertFalse(json.loads(shown.stdout)["source_accessed"])
        self.assertEqual(len(json.loads(shown.stdout)["rows"]), 1)
