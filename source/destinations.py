"""Disk and explicitly experimental mounted-LTFS replicas. Never opens tape devices."""

from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from . import (
    archive_html,
    capacity,
    catalogue_format,
    kit_publication,
    ltfs_publication,
    quantities,
    recovery,
    replica_kit,
    replicas,
    storage_capabilities,
    storage_probe,
    volumes,
    workspace_budget,
    write_access,
)
from .artifacts import recovery_progress
from .disk_stream import DiskStream
from .replica_kit import readme_bytes, selected_index
from .tooling import run_tool
from .util import (
    atomic_json,
    canonical,
    digest,
    disjoint,
    ensure_directories,
    fsync_dir,
    hash_file,
    json_read,
    kit_file,
    locked,
    no_links,
    now,
    require,
    root_identity,
    uid,
)

MARKER = replicas.MARKER
DATA = replicas.DATA


def prepare_exclusive_kit(root, index, refs, kit, folder):
    """Generate bounded controls on staging disk; never rename on LTFS."""
    (folder / "README.txt").write_bytes(
        readme_bytes(no_links(root / "README.txt"), kit["files"]["README.txt"], index["scope"])
    )
    catalogue_format.write(folder / "ARCHIVE.json", index)
    paths = {"RESTORE.py": no_links(root / "RESTORE.py")}
    names = ["README.txt", "ARCHIVE.json"]
    if index.get("human_manifest") == "ARCHIVE.html":
        archive_html.write_catalogue(root, index, output_root=folder)
        names.append("ARCHIVE.html")
    paths.update({name: folder / name for name in names})
    hashes = {name: hash_file(path) for name, path in paths.items()}
    require(
        hashes["RESTORE.py"] == kit["files"]["RESTORE.py"],
        "COPY_KIT_CHANGED",
        "Sealed recovery helper changed after preflight",
    )

    def seals():
        if "catalogue_layout" in index:
            yield from sorted(hashes.items())
            for ref in refs:
                yield ref["receipt"], ref["receipt_sha256"]
        else:
            # Retain original lexical order for resumable inline copies.
            hashes.update({ref["receipt"]: ref["receipt_sha256"] for ref in refs})
            yield from sorted(hashes.items())

    kit_publication.write_seals(folder / "SHA256SUMS", seals(), index=index)
    paths["SHA256SUMS"] = folder / "SHA256SUMS"
    return {
        name: {"source": path, "size": path.stat().st_size, "sha256": hash_file(path)}
        for name, path in paths.items()
    }


def exclusive_replica(index, context, destination):
    """Deterministic receipt bytes; written only after successful content readback."""
    return {
        "format": "AP20Replica/1",
        "id": context.owner["replica_id"],
        "build_id": index["build_id"],
        "destination_id": destination,
        "approval": index["copy_approval"],
        "created": context.owner["created"],
        "state": "COPY_READBACK",
        "verification": {
            "state": "CONTENTS_VERIFIED",
            "packages": len(index["packages"]),
            "catalogue_sha256": catalogue_format.checksum(index),
            "publication_state": "INCOMPLETE",
            "method": "Full encoded checksums, decoded TAR members and preservation metadata checked before commit",
        },
        "finalization": "Exclusive objects closed and fsynced; COMMIT.json binds readback. Safely unmount/remount and independently verify before relying on a cartridge.",
    }


def exclusive_commit(index, context, root, replica_sha256=None):
    return {
        "format": "AP20Commit/1",
        "state": "COMMITTED",
        "approval": index["copy_approval"],
        "catalogue_sha256": hash_file(root / "ARCHIVE.json"),
        "seal_sha256": hash_file(root / "SHA256SUMS"),
        "copy_sha256": context.marker_sha256,
        "replica_sha256": replica_sha256 or hash_file(root / "REPLICA.json"),
    }


def exclusive_copy_credit(store, root, final, files, index, kit, approval, dest, progress):
    context = ltfs_publication.load(final, approval, dest["id"], max_file=dest["max_file"])
    if context is None:
        return {"package_bytes": 0, "metadata_bytes": 0}
    package_bytes = sum(
        ltfs_publication.checked_prefix(
            no_links(root.joinpath(*name.split("/"))),
            final.joinpath(*name.split("/")),
            expected,
            progress,
            context,
        )
        for name, expected in files.items()
    )
    metadata_bytes = ltfs_publication.metadata_bytes(context)
    with tempfile.TemporaryDirectory(prefix=".ltfs-review-", dir=store.root) as temporary:
        folder = Path(temporary)
        controls = prepare_exclusive_kit(root, index, index["packages"], kit, folder)
        for name, expected in controls.items():
            metadata_bytes += ltfs_publication.checked_prefix(
                expected["source"], final / name, expected, progress, context
            )
        receipt_path = no_links(final / "REPLICA.json", missing_ok=True)
        if receipt_path.exists():
            receipt_data = canonical(exclusive_replica(index, context, dest["id"])) + b"\n"
            # Credit only a sealed kit and an owned, hash-bound receipt. Copy
            # still repeats full readback and compares the generated receipt.
            recovery.validate_kit(
                final,
                index,
                progress=recovery_progress(progress),
                _pending_copy={
                    "root": str(final),
                    "approval": approval,
                    "catalogue_sha256": controls["ARCHIVE.json"]["sha256"],
                    "copy_sha256": context.marker_sha256,
                },
            )
            for name, data in (
                ("REPLICA.json", receipt_data),
                (
                    "COMMIT.json",
                    canonical(
                        exclusive_commit(
                            index, context, final, hashlib.sha256(receipt_data).hexdigest()
                        )
                    )
                    + b"\n",
                ),
            ):
                source = folder / name
                source.write_bytes(data)
                metadata_bytes += ltfs_publication.checked_prefix(
                    source,
                    final / name,
                    {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()},
                    progress,
                    context,
                )
    return {"package_bytes": package_bytes, "metadata_bytes": metadata_bytes}


