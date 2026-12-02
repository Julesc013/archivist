"""Application adapter for the independent reader's owned storage exercise."""

from __future__ import annotations

from pathlib import Path

from . import recovery
from .util import no_links, require


def probe(path, role="staging", progress=None):
    """Exercise current filesystem APIs, not physical durability or drive health."""
    require(role in ("staging", "destination", "restore"), "STORAGE_ROLE", "Unknown storage role")
    root = no_links(Path(path))
    require(root.is_dir(), "STORAGE_DIRECTORY", "Storage probe needs an existing directory")
    facts = recovery.filesystem_facts(root)
    require(facts["read_only"] is not True, "STORAGE_READ_ONLY", "Storage volume is read-only")
    require(
        "ltfs" not in str(facts["driver"]).lower(),
        "STORAGE_LTFS",
        "Mounted LTFS uses the exclusive-copy protocol, not a disk publication probe",
    )
    try:
        return recovery.probe_storage(
            root, role, progress.recovery_callback() if progress is not None else None
        )
    except BaseException as primary:
        if progress is not None and hasattr(primary, "storage_probe_cleanup_error"):
            progress.event(
                "WARN",
                "STORAGE_PROBE_CLEANUP_FAILED",
                path=primary.storage_probe_retained_path,
                error=primary.storage_probe_cleanup_error,
            )
        raise
