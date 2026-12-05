"""Explicitly owned, read-only Btrfs snapshots with durable cleanup evidence.

Only one native subvolume is frozen. Nested subvolumes and mounts are refused;
separately created snapshots do not establish a simultaneous multi-source view.
The caller supplies the usual workspace writer lock for mutation operations.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import snapshot_ioctl
from .tooling import run_tool
from . import native_command_recipes
from .util import (
    Problem,
    atomic_json,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    json_read,
    no_links,
    now,
    require,
    root_identity,
    uid,
    within,
)

FORMAT = "ArchivistFilesystemSnapshot/1"
MARKER = ".archivist-snapshot.json"
RECORDS = "filesystem-snapshots"
UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")


def _collection(store):
    return store.db.execute("SELECT value FROM meta WHERE key='collection_id'").fetchone()[0]


def capabilities() -> dict:
    return {
        "adapter": "btrfs",
        "platform_supported": sys.platform.startswith("linux"),
        "tools": {name: shutil.which(name) for name in ("btrfs", "findmnt")},
        "scope": "one native subvolume; nested subvolumes and mounts are refused",
        "application_consistent": False,
        "safe_cleanup": snapshot_ioctl.capabilities(),
    }


def _tools():
    result = capabilities()
    require(result["platform_supported"], "SNAPSHOT_PLATFORM", "This adapter requires Linux Btrfs")
    for name, path in result["tools"].items():
        require(path, "SNAPSHOT_TOOL", "Snapshot tool is unavailable", tool=name)
    return result["tools"]


def _query(argv, progress=None, timeout=30, *, write_targets=()):
    result = run_tool(
        argv,
        timeout=timeout,
        progress=progress,
        env={"LC_ALL": "C"},
        output_limit=65536,
        write_targets=write_targets,
    )
    require(
        result.returncode == 0,
        "SNAPSHOT_TOOL_FAILED",
        "Btrfs query or operation failed; check permissions and filesystem support",
        tool_result=result.record(),
    )
    return result


def _filesystem(path, tools, progress=None):
    result = _query(
        native_command_recipes.filesystem_query(tools["findmnt"], path),
        progress,
    )
    try:
        rows = json.loads(result.stdout)["filesystems"]
        require(
            isinstance(rows, list) and len(rows) == 1,
            "SNAPSHOT_FILESYSTEM",
            "Ambiguous filesystem identity",
        )
        row = rows[0]
        require(
            row.get("fstype") == "btrfs"
            and isinstance(row.get("uuid"), str)
            and UUID.fullmatch(row["uuid"]),
            "SNAPSHOT_FILESYSTEM",
            "An identified native Btrfs filesystem is required",
        )
        return {
            "uuid": row["uuid"].lower(),
            "read_only": "ro" in str(row.get("options", "")).split(","),
        }
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Problem("SNAPSHOT_FILESYSTEM", "Invalid filesystem identity response") from exc


def _subvolume(path, tools, progress=None):
    result = _query(native_command_recipes.subvolume_query(tools["btrfs"], path), progress)
    fields = {}
    for line in result.stdout.splitlines():
        if ":" in line:
            key, value = line.strip().split(":", 1)
            if key in (
                "UUID",
                "Parent UUID",
                "Subvolume ID",
                "Flags",
                "Creation time",
                "Generation",
                "Gen at creation",
            ):
                require(key not in fields, "SNAPSHOT_IDENTITY", "Ambiguous subvolume identity")
                fields[key] = value.strip()
    require(
        UUID.fullmatch(fields.get("UUID", ""))
        and all(
            fields.get(key, "").isdigit() and len(fields[key]) <= 20
            for key in ("Subvolume ID", "Generation", "Gen at creation")
        )
        and (fields.get("Parent UUID") == "-" or UUID.fullmatch(fields.get("Parent UUID", ""))),
        "SNAPSHOT_IDENTITY",
        "Cannot identify the exact native subvolume; filesystem top-level roots are unsupported",
    )
    return {
        "uuid": fields["UUID"].lower(),
        "parent_uuid": fields["Parent UUID"].lower(),
        "subvolume_id": int(fields["Subvolume ID"]),
        "read_only": "readonly" in fields.get("Flags", "").replace("-", "").lower(),
        "creation_time": fields.get("Creation time"),
        "generation": int(fields["Generation"]),
        "creation_generation": int(fields["Gen at creation"]),
    }


def _no_nested(path, tools, progress=None):
    result = _query(
        native_command_recipes.subvolume_query(tools["btrfs"], path, nested=True), progress
    )
    require(
        not result.stdout.strip(),
        "SNAPSHOT_NESTED",
        "Btrfs snapshots are not recursive; select a subvolume without nested subvolumes",
        nested=result.stdout[:4096],
    )
    with open("/proc/self/mountinfo", "rb") as stream:
        raw = stream.read(8 * 1024 * 1024 + 1)
    require(len(raw) <= 8 * 1024 * 1024, "SNAPSHOT_MOUNTS", "Mount table exceeds the checked limit")
    for line in raw.decode("utf-8", "surrogateescape").splitlines():
        fields = line.split()
        require(len(fields) >= 6, "SNAPSHOT_MOUNTS", "Malformed mount identity record")
        mount = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4])
        candidate = Path(mount)
        require(
            candidate == path or not within(candidate, path),
            "SNAPSHOT_NESTED_MOUNT",
            "A nested filesystem would be absent from the snapshot",
            mount=str(candidate),
        )


def _record_path(store, snapshot_id):
    require(
        isinstance(snapshot_id, str) and re.fullmatch(r"fsnap-[0-9a-f]{16}", snapshot_id),
        "SNAPSHOT_ID",
        "Invalid filesystem snapshot identifier",
    )
    return no_links(store.root / RECORDS / (snapshot_id + ".json"), missing_ok=True)


def _load(store, snapshot_id):
    record = json_read(_record_path(store, snapshot_id), limit=1048576)
    require(
        isinstance(record, dict)
        and record.get("format") == FORMAT
        and record.get("id") == snapshot_id
        and record.get("collection_id") == _collection(store),
        "SNAPSHOT_RECORD",
        "Snapshot ownership evidence does not belong to this workspace",
    )
    require(
        record.get("record_sha256")
        == digest({key: value for key, value in record.items() if key != "record_sha256"})
        and record.get("state") in ("CREATING", "FAILED", "READY", "REMOVING", "REMOVED")
        and all(
            isinstance(record.get(key), str)
            and len(record[key]) <= 32768
            and Path(record[key]).is_absolute()
            for key in ("source", "container", "path")
        )
        and record["path"] == str(Path(record["container"]) / "root")
        and isinstance(record.get("source_identity"), dict)
        and isinstance(record["source_identity"].get("uuid"), str)
        and UUID.fullmatch(record["source_identity"]["uuid"])
        and isinstance(record.get("filesystem_uuid"), str)
        and UUID.fullmatch(record["filesystem_uuid"])
        and isinstance(record.get("container_identity"), dict)
        and isinstance(record["container_identity"].get("inode"), str)
        and (
            record.get("snapshot_identity") is None or isinstance(record["snapshot_identity"], dict)
        )
        and (record["state"] != "READY" or record.get("snapshot_identity")),
        "SNAPSHOT_RECORD",
        "Snapshot ownership evidence is incomplete or its checksum changed",
    )
    return record


def _save(store, record):
    path = _record_path(store, record["id"])
    record["updated_at"] = now()
    record["record_sha256"] = digest(
        {key: value for key, value in record.items() if key != "record_sha256"}
    )
    require(
        len(canonical(record)) <= 1048576,
        "SNAPSHOT_RECORD",
        "Snapshot evidence exceeds its one-MiB record limit",
    )
    atomic_json(path, record)


def _marker(record):
    return {
        "format": FORMAT,
        "id": record["id"],
        "collection_id": record["collection_id"],
        "source_uuid": record["source_identity"]["uuid"],
        "container": record["container"],
    }


def _owned(store, record, tools, progress=None):
    container = no_links(Path(record["container"]), missing_ok=True)
    require(
        container.is_absolute()
        and disjoint(container, store.root)
        and disjoint(container, Path(record["source"])),
        "SNAPSHOT_OVERLAP",
        "Snapshot container must remain separate from its source and workspace",
    )
    root = no_links(container / "root", missing_ok=True)
    if not container.exists():
        require(
            record["state"] in ("REMOVING", "REMOVED"),
            "SNAPSHOT_MISSING",
            "Owned snapshot container is missing",
        )
        return container, root, None
    require(container.is_dir(), "SNAPSHOT_CONTAINER", "Snapshot container is not a directory")
    identity = root_identity(container)
    filesystem = _filesystem(container, tools, progress)
    require(
        identity["inode"] == record.get("container_identity", {}).get("inode")
        and filesystem["uuid"] == record["filesystem_uuid"],
        "SNAPSHOT_CHANGED",
        "Snapshot container identity changed",
    )
    entries = set(os.listdir(container))
    require(
        entries <= {MARKER, "root"},
        "SNAPSHOT_CONTAINER_CHANGED",
        "Unowned files are present in the snapshot container",
    )
    marker = no_links(container / MARKER, missing_ok=True)
    if marker.exists():
        require(
            json_read(marker, limit=16384) == _marker(record),
            "SNAPSHOT_OWNER",
            "Snapshot ownership marker changed",
        )
    else:
        require(
            record["state"] == "REMOVING" and not entries,
            "SNAPSHOT_OWNER",
            "Snapshot ownership marker is missing",
        )
    if not root.exists():
        require(
            record["state"] in ("CREATING", "FAILED", "REMOVING"),
            "SNAPSHOT_MISSING",
            "Recorded snapshot is missing",
        )
        return container, root, None
    root = no_links(root)
    snapshot = _subvolume(root, tools, progress)
    require(
        snapshot["read_only"]
        and snapshot["uuid"] != record["source_identity"]["uuid"]
        and snapshot["parent_uuid"] == record["source_identity"]["uuid"]
        and (not record.get("snapshot_identity") or snapshot == record["snapshot_identity"]),
        "SNAPSHOT_CHANGED",
        "Snapshot UUID, parent identity or read-only state changed",
    )
    _no_nested(root, tools, progress)
    return container, root, snapshot


def preflight_create(store, source, output, progress=None):
    tools = _tools()
    snapshot_ioctl.require_available()
    source = no_links(Path(source))
    container = no_links(Path(output), missing_ok=True)
    require(
        source.is_dir(), "SNAPSHOT_SOURCE", "Snapshot source must be a native subvolume directory"
    )
    require(
        container.parent.is_dir(), "SNAPSHOT_PARENT", "Create the snapshot container's parent first"
    )
    require(
        disjoint(source, container)
        and disjoint(source, store.root)
        and disjoint(container, store.root),
        "SNAPSHOT_OVERLAP",
        "Source, snapshot container and workspace must be separate",
    )
    source_fs = _filesystem(source, tools, progress)
    output_fs = _filesystem(container.parent, tools, progress)
    require(
        source_fs["uuid"] == output_fs["uuid"],
        "SNAPSHOT_FILESYSTEM",
        "Snapshot and source must share one Btrfs filesystem",
    )
    require(
        not output_fs["read_only"], "SNAPSHOT_READ_ONLY", "Snapshot parent filesystem is read-only"
    )
    identity = _subvolume(source, tools, progress)
    # A live source is expected to change before the atomic snapshot is taken.
    # Its UUID identifies the approved source; a frozen snapshot additionally
    # binds generation so RO -> RW -> edit -> RO cannot hide a later mutation.
    identity.pop("generation", None)
    _no_nested(source, tools, progress)
    existing = None
    if container.exists():
        marker = json_read(no_links(container / MARKER), limit=16384)
        require(isinstance(marker, dict), "SNAPSHOT_OWNER", "Invalid snapshot ownership marker")
        existing = _load(store, marker.get("id"))
        require(
            existing["container"] == str(container)
            and existing["source"] == str(source)
            and existing["source_identity"]["uuid"] == identity["uuid"]
            and existing["state"] in ("CREATING", "FAILED", "READY"),
            "SNAPSHOT_CONFLICT",
            "Existing snapshot belongs to a different source or lifecycle",
        )
        _owned(store, existing, tools, progress)
    review = {
        "operation": "filesystem_snapshot_create",
        "adapter": "btrfs",
        "source": str(source),
        "source_identity": identity,
        "output": str(container),
        "path": str(container / "root"),
        "parent_identity": root_identity(container.parent),
        "filesystem_uuid": source_fs["uuid"],
        "reuse_snapshot_id": existing["id"] if existing else None,
        "reuse_created_at": existing.get("created_at") if existing else None,
        "consistency": {
            "scope": "single-btrfs-subvolume",
            "application_consistent": False,
            "nested_subvolumes": "refused",
        },
    }
    return {**review, "approval": digest(review)}


def create(store, source, output, progress, approval):
    review = preflight_create(store, source, output, progress)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Snapshot creation requires current confirmation",
        required=review["approval"],
    )
    tools = _tools()
    container, root = Path(review["output"]), Path(review["path"])
    if review["reuse_snapshot_id"]:
        record = _load(store, review["reuse_snapshot_id"])
        _, _, snapshot = _owned(store, record, tools, progress)
        if snapshot:
            record.update(state="READY", snapshot_identity=snapshot)
            _save(store, record)
            return {**record, "reused": True}
    else:
        record = {
            "format": FORMAT,
            "id": uid("fsnap"),
            "collection_id": _collection(store),
            "state": "CREATING",
            "created_at": now(),
            "source": review["source"],
            "source_identity": review["source_identity"],
            "container": str(container),
            "path": str(root),
            "filesystem_uuid": review["filesystem_uuid"],
            "consistency": review["consistency"],
        }
        # Reserve the container before a native command can interpret an existing
        # destination directory as an invitation to create another child.
        container.mkdir(mode=0o700)
        record["container_identity"] = root_identity(container)
        with (container / MARKER).open("xb") as stream:
            stream.write(canonical(_marker(record)) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        fsync_dir(container)
        _save(store, record)
    try:
        if progress:
            progress.phase("Freeze Btrfs subvolume")
            progress.check()
        require(not root.exists(), "SNAPSHOT_CONFLICT", "Snapshot output already exists")
        result = _query(
            native_command_recipes.snapshot_create(tools["btrfs"], review["source"], root),
            progress,
            timeout=300,
            write_targets=(root,),
        )
        _, _, snapshot = _owned(store, record, tools, progress)
        require(snapshot is not None, "SNAPSHOT_MISSING", "Snapshot command produced no subvolume")
        # Recheck nested source mounts after creation rather than silently losing
        # a subtree that appeared between review and the kernel snapshot call.
        _no_nested(Path(review["source"]), tools, progress)
        record.update(state="READY", snapshot_identity=snapshot, creation_evidence=result.record())
        _save(store, record)
        return {**record, "reused": False}
    except BaseException as exc:
        record.update(
            state="FAILED",
            error=exc.record() if isinstance(exc, Problem) else {"message": str(exc)},
        )
        try:
            _save(store, record)
        except Exception as cleanup_error:
            if isinstance(exc, Problem):
                exc.detail["snapshot_journal_error"] = str(cleanup_error)
        if isinstance(exc, Problem):
            exc.detail.update(snapshot_id=record["id"], retained_container=str(container))
        raise


def inspect(store, snapshot_id, progress=None):
    record = _load(store, snapshot_id)
    require(
        record["state"] == "READY",
        "SNAPSHOT_STATE",
        "Snapshot is not ready for scanning",
        state=record["state"],
    )
    _, _, snapshot = _owned(store, record, _tools(), progress)
    require(snapshot is not None, "SNAPSHOT_MISSING", "Snapshot is unavailable")
    return record


def list_snapshots(store, limit=100, offset=0):
    require(
        type(limit) is int and 1 <= limit <= 1000 and type(offset) is int and offset >= 0,
        "PAGE",
        "Invalid snapshot page",
    )
    directory = no_links(store.root / RECORDS, missing_ok=True)
    paths = sorted(directory.glob("fsnap-*.json")) if directory.exists() else []
    return {
        "total": len(paths),
        "rows": [_load(store, path.stem) for path in paths[offset : offset + limit]],
        "availability_checked": False,
    }


def preflight_remove(store, snapshot_id, progress=None):
    record = _load(store, snapshot_id)
    if record["state"] == "REMOVED":
        review = {
            "operation": "filesystem_snapshot_remove",
            "id": snapshot_id,
            "already_removed": True,
        }
    else:
        snapshot_ioctl.require_available()
        container, root, snapshot = _owned(store, record, _tools(), progress)
        review = {
            "operation": "filesystem_snapshot_remove",
            "id": snapshot_id,
            "container": str(container),
            "path": str(root),
            "snapshot_identity": snapshot,
            "container_identity": record["container_identity"],
            "already_removed": False,
            "effect": "Delete only this owned snapshot; future builds using it will require another source",
        }
    return {**review, "approval": digest(review)}


def remove(store, snapshot_id, progress, approval):
    review = preflight_remove(store, snapshot_id, progress)
    require(
        approval == review["approval"],
        "APPROVAL",
        "Snapshot removal requires current confirmation",
        required=review["approval"],
    )
    record = _load(store, snapshot_id)
    if review["already_removed"]:
        return record
    container, root = Path(review["container"]), Path(review["path"])
    record["state"] = "REMOVING"
    _save(store, record)
    if review["snapshot_identity"] is not None:
        # No recursive delete, no cleanup inferred from a name, no source delete.
        _owned(store, record, _tools(), progress)
        record["snapshot_identity"] = review["snapshot_identity"]
        _save(store, record)
        record["removal_evidence"] = snapshot_ioctl.remove(record, progress).record()
        require(not root.exists(), "SNAPSHOT_REMOVE", "Snapshot remains present after deletion")
    elif container.exists():
        # A crash can occur after the unlink ioctl but before filesystem sync.
        # Complete that sync before discarding the ownership marker on retry.
        record["removal_evidence"] = snapshot_ioctl.remove(
            record, progress, sync_only=True
        ).record()
    if container.exists():
        _owned(store, record, _tools(), progress)
        marker = no_links(container / MARKER, missing_ok=True)
        if marker.exists():
            require(
                json_read(marker, limit=16384) == _marker(record),
                "SNAPSHOT_OWNER",
                "Snapshot marker changed during cleanup",
            )
            marker.unlink()
        container.rmdir()
        fsync_dir(container.parent)
    record.update(state="REMOVED", removed_at=now())
    _save(store, record)
    return record
