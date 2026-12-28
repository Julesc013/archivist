#!/usr/bin/env python3
"""Verify a portable release seal and smoke-test its launcher in isolation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_support import extract_plain_tar, relative_name
from scripts.installed_recovery import create_archive, execute, restore_archive, sha256


# Run inside the extracted application's interpreter. Stop after the entire
# new kit is staged and smoke-tested, before switching the active record.
INTERRUPT_UPGRADE = """
import os, runpy, sys
from pathlib import Path
kit, prefix, expected = sys.argv[1:]
runpy.run_path(str(Path(kit) / 'archivist.py'))
from archivist import installation
def interrupt(path, state):
    if path == Path(prefix) / installation.STATE and state['active'] == expected:
        os._exit(71)
    raise RuntimeError('unexpected publication boundary')
installation.atomic_json = interrupt
installation.manage(Path(kit), Path(prefix), 'upgrade')
"""


def previous_kit(archive, expected_sha256, work):
    """Bind a real upgrade rehearsal to a particular published download."""
    local = work / ("previous" + archive.suffix)
    shutil.copyfile(archive, local)
    if sha256(local) != expected_sha256:
        raise ValueError("Previous distribution digest differs")
    target = work / "previous-kit"
    target.mkdir()
    root, sealed = extract_verified(local, target)
    if not {"install.py", "source/recovery.py", "source/_version.py"} <= sealed:
        raise ValueError("Previous distribution lacks the versioned installer or reader")
    version = execute([sys.executable, "-ISB", root / "archivist.py", "--version"], work)
    return root, version.stdout.strip()


def check_previous_copy(launcher, work, expected, bundle, catalogue, step):
    """Verify the previous archive with the active executable and a fresh workspace."""
    if execute(launcher + ["--version"], work).stdout.strip() != expected:
        raise ValueError("Launched version differs after " + step)
    checked = execute(
        launcher
        + ["--quiet", "--json", "--yes", "--workspace", work / ("check-" + step), "verify", bundle],
        work,
    )
    report = json.loads(checked.stdout)
    if report["state"] != "CONTENTS_VERIFIED" or report["catalogue_sha256"] != catalogue:
        raise ValueError("Previous archive could not be verified after " + step)


def check_installer(root, work, version, *, previous=None):
    """Exercise interrupted upgrade, rollback, reactivation and standalone recovery."""
    prefix = work / "installed app"

    def run(action, *, kit=root, expected=version):
        command = [
            sys.executable,
            "-I",
            str(kit / "install.py"),
            action,
            "--prefix",
            str(prefix),
            "--json",
        ]
        if action != "validate":
            command.append("--yes")
        result = subprocess.run(command, cwd=work, text=True, capture_output=True, timeout=90)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        row = json.loads(result.stdout)
        if action != "uninstall" and row["version"] != expected:
            raise ValueError("Installed product version differs")
        return row

    fresh = run("install")["active"]
    if run("validate")["active"] != fresh:
        raise ValueError("Clean install changed during validation")
    run("uninstall")
    if prefix.exists():
        raise ValueError("Installation left files behind")

    launcher = [sys.executable, "-I", prefix / "bin/archivist.py"]

    def build_proof(kit, folder):
        proof = work / folder
        proof.mkdir()
        archive, _ = create_archive(proof, launcher, work, sha256(kit / "source/recovery.py"))
        return archive

    if previous:
        prior, prior_version = previous_kit(*previous, work)
        if prior_version == version:
            raise ValueError("Cross-version upgrade requires different product versions")
    else:
        # Keep the offline same-version test available without a prior release.
        prior, prior_version = work / "prior", version
        prior.mkdir()
        for name in ("archivist.py", "install.py", "LICENSE", "THIRD-PARTY.md"):
            shutil.copyfile(root / name, prior / name)
        shutil.copytree(root / "source", prior / "source")
        with (prior / "source/static/app.css").open("ab") as asset:
            asset.write(b"\n/* installer qualification control */\n")
    initial = run("install", kit=prior, expected=prior_version)["active"]
    earlier = build_proof(prior, "earlier-recovery") if previous else None
    if earlier:
        catalogue = sha256(earlier[1] / "ARCHIVE.json")
    if initial == fresh:
        raise ValueError("Upgrade needs distinct installation contents")
    keep = prefix / "unrelated.txt"
    keep.write_bytes(b"user content")
    state = prefix / "installation.json"
    before = state.read_bytes()
    stopped = subprocess.run(
        [sys.executable, "-I", "-B", "-c", INTERRUPT_UPGRADE, str(root), str(prefix), fresh],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=90,
    )
    if stopped.returncode != 71:
        raise RuntimeError(
            "Failed to interrupt at version switch: " + stopped.stdout + stopped.stderr
        )
    if (
        state.read_bytes() != before
        or not (prefix / "versions" / fresh).is_dir()
        or run("validate", expected=prior_version)["active"] != initial
    ):
        raise ValueError("Interrupted upgrade did not preserve the previous installation")
    if earlier:
        check_previous_copy(launcher, work, prior_version, earlier[1], catalogue, "interrupt")
    for step, action, active, inactive in (
        ("upgrade", "upgrade", fresh, initial),
        ("rollback", "rollback", initial, fresh),
        ("reactivate", "rollback", fresh, initial),
    ):
        expected = prior_version if active == initial else version
        changed = run(action, expected=expected)
        if (
            changed["active"] != active
            or changed["previous"] != inactive
            or changed["installed_versions"] != 2
            or run("validate", expected=expected)["active"] != active
        ):
            raise ValueError("Wrong installation after " + action)
        if earlier:
            check_previous_copy(launcher, work, expected, earlier[1], catalogue, step)
    archive = build_proof(root, "recovery")
    removed = run("uninstall")
    if (
        not removed["preserved_other_files"]
        or list(prefix.iterdir()) != [keep]
        or keep.read_bytes() != b"user content"
    ):
        raise ValueError("Uninstall changed unrelated data or left managed files behind")
    result = dict(
        active=fresh,
        interrupted_before_switch=stopped.returncode,
        resumed=True,
        rolled_back=True,
        reactivated=True,
        preserved_other_files=True,
        standalone_restore=restore_archive(archive, work),
    )
    if earlier:
        result.update(
            previous_install=initial,
            previous_version=prior_version,
            previous_sha256=previous[1],
            previous_catalogue_sha256=catalogue,
            previous_restore=restore_archive(earlier, work),
        )
    else:
        result["synthetic_previous"] = initial
    return result


def extract_verified(archive: Path, work: Path):
    """Check every portable member before using this extraction for launch tests."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            if z.testzip() is not None:
                raise ValueError("ZIP CRC failure")
            if len(z.namelist()) != len(set(z.namelist())):
                raise ValueError("Duplicate ZIP member")
            if (
                len(z.infolist()) > 10000
                or sum(info.file_size for info in z.infolist()) > 1024 * 1024 * 1024
            ):
                raise ValueError("Distribution exceeds qualification extraction limits")
            for info in z.infolist():
                target = work.joinpath(*relative_name(info.filename).parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as contents, target.open("xb") as output:
                    shutil.copyfileobj(contents, output, 1024 * 1024)
                permissions = (info.external_attr >> 16) & 0o777
                if permissions:
                    target.chmod(permissions & 0o755)
    else:
        with tarfile.open(archive) as tar:
            extract_plain_tar(tar, work)
    roots = list(work.iterdir())
    if len(roots) != 1 or not roots[0].is_dir():
        raise ValueError("Expected one release root")
    root = roots[0]
    sealed = set()
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.relative_to(root).as_posix() != "SHA256SUMS"
    }
    for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if name in sealed:
            raise ValueError("Unsafe seal path")
        path = root.joinpath(*relative_name(name).parts)
        if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
            raise ValueError("Invalid seal hash")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Seal mismatch: " + name)
        sealed.add(name)
    if not sealed or sealed != actual or "archivist.py" not in sealed:
        raise ValueError("Release seal does not cover exactly all source files")
    return root, sealed