def mount_identity(path, kind):
    value = root_identity(path)
    if kind == "ltfs":
        require(
            sys.platform.startswith("linux"),
            "LTFS_PLATFORM",
            "Archivist only provides an experimental Linux mounted-LTFS adapter",
        )
        exe = shutil.which("findmnt")
        require(
            exe is not None,
            "FINDMNT_MISSING",
            "findmnt is required to identify the mounted filesystem",
        )
        p = run_tool(
            [exe, "--json", "--target", str(path), "--output", "TARGET,SOURCE,FSTYPE,OPTIONS"],
            timeout=10,
            output_limit=65536,
        )
        require(
            p.returncode == 0 and not p.truncated,
            "MOUNT_UNKNOWN",
            "Cannot identify the mounted filesystem within its evidence bound",
        )
        rows = json.loads(p.stdout).get("filesystems", [])
        require(
            isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict),
            "MOUNT_UNKNOWN",
            "A unique mounted filesystem was not reported",
        )
        m = rows[0]
        require(
            "ltfs" in str(m.get("fstype", "")).lower(),
            "NOT_LTFS",
            "Directory is not identified as an LTFS mount",
            filesystem=m.get("fstype"),
        )
        require(
            "ro" not in str(m.get("options", "")).split(","), "READ_ONLY", "LTFS mount is read-only"
        )
        value["mount"] = {k: m.get(k) for k in ("target", "source", "fstype")}
    return value


def destination_boundaries(store, path):
    """A missing/offline source retains its path reservation for write safety."""
    require(
        disjoint(path, store.root),
        "DEST_WORKSPACE",
        "Destination must be separate from the workspace",
    )
    for recorded in store.source_roots():
        require(
            disjoint(path, Path(recorded)),
            "DEST_SOURCE",
            "Destination must not overlap a recorded source directory, including an offline source",
            source=recorded,
        )


def preflight_register(store, **arguments):
    return register(store, **arguments, _preflight=True)


def register(
    store,
    path,
    label,
    kind="disk",
    capacity=None,
    max_file=None,
    reserve=0,
    experimental=False,
    media_id=None,
    _preflight=False,
):
    require(
        kind in ("disk", "ltfs"),
        "DEST_KIND",
        "Choose disk or mounted ltfs; raw tape/optical burning are not implemented",
    )
    require(
        kind != "ltfs" or experimental,
        "LTFS_UNQUALIFIED",
        "Explicitly acknowledge experimental mounted-LTFS support; physical hardware has not been qualified",
    )
    require(
        media_id is None
        or (
            isinstance(media_id, str)
            and 0 < len(media_id) <= 256
            and media_id.strip() == media_id
            and media_id.isprintable()
        ),
        "MEDIA_ID",
        "Media identity must be a nonempty printable label of at most 256 characters",
    )
    require(reserve is not None, "CAPACITY", "Specify a nonnegative reserve")
    for value in (capacity, max_file, reserve):
        require(
            value is None or (type(value) is int and 0 <= value <= quantities.MAX_AGGREGATE),
            "CAPACITY",
            "Invalid capacity value",
        )
    require(
        capacity is None or reserve < capacity, "CAPACITY", "Reserve must be smaller than capacity"
    )
    path = no_links(Path(path), missing_ok=(kind == "disk"))
    destination_boundaries(store, path)
    storage_capabilities.require_role(path, "destination", ltfs=(kind == "ltfs"))
    if _preflight:
        marker = no_links(path / MARKER, missing_ok=True)
        value = {
            "operation": "destination",
            "path": str(path),
            "label": label,
            "kind": kind,
            "capacity": capacity,
            "max_file": max_file,
            "reserve": reserve,
            "experimental": experimental,
            "media_id": media_id,
            "existing_marker_sha256": hash_file(marker) if marker.exists() else None,
            "effect": "Register this selected destination and create its ownership marker only if absent; no archive copy is authorized",
        }
        return {**value, "approval": digest(value)}
    write_access.require_write(path, "destination")
    path.mkdir(parents=True, exist_ok=True)
    storage_capabilities.require_role(path, "destination", ltfs=(kind == "ltfs"))
    identity = mount_identity(path, kind)
    marker = no_links(path / MARKER, missing_ok=True)
    if marker.exists():
        record = json_read(marker)
        require(
            record.get("format") == "AP20Destination/1",
            "DEST_MARKER",
            "Unrecognised destination marker",
        )
        ident = record["id"]
        require(
            media_id is None or media_id == record.get("media_id"),
            "MEDIA_ID_CHANGED",
            "Existing medium marker has a different media identity; it was not replaced",
        )
    else:
        ident = uid("dest")
        record = {"format": "AP20Destination/1", "id": ident, "label": label, "created": now()}
        if media_id is not None:
            record["media_id"] = media_id
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if kind == "ltfs":
            # LTFS also uses append intent to prevent internal overwrite mode.
            flags |= os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(str(marker), flags, 0o600)
        with os.fdopen(descriptor, "wb") as out:
            out.write(canonical(record) + b"\n")
            out.flush()
            os.fsync(out.fileno())
        fsync_dir(path)
    identity["marker_sha256"] = hash_file(marker)
    if record.get("media_id") is not None:
        identity["media_id"] = record["media_id"]
    volumes.guard_duplicate_attachment(store, ident, path, identity["marker_sha256"])
    store.db.execute(
        "INSERT INTO destinations VALUES (?,?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET label=excluded.label,path=excluded.path,kind=excluded.kind,identity=excluded.identity,capacity=excluded.capacity,max_file=excluded.max_file,reserve=excluded.reserve,enabled=1",
        (
            ident,
            label,
            str(path),
            kind,
            canonical(identity).decode(),
            quantities.encode(capacity) if capacity is not None else None,
            quantities.encode(max_file) if max_file is not None else None,
            quantities.encode(reserve),
        ),
    )
    volumes.attach(store, store.need("destinations", ident), record)
    store.commit()
    return store.need("destinations", ident)


