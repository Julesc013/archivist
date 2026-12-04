"""Disposable bounded directory frontier; observations remain in SQLite.

Small trees use an in-memory byte spool. A wide tree spills into an owned
temporary file in the checked workspace, not into the source being traversed.
The frontier is not restart authority: interrupted scans retain their failed
observation and a new scan enumerates afresh.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

from . import recovery
from .util import require

MEMORY_BYTES = 1024 * 1024
MAX_PATH_BYTES = 1024 * 1024


class DirectoryFrontier:
    def __init__(self, workspace, memory_bytes=MEMORY_BYTES):
        require(
            type(memory_bytes) is int and memory_bytes > 0,
            "SCAN_FRONTIER",
            "Invalid frontier budget",
        )
        self.workspace = workspace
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

    def append(self, path):
        encoded = os.fsencode(path)
        require(
            0 < len(encoded) <= MAX_PATH_BYTES,
            "SCAN_PATH",
            "Directory path exceeds traversal bound",
        )
        record = encoded + len(encoded).to_bytes(4, "big")
        if not self.spilled and self.bytes + len(record) > self.memory_bytes:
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
        return Path(os.fsdecode(encoded))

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