def verify(archive: Path, *, previous=None) -> dict:
    with tempfile.TemporaryDirectory(prefix="archivist-release-") as temp:
        work = Path(temp).resolve()
        root, sealed = extract_verified(archive, work)
        run = subprocess.run(
            [
                sys.executable,
                "-I",
                str(root / "archivist.py"),
                "--quiet",
                "--json",
                "--workspace",
                str(work / "workspace"),
                "doctor",
            ],
            cwd=work,
            text=True,
            capture_output=True,
            timeout=30,
        )
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        doctor = json.loads(run.stdout)
        commit = doctor.get("source_commit")
        if (
            "source/_version.py" in sealed
            and os.environ.get("GITHUB_SHA")
            and commit != os.environ["GITHUB_SHA"]
        ):
            raise ValueError("Extracted build does not match the CI commit")
        if previous and "install.py" not in sealed:
            raise ValueError("Upgrade candidate lacks an installer")
        lifecycle = (
            check_installer(root, work, doctor["version"], previous=previous)
            if "install.py" in sealed
            else None
        )
        if os.name != "nt":
            shell = subprocess.run(
                [str(root / "launchers/CLI.sh"), "--help"],
                cwd=work,
                text=True,
                capture_output=True,
                timeout=30,
            )
            if shell.returncode:
                raise RuntimeError(shell.stdout + shell.stderr)
        return {
            "archive": archive.name,
            "sha256": sha256(archive),
            "bytes": archive.stat().st_size,
            "sealed_files": len(sealed),
            "version": doctor["version"],
            "product_version": doctor["version"],
            "source_commit": commit
            if "source/_version.py" in sealed
            else os.environ.get("GITHUB_SHA"),
            "isolated_launcher": "PASS",
            "installer": "PASS" if lifecycle else "absent from legacy kit",
            "installer_lifecycle": lifecycle,
            "unix_launcher": "PASS" if os.name != "nt" else "not run",
            "native_windows_macos_ltfs_qualification": False,
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archives", nargs="+", type=Path)
    p.add_argument("--json-out", type=Path)
    p.add_argument("--previous", type=Path, help="Previously published portable ZIP or TAR.GZ")
    p.add_argument("--previous-sha256", help="Digest from the earlier release's SHA256SUMS")
    args = p.parse_args()
    if bool(args.previous) != bool(args.previous_sha256):
        p.error("--previous and --previous-sha256 must be supplied together")
    previous = (args.previous.resolve(), args.previous_sha256) if args.previous else None
    results = [verify(path.resolve(), previous=previous) for path in args.archives]
    text = json.dumps(results, indent=2) + "\n"
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(text, encoding="utf-8")
    print(text, end="")
