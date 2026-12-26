"""AP2 transition controls on both sides of the editable-project boundary."""

from contextlib import closing
import hashlib
import io
import os
import json
import sqlite3
import unittest
import zipfile
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change, reviewed_app
from archivist import evidence, ram_recovery, resources, workspace_budget
from archivist.progress import Progress
from archivist.util import Problem, hash_file


class ProjectFormats(Fixture):
    def setUp(self):
        super().setUp()
        self.file("nested/file", b"kept at the source")
        self.plan_record = self.plan()
        self.path = self.base / "project.ap2"
        args = {"output": str(self.path)}
        self.review = self.app.call("preflight_export", args)
        self.receipt = approved_call(self.app, "export", args)
        with zipfile.ZipFile(self.path) as z:
            self.metadata = json.loads(z.read("FORMAT.json"))
            self.database = z.read("workspace.sqlite")

    @mock.patch("archivist.claim_ledger.host", None)
    def test_page_layout_and_free_space_replace_a_fixed_transfer_ceiling(self):
        header = bytearray(self.database[:100])
        header[16:18] = (4096).to_bytes(2, "big")
        length = 17 * 1024**3
        evidence._check_pages(header, length)
        evidence._check_export_size(length)
        with self.assertRaises(Problem):
            evidence._check_pages(header, length + 1)
        with self.assertRaises(Problem):
            evidence._check_pages(header, (resources.SQLITE_PAGES + 1) * 4096)
        header[16:18] = b"\0\1"
        evidence._check_pages(header, evidence.MAX_DATABASE)
        with mock.patch.object(
            workspace_budget, "available", return_value=length
        ) as free, mock.patch.object(
            workspace_budget.storage_capabilities, "inspect_path", return_value={}
        ), workspace_budget.pending_write(
            self.base, reserve=workspace_budget.bookkeeping(length)
        ) as check:
            with self.assertRaises(Problem):
                check(length)
            free.return_value = 2 * length
            check(length)

    def test_legacy_zip_directory_seek_rejected_before_os_call(self):
        stream = io.BytesIO(b"footer")
        reader = evidence._DirectoryReader(stream)
        self.assertEqual(reader.seek(-2, io.SEEK_END), 4)
        with self.assertRaises(Problem) as caught:
            reader.seek(-1, io.SEEK_SET)
        self.assertEqual(caught.exception.code, "BUNDLE_MEMBERS")
        self.assertEqual(stream.tell(), 4)
        self.assertEqual(reader.read(2), b"er")

    def test_directory_size_and_changed_expansion_are_refused_before_payload(self):
        path = self.base / "directory.ap2"
        data = bytearray(self.path.read_bytes())
        offset = data.rindex(b"PK\x05\x06")
        data[offset + 12 : offset + 16] = (1 << 30).to_bytes(4, "little")
        path.write_bytes(data)
        with self.assertRaises((Problem, zipfile.BadZipFile)):
            evidence.project_review(path)
        target = self.base / "changed"
        with self.assertRaises(Problem) as caught:
            evidence.import_workspace(self.path, target, Progress(), reviewed_bytes=1)
        self.assertEqual(caught.exception.code, "IMPORT_CHANGED")
        self.assertFalse(target.exists())
        self.assertFalse(list(self.base.glob(".changed.partial-*")))

    def rewrite(self, header, name="older.ap20"):
        path = self.base / name
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("workspace.sqlite", self.database)
            archive.writestr("FORMAT.json", json.dumps(header))
        return path

    def prior_save(self, fmt, name="prior.ap2"):
        # Both prior schemas predate the separate package index. This fixture
        # contains no extended quantities and no adopted catalogues.
        version = int(fmt.rsplit("/", 1)[1])
        fixture = self.base / (name + ".sqlite")
        fixture.write_bytes(self.database)
        db = sqlite3.connect(fixture)
        try:
            db.execute("DROP TABLE archive_catalogue_packages")
            db.execute(f"PRAGMA user_version={version}")
            db.commit()
        finally:
            db.close()
        image = fixture.read_bytes()
        header = dict(
            self.metadata,
            workspace_schema=version,
            format=fmt,
            bytes=len(image),
            sha256=hashlib.sha256(image).hexdigest(),
        )
        path = self.base / name
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("workspace.sqlite", image)
            archive.writestr("FORMAT.json", json.dumps(header))
        return path

    def test_import_is_bound_to_the_reviewed_copy_before_and_during_extraction(self):
        for point in ("before", "dispatch", "read"):
            with self.subTest(point=point):
                path = self.rewrite(self.metadata, point + ".ap2")
                dest = self.base / (point + "-workspace")
                args = dict(input=str(path), output=str(dest))
                with mock.patch.object(
                    evidence.zipfile.ZipFile, "open", side_effect=AssertionError
                ):
                    review = self.app.call("preflight_import", args)
                self.assertEqual(review["database_bytes"], len(self.database))
                self.assertEqual(review["source_identity"]["bytes"], path.stat().st_size)
                args["approval"] = review["approval"]

                def change_time():
                    st = path.stat()
                    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000_000))

                if point == "before":
                    replacement = self.rewrite(self.metadata, "replacement.ap2")
                    replacement.replace(path)
                    self.assert_problem("APPROVAL", "import", args)
                else:
                    method = "import_workspace" if point == "dispatch" else "_unpack_project"
                    original = getattr(evidence, method)

                    def drift(*a, **kwargs):
                        external_change(change_time)
                        return original(*a, **kwargs)

                    with mock.patch.object(evidence, method, side_effect=drift):
                        self.assert_problem("IMPORT_CHANGED", "import", args)
                self.assertFalse(dest.exists())
                self.assertFalse(list(self.base.glob("." + dest.name + ".partial-*")))

    def test_receipt_hashes_overlaps_and_gaps_once_even_with_a_legacy_prefix(self):
        class Counted(io.BytesIO):
            read_bytes = 0

            def read(self, size=-1):
                block = super().read(size)
                self.read_bytes += len(block)
                return block

        for prefix in (b"", b"old-prefix"):
            stream = Counted()
            stream.write(prefix)
            payload = bytes(range(256)) * 8192
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as z:
                z.writestr("workspace.sqlite", payload)
                z.writestr("FORMAT.json", b"{}")
            raw = stream.getvalue()
            reader = evidence._ProjectReader(stream, "IMPORT_CHANGED")
            with zipfile.ZipFile(reader) as z:
                self.assertEqual(z.read("FORMAT.json"), b"{}")
                self.assertEqual(z.read("workspace.sqlite"), payload)
            if not prefix:
                self.assertGreaterEqual(reader.covered, len(payload))
            reader.seek(5)
            reader.read(2048)
            actual = reader.finish(len(raw), Progress(), "Check project file")
            self.assertEqual(actual, hashlib.sha256(raw).hexdigest())
            if not prefix:
                self.assertLess(stream.read_bytes, len(raw) + 128 * 1024)

    def test_disk_preview_prices_the_full_backup_even_below_the_ram_threshold(self):
        space = self.review["save_space"]
        self.assertEqual(space["initial_image"], "scratch")
        self.assertEqual(space["extra_image_ram_estimate_bytes"], 0)
        self.assertGreater(space["database_bytes"], 0)
        self.assertLess(space["database_bytes"], evidence.AUTO_RAM_IMAGE_BYTES)
        self.assertEqual(space["scratch_image_bytes"], space["database_bytes"])
        self.assertEqual(space["maximum_database_bytes"], evidence.MAX_DATABASE)
        self.assertEqual(self.receipt["database_image"], "scratch")
        target = self.base / "next.ap2"
        with mock.patch.object(evidence, "MAX_DATABASE", 1), mock.patch.object(
            evidence, "_snapshot", side_effect=AssertionError
        ):
            self.assert_problem("BUNDLE_SIZE", "preflight_export", dict(output=str(target)))
        self.assertFalse(target.exists())

    def test_reusable_pages_still_count_toward_scratch_and_belong_to_the_right_store(self):
        from contextlib import closing

        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA auto_vacuum=NONE")
            db.execute("CREATE TABLE fixture(data BLOB)")
            db.execute("INSERT INTO fixture VALUES(zeroblob(131072))")
            length = evidence.database_bytes(db)
            db.execute("DELETE FROM fixture")
            self.assertEqual(evidence.database_bytes(db), length)
            space = evidence.save_space(db, length, False, disk_workspace=True)
            self.assertGreater(space["reusable_page_bytes"], 0)
            self.assertIn("reuse inside the workspace", space["note"])
            self.assertEqual(space["scratch_image_bytes"], length)
            retained = evidence.save_space(db, 8192, False)
            self.assertIsNone(retained["reusable_page_bytes"])

    def test_live_space_estimate_can_change_without_changing_the_authorised_path(self):
        args = dict(output=str(self.base / "only.ap2"))
        review = self.app.call("preflight_export", args)
        with mock.patch.object(evidence, "database_bytes", return_value=4 * 1024**2):
            second = self.app.call("preflight_export", args)
        self.assertNotEqual(review["save_space"], second["save_space"])
        self.assertEqual(review["approval"], second["approval"])
        self.assert_problem(
            "APPROVAL",
            "export",
            dict(output=str(self.base / "other.ap2"), approval=review["approval"]),
        )
        self.assertTrue(
            self.app.call("export", dict(args, approval=review["approval"]))["readback"]
        )

    def test_review_save_import_and_resave_from_supported_project_versions(self):
        self.assertEqual(self.metadata["format"], "AP2/12")
        self.assertEqual(self.metadata["workspace_schema"], 12)
        self.assertEqual(self.receipt["format"], self.metadata["format"])
        self.assertEqual(self.review["project_format"], self.receipt["format"])
        self.assertEqual(self.metadata["sha256"], hashlib.sha256(self.database).hexdigest())
        self.assertEqual(int.from_bytes(self.database[60:64], "big"), 12)
        self.assertFalse(self.metadata["contains_payload"])
        self.assertEqual(self.receipt["sha256"], hash_file(self.path))
        copies = (
            (self.path, "AP2/12"),
            (self.rewrite(self.metadata, "no-extension"), "AP2/12"),
            (self.prior_save("AP2/11", "eleven.ap2"), "AP2/11"),
            (self.prior_save("AP2/10"), "AP2/10"),
            (self.prior_save("AP20Workspace/10", "legacy.ap20"), "AP20Workspace/10"),
            (self.prior_save("AP2Workspace/10", "alpha.ap2"), "AP2Workspace/10"),
        )
        self.source.rename(self.base / "disconnected")
        for n, (path, original) in enumerate(copies):
            with self.subTest(path=path.name):
                digest = hash_file(path)
                dest = self.base / f"import-{n}"
                receipt = approved_call(self.app, "import", dict(input=str(path), output=str(dest)))
                self.assertEqual(receipt["state"], "IMPORTED_UNBOUND")
                self.assertEqual(receipt["source_sha256"], digest)
                marker = json.loads((dest / "IMPORT.json").read_bytes())
                self.assertEqual(marker["format"], "AP2Import/1")
                self.assertEqual(marker["project_format"], original)
                other = reviewed_app(dest)
                self.assertEqual(
                    other.call("plans")[0]["fingerprint"], self.plan_record["fingerprint"]
                )
                new = approved_call(
                    other, "export", dict(output=str(self.base / f"resaved-{n}.ap2"))
                )
                self.assertEqual(new["format"], "AP2/12")
                with zipfile.ZipFile(new["path"]) as saved:
                    self.assertEqual(evidence.project_header(saved)["format"], "AP2/12")
                self.assertEqual(hash_file(path), digest)

    def test_required_features_fail_before_opening_the_image(self):
        for change in (
            {"required_features": ["future-fidelity-v1"]},
            {"required_features": ["future-parts-v1", "future-protection-v1"]},
            {"required_features": {}},
            {"required_features": None},
            {"contains_reusable_approvals": True},
            {"contains_payload": 0},
        ):
            with self.subTest(change=change):
                path = self.rewrite(dict(self.metadata, **change))
                dest = self.base / "refused"
                digest = hash_file(path)
                # Review sees only the central directory. Execution must
                # reject the envelope before decompressing a single page.
                with mock.patch.object(evidence, "_check_pages", side_effect=AssertionError):
                    self.assert_approved_problem(
                        "BUNDLE_FEATURE", "import", dict(input=str(path), output=str(dest))
                    )
                self.assertFalse(dest.exists())
                self.assertFalse(list(self.base.glob(".refused.partial-*")))
                self.assertEqual(hash_file(path), digest)
                if callable(getattr(sqlite3.Connection, "deserialize", None)):
                    receipt = dict(
                        self.receipt, path=str(path), bytes=path.stat().st_size, sha256=digest
                    )
                    with mock.patch.object(ram_recovery, "_image_room") as room:
                        with self.assertRaises(Problem) as error:
                            ram_recovery.open_saved(receipt, 16 * 1024**2, Progress())
                        self.assertEqual(error.exception.code, "BUNDLE_FEATURE")
                        room.assert_not_called()

    def test_optional_metadata_round_trips_without_interpretation(self):
        fixture = self.base / "optional.sqlite"
        fixture.write_bytes(self.database)
        key = "example.fidelity.note"
        value = '{"unknown": [123456789012345678901234, "café", null]}'
        with closing(sqlite3.connect(fixture)) as db:
            db.execute("INSERT INTO meta VALUES (?,?)", (key, value))
            db.commit()
        self.database = fixture.read_bytes()
        path = self.rewrite(
            dict(
                self.metadata,
                bytes=len(self.database),
                sha256=hash_file(fixture),
                required_features=[],
            )
        )
        dest = self.base / "offline"
        approved_call(self.app, "import", dict(input=str(path), output=str(dest)))
        other = reviewed_app(dest)
        saved = self.base / "saved.ap2"
        approved_call(other, "export", dict(output=str(saved)))
        with zipfile.ZipFile(saved) as archive:
            fixture.write_bytes(archive.read("workspace.sqlite"))
        with closing(sqlite3.connect(fixture)) as db:
            self.assertEqual(
                db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone(), (value,)
            )
            self.assertEqual(
                db.execute("SELECT fingerprint FROM plans").fetchone(),
                (self.plan_record["fingerprint"],),
            )

    def test_invalid_combinations_cannot_publish_an_import(self):
        for fmt, version in (
            ("AP2/9", 9),
            ("AP2/10", 9),
            ("AP2/10", 10.0),
            ("AP2/10", None),
            ("AP2/010", 10),
            ("AP2/13", 13),
            ("AP2/12", 11),
            ("AP2/11", 10),
            ("AP2/10", 10),  # Current image cannot masquerade as schema ten.
            ("AP3/1", 1),
            ("AP2Workspace/9", 9),
            ("AP2Workspace/11", 11),
            ("AP20Workspace/11", 11),
            ("AP20Workspace/9", 9),
            ("AP2Workspace/10", 9),
            ("AP2Workspace/10", 10.0),
            ("AP2Workspace/10", None),
            ("AP20Workspace/1", True),
            (["AP2Workspace/10"], 10),
        ):
            with self.subTest(fmt=fmt, version=version):
                header = dict(self.metadata, format=fmt)
                if version is not None:
                    header["workspace_schema"] = version
                else:
                    del header["workspace_schema"]
                path = self.rewrite(header, "mislabelled.ap2")
                dest = self.base / "refused"
                self.assert_approved_problem(
                    "BUNDLE_VERSION", "import", dict(input=str(path), output=str(dest))
                )
                self.assertFalse(dest.exists())
                self.assertFalse(list(self.base.glob(".refused.partial-*")))

    def test_reject_ambiguous_headers_and_malformed_checksums_before_expansion(self):
        path = self.base / "ambiguous.ap2"
        valid = json.dumps(self.metadata)
        for raw, code in (
            ('{"format":"AP20Workspace/10",' + valid[1:], "BUNDLE_HEADER"),
            ('{"workspace_schema":9,' + valid[1:], "BUNDLE_HEADER"),
            ('{"number":NaN,' + valid[1:], "BUNDLE_HEADER"),
            (json.dumps(dict(self.metadata, sha256="x" * 64)), "BUNDLE_HASH"),
            (json.dumps(dict(self.metadata, sha256=None)), "BUNDLE_HASH"),
        ):
            with self.subTest(raw=raw):
                with zipfile.ZipFile(path, "w") as z:
                    z.writestr("FORMAT.json", raw)
                    z.writestr("workspace.sqlite", self.database)
                with zipfile.ZipFile(path) as z, self.assertRaises(Problem) as bad:
                    evidence.project_header(z)
                self.assertEqual(bad.exception.code, code)

    def test_legacy_header_with_implicit_schema_one(self):
        meta = dict(self.metadata, format="AP20Workspace/1")
        del meta["workspace_schema"]
        with zipfile.ZipFile(self.rewrite(meta)) as z:
            self.assertEqual(evidence.project_header(z), meta)

    @unittest.skipUnless(hasattr(sqlite3.Connection, "deserialize"), "SQLite RAM reader")
    @mock.patch.object(resources.claim_ledger, "host", None)
    def test_reopen_accounts_for_other_jobs_and_rechecks_after_expansion(self):
        length = self.receipt["database_bytes"]
        with mock.patch.object(resources, "headroom", return_value=2 * length):
            with resources.image_claims.claim("ram") as other:
                self.assertTrue(other.resize(1, length))
                with self.assertRaises(Problem) as caught:
                    ram_recovery.open_saved(self.receipt, length, Progress())
                self.assertEqual(caught.exception.code, "RAM_LIMIT")
                self.assertEqual(resources.image_claims.pending("ram"), 1)

            read = ram_recovery._read

            def pressure(*args):
                read(*args)
                if len(args) == 5:
                    self.assertEqual(resources.image_claims.pending("ram"), length)
                    resources.headroom.return_value = length - 1

            with mock.patch.object(ram_recovery, "_read", pressure), self.assertRaises(
                Problem
            ) as caught:
                ram_recovery.open_saved(self.receipt, length, Progress())
            self.assertEqual(caught.exception.code, "RAM_LIMIT")
            self.assertEqual(resources.image_claims.pending("ram"), 0)
        resources.window(fresh=True)

    @unittest.skipUnless(
        callable(getattr(sqlite3.Connection, "deserialize", None)), "SQLite RAM reader required"
    )
    def test_ram_reader_accepts_exact_schema_ten_receipts_offline(self):
        self.source.rename(self.base / "disconnected")
        for fmt in ("AP2/10", "AP2Workspace/10", "AP20Workspace/10"):
            with self.subTest(fmt=fmt):
                path = self.prior_save(fmt)
                receipt = dict(
                    self.receipt,
                    format=fmt,
                    path=str(path),
                    bytes=path.stat().st_size,
                    sha256=hash_file(path),
                )
                with zipfile.ZipFile(path) as archive:
                    receipt["database_sha256"] = evidence.project_header(archive)["sha256"]
                with ram_recovery.open_saved(receipt, 16 * 1024**2, Progress()) as store:
                    self.assertEqual(
                        store.one("SELECT fingerprint FROM plans")["fingerprint"],
                        self.plan_record["fingerprint"],
                    )

    @unittest.skipUnless(
        callable(getattr(sqlite3.Connection, "deserialize", None)), "SQLite RAM reader required"
    )
    def test_ram_reader_checks_the_receipt_descriptor_and_original_image_together(self):
        for declared, receipt_format in (
            ("AP2/10", "AP2Workspace/10"),
            ("AP2Workspace/10", "AP2/10"),
            ("AP20Workspace/10", "AP2/10"),
            ("AP20Workspace/10", "AP2Workspace/10"),
            ("AP20Workspace/9", "AP20Workspace/9"),
        ):
            with self.subTest(declared=declared):
                path = self.rewrite(
                    dict(
                        self.metadata, format=declared, workspace_schema=int(declared.split("/")[1])
                    )
                )
                receipt = dict(
                    self.receipt,
                    format=receipt_format,
                    path=str(path),
                    bytes=path.stat().st_size,
                    sha256=hash_file(path),
                )
                with mock.patch.object(ram_recovery.Store, "in_memory") as load:
                    with self.assertRaises(Problem) as error:
                        ram_recovery.open_saved(receipt, 16 * 1024**2, Progress())
                    self.assertEqual(error.exception.code, "RAM_SAVE_CHANGED")
                    load.assert_not_called()
