#!/usr/bin/env python3
"""Build/qualify wheel and sdist without installing anything into the checkout.

Building needs the declared setuptools/wheel tools already installed. Runtime
qualification installs the wheel with --no-index --no-deps into a disposable
venv, exercises its actual console script from an unrelated directory, and
restores using only the bundled reader and Python's standard library. No network
dependency installation, native-platform emulation or browser test is performed.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile
import tempfile
import venv
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_support import extract_plain_tar
from scripts.installed_recovery import (
    check,
    clean_environment,
    create_archive,
    execute,
    restore_archive,
    sha256,
)

ASSETS = ("acquisition.js", "app.css", "app.js", "bootstrap.js", "index.html")


def build_python_artifacts(root, output):
    output.mkdir(parents=True, exist_ok=True)
    check(
        not list(output.glob("*.whl")) and not list(output.glob("*.tar.gz")),
        "Build output already contains distributions; choose a new output directory",
    )
    with tempfile.TemporaryDirectory(prefix="archivist-build-") as temporary:
        copied = Path(temporary) / "checkout"
        shutil.copytree(
            root,
            copied,
            ignore=shutil.ignore_patterns(
                ".git",
                ".venv",
                ".ruff_cache",
                ".pytest_cache",
                "__pycache__",
                "*.pyc",
                "*.pyo",
                "*.egg-info",
                "build",
                "dist",
                "repeat-dist",
                "node_modules",
                "python-distribution-check",
                "browser-validation",
                "release-inputs",
                "release-assets",
            ),
        )
        # Preserve provenance before invoking the backend outside the Git tree.
        from archivist._version import freeze, revision

        version_file = copied / "source" / "_version.py"
        version_file.write_bytes(freeze(version_file.read_bytes(), revision(root)))
        script = """
import json, sys, setuptools, wheel
from setuptools.build_meta import build_sdist, build_wheel
destination = sys.argv[1]
sdist = build_sdist(destination)
binary = build_wheel(destination)
print('DISTRIBUTION_RESULT='+json.dumps({'wheel':binary,'sdist':sdist,
    'setuptools':setuptools.__version__,'wheel_builder':wheel.__version__}))
"""
        result = execute([sys.executable, "-I", "-c", script, output], copied)
    (output / "build.log").write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
    line = next(
        line for line in result.stdout.splitlines() if line.startswith("DISTRIBUTION_RESULT=")
    )
    built = json.loads(line.split("=", 1)[1])
    return output / built["wheel"], output / built["sdist"], built


def wheel_inventory(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        check(len(names) == len(set(names)), "Wheel has duplicate paths")
        for name in names:
            relative = PurePosixPath(name)
            check(
                not relative.is_absolute() and ".." not in relative.parts and "\\" not in name,
                "Wheel has an unsafe path",
            )
        metadata_paths = [name for name in names if name.endswith(".dist-info/METADATA")]
        check(len(metadata_paths) == 1, "Wheel must describe exactly one distribution")
        metadata_root = metadata_paths[0].split("/")[0]
        roots = {name.split("/")[0] for name in names}
        check(
            roots == {"archivist", metadata_root},
            "Wheel installs an unexpected top-level namespace: " + repr(sorted(roots)),
        )
        expected = {
            "archivist/__init__.py",
            "archivist/cli.py",
            "archivist/recovery.py",
            "archivist/foreign_archive.py",
            "archivist/kit_publication.py",
            *("archivist/static/" + name for name in ASSETS),
        }
        check(expected <= set(names), "Wheel is missing application modules or static assets")
        metadata = Parser().parsestr(archive.read(metadata_paths[0]).decode("utf-8"))
        check(not metadata.get_all("Requires-Dist"), "Unexpected mandatory runtime dependency")
        files = {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in names
            if name.startswith("archivist/") and not name.endswith("/")
        }
        return {
            "name": metadata["Name"],
            "version": metadata["Version"],
            "namespace": "archivist",
            "files": files,
        }


def extract_sdist(path, destination):
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        check(len(names) == len(set(names)), "Source distribution has duplicate paths")
        roots = set()
        for member in members:
            relative = PurePosixPath(member.name)
            check(
                not relative.is_absolute()
                and ".." not in relative.parts
                and "\\" not in member.name,
                "Source distribution has an unsafe path",
            )
            check(
                member.isfile() or member.isdir(),
                "Source distribution has a link or special object",
            )
            roots.add(relative.parts[0])
        check(len(roots) == 1, "Source distribution must have one root directory")
        extract_plain_tar(archive, destination)
    root = destination / roots.pop()
    for name in (
        "archivist.py",
        "install.py",
        "source/installation.py",
        "pyproject.toml",
        "MANIFEST.in",
        "launchers/CLI.sh",
        "source/recovery.py",
        "source/foreign_archive.py",
        "source/static/index.html",
    ):
        check((root / name).is_file(), "Source distribution is missing " + name)
    return root


def qualify(wheel_path, sdist_path, report_directory):
    inventory = wheel_inventory(wheel_path)
    with tempfile.TemporaryDirectory(prefix="archivist-package-check-") as temporary:
        working = Path(temporary)
        unrelated = working / "unrelated-working-directory"
        unrelated.mkdir()
        (unrelated / "archivist.py").write_text(
            "raise RuntimeError('The unrelated working directory was imported')\n", encoding="utf-8"
        )
        environment = working / "installed-environment"
        # POSIX standalone Python builds can locate libpython relative to their
        # executable. Preserve that relationship rather than copying the binary.
        venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        console = environment / ("Scripts/archivist.exe" if os.name == "nt" else "bin/archivist")
        installed = execute(
            [python, "-I", "-m", "pip", "install", "--no-index", "--no-deps", wheel_path], unrelated
        )
        (report_directory / "installation.log").write_text(
            installed.stdout + installed.stderr, encoding="utf-8"
        )
        check(console.is_file(), "Installed console entry point is missing")
        # POSIX entry points are real generated scripts, so -I can qualify the
        # same entry point while excluding the checkout and caller's directory.
        command = [console] if os.name == "nt" else [python, "-I", console]
        version = execute(command + ["--version"], unrelated).stdout.strip()
        check(
            execute([console, "--version"], unrelated).stdout.strip() == version,
            "Direct console launcher differs from isolated invocation",
        )
        probe = """
