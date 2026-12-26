"""Portable/native collection models; actual API coverage lives in host fixtures."""

import contextlib
import hashlib
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
import test_collection_restore
from test_native_capture import NativeCaptureModel
from archivist import recovery
from archivist.progress import Progress
from archivist.util import Problem, json_read


class NativeOutputModel:
    """Named streams backed by separate test files; not a native filesystem claim.

    The adapter/model substitutions are explicit. Actual native CI uses the real
    identity comparison and native APIs; these tests target interruption protocol.
    """

    def __init__(self, storage):
        self.storage = storage
        self.storage.mkdir()
        self.streams = {}

    def key(self, owner):
        value = Path(owner).stat()
        return str(value.st_dev) + "-" + str(value.st_ino)

    def path(self, owner, descriptor, profile):
        key = self.key(owner)
        directory = self.storage / key
        directory.mkdir(exist_ok=True)
        path = directory / hashlib.sha256(descriptor["name"].encode()).hexdigest()
        self.streams.setdefault(key, {})[descriptor["name"]] = path
        return str(path)

    def snapshot(self, owner, descriptor, profile):
        return {
            "profile": profile,
            "basis": "build-observed",
            "attributes": {},
            "excluded": [],
            "streams": [
                {"kind": "alternate-data", "name": name, "size": path.stat().st_size}
                for name, path in sorted(self.streams.get(self.key(owner), {}).items())
                if path.exists()
            ],
        }

    def __enter__(self):
        self.stack = contextlib.ExitStack()
        unlink = Path.unlink
        # Probe cleanup deletes owners before recovery allocates new ones.
        # Separate model stream files must not outlive that deletion: real
        # native streams cannot attach themselves to a later recycled inode.
        for operation in ("unlink", "rmdir"):
            original = getattr(Path, operation)

            def remove(path, *args, _original=original, **kwargs):
                try:
                    key = self.key(path)
                except FileNotFoundError:
                    key = None
                result = _original(path, *args, **kwargs)
                if key is not None:
                    for stream in self.streams.pop(key, {}).values():
                        if stream.exists():
                            unlink(stream)
                return result

            self.stack.enter_context(mock.patch.object(Path, operation, remove))
        self.stack.enter_context(mock.patch.object(recovery, "require_native_host"))
        self.stack.enter_context(mock.patch.object(recovery, "native_snapshot", self.snapshot))
        self.stack.enter_context(mock.patch.object(recovery, "native_stream_path", self.path))
        self.stack.enter_context(
            mock.patch.object(recovery, "native_stream_owner_matches", return_value=True)
        )
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)


