"""Transient, reviewed application write scopes; never an operating-system sandbox.

The application enters a scope around every operation. Outside a scope this
module does not restrict unrelated host/test code; ``require_write`` still
fails closed. Python audit events catch accidental Python filesystem mutations
inside a scope. Native code, subprocesses, inherited descriptors and races need
their existing service checks and operating-system/hardware protection too.
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
from pathlib import Path
import sqlite3
import stat
import sys
import threading
from urllib.parse import parse_qs, unquote, urlsplit

from . import recovery, source_media
from .util import Problem, canonical, digest, no_links, require, root_identity, within


FORMAT = "ArchivistWriteAccess/1"
WRITE_ROLES = frozenset(
    (
        "workspace",
        "scratch",
        "staging",
        "destination",
        "replica",
        "restore",
        "export",
        "import",
        "snapshot",
        "transport",
        "tape-write",
        "maintenance",
        "recovery-state",
        "retention",
    )
)
READ_ROLES = frozenset(("source", "archive_source"))
FILESYSTEM_KEYS = ("driver", "basis", "mount_path", "mount_root", "mount_id", "source", "volume_id")
_local = threading.local()


def _error(message, path=None, **detail):
    if path is not None:
        detail["path"] = str(path)
    raise Problem("WRITE_ACCESS_REQUIRED", message, **detail)


def _node(path):
    value = path.lstat()
    require(
        not recovery.is_link(value),
        "WRITE_ACCESS_REQUIRED",
        "Links and reparse points cannot acquire write authority",
        path=str(path),
    )
    if stat.S_ISREG(value.st_mode):
        require(
            value.st_nlink == 1,
            "WRITE_ACCESS_REQUIRED",
            "A multiply linked or unidentifiable file cannot acquire write authority",
            path=str(path),
        )
    return {
        "device": str(value.st_dev),
        "inode": str(value.st_ino),
        "type": stat.S_IFMT(value.st_mode),
        # Windows stat records have no POSIX special-device number. Ordinary
        # files and directories still bind their native volume and file IDs.
        "rdev": str(value.st_rdev) if hasattr(value, "st_rdev") else None,
    }


def _filesystem(path, with_state=False):
    facts = recovery.filesystem_facts(path)
    require(
        facts.get("read_only") is not True,
        "WRITE_ACCESS_REQUIRED",
        "The approved resource is currently mounted read-only; Archivist does not unlock it",
        path=str(path),
    )
    identity = {key: facts.get(key) for key in FILESYSTEM_KEYS}
    return (identity, facts.get("read_only")) if with_state else identity


def _target(value):
    require(isinstance(value, dict), "WRITE_ACCESS_REQUIRED", "A write target must be an object")
    role = value.get("role")
    require(
        isinstance(role, str) and role in WRITE_ROLES,
        "WRITE_ACCESS_REQUIRED",
        "Assign a writable role explicitly; source and archive-source roles remain read-only",
        role=role,
    )
    kind = value.get("kind", "directory")
    require(
        isinstance(kind, str) and kind in ("directory", "file", "device", "probe"),
        "WRITE_ACCESS_REQUIRED",
        "Unknown write target kind",
    )
    path_value = value.get("path")
    require(
        isinstance(path_value, (str, os.PathLike))
        and bool(str(path_value))
        and "\0" not in str(path_value),
        "WRITE_ACCESS_REQUIRED",
        "Choose an explicit write target path",
    )
    path = no_links(Path(path_value), missing_ok=kind not in ("device", "probe"))
    existing = path.exists()
    node = _node(path) if existing else None
    if existing:
        expected = {
            "directory": stat.S_IFDIR,
            "file": stat.S_IFREG,
            "device": stat.S_IFCHR,
            "probe": stat.S_IFDIR,
        }[kind]
        require(
            node["type"] == expected,
            "WRITE_ACCESS_REQUIRED",
            "Write target has the wrong type",
            path=str(path),
        )
    require(
        kind != "device" or role == "tape-write",
        "WRITE_ACCESS_REQUIRED",
        "Only the explicit tape-write role accepts a character device",
    )
    require(
        kind != "device" or node["rdev"] is not None,
        "WRITE_ACCESS_REQUIRED",
        "The character device has no verifiable native device number",
    )
    prefixes = value.get("sibling_prefixes", [])
    create_parents = value.get("create_parents", False)
    require(
        isinstance(prefixes, (tuple, list))
        and len(prefixes) <= 16
        and all(
            isinstance(prefix, str)
            and 1 < len(prefix) <= 255
            and (
                prefix.startswith("." + path.name + ".")
                or prefix.startswith(path.name + ".")
                or prefix == ".archivist-storage-check-"
            )
            and not any(char in prefix for char in ("/", "\\", "\0", "*", "?", "[", "]"))
            and prefix.isprintable()
            for prefix in prefixes
        )
        and len(prefixes) == len(set(prefixes)),
        "WRITE_ACCESS_REQUIRED",
        "Sibling permissions must name this target's owned prefixes or the bounded storage probe",
    )
    require(
        type(create_parents) is bool, "WRITE_ACCESS_REQUIRED", "create_parents must be a boolean"
    )
    require(
        kind != "device" or not prefixes and not create_parents,
        "WRITE_ACCESS_REQUIRED",
        "A device grant cannot include filesystem paths",
    )
    require(
        kind != "probe" or not prefixes and not create_parents,
        "WRITE_ACCESS_REQUIRED",
        "A probe grant cannot include other names or parent creation",
    )
    anchor = path if kind in ("directory", "probe") else path.parent
    while not anchor.exists():
        require(
            anchor != anchor.parent, "WRITE_ACCESS_REQUIRED", "No existing write-target ancestor"
        )
        anchor = anchor.parent
    require(anchor.is_dir(), "WRITE_ACCESS_REQUIRED", "Write-target ancestor is not a directory")
    identity = root_identity(anchor)
    filesystem, read_only = _filesystem(anchor, with_state=True)
    require(
        root_identity(no_links(anchor)) == identity,
        "WRITE_ACCESS_REQUIRED",
        "Write target changed during review",
    )
    result = {
        "path": str(path),
        "role": role,
        "kind": kind,
        "existing": existing,
        "node": node,
        "anchor": str(anchor),
        "anchor_identity": identity,
        "filesystem": filesystem,
        "sibling_prefixes": sorted(prefixes),
        "create_parents": create_parents,
        "identity": node if existing else identity,
        "storage_identity": filesystem,
        "read_only": read_only,
        "scope": {
            "directory": "Selected directory and its descendants",
            "file": "Selected file only",
            "device": "Selected character device only",
            "probe": "Owned .archivist-storage-check-* children only; no other child or root mutation",
        }[kind],
        "application_access": "READ_ONLY_UNTIL_APPROVED",
    }
    if prefixes:
        parent = path.parent
        while not parent.exists():
            parent = parent.parent
        sibling_identity = root_identity(no_links(parent))
        sibling_filesystem = _filesystem(parent)
        require(
            sibling_identity["device"] == identity["device"] and sibling_filesystem == filesystem,
            "WRITE_ACCESS_REQUIRED",
            "Owned sibling paths are on another volume; review them separately",
        )
        result["sibling_anchor"] = str(parent)
        result["sibling_identity"] = sibling_identity
    return result


def review_targets(targets, *, source_media_policy=None):
    """Observe exact requested writable roots without creating or unlocking anything.

    ``directory`` grants its subtree, ``file`` one pathname, ``device`` one
    character node, and ``probe`` only the owned storage-probe child namespace.
    Owned probe/partial locations must appear in the reviewed
    roots; this function never silently widens a file grant to its parent.
    """
    require(
        isinstance(targets, (tuple, list)),
        "WRITE_ACCESS_REQUIRED",
        "List every write target explicitly",
    )
    with _inspection():
        observed = [_target(value) for value in targets]
    observed.sort(key=lambda value: (value["path"], value["role"], value["kind"]))
    keys = [(value["path"], value["role"], value["kind"]) for value in observed]
    require(len(keys) == len(set(keys)), "WRITE_ACCESS_REQUIRED", "Duplicate write target")
    document = {"format": FORMAT, "targets": observed}
    if source_media_policy is not None:
        with _inspection():
            source_media.validate_binding(source_media_policy)
            source_media.require_targets(observed, source_media_policy["policy"])
        document["source_media_policy"] = source_media_policy
    return {**document, "approval": digest(document)}


def bind_source_policy(review, policy):
    """Retain an approved control path while applying its current source policy."""
    _review(review, review.get("approval"))
    require(
        all(item["role"] in ("workspace", "scratch") for item in review["targets"]),
        "WRITE_ACCESS_REQUIRED",
        "Only control authority can be rebound to a source policy",
    )
    document = {"format": FORMAT, "targets": review["targets"], "source_media_policy": policy}
    return {**review, **document, "approval": digest(document)}


def _review(value, approval=None):
    require(
        isinstance(value, dict)
        and value.get("format") == FORMAT
        and isinstance(value.get("targets"), list),
        "WRITE_ACCESS_REQUIRED",
        "A current write-access review is required",
    )
    # Detach the active grant from caller-owned mutable dictionaries.
    document = {"format": FORMAT, "targets": value["targets"]}
    if "source_media_policy" in value:
        document["source_media_policy"] = value["source_media_policy"]
    document = json.loads(canonical(document))
    expected = digest(document)
    require(
        isinstance(approval, str) and approval == expected and value.get("approval") == expected,
        "WRITE_ACCESS_REQUIRED",
        "Write authority does not match the reviewed targets",
    )
    for target in document["targets"]:
        require(
            target.get("role") in WRITE_ROLES
            and target.get("kind") in ("directory", "file", "device", "probe"),
            "WRITE_ACCESS_REQUIRED",
            "Invalid approved write target",
        )
    return document["targets"]


@contextlib.contextmanager
def _inspection():
    previous = getattr(_local, "inspecting", False)
    _local.inspecting = True
    try:
        yield
    finally:
        _local.inspecting = previous


def _light_filesystem(path, target):
    """Native mount identity only; no pool tools or capacity probes per mutation."""
    if sys.platform.startswith("linux") and target["filesystem"].get("mount_id") is not None:
        mount_id, device = recovery._linux_mount_identity(path)
        expected_device = int(target["anchor_identity"]["device"])
        require(
            mount_id == target["filesystem"]["mount_id"]
            and device == "%s:%s" % (os.major(expected_device), os.minor(expected_device)),
            "WRITE_ACCESS_REQUIRED",
            "Write crossed into a changed or unapproved mounted filesystem",
            path=str(path),
        )
    else:
        require(
            _filesystem(path) == target["filesystem"],
            "WRITE_ACCESS_REQUIRED",
            "Write mounted-volume identity changed",
            path=str(path),
        )


def _recheck(target, full=False, observed=None):
    anchor = no_links(Path(target["anchor"]))
    require(
        root_identity(anchor) == target["anchor_identity"],
        "WRITE_ACCESS_REQUIRED",
        "Write-target directory or mounted volume changed; review again",
        path=target["path"],
    )
    if full:
        require(
            _filesystem(anchor) == target["filesystem"],
            "WRITE_ACCESS_REQUIRED",
            "Write mounted-volume identity changed",
            path=target["path"],
        )
    else:
        _light_filesystem(anchor, target)
    if target.get("sibling_prefixes"):
        require(
            root_identity(no_links(Path(target["sibling_anchor"]))) == target["sibling_identity"],
            "WRITE_ACCESS_REQUIRED",
            "Approved sibling parent changed; review again",
        )
    path = no_links(Path(target["path"]), missing_ok=not target["existing"])
    current = _node(path) if path.exists() else None
    if target["existing"]:
        require(
            current == target["node"],
            "WRITE_ACCESS_REQUIRED",
            "Approved write target was replaced; review again",
            path=str(path),
        )
    if observed is not None:
        key = target["path"]
        previous = observed.get(key)
        if previous is not None:
            require(
                current == previous,
                "WRITE_ACCESS_REQUIRED",
                "A newly created approved target was replaced or removed",
                path=key,
            )
        elif current is not None:
            expected = {
                "directory": stat.S_IFDIR,
                "file": stat.S_IFREG,
                "device": stat.S_IFCHR,
                "probe": stat.S_IFDIR,
            }[target["kind"]]
            require(
                current["type"] == expected,
                "WRITE_ACCESS_REQUIRED",
                "A newly created target has the wrong object type",
                path=key,
            )
            observed[key] = current


@contextlib.contextmanager
def authorized_scope(review, approval, *, control=None, protected=()):
    """Activate one reviewed operation, then restore the previous scope.

    ``control`` is another already approved review for workspace/scratch roots;
    passing it asserts that its approval was obtained by the caller. It never
    persists a device unlock. Protected source paths override every write grant.
    Scopes belong to the executing thread; a worker must enter its own scope.
    """
    external = _review(review, approval)
    controls = [] if control is None else _review(control, control.get("approval"))
    require(
        all(target["role"] in ("workspace", "scratch") for target in controls),
        "WRITE_ACCESS_REQUIRED",
        "Control grants may cover only workspace and scratch roles",
    )
    require(
        isinstance(protected, (tuple, list)),
        "WRITE_ACCESS_REQUIRED",
        "Protected roots must be explicit",
    )
    previous = getattr(_local, "scope", None)
    # Keep discoveries across nested service scopes, without mutating any
    # reviewed document or retaining authority beyond this outer operation.
    observed = previous["observed"] if previous is not None else {}
    protected_roots = set(previous["protected_native_roots"]) if previous is not None else set()
    protected_ancestors = (
        set(previous["protected_native_ancestors"]) if previous is not None else set()
    )
    with _inspection():
        policy_watches = list(previous["policy_watches"]) if previous is not None else []
        media_policies = list(previous["source_media_policies"]) if previous is not None else []
        for grant in (review, control):
            if grant is not None and grant.get("source_media_policy") is not None:
                bound = json.loads(canonical(grant["source_media_policy"]))
                if bound not in media_policies:
                    media_policies.append(bound)
        # Narrowing the current grants cannot discard a containing scope's
        # protected volumes. This includes control-only parent scopes, before
        # any source pathname has been registered in the workspace database.
        for bound in media_policies:
            watched = source_media.validate_binding(bound)
            source_media.require_targets(external + controls, bound["policy"])
            if watched not in policy_watches:
                policy_watches.append(watched)
        protected_paths = tuple(no_links(Path(path), missing_ok=True) for path in protected)
        # Source identities are observed once per scope, sharing ancestor reads.
        # Each mutation then needs only its own current ancestry, not a native
        # lookup for every recorded source on every filesystem event.
        native_cache = {}
        for path in protected_paths:
            identity = recovery.native_path_identity(path, native_cache)
            if identity is not None:
                protected_roots.add(identity)
            protected_ancestors.update(
                identity for _path, identity in recovery.native_path_ancestors(path, native_cache)
            )
        for target in external + controls:
            _recheck(target, full=True, observed=observed)
    # Nested operations may narrow targets but cannot discard parent source protection.
    inherited = previous["protected"] if previous is not None else ()
    _local.scope = {
        "targets": external + controls,
        "protected": inherited + protected_paths,
        "protected_native_roots": frozenset(protected_roots),
        "protected_native_ancestors": frozenset(protected_ancestors),
        "observed": observed,
        "policy_watches": policy_watches,
        "source_media_policies": media_policies,
        "media_authority_active": bool(previous and previous["media_authority_active"])
        or any(item["role"] not in ("workspace", "scratch") for item in external + controls),
    }
    try:
        yield {"format": FORMAT, "approval": approval, "targets": json.loads(canonical(external))}
    finally:
        _local.scope = previous


def active():
    return getattr(_local, "scope", None) is not None


@contextlib.contextmanager
def source_policy_publication(workspace):
    """A control-only scope may atomically publish a reviewed protection policy.

    Policy files themselves change during this bounded publication. All target,
    source-path and mounted-volume checks stay active. No external writer can
    use the publication interval to escape its policy watch.
    """
    scope = getattr(_local, "scope", None)
    root = str(no_links(Path(workspace)))
    require(
        scope is not None
        and not scope["media_authority_active"]
        and scope["targets"]
        and all(
            item["role"] in ("workspace", "scratch") and within(Path(item["path"]), Path(root))
            for item in scope["targets"]
        ),
        "WRITE_ACCESS_REQUIRED",
        "Source-media policy publication requires control-only authority",
    )
    previous = getattr(_local, "publishing_policy", None)
    require(
        previous is None, "WRITE_ACCESS_REQUIRED", "Nested source-policy publication is not allowed"
    )
    _local.publishing_policy = root
    primary = None
    try:
        yield
    except BaseException as exc:
        primary = exc
        raise
    finally:
        _local.publishing_policy = previous
        # Even a partial publication changes the watch. Its malformed/missing
        # document will fail the next scope instead of silently dropping policy.
        try:
            refresh_source_policy_watch(root)
        except BaseException as secondary:
            if primary is None:
                raise
            primary.source_policy_watch_error = str(secondary)


def refresh_source_policy_watch(workspace):
    scope = getattr(_local, "scope", None)
    require(
        scope is not None
        and not scope["media_authority_active"]
        and all(item["role"] in ("workspace", "scratch") for item in scope["targets"]),
        "WRITE_ACCESS_REQUIRED",
        "Only a control-only operation can refresh a policy watch",
    )
    root = str(no_links(Path(workspace)))
    current = source_media.watch(root)
    for watched in scope["policy_watches"]:
        if watched["workspace"] == root:
            watched.clear()
            watched.update(current)


def _native_stream_owner(value, platform, *, descriptor=False):
    """Map only supported native data streams to their checked ordinary owner.

    Darwin's exact resource-fork suffix is a kernel directive, not directories
    that can be traversed with lstat. Windows named $DATA streams likewise need
    the owner's link, identity, source protection and volume checks. Other NTFS
    attribute types and malformed pseudo-paths never receive this treatment.
    """
    owner = None
    if platform == "darwin" and "..namedfork" in value.split("/"):
        suffix = "/..namedfork/rsrc"
        require(
            value.endswith(suffix) and value.split("/").count("..namedfork") == 1,
            "WRITE_ACCESS_REQUIRED",
            "Only the exact native resource-fork suffix is writable",
        )
        owner = value[: -len(suffix)]
        require(
            bool(owner)
            and not owner.endswith("/")
            and not any(part in (".", "..") for part in owner.split("/")),
            "WRITE_ACCESS_REQUIRED",
            "A native resource fork needs an unambiguous ordinary owner path",
        )
        permitted_types = (stat.S_IFREG,)
    elif platform == "win32":
        _drive, tail = ntpath.splitdrive(value)
        if ":" not in tail:
            return None
        parent, name = ntpath.split(tail)
        fields = name.split(":")
        # Windows may omit the implicit type in a kernel-returned handle name.
        # Caller-supplied write paths still need the exact full $DATA syntax.
        if descriptor and len(fields) == 2:
            fields.append("$DATA")
        require(
            ":" not in parent
            and len(fields) == 3
            and fields[0] not in ("", ".", "..")
            and fields[2] == "$DATA"
            and not any(part in (".", "..") for part in tail.replace("\\", "/").split("/")),
            "WRITE_ACCESS_REQUIRED",
            "Only a named $DATA stream on an ordinary owner is writable",
        )
        try:
            recovery.native_stream_name("alternate-data", fields[1], recovery.WINDOWS_PROFILE)
        except (recovery.RecoveryError, UnicodeError) as exc:
            raise Problem("WRITE_ACCESS_REQUIRED", "Invalid native data stream name") from exc
        owner = value[: -len(name)] + fields[0]
        permitted_types = (stat.S_IFREG, stat.S_IFDIR)
    if owner is None:
        return None
    try:
        path = no_links(Path(owner))
        identity = _node(path)
    except (OSError, ValueError) as exc:
        raise Problem(
            "WRITE_ACCESS_REQUIRED", "A native stream needs an existing identifiable owner"
        ) from exc
    require(
        identity["type"] in permitted_types,
        "WRITE_ACCESS_REQUIRED",
        "Native stream owner is not a supported ordinary filesystem object",
        path=str(path),
    )
    return path


def _descriptor_path(descriptor):
    require(
        type(descriptor) is int and descriptor >= 0,
        "WRITE_ACCESS_REQUIRED",
        "Invalid write descriptor",
    )
    if sys.platform.startswith("linux"):
        value = os.readlink("/proc/self/fd/" + str(descriptor))
        require(
            value.startswith("/") and not value.endswith(" (deleted)"),
            "WRITE_ACCESS_REQUIRED",
            "Unlinked or non-file descriptors cannot acquire write authority",
        )
        return _bound_descriptor_path(descriptor, value)
    if sys.platform == "darwin":
        import fcntl

        value = fcntl.fcntl(descriptor, 50, b"\0" * 1024)  # Public F_GETPATH.
        return _bound_descriptor_path(descriptor, os.fsdecode(value.split(b"\0", 1)[0]))
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        function.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        function.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        amount = function(msvcrt.get_osfhandle(descriptor), buffer, len(buffer), 0)
        require(
            0 < amount < len(buffer), "WRITE_ACCESS_REQUIRED", "Cannot identify write descriptor"
        )
        value = buffer.value
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
        return _bound_descriptor_path(descriptor, value)
    _error("This platform cannot identify descriptor-relative writes")


def _bound_descriptor_path(descriptor, value):
    require(
        isinstance(value, str) and bool(value) and Path(value).is_absolute(),
        "WRITE_ACCESS_REQUIRED",
        "Descriptor has no identifiable absolute filesystem path",
    )
    owner = _native_stream_owner(value, sys.platform, descriptor=True)
    path = owner if owner is not None else no_links(Path(value))
    opened, visible = os.fstat(descriptor), path.lstat()
    require(
        (opened.st_dev, opened.st_ino) == (visible.st_dev, visible.st_ino)
        and (
            stat.S_ISREG(opened.st_mode)
            if owner is not None
            else stat.S_IFMT(opened.st_mode) == stat.S_IFMT(visible.st_mode)
        ),
        "WRITE_ACCESS_REQUIRED",
        "Descriptor no longer identifies its resolved filesystem path",
        path=str(path),
    )
    return path


def _path(value, directory=None, action="write"):
    if type(value) is int:
        return no_links(_descriptor_path(value), missing_ok=True)
    try:
        spelling = os.fsdecode(value)
        path = Path(spelling)
    except (TypeError, ValueError) as exc:
        raise Problem("WRITE_ACCESS_REQUIRED", "Unidentifiable write target") from exc
    if not path.is_absolute():
        if directory is not None and directory != -1:
            spelling = os.path.join(str(_descriptor_path(directory)), spelling)
        elif getattr(_local, "directory", None) is not None:
            spelling = os.path.join(str(_descriptor_path(_local.directory)), spelling)
    owner = _native_stream_owner(spelling, sys.platform)
    if owner is not None:
        require(
            action in ("write", "open"),
            "WRITE_ACCESS_REQUIRED",
            "Native data stream paths cannot authorize filesystem namespace mutations",
        )
        return owner
    return no_links(Path(spelling), missing_ok=True)


def require_write(path, role=None, *, directory=None, action="write"):
    """Require current authority immediately before a native or Python mutation."""
    scope = getattr(_local, "scope", None)
    if scope is None:
        _error("No operation has approved write access", path)
    with _inspection():
        for watched in scope["policy_watches"]:
            if watched["workspace"] != getattr(_local, "publishing_policy", None):
                source_media.check_watch(watched)
        candidate = _path(path, directory, action)
        for protected in scope["protected"]:
            if within(candidate, protected) or (
                action in ("rename", "remove", "chmod", "chown", "utime", "xattr")
                and within(protected, candidate)
            ):
                _error("Source and archive-source paths remain read-only", candidate)
        native_cache = {}
        if scope["protected_native_roots"] and any(
            identity in scope["protected_native_roots"]
            for _path, identity in recovery.native_path_ancestors(candidate, native_cache)
        ):
            _error(
                "A native alias of source or archive-source storage remains read-only", candidate
            )
        if action in ("rename", "remove", "chmod", "chown", "utime", "xattr"):
            identity = recovery.native_path_identity(candidate, native_cache)
            if identity is not None and identity in scope["protected_native_ancestors"]:
                _error("This native ancestor contains protected source storage", candidate)
        for key, identity in scope["observed"].items():
            observed_root = Path(key)
            if within(candidate, observed_root):
                observed_root = no_links(observed_root, missing_ok=True)
                current = _node(observed_root) if observed_root.exists() else None
                require(
                    current == identity,
                    "WRITE_ACCESS_REQUIRED",
                    "An observed write root changed; a broader grant cannot replace its identity",
                    path=key,
                )
        matching = []
        for target in scope["targets"]:
            root = Path(target["path"])
            namespace = None
            selected = (
                candidate == root
                and target["kind"] != "probe"
                or (target["kind"] == "directory" and within(candidate, root))
            )
            if target["kind"] == "probe" and within(candidate, root):
                parts = candidate.relative_to(root).parts
                prefix = ".archivist-storage-check-"
                selected = bool(
                    parts and parts[0].startswith(prefix) and len(parts[0]) > len(prefix)
                )
                if selected:
                    namespace = root / parts[0]
            if target.get("sibling_prefixes") and within(candidate, root.parent):
                parts = candidate.relative_to(root.parent).parts
                if parts and any(
                    parts[0].startswith(prefix) and len(parts[0]) > len(prefix)
                    for prefix in target["sibling_prefixes"]
                ):
                    selected = True
                    namespace = root.parent / parts[0]
            if candidate == root and (
                target["kind"] == "file"
                and action == "mkdir"
                or target["kind"] == "directory"
                and action == "open"
                and not root.exists()
                or target["kind"] == "device"
                and action not in ("write", "open")
            ):
                selected = False
            if (
                action == "mkdir"
                and target.get("create_parents")
                and candidate != root
                and within(root, candidate)
                and within(candidate, Path(target["anchor"]))
            ):
                selected = True
            if selected and (role is None or target["role"] == role):
                matching.append((target, namespace))
        if not matching:
            _error(
                "This operation has no approved write role for the selected path",
                candidate,
                role=role,
            )
        # A stale matching grant must not prevent a separately valid narrower grant.
        failures = []
        # Prefer an owned namespace even when the operation also approves its
        # parent directory (for example, probing an existing staging root).
        matching.sort(key=lambda item: item[1] is None)
        for target, namespace in matching:
            try:
                _recheck(target, observed=scope["observed"])
                if namespace is not None:
                    # A prefix grants names for owned partials/probes, not new
                    # identities after one of those roots has been observed.
                    key = str(namespace)
                    current_namespace = _node(namespace) if namespace.exists() else None
                    if key in scope["observed"]:
                        require(
                            current_namespace == scope["observed"][key],
                            "WRITE_ACCESS_REQUIRED",
                            "An owned partial or probe root was replaced or removed",
                            path=key,
                        )
                    elif current_namespace is not None:
                        scope["observed"][key] = current_namespace
                existing = candidate
                while not existing.exists():
                    existing = existing.parent
                current = _node(existing)
                if target["kind"] != "device":
                    require(
                        current["device"] == target["anchor_identity"]["device"],
                        "WRITE_ACCESS_REQUIRED",
                        "Write crossed into an unapproved mounted filesystem",
                        path=str(candidate),
                    )
                    directory_path = existing if existing.is_dir() else existing.parent
                    _light_filesystem(directory_path, target)
                if candidate.exists():
                    require(
                        current["type"] in (stat.S_IFREG, stat.S_IFDIR)
                        or target["kind"] == "device"
                        and candidate == Path(target["path"]),
                        "WRITE_ACCESS_REQUIRED",
                        "Special objects cannot acquire filesystem write authority",
                        path=str(candidate),
                    )
                return str(candidate)
            except (Problem, OSError, recovery.RecoveryError) as exc:
                failures.append(str(exc))
        _error("Approved write identity is no longer current", candidate, reasons=failures)


@contextlib.contextmanager
def descriptor_scope(descriptor):
    """Bind relative ``os.open(..., dir_fd=descriptor)`` audit paths explicitly.

    CPython's open audit event omits dir_fd. Only callers holding the validated
    descriptor may use this helper; it does not authorize any additional path.
    """
    require_write(descriptor)
    previous = getattr(_local, "directory", None)
    _local.directory = descriptor
    try:
        yield
    finally:
        _local.directory = previous


def _sqlite_write(path):
    text = os.fsdecode(path)
    if text == ":memory:":
        return
    if not text:
        _error("An unnamed SQLite temporary database has no approved storage path")
    if text.startswith("file:"):
        verified_uri = text == getattr(_local, "sqlite_uri", None)
        parsed = urlsplit(text)
        query = parse_qs(parsed.query)
        if verified_uri and (query.get("mode") == ["memory"] or parsed.path == ":memory:"):
            return
        # mode=ro alone can still create WAL/shm files in SQLite's native code.
        if verified_uri and query.get("mode") == ["ro"] and query.get("immutable") == ["1"]:
            return
        if not verified_uri:
            # The audit event omits the uri keyword. Without the forcing wrapper
            # both the literal filename and interpreted URI must be authorized.
            require_write(text)
        require(
            parsed.netloc in ("", "localhost"),
            "WRITE_ACCESS_REQUIRED",
            "Unrecognized SQLite file authority",
        )
        text = unquote(parsed.path)
        if os.name == "nt" and len(text) > 3 and text[0] == "/" and text[2] == ":":
            text = text[1:]
    require_write(text)


def connect_uri(database_uri, **options):
    """Connect using an explicitly forced URI interpretation, never a filename.

    CPython's audit payload contains only the database argument, not ``uri``.
    Keeping this token around the actual forced-URI connect closes the literal
    filename escape without treating user-supplied query text as authority.
    """
    uri = database_uri
    require(
        isinstance(uri, str) and uri.startswith("file:") and "uri" not in options,
        "WRITE_ACCESS_REQUIRED",
        "SQLite URI connection requires a file URI and fixed uri=True",
    )
    parsed = urlsplit(uri)
    query = parse_qs(parsed.query)
    immutable_path = None
    if query.get("mode") == ["ro"] and query.get("immutable") == ["1"]:
        require(
            parsed.netloc in ("", "localhost"),
            "WRITE_ACCESS_REQUIRED",
            "Unrecognized immutable SQLite file authority",
        )
        value = unquote(parsed.path)
        if os.name == "nt" and len(value) > 3 and value[0] == "/" and value[2] == ":":
            value = value[1:]
        immutable_path = no_links(Path(value))
        immutable_identity = _quiescent_database(immutable_path)
    previous = getattr(_local, "sqlite_uri", None)
    _local.sqlite_uri = uri
    try:
        connection = sqlite3.connect(uri, uri=True, **options)
        if immutable_path is not None:
            try:
                require(
                    _quiescent_database(immutable_path) == immutable_identity,
                    "LIVE_DATABASE",
                    "Immutable database changed while opening; stop its writer first",
                    path=str(immutable_path),
                )
            except BaseException:
                connection.close()
                raise
        return connection
    finally:
        _local.sqlite_uri = previous


def _quiescent_database(path):
    """Refuse observable hot state before bypassing SQLite journal recovery."""
    current = path.lstat()
    require(
        stat.S_ISREG(current.st_mode),
        "LIVE_DATABASE",
        "Immutable SQLite input must be an ordinary database file",
        path=str(path),
    )
    for ending in ("-wal", "-journal"):
        journal = no_links(Path(str(path) + ending), missing_ok=True)
        try:
            state = journal.lstat()
        except FileNotFoundError:
            continue
        require(
            stat.S_ISREG(state.st_mode) and state.st_size == 0,
            "LIVE_DATABASE",
            "Stop the writer before reading evidence with a live SQLite journal",
            path=str(path),
            journal=str(journal),
        )
    return (
        current.st_dev,
        current.st_ino,
        current.st_size,
        current.st_mtime_ns,
        current.st_ctime_ns,
    )


def _file_uri(path):
    uri = path.as_uri()
    if path.drive.startswith("\\\\"):
        # Preserve the UNC share in the path, with an empty URI authority.
        uri = uri.replace("file://", "file:////", 1)
    return uri


def connect_existing(path, **options):
    """Open for update without replacing missing evidence with an empty file."""
    return connect_uri(_file_uri(path) + "?mode=rw", **options)


def connect_immutable(path, **options):
    """Read a separately checked quiescent SQLite file without WAL/shm creation.

    Refuse observable live journals before and after opening; callers must still
    keep the input quiescent for the duration of their reads. This helper supplies
    no authority to modify the database or recover an uncommitted journal.
    """
    path = no_links(Path(path))
    require(path.is_file(), "WRITE_ACCESS_REQUIRED", "Immutable SQLite input must be a file")
    return connect_uri(_file_uri(path) + "?mode=ro&immutable=1", **options)


@contextlib.contextmanager
def journal_database(path, *, schema, read_only, version_code, schema_code, durability_code):
    """Open a restore or retirement journal. Only a fresh session supplies a schema."""
    from .compat import configure_sqlite, require_full_sync

    if schema is not None:
        require(
            not read_only and not path.exists(),
            schema_code,
            "Expected a new journal",
            path=str(path),
        )
        db = sqlite3.connect(path, timeout=2)
    elif read_only:
        db = connect_immutable(path, timeout=2)
    else:
        db = connect_existing(path, timeout=2)
    with contextlib.closing(db):
        db.row_factory = sqlite3.Row
        configure_sqlite(db, read_only=read_only)
        if schema is not None:
            db.execute("PRAGMA journal_mode=DELETE")
        if not read_only:
            require_full_sync(db, durability_code)
        if schema is not None:
            db.executescript(schema)
            db.execute("PRAGMA user_version=1")
            db.commit()
        require(
            db.execute("PRAGMA user_version").fetchone()[0] == 1,
            version_code,
            "Unsupported journal version",
            path=str(path),
        )
        require(
            not db.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('trigger','view') "
                "OR UPPER(sql) LIKE 'CREATE VIRTUAL%'"
            ).fetchone(),
            schema_code,
            "Executable journal schema is not accepted",
            path=str(path),
        )
        yield db


def _pipe_descriptor(descriptor):
    """Identify a byte channel, never infer one from an arbitrary fd number."""
    if type(descriptor) is not int or descriptor < 0:
        return False
    try:
        current = os.fstat(descriptor)
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            function = ctypes.WinDLL("kernel32", use_last_error=True).GetFileType
            function.argtypes = (wintypes.HANDLE,)
            function.restype = wintypes.DWORD
            return function(msvcrt.get_osfhandle(descriptor)) == 3  # FILE_TYPE_PIPE only.
        if not stat.S_ISFIFO(current.st_mode):
            return False
        if sys.platform.startswith("linux"):
            value = os.readlink("/proc/self/fd/" + str(descriptor))
            return value.startswith("pipe:[") and value.endswith("]")
        # Darwin anonymous pipes have no filesystem path. A named FIFO remains
        # a pathname-controlled endpoint and receives ordinary policy checks.
        if sys.platform == "darwin":
            try:
                import fcntl

                raw = fcntl.fcntl(descriptor, 50, b"\0" * 1024)  # Public F_GETPATH.
                return not raw.split(b"\0", 1)[0]
            except OSError:
                return True
        return False
    except (OSError, ValueError, AttributeError):
        return False


def _null_sink(value):
    """Permit only the operating system's nonpersistent null byte sink."""
    if not isinstance(value, (str, bytes, os.PathLike)):
        return False
    path = os.fsdecode(value)
    if os.name == "nt":
        return path.lower() == os.devnull.lower()
    if path != os.devnull:
        return False
    try:
        current = Path(path).lstat()
    except OSError:
        return False
    if not stat.S_ISCHR(current.st_mode):
        return False
    if sys.platform.startswith("linux"):
        return os.major(current.st_rdev) == 1 and os.minor(current.st_rdev) == 3
    return sys.platform == "darwin"