def check_destination(store, ident):
    dest = store.need("destinations", ident)
    require(
        dest["enabled"],
        "DEST_UNBOUND",
        "Imported destination is unbound; explicitly register it again",
    )
    path = no_links(Path(dest["path"]))
    require(path.is_dir(), "DEST_OFFLINE", "Destination is unavailable")
    actual = mount_identity(path, dest["kind"])
    marker = no_links(path / MARKER)
    actual["marker_sha256"] = hash_file(marker)
    expected = json.loads(dest["identity"])
    if "media_id" in expected:
        actual["media_id"] = json_read(marker).get("media_id")
    require(
        actual == expected,
        "DEST_CHANGED",
        "Destination identity or marker changed; no write was started",
    )
    attachment = store.one(
        "SELECT * FROM volume_attachments WHERE volume_id=? AND detached IS NULL", (ident,)
    )
    require(
        attachment is not None
        and attachment["path"] == str(path)
        and attachment["identity"] == canonical(actual).decode(),
        "DEST_CHANGED",
        "This medium has no current matching path attachment; register the attached medium again",
    )
    dest["attachment_id"] = attachment["id"]
    return dest, path


def _walk_error(error):
    raise error


def tree_size(path, *, incoming=None, progress=None, measure=True):
    """Include unfinished data in the budget and check legacy debris on the same walk."""
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path, followlinks=False, onerror=_walk_error):
        if progress:
            progress.check()
        directory = no_links(Path(root))
        inspect = incoming is not None and (directory == incoming or incoming in directory.parents)
        for name in files:
            if inspect:
                # Older writers left temporary files beside the package.
                require(
                    not re.search(r"\.(partial|updating)-[0-9a-f]{8}$", name),
                    "COPY_CONFLICT",
                    "Unclaimed temporary file in the incoming copy. Preserve it for inspection and review a different destination.",
                    path=str(directory / name),
                )
            if measure:
                total += no_links(directory / name).stat().st_size
    return total


def partial_copy_credit(
    partial, files, expected_index, source_kit, approval, destination, progress, root, stream
):
    """Credit only checked objects owned by this exact interrupted copy.

    Unrecognised files and interrupted temporary writes remain charged by
    tree_size(). Credit is byte accounting, never evidence of readback success;
    copy() still performs its complete content verification before publication.
    """
    if not partial.exists():
        return {"package_bytes": 0, "metadata_bytes": 0}
    partial = no_links(partial)
    require(partial.is_dir(), "COPY_CONFLICT", "Partial copy path is not a directory")
    marker = partial / "COPY.json"
    if not marker.exists():
        require(
            not any(partial.iterdir()),
            "COPY_CONFLICT",
            "Nonempty partial copy has no ownership marker; refusing adoption",
        )
        return {"package_bytes": 0, "metadata_bytes": 0}
    marker = no_links(marker)
    state = json_read(marker, 16384)
    require(
        isinstance(state, dict)
        and state.get("format") == "AP20Copy/1"
        and state.get("approval") == approval
        and state.get("state") in ("INCOMPLETE", "COMPLETE"),
        "COPY_CONFLICT",
        "Partial copy belongs to a different operation",
    )
    stream.inspect(state, root, files, source_kit, progress)
    package_bytes = 0
    for name, expected in files.items():
        path = no_links(partial.joinpath(*name.split("/")), missing_ok=True)
        if not path.exists():
            continue
        require(
            path.is_file()
            and path.stat().st_size == expected["size"]
            and recovery.file_hash(path, recovery_progress(progress), "Check copied object")
            == expected["sha256"],
            "COPY_CONFLICT",
            "Existing partial object differs; refusing capacity credit or overwrite",
            path=name,
        )
        package_bytes += expected["size"]
    metadata_bytes = marker.stat().st_size
    seal = partial / "SHA256SUMS"
    if seal.exists():
        verified = recovery.validate_kit(partial, progress=recovery_progress(progress))
        require(
            verified["index"] == expected_index,
            "COPY_CONFLICT",
            "Partial recovery catalogue differs from this copy selection",
        )
        require(
            verified["files"]["RESTORE.py"] == source_kit["files"]["RESTORE.py"],
            "COPY_CONFLICT",
            "Partial recovery helper differs from the sealed source helper",
        )
        # Receipts have already been credited as package objects. The seal is
        # validated structurally and against all covered kit/receipt hashes.
        names = {"ARCHIVE.json", "README.txt", "RESTORE.py", "ARCHIVE.html"} & verified[
            "files"
        ].keys()
        metadata_bytes += sum(no_links(partial / name).stat().st_size for name in names)
        metadata_bytes += no_links(seal).stat().st_size
    else:
        # An interrupted first kit write is not yet a sealed kit. Its helper is
        # independently hash-checkable; other unfinished metadata gets no credit.
        helper = no_links(partial / "RESTORE.py", missing_ok=True)
        if helper.exists():
            require(
                helper.is_file() and hash_file(helper) == source_kit["files"]["RESTORE.py"],
                "COPY_CONFLICT",
                "Unsealed partial recovery helper differs from the source",
            )
            metadata_bytes += helper.stat().st_size
    receipt_path = partial / "REPLICA.json"
    if receipt_path.exists():
        receipt_path = no_links(receipt_path)
        receipt = json_read(receipt_path)
        require(
            isinstance(receipt, dict)
            and receipt.get("format") == "AP20Replica/1"
            and receipt.get("build_id") == expected_index["build_id"]
            and receipt.get("destination_id") == destination
            and receipt.get("approval") == approval
            and receipt.get("state") == "COPY_READBACK"
            and re.fullmatch(r"replica-[0-9a-f]{16}", str(receipt.get("id"))) is not None,
            "COPY_CONFLICT",
            "Partial replica receipt belongs to a different operation",
        )
        require(
            seal.is_file(), "COPY_CONFLICT", "Partial replica receipt has no sealed recovery kit"
        )
        metadata_bytes += receipt_path.stat().st_size
    require(
        state["state"] != "COMPLETE" or receipt_path.is_file(),
        "COPY_CONFLICT",
        "Completed partial copy marker has no replica receipt",
    )
    return {"package_bytes": package_bytes, "metadata_bytes": metadata_bytes}