class NativeCollectionTests(Fixture):
    run_restore = test_collection_restore.CollectionRestoreTests.run_restore

    def test_model_deleted_owner_does_not_leave_streams_on_reused_inode(self):
        # FAT and POSIX allocators may recycle file identifiers. Native ADS
        # disappear with their owner; the separately stored model must do so too.
        owner = self.base / "probe-directory"
        owner.mkdir()
        descriptor = {"name": "probe", "kind": "alternate-data"}
        with NativeOutputModel(self.base / "native-model") as model:
            with mock.patch.object(model, "key", return_value="recycled-id"):
                Path(model.path(owner, descriptor, recovery.WINDOWS_PROFILE)).write_bytes(b"probe")
                owner.rmdir()
                owner.mkdir()
                self.assertEqual(
                    model.snapshot(owner, None, recovery.WINDOWS_PROFILE)["streams"], []
                )
                self.assertFalse(
                    Path(model.path(owner, descriptor, recovery.WINDOWS_PROFILE)).exists()
                )

    def prepare_native_sets(self):
        bodies = {
            "source/A/one.txt": {"details": b"file native bytes"},
            "source/A": {"directory": b"D" * (2 * recovery.CHUNK + 7)},
            "second-source/two.txt": {"other": b"second native bytes"},
        }
        original = self.app.call

        def native_build(action, arguments=None, progress=None):
            if action in ("preflight_build", "build"):
                arguments = {**arguments, "preservation": recovery.WINDOWS_PROFILE}
            return original(action, arguments, progress)

        with NativeCaptureModel(self.base, recovery.WINDOWS_PROFILE, bodies), mock.patch.object(
            self.app, "call", native_build
        ):
            test_collection_restore.CollectionRestoreTests.prepare_sets(self)

    def assert_exports(self, root, archive_sets):
        for archive in archive_sets:
            index = json_read(archive / "ARCHIVE.json")
            for ref in index["packages"]:
                receipt = json_read(archive / ref["receipt"])
                for row in recovery.manifest_rows(archive / receipt["manifest"]):
                    recovery.verify_native_output(
                        root.joinpath(*recovery.parts(row["name"])), row, "portable", root
                    )

    def test_allocate_partial_native_sets_with_both_originals_offline(self):
        self.prepare_native_sets()
        plan = json_read(self.sets[0] / "ARCHIVE.json")["plan_id"]
        self.source.rename(self.base / "offline-source")
        self.second.rename(self.base / "offline-second")
        args = {"plan_id": plan, "media": [{"id": "copy", "capacity": 64 << 20}]}
        result = self.app.call("freeze_allocation", dict(args, collection=True))
        self.assertEqual(result["unallocated"], [])
        groups = result["media"][0]["copy_groups"]
        self.assertEqual({g["bundle"] for g in groups}, set(map(str, self.sets)))
        self.assertTrue(all(g["copy_ready"] for g in groups))
        self.sets[0].rename(self.base / "offline-set")
        partial = self.app.call("collection_allocate", args)
        self.assertTrue(partial["unallocated"])
        self.assertEqual(partial["unallocated"], partial["unbuilt_or_unavailable"])
        self.assertEqual(partial["source_roots"], [str(self.sets[1])])

    def test_selected_native_copy_uses_only_its_set_and_required_directories(self):
        self.prepare_native_sets()
        plan = self.plan_record["id"]
        self.source.rename(self.base / "offline-source")
        self.second.rename(self.base / "offline-second")
        recorded = self.app.call("packages", {"plan_id": plan})["packages"]
        payload = {p["id"] for p in recorded if p["kind"] == "data"}
        for root in self.sets:
            members = {r["package_id"] for r in json_read(root / "ARCHIVE.json")["packages"]}
            args = dict(
                plan_id=plan,
                media=[{"id": "copy", "capacity": 64 << 20}],
                bundle=str(root),
                packages=sorted(payload & members),
            )
            result = self.app.call("freeze_allocation", args)
            self.assertEqual(result["measurement"]["basis"], "measured")
            self.assertEqual(result["measurement"]["measured_packages"], len(members))
            self.assertEqual(result["measurement"]["estimated_packages"], 0)
            (medium,) = result["media"]
            self.assertTrue(medium["copy_ready"])
            self.assertEqual(set(medium["packages"]), members)

    def test_portable_collection_continues_with_first_archive_and_sources_offline(self):
        self.prepare_native_sets()
        waiting, first = self.run_restore([self.sets[0]], native_metadata="portable")
        self.assertEqual(waiting["state"], "WAITING_MEDIA")
        self.assertGreater(first["capacity"]["known_native_stream_bytes"], 2 * recovery.CHUNK)
        detached = self.base / "offline-first"
        self.sets[0].rename(detached)
        self.source.rename(self.base / "offline-source")
        self.second.rename(self.base / "offline-second")
        result, review = self.run_restore([self.sets[1]], session=waiting["session"])
        self.assertEqual(review["native_metadata"], "portable")
        self.assertGreater(
            review["capacity"]["verified_reusable_native_stream_bytes"], 2 * recovery.CHUNK
        )
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertFalse(result["native_metadata_applied"])
        self.assertEqual(result["native_metadata_representation"], "PORTABLE_EXPORT")
        self.assert_exports(self.output, [detached, self.sets[1]])
        result, _ = self.run_restore([], session=result["session"])
        self.assertEqual(result["state"], "RESTORED_VERIFIED")

    def test_portable_policy_is_bound_and_cannot_change_on_continuation(self):
        self.prepare_native_sets()
        waiting, _ = self.run_restore([self.sets[0]], native_metadata="portable")
        with self.assertRaises(Problem) as caught:
            self.run_restore([self.sets[1]], session=waiting["session"], native_metadata="discard")
        self.assertEqual(caught.exception.code, "RESTORE_SESSION_IDENTITY")
        self.assertFalse(self.output.exists())

    def test_portable_changed_export_is_refused_with_archive_offline(self):
        self.prepare_native_sets()
        waiting, _ = self.run_restore([self.sets[0]], native_metadata="portable")
        data = Path(waiting["session"]) / "data"
        stream = next(data.glob(recovery.NATIVE_EXPORT_ROOT + "/*/stream-*.bin"))
        stream.write_bytes(b"changed" * 20)
        self.sets[0].rename(self.base / "offline")
        with self.assertRaisesRegex(recovery.RecoveryError, "Portable native metadata"):
            self.run_restore([self.sets[1]], session=waiting["session"])
        self.assertFalse(self.output.exists())
        self.assertEqual(stream.read_bytes(), b"changed" * 20)

    def test_native_directory_prefix_resumes_only_with_owned_intent(self):
        self.prepare_native_sets()
        interrupted = []
        progress = Progress()
        actual = recovery.pulse

        def stop(callback, phase, done, total, path=""):
            if (
                phase == "Read native streams"
                and total > recovery.CHUNK
                and done >= recovery.CHUNK
                and not interrupted
            ):
                interrupted.append(True)
                raise RuntimeError("stop native directory")
            return actual(callback, phase, done, total, path)

        with NativeOutputModel(self.workspace / "native-model"):
            with mock.patch.object(recovery, "pulse", stop):
                with self.assertRaisesRegex(RuntimeError, "stop native directory"):
                    self.run_restore(native_metadata="native", progress=progress)
            self.assertTrue(interrupted)
            self.assertFalse(self.output.exists())
            sessions = list(self.base.glob(".restored.archivist-restore-*"))
            self.assertEqual(len(sessions), 1)
            self.assertTrue(list((sessions[0] / "work").glob("native-*.json")))
            result, _ = self.run_restore(session=sessions[0], native_metadata="native")
            self.assertEqual(result["state"], "RESTORED_VERIFIED")
            self.assertTrue(result["native_metadata_applied"])
            self.assertTrue(list((sessions[0] / "work").glob("native-*.complete.json")))

    def test_native_changed_partial_prefix_is_retained_and_refused(self):
        self.prepare_native_sets()
        actual = recovery.pulse

        def stop(callback, phase, done, total, path=""):
            if phase == "Read native streams" and total > recovery.CHUNK and done >= recovery.CHUNK:
                raise RuntimeError("stop native directory")
            return actual(callback, phase, done, total, path)

        with NativeOutputModel(self.workspace / "native-model") as model:
            with mock.patch.object(recovery, "pulse", stop):
                with self.assertRaisesRegex(RuntimeError, "stop native directory"):
                    self.run_restore(native_metadata="native")
            target = next(
                path
                for streams in model.streams.values()
                for name, path in streams.items()
                if name == "directory" and path.exists()
            )
            size = target.stat().st_size
            self.assertGreater(size, 0)
            with target.open("r+b") as stream:
                stream.write(b"X")
            with self.assertRaisesRegex(recovery.RecoveryError, "prefix differs"):
                self.run_restore(native_metadata="native")
            self.assertEqual(target.stat().st_size, size)
            self.assertEqual(target.read_bytes()[:1], b"X")
            self.assertFalse(self.output.exists())

    def test_native_file_crash_before_publish_restarts_in_new_owned_temp(self):
        self.prepare_native_sets()
        actual = recovery.publish_new
        crashed = []

        def stop(source, destination):
            if source.name.startswith("member-") and not crashed:
                crashed.append(True)
                raise RuntimeError("stop before native file publish")
            return actual(source, destination)

        with NativeOutputModel(self.workspace / "native-model"):
            with mock.patch.object(recovery, "publish_new", stop):
                with self.assertRaisesRegex(RuntimeError, "stop before native file publish"):
                    self.run_restore(native_metadata="native")
            self.assertFalse(self.output.exists())
            result, _ = self.run_restore(native_metadata="native")
            self.assertEqual(result["state"], "RESTORED_VERIFIED")


if __name__ == "__main__":
    unittest.main()
