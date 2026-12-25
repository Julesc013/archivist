"""Disposable bounded directory frontier; observations remain in SQLite.

Small trees use an in-memory byte spool. A wide tree spills into an owned
temporary file in the checked workspace, not into the source being traversed.
The frontier is not restart authority: interrupted scans retain their failed
observation and a new scan enumerates afresh.
"""

from __future__ import annotations

import errno
import io
import os
import stat
import sys
from pathlib import Path

from . import recovery, resources
from .util import require

MAX_PATH_BYTES = 1024 * 1024


class DirectoryFrontier:
    def __init__(self, workspace, memory_bytes=None):
        if memory_bytes is None:
            memory_bytes = max(1024, resources.window().cache)
        require(
            type(memory_bytes) is int and memory_bytes > 0,
            "SCAN_FRONTIER",
            "Invalid frontier budget",
        )
        self.workspace = workspace
        self.root = None
        self.stream = io.BytesIO()
        self._spill_context = None
        self.memory_bytes = memory_bytes
        self.count = self.bytes = self.peak_bytes = self.peak_entries = 0
        self.spilled = False

    def __bool__(self):
        return self.count > 0

    def _spill(self):
        # Keep the explicit workspace assignment even when a caller selected a
        # different scratch root. The active write grant still checks this path.
        with recovery.scratch_scope(self.workspace):
            context = recovery.temporary_file("archivist-scan-")
            stream = context.__enter__()
        try:
            data = self.stream.getvalue()
            require(
                stream.write(data) == len(data),
                "SCAN_FRONTIER",
                "Directory frontier spill was incomplete",
            )
            self.stream.close()
        except BaseException:
            context.__exit__(*sys.exc_info())
            raise
        self.stream = stream
        self._spill_context = context
        self.spilled = True

    def bind_root(self, root):
        """Store only the relative bytes charged to the inventory path budget."""
        require(self.root is None and not self.count, "SCAN_FRONTIER", "Already bound")
        self.root = root

    def append(self, path):
        if self.root is not None:
            # Some pathlib versions implement relative_to by visiting every
            # ancestor. We only accept the exact prefix used for discovery.
            prefix = self.root.parts
            require(
                path.parts[: len(prefix)] == prefix,
                "SCAN_FRONTIER",
                "Directory does not belong to the selected source",
            )
            path = os.sep.join(path.parts[len(prefix) :]) or "."
        encoded = os.fsencode(path)
        require(
            0 < len(encoded) <= MAX_PATH_BYTES,
            "SCAN_PATH",
            "Directory path exceeds traversal bound",
        )
        record = encoded + len(encoded).to_bytes(4, "big")
        if not self.spilled and self.bytes + len(record) > self.memory_bytes:
            require(
                self.workspace is not None,
                "SCAN_FRONTIER",
                "Directory queue exceeds the RAM budget. Use a larger budget or a disk project.",
            )
            self._spill()
        self.stream.seek(self.bytes)
        require(
            self.stream.write(record) == len(record),
            "SCAN_FRONTIER",
            "Directory frontier write was incomplete",
        )
        self.bytes += len(record)
        self.count += 1
        self.peak_bytes = max(self.peak_bytes, self.bytes)
        self.peak_entries = max(self.peak_entries, self.count)

    def pop(self):
        require(
            self.count > 0 and self.bytes >= 5,
            "SCAN_FRONTIER",
            "Directory frontier is empty or damaged",
        )
        self.stream.seek(self.bytes - 4)
        length_bytes = self.stream.read(4)
        require(len(length_bytes) == 4, "SCAN_FRONTIER", "Directory frontier length was truncated")
        length = int.from_bytes(length_bytes, "big")
        require(
            0 < length <= min(MAX_PATH_BYTES, self.bytes - 4),
            "SCAN_FRONTIER",
            "Directory frontier length is invalid",
        )
        start = self.bytes - length - 4
        self.stream.seek(start)
        encoded = self.stream.read(length)
        require(len(encoded) == length, "SCAN_FRONTIER", "Directory frontier path was truncated")
        self.stream.truncate(start)
        self.bytes = start
        self.count -= 1
        path = Path(os.fsdecode(encoded))
        if self.root is not None:
            require(
                not path.anchor and ".." not in path.parts,
                "SCAN_FRONTIER",
                "Invalid relative directory in scan queue",
            )
            return self.root / path
        return path

    def metrics(self):
        return {
            "frontier_peak_bytes": self.peak_bytes,
            "frontier_peak_entries": self.peak_entries,
            "frontier_memory_budget": self.memory_bytes,
            "frontier_spilled": int(self.spilled),
        }

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if self._spill_context is None:
                self.stream.close()
            else:
                self._spill_context.__exit__(exc_type, exc, traceback)
        except BaseException as secondary:
            if exc is None:
                raise
            exc.frontier_cleanup_errors = ["Directory frontier close: " + str(secondary)]
        return False


