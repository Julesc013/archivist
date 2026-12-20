"""Cooperative control-volume floor and sampled SQLite high-water measurements."""

from __future__ import annotations

import shutil
import stat
import time

from .util import Problem

CATALOGUE_FILES = (
    "workspace.sqlite",
    "workspace.sqlite-wal",
    "workspace.sqlite-shm",
    "workspace.sqlite-journal",
)


def available(root):
    return shutil.disk_usage(root).free


class WorkspaceBudget:
    """Observe the selected control path only. This is not a storage reservation."""

    def __init__(self, root, reserve):
        self.root = root
        self.reserve = reserve
        self.started = time.monotonic()
        self.next_check = 0.0
        self.failed = False
        self.summary = {
            "reserve_bytes": reserve,
            "samples": 0,
            "minimum_free_bytes": None,
            "peak_catalogue_logical_bytes": 0,
            "peak_catalogue_allocated_bytes": 0,
        }

    def after_commit(self):
        """Sample any final WAL growth. Already committed work stays committed."""
        try:
            self.check(force=True)
        except Problem as stop:
            self.summary["post_commit_warning"] = str(stop)
        return dict(self.summary)

    def check(self, *, force=False):
        now = time.monotonic()
        if self.failed or (not force and now < self.next_check):
            return
        self.next_check = now + 0.5
        try:
            free = available(self.root)
            logical = allocated = 0
            for name in CATALOGUE_FILES:
                try:
                    found = (self.root / name).lstat()
                except FileNotFoundError:
                    # Transient SQLite files can disappear during sampling.
                    continue
                if not stat.S_ISREG(found.st_mode):
                    continue
                logical += found.st_size
                blocks = getattr(found, "st_blocks", None)
                if blocks is None or allocated is None:
                    allocated = None
                else:
                    allocated += blocks * 512
        except OSError as exc:
            self.failed = True
            raise Problem(
                "WORKSPACE_SPACE",
                "Cannot inspect free space on the control volume",
                reason=str(exc),
            ) from exc
        data = self.summary
        if not data["samples"]:
            data["initial_catalogue_logical_bytes"] = logical
        data["last_catalogue_logical_bytes"] = logical
        data["elapsed_ms"] = int((now - self.started) * 1000)
        data["samples"] += 1
        data["minimum_free_bytes"] = (
            free if data["minimum_free_bytes"] is None else min(data["minimum_free_bytes"], free)
        )
        data["peak_catalogue_logical_bytes"] = max(data["peak_catalogue_logical_bytes"], logical)
        data["peak_growth_bytes"] = (
            data["peak_catalogue_logical_bytes"] - data["initial_catalogue_logical_bytes"]
        )
        prior = data["peak_catalogue_allocated_bytes"]
        data["peak_catalogue_allocated_bytes"] = (
            None if allocated is None or prior is None else max(prior, allocated)
        )
        if free <= self.reserve:
            self.failed = True
            raise Problem(
                "WORKSPACE_SPACE",
                "Control volume reached the free-space threshold. Free space before starting a new attempt.",
                free_bytes=free,
                control_space=dict(data),
            )
