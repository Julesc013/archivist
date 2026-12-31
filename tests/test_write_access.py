"""Default-deny operation write authority, using owned disposable directories."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from test_core import Fixture
from archivist import evidence, ltfs_publication, recovery, write_access
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class WriteAccessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="archivist-access-")
        self.root = Path(self.temporary.name).resolve()
        self.output = self.root / "approved"
        self.output.mkdir()
        self.other = self.root / "unapproved"
        self.other.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def review(self, **options):
        return write_access.review_targets(
            [{"path": str(self.output), "role": "destination", **options}]
        )

    def scope(self, review=None, **options):
        review = review or self.review()
        return write_access.authorized_scope(review, review["approval"], **options)

    def refused(self, function):
        with self.assertRaises(Problem) as caught:
            function()
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")

    def test_review_is_read_only_and_role_assignment_is_explicit(self):
        before = list(self.root.iterdir())
        self.review()
        self.assertEqual(list(self.root.iterdir()), before)
        for role in (None, "source", "archive_source", "anything"):
            with self.subTest(role=role):
                self.refused(lambda: self.review(role=role))

    def test_no_grant_and_empty_grant_deny_mutations(self):
        self.refused(lambda: write_access.require_write(self.output))
        review = write_access.review_targets([])
        with self.scope(review):
            self.refused(lambda: (self.output / "no").write_bytes(b"no"))
            self.refused(lambda: (self.output / "no").mkdir())
        self.assertEqual(list(self.output.iterdir()), [])

    def test_approved_path_only_and_approval_does_not_survive_scope(self):
        with self.scope():
            (self.output / "yes").write_bytes(b"yes")
            self.refused(lambda: (self.other / "no").write_bytes(b"no"))
        self.refused(lambda: write_access.require_write(self.output / "yes"))
        self.assertEqual((self.output / "yes").read_bytes(), b"yes")
        self.assertEqual(list(self.other.iterdir()), [])

    def test_wrong_approval_and_mutated_review_refuse(self):
        review = self.review()
        with self.assertRaises(Problem):
            with write_access.authorized_scope(review, "wrong"):
                self.fail("Entered unapproved scope")
        review["targets"][0]["path"] = str(self.other)
        self.refused(lambda: write_access.authorized_scope(review, review["approval"]).__enter__())

    def test_active_grant_is_detached_from_caller_dictionary(self):
        review = self.review()
        with self.scope(review):
            review["targets"][0]["path"] = str(self.other)
            self.refused(lambda: (self.other / "no").write_text("no"))
            (self.output / "yes").write_text("yes")

    def test_scope_receipt_cannot_mutate_live_grant(self):
        with self.scope() as receipt:
            receipt["targets"][0]["path"] = str(self.other)
            self.refused(lambda: (self.other / "no").write_text("no"))
            (self.output / "yes").write_text("yes")

    def test_new_directory_identity_is_pinned_after_first_observation(self):
        target = self.output / "new-root"
        review = write_access.review_targets([{"path": str(target), "role": "restore"}])

        def replace_from_outside_operation():
            target.rename(self.output / "original-root")
            target.mkdir()

        with self.scope(review):
            target.mkdir()
            (target / "first").write_bytes(b"owned")
            actor = threading.Thread(target=replace_from_outside_operation)
            actor.start()
            actor.join()
            self.refused(lambda: (target / "second").write_bytes(b"must not reach replacement"))
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual((self.output / "original-root" / "first").read_bytes(), b"owned")

    def test_nested_scope_cannot_forget_a_created_target_identity(self):
        target = self.output / "new-root"
        review = write_access.review_targets([{"path": str(target), "role": "restore"}])

        def replace_from_outside_operation():
            target.rename(self.output / "original-root")
            target.mkdir()

        with self.scope(review):
            target.mkdir()
            with self.scope(review):
                (target / "first").write_bytes(b"owned")
            actor = threading.Thread(target=replace_from_outside_operation)
            actor.start()
            actor.join()
            refreshed = write_access.review_targets([{"path": str(target), "role": "restore"}])
            self.refused(lambda: self.scope(refreshed).__enter__())
        self.assertEqual(list(target.iterdir()), [])

    def test_protected_sources_override_encompassing_grant_and_nested_scope(self):
        review = write_access.review_targets([{"path": str(self.root), "role": "destination"}])
        with self.scope(review, protected=[self.other]):
            self.refused(lambda: (self.other / "no").write_bytes(b"no"))
            with self.scope(review):
                self.refused(lambda: self.other.rename(self.root / "moved"))
            (self.output / "yes").write_bytes(b"yes")

    def test_same_path_replacement_invalidates_previous_review(self):
        review = self.review()
        self.output.rename(self.root / "previous")
        self.output.mkdir()
        self.refused(lambda: write_access.authorized_scope(review, review["approval"]).__enter__())

    def test_opened_target_replacement_is_rechecked_before_mutation(self):
        with self.scope():
            # Simulate an external attachment replacement without granting the
            # application authority to perform that external action itself.
            original = write_access.root_identity

            def changed(path):
                value = original(path)
                if Path(path) == self.output:
                    value["inode"] = "changed"
                return value

            with mock.patch.object(write_access, "root_identity", side_effect=changed):
                self.refused(lambda: (self.output / "no").write_bytes(b"no"))
        self.assertEqual(list(self.output.iterdir()), [])

    def test_file_grant_does_not_include_unrelated_siblings(self):
        file_path = self.output / "report.json"
        review = write_access.review_targets(
            [
                {
                    "path": str(file_path),
                    "role": "export",
                    "kind": "file",
                    "sibling_prefixes": [".report.json.partial-"],
                }
            ]
        )
        with self.scope(review):
            partial = self.output / ".report.json.partial-123"
            partial.write_bytes(b"report")
            os.rename(partial, file_path)
            self.refused(lambda: (self.output / "different.json").write_bytes(b"no"))
        self.assertEqual(file_path.read_bytes(), b"report")

    def test_nonhidden_export_partials_are_bound_to_the_named_target(self):
        target = self.output / "report.json"
        review = write_access.review_targets(
            [
                {
                    "path": str(target),
                    "role": "export",
                    "kind": "file",
                    "sibling_prefixes": ["report.json.partial-"],
                }
            ]
        )
        with self.scope(review):
            partial = self.output / "report.json.partial-123"
            partial.write_bytes(b"report")
            os.rename(partial, target)
            self.refused(lambda: (self.output / "unrelated.partial-123").write_bytes(b"no"))
        self.refused(lambda: self.review(sibling_prefixes=[".unrelated-"]))

    def test_restore_partial_and_probe_siblings_are_explicit_and_bounded(self):
        restored = self.output / "restored"
        review = write_access.review_targets(
            [
                {
                    "path": str(restored),
                    "role": "restore",
                    "sibling_prefixes": [".restored.partial-", ".archivist-storage-check-"],
                }
            ]
        )
        with self.scope(review):
            partial = self.output / ".restored.partial-123"
            partial.mkdir()
            (partial / "payload").write_bytes(b"yes")
            probe = self.output / ".archivist-storage-check-123"
            probe.mkdir()
            probe.rmdir()
            self.refused(lambda: (self.output / ".another-partial-123").mkdir())
            os.rename(partial, restored)
        self.assertEqual((restored / "payload").read_bytes(), b"yes")

    def test_create_parents_authority_is_only_ancestral_mkdir(self):
        target = self.output / "new" / "nested"
        review = write_access.review_targets(
            [{"path": str(target), "role": "staging", "create_parents": True}]
        )
        with self.scope(review):
            target.mkdir(parents=True)
            (target / "yes").write_text("yes")
            self.refused(lambda: (target.parent / "no").write_text("no"))

    def test_file_grant_cannot_create_a_directory_at_its_filename(self):
        target = self.output / "report"
        review = write_access.review_targets(
            [{"path": str(target), "role": "export", "kind": "file", "create_parents": True}]
        )
        with self.scope(review):
            self.refused(lambda: target.mkdir())
        self.assertFalse(target.exists())

    def test_directory_grant_cannot_create_a_regular_file_at_its_root(self):
        target = self.output / "new-root"
        review = write_access.review_targets([{"path": str(target), "role": "staging"}])
        with self.scope(review):
            self.refused(lambda: target.write_bytes(b"wrong object type"))
        self.assertFalse(target.exists())

    @unittest.skipUnless(
        sys.platform.startswith("linux"), "Nonmutating Linux null-device identity fixture"
    )
    def test_device_grant_does_not_authorize_device_node_mutation(self):
        # No device operation is performed: this inspects the standard null
        # node and calls the policy checker, never chmod/unlink/rename itself.
        review = write_access.review_targets(
            [{"path": os.devnull, "role": "tape-write", "kind": "device"}]
        )
        with self.scope(review):
            for action in ("mkdir", "remove", "rename", "chmod", "chown", "utime", "xattr"):
                with self.subTest(action=action):
                    self.refused(lambda: write_access.require_write(os.devnull, action=action))

    def test_probe_grant_permits_only_its_owned_child_namespace(self):
        review = write_access.review_targets(
            [{"path": str(self.output), "role": "staging", "kind": "probe"}]
        )
        with self.scope(review):
            self.refused(lambda: self.output.chmod(0o700))
            self.refused(lambda: (self.output / "unrelated").mkdir())
            self.refused(lambda: (self.output / ".another-probe-123").mkdir())
            result = write_access.recovery.probe_storage(self.output, "staging")
        self.assertTrue(result["cleanup_complete"])
        self.assertEqual(list(self.output.iterdir()), [])

    def test_probe_cannot_silently_acquire_parent_or_arbitrary_sibling_authority(self):
        for options in ({"create_parents": True}, {"sibling_prefixes": [".approved.partial-"]}):
            with self.subTest(options=options):
                self.refused(lambda: self.review(kind="probe", **options))

    def test_rename_checks_both_source_and_destination_before_changes(self):
        protected = self.other / "original"
        protected.write_bytes(b"keep")
        permitted = self.output / "created"
        permitted.write_bytes(b"created")
        with self.scope():
            self.refused(lambda: os.rename(protected, self.output / "stolen"))
            self.refused(lambda: os.rename(permitted, self.other / "intrusion"))
        self.assertEqual(protected.read_bytes(), b"keep")
        self.assertEqual(permitted.read_bytes(), b"created")

    def test_unapproved_unlink_chmod_utime_and_truncate_are_denied(self):
        target = self.other / "original"
        target.write_bytes(b"keep")
        before = target.stat()
        with self.scope():
            for function in (
                lambda: target.unlink(),
                lambda: target.chmod(0o600),
                lambda: os.utime(target, (1, 1)),
                lambda: os.truncate(target, 0),
            ):
                self.refused(function)
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertEqual(target.stat().st_mtime_ns, before.st_mtime_ns)

    def test_hardlink_aliases_cannot_be_opened_for_write(self):
        original = self.other / "original"
        original.write_bytes(b"keep")
        alias = self.output / "alias"
        try:
            os.link(original, alias)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("Fixture filesystem cannot create a hard link: " + str(exc))
        with self.scope():
            self.refused(lambda: alias.write_bytes(b"no"))
            self.refused(lambda: os.link(original, self.output / "second"))
        self.assertEqual(original.read_bytes(), b"keep")

    def test_symlink_alias_refuses_before_target_creation(self):
        alias = self.output / "alias"
        try:
            alias.symlink_to(self.other, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            self.skipTest("Fixture cannot create symbolic links: " + str(exc))
        with self.scope():
            with self.assertRaises(Problem):
                (alias / "no").write_bytes(b"no")
        self.assertEqual(list(self.other.iterdir()), [])

    def test_fdopen_of_an_approved_new_file_keeps_exact_authority(self):
        with self.scope():
            descriptor = os.open(self.output / "yes", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(b"yes")
        self.assertEqual((self.output / "yes").read_bytes(), b"yes")

    def test_fdopen_of_unapproved_disk_file_does_not_gain_pipe_permission(self):
        target = self.other / "original"
        target.write_bytes(b"keep")
        descriptor = os.open(target, os.O_WRONLY)
        try:
            with self.scope():
                self.refused(lambda: os.fdopen(descriptor, "wb", closefd=False))
        finally:
            os.close(descriptor)
        self.assertEqual(target.read_bytes(), b"keep")

    @unittest.skipUnless(
        sys.platform.startswith("linux"), "Linux descriptor-path replacement model"
    )
    def test_descriptor_path_mapping_must_match_its_opened_inode(self):
        target = self.other / "original"
        target.write_bytes(b"keep")
        approved = self.output / "approved"
        approved.write_bytes(b"approved")
        descriptor = os.open(target, os.O_WRONLY)
        original = os.readlink

        def changed(path, **options):
            if str(path) == "/proc/self/fd/" + str(descriptor):
                return str(approved)
            return original(path, **options)

        try:
            with self.scope(), mock.patch.object(os, "readlink", side_effect=changed):
                self.refused(lambda: os.fdopen(descriptor, "wb", closefd=False))
        finally:
            os.close(descriptor)
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertEqual(approved.read_bytes(), b"approved")

    def test_real_subprocess_pipes_are_byte_channels_without_media_grants(self):
        with self.scope(write_access.review_targets([])):
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                output, error = process.communicate(b"owned byte channel", timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        self.assertEqual((process.returncode, output, error), (0, b"owned byte channel", b""))

    def test_subprocess_devnull_is_not_a_disk_write_grant(self):
        with self.scope(write_access.review_targets([])):
            result = subprocess.run(
                [sys.executable, "-I", "-c", "pass"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
                check=True,
            )
            self.refused(lambda: (self.other / "no").write_bytes(b"no"))
        self.assertEqual((result.stdout, result.stderr), (b"", b""))

    def test_sqlite_storage_is_explicit_and_uri_paths_are_checked(self):
        with self.scope():
            with closing(sqlite3.connect(str(self.output / "okay.sqlite"))) as database, database:
                database.execute("CREATE TABLE example(id)")
            self.refused(lambda: sqlite3.connect(str(self.other / "no.sqlite")))
            self.refused(
                lambda: sqlite3.connect((self.other / "no.sqlite").as_uri() + "?mode=rwc", uri=True)
            )
            self.refused(lambda: sqlite3.connect(""))
            with closing(sqlite3.connect(":memory:")) as database, database:
                database.execute("CREATE TABLE example(id)")
        self.assertEqual(list(self.other.iterdir()), [])

    def test_updating_a_journal_neither_creates_it_nor_changes_its_target(self):
        path = self.output / "events #%20.sqlite"
        other = self.other / "events.sqlite"
        with closing(sqlite3.connect(other)):
            pass
        with self.scope():
            with self.assertRaises(sqlite3.OperationalError):
                write_access.connect_existing(path)
            self.assertFalse(path.exists())
            self.refused(lambda: write_access.connect_existing(other))
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE events(id)")
            with closing(write_access.connect_existing(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 0)
        self.assertEqual(list(self.output.iterdir()), [path])

    def test_immutable_sqlite_reader_needs_no_write_target(self):
        path = self.other / "readonly.sqlite"
        with closing(sqlite3.connect(str(path))) as database, database:
            database.execute("CREATE TABLE example(id)")
        with self.scope():
            with closing(write_access.connect_immutable(path)) as database:
                self.assertEqual(database.execute("SELECT count(*) FROM example").fetchone()[0], 0)
        self.assertEqual([p.name for p in self.other.iterdir()], ["readonly.sqlite"])

    def test_immutable_reader_refuses_nonempty_journals_before_connect(self):
        path = self.other / "readonly.sqlite"
        with closing(sqlite3.connect(str(path))) as database, database:
            database.execute("CREATE TABLE example(id)")
        for ending in ("-wal", "-journal"):
            journal = Path(str(path) + ending)
            journal.write_bytes(b"retained uncommitted evidence")
            try:
                with self.scope(), mock.patch.object(write_access.sqlite3, "connect") as connect:
                    with self.assertRaises(Problem) as caught:
                        write_access.connect_immutable(path)
                    self.assertEqual(caught.exception.code, "LIVE_DATABASE")
                    connect.assert_not_called()
            finally:
                journal.unlink()

    def test_immutable_uri_wrapper_cannot_skip_the_live_journal_guard(self):
        path = self.other / "readonly.sqlite"
        with closing(sqlite3.connect(str(path))) as database, database:
            database.execute("CREATE TABLE example(id)")
        Path(str(path) + "-wal").write_bytes(b"uncheckpointed data")
        with self.scope(), self.assertRaises(Problem) as caught:
            write_access.connect_uri(path.as_uri() + "?mode=ro&immutable=1")
        self.assertEqual(caught.exception.code, "LIVE_DATABASE")

    def test_immutable_reader_rechecks_for_new_journal_after_connect(self):
        path = self.other / "readonly.sqlite"
        with closing(sqlite3.connect(str(path))) as database, database:
            database.execute("CREATE TABLE example(id)")
        original = write_access._quiescent_database
        observations = []

        def observed(value):
            observations.append(value)
            if len(observations) == 2:
                raise Problem("LIVE_DATABASE", "model newly active writer")
            return original(value)

        with self.scope(), mock.patch.object(
            write_access, "_quiescent_database", side_effect=observed
        ):
            with self.assertRaises(Problem) as caught:
                write_access.connect_immutable(path)
            self.assertEqual(caught.exception.code, "LIVE_DATABASE")
        self.assertEqual(len(observations), 2)

    def test_sqlite_uri_query_text_does_not_authorize_a_literal_filename(self):
        current = Path.cwd()
        try:
            os.chdir(self.other)
            with self.scope():
                for uri in (
                    "file:literal.sqlite?mode=ro&immutable=1",
                    "file:literal.sqlite?mode=memory",
                ):
                    with self.subTest(uri=uri):
                        self.refused(lambda: sqlite3.connect(uri, uri=False))
        finally:
            os.chdir(current)
        self.assertEqual(list(self.other.iterdir()), [])

    def test_forced_sqlite_uri_does_not_grant_unapproved_mutations(self):
        with self.scope():
            self.refused(
                lambda: write_access.connect_uri((self.other / "no.sqlite").as_uri() + "?mode=rwc")
            )
            self.refused(lambda: write_access.connect_uri("file::memory:", uri=False))
        self.assertEqual(list(self.other.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "Descriptor-relative APIs are POSIX-only")
    def test_descriptor_relative_mutations_keep_the_selected_directory(self):
        directory = os.open(self.output, os.O_RDONLY | os.O_DIRECTORY)
        outside = os.open(self.other, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with self.scope():
                os.mkdir("child", dir_fd=directory)
                self.refused(lambda: os.mkdir("no", dir_fd=outside))
                with write_access.descriptor_scope(directory):
                    fd = os.open(
                        "yes", os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600, dir_fd=directory
                    )
                    os.close(fd)
                self.refused(lambda: write_access.descriptor_scope(outside).__enter__())
        finally:
            os.close(directory)
            os.close(outside)
        self.assertTrue((self.output / "yes").exists())
        self.assertEqual(list(self.other.iterdir()), [])

    @unittest.skipUnless(
        ltfs_publication.capabilities()["available"], "Linux descriptor-relative LTFS model"
    )
    def test_ltfs_relative_writers_retain_scope_and_refuse_foreign_descriptors(self):
        directory = os.open(self.output, os.O_RDONLY | os.O_DIRECTORY)
        outside = os.open(self.other, os.O_RDONLY | os.O_DIRECTORY)
        try:
            with self.scope():
                ltfs_publication._exclusive_bytes(directory, "owned", b"record")
                self.refused(lambda: ltfs_publication._exclusive_bytes(outside, "no", b"no"))
            unapproved = os.open(self.other / "original", os.O_WRONLY | os.O_CREAT, 0o600)
            try:
                with self.scope():
                    self.refused(lambda: ltfs_publication._write_all(unapproved, b"no"))
            finally:
                os.close(unapproved)
        finally:
            os.close(directory)
            os.close(outside)
        self.assertEqual((self.output / "owned").read_bytes(), b"record")
        self.assertEqual((self.other / "original").read_bytes(), b"")

    def test_mount_replacement_model_is_rejected_before_mutation(self):
        original = write_access._light_filesystem

        def changed(path, target):
            if Path(path) == self.output:
                raise Problem("WRITE_ACCESS_REQUIRED", "model replaced mount")
            return original(path, target)

        with self.scope(), mock.patch.object(
            write_access, "_light_filesystem", side_effect=changed
        ):
            self.refused(lambda: (self.output / "no").write_bytes(b"no"))
        self.assertEqual(list(self.output.iterdir()), [])

    def test_scratch_control_grant_does_not_grant_other_roles(self):
        scratch = write_access.review_targets([{"path": str(self.other), "role": "scratch"}])
        with self.scope(control=scratch), recovery.scratch_scope(self.other):
            with recovery.temporary_file() as stream:
                stream.write(b"owned scratch")
        self.refused(lambda: self.scope(control=self.review()).__enter__())


class ExportSourceBoundaryTests(Fixture):
    def test_rejected_workspace_export_creates_no_source_directories(self):
        self.file("original")
        self.scan()
        self.assert_problem(
            "WRITE_TARGET_OVERLAP",
            "preflight_export",
            {"output": str(self.source / "new" / "evidence.zip")},
        )
        self.assertFalse((self.source / "new").exists())

    def test_rejected_inventory_export_creates_no_source_directories(self):
        self.file("original")
        snapshot = self.scan()["snapshot_id"]
        self.assert_problem(
            "WRITE_TARGET_OVERLAP",
            "preflight_export_inventory",
            {"snapshot_id": snapshot, "output": str(self.source / "new" / "inventory.gz")},
        )
        self.assertFalse((self.source / "new").exists())

    def test_offline_source_is_not_recreated_by_either_export(self):
        self.file("original")
        snapshot = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline-source")
        for action, options in (("export", {}), ("export_inventory", {"snapshot_id": snapshot})):
            self.assert_problem(
                "WRITE_TARGET_OVERLAP",
                "preflight_" + action,
                {**options, "output": str(self.source / "new" / "export")},
            )
            self.assertFalse(self.source.exists())

    def test_direct_export_guards_precede_every_mkdir(self):
        self.file("original")
        snapshot = self.scan()["snapshot_id"]
        review = write_access.review_targets([{"path": str(self.workspace), "role": "workspace"}])
        with write_access.authorized_scope(review, review["approval"]), Store(
            self.workspace
        ) as store:
            with mock.patch.object(
                Path, "mkdir", side_effect=AssertionError("mkdir before source validation")
            ):
                for function in (
                    lambda: evidence.export_workspace(
                        store, self.source / "new" / "evidence.zip", Progress()
                    ),
                    lambda: evidence.export_inventory(
                        store, snapshot, self.source / "new" / "inventory.gz", Progress()
                    ),
                ):
                    with self.assertRaises(Problem) as caught:
                        function()
                    self.assertEqual(caught.exception.code, "EXPORT_SOURCE")
        self.assertFalse((self.source / "new").exists())

    def test_direct_exports_preserve_absent_source_roots(self):
        self.file("original")
        snapshot = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline-source")
        review = write_access.review_targets([{"path": str(self.workspace), "role": "workspace"}])
        with write_access.authorized_scope(review, review["approval"]), Store(
            self.workspace
        ) as store:
            for function in (
                lambda: evidence.export_workspace(
                    store, self.source / "new" / "evidence.zip", Progress()
                ),
                lambda: evidence.export_inventory(
                    store, snapshot, self.source / "new" / "inventory.gz", Progress()
                ),
            ):
                with self.assertRaises(Problem) as caught:
                    function()
                self.assertEqual(caught.exception.code, "EXPORT_SOURCE")
        self.assertFalse(self.source.exists())

    def test_import_protected_root_check_precedes_parent_creation(self):
        package = self.base / "not-an-archive"
        package.write_bytes(b"invalid")
        with self.assertRaises(Problem) as caught:
            evidence.import_workspace(
                package,
                self.source / "new" / "workspace",
                Progress(),
                protected_roots=[self.source],
            )
        self.assertEqual(caught.exception.code, "IMPORT_SOURCE")
        self.assertFalse((self.source / "new").exists())
