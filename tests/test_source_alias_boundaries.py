"""Source protection follows native identity without assuming case insensitivity."""

import contextlib
import io
import json
import os
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change
from archivist import recovery, transport_reader, write_access, write_policy
from archivist.util import Problem, disjoint


class SourceAliasFixture(Fixture):
    def scope(self, target, protected):
        access = write_access.review_targets([{"path": str(target), "role": "destination"}])
        return write_access.authorized_scope(access, access["approval"], protected=protected)

    def case_alias(self, path):
        alias = path.with_name(path.name.upper())
        if not alias.exists():
            self.skipTest("The owned fixture filesystem is case-sensitive")
        self.assertTrue(os.path.samefile(path, alias))
        return alias

    def native_alias_model(self, aliases):
        """Model equal native IDs (for example, mount aliases or Windows 8.3)."""
        observe = recovery.native_path_identity

        def identity(path, cache=None):
            path = Path(path)
            if path in aliases:
                result = observe(aliases[path], cache)
                if cache is not None:
                    cache[path] = result
                return result
            return observe(path, cache)

        return mock.patch.object(recovery, "native_path_identity", side_effect=identity)


class NativeCaseSourceAliasTests(SourceAliasFixture):
    def test_native_case_alias_cannot_mutate_a_protected_source(self):
        payload = self.file("original", b"retain these source bytes")
        alias = self.case_alias(self.source)
        with self.scope(alias, [self.source]):
            with self.assertRaises(Problem) as caught:
                (alias / "original").write_bytes(b"must not be written")
            self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
            with self.assertRaises(Problem):
                (alias / "new-output").write_bytes(b"must not be created")
        self.assertEqual(payload.read_bytes(), b"retain these source bytes")
        self.assertFalse((self.source / "new-output").exists())

    def test_native_case_alias_is_rejected_by_export_preflight(self):
        payload = self.file("original", b"retain these source bytes")
        alias = self.case_alias(self.source)
        self.scan()
        output = alias / "new-export" / "inventory.csv"
        with self.assertRaises(Problem) as caught:
            self.app.call("preflight_export_inventory", {"output": str(output)})
        self.assertEqual(caught.exception.code, "WRITE_TARGET_OVERLAP")
        self.assertFalse((self.source / "new-export").exists())
        self.assertEqual(payload.read_bytes(), b"retain these source bytes")

    def test_native_workspace_alias_is_refused_before_source_scan_writes(self):
        alias = self.case_alias(self.workspace)
        database = self.workspace / "workspace.sqlite"
        before = database.read_bytes()
        with self.assertRaises(Problem) as caught:
            approved_call(self.app, "scan", {"root": str(alias), "backend": "filesystem"})
        self.assertEqual(caught.exception.code, "SOURCE_WORKSPACE")
        self.assertEqual(database.read_bytes(), before)

    def test_standalone_restore_review_refuses_native_archive_alias(self):
        self.file("original", b"retained archive")
        alias = self.case_alias(self.source)
        with self.assertRaisesRegex(recovery.RecoveryError, "overlaps"):
            recovery.write_review(self.source, alias / "restored")
        self.assertFalse((self.source / "restored").exists())

    def test_standalone_scratch_refuses_native_archive_alias_before_run(self):
        self.file("original", b"retained archive")
        alias = self.case_alias(self.source)
        arguments = ["RESTORE.py", str(self.source), "--scratch", str(alias), "--yes"]
        errors = io.StringIO()
        with mock.patch.object(recovery.sys, "argv", arguments), mock.patch.object(
            recovery, "run"
        ) as run, contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as caught:
            recovery.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("Scratch must be separate", errors.getvalue())
        run.assert_not_called()
        self.assertEqual([path.name for path in self.source.iterdir()], ["original"])

    def test_standalone_transport_refuses_native_image_alias(self):
        (self.source / "DEVICE.json").write_text(
            json.dumps({"format": "ArchivistTapeImage/1", "volume_id": "a" * 32})
        )
        alias = self.case_alias(self.source)
        with self.assertRaisesRegex(transport_reader.TransportError, "must be separate"):
            transport_reader.write_review(self.source, alias / "extracted")
        self.assertFalse((self.source / "extracted").exists())


