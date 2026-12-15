"""Explicit, in-process control-storage authority. Nothing is persisted as a grant."""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path

from . import source_media, storage_capabilities, write_access
from .util import no_links, require

_lock = threading.RLock()
_approved = {}


def review(path, *, protected_sources=None):
    root = no_links(Path(path), missing_ok=True)
    policy = source_media.bootstrap(root, protected_sources)
    facts = storage_capabilities.require_role(root, "workspace")
    access = write_access.review_targets(
        [{"path": str(root), "role": "workspace", "kind": "directory", "create_parents": True}],
        source_media_policy=policy,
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
        "source_protection": policy["policy"],
    }


def approve(path, approval, *, protected_sources=None):
    current = review(path, protected_sources=protected_sources)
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
        source_media.persist_initial(original["source_media_policy"])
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
    recorded = access["source_media_policy"]
    current = source_media.read(path)
    if not recorded["pending_initial"] or current != source_media.empty():
        require(
            current["revision"] >= recorded["policy"]["revision"],
            "SOURCE_MEDIA_CHANGED",
            "Source-media protection revision moved backwards",
        )
        require(
            current["revision"] != recorded["policy"]["revision"] or current == recorded["policy"],
            "SOURCE_MEDIA_CHANGED",
            "Source-media protection changed without a new revision",
        )
        if current != recorded["policy"] or recorded["pending_initial"]:
            access = write_access.bind_source_policy(access, source_media.binding(path, current))
            with _lock:
                _approved[str(no_links(Path(path), missing_ok=True))] = access
    with write_access.authorized_scope(access, access["approval"]):
        yield access


def revoke(path):
    with _lock:
        _approved.pop(str(Path(path).absolute()), None)


def review_workspace(workspace=None, protected_sources=None):
    from .compat import require_runtime
    from .store import default_workspace

    require_runtime()
    return review(workspace or default_workspace(), protected_sources=protected_sources)
