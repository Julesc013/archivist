"""Explicit bounded metadata profiles captured from opened ordinary sources.

The profile deliberately excludes ownership, ACLs, security/trusted attributes,
links and filesystem allocation. Captures are build-time observations; an
unchanged metadata read is not evidence of cross-file snapshot consistency.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
from pathlib import Path

from . import membership
from . import recovery
from .util import canonical, no_links, require, root_identity

BASE = "logical-files-v1"
XATTRS = "posix-user-xattrs-v1"
APPLE = recovery.APPLE_PROFILE
WINDOWS = recovery.WINDOWS_PROFILE
NATIVE = recovery.NATIVE_PROFILES
PROFILES = (BASE, XATTRS) + NATIVE


def member_mode(node):
    if node["mode"] is not None:
        return node["mode"]
    return 0o755 if node["kind"] == "directory" else 0o644


def member_record(name, relative, node, mode, mtime):
    return {
        "name": name,
        "kind": node["kind"],
        "size": node["size"] if node["kind"] == "file" else 0,
        "mtime_ns": mtime,
        "mode": mode & 0o777,
        "mtime_basis": "build-observed" if node["mtime_ns"] is None else "inventory",
        "source_relative_path": relative,
    }


def member_line(record):
    """Keep existing manifest bytes when possible. JSONL also permits direct UTF-8."""
    line = canonical(record) + b"\n"
    if len(line) > recovery.MAX_LINE:
        # A path appears twice. ASCII escapes can triple the encoded size of
        # each spelling. Keep JSON controls escaped and retain both fields.
        text = json.dumps(
            record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        line = text.encode("utf-8", "backslashreplace") + b"\n"
    require(
        len(line) <= recovery.MAX_LINE,
        "MANIFEST_LIMIT",
        "Member metadata exceeds the independent reader's record limit",
        path=record["source_relative_path"],
        encoded_bytes=len(line),
        maximum=recovery.MAX_LINE,
    )
    return line


def check_member_line(namespace, relative, node):
    """Check the ordinary fields without opening any source payload."""
    name = namespace + ("/" + relative if relative else "")
    # Inferred directories have no recorded time. Reserve the longest
    # representable build observation. Optional attributes are checked at capture.
    mtime = node["mtime_ns"] if node["mtime_ns"] is not None else -(2**63) + 1
    record = member_record(name, relative, node, member_mode(node), mtime)
    if node["kind"] == "file":
        record["sha256"] = "0" * 64
    member_line(record)


def known_profile(profile):
    require(profile in PROFILES, "PRESERVATION_PROFILE", "Unsupported preservation profile")


def check_profile(profile, *, require_capture=True):
    known_profile(profile)
    if profile == XATTRS:
        require(
            os.name == "posix" and all(hasattr(os, name) for name in ("listxattr", "getxattr")),
            "XATTR_UNSUPPORTED",
            "This host cannot read user xattrs; choose logical-files-v1 explicitly",
        )
    elif profile in NATIVE and require_capture:
        recovery.require_native_host(profile)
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
    if profile in NATIVE:
        return (
            profile + "; native streams and selected bounded attributes observed during build; "
            "no ownership/ACLs/EFS/link topology/sparse allocation; per-object checks, not a snapshot"
        )
    prefix = BASE if profile == BASE else XATTRS + "; bounded user.* xattrs observed during build"
    return (
        prefix
        + "; no ownership/ACLs/ADS/EFS/link topology/sparse allocation; per-file checks, not a snapshot"
    )


def native_begin(path, descriptor, profile):
    return os.fstat(descriptor), recovery.native_snapshot(path, descriptor, profile)


def native_finish(path, descriptor, profile, before, sink, progress, *, maximum_file=None):
    """Append each stream once; hash streamed bytes and recheck its live owner."""
    owner, observed = before
    require(
        recovery._native_owner_signature(os.fstat(descriptor))
        == recovery._native_owner_signature(owner),
        "SOURCE_NATIVE_CHANGED",
        "Native metadata owner changed while the data fork was read",
    )
    value = {**observed, "streams": []}
    for stream in observed["streams"]:
        progress.check()
        offset = sink.tell()
        require(
            maximum_file is None or offset + stream["size"] <= maximum_file,
            "STAGING_FILE_LIMIT",
            "Native stream object exceeds the reviewed destination file limit",
        )
        sink_name = getattr(sink, "name", None)
        if isinstance(sink_name, (str, os.PathLike)):
            require(
                shutil.disk_usage(Path(sink_name).parent).free >= stream["size"] + 16 * 1024 * 1024,
                "STAGING_SPACE",
                "Insufficient current staging space for the next native stream",
            )
        size = 0
        h = hashlib.sha256()
        with recovery.native_source_stream(path, stream, profile, owner) as source:
            while size < stream["size"]:
                progress.check()
                block = source.read(min(recovery.CHUNK, stream["size"] - size))
                require(bool(block), "SOURCE_NATIVE_SHORT", "Native source stream became shorter")
                require(
                    sink.write(block) == len(block),
                    "NATIVE_SHORT_WRITE",
                    "Native stream object write was incomplete",
                )
                h.update(block)
                size += len(block)
                progress.advance(
                    len(block), str(path) + " [native stream: " + repr(stream["name"]) + "]"
                )
            require(not source.read(1), "SOURCE_NATIVE_GREW", "Native source stream became longer")
        value["streams"].append({**stream, "offset": offset, "sha256": h.hexdigest()})
    require(
        recovery.native_snapshot(path, descriptor, profile) == observed
        and recovery._native_owner_signature(os.fstat(descriptor))
        == recovery._native_owner_signature(owner),
        "SOURCE_NATIVE_CHANGED",
        "Native source metadata changed during packaging",
    )
    recovery.native_metadata_values(value, profile)
    return value


def features(profile):
    if profile in NATIVE:
        return [profile, recovery.NATIVE_FEATURE]
    return [XATTRS] if profile == XATTRS else []


def estimate_for_plan(store, plan_id, packages, progress, *, profile):
    """Read only source identities/metadata needed by unbuilt native packages."""
    owners = {package["snapshot_id"] for package in packages}
    sources = store.rows(
        "SELECT s.*,ps.snapshot_id FROM plan_sources ps "
        "JOIN snapshots sn ON sn.id=ps.snapshot_id JOIN sources s ON s.id=sn.source_id "
        "WHERE ps.plan_id=?",
        (plan_id,),
    )
    sources = [source for source in sources if source["snapshot_id"] in owners]
    for source in sources:
        path = no_links(Path(source["root"]))
        require(path.is_dir(), "SOURCE_OFFLINE", "Native stream size review requires its source")
        recorded = json.loads(source["identity"])
        actual = root_identity(path)
        require(
            not recorded.get("unbound")
            and all(actual[key] == recorded.get(key) for key in ("device", "inode", "platform")),
            "SOURCE_ROOT_CHANGED",
            "Native metadata review requires the recorded source root identity",
            source=source["id"],
        )
    return estimate(store, plan_id, packages, sources, progress, profile=profile)


def estimate(store, plan_id, packages, sources, progress, *, profile=XATTRS):
    """Measure metadata without reading payloads or retaining a complete tree."""
    roots = {source["snapshot_id"]: Path(source["root"]) for source in sources}
    check_profile(profile, require_capture=bool(packages))
    package_bytes = {}
    stream_bytes_by_package = {}
    members = attributes = excluded_count = 0
    observed = hashlib.sha256()
    progress.phase("Review extended metadata")
    for package in packages:
        root = roots[package["snapshot_id"]]
        extra = stream_bytes = 0
        with membership.identities(store, plan_id, package["id"]) as member_rows:
            for node in member_rows:
                progress.check()
                relative = store.path(node["id"])
                path = no_links(root.joinpath(*relative.split("/")) if relative else root)
                with recovery.native_owner(path) as descriptor:
                    actual = os.fstat(descriptor)
                    require(
                        stat.S_ISDIR(actual.st_mode)
                        if node["kind"] == "directory"
                        else stat.S_ISREG(actual.st_mode),
                        "SOURCE_TYPE",
                        "Source changed type before metadata review",
                        path=relative,
                    )
                    if profile in NATIVE:
                        value = recovery.native_snapshot(path, descriptor, profile)
                        values, excluded = value["attributes"], value["excluded"]
                        stream_bytes += sum(item["size"] for item in value["streams"])
                        observed.update(canonical([node["id"], value]) + b"\n")
                        # Reserve maximal offset/hash field lengths without reading
                        # stream bodies or predicting manifest compression gains.
                        value["streams"] = [
                            {**item, "offset": recovery.MAX_BYTES, "sha256": "f" * 64}
                            for item in value["streams"]
                        ]
                        extra += len(canonical({"native_metadata": value})) + 1024
                    else:
                        values, excluded = read_xattrs(descriptor)
                metadata = canonical(
                    {"xattrs": values, "xattr_basis": "build-observed", "xattr_excluded": excluded}
                )
                if profile == XATTRS:
                    observed.update(canonical([node["id"], values, excluded]) + b"\n")
                    raw_pax = sum(
                        len(name.encode("utf-8")) + len(value) + 64
                        for name, value in recovery.xattr_values(values).items()
                    )
                    # Raw manifest bytes + additional PAX records/block rounding;
                    # no assumed compression benefit. Empty profiles need fields.
                    extra += len(metadata) + ((raw_pax + 511) // 512) * 512 + 1024
                members += 1
                attributes += len(values)
                excluded_count += len(excluded)
                if members % 1024 == 0:
                    progress.update(members, relative)
        package_bytes[package["id"]] = extra + stream_bytes
        stream_bytes_by_package[package["id"]] = stream_bytes
    return {
        "package_bytes": package_bytes,
        "stream_bytes_by_package": stream_bytes_by_package,
        "native_stream_bytes": sum(stream_bytes_by_package.values()),
        "preservation": profile,
        "members": members,
        "user_xattrs": attributes if profile == XATTRS else 0,
        "selected_native_attributes": attributes if profile in NATIVE else 0,
        "excluded_other_attributes": excluded_count,
        "fingerprint": observed.hexdigest(),
        "basis": "Current metadata-only reads, native stream lengths, raw JSON/PAX length and block allowance; encoded size remains an estimate",
    }