class SourceAliasModelTests(SourceAliasFixture):
    def setUp(self):
        super().setUp()
        self.alias = self.base / "alternate-native-path"
        self.alias.mkdir()

    def test_native_identity_alias_preflight_is_symmetric_and_covers_new_children(self):
        with self.native_alias_model({self.alias: self.source}):
            self.assertFalse(disjoint(self.alias, self.source))
            self.assertFalse(disjoint(self.alias / "new-child", self.source))
            self.assertFalse(disjoint(self.source, self.alias / "new-child"))
        self.assertTrue(disjoint(self.alias, self.source))

    def test_native_alias_guard_rejects_creation_before_mutation(self):
        with self.native_alias_model({self.alias: self.source}):
            with self.scope(self.alias, [self.source]):
                with self.assertRaises(Problem) as caught:
                    (self.alias / "new-output").write_bytes(b"denied")
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertEqual(list(self.alias.iterdir()), [])

    def test_native_ancestor_alias_cannot_remove_a_source_container(self):
        with self.native_alias_model({self.alias: self.base}):
            self.assertFalse(disjoint(self.alias, self.source))
            with self.scope(self.alias, [self.source]):
                with self.assertRaises(Problem) as caught:
                    self.alias.rmdir()
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")
        self.assertTrue(self.alias.is_dir())

    def test_nested_scope_cannot_drop_native_source_protection(self):
        with self.native_alias_model({self.alias: self.source}):
            with self.scope(self.alias, [self.source]), self.scope(self.alias, []):
                with self.assertRaises(Problem):
                    (self.alias / "new-output").write_bytes(b"denied")
        self.assertEqual(list(self.alias.iterdir()), [])

    def test_moved_source_retains_identity_protection_inside_a_writable_root(self):
        self.file("original", b"retained moved source")
        moved = self.workspace / "moved-source"
        with self.scope(self.workspace, [self.source]):
            external_change(lambda: self.source.rename(moved))
            with self.assertRaises(Problem):
                (moved / "original").write_bytes(b"denied")
        self.assertEqual((moved / "original").read_bytes(), b"retained moved source")

    def test_write_checks_only_candidate_ancestry_after_source_indexing(self):
        protected = [self.base / ("source-%03d" % index) for index in range(60)]
        for path in protected:
            path.mkdir()
        observe = recovery.native_path_identity
        calls = []

        def identity(path, cache=None):
            calls.append(Path(path))
            return observe(path, cache)

        output = self.workspace / "new-output"
        with mock.patch.object(recovery, "native_path_identity", side_effect=identity):
            with self.scope(self.workspace, protected):
                calls.clear()
                write_access.require_write(output)
        self.assertLessEqual(len(calls), len(output.parents) + 1)
        self.assertFalse(set(calls).intersection(protected))

    def test_only_verified_snapshot_removal_exempts_derived_alias(self):
        source = self.source
        owned = self.base / "derived-snapshot"
        owned.mkdir()
        rows = [{"root": str(source)}, {"root": str(self.alias)}]
        store = mock.Mock()
        store.rows.return_value = rows
        review = {
            "operation": "filesystem_snapshot_remove",
            "id": "snapshot-id",
            "path": str(owned),
            "already_removed": False,
        }
        with self.native_alias_model({self.alias: owned}):
            self.assertEqual(
                write_policy.protected_paths(
                    store, "snapshot_remove", {"snapshot_id": "snapshot-id"}, review
                ),
                [str(source)],
            )
            self.assertEqual(
                set(
                    write_policy.protected_paths(
                        store, "snapshot_remove", {"snapshot_id": "different-id"}, review
                    )
                ),
                {str(source), str(self.alias)},
            )
            self.assertEqual(
                set(write_policy.protected_paths(store, "build", {}, review)),
                {str(source), str(self.alias)},
            )


class DistinctCaseSourceTests(SourceAliasFixture):
    def test_case_sensitive_distinct_names_do_not_acquire_false_alias_protection(self):
        other = self.source.with_name(self.source.name.upper())
        if other.exists():
            self.skipTest("The owned fixture filesystem is case-insensitive")
        other.mkdir()
        self.file("original", b"source remains")
        self.assertTrue(disjoint(self.source, other))
        with self.scope(other, [self.source]):
            (other / "approved").write_bytes(b"distinct destination")
        self.assertEqual((other / "approved").read_bytes(), b"distinct destination")
        self.assertEqual((self.source / "original").read_bytes(), b"source remains")