def copy_recipe(
    store,
    bundle,
    destination,
    packages,
    progress,
    expected_plan_id=None,
    *,
    claims=None,
    source_replica_id=None,
):
    source = None
    if source_replica_id is None:
        root, kit, refs = recovery.inspect_kit(bundle, packages, recovery_progress(progress))
    else:
        require(
            isinstance(bundle, str) and bundle, "REPLICA_PATH", "Choose the source copy directory"
        )
        root, kit, refs, source, _ = replicas.inspect_source(
            store, source_replica_id, bundle, progress, packages=packages, copying=True
        )
        require(
            destination != source["destination_id"],
            "COPY_SAME_MEDIUM",
            "Choose a destination different from the recorded source medium",
        )
    index = kit["index"]
    require(
        expected_plan_id is None
        or (isinstance(expected_plan_id, str) and expected_plan_id == index.get("plan_id")),
        "COPY_PLAN_CHANGED",
        "Selected archive set does not belong to the reviewed allocation plan",
        expected_plan_id=expected_plan_id,
        archive_plan_id=index.get("plan_id"),
    )
    kit_footprint = capacity.recovery_kit_footprint(root)
    dest, path = check_destination(store, destination)
    storage = storage_capabilities.inspect_path(path, "destination")
    require(storage["read_only"] is not True, "DEST_READ_ONLY", "Destination volume is read-only")
    require(
        dest["kind"] == "ltfs" or "ltfs" not in str(storage["filesystem"]["driver"]).lower(),
        "DEST_LTFS_KIND",
        "Register mounted LTFS with its explicit experimental destination kind",
    )
    dest["max_file"] = storage_capabilities.effective_file_limit(dest["max_file"], storage)
    destination_boundaries(store, path)
    require(disjoint(root, path), "COPY_OVERLAP", "Archive set and destination must be separate")
    files = {}
    rows = replica_kit.Rows()
    paged = index.get("catalogue_layout") == recovery.PAGED_CATALOGUE
    for ref in refs:
        r, artifact, manifest = recovery.validate_receipt(
            root, ref, recovery_progress(progress), hash_payload=False
        )
        require(
            dest["max_file"] is None or r["artifact_bytes"] <= dest["max_file"],
            "DEST_FILE_LIMIT",
            "Artifact exceeds the destination file-size limit",
            package=r["package_id"],
        )
        recovery.sidecar_status(root, r, recovery_progress(progress), required=True)
        for item in recovery.package_objects(r, ref):
            name, sha = item["path"], item["sha256"]
            require(
                name not in files, "COPY_DUPLICATE", "Two packages refer to the same stored object"
            )
            files[name] = {
                "sha256": sha,
                "size": no_links(root.joinpath(*name.split("/"))).stat().st_size,
                "package_id": r["package_id"],
            }
            require(
                item["bytes"] is None or item["bytes"] == files[name]["size"],
                "COPY_LENGTH",
                "Package object length differs from its receipt",
                path=name,
            )
            require(
                dest["max_file"] is None or files[name]["size"] <= dest["max_file"],
                "DEST_FILE_LIMIT",
                "Package object exceeds the destination file-size limit",
                path=name,
            )
        if paged:
            rows = rows.add(replica_kit.package_sizes(ref, r))
    selection = {
        "build_id": index["build_id"],
        "plan_fingerprint": index["plan_fingerprint"],
        "packages": refs,
        "destination": destination,
        "identity": dest["identity"],
    }
    key = catalogue_format.selection_digest(selection)
    final = path / DATA / ("replica-" + key[:20])
    partial = final.with_name("." + final.name + ".partial")
    bytes_total = sum(f["size"] for f in files.values())
    exclusive = dest["kind"] == "ltfs"
    if exclusive:
        ltfs_publication.require_available()
    # Direct LTFS creation uses the final root. Disk publication uses a
    # longer private sibling, with the same components below it.
    work = final if exclusive else partial
    stream = DiskStream(partial)

    def write_paths():
        if not exclusive:
            yield stream.scratch_example()
        for name in files:
            progress.check()
            yield work / name

    storage_capabilities.check_archive_paths(storage, work, write_paths())
    expected_index = selected_index(index, refs, kit, exclusive=exclusive, approval=key)
    expected_catalogue = catalogue_format.checksum(expected_index)
    if paged:
        frame = replica_kit.frame(root, expected_index, kit)
        kit_footprint = rows.footprint(frame)
    for name, item in kit_footprint["files"].items():
        size = item["bytes"] if isinstance(item, dict) else item
        require(
            dest["max_file"] is None or size <= dest["max_file"],
            "DEST_FILE_LIMIT",
            "Recovery-kit object exceeds the destination file-size limit",
            path=name,
        )
    protocol_bytes = ltfs_publication.metadata_budget(len(files) + 7) if exclusive else 0
    credit = (
        exclusive_copy_credit(store, root, final, files, expected_index, kit, key, dest, progress)
        if exclusive
        else partial_copy_credit(
            partial, files, expected_index, kit, key, destination, progress, root, stream
        )
    )
    prefix = stream.length if stream.claim and stream.claim["name"] in files else 0
    remaining = bytes_total - credit["package_bytes"] - prefix
    capacity_breakdown = capacity.copy_requirement(
        remaining,
        recovery_kit_bytes=kit_footprint["recovery_kit_bytes"],
        protocol_metadata_bytes=protocol_bytes,
    )
    metadata_budget = (
        capacity_breakdown["recovery_kit_bytes"]
        + capacity_breakdown["set_allowance_bytes"]
        + protocol_bytes
    )
    metadata_credit = min(credit["metadata_bytes"] + (stream.length - prefix), metadata_budget)
    capacity_breakdown.update(
        completed_package_bytes=credit["package_bytes"],
        checked_prefix_bytes=stream.length,
        validated_metadata_credit_bytes=metadata_credit,
        remaining_metadata_budget_bytes=metadata_budget - metadata_credit,
    )
    capacity_breakdown["required_bytes"] -= metadata_credit
    required = capacity_breakdown["required_bytes"]
    if claims is None:
        claims = workspace_budget.staging_claims(store, progress)
    space = workspace_budget.copy_space(storage, dest["reserve"], claims)
    free = space["observed_free_bytes"]
    incoming = partial if not exclusive and partial.is_dir() and not final.exists() else None
    capacity_left = None
    if dest["capacity"] is not None:
        used = tree_size(path / DATA, incoming=incoming, progress=progress)
        capacity_left = dest["capacity"] - dest["reserve"] - used
    elif incoming is not None:
        tree_size(incoming, incoming=incoming, progress=progress, measure=False)
    if not final.exists() or exclusive:
        require(
            free >= required,
            "DEST_SPACE",
            "Insufficient observed destination free space",
            required=required,
            free=free,
        )
        require(
            capacity_left is None or capacity_left >= required,
            "DEST_CAPACITY",
            "Configured medium budget would be exceeded",
            required=required,
            available=capacity_left,
        )
    dependencies, metadata_ids = recovery.directory_dependencies(index)
    review = {
        "operation": "copy",
        "plan_id": index.get("plan_id"),
        "destination_id": destination,
        "destination_path": str(path),
        "destination_kind": dest["kind"],
        "identity": json.loads(dest["identity"]),
        "storage_inspection": storage,
        "effective_max_file_bytes": dest["max_file"],
        "archive_set": str(root),
        **({"source_replica": source} if source else {}),
        "build_id": index["build_id"],
        "packages": [r["package_id"] for r in refs],
        "actual_payload_bytes": bytes_total,
        "estimated_additional_bytes": required,
        **space,
        "configured_remaining_bytes": capacity_left,
        "capacity_breakdown": capacity_breakdown,
        "target": str(final),
        "publication": "exclusive-copy-v1" if exclusive else "atomic-no-replace",
        # Partial and finished copies keep the original selection digest on
        # media. A fresh attachment needs new consent to use those same bytes.
        "selection_digest": key,
        "expected_catalogue_sha256": expected_catalogue,
        "attachment_id": dest["attachment_id"],
        "approval": digest(
            {
                "selection": key,
                "catalogue_sha256": expected_catalogue,
                "attachment": dest["attachment_id"],
                "source": str(root),
                "source_identity": root_identity(root),
                "source_replica": source,
                "target": str(final),
                "capacity": dest["capacity"],
                "reserve": dest["reserve"],
                "max_file": dest["max_file"],
            }
        ),
        "verification": "Logical readback; does not claim an independent offline/remount or second-drive test",
        **capacity.metadata_plan_selection(
            [reference["package_id"] for reference in refs],
            dependencies,
            known_metadata_ids=metadata_ids,
        ),
    }
    return review, root, index, refs, files, final, partial, kit, stream


