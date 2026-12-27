"""Bounded read-only storage reports; detection is separate from write qualification."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import native_storage, recovery
from .util import MAX_AGGREGATE, Problem, digest, no_links, now, require, root_identity


READ_ROLES = frozenset(("source", "archive_source"))
ROLES = READ_ROLES | frozenset(
    ("staging", "destination", "replica", "restore", "workspace", "scratch")
)
NETWORK_DRIVERS = frozenset(("nfs", "nfs4", "cifs", "smbfs", "smb3", "fuse.sshfs"))


def require_role(path, role, *, ltfs=False, inspect_pool=False):
    """Reject known incompatible roles before creating locks, databases or markers.

    Unknown native facts remain unknown. This does not replace write probes,
    ownership/identity checks or the mounted-LTFS publication protocol.
    """
    report = inspect_path(path, role, inspect_pool=inspect_pool)
    if role in READ_ROLES:
        return report
    prefix = "DEST" if role in ("destination", "replica") else role.upper()
    require(
        report["read_only"] is not True,
        prefix + "_READ_ONLY",
        "The selected storage is mounted read-only for this output role",
        role=role,
        path=report["requested_path"],
    )
    is_ltfs = "ltfs" in str(report["filesystem"].get("driver", "")).lower()
    require(
        not is_ltfs or (ltfs and role in ("destination", "replica")),
        "DEST_LTFS_KIND" if prefix == "DEST" else prefix + "_LTFS",
        "Mounted LTFS needs its explicit publication adapter; workspace databases, scratch and ordinary staging/restore need random-access storage",
        role=role,
        path=report["requested_path"],
    )
    return report


def capacity_domain(report):
    """Group aliases by observed filesystem identity, not directory/mount ID.

    Btrfs subvolume device numbers may differ while their mount source shares
    free space. Other native volume IDs (including Windows volume GUIDs and
    Linux superblock major/minor) take precedence over a display source name.
    Shared families need an observed pool before aggregate accounting or
    independent-replica qualification. Unknown inspection remains readable.
    This is capacity accounting, not proof of independent physical failure domains.
    """
    filesystem = report.get("filesystem", {})
    identity = report.get("identity", {})
    pool = report.get("allocation_pool") or {}
    driver = str(filesystem.get("driver", "")).lower()
    if driver in ("apfs", "zfs"):
        require(
            pool.get("state") == "OBSERVED" and isinstance(pool.get("id"), str) and pool["id"],
            "STORAGE_POOL_UNKNOWN",
            "Shared allocation-pool identity is unavailable. Aggregate staging, batch capacity and retention cannot treat this volume as independent; restore native pool inspection or use an ordinary single-path build/copy operation.",
            filesystem=driver,
            path=report.get("requested_path"),
            issues=pool.get("issues", []),
        )
    if pool.get("state") == "OBSERVED" and isinstance(pool.get("id"), str) and pool["id"]:
        accounting_id = pool.get("accounting_id", pool["id"])
        require(
            isinstance(accounting_id, str) and bool(accounting_id),
            "STORAGE_POOL_UNKNOWN",
            "Shared allocation accounting identity is invalid",
        )
        return digest({"platform": identity.get("platform"), "allocation_pool": accounting_id})
    if driver == "btrfs" and filesystem.get("source"):
        volume = filesystem["source"]
    else:
        volume = filesystem.get("volume_id") or filesystem.get("source") or identity.get("device")
    return digest({"platform": identity.get("platform"), "volume": volume or "unknown"})


def effective_file_limit(configured, report):
    """A user limit may tighten a known native constraint, never relax it."""
    require(
        configured is None or (type(configured) is int and 0 <= configured <= MAX_AGGREGATE),
        "CAPACITY",
        "File-size limits must be nonnegative integer bytes",
    )
    native = report.get("max_file_bytes")
    require(
        native is None or (type(native) is int and 0 <= native < 2**63),
        "STORAGE_REPORT",
        "Invalid observed file-size constraint",
    )
    limits = [value for value in (configured, native) if value is not None]
    return min(limits) if limits else None


def restore_path_facts(storage):
    """Preserve observed pathname limits without changing stored volume identity."""
    return {
        **storage["filesystem"],
        "name_max": storage.get("name_max", storage["filesystem"].get("name_max")),
        "path_max": storage.get("path_max", storage["filesystem"].get("path_max")),
    }


def check_archive_paths(storage, root, paths):
    """Check archive objects and unpublished names with the reader's native rules."""
    try:
        recovery.check_destination_paths(
            None, restore_path_facts(storage), root, control_paths=paths
        )
    except recovery.RecoveryError as error:
        raise Problem(
            "ARCHIVE_LAYOUT",
            "Archive layout does not fit this destination. Choose a shorter root, reduce outer depth or use another volume.",
            reason=str(error),
        ) from error