def _audit(event, args):
    if not active() or getattr(_local, "inspecting", False):
        return
    if event == "open":
        path, mode, flags = args
        writing = isinstance(mode, str) and any(letter in mode for letter in "wax+")
        writing = (
            writing
            or isinstance(flags, int)
            and bool(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
        )
        if writing:
            if _pipe_descriptor(path) or _null_sink(path):
                return
            temporary_flag = getattr(os, "O_TMPFILE", 0)
            anonymous_temporary = (
                temporary_flag
                and isinstance(flags, int)
                and flags & temporary_flag == temporary_flag
            )
            require_write(path, action="temporary" if anonymous_temporary else "open")
    elif event == "sqlite3.connect":
        _sqlite_write(args[0])
    elif event in ("os.rename", "os.replace"):
        require_write(args[0], directory=args[2] if len(args) > 2 else None, action="rename")
        require_write(args[1], directory=args[3] if len(args) > 3 else None, action="rename")
    elif event in ("os.link", "os.symlink"):
        _error("Link creation is not part of an approved archive write operation")
    elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.chown", "os.utime"):
        indices = {
            "os.mkdir": 2,
            "os.remove": 1,
            "os.rmdir": 1,
            "os.chmod": 2,
            "os.chown": 3,
            "os.utime": 3,
        }
        action = {
            "os.mkdir": "mkdir",
            "os.remove": "remove",
            "os.rmdir": "remove",
            "os.chmod": "chmod",
            "os.chown": "chown",
            "os.utime": "utime",
        }[event]
        index = indices[event]
        require_write(args[0], directory=args[index] if len(args) > index else None, action=action)
    elif event in ("os.truncate", "os.setxattr", "os.removexattr"):
        require_write(args[0], action="xattr" if "xattr" in event else "write")
    elif event == "mmap.__new__" and args[0] != -1 and args[2] not in (1, 3):
        require_write(args[0])


sys.addaudithook(_audit)
