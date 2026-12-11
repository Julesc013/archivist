"""The native Windows pathname/descriptor ctime distinction is modeled explicitly."""

import os
from types import SimpleNamespace
from unittest import mock

from archivist import intent_files
from archivist.util import Problem
from test_core import Fixture


class ControlFileIdentityTests(Fixture):
    def stat_model(self, path, *, mutate=False):
        original = path.stat()
        real_fstat = os.fstat
        calls = []

        def descriptor_stat(fd):
            value = real_fstat(fd)
            if (value.st_dev, value.st_ino) != (original.st_dev, original.st_ino):
                return value
            calls.append(fd)
            fields = {name: getattr(value, name) for name in dir(value) if name.startswith("st_")}
            # Match CPython's documented Windows path birth-time/handle change-time difference.
            fields["st_ctime_ns"] += 123456 + (1000 if mutate and len(calls) > 1 else 0)
            return SimpleNamespace(**fields)

        return descriptor_stat

    def test_windows_path_and_descriptor_ctime_difference_is_not_a_file_change(self):
        path = self.base / "control-file"
        path.write_bytes(b"preserved")
        with mock.patch.object(intent_files.sys, "platform", "win32"), mock.patch.object(
            intent_files.os, "fstat", side_effect=self.stat_model(path)
        ):
            self.assertEqual(intent_files.read_regular(path, 100), b"preserved")

    def test_descriptor_ctime_drift_still_refuses_on_windows(self):
        path = self.base / "control-file"
        path.write_bytes(b"preserved")
        with mock.patch.object(intent_files.sys, "platform", "win32"), mock.patch.object(
            intent_files.os, "fstat", side_effect=self.stat_model(path, mutate=True)
        ):
            with self.assertRaises(Problem) as caught:
                intent_files.read_regular(path, 100)
        self.assertEqual(caught.exception.code, "INTENT_FILE")
