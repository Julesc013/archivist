"""User-local installation with immutable versions and an atomic active pointer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

from ._version import REVISION, freeze
from .compat import runtime_capabilities
from . import compression
from .recovery import publish_new, sha_text, RecoveryError
from .util import (
    Problem,
    atomic_json,
    digest,
    fsync_dir,
    hash_file,
    json_read,
    locked,
    no_links,
    require,
    within,
)

FORMAT = "ArchivistInstallation/1"
STATE = "installation.json"
ROOT_FILES = ("archivist.py", "LICENSE", "THIRD-PARTY.md")
RUNNER = b'''"""Start the active Archivist release from this installation."""
import json
from pathlib import Path
import re
import runpy
import sys

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
state = json.loads((root / "installation.json").read_text(encoding="utf-8"))
key = state["active"]
if state["format"] != "ArchivistInstallation/1" or not re.fullmatch("[0-9a-f]{64}", key) or key not in state["versions"]:
    raise SystemExit("Invalid Archivist installation. Run install.py validate.")
runpy.run_path(str(root / "versions" / key / "archivist.py"), run_name="__main__")
'''


def default_prefix():
    if os.name == "nt":
        return (
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            / "Programs"
            / "Archivist"
        )
    return Path.home() / ".local" / "opt" / "archivist"


def _launchers():
    if os.name == "nt":
        exe = sys.executable.replace("%", "%%")
        wrapper = f'@echo off\r\nsetlocal DisableDelayedExpansion\r\n"{exe}" -I -B "%~dp0archivist.py" %*\r\n'
        return {"archivist.py": RUNNER, "archivist.cmd": wrapper.encode("mbcs")}
    wrapper = (
        '#!/bin/sh\nHERE=$(CDPATH= cd -P "$(dirname "$0")" && pwd) || exit 2\nexec '
        + shlex.quote(sys.executable)
        + ' -I -B "$HERE/archivist.py" "$@"\n'
    )
    return {"archivist.py": RUNNER, "archivist": os.fsencode(wrapper)}


def _regular(path):
    info = no_links(path).lstat()
    require(
        stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
        "INSTALL_FILE",
        "Expected a private regular file",
        path=str(path),
    )
    return path


def _kit_bytes(root, name):
    data = _regular(root / name).read_bytes()
    # A source install loses .git when staged. Only stamp this running checkout.
    if (
        name == "source/_version.py"
        and root == Path(__file__).resolve().parents[1]
        and (root / ".git").exists()
        and not (root / "SHA256SUMS").exists()
    ):
        return freeze(data, REVISION)
    return data


def _kit_files(root):
    source = no_links(root / "source")
    static = no_links(source / "static")
    files = (
        [root / name for name in ROOT_FILES] + list(source.glob("*.py")) + list(static.iterdir())
    )
    manifest = {p.relative_to(root).as_posix(): hash_file(_regular(p)) for p in files}
    if "source/_version.py" in manifest:
        manifest["source/_version.py"] = hashlib.sha256(
            _kit_bytes(root, "source/_version.py")
        ).hexdigest()
    required = {
        "source/__init__.py",
        "source/cli.py",
        "source/cli_arguments.py",
        "source/desktop.py",
        "source/recovery.py",
        "source/static/app.js",
        "source/static/index.html",
        "source/static/app.css",
        "source/static/bootstrap.js",
        "source/static/acquisition.js",
    }
    require(required <= manifest.keys(), "INSTALL_INPUT", "Incomplete application kit")
    seal = no_links(root / "SHA256SUMS", missing_ok=True)
    if seal.exists():
        sealed = {}
        for line in _regular(seal).read_text(encoding="utf-8").splitlines():
            checksum, name = line.split("  ", 1)
            require(
                sha_text(checksum) and name not in sealed,
                "INSTALL_INPUT",
                "Invalid distribution checksum list",
            )
            if name in ROOT_FILES or name.startswith("source/"):
                sealed[name] = checksum
        require(
            sealed == manifest,
            "INSTALL_INPUT",
            "Application files differ from the distribution checksums",
        )
    return manifest


def _files(folder, depth=0):
    """Inventory a managed subtree. Links, special objects and additional code fail validation."""
    found = {}
    for entry in no_links(folder).iterdir():
        no_links(entry)
        if entry.is_dir():
            require(
                (depth, entry.name) in ((0, "source"), (1, "static")),
                "INSTALL_DAMAGED",
                "Unexpected directory in managed files",
                path=str(entry),
            )
            for path, value in _files(entry, depth + 1).items():
                found[entry.name + "/" + path] = value
        else:
            found[entry.name] = hash_file(_regular(entry))
    return found


def _version(root, key):
    folder = root / "versions" / key
    files = _files(folder)
    require(
        digest(files) == key,
        "INSTALL_DAMAGED",
        "Installed version is incomplete or modified",
        version=key,
    )
    return files


def _write(path, data, executable=False):
    no_links(path, missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink()
            raise
    try:
        if executable:
            temp.chmod(0o755)
        os.replace(temp, path)
        fsync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def _put_kit(kit, folder, files, *, repair=False):
    for name, checksum in files.items():
        path = no_links(folder / name, missing_ok=True)
        if repair and path.exists() and hash_file(_regular(path)) == checksum:
            continue
        _write(path, _kit_bytes(kit, name))
    require(_files(folder) == files, "INSTALL_INPUT", "Staged files differ from the selected kit")


def _put_launchers(root):
    for name, data in _launchers().items():
        _write(root / "bin" / name, data, name == "archivist")
    return digest(_files(root / "bin"))


def _smoke(folder):
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(folder / "archivist.py"), "--version"],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=30,
    )
    require(
        result.returncode == 0 and result.stdout.strip(),
        "INSTALL_START",
        "Application failed to start",
        error=result.stderr[-1000:],
    )
    return result.stdout.strip()


def _state(root):
    state = json_read(_regular(root / STATE))
    require(
        isinstance(state, dict)
        and state.get("format") == FORMAT
        and isinstance(state.get("versions"), dict)
        and sha_text(state.get("active"))
        and state["active"] in state["versions"]
        and "previous" in state
        and (
            state["previous"] is None
            or sha_text(state["previous"])
            and state["previous"] in state["versions"]
        )
        and all(sha_text(key) for key in state["versions"])
        and sha_text(state.get("launchers")),
        "INSTALL_STATE",
        "Invalid installation record",
    )
    return state


def _check_bin(root, state):
    files = _files(root / "bin")
    require(
        digest(files) == state["launchers"]
        and set(files) == set(_launchers())
        and (os.name == "nt" or os.access(root / "bin" / "archivist", os.X_OK)),
        "INSTALL_DAMAGED",
        "Launcher is incomplete or modified",
    )


def _summary(root, state):
    return {
        "prefix": str(root),
        "version": state["versions"][state["active"]],
        "active": state["active"],
        "previous": state["previous"],
        "installed_versions": len(state["versions"]),
        "launcher": str(root / "bin" / ("archivist.cmd" if os.name == "nt" else "archivist")),
    }


def _stage(kit, root, files):
    key = digest(files)
    versions = no_links(root / "versions", missing_ok=True)
    versions.mkdir(exist_ok=True)
    folder = no_links(versions / key, missing_ok=True)
    if not folder.exists():
        with tempfile.TemporaryDirectory(dir=versions) as temp:
            candidate = Path(temp) / "candidate"
            _put_kit(kit, candidate, files)
            version = _smoke(candidate)
            publish_new(candidate, folder)
            fsync_dir(versions)
    else:
        _version(root, key)
        version = _smoke(folder)
    return key, version


def _install(kit, root):
    require(
        not root.exists(), "INSTALL_EXISTS", "Choose a new installation directory, or use upgrade"
    )
    files = _kit_files(kit)
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as temp:
        staged = Path(temp) / "install"
        staged.mkdir()
        key, version = _stage(kit, staged, files)
        state = dict(
            format=FORMAT,
            active=key,
            previous=None,
            versions={key: version},
            launchers=_put_launchers(staged),
        )
        _write(staged / ".manage.lock", b"0")
        atomic_json(staged / STATE, state)
        _smoke(staged / "bin")
        publish_new(staged, root)
        fsync_dir(root.parent)
    return _summary(root, state)


def _validate(root, state):
    _check_bin(root, state)
    files = {key: _version(root, key) for key in state["versions"]}
    require(
        _smoke(root / "bin") == state["versions"][state["active"]],
        "INSTALL_START",
        "Unexpected active version",
    )
    return files


def _remove_tree(folder, files):
    # Never recursively delete a prefix. Extra user files and directories survive.
    directories = set()
    for name in files:
        path = folder / name
        _regular(path).unlink()
        directories.update(list(path.parents)[: len(Path(name).parts)])
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        if not any(directory.iterdir()):
            directory.rmdir()


def manage(kit, root, action):
    root = no_links(root, missing_ok=True)
    require(
        not within(root, kit / "source") and not within(kit, root),
        "INSTALL_PATH",
        "Keep the installation separate from the distribution",
    )
    runtime = runtime_capabilities()
    if action == "doctor":
        report = dict(
            prefix=str(root),
            runtime=runtime,
            tools={name: shutil.which(name) for name in ("zstd", "par2")},
            python_modules=compression.optional_modules(),
            default_compression=compression.DEFAULT,
            provider_requirements={
                "zstd": "zstd on PATH for the default TAR recipe",
                "bz2": "Python bz2 for bzip2",
                "lzma": "Python lzma for XZ, 7z LZMA2 and compressed 7z headers",
                "par2": "par2 on PATH to create recovery volumes",
            },
            installed=root.exists(),
        )
        if root.exists():
            state = _state(root)
            _validate(root, state)
            report.update(_summary(root, state))
        return report
    require(
        runtime["compatible"],
        "INSTALL_RUNTIME",
        "Python or SQLite does not meet the runtime requirements",
    )
    if action == "install":
        return _install(kit, root)
    state = _state(root)
    if action == "validate":
        _validate(root, state)
        return _summary(root, state)
    lock = _regular(root / ".manage.lock")
    require(lock.stat().st_size == 1, "INSTALL_STATE", "Installation lock is not intact")
    with locked(lock):
        state = _state(root)
        current = state["active"]
        if action == "uninstall":
            files = _validate(root, state)
            for key, manifest in files.items():
                _remove_tree(root / "versions" / key, manifest)
            if not any((root / "versions").iterdir()):
                (root / "versions").rmdir()
            _remove_tree(root / "bin", _launchers())
            (root / STATE).unlink()
        else:
            if action == "repair":
                files = _kit_files(kit)
                require(
                    digest(files) == current,
                    "INSTALL_MISMATCH",
                    "Repair requires the identical active distribution",
                )
                folder = root / "versions" / current
                _put_kit(kit, folder, files, repair=True)
                state["launchers"] = _put_launchers(root)
                _validate(root, state)
            else:
                _check_bin(root, state)
                if action == "rollback":
                    key = state.get("previous")
                    require(key, "INSTALL_PREVIOUS", "No previous release to restore")
                    _version(root, key)
                    require(
                        _smoke(root / "versions" / key) == state["versions"][key],
                        "INSTALL_START",
                        "Previous version failed validation",
                    )
                else:
                    require(action == "upgrade", "INSTALL_ACTION", "Unknown installation operation")
                    _version(root, current)
                    key, version = _stage(kit, root, _kit_files(kit))
                    state["versions"][key] = version
                if key != current:
                    state.update(previous=current, active=key)
            atomic_json(root / STATE, state)
            return _summary(root, state)
    _regular(lock).unlink()
    if not any(root.iterdir()):
        root.rmdir()
    return dict(prefix=str(root), removed=True, preserved_other_files=root.exists())


def main(kit):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=("doctor", "install", "validate", "upgrade", "rollback", "repair", "uninstall"),
    )
    parser.add_argument(
        "--prefix",
        type=Path,
        default=default_prefix(),
        help="Dedicated user installation directory",
    )
    parser.add_argument(
        "--yes", action="store_true", help="Apply the named change to this installation"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.action not in ("doctor", "validate") and not args.yes:
        parser.error(f"Use --yes to {args.action} at {args.prefix}")
    try:
        result = manage(kit, args.prefix, args.action)
    except (Problem, RecoveryError, OSError, ValueError, subprocess.SubprocessError) as error:
        failure = error.record() if isinstance(error, Problem) else {"message": str(error)}
        print(json.dumps(failure) if args.json else str(error), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result))
    else:
        for key, value in result.items():
            print(
                key.replace("_", " ").capitalize(),
                json.dumps(value) if isinstance(value, dict) else value,
            )
    return 0
