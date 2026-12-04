"""Explicit, in-process control-storage authority. Nothing is persisted as a grant."""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path

from . import storage_capabilities, write_access
from .util import no_links, require

_lock = threading.RLock()
_approved = {}


def review(path):
    root = no_links(Path(path), missing_ok=True)
    facts = storage_capabilities.require_role(root, "workspace")
    access = write_access.review_targets(
        [{"path": str(root), "role": "workspace", "kind": "directory", "create_parents": True}]
    )
    return {
        **access,
        "operation": "open_workspace",
        "workspace": str(root),
        "write_targets": access["targets"],
        "storage_inspection": facts,
        "state": "READ_ONLY_UNTIL_APPROVED",
        "scope": "Control database, locks, job records and scratch under this directory for this process only",
        "media_write_authority": False,
        "os_read_only_changed": False,
    }


def approve(path, approval):
    current = review(path)
    require(
        isinstance(approval, str) and approval == current["approval"],
        "WORKSPACE_APPROVAL_REQUIRED",
        "Review and explicitly approve this control workspace before any files are created or opened for writing",
        review=current,
    )
    with _lock:
        _approved[current["workspace"]] = current
    return current


def rebind_created(path):
    """Pin the newly created owned root without enlarging an approved subtree."""
    key = str(no_links(Path(path)))
    with _lock:
        require(
            key in _approved, "WORKSPACE_APPROVAL_REQUIRED", "Workspace has no current authority"
        )
        original = _approved[key]
    with write_access.authorized_scope(original, original["approval"]):
        current = review(key)
    with _lock:
        _approved[key] = current
    return current


def authority(path):
    key = str(no_links(Path(path), missing_ok=True))
    with _lock:
        result = _approved.get(key)
    require(
        result is not None,
        "WORKSPACE_APPROVAL_REQUIRED",
        "This process has not approved writes to the selected control workspace",
        path=key,
    )
    return result


@contextlib.contextmanager
def scope(path):
    access = authority(path)
    with write_access.authorized_scope(access, access["approval"]):
        yield access


def revoke(path):
    with _lock:
        _approved.pop(str(Path(path).absolute()), None)