def preflight_copy(
    store,
    bundle,
    destination,
    progress,
    packages=None,
    expected_plan_id=None,
    *,
    claims=None,
    source_replica_id=None,
):
    return copy_recipe(
        store,
        bundle,
        destination,
        packages,
        progress,
        expected_plan_id,
        claims=claims,
        source_replica_id=source_replica_id,
    )[0]


def copy_file(source, target, expected, progress, *, stream=None, state=None):
    ensure_directories(target.parent)
    no_links(target, missing_ok=True)
    if target.exists():
        progress.phase("Check copied object", expected["size"], "bytes")
        require(
            target.is_file()
            and target.stat().st_size == expected["size"]
            and hash_file(target, progress) == expected["sha256"],
            "COPY_CONFLICT",
            "Existing file differs; refusing overwrite",
            path=str(target),
        )
        progress.check()
        return
    require(
        stream is not None and state is not None,
        "COPY_CONFLICT",
        "Disk copy needs an owned working directory",
    )
    stream.transfer(source, target, expected, progress, state)


def require_intact_protection(report, code="COPY_REPLICA_DEGRADED"):
    """Recovery may salvage intact contents. A copy owes every declared sidecar."""
    require(
        report.get("parity_state") in ("VERIFIED", "NOT_PRESENT"),
        code,
        "Copy protection is incomplete. Keep staging and review the declared recovery files.",
        parity_state=report.get("parity_state"),
    )


