"""Stable medium records and revocable, historical path attachments.

A marker identifies an Archivist medium, not a hardware serial number. Mount
identity and marker bytes must both match before a path authorizes an operation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import quantities
from .util import Problem, digest, hash_file, no_links, now, require, uid


def attachment_digest(store, identifiers, code):
    """Snapshot registered paths from the workspace without touching removable media."""
    selected = {}
    for ident in identifiers:
        row = store.one(
            "SELECT id FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (ident,)
        )
        require(row is not None, code, "Register each selected disk again", destination=ident)
        selected[ident] = row["id"]
    return digest(selected) if selected else None


def guard_duplicate_attachment(store, ident, path, marker_hash):
    """Refuse simultaneous live copies of one marker at different directories."""
    old = store.one(
        "SELECT * FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (ident,)
    )
    if not old or old["path"] == str(path):
        return
    from .destinations import MARKER

    previous = Path(old["path"])
    try:
        marker = no_links(previous / MARKER)
        live = marker.is_file() and hash_file(marker) == marker_hash
        same = live and os.path.samefile(previous, path)
    except (OSError, Problem):
        return  # Historical attachment is offline/unbound; new identity is checked separately.
    require(
        not live or same,
        "DEST_CLONE",
        "This medium marker is already available at another path; copied markers cannot establish two independent media",
        previous_path=str(previous),
        proposed_path=str(path),
        volume_id=ident,
    )


def attach(store, destination, marker):
    """Join a durable marker to catalogue state inside the registration transaction."""
    ident = destination["id"]
    identity = json.loads(destination["identity"])
    existing = store.one("SELECT * FROM volumes WHERE id=?", (ident,))
    if existing:
        require(
            existing["kind"] == destination["kind"]
            and existing["marker_sha256"] == identity["marker_sha256"],
            "DEST_CHANGED",
            "The registered medium marker or recording kind changed",
        )
    stamp = now()
    store.db.execute(
        "INSERT INTO volumes VALUES (?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET label=excluded.label",
        (
            ident,
            destination["kind"],
            destination["label"],
            marker.get("media_id"),
            "ltfs" if destination["kind"] == "ltfs" else "filesystem",
            identity["marker_sha256"],
            marker.get("created", stamp),
        ),
    )
    current = store.one(
        "SELECT * FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (ident,)
    )
    if (
        current
        and current["path"] == destination["path"]
        and current["identity"] == destination["identity"]
    ):
        return current["id"]
    store.db.execute(
        "UPDATE volume_attachments SET detached=? WHERE detached IS NULL AND (path=? OR volume_id=?)",
        (stamp, destination["path"], ident),
    )
    attachment = uid("attach")
    store.db.execute(
        "INSERT INTO volume_attachments VALUES (?,?,?,?,?,NULL)",
        (attachment, ident, destination["path"], destination["identity"], stamp),
    )
    return attachment


def records(store, *, limit=100, offset=0, progress=None):
    from .destinations import check_destination

    result = []
    for row in store.rows(
        "SELECT v.*,d.path,d.enabled,d.capacity,d.max_file,d.reserve FROM volumes v "
        "JOIN destinations d ON d.id=v.id ORDER BY v.created DESC,v.id LIMIT ? OFFSET ?",
        (limit, offset),
    ):
        if progress:
            progress.check()
        row["attachment"] = store.one(
            "SELECT * FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (row["id"],)
        )
        if row["attachment"]:
            row["attachment"]["identity"] = json.loads(row["attachment"]["identity"])
        try:
            check_destination(store, row["id"])
            row["availability"] = "ATTACHED"
            row["error"] = None
        except (OSError, Problem) as exc:
            row["availability"] = "OFFLINE_OR_CHANGED"
            row["error"] = exc.record() if isinstance(exc, Problem) else {"message": str(exc)}
        result.append(quantities.media(row))
    return result


def history(store, ident, *, limit=100, offset=0):
    store.need("destinations", ident)
    rows = store.rows(
        "SELECT * FROM volume_attachments WHERE volume_id=? ORDER BY attached DESC,rowid DESC LIMIT ? OFFSET ?",
        (ident, limit, offset),
    )
    for row in rows:
        row["identity"] = json.loads(row["identity"])
    return rows
