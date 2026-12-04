"""Environment reporting must not launch unbounded optional platform probes."""

import contextlib
import io
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from archivist import application, compat, diagnostics, linux_tape, snapshot_ioctl
from scripts import benchmark_v2, fetch_qualification_tools, run_tests


class PlatformDescriptionTests(unittest.TestCase):
    @contextlib.contextmanager
    def forbidden_probes(self):
        with contextlib.ExitStack() as patches:
            for name in (
                "platform",
                "processor",
                "architecture",
                "uname",
                "system",
                "machine",
                "release",
            ):
                patches.enter_context(
                    mock.patch.object(
                        platform,
                        name,
                        side_effect=AssertionError("Optional platform probe: " + name),
                    )
                )
            patches.enter_context(
                mock.patch.object(
                    subprocess, "Popen", side_effect=AssertionError("External metadata process")
                )
            )
            yield

    def test_native_description_uses_no_optional_probe_or_child_process(self):
        with self.forbidden_probes():
            result = compat.platform_description()
        self.assertIn("Python {}-bit process".format(struct.calcsize("P") * 8), result)
        if sys.platform == "win32":
            self.assertTrue(result.startswith("Windows reported version "), result)
            self.assertIn("machine unknown", result)
        elif hasattr(os, "uname"):
            native = os.uname()
            self.assertTrue(result.startswith(native.sysname + " kernel " + native.release), result)
            self.assertIn("machine " + native.machine, result)

    def test_posix_kernel_and_machine_facts_do_not_infer_marketing_versions(self):
        for system, release, machine in (
            ("Darwin", "24.6.0", "arm64"),
            ("Darwin", "23.6.0", "x86_64"),
            ("Linux", "6.8.0-example", "aarch64"),
        ):
            observed = SimpleNamespace(sysname=system, release=release, machine=machine)
            with self.subTest(system=system, machine=machine), self.forbidden_probes():
                with mock.patch.object(compat, "sys", SimpleNamespace(platform="posix-model")):
                    with mock.patch.object(compat, "os", SimpleNamespace(uname=lambda: observed)):
                        result = compat.platform_description()
            self.assertTrue(result.startswith(system + " kernel " + release), result)
            self.assertIn("machine " + machine, result)
            self.assertNotIn("macOS", result)

    def test_windows_observed_version_and_process_width_are_distinct_from_host_architecture(self):
        observed = SimpleNamespace(major=6, minor=2, build=9200, platform_version=(10, 0, 20348))
        runtime = SimpleNamespace(platform="win32", getwindowsversion=lambda: observed)
        for width in (4, 8):
            with self.subTest(bytes=width), self.forbidden_probes():
                with mock.patch.object(compat, "sys", runtime), mock.patch.object(
                    compat.struct, "calcsize", return_value=width
                ), mock.patch.object(compat, "os", SimpleNamespace()):
                    result = compat.platform_description()
            self.assertEqual(
                result,
                "Windows reported version 10.0.20348; machine unknown; Python {}-bit process".format(
                    width * 8
                ),
            )

    def test_unavailable_native_metadata_remains_explicitly_unknown(self):
        for system in ("win32", "unobserved-posix"):
            for unavailable in ("missing", "error"):
                runtime = SimpleNamespace(platform=system)
                kernel = SimpleNamespace()
                if unavailable == "error":
                    unavailable_call = mock.Mock(side_effect=OSError("Metadata unavailable"))
                    if system == "win32":
                        runtime.getwindowsversion = unavailable_call
                    else:
                        kernel.uname = unavailable_call
                with self.subTest(system=system, unavailable=unavailable), self.forbidden_probes():
                    with mock.patch.object(compat, "sys", runtime), mock.patch.object(
                        compat, "os", kernel
                    ):
                        result = compat.platform_description()
                self.assertIn("unknown; machine unknown; Python ", result)
                self.assertTrue(result.startswith("Windows" if system == "win32" else system))

    def test_completed_suite_report_does_not_depend_on_external_metadata(self):
        class OwnedCase(unittest.TestCase):
            def test_pass(self):
                self.assertEqual(2 + 2, 4)

        suite = unittest.TestSuite([OwnedCase("test_pass")])
        with tempfile.TemporaryDirectory(prefix="archivist-platform-report-") as temporary:
            report = Path(temporary) / "result.json"
            with self.forbidden_probes(), contextlib.redirect_stderr(io.StringIO()):
                with mock.patch.object(
                    run_tests.unittest.defaultTestLoader, "discover", return_value=suite
                ), mock.patch.object(
                    run_tests.sys, "argv", ["run_tests.py", "--quiet", "--json-out", str(report)]
                ):
                    self.assertEqual(run_tests.main(), 0)
            data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(
            (data["run"], data["passed"], data["failed"], data["errors"]), (1, 1, 0, 0)
        )
        self.assertEqual(data["tests"][0]["status"], "PASS")
        self.assertEqual(data["platform"], compat.platform_description())

    def test_doctor_keeps_working_without_optional_platform_commands(self):
        with tempfile.TemporaryDirectory(prefix="archivist-platform-doctor-") as temporary:
            workspace = Path(temporary) / "not-created"
            with self.forbidden_probes(), mock.patch.object(
                application.shutil, "which", return_value=None
            ):
                report = application.diagnose_runtime(workspace)
            self.assertFalse(workspace.exists())
        self.assertEqual(report["platform"], compat.platform_description())
        self.assertTrue(report["runtime"]["compatible"])

    def test_benchmark_unknown_cpu_does_not_launch_a_processor_probe(self):
        for content in ("processor : 0\n", "model name : Observed fixture CPU\n"):
            with self.subTest(cpuinfo=content), self.forbidden_probes():
                with mock.patch.object(
                    benchmark_v2.Path, "read_text", return_value=content
                ), mock.patch.object(
                    benchmark_v2, "filesystem_facts", return_value={"scope": "owned fixture"}
                ), mock.patch.object(benchmark_v2.sys, "path", list(sys.path)):
                    report = benchmark_v2.environment(Path("owned-fixture"))
            self.assertEqual(
                report["cpu_model_reported"],
                "Observed fixture CPU" if content.startswith("model name") else None,
            )
            self.assertEqual(report["platform"], compat.platform_description())

    def test_support_report_runtime_uses_no_legacy_uname_subprocess(self):
        with self.forbidden_probes():
            report = diagnostics._runtime(False)
        self.assertEqual(
            report["python_implementation"],
            {"cpython": "CPython", "pypy": "PyPy"}.get(sys.implementation.name, "other"),
        )
        self.assertTrue(report["compatible"])

    def test_unavailable_uname_refuses_native_abi_capabilities(self):
        with self.forbidden_probes(), mock.patch.object(
            os, "uname", side_effect=OSError("Kernel metadata unavailable"), create=True
        ):
            snapshot = snapshot_ioctl.capabilities()
            self.assertFalse(snapshot["available"])
            self.assertEqual(snapshot["machine"], "unknown")
            self.assertEqual(snapshot["kernel_release"], "unknown")
            self.assertFalse(linux_tape.abi_supported())

    def test_windows_tool_selection_uses_observed_environment_without_probes(self):
        with tempfile.TemporaryDirectory(prefix="archivist-platform-tool-") as temporary:
            output = Path(temporary).resolve() / "tools"
            with self.forbidden_probes(), mock.patch.object(
                fetch_qualification_tools, "sys", SimpleNamespace(platform="win32")
            ), mock.patch.dict(
                os.environ,
                {"PROCESSOR_ARCHITEW6432": "AMD64", "PROCESSOR_ARCHITECTURE": "x86"},
                clear=True,
            ), mock.patch.object(
                fetch_qualification_tools.urllib.request,
                "urlopen",
                side_effect=OSError("Owned download boundary"),
            ) as download:
                with self.assertRaisesRegex(OSError, "Owned download boundary"):
                    fetch_qualification_tools.fetch("par2", output)
            self.assertTrue(download.call_args.args[0].full_url.endswith("-win-x64.zip"))
            self.assertEqual(list(output.iterdir()), [])

    def test_unknown_tool_architecture_refuses_before_download_or_directory_creation(self):
        with tempfile.TemporaryDirectory(prefix="archivist-platform-unknown-") as temporary:
            output = Path(temporary).resolve() / "not-created"
            with self.forbidden_probes(), mock.patch.object(
                fetch_qualification_tools, "sys", SimpleNamespace(platform="win32")
            ), mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
                fetch_qualification_tools.urllib.request, "urlopen"
            ) as download:
                with self.assertRaisesRegex(ValueError, "No automatic pinned-tool selection"):
                    fetch_qualification_tools.fetch("par2", output)
            download.assert_not_called()
            self.assertFalse(output.exists())

    @unittest.skipUnless(os.name == "posix", "Owned POSIX temporary-directory symlink fixture")
    def test_owned_temporary_alias_is_canonicalized_without_weakening_download_guard(self):
        with tempfile.TemporaryDirectory(prefix="archivist-platform-alias-") as temporary:
            root = Path(temporary).resolve()
            physical, alias = root / "physical", root / "alias"
            physical.mkdir()
            alias.symlink_to(physical, target_is_directory=True)
            raw_output = alias / "not-created"
            with self.forbidden_probes(), mock.patch.object(
                fetch_qualification_tools.urllib.request, "urlopen"
            ) as download:
                with self.assertRaisesRegex(ValueError, "Tool output must not traverse a link"):
                    fetch_qualification_tools.fetch("par2", raw_output, variant="win-x64")
            download.assert_not_called()
            self.assertFalse((physical / "not-created").exists())

            # Exercise the actual fixtures through an owned alias, as on hosts
            # whose default temporary directory has a /var symlink ancestor.
            with mock.patch.object(tempfile, "tempdir", str(alias)):
                self.test_windows_tool_selection_uses_observed_environment_without_probes()
                self.test_unknown_tool_architecture_refuses_before_download_or_directory_creation()
            self.assertEqual(list(physical.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
