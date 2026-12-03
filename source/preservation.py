"""Opt-in user xattrs captured from the same opened source as file contents.

The profile deliberately excludes ownership, ACLs, security/trusted attributes,
ADS, links and filesystem allocation. Captures are build-time observations; an
unchanged metadata read is not evidence of cross-file snapshot consistency.
"""

from __future__ import annotations

import base64
import hashlib
import os
import stat
from pathlib import Path

from . import recovery
from .util import canonical, no_links, require

BASE = "logical-files-v1"
XATTRS = "posix-user-xattrs-v1"
PROFILES = (BASE, XATTRS)


def check_profile(profile):
    require(profile in PROFILES, "PRESERVATION_PROFILE", "Unsupported preservation profile")
    if profile == XATTRS:
        require(
            os.name == "posix" and all(hasattr(os, name) for name in ("listxattr", "getxattr")),
            "XATTR_UNSUPPORTED",
            "This host cannot read user xattrs; choose logical-files-v1 explicitly",
        )
    return profile


def read_xattrs(descriptor):
    """Return bounded canonical xattrs and the names deliberately not preserved."""
    try:
        names = sorted(os.listxattr(descriptor))
        require(len(names) <= 256, "XATTR_LIMIT", "Too many source extended attributes")
        selected = [name for name in names if name.startswith("user.")]
        require(
            len(selected) <= recovery.MAX_XATTRS, "XATTR_LIMIT", "Too many user extended attributes"
        )
        captured = {}
        total = 0
        for name in selected:
            value = os.getxattr(descriptor, name)
            total += len(value)
            require(
                total <= recovery.MAX_XATTR_BYTES,
                "XATTR_LIMIT",
                "User xattrs exceed the per-member byte limit",
            )
            captured[name] = base64.b64encode(value).decode("ascii")
        recovery.xattr_values(captured)
    except (OSError, ValueError, recovery.RecoveryError) as exc:
        require(False, "XATTR_READ", "Cannot preserve this source's user xattrs", reason=str(exc))
    return captured, [name for name in names if not name.startswith("user.")]


def capture(descriptor, tar_entry, record):
    values, excluded = read_xattrs(descriptor)
    record["xattrs"] = values
    record["xattr_basis"] = "build-observed"
    record["xattr_excluded"] = excluded
    tar_entry.pax_headers.update(recovery.xattr_pax(values))
    return values, excluded


def unchanged(descriptor, before):
    require(
        read_xattrs(descriptor) == before,
        "SOURCE_XATTR_CHANGED",
        "Source extended attributes changed during packaging",
    )


def description(profile):
    prefix = (
        "logical-files-v1"
        if profile == BASE
        else "posix-user-xattrs-v1; bounded user.* xattrs observed during build"
    )
    return (
        prefix
        + "; no ownership/ACLs/ADS/EFS/link topology/sparse allocation; per-file checks, not a snapshot"
    )


def estimate(store, plan_id, packages, sources, progress):
    """Measure metadata without reading payloads or retaining a complete tree."""
    roots = {source["snapshot_id"]: Path(source["root"]) for source in sources}
    package_bytes = {}
    members = attributes = excluded_count = 0
    observed = hashlib.sha256()
    progress.phase("Review extended metadata")
    for package in packages:
        root = roots[package["snapshot_id"]]
        extra = 0
        for node in store.db.execute(
            "SELECT n.id,n.kind FROM members m JOIN nodes n ON n.id=m.node_id WHERE m.plan_id=? AND m.package_id=? ORDER BY m.node_id",
            (plan_id, package["id"]),
        ):
            progress.check()
            relative = store.path(node["id"])
            path = no_links(root.joinpath(*relative.split("/")) if relative else root)
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            if node["kind"] == "directory":
                flags |= getattr(os, "O_DIRECTORY", 0)
            descriptor = os.open(path, flags)
            try:
                actual = os.fstat(descriptor)
                require(
                    stat.S_ISDIR(actual.st_mode)
                    if node["kind"] == "directory"
                    else stat.S_ISREG(actual.st_mode),
                    "SOURCE_TYPE",
                    "Source changed type before metadata review",
                    path=relative,
                )
                values, excluded = read_xattrs(descriptor)
            finally:
                os.close(descriptor)
            metadata = canonical(
                {"xattrs": values, "xattr_basis": "build-observed", "xattr_excluded": excluded}
            )
            observed.update(canonical([node["id"], values, excluded]) + b"\n")
            raw_pax = sum(
                len(name.encode("utf-8")) + len(value) + 64
                for name, value in recovery.xattr_values(values).items()
            )
            # Raw manifest bytes + full additional PAX records/block rounding;
            # no assumed compression benefit. Empty profiles still need fields.
            extra += len(metadata) + ((raw_pax + 511) // 512) * 512 + 1024
            members += 1
            attributes += len(values)
            excluded_count += len(excluded)
            if members % 1024 == 0:
                progress.update(members, relative)
        package_bytes[package["id"]] = extra
    return {
        "package_bytes": package_bytes,
        "members": members,
        "user_xattrs": attributes,
        "excluded_other_attributes": excluded_count,
        "fingerprint": observed.hexdigest(),
        "basis": "Current metadata-only reads, raw JSON/PAX length and block allowance; encoded size remains an estimate",
    }
