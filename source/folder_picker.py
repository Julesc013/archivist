"""Local path selection. Tk runs on its own main thread outside HTTP workers."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from .util import Problem, require

# No caller-supplied code, shell, initial network path or filename argument.
_PICK = """
import json
import os
import sys
from tkinter import Tk, filedialog
window = Tk()
window.withdraw()
try:
    if sys.argv[1] == 'archive':
        path = filedialog.askopenfilename(parent=window, title='Open a TAR, ZIP or 7z archive')
    else:
        path = filedialog.askdirectory(parent=window, mustexist=True, title='Choose a folder for Archivist')
    print(json.dumps(path or None, ensure_ascii=True))
finally:
    window.destroy()
"""


def choose_folder():
    return _choose("folder")


def choose_archive():
    return _choose("archive")


def _choose(kind):
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _PICK, kind],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=120,
            check=True,
        )
        path = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Problem(
            "FOLDER_PICKER",
            "The desktop chooser is unavailable or timed out. Type or paste the path instead.",
        ) from exc
    require(
        path is None
        or isinstance(path, str)
        and Path(path).is_absolute()
        and not any(c in path for c in "\x00\r\n"),
        "FOLDER_PICKER",
        "The desktop returned an unusable path. Enter a path manually.",
    )
    return path


# A convenience list, never evidence that a disk is present, writable or safe.
# Use only names already published by the OS. Do not stat mount points, open
# device nodes, resolve network shares or start filesystem tools on this path.
def _location(path, label, other=False, readonly=None):
    return dict(path=path, label=label, other=other, readonly=readonly)


def _linux_locations(rows, blocks):
    devices = set()
    for path, fields, tail in rows:
        devices.add(fields[2])
        if path in ("/dev", "/sys", "/proc") or path.startswith(("/dev/", "/proc/", "/sys/")):
            continue
        # A text field cannot faithfully represent these names.
        if any(c in path for c in "\r\n") or not _displayable(path):
            continue
        driver = tail[0]
        system = (
            path == "/"
            or path.startswith(("/boot", "/etc/", "/usr/", "/var/"))
            or driver in ("tmpfs", "overlay", "squashfs", "autofs", "ramfs")
        )
        yield _location(path, driver, system, "ro" in fields[5].split(","))

    try:
        names = sorted(os.listdir(blocks))
    except OSError:
        return
    for name in names:
        if name.startswith(("loop", "ram", "zram")) or not _displayable(name):
            continue
        try:
            number = (blocks / name / "dev").read_text(encoding="ascii").strip()
        except (ValueError, OSError):
            continue  # Removed between enumeration and display.
        if number not in devices:
            # May be a whole disk, a member of an array or a swap device.
            # Never suggest mounting or writing a device by its kernel name.
            yield _location(None, name, True)


def _displayable(name):
    return name.encode("utf-8", "replace").decode("utf-8") == name


def _drive_letters(mask, system):
    for index in range(26):
        if mask & (1 << index):
            drive = chr(65 + index) + ":"
            yield _location(drive + "\\", "Drive", drive == system.upper())


def storage_locations():
    """User-requested path suggestions. Refresh after a hotplug."""
    try:
        if sys.platform.startswith("linux"):
            from .recovery import linux_mount_rows

            return list(_linux_locations(linux_mount_rows(), Path("/sys/class/block")))
        if sys.platform == "win32":
            import ctypes

            drives = ctypes.windll.kernel32.GetLogicalDrives()
            if not drives:
                raise OSError("Drive enumeration unavailable")
            return list(_drive_letters(drives, os.environ.get("SystemDrive", "")))
        if sys.platform == "darwin":
            return [
                _location("/Volumes/" + name, "Volume")
                for name in sorted(os.listdir("/Volumes"))
                if not name.startswith(".")
                and _displayable(name)
                and not any(c in name for c in "\r\n")
            ]
    except (ValueError, OSError, AttributeError) as exc:
        raise Problem(
            "DRIVE_LIST", "Drive list unavailable. Choose a folder or enter its path."
        ) from exc
    return []