def _readback(path, progress, review, *, receipt=None, **options):
    """Bind fresh evidence to the reviewed output, including after a journal gap."""
    report = recovery.run(path, progress=recovery_progress(progress), **options)
    expected = review["expected_catalogue_sha256"]
    require(
        report.get("catalogue_sha256") == expected,
        "COPY_CATALOGUE_CHANGED",
        "Readable archive differs from the approved catalogue. Keep both copies for review.",
    )
    if receipt is not None:
        recorded = receipt.get("verification")
        require(
            isinstance(recorded, dict)
            and recorded.get("state") == "CONTENTS_VERIFIED"
            and recorded.get("catalogue_sha256") == expected,
            "REPLICA_RECEIPT",
            "Stored readback receipt does not identify the approved catalogue",
        )
    require_intact_protection(report)
    return report


def reconcile_replica(store, receipt, final, build_id, destination, approval):
    """Adopt a verified committed receipt after a publication/catalogue gap.

    This runs under both workspace and destination write locks. Existing IDs or
    paths must describe exactly the same immutable receipt; retry never creates
    a second identity or overwrites a conflicting catalogue record.
    """
    require(
        isinstance(receipt, dict) and receipt.get("format") == "AP20Replica/1",
        "REPLICA_RECEIPT",
        "Unsupported replica receipt",
    )
    ident = receipt.get("id")
    require(
        isinstance(ident, str) and re.fullmatch(r"replica-[0-9a-f]{16}", ident) is not None,
        "REPLICA_RECEIPT",
        "Invalid replica identity",
    )
    require(
        receipt.get("build_id") == build_id
        and receipt.get("destination_id") == destination
        and receipt.get("approval") == approval
        and receipt.get("state") == "COPY_READBACK",
        "REPLICA_CONFLICT",
        "Committed replica identity differs from the approved copy",
    )
    require(
        isinstance(receipt.get("created"), str) and bool(receipt["created"]),
        "REPLICA_RECEIPT",
        "Replica creation time is missing",
    )
    values = (
        ident,
        build_id,
        destination,
        str(final),
        "COPY_READBACK",
        receipt["created"],
        canonical(receipt).decode(),
    )
    rows = store.rows("SELECT * FROM replicas WHERE id=? OR path=?", (ident, str(final)))
    if rows:
        expected = dict(
            zip(("id", "build_id", "destination_id", "path", "state", "created", "detail"), values)
        )
        # Legacy V20 stored catalogue insertion time in created, separately from
        # the receipt's creation time. That timestamp is not replica identity.
        fields = ("id", "build_id", "destination_id", "path", "state", "detail")
        require(
            len(rows) == 1 and all(rows[0][key] == expected[key] for key in fields),
            "REPLICA_CONFLICT",
            "Existing replica catalogue entry differs from the committed receipt",
        )
        return False
    store.db.execute("INSERT INTO replicas VALUES (?,?,?,?,?,?,?)", values)
    store.commit()
    return True


def write_copy_readme(source, target, expected_sha, scope):
    """Derive a selected set's README only from verified source bytes."""
    derived = readme_bytes(source, expected_sha, scope)
    if target.exists():
        old = hash_file(no_links(target))
        require(
            old in (expected_sha, hashlib.sha256(derived).hexdigest()),
            "COPY_CONFLICT",
            "Partial recovery documentation differs; refusing overwrite",
            path=str(target),
        )
    # The outer COPY.json binds this owned metadata to approval.
    with kit_file(target, replace=True) as out:
        out.write(derived)


def check_copy_metadata(partial, dest, review, replacements=None, context=None):
    """Reconcile the actual generated kit against its budget before commit."""
    names = (
        "ARCHIVE.json",
        "README.txt",
        "RESTORE.py",
        "SHA256SUMS",
        "ARCHIVE.html",
        "REPLICA.json",
        "COPY.json",
        "COMMIT.json",
    )
    total = 0
    replacements = replacements or {}
    for name in names:
        path = partial / name
        if name in replacements:
            size = replacements[name]
        elif path.exists():
            size = no_links(path).stat().st_size
        else:
            continue
        require(
            dest["max_file"] is None or size <= dest["max_file"],
            "DEST_FILE_LIMIT",
            "Generated recovery metadata exceeds the destination file-size limit",
            path=name,
            bytes=size,
        )
        total += size
    if context is not None:
        total += ltfs_publication.metadata_bytes(context) - (partial / "COPY.json").stat().st_size
    budget = (
        review["capacity_breakdown"]["recovery_kit_bytes"]
        + review["capacity_breakdown"]["set_allowance_bytes"]
        + review["capacity_breakdown"].get("protocol_metadata_bytes", 0)
    )
    require(
        total <= budget,
        "COPY_METADATA_BUDGET",
        "Generated recovery metadata exceeds its reserved space; partial copy retained",
        bytes=total,
        budget=budget,
    )


