"""Windows path/descriptor timestamp models preserve independent mutation guards."""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_core import Fixture
from archivist import recovery, foreign_archive


class NativeIdentityTests(Fixture):
    @contextlib.contextmanager
    def windows_stat_model(self, path):
        original = path.stat()
        real_stat, real_lstat, real_fstat = Path.stat, Path.lstat, os.fstat
        identity = (original.st_dev, original.st_ino)
        birthtime = original.st_ctime_ns - 1_000_000_000
        state = {"ctime": original.st_ctime_ns}

        def model(value, descriptor):
            if (value.st_dev, value.st_ino) != identity:
                return value
            fields = {key: getattr(value, key) for key in dir(value) if key.startswith("st_")}
            fields.update(
                st_ctime_ns=state["ctime"] if descriptor else birthtime,
                st_birthtime_ns=birthtime,
            )
            return SimpleNamespace(**fields)

        def path_stat(path, *args, **kwargs):
            return model(real_stat(path, *args, **kwargs), False)

        def path_lstat(path, *args, **kwargs):
            return model(real_lstat(path, *args, **kwargs), False)

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(
                    recovery, "sys", SimpleNamespace(platform="win32", exc_info=sys.exc_info)
                )
            )
            stack.enter_context(mock.patch.object(Path, "stat", path_stat))
            # Python 3.14 lstat calls os.lstat directly instead of Path.stat.
            stack.enter_context(mock.patch.object(Path, "lstat", path_lstat))
            stack.enter_context(
                mock.patch.object(recovery.os, "fstat", lambda fd: model(real_fstat(fd), True))
            )
            yield state

    def test_windows_stat_model_covers_lstat_without_stat_delegation(self):
        path = self.file("modeled.bin", b"ordinary")

        def direct_lstat(path):
            return os.lstat(path)

        with mock.patch.object(Path, "lstat", direct_lstat), self.windows_stat_model(path):
            with path.open("rb") as stream:
                opened = os.fstat(stream.fileno())
                for observation in (path.stat(), path.lstat()):
                    self.assertEqual(observation.st_ctime_ns, opened.st_ctime_ns - 1_000_000_000)
                    self.assertEqual(observation.st_birthtime_ns, opened.st_birthtime_ns)
                    self.assertTrue(recovery._native_path_matches(observation, opened))

    def test_foreign_reader_compares_path_and_handle_with_their_own_clocks(self):
        import zipfile

        path = self.file("foreign.zip", b"")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("payload", b"content")
        with self.windows_stat_model(path) as state:
            result = foreign_archive.inspect(path, "zip", verify=True)
            self.assertEqual(result["bytes_hashed"], 7)

            def change(phase, *args):
                if phase == "Inspect archive":
                    state["ctime"] += 1

            with self.assertRaisesRegex(recovery.RecoveryError, "changed during inspection"):
                foreign_archive.inspect(path, "zip", progress=change)

    def test_native_owner_observation_accepts_distinct_windows_time_semantics(self):
        path = self.file("already-modified.bin", b"ordinary")
        with self.windows_stat_model(path), mock.patch.object(
            recovery, "_windows_data_streams", return_value=[]
        ):
            with recovery.native_owner(path) as descriptor:
                result = recovery.native_snapshot(path, descriptor, recovery.WINDOWS_PROFILE)
        self.assertEqual(result["streams"], [])

    def test_native_owner_observation_retains_descriptor_change_time_guard(self):
        path = self.file("changed.bin", b"ordinary")
        with self.windows_stat_model(path) as state:

            def mutate(_path):
                state["ctime"] += 1_000_000_000
                return []

            with mock.patch.object(recovery, "_windows_data_streams", side_effect=mutate):
                with recovery.native_owner(path) as descriptor:
                    with self.assertRaisesRegex(
                        recovery.RecoveryError, "changed during observation"
                    ):
                        recovery.native_snapshot(path, descriptor, recovery.WINDOWS_PROFILE)

    def test_native_object_accepts_distinct_windows_time_semantics(self):
        path = self.file("native-streams.bin", b"")
        receipt = {
            "native_streams": {
                "path": path.name,
                "bytes": 0,
                "sha256": hashlib.sha256(b"").hexdigest(),
            }
        }
        with self.windows_stat_model(path):
            reader = recovery.NativeStreamReader(self.source, receipt)
            try:
                reader.finish()
            finally:
                reader.close()

    def test_native_object_retains_descriptor_change_time_guard(self):
        path = self.file("native-streams.bin", b"")
        receipt = {
            "native_streams": {
                "path": path.name,
                "bytes": 0,
                "sha256": hashlib.sha256(b"").hexdigest(),
            }
        }
        with self.windows_stat_model(path) as state:
            reader = recovery.NativeStreamReader(self.source, receipt)
            try:
                state["ctime"] += 1_000_000_000
                with self.assertRaisesRegex(recovery.RecoveryError, "changed during verification"):
                    reader.finish()
            finally:
                reader.close()

    def test_path_matching_keeps_identity_type_size_mtime_and_birthtime(self):
        values = dict(
            st_dev=1,
            st_ino=2,
            st_mode=stat.S_IFREG | 0o600,
            st_size=7,
            st_mtime_ns=8,
            st_ctime_ns=9,
            st_birthtime_ns=4,
        )
        opened = SimpleNamespace(**values)
        path = {**values, "st_mode": stat.S_IFREG | 0o711, "st_ctime_ns": 4}
        with mock.patch.object(recovery, "sys", SimpleNamespace(platform="win32")):
            self.assertTrue(recovery._native_path_matches(SimpleNamespace(**path), opened))
            for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_birthtime_ns"):
                with self.subTest(field=field):
                    self.assertFalse(
                        recovery._native_path_matches(
                            SimpleNamespace(**{**path, field: path[field] + 1}), opened
                        )
                    )
            self.assertFalse(
                recovery._native_path_matches(
                    SimpleNamespace(**{**path, "st_mode": stat.S_IFDIR | 0o700}), opened
                )
            )
        with mock.patch.object(recovery, "sys", SimpleNamespace(platform="linux")):
            self.assertFalse(
                recovery._native_path_matches(
                    SimpleNamespace(**{**values, "st_ctime_ns": 4}), opened
                )
            )