from importlib import metadata
import hashlib, json, sys
from pathlib import Path
import archivist
from archivist import foreign_archive, recovery, web
module = Path(archivist.__file__).resolve()
assert sys.flags.isolated
module.relative_to(Path(sys.prefix).resolve())
assets = {}
for name in ('acquisition.js','app.css','app.js','bootstrap.js','index.html'):
    content = module.parent.joinpath('static',name).read_bytes()
    assert content and (web.STATIC/name).read_bytes() == content
    assets[name] = {'bytes':len(content),'sha256':hashlib.sha256(content).hexdigest()}
print(json.dumps({'module':str(module),'prefix':sys.prefix,'isolated':bool(sys.flags.isolated),
    'version':archivist.__version__,'package_version':archivist.__package_version__,
    'source_commit':archivist.__commit__,
    'metadata_version':metadata.version(sys.argv[1]),'assets':assets,
    'helper_sha256':hashlib.sha256(Path(recovery.__file__).read_bytes()).hexdigest(),
    'foreign_reader_sha256':hashlib.sha256(Path(foreign_archive.__file__).read_bytes()).hexdigest()}))
"""
        runtime = json.loads(
            execute([python, "-I", "-c", probe, inventory["name"]], unrelated).stdout
        )
        check(
            runtime["package_version"] == inventory["version"] == runtime["metadata_version"],
            "Installed package and distribution versions differ",
        )
        check(runtime["version"] == version, "Console and imported runtime versions differ")
        if os.environ.get("GITHUB_SHA"):
            check(
                runtime["source_commit"] == os.environ["GITHUB_SHA"],
                "Installed wheel differs from the requested CI commit",
            )
        for name, evidence in runtime["assets"].items():
            check(
                evidence["sha256"] == inventory["files"]["archivist/static/" + name],
                "Installed resource differs from wheel: " + name,
            )
        check(
            runtime["helper_sha256"] == inventory["files"]["archivist/recovery.py"],
            "Installed recovery reader differs from wheel",
        )

        check(
            runtime["foreign_reader_sha256"] == inventory["files"]["archivist/foreign_archive.py"],
            "Installed foreign reader differs from wheel",
        )
        foreign = working / "foreign.zip"
        foreign_bytes = b"Foreign ordinary ZIP fixture."
        with zipfile.ZipFile(foreign, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("folder/file.txt", foreign_bytes)
            archive.writestr("other.txt", b"not selected")
        foreign_args = [foreign, "--format", "zip", "--member=folder/file.txt"]
        foreign_listing = json.loads(
            execute(
                [python, "-I", "-m", "archivist.foreign_archive", *foreign_args, "--verify"],
                unrelated,
            ).stdout
        )
        check(
            foreign_listing["files_hashed"] == 1
            and foreign_listing["entries"][0]["observed_sha256"]
            == hashlib.sha256(foreign_bytes).hexdigest(),
            "Installed foreign reader did not hash the selection",
        )
        foreign_kit = working / "foreign-reader"
        foreign_kit.mkdir()
        for name in ("foreign_archive.py", "recovery.py"):
            candidate = Path(runtime["module"]).with_name(name)
            shutil.copyfile(candidate, foreign_kit / name)
            check(
                sha256(foreign_kit / name) == inventory["files"]["archivist/" + name],
                "Copied foreign reader component differs from wheel",
            )

        archive, transcript = create_archive(working, command, unrelated, runtime["helper_sha256"])
        shutil.rmtree(environment)
        foreign_output = working / "foreign-restored-without-installation"
        foreign_result = json.loads(
            execute(
                [
                    sys.executable,
                    "-E",
                    "-S",
                    foreign_kit / "foreign_archive.py",
                    *foreign_args,
                    "--to",
                    foreign_output,
                    "--data-only",
                    "--yes",
                ],
                unrelated,
            ).stdout
        )
        check(
            foreign_result["restore"]["state"] == "DATA_READBACK_VERIFIED"
            and (foreign_output / "folder/file.txt").read_bytes() == foreign_bytes
            and not (foreign_output / "other.txt").exists(),
            "Copied foreign reader did not recover the selected bytes independently",
        )
        restored = restore_archive(archive, unrelated)

        sdist_root = extract_sdist(sdist_path, working / "sdist")
        source_version = execute(
            [sys.executable, "-I", sdist_root / "archivist.py", "--version"], unrelated
        ).stdout.strip()
        check(source_version == version, "Source-distribution launcher version differs")
        from scripts.check_release import check_installer

        lifecycle = check_installer(sdist_root, unrelated, version)
        launcher_check = "NOT_RUN_NON_POSIX"
        if os.name != "nt":
            env = clean_environment()
            env["ARCHIVIST_PYTHON"] = sys.executable
            launched = execute(
                [
                    "/bin/sh",
                    sdist_root / "launchers/CLI.sh",
                    "--workspace",
                    working / "sdist-workspace",
                    "--quiet",
                    "--yes",
                ],
                unrelated,
                input_text="--yes status\nquit\n",
                env=env,
            )
            check(
                "Archivist " + version in launched.stdout
                and '"version": "' + version + '"' in launched.stdout,
                "Extracted portable shell launcher did not execute status",
            )
            launcher_check = "PASS_POSIX_SHELL"
        rebuilt_directory = report_directory / "wheel-from-sdist"
        rebuilt_directory.mkdir()
        rebuilt = execute(
            [
                sys.executable,
                "-I",
                "-c",
                "import sys; from setuptools.build_meta import build_wheel; build_wheel(sys.argv[1])",
                rebuilt_directory,
            ],
            sdist_root,
        )
        (report_directory / "sdist-rebuild.log").write_text(
            rebuilt.stdout + rebuilt.stderr, encoding="utf-8"
        )
        rebuilt_wheels = list(rebuilt_directory.glob("*.whl"))
        check(len(rebuilt_wheels) == 1, "Source distribution did not rebuild one wheel")
        rebuilt_inventory = wheel_inventory(rebuilt_wheels[0])
        check(
            rebuilt_inventory == inventory,
            "Wheel rebuilt from sdist has different application contents",
        )
        (report_directory / "cli-transcript.json").write_text(
            json.dumps(transcript, indent=2) + "\n", encoding="utf-8"
        )
        return {
            "state": "PASS",
            "source_commit": runtime["source_commit"],
            "python": sys.version,
            "platform": sys.platform,
            "product_version": version,
            "distribution_name": inventory["name"],
            "distribution_version": inventory["version"],
            "wheel_namespace": inventory["namespace"],
            "wheel_application_files": len(inventory["files"]),
            "runtime_dependencies": [],
            "isolated_installed_import": runtime,
            "console_entrypoint": "PASS",
            "installed_cli_flow": ["scan", "plan", "build", "verify"],
            "standalone_foreign_restore": {
                "state": foreign_result["restore"]["state"],
                "files": foreign_result["restore"]["files"],
                "logical_bytes": len(foreign_bytes),
                "installed_module_selection": "PASS",
                "source_workspace_and_venv_removed": True,
                "metadata_policy": foreign_result["restore"]["metadata_policy"],
                "interpreter_flags": ["-E", "-S"],
                "helper_matches_installed_wheel": True,
            },
            "standalone_restore": {
                **restored,
                "source_workspace_and_venv_removed": True,
                "helper_matches_installed_wheel": True,
            },
            "sdist_installer_lifecycle": lifecycle,
            "sdist_bootstrap_from_unrelated_cwd": "PASS",
            "sdist_shell_launcher": launcher_check,
            "sdist_rebuilt_wheel_contents_equal": True,
            "limits": [
                "Host-platform checks only; no native Windows/macOS qualification",
                "Installed static assets checked as package files; no browser rendering claim",
                "Plain TAR fixture; no tape device or hardware qualification",
                "Distribution byte reproducibility is not asserted by this checker",
            ],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--build", action="store_true", help="Build from a disposable copy of --root first"
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--sdist", type=Path)
    parser.add_argument(
        "--output", type=Path, required=True, help="New scratch output/report directory"
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    check(
        not (output / "qualification.json").exists() and not (output / "wheel-from-sdist").exists(),
        "Qualification output already exists; choose a new directory",
    )
    if args.build:
        check(
            args.wheel is None and args.sdist is None,
            "--build cannot be combined with artifact paths",
        )
        wheel_path, sdist_path, tools = build_python_artifacts(args.root.resolve(), output)
    else:
        check(
            args.wheel is not None and args.sdist is not None,
            "Supply both --wheel and --sdist, or --build",
        )
        wheel_path, sdist_path, tools = args.wheel.resolve(), args.sdist.resolve(), None
    result = qualify(wheel_path, sdist_path, output)
    result["checked_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result["build_tools"] = tools
    result["artifacts"] = [
        {"file": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
        for path in (wheel_path, sdist_path)
    ]
    (output / "qualification.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
