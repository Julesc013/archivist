"""Exclusive, append-only publication for mounted LTFS filesystems.

FUSE implementations need not provide rename-with-no-replace. This protocol
reserves a new directory and never renames or overwrites an object. An immutable
ownership claim records each newly created inode before any payload is written.
Retries compare the existing prefix and append only its missing suffix. A final
COMMIT.json lets the independent reader distinguish a complete set from a
retained partial. The caller holds the destination lock and performs readback
before writing that commit record.

These primitives currently require Linux descriptor-relative, no-follow opens.
An interruption between exclusive file creation and its ownership claim is
deliberately not recoverable automatically: an unclaimed file is never adopted.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import write_access
from .util import CHUNK, Problem, canonical, no_links, now, rel_parts, require, uid


PROTOCOL = "exclusive-copy-v1"
MARKER = "COPY.json"
LEDGER = ".archivist-objects"
COMMIT = "COMMIT.json"
MAX_METADATA = 4096
MAX_CONTROL = 64 * 1024 * 1024
MAX_OBJECTS = 1000000
MAX_RELATIVE_BYTES = 512
_HEX = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Reservation:
    root: Path
    owner: dict
    identity: dict
    marker_sha256: str
    max_file: Optional[int] = None


def capabilities():
    available = (
        sys.platform.startswith("linux")
        and bool(getattr(os, "O_NOFOLLOW", 0))
        and bool(getattr(os, "O_DIRECTORY", 0))
        and all(function in os.supports_dir_fd for function in (os.open, os.mkdir, os.stat))
    )
    return {
        "available": available,
        "protocol": PROTOCOL,
        "platform": sys.platform,
        "reason": None
        if available
        else "Mounted LTFS publication requires Linux descriptor-relative no-follow file operations",
    }


def require_available():
    result = capabilities()
    require(result["available"], "COPY_PLATFORM", result["reason"] or "Unavailable adapter")
    return result


def metadata_budget(object_count):
    """Conservative COPY/COMMIT headroom plus one bounded claim per object.

    Include recovery-kit objects, REPLICA.json and COMMIT.json in object_count.
    Payload/control bytes themselves are budgeted by the caller, separately.
    """
    require(
        type(object_count) is int and 0 <= object_count <= MAX_OBJECTS,
        "COPY_OBJECT_COUNT",
        "Too many publication objects",
    )
    return 2 * MAX_METADATA + object_count * MAX_METADATA


def _identity(st):
    return {"device": str(st.st_dev), "inode": str(st.st_ino), "platform": sys.platform}


def _stable(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _persistent_identity(saved, st):
    # A remount can assign another device number. The caller also revalidates
    # its configured destination identity before loading a reservation.
    return (
        isinstance(saved, dict)
        and saved.get("inode") == str(st.st_ino)
        and saved.get("platform") == sys.platform
    )


def _dir_flags():
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextlib.contextmanager
def _io_errors(path):
    try:
        yield
    except OSError as exc:
        raise Problem(
            "COPY_IO",
            "Publication I/O failed; owned partials were retained",
            path=str(path),
            errno=exc.errno,
            reason=str(exc),
        ) from exc


def _open_directory(path):
    """Walk every component from a pinned root, without following symlinks."""
    path = Path(path)
    require(path.is_absolute(), "COPY_PATH", "Publication paths must be absolute")
    descriptor = os.open(path.anchor, _dir_flags())
    try:
        for part in path.parts[1:]:
            require(part not in ("", ".", ".."), "COPY_PATH", "Unsafe directory path")
            child = os.open(part, _dir_flags(), dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _regular(descriptor):
    st = os.fstat(descriptor)
    require(
        stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
        "COPY_OBJECT_TYPE",
        "Publication objects must be regular files with exactly one link",
    )
    return st


def _read_file(directory, name, limit=MAX_METADATA):
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = _regular(descriptor)
        require(before.st_size <= limit, "COPY_METADATA_SIZE", "Publication metadata is oversized")
        chunks = []
        remaining = before.st_size
        while remaining:
            block = os.read(descriptor, min(CHUNK, remaining))
            require(bool(block), "COPY_CHANGED", "Publication metadata changed while reading")
            chunks.append(block)
            remaining -= len(block)
        require(
            _stable(before) == _stable(os.fstat(descriptor)) and not os.read(descriptor, 1),
            "COPY_CHANGED",
            "Publication metadata changed while reading",
        )
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def _parse(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "COPY_METADATA", "Duplicate publication metadata key")
            result[key] = value
        return result

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda value: (_ for _ in ()).throw(
                Problem("COPY_METADATA", "Non-finite publication metadata value")
            ),
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Problem("COPY_METADATA", "Invalid publication metadata JSON") from exc
    require(isinstance(value, dict), "COPY_METADATA", "Publication metadata must be an object")
    return value


def _arguments(approval, destination, max_file):
    require(
        isinstance(approval, str) and _HEX.fullmatch(approval) is not None,
        "APPROVAL",
        "Publication requires the exact copy approval",
    )
    require(
        isinstance(destination, str) and 0 < len(destination) <= 256,
        "COPY_DESTINATION",
        "Invalid destination identity",
    )
    require(
        max_file is None or (type(max_file) is int and max_file >= 0),
        "DEST_FILE_LIMIT",
        "Invalid destination file-size limit",
    )


def _limit(context, size, name):
    require(
        context.max_file is None or size <= context.max_file,
        "DEST_FILE_LIMIT",
        "Publication object exceeds the destination file-size limit",
        path=str(name),
        bytes=size,
        maximum=context.max_file,
    )


def _write_all(descriptor, data, progress=None):
    pending = memoryview(data)
    while pending:
        if progress:
            progress.check()
        if write_access.active():
            write_access.require_write(descriptor)
        written = os.write(descriptor, pending)
        require(written > 0, "COPY_WRITE", "Destination write made no progress")
        pending = pending[written:]


def _open_write(directory, name, flags):
    # CPython's open audit event omits dir_fd. Bind the already pinned directory
    # explicitly so the application guard checks this exact relative path.
    if write_access.active():
        with write_access.descriptor_scope(directory):
            return os.open(name, flags, 0o600, dir_fd=directory)
    return os.open(name, flags, 0o600, dir_fd=directory)


def _exclusive_bytes(directory, name, data):
    descriptor = _open_write(
        directory, name, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    )
    try:
        _regular(descriptor)
        _write_all(descriptor, data)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.fsync(directory)


def _owner(raw, approval, destination, root_stat, ledger_stat):
    owner = _parse(raw)
    require(
        owner.get("format") == "AP20Copy/1"
        and owner.get("state") == "INCOMPLETE"
        and owner.get("protocol") == PROTOCOL
        and owner.get("approval") == approval
        and owner.get("destination_id") == destination
        and isinstance(owner.get("transaction_id"), str)
        and re.fullmatch(r"copy-[0-9a-f]{16}", owner["transaction_id"]) is not None
        and isinstance(owner.get("replica_id"), str)
        and re.fullmatch(r"replica-[0-9a-f]{16}", owner["replica_id"]) is not None
        and isinstance(owner.get("created"), str)
        and 0 < len(owner["created"]) <= 100
        and _persistent_identity(owner.get("root_identity"), root_stat)
        and _persistent_identity(owner.get("ledger_identity"), ledger_stat),
        "COPY_OWNER",
        "Existing directory is not this copy transaction's owned reservation",
    )
    return owner


def load(final, approval, destination, *, max_file=None):
    """Read an owned reservation, or return None only when its path is absent."""
    require_available()
    _arguments(approval, destination, max_file)
    final = no_links(Path(final), missing_ok=True)
    with _io_errors(final):
        try:
            root = _open_directory(final)
        except FileNotFoundError:
            return None
        try:
            try:
                ledger = os.open(LEDGER, _dir_flags(), dir_fd=root)
                try:
                    raw = _read_file(root, MARKER)
                    owner = _owner(raw, approval, destination, os.fstat(root), os.fstat(ledger))
                finally:
                    os.close(ledger)
            except FileNotFoundError as exc:
                raise Problem(
                    "COPY_OWNER",
                    "Existing directory has no complete ownership record",
                    path=str(final),
                ) from exc
            context = Reservation(
                final, owner, _identity(os.fstat(root)), hashlib.sha256(raw).hexdigest(), max_file
            )
            _limit(context, len(raw), MARKER)
            return context
        finally:
            os.close(root)


def reserve(final, approval, destination, *, max_file=None):
    """Atomically reserve a new name; valid prior reservations may be reused."""
    require_available()
    _arguments(approval, destination, max_file)
    final = no_links(Path(final), missing_ok=True)
    existing = load(final, approval, destination, max_file=max_file)
    if existing is not None:
        return existing
    with _io_errors(final):
        parent = _open_directory(final.parent)
        try:
            try:
                os.mkdir(final.name, 0o700, dir_fd=parent)
            except FileExistsError:
                existing = load(final, approval, destination, max_file=max_file)
                require(existing is not None, "COPY_CHANGED", "Reservation disappeared")
                return existing
            os.fsync(parent)
            root = os.open(final.name, _dir_flags(), dir_fd=parent)
            try:
                os.mkdir(LEDGER, 0o700, dir_fd=root)
                ledger = os.open(LEDGER, _dir_flags(), dir_fd=root)
                try:
                    owner = {
                        "format": "AP20Copy/1",
                        "state": "INCOMPLETE",
                        "protocol": PROTOCOL,
                        "approval": approval,
                        "destination_id": destination,
                        "transaction_id": uid("copy"),
                        "replica_id": uid("replica"),
                        "created": now(),
                        "root_identity": _identity(os.fstat(root)),
                        "ledger_identity": _identity(os.fstat(ledger)),
                    }
                    raw = canonical(owner) + b"\n"
                    context = Reservation(
                        final,
                        owner,
                        _identity(os.fstat(root)),
                        hashlib.sha256(raw).hexdigest(),
                        max_file,
                    )
                    require(
                        len(raw) <= MAX_METADATA,
                        "COPY_METADATA_SIZE",
                        "Ownership marker is oversized",
                    )
                    _limit(context, len(raw), MARKER)
                    os.fsync(ledger)
                    _exclusive_bytes(root, MARKER, raw)
                finally:
                    os.close(ledger)
            finally:
                os.close(root)
        finally:
            os.close(parent)
    result = load(final, approval, destination, max_file=max_file)
    require(result is not None, "COPY_CHANGED", "Reservation disappeared after creation")
    return result


@contextlib.contextmanager
def _reservation(context):
    require_available()
    with _io_errors(context.root):
        root = _open_directory(context.root)
        ledger = None
        try:
            require(
                _identity(os.fstat(root)) == context.identity,
                "COPY_CHANGED",
                "Copy directory identity changed",
            )
            ledger = os.open(LEDGER, _dir_flags(), dir_fd=root)

            def check():
                visible_ledger = os.stat(LEDGER, dir_fd=root, follow_symlinks=False)
                require(
                    stat.S_ISDIR(visible_ledger.st_mode)
                    and _identity(visible_ledger) == _identity(os.fstat(ledger)),
                    "COPY_CHANGED",
                    "Copy ownership ledger was replaced or moved",
                )
                raw = _read_file(root, MARKER)
                require(
                    hashlib.sha256(raw).hexdigest() == context.marker_sha256,
                    "COPY_OWNER",
                    "Immutable copy ownership record changed",
                )
                owner = _owner(
                    raw,
                    context.owner.get("approval"),
                    context.owner.get("destination_id"),
                    os.fstat(root),
                    os.fstat(ledger),
                )
                require(owner == context.owner, "COPY_OWNER", "Copy ownership context changed")
                current = _open_directory(context.root)
                try:
                    require(
                        _identity(os.fstat(current)) == context.identity,
                        "COPY_CHANGED",
                        "Copy directory was replaced or moved",
                    )
                finally:
                    os.close(current)

            check()
            yield root, ledger
            check()
        finally:
            if ledger is not None:
                os.close(ledger)
            os.close(root)


def _relative(context, target):
    require(
        isinstance(target, (str, os.PathLike)), "COPY_PATH", "Output path must be text or a path"
    )
    target = Path(target)
    if not target.is_absolute():
        target = context.root / target
    try:
        relative = target.relative_to(context.root).as_posix()
    except ValueError as exc:
        raise Problem("COPY_PATH", "Output is outside its owned copy directory") from exc
    parts = rel_parts(relative)
    require(
        len(relative.encode("utf-8")) <= MAX_RELATIVE_BYTES and parts[0] not in (LEDGER, MARKER),
        "COPY_PATH",
        "Invalid or oversized publication object path",
        path=relative,
    )
    return relative, parts


def _expected(expected):
    require(
        isinstance(expected, dict)
        and type(expected.get("size")) is int
        and 0 <= expected["size"] <= 2**63 - 1
        and isinstance(expected.get("sha256"), str)
        and _HEX.fullmatch(expected["sha256"]) is not None,
        "COPY_EXPECTATION",
        "Copy object requires an exact byte length and SHA-256 digest",
    )


def _claim_name(relative):
    return hashlib.sha256(relative.encode("utf-8")).hexdigest() + ".json"


def _claim(ledger, context, relative, expected):
    try:
        raw = _read_file(ledger, _claim_name(relative))
    except FileNotFoundError:
        return None
    value = _parse(raw)
    _expected(value)
    require(
        value.get("format") == "ArchivistCopyObject/1"
        and value.get("transaction_id") == context.owner["transaction_id"]
        and value.get("path") == relative
        and value.get("size") == expected["size"]
        and value.get("sha256") == expected["sha256"]
        and isinstance(value.get("identity"), dict),
        "COPY_CLAIM",
        "Existing object has a different ownership or content claim",
        path=relative,
    )
    _limit(context, len(raw), _claim_name(relative))
    return value


def _allow_mutation(root, relative):
    if relative == COMMIT:
        return
    try:
        os.stat(COMMIT, dir_fd=root, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise Problem(
        "COPY_COMMITTED", "A commit record already exists; no additional objects may be written"
    )


@contextlib.contextmanager
def _target_parent(root, parts, create, relative):
    descriptor = os.dup(root)
    try:
        for part in parts[:-1]:
            try:
                child = os.open(part, _dir_flags(), dir_fd=descriptor)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                _allow_mutation(root, relative)
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                    os.fsync(descriptor)
                except FileExistsError:
                    pass
                child = os.open(part, _dir_flags(), dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def _check_object_location(root, parts, parent, descriptor):
    """A pinned handle alone does not prove its name still refers to it."""
    with _target_parent(root, parts, False, "/".join(parts)) as visible_parent:
        require(
            visible_parent is not None
            and _identity(os.fstat(visible_parent)) == _identity(os.fstat(parent)),
            "COPY_CHANGED",
            "Publication object parent was replaced or moved",
        )
        visible = os.stat(parts[-1], dir_fd=visible_parent, follow_symlinks=False)
        require(
            stat.S_ISREG(visible.st_mode) and _stable(visible) == _stable(os.fstat(descriptor)),
            "COPY_CHANGED",
            "Publication object name no longer identifies its owned bytes",
        )


def _transfer(stream, target, expected, progress, context, *, read_only=False):
    _expected(expected)
    relative, parts = _relative(context, target)
    _limit(context, expected["size"], relative)
    if progress:
        progress.check()
    with _reservation(context) as (root, ledger):
        claim = _claim(ledger, context, relative, expected)
        with _target_parent(root, parts, not read_only, relative) as parent:
            if parent is None:
                require(claim is None, "COPY_CLAIM", "Claimed object is missing")
                return {
                    "size": 0,
                    "sha256": None,
                    "reused": False,
                    "prefix_bytes": 0,
                    "written_bytes": 0,
                }
            flags = os.O_RDONLY if read_only else os.O_RDWR | os.O_APPEND
            try:
                if read_only:
                    descriptor = os.open(
                        parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
                    )
                else:
                    descriptor = _open_write(
                        parent, parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK
                    )
            except FileNotFoundError:
                require(claim is None, "COPY_CLAIM", "Claimed object is missing", path=relative)
                if read_only:
                    return {
                        "size": 0,
                        "sha256": None,
                        "reused": False,
                        "prefix_bytes": 0,
                        "written_bytes": 0,
                    }
                _allow_mutation(root, relative)
                descriptor = _open_write(
                    parent,
                    parts[-1],
                    os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                )
                try:
                    created = _regular(descriptor)
                    os.fsync(descriptor)
                    os.fsync(parent)
                    claim = {
                        "format": "ArchivistCopyObject/1",
                        "transaction_id": context.owner["transaction_id"],
                        "path": relative,
                        "size": expected["size"],
                        "sha256": expected["sha256"],
                        "identity": _identity(created),
                    }
                    raw = canonical(claim) + b"\n"
                    require(
                        len(raw) <= MAX_METADATA,
                        "COPY_METADATA_SIZE",
                        "Object ownership claim is oversized",
                    )
                    _limit(context, len(raw), _claim_name(relative))
                    _exclusive_bytes(ledger, _claim_name(relative), raw)
                except BaseException:
                    os.close(descriptor)
                    raise
            try:
                before = _regular(descriptor)
                require(
                    claim is not None and _persistent_identity(claim.get("identity"), before),
                    "COPY_CLAIM",
                    "Refusing an unowned or replaced destination object",
                    path=relative,
                )
                prefix = before.st_size
                require(
                    prefix <= expected["size"],
                    "COPY_CONFLICT",
                    "Existing object is longer than its expected content",
                    path=relative,
                )
                if progress:
                    progress.phase("Check owned copy prefix", prefix, "bytes")
                hashed = hashlib.sha256()
                remaining = prefix
                while remaining:
                    if progress:
                        progress.check()
                    block = os.read(descriptor, min(CHUNK, remaining))
                    require(
                        block and block == stream.read(len(block)),
                        "COPY_CONFLICT",
                        "Existing copy prefix differs from its staged source",
                        path=relative,
                    )
                    hashed.update(block)
                    remaining -= len(block)
                    if progress:
                        progress.advance(len(block), relative)
                require(
                    _stable(before) == _stable(os.fstat(descriptor)),
                    "COPY_CHANGED",
                    "Owned object changed during prefix verification",
                    path=relative,
                )
                _check_object_location(root, parts, parent, descriptor)
                if prefix == expected["size"]:
                    require(
                        hashed.hexdigest() == expected["sha256"],
                        "COPY_HASH",
                        "Completed object differs from its expected digest",
                        path=relative,
                    )
                if read_only:
                    return {
                        "size": prefix,
                        "sha256": hashed.hexdigest() if prefix == expected["size"] else None,
                        "reused": prefix == expected["size"],
                        "prefix_bytes": prefix,
                        "written_bytes": 0,
                    }
                written = 0
                if prefix < expected["size"]:
                    _allow_mutation(root, relative)
                    if progress:
                        progress.phase(
                            "Append missing copy bytes", expected["size"] - prefix, "bytes"
                        )
                    while prefix + written < expected["size"]:
                        if progress:
                            progress.check()
                        block = stream.read(min(CHUNK, expected["size"] - prefix - written))
                        require(
                            bool(block),
                            "COPY_HASH",
                            "Staged object ended before its declared length",
                            path=relative,
                        )
                        _write_all(descriptor, block, progress)
                        hashed.update(block)
                        written += len(block)
                        if progress:
                            progress.advance(len(block), relative)
                require(
                    not stream.read(1) and hashed.hexdigest() == expected["sha256"],
                    "COPY_HASH",
                    "Copied bytes differ from the approved object",
                    path=relative,
                )
                after = _regular(descriptor)
                path_after = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                require(
                    after.st_size == expected["size"]
                    and _identity(after) == _identity(before)
                    and _identity(path_after) == _identity(before),
                    "COPY_CHANGED",
                    "Owned output changed during the copy",
                    path=relative,
                )
                os.fsync(descriptor)
                os.fsync(parent)
                _check_object_location(root, parts, parent, descriptor)
                if progress:
                    progress.check()
                return {
                    "size": expected["size"],
                    "sha256": hashed.hexdigest(),
                    "reused": written == 0,
                    "prefix_bytes": prefix,
                    "written_bytes": written,
                }
            finally:
                os.close(descriptor)


@contextlib.contextmanager
def _source(source, expected, context):
    _expected(expected)
    source = no_links(Path(source))
    require(
        context.root not in (source, *source.parents),
        "COPY_OVERLAP",
        "Staged source must be outside the copy reservation",
    )
    with _io_errors(source):
        descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            require(
                stat.S_ISREG(before.st_mode) and before.st_size == expected["size"],
                "COPY_SOURCE",
                "Staged source is not the declared regular object",
                path=str(source),
            )
            yield stream
            require(
                _stable(before) == _stable(os.fstat(stream.fileno()))
                and _stable(before) == _stable(no_links(source).stat()),
                "ARTIFACT_CHANGED",
                "Staged source changed during copy verification",
                path=str(source),
            )


def checked_prefix(source, target, expected, progress, context):
    """Read-only credit for an owned prefix proven equal to its staged source."""
    with _source(source, expected, context) as stream:
        result = _transfer(stream, target, expected, progress, context, read_only=True)
    return result["prefix_bytes"]


def copy_object(source, target, expected, progress, context):
    relative, _ = _relative(context, target)
    require(relative != COMMIT, "COPY_PATH", "Commit records must use the control writer")
    with _source(source, expected, context) as stream:
        result = _transfer(stream, target, expected, progress, context)
    return result


def _check_commit(data, context):
    record = _parse(data)
    required = {
        "format",
        "state",
        "approval",
        "catalogue_sha256",
        "seal_sha256",
        "copy_sha256",
        "replica_sha256",
    }
    require(
        set(record) == required
        and record.get("format") == "AP20Commit/1"
        and record.get("state") == "COMMITTED"
        and record.get("approval") == context.owner["approval"]
        and record.get("copy_sha256") == context.marker_sha256
        and all(
            isinstance(record.get(key), str) and _HEX.fullmatch(record[key]) is not None
            for key in ("catalogue_sha256", "seal_sha256", "replica_sha256")
        ),
        "COPY_COMMIT",
        "Commit record does not bind this copy transaction",
    )
    with _reservation(context) as (root, _):
        for name, key in (
            ("ARCHIVE.json", "catalogue_sha256"),
            ("SHA256SUMS", "seal_sha256"),
            ("REPLICA.json", "replica_sha256"),
        ):
            raw = _read_file(root, name, MAX_CONTROL)
            require(
                hashlib.sha256(raw).hexdigest() == record[key],
                "COPY_COMMIT",
                "Commit digest differs from an immutable control object",
                path=name,
            )


def write_control(target, data, progress, context):
    require(
        isinstance(data, bytes) and len(data) <= MAX_CONTROL,
        "COPY_METADATA_SIZE",
        "Control content must be bounded bytes",
    )
    relative, _ = _relative(context, target)
    if relative == COMMIT:
        _check_commit(data, context)
    expected = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return _transfer(io.BytesIO(data), target, expected, progress, context)


def metadata_bytes(context):
    """Actual ownership overhead only: immutable COPY and object claims.

    Payload and recovery-kit bytes are not included. This is safe credit for
    already allocated protocol metadata, not evidence of payload verification.
    """
    total = 0
    with _reservation(context) as (root, ledger):
        total += len(_read_file(root, MARKER))
        count = 0
        with os.scandir(ledger) as entries:
            for entry in entries:
                count += 1
                require(count <= MAX_OBJECTS, "COPY_OBJECT_COUNT", "Too many ownership claims")
                require(
                    re.fullmatch(r"[0-9a-f]{64}\.json", entry.name) is not None,
                    "COPY_CLAIM",
                    "Unexpected file in ownership ledger",
                )
                raw = _read_file(ledger, entry.name)
                value = _parse(raw)
                _expected(value)
                relative, _ = _relative(context, value.get("path", ""))
                require(
                    _claim_name(relative) == entry.name,
                    "COPY_CLAIM",
                    "Ownership filename does not match its object",
                )
                _claim(ledger, context, relative, value)
                total += len(raw)
    return total
