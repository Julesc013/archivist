"""Portable stat contracts; native platform execution remains a CI gate."""

import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from archivist import write_access
from archivist.application import Application
from archivist.util import Problem


class PortableWriteIdentityTests(unittest.TestCase):
    def test_workspace_approval_accepts_stat_without_posix_special_device_number(self):
        original = Path.lstat

        def ordinary_stat(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            return SimpleNamespace(
                **{
                    key: getattr(value, key)
                    for key in dir(value)
                    if key.startswith("st_") and key != "st_rdev"
                }
            )

        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder) / "workspace"
            with mock.patch.object(Path, "lstat", ordinary_stat):
                review = Application.review_workspace(workspace)
                Application(workspace, workspace_approval=review["approval"])
                self.assertIsNone(write_access._node(workspace)["rdev"])
                self.assertTrue((workspace / "workspace.sqlite").is_file())

    def test_device_without_native_number_cannot_acquire_tape_write_role(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "unidentified-device"
            target.touch()
            unidentified = {
                "device": "1",
                "inode": "2",
                "type": stat.S_IFCHR,
                "rdev": None,
            }
            with mock.patch.object(write_access, "_node", return_value=unidentified):
                with self.assertRaisesRegex(Problem, "native device number"):
                    write_access.review_targets(
                        [{"path": str(target), "role": "tape-write", "kind": "device"}]
                    )


if __name__ == "__main__":
    unittest.main()
