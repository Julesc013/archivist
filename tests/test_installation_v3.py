"""Private release management never owns the user's project or original media."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

from archivist import __version__, installation as setup
from archivist.util import Problem

ROOT = Path(__file__).resolve().parents[1]


class PortableResources(unittest.TestCase):
    def test_disk_sampling_uses_directory_entries_without_reopening_active_paths(self):
        from scripts.portable_resources import tree_bytes

        with TemporaryDirectory() as temp:
            root = Path(temp)
            stage = root / "archive-set"
            stage.mkdir()
            draft = stage / "ARCHIVE.html.kit-draft"
            draft.write_bytes(b"new")
            (root / "journal").write_bytes(b"control")
            with mock.patch.object(os, "stat", side_effect=AssertionError("extra path lookup")):
                self.assertEqual(tree_bytes(root), 10)
                draft.rename(stage / "ARCHIVE.html")
                self.assertEqual(tree_bytes(root), 10)
                self.assertEqual(tree_bytes(stage / "gone"), 0)

    def test_summary_separates_available_memory_from_each_measured_size(self):
        from scripts.portable_resources import summary

        mib = 1024 * 1024
        hosts = []
        for host, headroom in (("small", None), ("busy", 0), ("free", mib // 2)):
            trial = dict(
                recovery=dict(available_cpus=2, headroom_bytes=headroom),
                max_process_rss_bytes=3 * mib,
                max_tree_rss_bytes=4 * mib,
                desktop_after_review_rss_bytes=5 * mib,
                extracted_file_bytes=6 * mib,
                max_trial_file_bytes=7 * mib,
            )
            hosts.append(dict(host=host, portable_desktop=dict(resource_trial=trial)))
        output = summary(dict(source_commit="a" * 40, browser_usability_hosts=hosts))
        self.assertIn("a" * 40, output)
        self.assertIn("| small | 2 | unknown | 3.00 | 4.00 | 5.00 | 6.00 | 7.00 |", output)
        self.assertIn("| busy | 2 | 0.00 |", output)
        self.assertIn("| free | 2 | 0.50 |", output)


class Installation(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name).resolve()
        self.prefix = self.base / "new app"
        self.kit = self.base / "distribution"
        self.kit.mkdir()
        for name in setup.ROOT_FILES:
            shutil.copyfile(ROOT / name, self.kit / name)
        shutil.copytree(
            ROOT / "source", self.kit / "source", ignore=shutil.ignore_patterns("__pycache__")
        )

    def manage(self, action):
        return setup.manage(self.kit, self.prefix, action)

    def test_disposable_rehearsal_uses_only_the_kit_and_private_temporary_tree(self):
        script = self.kit / "scripts" / "installed_recovery.py"
        script.parent.mkdir()
        shutil.copyfile(ROOT / "scripts" / script.name, script)
        parent = self.base / "other working directory"
        parent.mkdir()
        existing = parent / "input"
        existing.write_bytes(b"untouched")
        scratch = self.base / "tmp"
        scratch.mkdir()
        env = dict(os.environ, ARCHIVIST_CONFIG_HOME=str(parent / "settings"))
        for name in ("TEMP", "TMP", "TMPDIR"):
            env[name] = str(scratch)
        command = [sys.executable, "-ISB", str(script)]
        refused = subprocess.run(
            command + [str(existing)], cwd=parent, env=env, capture_output=True
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"without arguments", refused.stderr)
        run = subprocess.run(command, cwd=parent, env=env, capture_output=True, timeout=100)
        self.assertEqual(run.returncode, 0, run.stderr)
        record = json.loads(run.stdout)
        self.assertEqual(record["version"], __version__)
        self.assertEqual(record["state"], "RESTORED_VERIFIED")
        self.assertEqual(record["copy_readbacks"], 2)
        self.assertGreaterEqual(record["available_cpus"], 1)
        self.assertIn("headroom_bytes", record)
        if record["headroom_bytes"] is not None:
            self.assertGreaterEqual(record["headroom_bytes"], 0)
        self.assertNotIn(str(parent), run.stdout.decode())
        self.assertEqual(
            record["operations"],
            ["scan", "plan", "build", "verify", "dest", "copy", "dest", "copy"],
        )
        self.assertEqual((record["selected_files"], record["files"]), (1, 3))
        self.assertTrue(record["scratch_empty"] and record["temporary_directory_removed"])
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertEqual(list(parent.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"untouched")

    def test_doctor_distinguishes_missing_optional_modules_before_install(self):
        from archivist import recovery

        with mock.patch.object(
            recovery, "wrapper_module", side_effect=recovery.RecoveryError("unavailable")
        ), mock.patch.object(shutil, "which", return_value=None):
            report = self.manage("doctor")
        self.assertEqual(report["python_modules"], {"lzma": False, "bz2": False})
        self.assertIn("7z LZMA2", report["provider_requirements"]["lzma"])
        self.assertIsNone(report["tools"][report["default_compression"]])
        self.assertFalse(self.prefix.exists())

    def test_cli_isolated_launch_upgrade_rollback_repair_and_uninstall(self):
        self.assertFalse(self.manage("doctor")["installed"])
        self.assertFalse(self.prefix.exists())
        command = [
            sys.executable,
            "-I",
            str(ROOT / "install.py"),
            "install",
            "--prefix",
            str(self.prefix),
            "--json",
        ]
        failed = subprocess.run(command, cwd=self.base, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse(self.prefix.exists())
        installed = json.loads(subprocess.check_output(command + ["--yes"], cwd=self.base))
        self.assertEqual(installed["version"], __version__)
        first = installed["active"]
        (self.base / "archivist.py").write_text("raise AssertionError('wrong code')")
        launch = (
            [installed["launcher"]]
            if os.name != "nt"
            else [sys.executable, "-I", str(self.prefix / "bin" / "archivist.py")]
        )
        self.assertEqual(
            subprocess.check_output(launch + ["--version"], cwd=self.base, text=True).strip(),
            installed["version"],
        )
        self.assertEqual(self.manage("validate")["active"], first)
        with self.assertRaises(Problem):
            self.manage("rollback")
        unrelated = self.prefix / "my work"
        unrelated.write_bytes(b"untouched")
        asset = "source/static/app.css"
        (self.kit / asset).write_bytes(b"/* replacement */")
        updated = self.manage("upgrade")
        self.assertNotEqual(first, updated["active"])
        self.assertEqual(self.manage("upgrade")["previous"], first)
        self.assertEqual(self.manage("rollback")["active"], first)
        with self.assertRaises(Problem):
            self.manage("repair")
        self.assertEqual(self.manage("rollback")["active"], updated["active"])
        target = self.prefix / "versions" / updated["active"] / asset
        target.write_bytes(b"damaged")
        with self.assertRaises(Problem):
            self.manage("validate")
        with self.assertRaises(Problem):
            self.manage("uninstall")
        (self.prefix / "bin" / "archivist.py").unlink()
        self.manage("repair")
        self.assertEqual(target.read_bytes(), (self.kit / asset).read_bytes())
        self.assertTrue(self.manage("doctor")["installed"])
        self.assertTrue(self.manage("uninstall")["preserved_other_files"])
        self.assertEqual(list(self.prefix.iterdir()), [unrelated])
        self.assertEqual(unrelated.read_bytes(), b"untouched")

    def test_failed_start_and_interruption_preserve_previous_pointer(self):
        original = self.manage("install")
        pointer = self.prefix / setup.STATE
        before = pointer.read_bytes()
        launcher = self.kit / "archivist.py"
        saved = launcher.read_bytes()
        launcher.write_bytes(b"raise SystemExit(2)")
        with self.assertRaises(Problem):
            self.manage("upgrade")
        self.assertEqual(pointer.read_bytes(), before)
        launcher.write_bytes(saved + b"\n")
        with mock.patch.object(setup, "atomic_json", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.manage("upgrade")
        self.assertEqual(pointer.read_bytes(), before)
        self.assertEqual(self.manage("validate")["active"], original["active"])
        self.assertEqual(self.manage("upgrade")["previous"], original["active"])
        self.assertFalse(self.manage("uninstall")["preserved_other_files"])
        self.assertFalse(self.prefix.exists())

    def test_never_adopt_foreign_directory_or_stage_modified_sealed_kit(self):
        self.prefix.mkdir()
        keep = self.prefix / "unrelated"
        keep.write_bytes(b"hello")
        for action in ("install", "upgrade", "rollback", "repair", "uninstall"):
            with self.subTest(action=action), self.assertRaises((Problem, OSError)):
                self.manage(action)
            self.assertEqual(list(self.prefix.iterdir()), [keep])
        self.prefix = self.base / "unused"
        (self.kit / "SHA256SUMS").write_text("0" * 64 + "  archivist.py\n")
        with self.assertRaises(Problem):
            self.manage("install")
        self.assertFalse(self.prefix.exists())

    def test_refuse_redirected_target_or_asset(self):
        other = self.base / "other"
        other.mkdir()
        try:
            self.prefix.symlink_to(other, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(Problem):
            self.manage("install")
        self.assertFalse(list(other.iterdir()))
        self.prefix.unlink()
        active = self.manage("install")["active"]
        asset = self.prefix / "versions" / active / "source/static/index.html"
        asset.unlink()
        external = other / "copy"
        external.write_bytes(b"unchanged")
        asset.symlink_to(external)
        for action in ("validate", "uninstall", "repair"):
            with self.assertRaises(Problem):
                self.manage(action)
        self.assertEqual(external.read_bytes(), b"unchanged")