def _reuse(store, final, review, progress, operation_id):
    """Read back an existing publication and connect failures to the original copy."""
    destination = review["destination_id"]
    # Look up the copy by the reviewed location, without trusting a possibly
    # damaged receipt. A publication gap may not have a workspace row yet.
    previous = store.one(
        "SELECT id FROM replicas WHERE destination_id=? AND path=?",
        (destination, str(final)),
    )
    if previous:
        store.record_replica_check(operation_id, previous["id"])
    receipt = json_read(no_links(final / "REPLICA.json"))
    selection = review["selection_digest"]
    require(
        isinstance(receipt, dict) and receipt.get("approval") == selection,
        "REPLICA_CONFLICT",
        "Existing replica has a different identity",
    )
    result = _readback(final, progress, review, receipt=receipt)
    check_destination(store, destination)
    reconciled = reconcile_replica(
        store, receipt, final, review["build_id"], destination, selection
    )
    return {
        "state": "COPY_READBACK",
        "path": str(final),
        "replica_id": receipt["id"],
        "reused": True,
        "catalogue_reconciled": reconciled,
        "verification": result,
    }


def copy(
    store,
    bundle,
    destination,
    progress,
    approval,
    packages=None,
    expected_plan_id=None,
    *,
    source_replica_id=None,
    operation_id,
):
    review, root, index, refs, files, final, partial, kit, stream = copy_recipe(
        store,
        bundle,
        destination,
        packages,
        progress,
        expected_plan_id,
        source_replica_id=source_replica_id,
    )
    require(
        review["approval"] == approval,
        "APPROVAL",
        "Copy requires confirmation of the current destination and selection",
        required=review["approval"],
    )
    selection = review["selection_digest"]
    dest, path = check_destination(store, destination)
    dest["max_file"] = review["effective_max_file_bytes"]
    with locked(path / ".ap20-write.lock"):
        check_destination(store, destination)
        if dest["kind"] == "ltfs":
            return copy_exclusive(
                store,
                root,
                index,
                refs,
                files,
                kit,
                dest,
                final,
                review,
                progress,
                selection,
                operation_id,
            )
        if final.exists():
            return _reuse(store, final, review, progress, operation_id)
        storage_check = storage_probe.probe(path, "destination", progress)
        progress.event("INFO", "DESTINATION_CAPABILITIES_CHECKED", **storage_check)
        check_destination(store, destination)
        partial.mkdir(parents=True, exist_ok=True)
        marker = partial / "COPY.json"
        if marker.exists():
            state = json_read(no_links(marker), 16384)
            require(
                state.get("approval") == selection and state.get("format") == "AP20Copy/1",
                "COPY_CONFLICT",
                "Partial copy belongs to a different operation",
            )
        else:
            state = {
                "format": "AP20Copy/1",
                "approval": selection,
                "created": now(),
                "state": "INCOMPLETE",
            }
            atomic_json(marker, state)
        progress.phase("Copy archives", sum(f["size"] for f in files.values()), "bytes")
        progress.set_overall(0, len(refs), "copied packages")
        positions = {ref["package_id"]: position for position, ref in enumerate(refs, 1)}
        active_package = None
        for name, expected in files.items():
            ident = expected["package_id"]
            if ident != active_package:
                if active_package is not None:
                    progress.set_overall(positions[active_package], len(refs), "copied packages")
                active_package = ident
                progress.set_package(ident, positions[ident], len(refs))
            check_destination(store, destination)
            copy_file(
                no_links(root.joinpath(*name.split("/"))),
                partial.joinpath(*name.split("/")),
                expected,
                progress,
                stream=stream,
                state=state,
            )
        progress.set_overall(len(refs), len(refs), "copied packages")
        progress.set_package(None)
        new_index = selected_index(index, refs, kit)
        # Never execute supplied helpers or bless changed helper bytes. Preserve
        # the sealed reader, including a valid legacy reader, byte-for-byte.
        helper = no_links(root / "RESTORE.py")
        progress.phase("Copy recovery kit", helper.stat().st_size, "bytes")
        copy_file(
            helper,
            partial / "RESTORE.py",
            {"sha256": kit["files"]["RESTORE.py"], "size": helper.stat().st_size},
            progress,
            stream=stream,
            state=state,
        )
        require(stream.claim is None, "COPY_CONFLICT", "Interrupted copy was not consumed")
        write_copy_readme(
            no_links(root / "README.txt"),
            partial / "README.txt",
            kit["files"]["README.txt"],
            new_index["scope"],
        )
        if "ARCHIVE.html" in kit["files"]:
            new_index["human_manifest"] = "ARCHIVE.html"
            archive_html.write_catalogue(partial, new_index)
        catalogue_format.write(partial / "ARCHIVE.json", new_index, replace=True)

        def copied_seals():
            for name in ("ARCHIVE.json", "README.txt", "RESTORE.py", "ARCHIVE.html"):
                if name != "ARCHIVE.html" or new_index.get("human_manifest") == name:
                    yield name, hash_file(partial / name)
            for ref in refs:
                name = ref["receipt"]
                yield name, hash_file(recovery.located(partial, name))

        kit_publication.write_seals(
            partial / "SHA256SUMS", copied_seals(), index=new_index, replace=True
        )
        check_copy_metadata(partial, dest, review)
        progress.event("INFO", "READBACK_BEGIN", destination=destination)
        progress.set_overall(0, None, "verified packages")
        result = _readback(partial, progress, review)
        progress.set_overall(len(refs), len(refs), "verified packages")
        check_destination(store, destination)
        receipt = {
            "format": "AP20Replica/1",
            "id": uid("replica"),
            "build_id": index["build_id"],
            "destination_id": destination,
            "approval": selection,
            "created": now(),
            "state": "COPY_READBACK",
            "verification": catalogue_format.verification_record(result),
            "finalization": "Files closed and fsynced where supported; LTFS must still be safely unmounted/reloaded and verified independently",
        }
        completion = {"format": "AP20Copy/1", "approval": selection, "state": "COMPLETE"}
        check_copy_metadata(
            partial,
            dest,
            review,
            {
                "REPLICA.json": len(canonical(receipt)) + 1,
                "COPY.json": len(canonical(completion)) + 1,
            },
        )
        atomic_json(partial / "REPLICA.json", receipt)
        atomic_json(marker, completion)
        check_copy_metadata(partial, dest, review)
        fsync_dir(partial)
        progress.check()
        require(not final.exists(), "REPLICA_CONFLICT", "Final replica already exists")
        recovery.publish_new(partial, final)
        fsync_dir(final.parent)
        reconcile_replica(store, receipt, final, index["build_id"], destination, selection)
        return {
            "state": "COPY_READBACK",
            "path": str(final),
            "replica_id": receipt["id"],
            "reused": False,
            "verification": result,
            "storage_check": storage_check,
        }