def can_anchor():
    return (
        sys.platform.startswith("linux")
        and os.open in os.supports_dir_fd
        and os.scandir in os.supports_fd
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.path.isdir("/proc/self/fd")
    )


def open_directory_components(directory, flags):
    """Open absolute components without a PATH_MAX-sized system call."""
    parts = directory.parts
    fd = os.open(parts[0], flags)
    try:
        for part in parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def confirm_directory_components(fd, directory, flags):
    """Verify an overlong handle's ancestry using bounded descriptors.

    /proc/self/fd uses the kernel's bounded path rendering. Once that cannot
    render the name, verify each actual parent and its named child instead.
    This remains a live observation, not an atomic filesystem snapshot.
    """
    current = os.dup(fd)
    try:
        for name in reversed(directory.parts[1:]):
            child = os.fstat(current)
            parent = os.open("..", flags, dir_fd=current)
            try:
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if (child.st_dev, child.st_ino) != (named.st_dev, named.st_ino):
                    raise OSError("Directory moved or its ancestry changed")
            except BaseException:
                os.close(parent)
                raise
            os.close(current)
            current = parent
        observed = os.fstat(current)
        root = os.stat(directory.anchor, follow_symlinks=False)
        if (observed.st_dev, observed.st_ino) != (root.st_dev, root.st_ino):
            raise OSError("Directory no longer reaches its recorded root")
    finally:
        os.close(current)


def directory_stat(path):
    """Inspect an ordinary directory without a path-length-dependent open.

    Ordinary names retain the checked path fast path; Linux overlong names
    use the same bounded descriptor ancestry proof as enumeration.
    """
    from .util import no_links

    try:
        return no_links(path).stat()
    except OSError as exc:
        if exc.errno != errno.ENAMETOOLONG or not can_anchor():
            raise
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = open_directory_components(path, flags)
    try:
        confirm_directory_components(fd, path, flags)
        observed = os.fstat(fd)
        require(
            stat.S_ISDIR(observed.st_mode), "DIRECTORY_CHANGED", "Selected entry is not a directory"
        )
        return observed
    finally:
        os.close(fd)


class DirectoryCursor:
    """Retain just the last directory for a direct descent, never a path cache.

    Linux exposes the current full name of a directory handle. Require it and
    the recorded device/inode to agree before enumerating through that handle.
    A sibling, branch or unsupported host goes through the full path guard.
    """

    def __init__(self):
        # Mount policy decides which children enter the frontier. Every
        # accepted directory still needs the same handle and identity checks.
        self.anchored = can_anchor()
        self.fd = None
        self.path = None

    def entries(self, directory, expected):
        from .util import no_links

        if not self.anchored:
            return os.scandir(no_links(directory))

        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        if self.fd is not None and self.path == directory.parent:
            fd = os.open(directory.name, flags, dir_fd=self.fd)
        else:
            try:
                fd = os.open(no_links(directory), flags)
            except OSError as exc:
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                fd = open_directory_components(directory, flags)
        try:
            actual = os.fstat(fd)
            if (str(actual.st_dev), str(actual.st_ino)) != expected:
                raise OSError("Directory identity changed since enumeration")
            try:
                rendered = os.readlink("/proc/self/fd/" + str(fd))
            except OSError as exc:
                if exc.errno != errno.ENAMETOOLONG:
                    raise
                confirm_directory_components(fd, directory, flags)
            else:
                if rendered != os.fspath(directory):
                    raise OSError("Directory moved or its path can no longer be confirmed")
        except BaseException:
            os.close(fd)
            raise
        old, self.fd, self.path = self.fd, fd, directory
        if old is not None:
            os.close(old)
        return os.scandir(fd)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                if exc is None:
                    raise
