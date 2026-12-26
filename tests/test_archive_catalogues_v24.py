"""Fresh-workspace archive adoption verifies bytes and keeps external IDs external."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from test_core import Fixture, ROOT
from approval_helpers import approved_call, external_change, reviewed_app
from archivist import archive_catalogues, catalogue_format, catalogue_members, recovery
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

    def test_selected_recipe_keeps_dependency_closure_and_reports_missing_paged_ids(self):
        with patch.object(catalogue_format, "_fits_inline", return_value=False):
            root, _, app = self.external_set()
        with Store(app.workspace) as store:
            progress = Progress()
            all_rows, _, records = archive_catalogues.source_recipe(store, root, None, progress)
            selected = all_rows["packages"][0]
            page, _, subset = archive_catalogues.source_recipe(store, root, [selected], progress)
            self.assertIn(selected, page["packages"])
            self.assertEqual(subset, [r for r in records if r["package_id"] in page["packages"]])
            with self.assertRaises(Problem) as error:
                archive_catalogues.source_recipe(store, root, ["P9999999"], progress)
            self.assertEqual(error.exception.code, "PACKAGE")

    def test_offline_name_prefix_uses_literal_keyset_pages_and_recorded_object_cost(self):
        for suffix in ("01", "02", "03", "04", "10"):
            self.file("Λ_%/item" + suffix, b"")
        self.file("Λ-a/item05", b"different")
        root = Path(self.build()["path"])
        app = reviewed_app(self.base / "fresh")
        result = app.call("catalogue_adopt", {"bundle": str(root)})
        args = {"catalogue_id": result["catalogue_id"]}
        packages = app.call("catalogue_packages", args)["rows"]
        costs = {p["package_id"]: sum(obj["bytes"] for obj in p["objects"]) for p in packages}
        root.rename(self.base / "detached")
        with patch.object(recovery, "inspect_kit", side_effect=AssertionError("media read")):
            page = app.call("catalogue_members", args)
            self.assertEqual(len(page["rows"]), result["indexed_members"])
            self.assertEqual(page["catalogue_sha256"], result["catalogue_sha256"])
            self.assertEqual(page["root"], str(root))
            self.assertFalse(page["source_accessed"])
            self.assertTrue(any(row["kind"] == "directory" for row in page["rows"]))
            wanted = [row for row in page["rows"] if "/Λ_%/item" in row["name"]]
            self.assertEqual(len(wanted), 5)
            prefix = wanted[0]["name"][:-2]
            seen = []
            after = ""
            while True:
                page = app.call(
                    "catalogue_members", dict(args, prefix=prefix, after=after, limit=2)
                )
                self.assertLessEqual(len(page["rows"]), 2)
                seen.extend(page["rows"])
                after = page["next_after"]
                if not after:
                    break
                self.assertEqual(seen[-1]["name"], after)
                self.assertLess(len(seen), 5)
            self.assertEqual(seen, wanted)
            for row in seen:
                self.assertEqual((row["kind"], row["size"]), ("file", 0))
                self.assertEqual(row["package_object_bytes"], costs[row["package_id"]])
            self.assertFalse(
                app.call("catalogue_members", dict(args, prefix=prefix.lower()))["rows"]
            )
            with self.assertRaises(Problem):
                app.call("catalogue_members", dict(args, prefix=prefix, after="unrelated"))

    def test_index_filters_and_sparse_pages_resume_after_last_examined_name(self):
        root, _, app = self.external_set()
        adopted = app.call("catalogue_adopt", {"bundle": str(root)})
        args = {"catalogue_id": adopted["catalogue_id"]}
        root.rename(self.base / "detached")
        rows = app.call("catalogue_members", args)["rows"]
        wanted = next(row for row in rows if row["name"].endswith("/folder/file"))
        data = b"independent archive contents"
        query = {
            "query": "FOLDER/fi",
            "kind": "file",
            "min_bytes": len(data),
            "max_bytes": str(len(data)),
            "sha256": hashlib.sha256(data).hexdigest().upper(),
            "since": wanted["modified_utc"],
        }
        self.assertEqual(wanted["sha256"], query["sha256"].lower())
        self.assertTrue(wanted["mtime_ns"].isdigit())
        found = []
        examined = 0
        after = ""
        with patch.object(catalogue_members, "SEARCH_SECONDS", 0):
            while True:
                page = app.call("catalogue_members", dict(args, criteria=query, after=after))
                self.assertEqual(page["examined"], 1)
                examined += page["examined"]
                found.extend(page["rows"])
                if not page["next_after"]:
                    break
                self.assertGreater(page["next_after"], after)
                after = page["next_after"]
                self.assertLess(examined, len(rows))
        self.assertEqual(examined, len(rows))
        self.assertEqual(found, [wanted])
        older = {"before": wanted["modified_utc"], "sha256": query["sha256"]}
        self.assertFalse(app.call("catalogue_members", dict(args, criteria=older))["rows"])
        for bad in (
            {"before": "2025-02-29"},
            {"sha256": "ff"},
            {"unexpected": 1},
            {"min_bytes": 2, "max_bytes": 1},
            {"kind": "other"},
        ):
            with self.subTest(bad=bad), self.assertRaises(Problem):
                app.call("catalogue_members", dict(args, criteria=bad))

    def test_optional_lookup_can_be_omitted_rebuilt_and_released_without_stale_names(self):
        root, _, app = self.external_set()
        for enabled in (False, True, True, False):
            adopted = app.call("catalogue_adopt", {"bundle": str(root), "index_members": enabled})
            args = {"catalogue_id": adopted["catalogue_id"]}
            self.assertTrue(app.call("catalogue_packages", args)["rows"])
            if enabled:
                self.assertTrue(app.call("catalogue_members", args)["rows"])
            else:
                with self.assertRaises(Problem) as error:
                    app.call("catalogue_members", args)
                self.assertEqual(error.exception.code, "CATALOGUE_NAMES_UNAVAILABLE")
        with Store(app.workspace) as store:
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM archive_member_parts").fetchone()[0], 0
            )
            self.assertIsNone(store.db.execute("PRAGMA foreign_key_check").fetchone())

    def test_piece_boundaries_and_shared_branches_preserve_binary_name_order(self):
        root, _, app = self.external_set()
        key = app.call("catalogue_adopt", {"bundle": str(root), "index_members": False})[
            "catalogue_id"
        ]
        with Store(app.workspace) as store:
            db = store.db
            writer = catalogue_members.begin(db, key)
            unit = "Λ" * writer.width
            names = sorted(
                {
                    piece + ending
                    for piece in ("A", unit, unit * 2, "a", "📂" * writer.width)
                    for ending in ("", "!", "%_", "/", "/c", "é", "😎")
                }
                | {unit[:-1], unit[:-1] + "!", unit + "\ufffd", unit * 4 + "/tail"}
            )
            for index in reversed(range(len(names))):
                writer.add(db, names[index], index, index, 0, None)
            count = db.execute(
                "SELECT count(*) FROM archive_member_parts WHERE child IS NOT NULL"
            ).fetchone()[0]
            prefixes = {
                name[:n] for name in names for n in range(writer.width, len(name) + 1, writer.width)
            }
            self.assertEqual(count, len(prefixes))
            for prefix in (
                "",
                unit[:-1],
                unit,
                unit + "/",
                unit * 2,
                unit + "%",
                unit + "!",
                "📂",
                "X",
            ):
                after = ""
                found = []
                while True:
                    rows, after, _ = catalogue_members.page(
                        store, key, prefix, after, 2, {}, Progress()
                    )
                    found.extend((i, row["name"]) for i, row in rows)
                    if not after:
                        break
                    self.assertEqual(after, found[-1][1])
                self.assertEqual(
                    found, [(i, n) for i, n in enumerate(names) if n.startswith(prefix)]
                )
            with self.assertRaises(sqlite3.IntegrityError):
                writer.add(db, unit, 0, 1, 0, None)
            db.execute("UPDATE archive_member_parts SET child=parent WHERE child IS NOT NULL")
            with self.assertRaises(Problem) as rejected:
                catalogue_members.page(store, key, unit, "", 1, {}, Progress())
            self.assertEqual(rejected.exception.code, "CATALOGUE_REFRESH_REQUIRED")

    def test_revision_two_names_remain_searchable_until_explicit_reverification(self):
        root, _, app = self.external_set()
        key = app.call("catalogue_adopt", {"bundle": str(root), "index_members": False})[
            "catalogue_id"
        ]
        with Store(app.workspace) as store:
            db = store.db
            db.execute("""CREATE TABLE archive_member_indexes (
                id INTEGER PRIMARY KEY,catalogue_id TEXT UNIQUE,revision INTEGER,first_position INTEGER DEFAULT 0,
                FOREIGN KEY(catalogue_id, first_position) REFERENCES archive_catalogue_packages(catalogue_id, position) ON DELETE CASCADE)""")
            db.execute("""CREATE TABLE archive_member_names (
                index_id INTEGER REFERENCES archive_member_indexes(id) ON DELETE CASCADE,
                name TEXT,position INTEGER,size INTEGER,mtime_ns INTEGER,sha256 BLOB,
                PRIMARY KEY(index_id,name)) WITHOUT ROWID""")
            db.execute("INSERT INTO archive_member_indexes VALUES(1,?,2,0)", (key,))
            db.execute("INSERT INTO archive_member_names VALUES(1,'old/name',0,0,0,NULL)")
            store.commit()
        args = {"catalogue_id": key}
        old = app.call("catalogue_members", args)
        self.assertEqual([r["name"] for r in old["rows"]], ["old/name"])
        app.call("catalogue_adopt", {"bundle": str(root), **args})
        root.rename(self.base / "offline-set")
        current = app.call("catalogue_members", args)
        self.assertTrue(any(r["name"].endswith("folder/file") for r in current["rows"]))
        with Store(app.workspace) as store:
            self.assertEqual(
                store.db.execute("SELECT count(*) FROM archive_member_names").fetchone()[0], 0
            )
            self.assertEqual(catalogue_members.lookup(store, key)["revision"], 3)
        saved = self.base / "saved.ap2"
        reopened = self.base / "other-workspace"
        approved_call(app, "export", {"output": str(saved)})
        approved_call(app, "import", {"input": str(saved), "output": str(reopened)})
        self.assertEqual(
            reviewed_app(reopened).call("catalogue_members", args)["rows"], current["rows"]
        )

    def test_offline_package_text_round_trips_unicode_and_escaped_surrogates(self):
        record = {"path": "é/東京/📂/" * 20 + "\udcff", "quoted": "\\n"}
        stored = archive_catalogues._package_text(record)
        self.assertEqual(json.loads(stored), record)
        self.assertLess(len(stored.encode("utf-8")), len(json.dumps(record)) // 2)

    def test_indexing_rechecks_the_checksum_list_before_recording_verified_history(self):
        root, _, app = self.external_set()
        original = catalogue_members.append
        seal = root / "SHA256SUMS"

        def change_seal(*args):
            n = original(*args)
            external_change(lambda: seal.write_bytes(seal.read_bytes() + b"\n"))
            return n

        with patch.object(catalogue_members, "append", change_seal), self.assertRaises(
            Problem
        ) as error:
            app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertEqual(error.exception.code, "CATALOGUE_CHANGED")
        self.assertEqual(app.call("catalogues")["total"], 0)

    def test_changed_manifest_rolls_back_new_names_and_preserves_prior_history(self):
        root, _, app = self.external_set()
        adopted = app.call("catalogue_adopt", {"bundle": str(root)})
        args = {"catalogue_id": adopted["catalogue_id"]}
        rows = app.call("catalogue_members", args)["rows"]
        original = catalogue_members.append

        def changed(db, cache, position, directory, record, progress):
            for obj in record["objects"]:
                if obj["role"] == "manifest":
                    obj["sha256"] = "0" * 64
            return original(db, cache, position, directory, record, progress)

        with patch.object(catalogue_members, "append", changed), self.assertRaises(
            Problem
        ) as error:
            app.call("catalogue_adopt", {"bundle": str(root)})
        self.assertEqual(error.exception.code, "CATALOGUE_CHANGED")
        history = app.call("catalogue_members", args)
        self.assertEqual(history["state"], "HISTORICAL")
        self.assertEqual(history["rows"], rows)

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

        def fail_after_first(opened, packages, progress, append, *, summarize):
            self.assertTrue(summarize)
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
            db.execute("DROP TABLE archive_member_parts")
            db.execute("DROP TABLE archive_member_indexes")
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
        first = subprocess.run(
            argv + ["members", ident, "--limit", "1"], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        page = json.loads(first.stdout)
        self.assertFalse(page["source_accessed"])
        self.assertEqual(page["next_after"], page["rows"][0]["name"])
        args = {"catalogue_id": ident, "limit": 1}
        self.assertEqual(page, app.call("catalogue_members", args))
        query = subprocess.run(
            argv
            + [
                "members",
                ident,
                "--kind",
                "file",
                "--query",
                "FOLDER/",
                "--min-bytes",
                "1",
                "--after",
                page["next_after"],
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(query.returncode, 0, query.stderr)
        self.assertEqual(len(json.loads(query.stdout)["rows"]), 1)
