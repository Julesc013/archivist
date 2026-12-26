"""Ordinary restore sizing is shared by the application and copied reader."""

from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import patch

from approval_helpers import reviewed_restore
from test_core import Fixture
import test_recovery_v2
from archivist import recovery
from archivist.util import Problem


class RestoreBudget(Fixture):
    bundle = test_recovery_v2.RecoveryV2Tests.bundle
    tar_bytes = test_recovery_v2.RecoveryV2Tests.tar_bytes
    reseal = test_recovery_v2.RecoveryV2Tests.reseal

    def test_small_restore_exact_fit_and_one_byte_short(self):
        root = self.bundle()
        target = self.base / "out"
        args = {"bundle": str(root), "output": str(target)}
        usage = shutil.disk_usage(self.base)
        with patch.object(recovery, "allocation_unit", return_value=(4096, "test volume")):
            review = self.app.call("preflight_restore", args)
            budget = review["capacity"]
            self.assertEqual(budget["known_logical_bytes"], 1)
            self.assertEqual(budget["expanded_allocation_bytes"], 4096)
            self.assertEqual(budget["required_now_bytes"], 4 * 4096)
            needed = budget["required_now_bytes"]
            with patch.object(shutil, "disk_usage", return_value=usage._replace(free=needed - 1)):
                with self.assertRaises(Problem) as caught:
                    self.app.call("preflight_restore", args)
                self.assertEqual(caught.exception.code, "RESTORE_SPACE")
                self.assertEqual(caught.exception.detail["capacity"]["required_now_bytes"], needed)
                with self.assertRaisesRegex(recovery.RecoveryError, "Insufficient restore space"):
                    reviewed_restore(root, target)
            self.assertFalse(target.exists())
            with patch.object(shutil, "disk_usage", return_value=usage._replace(free=needed)):
                exact = self.app.call("preflight_restore", args)
                self.assertEqual(exact["approval"], review["approval"])
                result = reviewed_restore(root, target)
                self.assertEqual(result["capacity"], exact["capacity"])
                self.assertEqual((target / "safe.txt").read_bytes(), b"x")

    def test_rechecks_after_storage_probe_before_publication_or_decoding(self):
        root = self.bundle()
        target = self.base / "out"
        available = shutil.disk_usage(self.base)
        probe = recovery.probe_storage

        def shrink(*args, **kwargs):
            nonlocal available
            report = probe(*args, **kwargs)
            available = available._replace(free=0)
            return report

        with patch.object(recovery, "probe_storage", shrink), patch.object(
            shutil, "disk_usage", side_effect=lambda _: available
        ), patch.object(recovery, "verify_package", side_effect=AssertionError("early decode")):
            with self.assertRaisesRegex(recovery.RecoveryError, "space after storage checks"):
                reviewed_restore(root, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.base.glob(".out.partial-*")))

    def test_round_each_file_once_and_include_implicit_parents(self):
        with recovery.temporary_database() as db:
            recovery.create_path_table(db)
            for name, size in (("a", None), ("a/zero", 0), ("a/x", 1), ("a/y", 520), ("z", 521)):
                db.execute(
                    "INSERT INTO paths(path,kind,explicit,size) VALUES(?,?,?,?)",
                    (name, "directory" if size is None else "file", int(size is not None), size),
                )
            with patch.object(
                recovery.os, "statvfs", create=True, return_value=SimpleNamespace(f_frsize=520)
            ):
                _, cost = recovery.restore_budget(
                    db, recovery.RestoreAllocation(self.base / "out", "discard")
                )
            self.assertEqual(cost["directories"], 2)
            self.assertEqual(cost["files"], 4)
            self.assertEqual(cost["allocation_unit_bytes"], 520)
            self.assertEqual(cost["known_logical_bytes"], 1042)
            self.assertEqual(cost["expanded_allocation_bytes"], 4 * 520)
            self.assertEqual(cost["largest_file_bytes"], 521)
            self.assertEqual(cost["required_now_bytes"], 8 * 520)

    def test_unknown_units_and_wide_totals(self):
        with patch.object(recovery.os, "statvfs", create=True, side_effect=OSError("unavailable")):
            unit, basis = recovery.allocation_unit(Path("."))
        self.assertEqual(unit, 4096)
        self.assertIn("estimate", basis)
        count = 32769

        class Rows:
            def execute(self, _):
                return (("x" + str(i), "file", recovery.MAX_BYTES) for i in range(count))

        _, cost = recovery.restore_budget(
            Rows(), recovery.RestoreAllocation(self.base / "out", "discard")
        )
        self.assertEqual(cost["known_logical_bytes"], count * recovery.MAX_BYTES)
        self.assertGreater(cost["required_now_bytes"], 2**63)