def copy_exclusive(
    store, root, index, refs, files, kit, dest, final, review, progress, approval, operation_id
):
    """Publish on LTFS without overwrite, hard links, or rename extensions.

    The directory and every object are exclusively reserved. A partial object
    can only be appended after checking its owned prefix against staging bytes.
    COMMIT.json is written last and binds the content readback and sealed kit.
    Callers hold the destination lock for this entire operation.
    """
    final.parent.mkdir(exist_ok=True)
    no_links(final.parent)
    context = ltfs_publication.reserve(final, approval, dest["id"], max_file=dest["max_file"])
    commit_path = no_links(final / "COMMIT.json", missing_ok=True)
    if commit_path.is_file():
        try:
            committed = json_read(commit_path).get("state") == "COMMITTED"
        except (ValueError, UnicodeError):
            committed = False  # An owned truncated prefix is checked on resume.
        if committed:
            return {
                **_reuse(store, final, review, progress, operation_id),
                "publication": "exclusive-copy-v1",
            }
    new_index = selected_index(index, refs, kit, exclusive=True, approval=approval)
    progress.set_overall(0, len(refs), "copied packages")
    positions = {ref["package_id"]: position for position, ref in enumerate(refs, 1)}
    active = None
    for name, expected in files.items():
        ident = expected["package_id"]
        if ident != active:
            if active is not None:
                progress.set_overall(positions[active], len(refs), "copied packages")
            progress.set_package(ident, positions[ident], len(refs))
            active = ident
        check_destination(store, dest["id"])
        ltfs_publication.copy_object(
            no_links(root.joinpath(*name.split("/"))),
            final.joinpath(*name.split("/")),
            expected,
            progress,
            context,
        )
    progress.set_overall(len(refs), len(refs), "copied packages")
    progress.set_package(None)
    with tempfile.TemporaryDirectory(prefix=".ltfs-kit-", dir=store.root) as temporary:
        controls = prepare_exclusive_kit(root, new_index, refs, kit, Path(temporary))
        for name, expected in controls.items():
            check_destination(store, dest["id"])
            ltfs_publication.copy_object(
                expected["source"], final / name, expected, progress, context
            )
        pending = {
            "root": str(final),
            "approval": approval,
            "catalogue_sha256": controls["ARCHIVE.json"]["sha256"],
            "copy_sha256": context.marker_sha256,
        }
    check_copy_metadata(final, dest, review, context=context)
    progress.event("INFO", "READBACK_BEGIN", destination=dest["id"])
    progress.set_overall(0, None, "verified packages")
    result = _readback(final, progress, review, _pending_copy=pending)
    progress.set_overall(len(refs), len(refs), "verified packages")
    check_destination(store, dest["id"])
    receipt = exclusive_replica(new_index, context, dest["id"])
    receipt_data = canonical(receipt) + b"\n"
    check_copy_metadata(
        final, dest, review, {"REPLICA.json": len(receipt_data), "COMMIT.json": 1024}, context
    )
    ltfs_publication.write_control(final / "REPLICA.json", receipt_data, progress, context)
    commit_data = canonical(exclusive_commit(new_index, context, final)) + b"\n"
    check_copy_metadata(final, dest, review, {"COMMIT.json": len(commit_data)}, context)
    progress.check()
    check_destination(store, dest["id"])
    ltfs_publication.write_control(final / "COMMIT.json", commit_data, progress, context)
    fsync_dir(final)
    fsync_dir(final.parent)
    recovery.validate_kit(final, new_index, progress=recovery_progress(progress))
    check_destination(store, dest["id"])
    reconcile_replica(store, receipt, final, index["build_id"], dest["id"], approval)
    # Exclusive media carry deterministic pre-commit receipt bytes. Link
    # the full readback without rewriting the sealed receipt or COMMIT.
    store.record_replica_check(operation_id, receipt["id"])
    return {
        "state": "COPY_READBACK",
        "path": str(final),
        "replica_id": receipt["id"],
        "reused": False,
        "verification": {**result, "publication_state": "COMMITTED"},
        "publication": "exclusive-copy-v1",
    }