def inspect_path(path, role="source", *, inspect_pool=True):
    """Inspect one named directory without creating files or discovering devices.

    For a planned output the nearest existing ancestor is the observation target.
    Such a result does not establish that an absent/removable source is online.
    """
    require(role in ROLES, "STORAGE_ROLE", "Unknown storage role", role=role)
    require(
        isinstance(path, (str, os.PathLike)) and bool(str(path)) and "\0" not in str(path),
        "STORAGE_PATH",
        "Storage inspection needs a nonempty directory path",
    )
    requested = no_links(Path(path), missing_ok=True)
    ancestor = requested
    try:
        while not ancestor.exists():
            require(ancestor != ancestor.parent, "STORAGE_PATH", "No existing path ancestor")
            ancestor = ancestor.parent
        require(ancestor.is_dir(), "STORAGE_DIR", "Storage inspection requires a directory")
        identity = root_identity(ancestor)
        facts = recovery.filesystem_facts(ancestor)
        usage = shutil.disk_usage(ancestor)
        pool = native_storage.allocation_pool(ancestor, facts) if inspect_pool else None
        require(
            root_identity(ancestor) == identity,
            "STORAGE_CHANGED",
            "Directory identity changed during storage inspection; inspect again",
        )
    except OSError as exc:
        raise Problem(
            "STORAGE_IO", "Cannot inspect storage", path=str(ancestor), reason=str(exc)
        ) from exc
    filesystem = {
        key: facts.get(key)
        for key in (
            "name",
            "driver",
            "basis",
            "mount_path",
            "mount_root",
            "mount_id",
            "source",
            "volume_id",
        )
    }
    warnings = []

    def warning(code, message):
        warnings.append({"code": code, "message": message})

    exists = requested == ancestor
    if not exists:
        warning(
            "ANCESTOR_ONLY",
            "The requested directory does not exist. These facts describe its nearest existing ancestor, not a disconnected disk.",
        )
    for issue in facts["issues"]:
        warning("INSPECTION_INCOMPLETE", issue)
    if pool:
        for issue in pool["issues"]:
            warning("POOL_INSPECTION_INCOMPLETE", issue)
        if pool["shared"] and pool["state"] != "OBSERVED":
            warning(
                "SHARED_POOL_UNKNOWN",
                "Shared-pool identity is unavailable. Aggregate capacity and independent-replica qualification require native pool inspection; ordinary single-path operations remain available with current space checks.",
            )
    if facts["name"] == "unknown":
        warning(
            "FILESYSTEM_UNKNOWN", "Filesystem format is unknown; no format support is inferred."
        )
    if facts["read_only"] is True and role not in READ_ROLES:
        warning("READ_ONLY", "This mounted volume is read-only and cannot serve this output role.")
    if facts["max_file_bytes"] is not None:
        warning(
            "FILE_SIZE_LIMIT",
            "FAT-family files are limited to at most 4,294,967,295 bytes. Large packages require another staging/destination filesystem or smaller packages; individual files are never silently split.",
        )
    if facts["name"] in ("fat", "fat12", "fat16", "fat32", "exfat"):
        warning(
            "LIMITED_FILESYSTEM_METADATA",
            "This format does not provide the baseline POSIX ownership/link/xattr semantics. Ordinary file bytes remain separate from filesystem metadata preservation; successful flushes do not prove power-loss recovery.",
        )
    if facts.get("basis") == "/proc/self/mountinfo" and str(facts["driver"]).lower() in (
        "hfs",
        "hfsplus",
    ):
        warning(
            "LINUX_APPLE_METADATA_LIMIT",
            "Linux HFS/HFS+ logical-file access does not establish resource-fork or Finder-metadata preservation. The apple-forks-v1 profile requires native macOS capture. Original HFS qualification covers read-only logical sources only.",
        )
        if str(facts["driver"]).lower() == "hfsplus":
            warning(
                "HFSPLUS_WRITE_QUALIFICATION",
                "Linux writes to journaled or locked HFS+ are not qualified. Archivist does not force a writable mount; use a read-only source or the native macOS driver.",
            )
    if facts.get("network") or str(facts["driver"]).lower() in NETWORK_DRIVERS:
        warning(
            "NETWORK_FILESYSTEM",
            "Network storage needs separate locking, identity, reconnect and durability qualification; the filesystem name alone does not establish them.",
        )
    if "ltfs" in str(facts["driver"]).lower():
        warning(
            "LTFS_PROTOCOL",
            "Mounted LTFS requires the explicit experimental LTFS destination and commit protocol. It is not a staging or evidence-database disk.",
        )
    if role in READ_ROLES:
        warning(
            "LOGICAL_FILES_ONLY",
            "A mounted readable source exposes logical file bytes. ACLs, ADS, EFS, link topology and sparse allocation are not preserved by the baseline profile.",
        )
    report = {
        "requested_path": str(requested),
        "existing_ancestor": str(ancestor),
        "requested_exists": exists,
        "observation_scope": "existing_directory" if exists else "nearest_existing_ancestor",
        "observed_at": now(),
        "role": role,
        "identity": identity,
        "filesystem": filesystem,
        "read_only": facts["read_only"],
        "free_bytes": min(usage.free, pool["available_bytes"])
        if pool and pool["available_bytes"] is not None
        else usage.free,
        "total_bytes": usage.total,
        "max_file_bytes": facts["max_file_bytes"],
        "name_max": facts["name_max"],
        "path_max": facts.get("path_max"),
        "case_sensitive": facts["case_sensitive"],
        "allocation_pool": pool,
        "xattrs": "runtime_api_only"
        if all(hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr"))
        else "unavailable",
        "atomic_no_replace": "not_probed",
        "warnings": warnings,
        "support_boundary": "Read-only OS observations, not a filesystem certification or drive/media identification. Write capability, available capacity and identity must be checked at execution; no physical durability guarantee is inferred.",
    }
    report["binding"] = {
        "existing_ancestor": report["existing_ancestor"],
        "identity": identity,
        "filesystem": filesystem,
    }
    if pool and pool["id"]:
        report["binding"]["allocation_pool"] = pool["id"]
    return report
