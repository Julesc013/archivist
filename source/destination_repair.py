"""Reviewed correction of an empty, previously misregistered LTFS destination.

Only catalogue/attachment records change. Marker bytes and all filesystem
objects remain untouched; populated or referenced media cannot be relabelled.
"""

from __future__ import annotations

import json

from . import destinations, storage_capabilities, volumes
from .util import canonical, digest, hash_file, json_read, no_links, require


def recipe(store, destination, kind="ltfs", experimental=False, progress=None):
    require(
        kind == "ltfs",
        "DEST_REPAIR_KIND",
        "Only an empty disk-to-LTFS registration correction is supported",
    )
    require(
        experimental is True,
        "LTFS_UNQUALIFIED",
        "Explicitly acknowledge the experimental mounted-LTFS adapter",
    )
    dest, path = destinations.check_destination(store, destination)
    destinations.destination_boundaries(store, path)
    volume = store.one("SELECT * FROM volumes WHERE id=?", (destination,))
    require(volume is not None, "DEST_REPAIR_VOLUME", "The original medium record is missing")
    require(
        dest["kind"] == volume["kind"] == "disk",
        "DEST_REPAIR_KIND",
        "The current registration is not an ordinary disk; inspect its current state",
    )
    marker = no_links(path / destinations.MARKER)
    require(
        marker.stat().st_nlink == 1,
        "DEST_REPAIR_MARKER",
        "An empty-registration correction requires a single-link ownership marker",
    )
    record = json_read(marker)
    marker_sha = hash_file(marker)
    require(
        record.get("format") == "AP20Destination/1"
        and record.get("id") == destination
        and marker_sha == volume["marker_sha256"],
        "DEST_REPAIR_MARKER",
        "The recorded medium marker changed",
    )
    for entry in path.iterdir():
        if progress:
            progress.check()
        require(
            entry.name == destinations.MARKER,
            "DEST_REPAIR_POPULATED",
            "Registration correction is limited to a directory containing only its original ownership marker",
            path=str(entry),
        )
    references = (
        ("replicas", "destination_id"),
        ("artifact_locations", "volume_id"),
        ("staging_members", "volume_id"),
        ("staging_reservations", "volume_id"),
    )
    for table, column in references:
        require(
            store.one(
                "SELECT 1 AS found FROM " + table + " WHERE " + column + "=? LIMIT 1",
                (destination,),
            )
            is None,
            "DEST_REPAIR_REFERENCED",
            "A destination with recorded archive/staging references cannot change recording kind",
            relation=table,
        )
    storage = storage_capabilities.require_role(path, "destination", ltfs=True)
    require(
        "ltfs" in str(storage["filesystem"].get("driver", "")).lower(),
        "NOT_LTFS",
        "The current mounted path is not identified as LTFS",
    )
    identity = destinations.mount_identity(path, "ltfs")
    identity["marker_sha256"] = marker_sha
    if record.get("media_id") is not None:
        identity["media_id"] = record["media_id"]
    volumes.guard_duplicate_attachment(store, destination, path, marker_sha)
    binding = {
        "operation": "repair-empty-ltfs-registration-v1",
        "destination": dest,
        "volume": volume,
        "storage": storage["binding"],
        "new_identity": identity,
    }
    return {
        "destination": destination,
        "path": str(path),
        "previous_kind": "disk",
        "kind": "ltfs",
        "empty": True,
        "marker_sha256": marker_sha,
        "marker_changes": False,
        "storage_inspection": storage,
        "approval": digest(binding),
        "_identity": identity,
        "_marker": record,
    }


def preflight(store, destination, kind="ltfs", experimental=False, progress=None):
    value = recipe(store, destination, kind, experimental, progress)
    return {key: item for key, item in value.items() if not key.startswith("_")}


def execute(store, destination, approval, kind="ltfs", experimental=False, progress=None):
    value = recipe(store, destination, kind, experimental, progress)
    require(
        approval == value["approval"],
        "APPROVAL_STALE",
        "The empty destination registration changed; review it again",
    )
    if progress:
        progress.check()
    store.db.execute(
        "UPDATE volumes SET kind='ltfs',recording_format='ltfs' WHERE id=?", (destination,)
    )
    store.db.execute(
        "UPDATE destinations SET kind='ltfs',identity=? WHERE id=?",
        (canonical(value["_identity"]).decode(), destination),
    )
    volumes.attach(store, store.need("destinations", destination), value["_marker"])
    # Recheck the new attachment and empty scope before committing catalogue
    # changes. A concurrent arrival is retained and rolls this transaction back.
    _, path = destinations.check_destination(store, destination)
    require(
        no_links(path / destinations.MARKER).stat().st_nlink == 1,
        "DEST_REPAIR_MARKER",
        "The ownership marker acquired another link during correction",
    )
    for entry in path.iterdir():
        if progress:
            progress.check()
        require(
            entry.name == destinations.MARKER,
            "DEST_REPAIR_POPULATED",
            "New contents arrived during registration correction; they were retained",
            path=str(entry),
        )
    store.commit()
    result = {key: item for key, item in value.items() if not key.startswith("_")}
    result.update(
        state="REGISTRATION_CORRECTED",
        identity=json.loads(store.need("destinations", destination)["identity"]),
    )
    return result
