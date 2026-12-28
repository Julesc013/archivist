#!/usr/bin/env python3
"""AP20Archive/1 and /2 independent recovery. Python 3.8+; optional zstd.

This file is copied, unmodified, into every archive set as RESTORE.py. It does not
import Archivist, open its workspace, trust executable metadata, or use
extractall(). Checksums establish integrity relative to the supplied catalogue,
not authenticity against an attacker who can replace that catalogue.
"""

from __future__ import annotations
import sys

# Disable interpreter cache writes before loading the standalone reader's
# dependencies. The portable entry point applies this before package imports.
# ruff: noqa: E402
sys.dont_write_bytecode = True

import argparse
from array import array
import bisect
import base64
import binascii
import struct
import contextlib
import contextvars
import gzip
import hashlib
import io
import itertools
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
import unicodedata
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
from pathlib import Path

CHUNK = 1024 * 1024
MAX_JSON = 16 * 1024 * 1024
MAX_LINE = 128 * 1024
MAX_MEMBERS = 20_000_000
ZIP_METHODS = {"zip-store": zipfile.ZIP_STORED, "zip-deflate": zipfile.ZIP_DEFLATED}
SEVEN_SIGNATURE = b"7z\xbc\xaf\x27\x1c\x00\x04"
SEVEN_METHODS = ("7z-copy", "7z-lzma2")
SEVEN_FEATURE = "7z-nonsolid-v1"
MAX_SEVEN_MEMBERS = 65536
MAX_SEVEN_HEADER = 8 * 1024**2
CONTAINER_METHODS = tuple(ZIP_METHODS) + SEVEN_METHODS
ZIP_FEATURE = "zip-payload-v1"
TAR_HEADER_FEATURE = "ordinary-tar-headers-v1"
TAR_HEADERS = ("ustar", "gnu")
TAR_FILTERS = ("bzip2", "xz")
TAR_FILTER_FEATURE = "bzip2-xz-payload-v1"
MAX_ZIP_MEMBERS = 65_536
MAX_ZIP_CENTRAL = 8 * 1024**2
MAX_MEMBER_PATH_BYTES = 32_768
# Signed object lengths match the catalogue. Never allocate from this limit.
MAX_BYTES = (1 << 63) - 1
LEGACY_OBJECT_BYTES = 1 << 48
LARGE_OBJECT_CAPABILITY = "signed-object-length-v1"
LEGACY_PLAN_COUNT = 100_000
# A count on a partial set never authorizes allocation of missing entries.
# Inline catalogues and each independent JSON record remain bounded.
MAX_PACKAGES = (1 << 63) - 1
LARGE_PLAN_CAPABILITY = "large-plan-count-v1"
PAGED_CATALOGUE = "package-pages-v1"
DIRECTORY_GROUPS = "directory-groups-v1"
CATALOGUE_PREFIX = b'{"catalogue_layout":"package-pages-v1",\n'
PACKAGE_PREFIX = b'"packages":[\n'
CATALOGUE_END = b"]}\n"
MAX_SELECTION_BYTES = MAX_PACKAGES * MAX_BYTES
BASE_PROFILE = "logical-files-v1"
XATTR_PROFILE = "posix-user-xattrs-v1"
APPLE_PROFILE = "apple-forks-v1"
WINDOWS_PROFILE = "windows-ads-v1"
NATIVE_PROFILES = (APPLE_PROFILE, WINDOWS_PROFILE)
NATIVE_FEATURE = "native-streams-v1"
# Descriptive helper interface, not an on-media required feature. Older sealed
# readers retain their own command contract when a build is continued.
WRITE_APPROVAL_CAPABILITY = "explicit-write-approval-v1"
HELPER_CAPABILITIES = (
    "exclusive-copy-v1",
    NATIVE_FEATURE,
    ZIP_FEATURE,
    SEVEN_FEATURE,
    TAR_FILTER_FEATURE,
    TAR_HEADER_FEATURE,
    WRITE_APPROVAL_CAPABILITY,
    LARGE_PLAN_CAPABILITY,
    LARGE_OBJECT_CAPABILITY,
    PAGED_CATALOGUE,
    DIRECTORY_GROUPS,
)
NATIVE_EXPORT_ROOT = ".archivist-native-metadata"
NATIVE_POLICIES = ("native", "portable", "discard")
MAX_XATTR_BYTES = 64 * 1024
MAX_XATTRS = 64
MAX_NATIVE_STREAMS = 64
ROOT_CONTROL_FILES = frozenset(
    (
        "ARCHIVE.json",
        "ARCHIVE.html",
        "README.txt",
        "RESTORE.py",
        "SHA256SUMS",
        "BUILD.json",
        "COPY.json",
        "REPLICA.json",
        "COMMIT.json",
    )
)


class RecoveryError(Exception):
    pass


_scratch_root = contextvars.ContextVar("archivist_recovery_scratch", default=None)
_native_write_check = contextvars.ContextVar("archivist_native_write_check", default=None)
_native_command_starter = contextvars.ContextVar("archivist_native_command_starter", default=None)


@contextlib.contextmanager
def native_command_scope(starter):
    """Optional in-process evidence hook; the sealed reader stays independent."""
    token = _native_command_starter.set(starter)
    try:
        yield
    finally:
        _native_command_starter.reset(token)


def decoder_arguments(executable):
    return [str(executable), "-q", "-d", "-c", "--memory=512MB"]


@contextlib.contextmanager
def scratch_scope(path, *, cache=None):
    """Use explicitly assigned scratch; never discover writable system temp paths."""
    root = no_links(Path(path))
    check(root.is_dir(), "Approved scratch storage must be an existing directory")
    facts = filesystem_facts(root)
    check(facts.get("read_only") is not True, "Approved scratch storage is read-only")
    check("ltfs" not in str(facts.get("driver", "")).lower(), "Scratch cannot use LTFS")
    parent = _scratch_root.get()
    if cache is None and parent is not None:
        cache = parent[1]
    token = _scratch_root.set((str(root), cache))
    try:
        yield root
    finally:
        _scratch_root.reset(token)


def scratch_directory():
    scope = _scratch_root.get()
    check(scope is not None, "Scratch storage needs explicit assignment and approval")
    return scope[0]


@contextlib.contextmanager
def temporary_file(prefix="archivist-scratch-", *, discard_on_close=False):
    """Acquire the writable stream while its path is still linked and reviewable.

    Python 3.8/3.9 TemporaryFile can wrap an already unlinked descriptor.
    NamedTemporaryFile lets the write guard check both creation and wrapping.
    A single-stream caller can then request kernel cleanup on last close.
    """
    native_delete = discard_on_close and os.name == "nt"
    stream = tempfile.NamedTemporaryFile(
        mode="w+b", prefix=prefix, dir=scratch_directory(), delete=native_delete
    )
    identity = None
    primary = None
    remove = not native_delete

    def unlink_owned():
        path = no_links(Path(stream.name))
        current = path.stat()
        check(
            identity == (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)),
            "Temporary scratch file changed before cleanup",
        )
        path.unlink()

    try:
        opened = os.fstat(stream.fileno())
        identity = (opened.st_dev, opened.st_ino, stat.S_IFMT(opened.st_mode))
        if discard_on_close and not native_delete:
            # No payload until the only directory entry has been removed.
            # Keep this stream open throughout. A second descriptor wrapper
            # must still pass the normal write checks, which refuse deleted paths.
            check(opened.st_nlink == 1, "Temporary scratch needs a single link")
            unlink_owned()
            remove = False
            check(os.fstat(stream.fileno()).st_nlink == 0, "Scratch name is still linked")
        yield stream
    except BaseException as exc:
        primary = exc
        raise
    finally:
        # Try both cleanup steps and preserve the original operation failure.
        # A cleanup failure on its own must still fail the operation.
        cleanup_errors = []
        try:
            stream.close()
        except BaseException as exc:
            cleanup_errors.append(exc)
        if remove:
            try:
                unlink_owned()
            except BaseException as exc:
                cleanup_errors.append(exc)
        if cleanup_errors:
            if primary is None:
                raise cleanup_errors[0]
            primary.scratch_cleanup_errors = getattr(primary, "scratch_cleanup_errors", []) + [
                str(error) for error in cleanup_errors
            ]


@contextlib.contextmanager
def _scratch_cleanup(cleanup):
    """Report cleanup faults without obscuring a failed operation."""
    try:
        yield
    except BaseException as primary:
        try:
            cleanup()
        except BaseException as secondary:
            primary.scratch_cleanup_errors = getattr(primary, "scratch_cleanup_errors", []) + [
                str(secondary)
            ]
        raise
    else:
        cleanup()


@contextlib.contextmanager
def temporary_database(prefix="archivist-index-", *, cache=None):
    folder = tempfile.TemporaryDirectory(prefix=prefix, dir=scratch_directory())
    with _scratch_cleanup(folder.cleanup):
        db = sqlite3.connect(str(Path(folder.name) / "index.sqlite"))
        with _scratch_cleanup(db.close):
            # SQLite's anonymous temporary files otherwise follow process-wide
            # environment paths that may refer to protected source media.
            db.execute("PRAGMA temp_store=MEMORY")
            # The independent reader can use SQLite's native cache default.
            # A host application can supply its live sizing policy.
            if cache is None:
                cache = _scratch_root.get()[1]
            if cache is not None:
                cache(db)
            yield db


@contextlib.contextmanager
def native_write_scope(callback):
    token = _native_write_check.set(callback)
    try:
        yield
    finally:
        _native_write_check.reset(token)


def output_binding(root, output):
    """Shared source and destination facts for both sets and single-file archives."""
    archive = no_links(Path(root))
    target = no_links(Path(output), missing=True)
    check(not target.exists(), "Restore destination must not already exist")
    check(target.parent.is_dir(), "Restore parent directory must exist")
    check(
        paths_disjoint(archive, target),
        "Restore destination overlaps archive set",
    )
    facts = filesystem_facts(target.parent)
    check(facts.get("read_only") is not True, "Restore destination volume is read-only")
    stable = {
        key: facts.get(key) for key in ("driver", "mount_id", "mount_path", "source", "volume_id")
    }
    return {
        "format": "ArchivistRecoveryWriteApproval/1",
        "archive": str(archive),
        "archive_identity": directory_identity(archive),
        "output": str(target),
        "parent_identity": directory_identity(target.parent),
        "storage_identity": stable,
        "role": "restore",
        "owned_sibling_prefixes": ["." + target.name + ".partial-", ".archivist-storage-check-"],
        "scope": "This restore and its owned partial/probe files only; no permanent media unlock",
    }


def write_review(root, output, *, member_paths=None, _catalogue_sha256=None):
    """Bind independent recovery to the reviewed archive-set generation."""
    value = output_binding(root, output)
    value["catalogue_sha256"] = _catalogue_sha256 or file_hash(
        located(Path(value["archive"]), "ARCHIVE.json")
    )
    if member_paths is not None:
        value["member_paths"] = MemberSelection(member_paths).paths
    return {**value, "approval": hashlib.sha256(canonical(value)).hexdigest()}


def check(ok, message):
    if not ok:
        raise RecoveryError(message)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _unique(pairs):
    value = {}
    for k, v in pairs:
        check(k not in value, "Duplicate JSON key: " + k)
        value[k] = v
    return value


def _json_bytes(path, limit):
    size = path.stat().st_size if path.is_file() else -1
    check(0 <= size <= limit, "Missing or oversized JSON: " + str(path))
    with path.open("rb") as stream:
        data = stream.read(size)
        check(len(data) == size and not stream.read(1), "JSON changed while reading: " + str(path))
    return data


def _decode_json(data):
    return json.loads(
        data.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_constant=lambda v: (_ for _ in ()).throw(RecoveryError("Nonfinite JSON number")),
    )


def read_json(path, limit=MAX_JSON):
    return _decode_json(_json_bytes(path, limit))


def _receipt_json(path, expected, mismatch, progress, phase):
    """Verify the exact bounded byte string that will be decoded."""
    data = _json_bytes(path, MAX_JSON)
    check(hashlib.sha256(data).hexdigest() == expected, mismatch)
    pulse(progress, phase, len(data), len(data), str(path))
    return _decode_json(data)


def number(value, label):
    check(type(value) is int and 0 <= value <= MAX_BYTES, "Invalid " + label)
    return value


def sha_text(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def valid_helper_capabilities(items):
    """Optional promises share the enclosing document's byte budget."""
    return (
        isinstance(items, list)
        and all(isinstance(item, str) and re.fullmatch(r"[a-z0-9-]+", item) for item in items)
        and len(items) == len(set(items))
    )


def format_features(document, kind):
    """Negotiate extensions without silently downgrading preservation guarantees."""
    profile = document.get("preservation", BASE_PROFILE)
    check(
        profile in (BASE_PROFILE, XATTR_PROFILE) + NATIVE_PROFILES,
        "Unsupported preservation profile",
    )
    percent = document.get("parity_percent", 0)
    check(type(percent) is int and 0 <= percent <= 100, "Invalid parity percentage")
    expected = set()
    if kind == "Package" and document.get("codec") in tuple(ZIP_METHODS):
        expected.add(ZIP_FEATURE)
    if kind == "Package" and document.get("codec") in SEVEN_METHODS:
        expected.add(SEVEN_FEATURE)
    if "seven_payloads" in document:
        check(kind == "Archive" and document["seven_payloads"] is True, "Invalid 7z declaration")
        expected.add(SEVEN_FEATURE)
    if SEVEN_FEATURE in expected:
        check(profile == BASE_PROFILE, "7z requires the logical-files profile")
    if kind == "Package" and document.get("codec") in TAR_FILTERS:
        expected.add(TAR_FILTER_FEATURE)
    if "tar_format" in document:
        check(
            document["tar_format"] in TAR_HEADERS
            and profile == BASE_PROFILE
            and (kind == "Archive" or document.get("codec") not in CONTAINER_METHODS),
            "Unsupported TAR header profile",
        )
        expected.add(TAR_HEADER_FEATURE)
    if "tar_filters" in document:
        filters = document["tar_filters"]
        check(
            kind == "Archive"
            and isinstance(filters, list)
            and 0 < len(filters) <= len(TAR_FILTERS)
            and all(name in TAR_FILTERS for name in filters)
            and sorted(set(filters)) == filters,
            "Invalid TAR wrapper declaration",
        )
        expected.add(TAR_FILTER_FEATURE)
    if "zip_payloads" in document:
        check(kind == "Archive" and document["zip_payloads"] is True, "Invalid ZIP declaration")
        expected.add(ZIP_FEATURE)
    if ZIP_FEATURE in expected:
        check(profile == BASE_PROFILE, "ZIP requires the logical-files profile")
    if profile == XATTR_PROFILE:
        expected.add(XATTR_PROFILE)
    elif profile in NATIVE_PROFILES:
        expected.update((profile, NATIVE_FEATURE))
    if percent:
        expected.add("par2-sidecars-v1")
    publication = document.get("publication")
    if publication is not None:
        check(
            kind == "Archive" and publication == "exclusive-copy-v1",
            "Unsupported publication protocol",
        )
        check(sha_text(document.get("copy_approval")), "Invalid exclusive-copy approval identity")
        expected.add("exclusive-copy-v1")
    else:
        check("copy_approval" not in document, "Undeclared copy publication identity")
    capabilities = document.get("helper_capabilities", [])
    check(valid_helper_capabilities(capabilities), "Invalid helper capability declaration")
    if "directory_metadata_groups" in document:
        check(
            kind == "Archive"
            and DIRECTORY_GROUPS in capabilities
            and "directory_metadata_dependencies" not in document
            and "directory_metadata_packages" not in document,
            "Conflicting directory declarations or incompatible sealed reader",
        )
        expected.add(DIRECTORY_GROUPS)
    if "catalogue_layout" in document:
        check(
            kind == "Archive"
            and document["catalogue_layout"] == PAGED_CATALOGUE
            and PAGED_CATALOGUE in capabilities,
            "Unsupported catalogue layout or sealed reader",
        )
        expected.add(PAGED_CATALOGUE)
    if publication:
        check(
            "exclusive-copy-v1" in capabilities,
            "The sealed helper does not declare exclusive-copy support",
        )
    if kind == "Archive" and TAR_HEADER_FEATURE in expected:
        check(
            TAR_HEADER_FEATURE in capabilities, "Sealed helper cannot read this TAR header profile"
        )
    if kind == "Archive" and TAR_FILTER_FEATURE in expected:
        check(
            TAR_FILTER_FEATURE in capabilities, "Sealed helper does not support these TAR wrappers"
        )
    if kind == "Archive" and SEVEN_FEATURE in expected:
        check(SEVEN_FEATURE in capabilities, "Sealed helper does not declare 7z support")
    if kind == "Archive" and ZIP_FEATURE in expected:
        check(ZIP_FEATURE in capabilities, "Sealed helper does not declare ZIP support")
    if kind == "Archive" and profile in NATIVE_PROFILES:
        check(
            NATIVE_FEATURE in capabilities,
            "The sealed helper does not declare native-stream support",
        )
    features = document.get("required_features", [])
    check(valid_helper_capabilities(features), "Invalid required features")
    for feature in features:
        if feature not in expected:
            display = feature if len(feature) <= 80 else feature[:80] + "..."
            raise RecoveryError(
                "Unsupported or contradictory required features ("
                + display
                + "). Check the original set and use a matching reader."
            )
    missing = expected.difference(features)
    check(not missing, "Missing required features (" + ", ".join(sorted(missing)) + ")")
    required_format = "AP20" + kind + ("/2" if expected else "/1")
    check(
        document.get("format") == required_format,
        "Unsupported or contradictory " + kind + " format",
    )
    return profile


def xattr_values(values):
    """Decode bounded canonical JSON xattrs. PAX values themselves are raw bytes."""
    check(isinstance(values, dict) and len(values) <= MAX_XATTRS, "Invalid user xattrs")
    result = {}
    total = 0
    for name, encoded in values.items():
        check(
            isinstance(name, str)
            and name.startswith("user.")
            and len(name) > 5
            and not any(char in name for char in ("\0", "\n", "="))
            and len(name.encode("utf-8")) <= 255,
            "Invalid user xattr name",
        )
        check(
            isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_XATTR_BYTES + 2) // 3),
            "Oversized xattr value",
        )
        try:
            value = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeError) as exc:
            raise RecoveryError("Invalid base64 user xattr") from exc
        check(base64.b64encode(value).decode("ascii") == encoded, "Noncanonical base64 user xattr")
        total += len(value)
        check(total <= MAX_XATTR_BYTES, "User xattrs exceed the per-member limit")
        result[name] = value
    return result


def xattr_pax(values):
    # SCHILY.xattr stores the actual bytes, not base64. Python's PAX writer uses
    # hdrcharset=BINARY and surrogateescape for non-UTF-8 values; GNU tar can
    # restore these using --xattrs --xattrs-include=user.*.
    return {
        "SCHILY.xattr." + name: value.decode("utf-8", "surrogateescape")
        for name, value in xattr_values(values).items()
    }


def native_attribute_name(name):
    return isinstance(name, str) and (
        name == "com.apple.FinderInfo"
        or name.startswith("com.apple.metadata:")
        or (name.startswith("user.") and len(name) > 5)
    )


def native_attribute_values(values, profile):
    """Decode only the bounded selected attributes defined by a native profile."""
    check(isinstance(values, dict) and len(values) <= MAX_XATTRS, "Invalid native attributes")
    if profile == WINDOWS_PROFILE:
        check(not values, "Windows ADS profile cannot declare Apple attributes")
    result = {}
    total = 0
    for name, encoded in values.items():
        check(
            native_attribute_name(name)
            and len(name.encode("utf-8")) <= 255
            and not any(char in name for char in ("\0", "\n", "=")),
            "Invalid selected native attribute name",
        )
        check(
            isinstance(encoded, str) and len(encoded) <= 4 * ((MAX_XATTR_BYTES + 2) // 3),
            "Oversized native attribute value",
        )
        try:
            value = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeError) as exc:
            raise RecoveryError("Invalid base64 native attribute") from exc
        check(base64.b64encode(value).decode("ascii") == encoded, "Noncanonical native attribute")
        total += len(value)
        check(total <= MAX_XATTR_BYTES, "Native attributes exceed the per-member limit")
        result[name] = value
    return result


def native_stream_name(kind, name, profile):
    check(isinstance(name, str), "Invalid native stream name")
    if profile == APPLE_PROFILE:
        check(
            kind == "resource-fork" and name == "com.apple.ResourceFork",
            "Unsupported Apple native stream",
        )
    else:
        check(profile == WINDOWS_PROFILE, "Unsupported native metadata profile")
        check(
            kind == "alternate-data"
            and bool(name)
            and len(name.encode("utf-16-le")) <= 510
            and not any(char in name for char in ("\0", "/", "\\", ":")),
            "Invalid Windows alternate-data stream name",
        )
    return name


def native_metadata_values(value, profile):
    check(
        isinstance(value, dict)
        and set(value) == {"profile", "basis", "attributes", "excluded", "streams"}
        and value.get("profile") == profile
        and value.get("basis") == "build-observed",
        "Invalid native metadata declaration",
    )
    native_attribute_values(value["attributes"], profile)
    excluded = value["excluded"]
    check(
        isinstance(excluded, list)
        and len(excluded) <= 256
        and all(
            isinstance(name, str)
            and bool(name)
            and len(name.encode("utf-8")) <= 255
            and not any(char in name for char in ("\0", "\n"))
            and not native_attribute_name(name)
            and name != "com.apple.ResourceFork"
            for name in excluded
        )
        and len(excluded) == len(set(excluded))
        and (profile != WINDOWS_PROFILE or not excluded),
        "Invalid excluded-native-attribute ledger",
    )
    streams = value["streams"]
    check(
        isinstance(streams, list)
        and len(streams) <= MAX_NATIVE_STREAMS
        and (profile != APPLE_PROFILE or len(streams) <= 1),
        "Invalid native stream inventory",
    )
    names = []
    for stream in streams:
        check(
            isinstance(stream, dict)
            and set(stream) == {"kind", "name", "offset", "size", "sha256"},
            "Invalid native stream reference",
        )
        name = native_stream_name(stream["kind"], stream["name"], profile)
        names.append(name)
        number(stream["offset"], "native stream offset")
        number(stream["size"], "native stream size")
        check(
            stream["offset"] + stream["size"] <= MAX_BYTES and sha_text(stream["sha256"]),
            "Invalid native stream extent or checksum",
        )
    check(len(set(names)) == len(names), "Duplicate native stream name")
    check(
        [stream["name"] for stream in streams] == sorted(stream["name"] for stream in streams),
        "Native stream inventory is not in canonical order",
    )
    return value


def native_manifest_extent(row, profile, offset):
    """Validate exact raw-object coverage without retaining member inventories."""
    if profile not in NATIVE_PROFILES:
        return offset
    value = native_metadata_values(row.get("native_metadata"), profile)
    for stream in value["streams"]:
        check(stream["offset"] == offset, "Native stream references overlap or leave a gap")
        offset += stream["size"]
        check(offset <= MAX_BYTES, "Native stream object exceeds its safety limit")
    return offset


class NativeStreamReader:
    """One bounded sequential read of all native bytes, independently of the TAR."""

    def __init__(self, root, receipt, progress=None):
        self.record = receipt.get("native_streams")
        self.progress = progress
        self.stream = None
        self.done = self.members = self.attributes = self.excluded = 0
        self.hash = hashlib.sha256()
        if self.record is not None:
            self.path = located(root, self.record["path"])
            self.stream = self.path.open("rb")
            try:
                self.identity = os.fstat(self.stream.fileno())
                check(
                    stat.S_ISREG(self.identity.st_mode)
                    and self.identity.st_size == self.record["bytes"],
                    "Native stream object identity or length differs",
                )
            except BaseException:
                self.close()
                raise

    def member(self, row, profile, consume=None):
        if profile not in NATIVE_PROFILES:
            return
        value = native_metadata_values(row.get("native_metadata"), profile)
        self.attributes += len(value["attributes"])
        self.excluded += len(value["excluded"])
        for descriptor in value["streams"]:
            check(
                descriptor["offset"] == self.done, "Native stream references overlap or leave a gap"
            )
            check(
                self.done + descriptor["size"] <= self.record["bytes"],
                "Native stream reference exceeds its object",
            )
            h = hashlib.sha256()
            left = descriptor["size"]

            # A consumer receives a bounded iterator and must drain it. Native
            # restore and portable export share the same archive-side checks.
            def blocks():
                nonlocal left
                while left:
                    pulse(
                        self.progress,
                        "Read native streams",
                        self.done,
                        self.record["bytes"],
                        row["name"],
                    )
                    block = self.stream.read(min(CHUNK, left))
                    check(block, "Truncated native stream object")
                    h.update(block)
                    self.hash.update(block)
                    self.done += len(block)
                    left -= len(block)
                    yield block

            if consume is None:
                for _ in blocks():
                    pass
            else:
                consume(descriptor, blocks())
            check(left == 0, "Native stream consumer did not read its complete extent")
            check(
                h.hexdigest() == descriptor["sha256"],
                "Native stream checksum mismatch: " + row["name"],
            )
            self.members += 1

    def finish(self):
        if self.record is not None:
            check(self.done == self.record["bytes"], "Unreferenced native stream object bytes")
            check(not self.stream.read(1), "Native stream object grew during verification")
            check(
                self.hash.hexdigest() == self.record["sha256"],
                "Native stream object checksum mismatch",
            )
            current = os.fstat(self.stream.fileno())
            path = no_links(self.path).stat()
            check(
                _native_owner_signature(current) == _native_owner_signature(self.identity)
                and _native_path_matches(path, self.identity),
                "Native stream object changed during verification",
            )

    def close(self):
        if self.stream is not None:
            primary = sys.exc_info()[1]
            try:
                self.stream.close()
            except BaseException as secondary:
                if primary is None:
                    raise
                primary.native_stream_close_error = str(secondary)


def require_native_host(profile, *, writing=False):
    check(profile in NATIVE_PROFILES, "Unsupported native metadata profile")
    if profile == APPLE_PROFILE:
        check(
            sys.platform == "darwin",
            "Apple forks require native macOS APIs; choose portable or discard recovery explicitly",
        )
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        apis = ("flistxattr", "fgetxattr", "fsetxattr") if writing else ("flistxattr", "fgetxattr")
        check(
            all(hasattr(libc, name) for name in apis),
            "Required native Darwin xattr APIs are unavailable",
        )
    else:
        check(
            sys.platform == "win32",
            "Windows ADS require native Windows APIs; choose portable or discard recovery explicitly",
        )


def _native_owner_signature(value):
    return (
        value.st_dev,
        value.st_ino,
        value.st_mode,
        value.st_size,
        value.st_mtime_ns,
        value.st_ctime_ns,
    )


def _native_path_matches(path_value, opened):
    """Compare APIs without mistaking Windows birth time for change time.

    Windows Python 3.12+ path stat can expose creation time as st_ctime,
    while fstat exposes change time. Descriptor-to-descriptor comparisons
    retain the full change-time guard. Windows pathname extension rules can
    also add executable mode bits absent from descriptor observations.
    """
    windows = sys.platform == "win32"

    def common(value):
        return (
            value.st_dev,
            value.st_ino,
            stat.S_IFMT(value.st_mode) if windows else value.st_mode,
            value.st_size,
            value.st_mtime_ns,
        )

    if common(path_value) != common(opened):
        return False
    if windows and all(hasattr(value, "st_birthtime_ns") for value in (path_value, opened)):
        return path_value.st_birthtime_ns == opened.st_birthtime_ns
    return path_value.st_ctime_ns == opened.st_ctime_ns


@contextlib.contextmanager
def native_owner(path):
    """Open an ordinary owner, including Windows directories, without following links."""
    path = no_links(Path(path))
    if sys.platform == "win32" and path.is_dir():
        import ctypes
        from ctypes import wintypes
        import msvcrt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        # READ_ATTRIBUTES, all share modes, OPEN_EXISTING, BACKUP_SEMANTICS and
        # OPEN_REPARSE_POINT. The no-links check and fstat type check still apply.
        handle = create(str(path), 0x80, 7, None, 3, 0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle.restype = wintypes.BOOL
            kernel.CloseHandle(handle)
            raise
    else:
        descriptor = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
    try:
        opened = os.fstat(descriptor)
        current = no_links(path).stat()
        check(
            (stat.S_ISREG(opened.st_mode) or stat.S_ISDIR(opened.st_mode))
            and (opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino),
            "Native metadata owner changed before opening",
        )
        yield descriptor
    finally:
        primary = sys.exc_info()[1]
        try:
            os.close(descriptor)
        except BaseException as secondary:
            if primary is None:
                raise
            primary.native_owner_close_error = str(secondary)


def _windows_data_streams(path):
    """Read the documented FindFirst/NextStreamW inventory, never internal streams."""
    import ctypes
    from ctypes import wintypes

    class StreamData(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", ctypes.c_wchar * (260 + 36))]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    first, following, close = kernel.FindFirstStreamW, kernel.FindNextStreamW, kernel.FindClose
    first.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(StreamData), wintypes.DWORD]
    first.restype = wintypes.HANDLE
    following.argtypes = [wintypes.HANDLE, ctypes.POINTER(StreamData)]
    following.restype = wintypes.BOOL
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    data = StreamData()
    handle = first(str(path), 0, ctypes.byref(data), 0)
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        if code == 38:  # ERROR_HANDLE_EOF: no named data streams on a directory.
            return []
        raise RecoveryError(
            "Cannot enumerate Windows ADS (native error %d); unsupported filesystems are not empty inventories"
            % code
        )
    streams = []
    try:
        while True:
            name = data.name
            if name != "::$DATA":
                check(
                    name.startswith(":") and name.endswith(":$DATA"),
                    "Unsupported Windows stream type",
                )
                name = name[1:-6]
                native_stream_name("alternate-data", name, WINDOWS_PROFILE)
                size = number(data.size, "Windows ADS size")
                streams.append({"kind": "alternate-data", "name": name, "size": size})
                check(len(streams) <= MAX_NATIVE_STREAMS, "Too many Windows alternate data streams")
            if not following(handle, ctypes.byref(data)):
                code = ctypes.get_last_error()
                check(code == 38, "Windows ADS enumeration failed (native error %d)" % code)
                break
    finally:
        primary = sys.exc_info()[1]
        if not close(handle):
            problem = (
                "Cannot close Windows ADS enumeration handle (native error %d)"
                % ctypes.get_last_error()
            )
            if primary is None:
                raise RecoveryError(problem)
            primary.native_enumeration_close_error = problem
    names = [item["name"] for item in streams]
    check(len(set(names)) == len(names), "Windows ADS enumeration returned duplicate names")
    return sorted(streams, key=lambda item: item["name"])


def _apple_attributes(descriptor):
    """Use native size queries before allocating selected attribute values."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    names_api, value_api = libc.flistxattr, libc.fgetxattr
    names_api.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    names_api.restype = ctypes.c_ssize_t
    value_api.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint32,
        ctypes.c_int,
    ]
    value_api.restype = ctypes.c_ssize_t
    length = names_api(descriptor, None, 0, 0)
    if length < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    check(length <= 256 * 256, "Apple attribute-name inventory exceeds its bound")
    buffer = ctypes.create_string_buffer(max(1, length))
    actual = names_api(descriptor, buffer, length, 0)
    if actual < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    check(actual == length, "Apple attribute inventory changed during enumeration")
    raw = buffer.raw[:length]
    check(not raw or raw.endswith(b"\0"), "Malformed Apple attribute inventory")
    names = sorted(name.decode("utf-8", "strict") for name in raw.split(b"\0")[:-1])
    check(
        len(names) <= 256 and len(set(names)) == len(names),
        "Too many or duplicate Apple attributes",
    )
    values = {}
    total = 0
    for name in names:
        check(len(name.encode("utf-8")) <= 255, "Oversized Apple attribute name")
        if not native_attribute_name(name):
            continue
        check(len(values) < MAX_XATTRS, "Too many selected Apple attributes")
        encoded = name.encode("utf-8")
        size = value_api(descriptor, encoded, None, 0, 0, 0)
        if size < 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        total += size
        check(total <= MAX_XATTR_BYTES, "Selected Apple attributes exceed the per-member limit")
        value = ctypes.create_string_buffer(max(1, size))
        actual = value_api(descriptor, encoded, value, size, 0, 0)
        if actual < 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        check(actual == size, "Apple attribute changed during capture")
        values[name] = base64.b64encode(value.raw[:size]).decode("ascii")
    native_attribute_values(values, APPLE_PROFILE)
    return names, values


def _set_apple_attribute(descriptor, name, value):
    """Darwin's descriptor API, independent of Python's Linux-only os wrappers."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    write = libc.fsetxattr
    write.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint32,
        ctypes.c_int,
    ]
    write.restype = ctypes.c_int
    data = ctypes.create_string_buffer(value)
    guard = _native_write_check.get()
    if guard is not None:
        guard(descriptor)
    if write(descriptor, name.encode("utf-8"), data, len(value), 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def native_stream_path(owner, descriptor, profile):
    native_stream_name(descriptor["kind"], descriptor["name"], profile)
    if profile == APPLE_PROFILE:
        # Apple's named-resource-fork suffix is interpreted by the kernel; it is
        # a fixed protocol string, never assembled from untrusted stream names.
        return str(owner) + "/..namedfork/rsrc"
    return str(owner) + ":" + descriptor["name"] + ":$DATA"


def native_snapshot(path, descriptor, profile):
    """Bounded metadata-only source observation; stream bodies are not read."""
    require_native_host(profile)
    path = no_links(Path(path))
    owner = os.fstat(descriptor)
    check(
        _native_path_matches(path.stat(), owner),
        "Native metadata owner changed before observation",
    )
    check(
        not (getattr(owner, "st_file_attributes", 0) & 0x4000),
        "The native ADS profile cannot preserve EFS encryption and key custody",
    )
    values, excluded, streams = {}, [], []
    if profile == APPLE_PROFILE:
        names, values = _apple_attributes(descriptor)
        excluded = [
            name
            for name in names
            if not native_attribute_name(name) and name != "com.apple.ResourceFork"
        ]
        if "com.apple.ResourceFork" in names:
            stream = {"kind": "resource-fork", "name": "com.apple.ResourceFork"}
            stream["size"] = number(
                os.stat(native_stream_path(path, stream, profile)).st_size,
                "Apple resource fork size",
            )
            streams.append(stream)
    else:
        streams = _windows_data_streams(path)
    check(
        _native_owner_signature(owner) == _native_owner_signature(os.fstat(descriptor))
        and _native_path_matches(no_links(path).stat(), owner),
        "Native metadata owner changed during observation",
    )
    return {
        "profile": profile,
        "basis": "build-observed",
        "attributes": values,
        "excluded": excluded,
        "streams": streams,
    }


@contextlib.contextmanager
def native_source_stream(owner, descriptor, profile, expected_owner):
    """Open exactly one named stream while retaining its ordinary owner's handle."""
    owner = no_links(Path(owner))
    check(
        _native_path_matches(owner.stat(), expected_owner),
        "Native stream owner changed before reading",
    )
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(native_stream_path(owner, descriptor, profile), flags)
    try:
        actual = os.fstat(fd)
        check(
            native_stream_owner_matches(actual, expected_owner)
            and actual.st_size == descriptor["size"],
            "Native source stream identity or length changed",
        )
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream
        after = os.fstat(fd)
        check(
            _native_owner_signature(actual) == _native_owner_signature(after)
            and _native_path_matches(no_links(owner).stat(), expected_owner),
            "Native source stream changed during reading",
        )
    finally:
        primary = sys.exc_info()[1]
        try:
            os.close(fd)
        except BaseException as secondary:
            if primary is None:
                raise
            primary.native_stream_close_error = str(secondary)


def native_stream_owner_matches(actual, owner):
    return stat.S_ISREG(actual.st_mode) and (actual.st_dev, actual.st_ino) == (
        owner.st_dev,
        owner.st_ino,
    )


def native_export_record(row):
    """Opaque output names; original stream names appear only as JSON metadata."""
    value = row["native_metadata"]
    key = hashlib.sha256(row["name"].encode("utf-8")).hexdigest()
    record = {
        "format": "ArchivistNativeMetadataExport/1",
        "member": row["name"],
        "kind": row["kind"],
        "data_size": row["size"],
        "data_sha256": row.get("sha256"),
        "profile": value["profile"],
        "basis": value["basis"],
        "attributes": value["attributes"],
        "excluded": value["excluded"],
        "streams": [
            {
                **{name: stream[name] for name in ("kind", "name", "size", "sha256")},
                "file": "stream-%04d.bin" % index,
            }
            for index, stream in enumerate(value["streams"])
        ],
    }
    return NATIVE_EXPORT_ROOT + "/" + key, record


def native_export_objects(row):
    directory, record = native_export_record(row)
    encoded = canonical(record) + b"\n"
    return [
        {
            "path": directory + "/metadata.json",
            "bytes": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "role": "native-metadata-map",
        },
        *[
            {
                "path": directory + "/" + stream["file"],
                "bytes": stream["size"],
                "sha256": stream["sha256"],
                "role": "native-stream-export",
            }
            for stream in record["streams"]
        ],
    ]


def native_policy_check(policy, profiles, *, output=False, filesystem=None):
    check(policy in NATIVE_POLICIES, "Unknown native metadata recovery policy")
    if output and policy == "native":
        for profile in profiles:
            if profile in NATIVE_PROFILES:
                require_native_host(profile, writing=True)
            if profile == APPLE_PROFILE and filesystem is not None:
                check(
                    str(filesystem.get("driver", "")).lower()
                    in ("apfs", "hfs", "hfs+", "hfsplus", "hfsx"),
                    "Native Apple metadata needs an APFS/HFS-family target; use portable export on other mounts to avoid untracked AppleDouble emulation",
                )
            if profile == WINDOWS_PROFILE and filesystem is not None:
                check(
                    str(filesystem.get("name", "")).lower()
                    not in ("fat", "fat12", "fat16", "fat32", "exfat")
                    and str(filesystem.get("driver", "")).lower()
                    not in ("fat", "fat12", "fat16", "fat32", "vfat", "msdos", "msdosfs", "exfat"),
                    "This target does not support native Windows ADS; choose portable or discard recovery explicitly",
                )


def allocation_unit(parent):
    """Report the volume's fragment size where available, never a write probe."""
    try:
        unit = os.statvfs(parent).f_frsize
        if type(unit) is int and unit > 0:
            return unit, "Reported filesystem fragment size"
    except (AttributeError, OSError):
        pass
    return 4096, "4096-byte estimate, filesystem fragment size unavailable"


def allocated_bytes(size, unit):
    return ((size + unit - 1) // unit) * unit


def room_for_member(parent, size):
    # One additional unit for the new directory entry during publication.
    unit, _ = allocation_unit(parent)
    return shutil.disk_usage(parent).free >= allocated_bytes(size, unit) + unit


def _empty_native_requirements():
    return {
        "stream_bytes": 0,
        "portable_metadata_bytes": 0,
        "allocation_bytes": 0,
        "largest_file_bytes": 0,
        "members": 0,
        "streams": 0,
    }


def native_member_requirements(row, policy, block_size=4096):
    """Conservative expanded allocations for one bounded metadata declaration."""
    result = _empty_native_requirements()
    value = row.get("native_metadata")
    if value is None or policy == "discard":
        return result
    native_metadata_values(value, value["profile"])
    result["members"] = 1
    result["streams"] = len(value["streams"])
    result["stream_bytes"] = sum(item["size"] for item in value["streams"])
    sizes = [item["size"] for item in value["streams"]]
    if policy == "portable":
        objects = native_export_objects(row)
        sizes = [item["bytes"] for item in objects]
        result["portable_metadata_bytes"] = objects[0]["bytes"]
        result["allocation_bytes"] += 2 * block_size
    else:
        attributes = native_attribute_values(value["attributes"], value["profile"])
        result["allocation_bytes"] += sum(len(item) for item in attributes.values())
        # Selected xattrs and resumable directory intent/completion records.
        if attributes:
            result["allocation_bytes"] += block_size
        if row["kind"] == "directory" and (attributes or sizes):
            result["allocation_bytes"] += 2 * block_size
    result["allocation_bytes"] += sum(allocated_bytes(size, block_size) for size in sizes)
    result["largest_file_bytes"] = max(sizes, default=0)
    return result


class RestoreAllocation:
    """Accumulate native storage costs during an already required manifest walk."""

    def __init__(self, output, policy):
        self.unit, self.basis = allocation_unit(output.parent)
        self.policy = policy
        self.totals = _empty_native_requirements()

    def observe(self, row):
        values = native_member_requirements(row, self.policy, self.unit)
        for key, value in values.items():
            if key == "largest_file_bytes":
                self.totals[key] = max(self.totals[key], value)
            else:
                self.totals[key] += value
        check(
            self.totals["stream_bytes"] <= MAX_SELECTION_BYTES,
            "Native stream total exceeds the catalogue",
        )
        return values

    def requirements(self):
        return {
            **self.totals,
            "policy": self.policy,
            "basis": "Declared stream lengths, exact portable mapping bytes and allocation/metadata allowances; current space is rechecked during writes",
        }


def _native_identity(value):
    return {
        "device": str(value.st_dev),
        "inode": str(value.st_ino),
        "type": stat.S_IFMT(value.st_mode),
    }


def native_pending_output(path, row, policy, root, work):
    """Read-only recognition of an owned native-directory interruption state."""
    if policy == "portable":
        relative, _ = native_export_record(row)
        return not root.joinpath(*parts(relative)).exists()
    if policy != "native" or row["kind"] != "directory" or work is None:
        return False
    value = row["native_metadata"]
    with native_owner(path) as fd:
        observed = native_snapshot(path, fd, value["profile"])
        if not observed["streams"] and not observed["attributes"]:
            return True
        intent = {
            "format": "ArchivistNativeMetadataIntent/1",
            "member": row["name"],
            "owner": _native_identity(os.fstat(fd)),
            "metadata_sha256": hashlib.sha256(canonical(value)).hexdigest(),
        }
    key = hashlib.sha256(canonical(intent)).hexdigest()
    journal = no_links(Path(work) / ("native-" + key + ".json"), missing=True)
    completed = no_links(Path(work) / ("native-" + key + ".complete.json"), missing=True)
    if not journal.exists() or completed.exists():
        return False
    encoded = canonical(intent) + b"\n"
    actual = journal.stat()
    return (
        stat.S_ISREG(actual.st_mode)
        and actual.st_nlink == 1
        and actual.st_size == len(encoded)
        and journal.read_bytes() == encoded
    )


def _new_native_json(path, value):
    """Publish a bounded immutable owned intent/completion record without replace."""
    encoded = canonical(value) + b"\n"
    check(len(encoded) <= MAX_LINE * 2, "Native metadata journal exceeds its bound")
    if path.exists():
        path = no_links(path)
        actual = path.stat()
        check(
            stat.S_ISREG(actual.st_mode)
            and actual.st_nlink == 1
            and actual.st_size == len(encoded)
            and path.read_bytes() == encoded,
            "Native metadata journal differs; retained output requires review",
        )
        return
    temporary = path.with_name(path.name + ".partial-" + uuid.uuid4().hex)
    with temporary.open("xb") as stream:
        check(stream.write(encoded) == len(encoded), "Short native metadata journal write")
        stream.flush()
        os.fsync(stream.fileno())
    publish_new(temporary, path)
    sync_directory(path.parent)


def _check_native_file(path, descriptor, profile, expected_owner, progress, label):
    """Read a destination stream through a fresh handle after its writer closes."""
    h = hashlib.sha256()
    size = 0
    with native_source_stream(path, descriptor, profile, expected_owner) as stream:
        while block := stream.read(CHUNK):
            size += len(block)
            check(size <= descriptor["size"], "Restored native stream grew during readback")
            h.update(block)
            pulse(progress, "Read back native metadata", size, descriptor["size"], label)
    check(
        size == descriptor["size"] and h.hexdigest() == descriptor["sha256"],
        "Restored native stream checksum differs: " + label,
    )


def verify_native_output(path, row, policy, root, progress=None):
    """Verify restored metadata from a sealed manifest, with its archive offline."""
    profile = row.get("native_metadata", {}).get("profile")
    if profile not in NATIVE_PROFILES or policy == "discard":
        return
    native_policy_check(policy, (profile,), output=True)
    value = native_metadata_values(row["native_metadata"], profile)
    if policy == "portable":
        directory, record = native_export_record(row)
        folder = no_links(root.joinpath(*parts(directory)))
        check(folder.is_dir(), "Portable native metadata directory is missing")
        expected_names = {"metadata.json", *(item["file"] for item in record["streams"])}
        observed_names = set()
        for item in folder.iterdir():
            check(
                item.name in expected_names,
                "Portable native metadata contains missing or foreign files",
            )
            observed_names.add(item.name)
        check(
            observed_names == expected_names,
            "Portable native metadata contains missing or foreign files",
        )
        for item in native_export_objects(row):
            target = located(root, item["path"])
            actual = target.stat()
            check(
                actual.st_nlink == 1 and actual.st_size == item["bytes"],
                "Portable native metadata file type, link count or length differs",
            )
            check(
                file_hash(target, progress, "Read back portable native metadata") == item["sha256"],
                "Portable native metadata checksum differs: " + row["name"],
            )
            check(
                _native_owner_signature(no_links(target).stat()) == _native_owner_signature(actual),
                "Portable native metadata identity changed during readback",
            )
        return
    with native_owner(path) as fd:
        observed = native_snapshot(path, fd, profile)
        expected_streams = [
            {key: item[key] for key in ("kind", "name", "size")} for item in value["streams"]
        ]
        check(
            observed["attributes"] == value["attributes"]
            and observed["streams"] == expected_streams,
            "Restored native metadata declaration differs: " + row["name"],
        )
        for descriptor in value["streams"]:
            _check_native_file(path, descriptor, profile, os.fstat(fd), progress, row["name"])


def _portable_native_member(path, row, root, reader, progress, work):
    profile = row["native_metadata"]["profile"]
    relative, record = native_export_record(row)
    final = root.joinpath(*parts(relative))
    if final.exists():
        verify_native_output(path, row, "portable", root, progress)
        reader.member(row, profile)
        return
    export_root = root / NATIVE_EXPORT_ROOT
    export_root.mkdir(mode=0o700, exist_ok=True)
    no_links(export_root)
    check(export_root.is_dir(), "Native export root is not an owned directory")
    work = no_links(Path(work)) if work is not None else export_root
    temporary = work / ("native-" + uuid.uuid4().hex + ".partial")
    temporary.mkdir(mode=0o700)
    position = 0

    def consume(descriptor, blocks):
        nonlocal position
        stream_record = record["streams"][position]
        target = temporary / stream_record["file"]
        check(
            room_for_member(temporary, descriptor["size"]),
            "Insufficient space for the next portable native stream",
        )
        with target.open("xb") as sink:
            for block in blocks:
                check(sink.write(block) == len(block), "Short portable native stream write")
            sink.flush()
            os.fsync(sink.fileno())
        check(
            file_hash(target, progress, "Read back portable native metadata")
            == descriptor["sha256"],
            "Portable native stream readback differs",
        )
        position += 1

    reader.member(row, profile, consume)
    _new_native_json(temporary / "metadata.json", record)
    sync_directory(temporary)
    publish_new(temporary, final)
    sync_directory(export_root)
    sync_directory(root)
    verify_native_output(path, row, "portable", root, progress)


def _native_member(path, row, root, reader, progress, work, existing_file=False):
    profile = row["native_metadata"]["profile"]
    value = native_metadata_values(row["native_metadata"], profile)
    require_native_host(profile, writing=True)
    if existing_file:
        verify_native_output(path, row, "native", root, progress)
        reader.member(row, profile)
        return
    with native_owner(path) as fd:
        owner = os.fstat(fd)
        identity = _native_identity(owner)
        check(
            row["kind"] != "file" or owner.st_nlink == 1,
            "Native output owner has an unexpected hard link",
        )
        expected_streams = [
            {key: item[key] for key in ("kind", "name", "size")} for item in value["streams"]
        ]
        observed = native_snapshot(path, fd, profile)
        intent = {
            "format": "ArchivistNativeMetadataIntent/1",
            "member": row["name"],
            "owner": identity,
            "metadata_sha256": hashlib.sha256(canonical(value)).hexdigest(),
        }
        journal = completed = None
        if work is not None and row["kind"] == "directory":
            key = hashlib.sha256(canonical(intent)).hexdigest()
            journal = no_links(Path(work) / ("native-" + key + ".json"), missing=True)
            completed = no_links(Path(work) / ("native-" + key + ".complete.json"), missing=True)
        if completed is not None and completed.exists():
            _new_native_json(journal, intent)
            _new_native_json(
                completed,
                {
                    "format": "ArchivistNativeMetadataCompletion/1",
                    "intent_sha256": hashlib.sha256(canonical(intent)).hexdigest(),
                },
            )
            verify_native_output(path, row, "native", root, progress)
            reader.member(row, profile)
            return
        continuing = journal is not None and journal.exists()
        if continuing:
            _new_native_json(journal, intent)
        else:
            # A directory with exactly verified metadata may have completed just
            # before a process died without recording its package state.
            if (
                observed["attributes"] == value["attributes"]
                and observed["streams"] == expected_streams
            ):
                try:
                    verify_native_output(path, row, "native", root, progress)
                except RecoveryError:
                    # A byte mismatch is never treated as a fresh empty owner.
                    raise
                reader.member(row, profile)
                return
            check(
                not observed["streams"] and not observed["attributes"],
                "Unexpected native metadata in a fresh owned output object",
            )
            if journal is not None:
                _new_native_json(journal, intent)
        expected_by_name = {item["name"]: item for item in value["streams"]}
        check(
            all(
                item["name"] in expected_by_name
                and item["size"] <= expected_by_name[item["name"]]["size"]
                for item in observed["streams"]
            ),
            "Changed or foreign native stream in interrupted output",
        )
        check(
            all(
                name in value["attributes"] and encoded == value["attributes"][name]
                for name, encoded in observed["attributes"].items()
            ),
            "Changed native attribute in interrupted output",
        )
        current_sizes = {item["name"]: item["size"] for item in observed["streams"]}

        def consume(descriptor, blocks):
            check(
                _native_identity(no_links(path).stat()) == identity,
                "Native output owner changed before writing",
            )
            present = descriptor["name"] in current_sizes
            check(not present or continuing, "Native stream appeared before exclusive creation")
            size = current_sizes.get(descriptor["name"], 0)
            check(
                room_for_member(path.parent, descriptor["size"] - size),
                "Insufficient space for the next native stream",
            )
            flags = (
                os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            )
            if profile == WINDOWS_PROFILE and not present:
                flags |= os.O_EXCL
            stream_fd = os.open(native_stream_path(path, descriptor, profile), flags, 0o600)
            try:
                opened = os.fstat(stream_fd)
                check(
                    native_stream_owner_matches(opened, owner) and opened.st_size == size,
                    "Native output stream identity or prefix length changed",
                )
                done = 0
                with os.fdopen(stream_fd, "r+b", closefd=False) as sink:
                    for block in blocks:
                        prefix = min(len(block), max(0, size - done))
                        if prefix:
                            check(
                                sink.read(prefix) == block[:prefix],
                                "Interrupted native stream prefix differs; existing bytes retained",
                            )
                        if prefix < len(block):
                            check(
                                sink.write(block[prefix:]) == len(block) - prefix,
                                "Short restored native stream write",
                            )
                        done += len(block)
                    sink.flush()
                    os.fsync(stream_fd)
                check(
                    os.fstat(stream_fd).st_size == descriptor["size"],
                    "Restored native stream length differs",
                )
            finally:
                primary = sys.exc_info()[1]
                try:
                    os.close(stream_fd)
                except BaseException as secondary:
                    if primary is None:
                        raise
                    primary.native_stream_close_error = str(secondary)
            check(
                _native_identity(no_links(path).stat()) == identity,
                "Native output owner changed after writing",
            )
            _check_native_file(path, descriptor, profile, os.fstat(fd), progress, row["name"])

        reader.member(row, profile, consume)
        if profile == APPLE_PROFILE:
            for name, attribute in native_attribute_values(value["attributes"], profile).items():
                _set_apple_attribute(fd, name, attribute)
        verify_native_output(path, row, "native", root, progress)
        if os.name != "nt" and row["kind"] == "directory":
            os.fsync(fd)
        if completed is not None:
            _new_native_json(
                completed,
                {
                    "format": "ArchivistNativeMetadataCompletion/1",
                    "intent_sha256": hashlib.sha256(canonical(intent)).hexdigest(),
                },
            )


def restore_native_member(
    path, row, root, reader, policy, progress=None, work=None, existing_file=False
):
    profile = row.get("native_metadata", {}).get("profile")
    if profile not in NATIVE_PROFILES:
        return
    native_policy_check(policy, (profile,), output=path is not None)
    if path is None or policy == "discard":
        reader.member(row, profile)
    elif policy == "portable":
        _portable_native_member(path, row, root, reader, progress, work)
    else:
        _native_member(path, row, root, reader, progress, work, existing_file)


def check_member_profile(row, profile):
    if profile in NATIVE_PROFILES:
        native_metadata_values(row.get("native_metadata"), profile)
    else:
        check("native_metadata" not in row, "Undeclared native metadata")
    if profile == XATTR_PROFILE:
        check(
            "xattrs" in row and row.get("xattr_basis") == "build-observed",
            "Missing extended metadata observation",
        )
        xattr_values(row["xattrs"])
        excluded = row.get("xattr_excluded")
        check(
            isinstance(excluded, list)
            and len(excluded) <= 256
            and all(
                isinstance(name, str)
                and len(name.encode("utf-8")) <= 255
                and not name.startswith("user.")
                for name in excluded
            ),
            "Invalid excluded-xattr ledger",
        )
    else:
        check(
            not any(key in row for key in ("xattrs", "xattr_basis", "xattr_excluded")),
            "Undeclared extended metadata",
        )


def apply_xattrs(path, values):
    check(
        os.name == "posix"
        and all(hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr", "removexattr")),
        "This host cannot restore user xattrs; use --discard-xattrs for explicit metadata loss",
    )
    expected = xattr_values(values)
    try:
        for name in os.listxattr(path, follow_symlinks=False):
            if name.startswith("user.") and name not in expected:
                os.removexattr(path, name, follow_symlinks=False)
        for name, value in expected.items():
            os.setxattr(path, name, value, follow_symlinks=False)
            check(
                os.getxattr(path, name, follow_symlinks=False) == value,
                "Restored xattr readback differs",
            )
    except OSError as exc:
        raise RecoveryError("Cannot restore user xattrs on this filesystem: " + str(exc)) from exc


class MetadataApplication:
    """Bounded observation of metadata actually applied to restored objects."""

    def __init__(self, permissions=False):
        self.permissions = bool(permissions)
        self.timestamps_checked = self.timestamp_mismatches = 0
        self.modes_checked = self.mode_mismatches = 0
        self.examples = []
        self.examples_omitted = 0

    def record(self, name, kind, field, expected, observed):
        if len(self.examples) < 20:
            self.examples.append(
                {
                    "path": name,
                    "kind": kind,
                    "field": field,
                    # JSON/JavaScript numbers cannot exactly hold epoch ns.
                    "expected": str(expected) if field == "mtime_ns" else expected,
                    "observed": str(observed) if field == "mtime_ns" else observed,
                }
            )
        else:
            self.examples_omitted += 1

    def observe(self, actual, name, kind, mtime, mode):
        self.timestamps_checked += 1
        if actual.st_mtime_ns != mtime:
            self.timestamp_mismatches += 1
            self.record(name, kind, "mtime_ns", mtime, actual.st_mtime_ns)
        if self.permissions:
            self.modes_checked += 1
            requested, observed = mode & 0o777, actual.st_mode & 0o777
            if requested != observed:
                self.mode_mismatches += 1
                self.record(name, kind, "mode", requested, observed)

    def result(self):
        return {
            "state": "DEGRADED"
            if self.timestamp_mismatches or self.mode_mismatches
            else "VERIFIED",
            "timestamps_checked": self.timestamps_checked,
            "timestamp_mismatches": self.timestamp_mismatches,
            "permissions_requested": self.permissions,
            "modes_checked": self.modes_checked,
            "mode_mismatches": self.mode_mismatches,
            "examples": list(self.examples),
            "examples_omitted": self.examples_omitted,
            "boundary": "Observed restored modification times and explicitly requested ordinary mode bits; file contents and exact user-xattr preservation are checked separately",
        }


def parts(path):
    check(
        isinstance(path, str) and path and len(path.encode("utf-8")) <= MAX_MEMBER_PATH_BYTES,
        "Invalid member path",
    )
    check(
        not path.startswith(("/", "\\"))
        and "\\" not in path
        and "\0" not in path
        and not re.match("^[A-Za-z]:", path),
        "Unsafe member path: " + repr(path),
    )
    out = path.split("/")
    check(all(p not in ("", ".", "..") for p in out), "Traversing member path: " + repr(path))
    return out


class MemberSelection:
    """Exact archive names or subtrees. Parents carry metadata, never prove a match."""

    def __init__(self, paths):
        check(isinstance(paths, (list, tuple)) and paths, "Select at least one member path")
        for path in paths:
            parts(path)
        self._requested = set(paths)
        self.paths = sorted(self._requested)
        self._unseen = self._requested.copy()

    def includes(self, row, *, observe=False):
        name = row["name"]
        matched = False
        # A directory can be implicit. A descendant then proves its existence.
        for match in itertools.chain(re.finditer("/", name), (None,)):
            prefix = name[: match.start()] if match else name
            if prefix in self._requested:
                if not observe:
                    return True
                self._unseen.discard(prefix)
                matched = True
        if matched or row["kind"] != "directory":
            return matched
        prefix = name + "/"
        index = bisect.bisect_left(self.paths, prefix)
        return index < len(self.paths) and self.paths[index].startswith(prefix)

    def require_matches(self):
        if self._unseen:
            raise RecoveryError(
                "Member path absent from selected packages: " + repr(min(self._unseen))
            )

    def evidence(self):
        return {"member_paths": self.paths, "scope": "PARTIAL_PLAN"}


def is_link(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def normalize_system_path(path):
    """Expand only verified macOS root aliases, never arbitrary user symlinks.

    macOS commonly exposes /var, /tmp and /etc through root-owned links into
    /private. Accept their exact standard targets only when /private and the
    target are root-owned real directories. The usual descendant link/reparse
    checks still run afterwards. This is not general-purpose resolve().
    """
    path = Path(os.path.abspath(str(path)))
    if (
        sys.platform != "darwin"
        or len(path.parts) < 2
        or path.parts[1] not in ("var", "tmp", "etc")
    ):
        return path
    name = path.parts[1]
    alias = Path("/") / name
    target = Path("/private") / name
    try:
        link = alias.lstat()
        if not stat.S_ISLNK(link.st_mode) or link.st_uid != 0:
            return path
        if os.readlink(alias) not in ("private/" + name, "/private/" + name):
            return path
        parent = target.parent.lstat()
        final = target.lstat()
        if not all(stat.S_ISDIR(item.st_mode) and item.st_uid == 0 for item in (parent, final)):
            return path
        if parent.st_mode & 0o022:
            return path
        if final.st_mode & 0o022 and (name != "tmp" or not final.st_mode & stat.S_ISVTX):
            return path
        again = alias.lstat()
        if (link.st_dev, link.st_ino, link.st_mode, link.st_uid) != (
            again.st_dev,
            again.st_ino,
            again.st_mode,
            again.st_uid,
        ):
            return path
    except OSError:
        return path
    return target.joinpath(*path.parts[2:])


def root_to_leaf(path):
    """Check one prefix at a time. Retaining all prefixes costs quadratic memory."""
    return itertools.chain(reversed(path.parents), (path,))


def no_links(path, missing=False):
    path = normalize_system_path(path)
    for p in root_to_leaf(path):
        try:
            s = p.lstat()
        except FileNotFoundError:
            check(missing, "Missing path: " + str(p))
            continue
        check(not is_link(s), "Link/reparse path refused: " + str(p))
    return path


def native_path_identity(path, cache=None):
    """Read an existing object's native identity without assuming name case rules."""
    path = Path(path)
    if cache is not None and path in cache:
        return cache[path]
    try:
        value = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        identity = None
    else:
        identity = (value.st_dev, value.st_ino, stat.S_IFMT(value.st_mode))
    if cache is not None:
        cache[path] = identity
    return identity


def native_path_ancestors(path, cache=None):
    """Yield current existing ancestors, retaining mount and case aliases by ID."""
    path = Path(path)
    for current in itertools.chain((path,), path.parents):
        identity = native_path_identity(current, cache)
        if identity is not None:
            yield current, identity


def path_is_within(path, root):
    """Read-only source containment; never use this to enlarge a write grant."""
    path, root = Path(path).resolve(), Path(root).resolve()
    if path == root or root in path.parents:
        return True
    cache = {}
    identity = native_path_identity(root, cache)
    return identity is not None and any(
        observed == identity for _path, observed in native_path_ancestors(path, cache)
    )


def paths_disjoint(first, second):
    """Reject lexical overlap and aliases to the same native ancestor object."""
    first, second = Path(first).resolve(), Path(second).resolve()
    if first == second or first in second.parents or second in first.parents:
        return False
    cache = {}
    for root, candidate in ((first, second), (second, first)):
        identity = native_path_identity(root, cache)
        if identity is not None and any(
            observed == identity for _path, observed in native_path_ancestors(candidate, cache)
        ):
            return False
    return True


def _mount_escape(value):
    """Decode only the four escapes emitted in Linux mountinfo path fields."""
    return re.sub(
        r"\\(040|011|012|134)",
        lambda match: {"040": " ", "011": "\t", "012": "\n", "134": "\\"}[match[1]],
        value,
    )


def _linux_mount_identity(path):
    """Bind mount selection to an opened directory, including Btrfs subvolumes.

    Btrfs may expose an anonymous per-subvolume st_dev that differs from the
    mountinfo superblock device. Linux fdinfo's mnt_id names the actual mount
    containing the opened directory without guessing a statx structure ABI.
    """
    flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    try:
        opened = os.fstat(descriptor)
        with open("/proc/self/fdinfo/" + str(descriptor), "r", encoding="ascii") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            raise ValueError("Directory descriptor information exceeds its inspection bound")
        matches = re.findall(r"^mnt_id:\s*([0-9]+)\s*$", raw, flags=re.MULTILINE)
        if len(matches) != 1:
            raise ValueError("Directory descriptor does not expose exactly one mount identity")
        current = os.stat(path, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise ValueError("Directory identity changed during mount inspection")
        return matches[0], "%s:%s" % (os.major(opened.st_dev), os.minor(opened.st_dev))
    finally:
        os.close(descriptor)


def linux_mount_rows(mountinfo="/proc/self/mountinfo", progress=None):
    """Stream complete kernel records, bounding one row independently of mount count."""
    seen = False
    with open(mountinfo, "rb") as stream:
        while True:
            if progress is not None:
                progress.check()
            raw = stream.readline(65537)
            if not raw:
                if not seen:
                    raise ValueError("No mount information was reported")
                return
            if len(raw) > 65536:
                raise ValueError("Mount record exceeds the bounded inspection limit")
            if not raw.endswith(b"\n"):
                raise ValueError("Incomplete mount information")
            # Only ASCII spaces delimit fields. Unicode whitespace and a literal
            # carriage return can belong to a Linux filename.
            line = raw[:-1].decode("utf-8", "surrogateescape")
            left, separator, right = line.partition(" - ")
            fields, tail = left.split(" ", 6), right.split(" ", 2)
            if (
                not separator
                or len(fields) < 6
                or len(tail) < 3
                or not all(fields[:6])
                or not all(tail)
                or not re.fullmatch(r"[0-9]+ [0-9]+ [0-9]+:[0-9]+", " ".join(fields[:3]))
            ):
                raise ValueError("Malformed mount information")
            mounted = _mount_escape(fields[4])
            if not mounted.startswith("/"):
                raise ValueError("Mount path is not absolute")
            seen = True
            yield mounted, fields, tail


def _linux_filesystem(path, device=None, mountinfo="/proc/self/mountinfo", mount_id=None):
    """Read this process's mount namespace; do not inspect any block device."""
    best = None
    for mounted, fields, tail in linux_mount_rows(mountinfo):
        if path != mounted and not path.startswith(mounted.rstrip("/") + "/"):
            continue
        if mount_id is not None and fields[0] != mount_id:
            continue
        if best is None or len(mounted) >= len(best["mount_path"]):
            options = set(fields[5].split(",")) | set(tail[2].split(","))
            best = {
                "driver": tail[0],
                "basis": "/proc/self/mountinfo",
                "mount_path": mounted,
                "mount_id": fields[0],
                "mount_root": _mount_escape(fields[3]),
                "source": _mount_escape(tail[1]),
                "volume_id": fields[2],
                "read_only": "ro" in options,
            }
    if best is None:
        raise ValueError("No containing mount was reported")
    if (
        device is not None
        and best["volume_id"] != device
        and not (best["driver"] == "btrfs" and mount_id == best["mount_id"])
    ):
        raise ValueError("Mount and path device identities disagree; inspect again")
    best["path_device"] = device
    best["mount_match"] = "descriptor-mount-id" if mount_id is not None else "path-and-device"
    return best


def _windows_filesystem(path):
    """Query only the volume containing this explicit directory."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_path = kernel.GetVolumePathNameW
    get_path.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    get_path.restype = wintypes.BOOL
    root = ctypes.create_unicode_buffer(32768)
    if not get_path(str(path), root, len(root)):
        raise ctypes.WinError(ctypes.get_last_error())
    get_info = kernel.GetVolumeInformationW
    get_info.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    get_info.restype = wintypes.BOOL
    label, driver = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(256)
    serial, length, flags = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    if not get_info(
        root.value,
        label,
        len(label),
        ctypes.byref(serial),
        ctypes.byref(length),
        ctypes.byref(flags),
        driver,
        len(driver),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes, drive_type.restype = [wintypes.LPCWSTR], wintypes.UINT
    return {
        "driver": driver.value,
        "basis": "GetVolumePathNameW/GetVolumeInformationW",
        "mount_path": root.value,
        "source": None,
        "volume_id": "%08x" % serial.value,
        "read_only": bool(flags.value & 0x00080000),  # FILE_READ_ONLY_VOLUME
        "name_max": {"value": length.value, "unit": "UTF-16 code units"},
        "network": drive_type(root.value) == 4,  # DRIVE_REMOTE, not a hardware type.
    }


def _darwin_statfs_type():
    """Public XNU __DARWIN_STRUCT_STATFS64 ABI, not a guessed Linux statfs."""
    import ctypes

    class Statfs64(ctypes.Structure):
        _fields_ = [
            ("block_size", ctypes.c_uint32),
            ("io_size", ctypes.c_int32),
            ("blocks", ctypes.c_uint64),
            ("free_blocks", ctypes.c_uint64),
            ("available_blocks", ctypes.c_uint64),
            ("files", ctypes.c_uint64),
            ("free_files", ctypes.c_uint64),
            ("fsid", ctypes.c_int32 * 2),
            ("owner", ctypes.c_uint32),
            ("type", ctypes.c_uint32),
            ("flags", ctypes.c_uint32),
            ("subtype", ctypes.c_uint32),
            ("driver", ctypes.c_char * 16),
            ("mount_path", ctypes.c_char * 1024),
            ("source", ctypes.c_char * 1024),
            ("extended_flags", ctypes.c_uint32),
            ("reserved", ctypes.c_uint32 * 7),
        ]

    return Statfs64


def _darwin_attribute_types():
    """Public XNU attrlist and volume-capability result; checked by native CI."""
    import ctypes

    class Attributes(ctypes.Structure):
        _fields_ = [
            ("bitmap_count", ctypes.c_uint16),
            ("reserved", ctypes.c_uint16),
            ("common", ctypes.c_uint32),
            ("volume", ctypes.c_uint32),
            ("directory", ctypes.c_uint32),
            ("file", ctypes.c_uint32),
            ("fork", ctypes.c_uint32),
        ]

    class Capabilities(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("capabilities", ctypes.c_uint32 * 4),
            ("valid", ctypes.c_uint32 * 4),
        ]

    return Attributes, Capabilities


def _darwin_case_sensitive(path):
    import ctypes

    attributes, capabilities = _darwin_attribute_types()
    if ctypes.sizeof(attributes) != 24 or ctypes.sizeof(capabilities) != 36:
        raise ValueError("Unexpected Darwin volume-capability ABI size")
    request, result = attributes(), capabilities()
    request.bitmap_count = 5
    request.volume = 0x80020000  # ATTR_VOL_INFO | ATTR_VOL_CAPABILITIES
    libc = ctypes.CDLL(None, use_errno=True)
    query = libc.getattrlist
    query.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(attributes),
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_ulong,
    ]
    query.restype = ctypes.c_int
    if query(
        os.fsencode(path), ctypes.byref(request), ctypes.byref(result), ctypes.sizeof(result), 0
    ):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    if result.length != ctypes.sizeof(result):
        raise ValueError("Darwin volume-capability response has an unexpected size")
    flag = 0x100  # VOL_CAP_FMT_CASE_SENSITIVE, VOL_CAPABILITIES_FORMAT index 0.
    return bool(result.capabilities[0] & flag) if result.valid[0] & flag else None


def _darwin_filesystem(path):
    import ctypes

    machine = os.uname().machine
    if ctypes.sizeof(ctypes.c_void_p) != 8 or machine not in ("x86_64", "arm64"):
        raise ValueError("Filesystem inspection has no qualified Darwin ABI on this architecture")
    structure = _darwin_statfs_type()
    if ctypes.sizeof(structure) != 2168:
        raise ValueError("Unexpected Darwin statfs64 ABI size")
    libc = ctypes.CDLL(None, use_errno=True)
    query = getattr(libc, "statfs$INODE64", None)
    if query is None and machine == "arm64":
        query = getattr(libc, "statfs", None)
    if query is None:
        raise ValueError("The public Darwin statfs64 entry point is unavailable")
    query.argtypes, query.restype = [ctypes.c_char_p, ctypes.POINTER(structure)], ctypes.c_int
    value = structure()
    if query(os.fsencode(path), ctypes.byref(value)) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    result = {
        "driver": os.fsdecode(value.driver),
        "basis": "Darwin statfs64",
        "mount_path": os.fsdecode(value.mount_path),
        "source": os.fsdecode(value.source),
        "volume_id": "%08x:%08x" % tuple(item & 0xFFFFFFFF for item in value.fsid),
        "read_only": bool(value.flags & 1),  # MNT_RDONLY
    }
    try:
        result["case_sensitive"] = _darwin_case_sensitive(result["mount_path"])
        result["case_basis"] = "Darwin getattrlist volume capabilities"
    except (OSError, ValueError, AttributeError) as exc:
        result["issues"] = ["volume capabilities: " + str(exc)]
    return result


def filesystem_facts(path):
    """Read-only mount facts shared by the application and standalone recovery.

    No filesystem name proves write, locking, metadata or durability semantics.
    Unknown driver metadata stays unknown; it never means unlimited capacity.
    The caller supplies an existing directory, after normal path validation.
    """
    path = no_links(Path(path))
    check(path.is_dir(), "Filesystem inspection requires an existing directory")
    result = {
        "name": "unknown",
        "driver": None,
        "basis": "unavailable",
        "mount_path": None,
        "mount_id": None,
        "source": None,
        "volume_id": None,
        "read_only": None,
        "max_file_bytes": None,
        "name_max": None,
        "path_max": None,
        "case_sensitive": None,
        "issues": [],
    }
    try:
        if sys.platform.startswith("linux"):
            mount_id, device = _linux_mount_identity(path)
            result.update(_linux_filesystem(str(path), device, mount_id=mount_id))
        elif sys.platform == "win32":
            result.update(_windows_filesystem(path))
        elif sys.platform == "darwin":
            result.update(_darwin_filesystem(path))
        else:
            raise ValueError("No native filesystem inspection adapter for this platform")
        driver = str(result["driver"] or "").lower()
        names = {"vfat": "fat", "msdos": "fat", "msdosfs": "fat", "ntfs3": "ntfs"}
        result["name"] = names.get(driver, driver or "unknown")
        if driver in ("fat", "fat12", "fat16", "fat32", "vfat", "msdos", "msdosfs"):
            result["max_file_bytes"] = 2**32 - 1
            result["case_sensitive"] = False
        elif driver == "exfat":
            result["case_sensitive"] = False
        # Generic fuseblk does not identify the filesystem or NTFS driver.
        if driver == "fuseblk":
            result["name"] = "unknown"
            result["issues"].append("FUSE block mount does not identify its filesystem format")
    except (OSError, ValueError, AttributeError) as exc:
        result["issues"].append(str(exc))
    if hasattr(os, "statvfs"):
        try:
            volume = os.statvfs(path)
            if hasattr(os, "ST_RDONLY"):
                readonly = bool(volume.f_flag & os.ST_RDONLY)
                result["read_only"] = result["read_only"] is True or readonly
            if volume.f_namemax > 0:
                # Linux ntfs3/hfsplus report native Unicode name units through
                # statvfs, while their host paths can require more UTF-8 bytes.
                # Legacy NLS and generic FUSE drivers also do not establish a
                # byte unit. Keep the observation without inventing an encoding
                # or normalization rule from the numeric limit alone.
                driver = str(result["driver"] or "").lower()
                native_name_units = (
                    sys.platform == "darwin"
                    or driver in ("ntfs", "ntfs3", "hfs", "hfsplus")
                    or driver.startswith("fuse")
                )
                result["name_max"] = {
                    "value": volume.f_namemax,
                    "unit": "native limit; encoding unit unverified"
                    if native_name_units
                    else "bytes",
                }
        except OSError as exc:
            result["issues"].append("statvfs: " + str(exc))
    if hasattr(os, "pathconf"):
        try:
            maximum_path = os.pathconf(path, "PC_PATH_MAX")
            if type(maximum_path) is int and maximum_path > 0:
                result["path_max"] = {"value": maximum_path, "unit": "bytes"}
        except (OSError, ValueError) as exc:
            result["issues"].append("pathconf: " + str(exc))
    return result


def publish_new(source, destination):
    """Atomic no-replace publication, or fail closed with the partial retained.

    A prior exists() check is insufficient: POSIX rename can replace a competing
    file or an empty directory. Use the OS's exclusive rename primitive instead.
    This does not protect against an attacker changing ancestor directories.
    """
    guard = _native_write_check.get()
    if guard is not None:
        guard(source)
        guard(destination)
    source, destination = Path(source), Path(destination)
    if os.name == "nt":
        os.rename(source, destination)  # Windows rename fails if destination exists.
        return
    import ctypes
    import errno

    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(destination)
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE.
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(src, dst, 4)  # RENAME_EXCL.
    else:
        raise RecoveryError("Atomic no-replace rename is unavailable; partial output retained")
    if result != 0:
        code = ctypes.get_errno()
        if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
            raise RecoveryError(
                "Filesystem does not support atomic no-replace publication; partial output retained"
            )
        raise OSError(code, os.strerror(code), str(destination))


def directory_identity(path):
    current = no_links(Path(path)).stat()
    return {"device": str(current.st_dev), "inode": str(current.st_ino), "platform": sys.platform}


def sync_directory(path):
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _probe_native_storage(root, profiles, progress, remember, guard):
    """Exercise native files/directories only inside the generic owned probe."""
    completed = []
    for position, profile in enumerate(sorted(set(profiles))):
        if profile not in NATIVE_PROFILES:
            continue
        require_native_host(profile, writing=True)
        data = b"Archivist native capability sample\0"
        blob = remember(root / ("native-sample-%d" % position))
        targets = []
        offset = 0
        for kind in ("file", "directory"):
            target = remember(root / ("native-%d-%s" % (position, kind)))
            if kind == "file":
                with target.open("xb") as sink:
                    sink.flush()
                    os.fsync(sink.fileno())
            else:
                target.mkdir(mode=0o700)
            streams = []
            if profile == WINDOWS_PROFILE or kind == "file":
                streams = [
                    {
                        "kind": "resource-fork" if profile == APPLE_PROFILE else "alternate-data",
                        "name": "com.apple.ResourceFork"
                        if profile == APPLE_PROFILE
                        else "archivist-probe",
                        "offset": offset,
                        "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                ]
                offset += len(data)
            row = {
                "name": target.name,
                "kind": kind,
                "size": 0,
                "native_metadata": {
                    "profile": profile,
                    "basis": "build-observed",
                    "attributes": {
                        "user.archivist-capability": base64.b64encode(data).decode("ascii")
                    }
                    if profile == APPLE_PROFILE
                    else {},
                    "excluded": [],
                    "streams": streams,
                },
            }
            targets.append((target, row))
        payload = data * (offset // len(data))
        with blob.open("xb") as sink:
            check(sink.write(payload) == len(payload), "Short native capability fixture write")
            sink.flush()
            os.fsync(sink.fileno())
        receipt = {
            "native_streams": {
                "path": blob.name,
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        }
        reader = NativeStreamReader(root, receipt, progress)
        try:
            for target, row in targets:
                guard()
                _native_member(target, row, root, reader, progress, None)
                renamed = remember(target.with_name(target.name + "-published"))
                publish_new(target, renamed)
                sync_directory(root)
                verify_native_output(renamed, row, "native", root, progress)
            reader.finish()
        finally:
            reader.close()
        completed.append(profile + ":file-directory-native-create-flush-readback-publication")
    return completed


def probe_storage(
    path, role="restore", progress=None, *, native_profiles=(), native_policy="native"
):
    """Exercise only a new owned directory before expensive output writes.

    Shared by the application and this standalone reader. This checks current
    filesystem APIs, not power-loss durability or physical drive/media health.
    """
    check(role in ("staging", "destination", "restore"), "Unknown storage-check role")
    root = no_links(Path(path))
    check(root.is_dir(), "Storage check needs an existing directory")
    facts = filesystem_facts(root)
    check(facts["read_only"] is not True, "Storage volume is read-only")
    check(
        "ltfs" not in str(facts["driver"]).lower(),
        "Mounted LTFS needs its exclusive-copy protocol, not a disk storage check",
    )
    native_profiles = tuple(sorted(set(native_profiles)))
    native_policy_check(native_policy, native_profiles, output=True, filesystem=facts)
    identity = directory_identity(root)
    owned = None
    owned_identity = None
    completed = []
    known = set()

    def guard():
        pulse(progress, "Check storage capabilities", 0, None, str(root))
        check(
            directory_identity(root) == identity,
            "Storage directory identity changed during its capability check",
        )
        if owned is not None:
            check(
                directory_identity(owned) == owned_identity,
                "Owned storage-check directory changed; it was not adopted or removed",
            )

    def remember(item):
        known.add(item.relative_to(owned).as_posix())
        return item

    def cleanup():
        nonlocal owned
        if owned is None:
            return
        # Cancellation does not skip cleanup; changed identities still refuse it.
        check(directory_identity(root) == identity, "Storage changed before cleanup")
        check(
            directory_identity(owned) == owned_identity,
            "Owned storage check changed before cleanup",
        )
        present = []
        for current, directories, files in os.walk(owned, followlinks=False):
            for name in directories + files:
                item = no_links(Path(current) / name)
                check(
                    item.relative_to(owned).as_posix() in known,
                    "Unexpected entry in owned storage check; directory retained: " + str(item),
                )
                present.append(item)
        for item in sorted(present, key=lambda entry: len(entry.parts), reverse=True):
            if item.is_dir():
                item.rmdir()
            else:
                item.unlink()
        owned.rmdir()
        owned = None
        sync_directory(root)

    try:
        guard()
        owned = Path(tempfile.mkdtemp(prefix=".archivist-storage-check-", dir=str(root)))
        owned_identity = directory_identity(owned)
        guard()
        data = (b"Archivist bounded storage check\n" * 2048)[:65536]
        payload = remember(owned / "object")
        with payload.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        guard()
        check(payload.read_bytes() == data, "Storage check readback differed")
        completed.extend(("exclusive-create", "file-flush", "file-readback"))
        try:
            with payload.open("xb"):
                pass
        except FileExistsError:
            completed.append("exclusive-create-refuses-existing")
        else:
            raise RecoveryError("Filesystem replaced an exclusively created test file")
        guard()
        candidate = remember(owned / "candidate")
        existing = remember(owned / "existing")
        candidate.mkdir()
        existing.mkdir()
        # An empty existing directory catches ordinary overwriting rename.
        try:
            publish_new(candidate, existing)
        except FileExistsError:
            completed.append("no-replace-refuses-existing-directory")
        else:
            raise RecoveryError("Filesystem replaced an existing test directory")
        guard()
        check(candidate.is_dir() and existing.is_dir(), "No-replace changed the test objects")
        published = remember(owned / "published")
        publish_new(candidate, published)
        check(
            not candidate.exists() and published.is_dir(),
            "Storage publication did not produce its expected directory",
        )
        completed.append("no-replace-publishes-new-directory")
        for directory in (existing, published, owned, root):
            guard()
            sync_directory(directory)
        completed.append("directory-flush" if os.name != "nt" else "windows-publication-api")
        if native_policy == "native":
            completed.extend(
                _probe_native_storage(owned, native_profiles, progress, remember, guard)
            )
        guard()
        cleanup()
        return {
            "state": "PASSED",
            "role": role,
            "path": str(root),
            "identity": identity,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "checks": completed,
            "sample_bytes": len(data),
            "sample_sha256": hashlib.sha256(data).hexdigest(),
            "cleanup_complete": True,
            "boundary": "Current filesystem API/readback exercise; no power-loss, drive-health or physical-media qualification",
        }
    except BaseException as primary:
        try:
            cleanup()
        except BaseException as secondary:
            primary.storage_probe_cleanup_error = str(secondary)
            primary.storage_probe_retained_path = str(owned) if owned is not None else None
        raise


def located(root, path):
    target = root.joinpath(*parts(path))
    no_links(target)
    check(target.is_file(), "Archive object is not a regular file: " + str(target))
    return target


def pulse(progress, phase, done, total, path=""):
    if progress:
        progress(phase, done, total, path)


def transfer_blocks(stream, allowance=None):
    """Adjust sequential read size to the measured read and consumer time.

    Start small on every new file. A slow source, decoder, hash, write or
    progress observer shortens the next block. Keep decoder requests within
    the standalone reader contract when there is no host budget callback.
    """
    request = 64 * 1024
    while True:
        limit = allowance() if allowance else CHUNK
        size = min(request, limit)
        start = time.monotonic()
        block = stream.read(size)
        if not block:
            return
        yield block
        elapsed = time.monotonic() - start
        # Hysteresis avoids oscillation around a short progress interval.
        if elapsed > 0.05:
            request = max(8192, size // 2)
        elif elapsed < 0.01 and len(block) == size:
            request = size * 2
        else:
            request = size
        del block


def file_hash(path, progress=None, phase="Check archive"):
    h = hashlib.sha256()
    n = 0
    total = path.stat().st_size
    with path.open("rb") as stream:
        for block in transfer_blocks(stream):
            h.update(block)
            n += len(block)
            pulse(progress, phase, n, total, str(path))
    return h.hexdigest()


def manifest_rows(path):
    with gzip.open(path, "rb") as stream:
        count = 0
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                break
            count += 1
            check(count <= MAX_MEMBERS and len(line) <= MAX_LINE, "Manifest record limit exceeded")
            row = json.loads(line, object_pairs_hook=_unique)
            check(isinstance(row, dict), "Manifest row is not an object")
            parts(row.get("name"))
            check(row.get("kind") in ("file", "directory"), "Unsupported manifest object")
            number(row.get("size"), "member size")
            check(
                type(row.get("mtime_ns")) is int and -(2**63) < row["mtime_ns"] < 2**63,
                "Invalid modification time",
            )
            check(type(row.get("mode")) is int and 0 <= row["mode"] <= 0o777, "Invalid mode")
            if row["kind"] == "file":
                check(sha_text(row.get("sha256")), "Invalid member digest")
            else:
                check(row["size"] == 0, "Directory payload is forbidden")
            yield row


class LimitedTarInfo(tarfile.TarInfo):
    @classmethod
    def fromtarfile(cls, tarfile_obj):
        # TarFile.next() normally treats a malformed later header like EOF. A
        # sealed package instead requires a real end marker, followed by zeros.
        try:
            return super().fromtarfile(tarfile_obj)
        except tarfile.EOFHeaderError:
            tarfile_obj._archive_end_marker = True
            raise
        except tarfile.HeaderError as exc:
            raise RecoveryError("Invalid or missing TAR end/header: " + str(exc)) from exc

    def _proc_pax(self, tarfile_obj):
        check(self.size <= 1024 * 1024, "Oversized PAX metadata")
        return super()._proc_pax(tarfile_obj)

    def _proc_gnulong(self, tarfile_obj):
        check(self.size <= 1024 * 1024, "Oversized GNU metadata")
        return super()._proc_gnulong(tarfile_obj)


class UstarPayloadInfo(LimitedTarInfo):
    """Restrict legacy payloads to the headers the corresponding writer emits."""

    magic = tarfile.POSIX_MAGIC
    allowed_types = (tarfile.REGTYPE,)

    @classmethod
    def _checked(cls, buf, member):
        check(
            buf[257:265] == cls.magic and member.type in cls.allowed_types,
            "TAR header differs from the selected ordinary-file format",
        )
        return member

    # Recent tarfile patch releases route nested GNU headers through
    # _frombuf with a dircheck keyword. Older supported builds use frombuf.
    if hasattr(tarfile.TarInfo, "_frombuf"):

        @classmethod
        def _frombuf(cls, buf, *args, **kwargs):
            return cls._checked(buf, super()._frombuf(buf, *args, **kwargs))
    else:

        @classmethod
        def frombuf(cls, buf, encoding, errors):
            return cls._checked(buf, super().frombuf(buf, encoding, errors))


class GnuPayloadInfo(UstarPayloadInfo):
    magic = tarfile.GNU_MAGIC
    allowed_types = (tarfile.REGTYPE, tarfile.GNUTYPE_LONGNAME)


def validate_tar_trailer(tar, tar_bytes, progress=None):
    """Consume the parser's buffered stream, not its underlying input.

    A TAR end marker is two zero blocks. Only complete zero padding blocks may
    follow it; concatenated archives and ignored invalid headers are rejected.
    Reading through tar.fileobj is essential because streaming tarfile may have
    read well beyond the end marker into its own buffer already.
    """
    check(getattr(tar, "_archive_end_marker", False), "Missing TAR end marker")
    check(
        tar.fileobj.read(tarfile.BLOCKSIZE) == b"\0" * tarfile.BLOCKSIZE,
        "TAR end marker must contain two zero blocks",
    )
    while True:
        pulse(progress, "Check TAR trailer", tar.fileobj.tell(), tar_bytes)
        block = tar.fileobj.read(CHUNK)
        if not block:
            break
        check(not block.strip(b"\0"), "Nonzero data follows the TAR end marker")
    check(
        (tar_bytes is None or tar.fileobj.tell() == tar_bytes)
        and tar.fileobj.tell() % tarfile.BLOCKSIZE == 0,
        "TAR framing does not match the recorded length",
    )


def validate_member_metadata(entry, row, profile=BASE_PROFILE, tar_format="pax"):
    """Keep ordinary TAR recovery and manifest-guided recovery consistent."""
    check(entry.mode == row["mode"], "TAR mode differs from manifest: " + row["name"])
    try:
        timestamp = Decimal(entry.pax_headers.get("mtime", str(entry.mtime)))
        if tar_format in TAR_HEADERS:
            check(not entry.pax_headers and row["kind"] == "file", "Unexpected TAR extensions")
            expected = Decimal(row["mtime_ns"] // 1_000_000_000)
        else:
            expected = Decimal(row["mtime_ns"]) / Decimal(1_000_000_000)
        matches = timestamp.is_finite() and timestamp == expected
    except (InvalidOperation, TypeError, ValueError):
        matches = False
    check(matches, "TAR modification time differs from manifest: " + row["name"])
    check_member_profile(row, profile)
    declared = xattr_pax(row["xattrs"]) if profile == XATTR_PROFILE else {}
    actual = {
        key: value
        for key, value in entry.pax_headers.items()
        if key.startswith(("SCHILY.xattr.", "LIBARCHIVE.xattr."))
    }
    check(actual == declared, "TAR xattrs differ from manifest: " + row["name"])


def wrapper_module(codec):
    """Only require optional Python modules for a package which uses one."""
    try:
        if codec == "bzip2":
            import bz2

            return bz2
        if codec == "xz":
            import lzma

            return lzma
    except ImportError as exc:
        raise RecoveryError("This archive requires Python with " + codec + " support") from exc
    raise RecoveryError("Unsupported TAR wrapper")


def require_decoder(receipt, checked):
    """Check optional dependencies for packages this operation will decode."""
    codec = receipt.get("codec")
    if codec in checked:
        return
    if codec == "7z-lzma2" and not receipt.get("logical_bytes"):
        return
    try:
        if codec == "zstd":
            check(shutil.which("zstd") is not None, "zstd is required to decode this archive")
        elif codec in TAR_FILTERS or codec == "7z-lzma2":
            wrapper_module("xz" if codec == "7z-lzma2" else codec)
    except RecoveryError as exc:
        raise RecoveryError(
            f"Package {receipt['package_id']} ({codec}): {exc}. "
            "Use a reader with this decoder or select independent packages."
        ) from exc
    checked.add(codec)


class FilterReader:
    """One checked bzip2 or XZ stream with bounded input and output chunks."""

    def __init__(self, raw, codec):
        self.raw = raw
        module = wrapper_module(codec)
        self.decoder = (
            module.BZ2Decompressor()
            if codec == "bzip2"
            else module.LZMADecompressor(format=module.FORMAT_XZ, memlimit=256 * 1024**2)
        )
        self.errors = (OSError,) if codec == "bzip2" else (module.LZMAError,)

    def read(self, count):
        result = bytearray()
        while len(result) < count and not self.decoder.eof:
            if self.decoder.needs_input:
                chunk = self.raw.read(64 * 1024)
                check(chunk, "Truncated compressed stream")
            else:
                chunk = b""
            try:
                result.extend(self.decoder.decompress(chunk, max_length=count - len(result)))
            except self.errors as exc:
                raise RecoveryError(
                    "Invalid compressed stream or decoder memory limit exceeded"
                ) from exc
            if self.decoder.eof:
                check(
                    not self.decoder.unused_data and not self.raw.read(1),
                    "Unexpected data after compressed stream",
                )
        return bytes(result)

    def close(self):
        # The caller owns the already identity-checked input descriptor.
        self.decoder = None


class BoundedReader:
    def __init__(self, stream, limit):
        self.stream, self.limit, self.done = stream, limit, 0

    def read(self, n=-1):
        n = min(n if n >= 0 else CHUNK, CHUNK, self.limit - self.done + 1)
        data = self.stream.read(max(1, n))
        self.done += len(data)
        check(self.done <= self.limit, "Decoded stream exceeds its recorded size")
        return data


@contextlib.contextmanager
def decoded(path, codec, tar_bytes):
    with path.open("rb") as raw, temporary_file("archivist-decoder-") as errors:
        stream = raw
        proc = None
        try:
            if codec == "gzip":
                stream = gzip.GzipFile(fileobj=raw, mode="rb")
            elif codec in TAR_FILTERS:
                stream = FilterReader(raw, codec)
            elif codec == "zstd":
                exe = shutil.which("zstd")
                check(exe is not None, "zstd is required to decode this archive")
                proc = (_native_command_starter.get() or subprocess.Popen)(
                    decoder_arguments(exe),
                    stdin=raw,
                    stdout=subprocess.PIPE,
                    stderr=errors,
                    shell=False,
                )
                stream = proc.stdout
            else:
                check(codec == "none", "Unsupported codec: " + str(codec))
            reader = BoundedReader(stream, tar_bytes)
            yield reader
            while reader.read(CHUNK):
                pass
            check(reader.done == tar_bytes, "Decoded TAR length does not match receipt")
            if proc:
                stream.close()
                code = proc.wait(timeout=30)
                errors.seek(0)
                check(code == 0, "Decoder failed: " + errors.read(4096).decode(errors="replace"))
        finally:
            if stream is not raw:
                stream.close()
            if proc and proc.poll() is None:
                proc.kill()
                proc.wait()


def _catalogue_row(line):
    check(
        line.endswith(b"\n") and len(line) <= MAX_JSON, "Oversized or incomplete package reference"
    )
    payload = line[:-2] if line.endswith(b",\n") else line[:-1]
    ref = _decode_json(payload)
    check(isinstance(ref, dict), "Invalid package reference")
    return ref


class PackagePages(Sequence):
    """A sparse index of the verified file. No open handle survives a traversal.

    Newlines delimit records on media. Group them into byte ranges locally,
    so the writer's resources never dictate read sizes on a later machine.
    """

    def __init__(self, path):
        self.path = path
        self.pages = []
        self.ends = []
        self.last_ids = []

    def append_page(self, offset, data, count, last_id):
        self.pages.append((offset, len(data), hashlib.sha256(data).digest()))
        self.ends.append(count)
        self.last_ids.append(last_id)

    def select(self, requested):
        """Read each matching page once, preserving the verified catalogue order."""
        pages = {bisect.bisect_left(self.last_ids, ident) for ident in requested}
        with no_links(self.path).open("rb") as stream:
            for page in sorted(pages):
                if page < len(self.pages):
                    for ref in self._page(stream, page):
                        if ref["package_id"] in requested:
                            yield ref

    def find(self, ident):
        return next(self.select({ident}), None)

    def __len__(self):
        return self.ends[-1] if self.ends else 0

    def _page(self, stream, position):
        offset, length, digest = self.pages[position]
        stream.seek(offset)
        data = stream.read(length)
        check(
            len(data) == length and hashlib.sha256(data).digest() == digest,
            "Catalogue page changed after validation",
        )
        for line in io.BytesIO(data):
            yield _catalogue_row(line)

    def __iter__(self):
        with no_links(self.path).open("rb") as stream:
            for position in range(len(self.pages)):
                yield from self._page(stream, position)

    def __getitem__(self, index):
        if isinstance(index, slice):
            positions = range(*index.indices(len(self)))
            result = []
            with no_links(self.path).open("rb") as stream:
                for page, indexes in itertools.groupby(
                    positions, lambda i: bisect.bisect_right(self.ends, i)
                ):
                    start = self.ends[page - 1] if page else 0
                    rows = list(self._page(stream, page))
                    result.extend(rows[i - start] for i in indexes)
            return result
        if index < 0:
            index += len(self)
        if index < 0 or index >= len(self):
            raise IndexError(index)
        page = bisect.bisect_right(self.ends, index)
        within = index - (self.ends[page - 1] if page else 0)
        with no_links(self.path).open("rb") as stream:
            return next(itertools.islice(self._page(stream, page), within, None))

    def __eq__(self, other):
        return (
            isinstance(other, (list, PackagePages))
            and len(self) == len(other)
            and all(canonical(a) == canonical(b) for a, b in zip(self, other))
        )


def _check_reference(ref, previous=None):
    check(isinstance(ref, dict), "Invalid package reference")
    ident = ref.get("package_id")
    check(
        isinstance(ident, str) and re.fullmatch(r"P\d{6,}", ident) is not None,
        "Invalid catalogue package ID",
    )
    segments = parts(ref.get("receipt"))
    if previous is not None:
        # Ordered IDs and a distinct directory per ID prove uniqueness even
        # across page boundaries without retaining all IDs and paths.
        check(ident > previous, "Duplicate or unordered paged package ID")
        check(
            len(segments) >= 3 and segments[-2:] == [ident, "receipt.json"],
            "Paged receipt path differs from its package ID",
        )
    check(sha_text(ref.get("receipt_sha256")), "Invalid receipt checksum")
    return ident


def read_catalogue(path, progress=None):
    """Return the logical document and the digest of its exact wire bytes."""
    check(path.is_file(), "Missing or oversized JSON: " + str(path))
    size = path.stat().st_size
    with path.open("rb") as stream:
        prefix = stream.read(len(CATALOGUE_PREFIX))
        if prefix != CATALOGUE_PREFIX:
            check(size <= MAX_JSON, "Missing or oversized JSON: " + str(path))
            stream.seek(0)
            data = stream.read(size)
            check(
                len(data) == size and not stream.read(1), "JSON changed while reading: " + str(path)
            )
            index = _decode_json(data)
            check(
                not isinstance(index, dict) or "catalogue_layout" not in index,
                "Catalogue framing differs from its declared layout",
            )
            return index, hashlib.sha256(data).hexdigest()

        digest = hashlib.sha256(prefix)
        header = stream.readline(MAX_JSON + 1)
        check(header.endswith(b",\n") and len(header) <= MAX_JSON, "Invalid paged catalogue header")
        index = _decode_json(b"{" + header[:-2] + b"}")
        check(
            "packages" not in index and "catalogue_layout" not in index, "Duplicate catalogue field"
        )
        index["catalogue_layout"] = PAGED_CATALOGUE
        format_features(index, "Archive")
        check(stream.read(len(PACKAGE_PREFIX)) == PACKAGE_PREFIX, "Missing catalogue packages")
        digest.update(header)
        digest.update(PACKAGE_PREFIX)
        refs = PackagePages(path)
        offset = stream.tell()
        count = 0
        page = bytearray()
        previous = ""
        while True:
            line = stream.readline(MAX_JSON + 1)
            previous = _check_reference(_catalogue_row(line), previous)
            count += 1
            page.extend(line)
            more = line.endswith(b",\n")
            if len(page) >= MAX_LINE or not more:
                check(stream.tell() <= size, "Catalogue grew during validation")
                digest.update(page)
                refs.append_page(offset, page, count, previous)
                offset += len(page)
                page.clear()
                pulse(progress, "Check catalogue pages", offset, size, str(path))
            if not more:
                break
        check(
            stream.read(len(CATALOGUE_END) + 1) == CATALOGUE_END and stream.tell() == size,
            "Invalid paged catalogue ending or changed length",
        )
        digest.update(CATALOGUE_END)
        index["packages"] = refs
        return index, digest.hexdigest()


class DirectoryGroups:
    """Resolve a payload number without enumerating a detached volume's packages."""

    def __init__(self, index):
        self.metadata = {}
        spans = []
        planned = index.get("planned_packages")
        check(type(planned) is int and 0 < planned <= MAX_PACKAGES, "Invalid directory plan count")
        groups = index["directory_metadata_groups"]
        sources = index.get("sources")
        check(
            isinstance(sources, list)
            and isinstance(groups, list)
            and 0 < len(groups) <= len(sources),
            "Missing source declarations for directory groups",
        )
        names = set()
        for source in sources:
            check(isinstance(source, dict), "Invalid directory group source")
            name = source.get("namespace")
            check(isinstance(name, str) and name and name not in names, "Invalid source namespace")
            names.add(name)
        count = 0
        for group in groups:
            check(isinstance(group, dict), "Invalid directory group")
            namespace = group.get("namespace")
            check(isinstance(namespace, str) and namespace in names, "Unknown or repeated source")
            names.remove(namespace)
            directories = group.get("directories")
            payloads = group.get("payloads")
            check(
                isinstance(directories, list)
                and isinstance(payloads, list)
                and (directories or payloads),
                "Invalid directory group members",
            )
            for ident in directories:
                check(
                    self.ordinal(ident) is not None and ident not in self.metadata,
                    "Invalid or repeated directory package",
                )
                self.metadata[ident] = namespace
            end = 0
            for interval in payloads:
                check(isinstance(interval, list) and len(interval) == 2, "Invalid payload interval")
                first, last = interval
                check(
                    type(first) is int
                    and type(last) is int
                    and end < first <= last <= MAX_PACKAGES,
                    "Unordered or invalid payload interval",
                )
                end = last
                count += last - first + 1
                spans.append((first, last, group))
        check(count + len(self.metadata) == planned, "Directory groups disagree with planned count")
        self.spans = sorted(spans, key=lambda span: span[0])
        self.starts = []
        end = 0
        for first, last, _ in self.spans:
            check(first > end, "Overlapping payload intervals")
            self.starts.append(first)
            end = last
        for ident in self.metadata:
            check(self._group(ident) is None, "Directory is also a payload")

    @staticmethod
    def ordinal(ident):
        if not isinstance(ident, str) or re.fullmatch(r"P[0-9]{6,19}", ident) is None:
            return None
        number = int(ident[1:])
        if 0 < number <= MAX_PACKAGES and ident == f"P{number:06d}":
            return number
        return None

    def _group(self, ident):
        number = self.ordinal(ident)
        if number is None:
            return None
        pos = bisect.bisect_right(self.starts, number) - 1
        if pos >= 0 and number <= self.spans[pos][1]:
            return self.spans[pos][2]
        return None

    def get(self, ident, default=None):
        group = self._group(ident)
        return group["directories"] if group is not None else default

    def namespace(self, ident):
        group = self._group(ident)
        return group["namespace"] if group is not None else self.metadata.get(ident)

    def knows(self, ident):
        return self.namespace(ident) is not None

    def absent_ranges(self, present):
        """Inclusive ID pairs for missing payloads. Never walk the gaps."""
        known = sorted(self.ordinal(ident) for ident in present if ident not in self.metadata)
        missing = []
        pos = 0
        for first, last, _ in self.spans:
            start = first
            while pos < len(known) and known[pos] <= last:
                if known[pos] > start:
                    missing.append([f"P{start:06d}", f"P{known[pos] - 1:06d}"])
                start = known[pos] + 1
                pos += 1
            if start <= last:
                missing.append([f"P{start:06d}", f"P{last:06d}"])
        return missing

    def required(self, selected):
        """A source contributes its directory list only once, even for many payloads."""
        required = set()
        seen = set()
        for ident in selected:
            group = self._group(ident)
            if group is not None and group["namespace"] not in seen:
                seen.add(group["namespace"])
                required.update(group["directories"])
        return required


def directory_dependencies(index):
    """Return the declared lookup and metadata IDs, retaining unknown legacy coverage."""
    if "directory_metadata_groups" in index:
        check(
            "directory_metadata_dependencies" not in index
            and "directory_metadata_packages" not in index,
            "Conflicting directory metadata declarations",
        )
        groups = DirectoryGroups(index)
        return groups, sorted(groups.metadata)
    return index.get("directory_metadata_dependencies"), index.get(
        "directory_metadata_packages", []
    )


def catalogue_references(index):
    """Validate the catalogue's own identity and completeness claims."""
    check(
        isinstance(index, dict),
        "Not an AP20 archive set",
    )
    format_features(index, "Archive")
    refs = index.get("packages")
    planned = index.get("planned_packages")
    check(
        isinstance(refs, (list, PackagePages)) and 0 < len(refs) <= MAX_PACKAGES,
        "Invalid package catalogue",
    )
    check(
        type(planned) is int and len(refs) <= planned <= MAX_PACKAGES,
        "Invalid planned package count",
    )
    if planned > LEGACY_PLAN_COUNT:
        check(
            LARGE_PLAN_CAPABILITY in index.get("helper_capabilities", []),
            "Use a recovery kit that supports this plan count",
        )
    scope = index.get("scope")
    check(scope in ("COMPLETE_PLAN", "PARTIAL_PLAN"), "Invalid archive-set scope")
    check(
        (scope == "COMPLETE_PLAN") == (len(refs) == planned),
        "Archive-set scope differs from package counts",
    )
    if isinstance(refs, PackagePages):
        # read_catalogue checked each row before indexing it. All later reads
        # must match the checksums of those exact pages.
        check(index.get("catalogue_layout") == PAGED_CATALOGUE, "Missing catalogue layout")
        return refs
    if "catalogue_layout" in index:
        previous = ""
        for ref in refs:
            previous = _check_reference(ref, previous)
        return refs
    identifiers = set()
    receipt_paths = set()
    for ref in refs:
        ident = _check_reference(ref)
        name = ref["receipt"]
        check(ident not in identifiers, "Duplicate package ID in catalogue")
        identifiers.add(ident)
        check(
            name not in receipt_paths and name not in ROOT_CONTROL_FILES,
            "Duplicate or reserved receipt path",
        )
        receipt_paths.add(name)
    return refs


class _PagedSeals(Mapping):
    """Receipt hashes already checked against SHA256SUMS remain in the catalogue."""

    def __init__(self, controls, refs):
        self.controls = controls
        self.refs = refs

    def __len__(self):
        return len(self.controls) + len(self.refs)

    def __getitem__(self, name):
        if name in self.controls:
            return self.controls[name]
        parts = name.rsplit("/", 2)
        if len(parts) == 3:
            ref = self.refs.find(parts[1])
            if ref is not None and ref["receipt"] == name:
                return ref["receipt_sha256"]
        raise KeyError(name)

    def __iter__(self):
        yield from self.controls
        for ref in self.refs:
            yield ref["receipt"]

    def items(self):
        yield from self.controls.items()
        for ref in self.refs:
            yield ref["receipt"], ref["receipt_sha256"]


def control_limit(name, index=None):
    """Streaming companions scale with actual local records, never planned counts."""
    if index is not None and index.get("catalogue_layout") == PAGED_CATALOGUE:
        count = len(index["packages"])
        if name == "SHA256SUMS":
            return (count + 4) * MAX_LINE
        if name == "ARCHIVE.html":
            # One allowance per local row and one for the frame. A tiny
            # catalogue cannot enlarge a companion merely by changing layout.
            return max(MAX_JSON, (count + 1) * MAX_LINE)
    return 4 * MAX_JSON if name == "SHA256SUMS" else MAX_JSON


def _check_seals(controls, index, refs, progress):
    expected = {"ARCHIVE.json", "README.txt", "RESTORE.py"}
    ordered = iter(refs) if isinstance(refs, PackagePages) else None
    if ordered is None:
        expected.update(ref["receipt"] for ref in refs)
    check(
        index.get("human_manifest") in (None, "ARCHIVE.html"),
        "Unsupported human-readable catalogue path",
    )
    if index.get("human_manifest") == "ARCHIVE.html":
        expected.add("ARCHIVE.html")
    max_entries = len(refs) + 4
    seal_path = located(controls, "SHA256SUMS")
    size = seal_path.stat().st_size
    limit = control_limit("SHA256SUMS", index)
    check(size <= limit, "Oversized recovery-kit seal list")
    seals = {}
    seal_hash = hashlib.sha256()
    consumed = reported = entries = 0
    with seal_path.open("rb") as stream:
        while True:
            raw = stream.readline(MAX_LINE + 1)
            if not raw:
                break
            consumed += len(raw)
            check(consumed <= size, "Recovery-kit seal list changed during validation")
            if consumed == size or consumed - reported >= CHUNK:
                pulse(progress, "Check recovery checksums", consumed, size, str(seal_path))
                reported = consumed
            seal_hash.update(raw)
            check(
                len(raw) <= MAX_LINE and entries < max_entries,
                "Recovery-kit seal list exceeds its expected entries",
            )
            try:
                line = raw.decode("utf-8").rstrip("\r\n")
            except UnicodeDecodeError as exc:
                raise RecoveryError("Recovery-kit seal list is not UTF-8") from exc
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)
            check(match is not None, "Malformed recovery-kit checksum entry")
            sha, name = match.groups()
            parts(name)
            entries += 1
            if ordered is not None and name not in ROOT_CONTROL_FILES:
                ref = next(ordered, None)
                check(
                    ref is not None and ref["receipt"] == name and ref["receipt_sha256"] == sha,
                    "Unexpected, unordered or mismatched paged receipt checksum",
                )
                continue
            check(
                (name in expected or name == "ARCHIVE.html") and name not in seals,
                "Unexpected or duplicate recovery-kit checksum entry: " + name,
            )
            seals[name] = sha
    check(consumed == size, "Recovery-kit seal list changed during validation")
    check(expected <= seals.keys(), "Recovery-kit checksums are missing required files")
    if ordered is not None:
        check(next(ordered, None) is None, "Recovery-kit checksums are missing required files")
        return _PagedSeals(seals, refs), seal_hash.hexdigest()
    for ref in refs:
        check(
            seals[ref["receipt"]] == ref["receipt_sha256"],
            "Catalogue and recovery-kit receipt checksums differ",
        )
    return seals, seal_hash.hexdigest()


def _same_catalogue(left, right):
    if not isinstance(left, dict) or not isinstance(right, dict):
        return False
    a, b = dict(left), dict(right)
    before, after = a.pop("packages", None), b.pop("packages", None)
    return (
        isinstance(before, (list, PackagePages))
        and isinstance(after, (list, PackagePages))
        and len(before) == len(after)
        and canonical(a) == canonical(b)
        and all(canonical(x) == canonical(y) for x, y in zip(before, after))
    )


def validate_kit(root, index=None, progress=None, *, control_root=None, _pending_copy=None):
    """Verify the complete recovery kit without executing any supplied code.

    Supported archive formats seal their catalogue, documentation, reader and each package
    receipt in SHA256SUMS. Payloads and member manifests are sealed by receipts.
    Hashes establish consistency with the supplied seals, not authenticity.
    A valid older reader may be preserved; its bytes are never silently resealed.
    """
    root = no_links(Path(root))
    # The application publisher validates a staged generation before replacing
    # public metadata. Receipts remain immutable in the archive root. Normal
    # standalone recovery always reads both from the same root.
    controls = root if control_root is None else no_links(Path(control_root))
    index_path = located(controls, "ARCHIVE.json")
    stored_index, catalogue_sha = read_catalogue(index_path, progress)
    if index is not None:
        check(
            _same_catalogue(index, stored_index),
            "Supplied catalogue differs from its sealed file",
        )
    index = stored_index
    refs = catalogue_references(index)
    groups, _ = directory_dependencies(index)
    seals, seal_digest = _check_seals(controls, index, refs, progress)
    check(catalogue_sha == seals["ARCHIVE.json"], "Recovery-kit checksum mismatch: ARCHIVE.json")
    for name in ("ARCHIVE.html", "README.txt", "RESTORE.py"):
        if name not in seals:
            continue
        path = located(controls, name)
        check(
            path.stat().st_size <= control_limit(name, index),
            "Oversized recovery-kit file: " + name,
        )
        check(
            file_hash(path, progress, "Check recovery kit") == seals[name],
            "Recovery-kit checksum mismatch: " + name,
        )
    for ref in refs:
        name = ref["receipt"]
        receipt = _receipt_json(
            located(root, name),
            ref["receipt_sha256"],
            "Recovery-kit checksum mismatch: " + name,
            progress,
            "Check recovery kit",
        )
        check(isinstance(receipt, dict), "Invalid package receipt")
        format_features(receipt, "Package")
        if isinstance(groups, DirectoryGroups):
            source = groups.namespace(ref["package_id"])
            check(
                source is not None and receipt.get("source_namespace") == source,
                "Package outside its declared directory group",
            )
        check(
            receipt.get("package_id") == ref["package_id"],
            "Receipt and catalogue package IDs differ",
        )
        if "tar_format" in receipt:
            check(
                receipt["tar_format"] == index.get("tar_format"),
                "Catalogue and package TAR profiles differ",
            )
        if receipt.get("codec") in TAR_FILTERS:
            check(
                receipt["codec"] in index.get("tar_filters", []),
                "Catalogue does not declare this TAR wrapper",
            )
        if receipt.get("codec") in SEVEN_METHODS:
            check(index.get("seven_payloads") is True, "Catalogue does not declare 7z payloads")
        if receipt.get("codec") in tuple(ZIP_METHODS):
            check(index.get("zip_payloads") is True, "Catalogue does not declare ZIP payloads")
        check(
            receipt.get("preservation", BASE_PROFILE) == index.get("preservation", BASE_PROFILE)
            and receipt.get("parity_percent", 0) == index.get("parity_percent", 0),
            "Catalogue and package extension contracts differ",
        )
    publication_state = validate_copy_commit(
        root,
        index,
        seals["ARCHIVE.json"],
        seal_digest,
        progress,
        _pending_copy=_pending_copy,
    )
    return {
        "state": "KIT_VERIFIED",
        "catalogue_sha256": seals["ARCHIVE.json"],
        "seal_sha256": seal_digest,
        "files": seals,
        "index": index,
        "publication_state": publication_state,
    }


def validate_copy_commit(
    root, index, catalogue_sha256, seal_sha256, progress=None, *, _pending_copy=None
):
    """A final pathname is not publication until its immutable commit is valid.

    The private pending-copy input is solely for the application's owned writer
    to read back an exact candidate before committing it. It binds the absolute
    output root, approval, COPY bytes and sealed catalogue; CLI recovery never
    supplies it. A pending read cannot report a committed publication.
    """
    if index.get("publication") is None:
        check(_pending_copy is None, "Pending-copy verification requires its negotiated protocol")
        return "NOT_REQUIRED"
    approval = index["copy_approval"]
    marker_path = located(root, "COPY.json")
    marker = read_json(marker_path, limit=16384)
    check(
        isinstance(marker, dict)
        and marker.get("format") == "AP20Copy/1"
        and marker.get("approval") == approval
        and marker.get("state") == "INCOMPLETE",
        "Exclusive-copy ownership marker differs from the catalogue",
    )
    marker_sha = file_hash(marker_path, progress, "Check copy ownership")
    if _pending_copy is not None:
        check(
            _pending_copy
            == {
                "root": str(root),
                "approval": approval,
                "catalogue_sha256": catalogue_sha256,
                "copy_sha256": marker_sha,
            },
            "Pending-copy verification is not bound to this exact owned candidate",
        )
        return "INCOMPLETE"
    check(
        (root / "COMMIT.json").is_file(),
        "Incomplete exclusive-copy publication: COMMIT.json is missing",
    )
    commit = read_json(located(root, "COMMIT.json"), limit=16384)
    expected_keys = {
        "format",
        "state",
        "approval",
        "catalogue_sha256",
        "seal_sha256",
        "copy_sha256",
        "replica_sha256",
    }
    check(
        isinstance(commit, dict) and set(commit) == expected_keys,
        "Invalid exclusive-copy commit record",
    )
    check(
        commit["format"] == "AP20Commit/1"
        and commit["state"] == "COMMITTED"
        and commit["approval"] == approval
        and commit["catalogue_sha256"] == catalogue_sha256
        and commit["seal_sha256"] == seal_sha256
        and commit["copy_sha256"] == marker_sha
        and sha_text(commit["replica_sha256"]),
        "Exclusive-copy commit does not match the sealed catalogue and ownership marker",
    )
    replica_path = located(root, "REPLICA.json")
    check(
        file_hash(replica_path, progress, "Check replica commit") == commit["replica_sha256"],
        "Replica receipt differs from the committed digest",
    )
    replica = read_json(replica_path)
    check(
        isinstance(replica, dict)
        and replica.get("format") == "AP20Replica/1"
        and replica.get("approval") == approval
        and replica.get("build_id") == index.get("build_id")
        and replica.get("state") == "COPY_READBACK"
        and isinstance(replica.get("id"), str)
        and re.fullmatch(r"replica-[0-9a-f]{16}", replica["id"]) is not None,
        "Committed replica identity differs from the archive set",
    )
    return "COMMITTED"


def validate_receipt(root, reference, progress=None, hash_payload=True):
    check(
        isinstance(reference, dict) and sha_text(reference.get("receipt_sha256")),
        "Invalid package reference",
    )
    check(
        isinstance(reference.get("package_id"), str)
        and re.fullmatch(r"P\d{6,}", reference["package_id"]) is not None,
        "Invalid reference package ID",
    )
    receipt_path = located(root, reference["receipt"])
    r = _receipt_json(
        receipt_path,
        reference["receipt_sha256"],
        "Package receipt checksum mismatch",
        progress,
        "Check archive",
    )
    check(isinstance(r, dict), "Unsupported package format")
    format_features(r, "Package")
    check(
        isinstance(r.get("package_id"), str)
        and re.fullmatch(r"P\d{6,}", r["package_id"]) is not None,
        "Invalid package ID",
    )
    check(r["package_id"] == reference["package_id"], "Receipt and catalogue package IDs differ")
    check(
        r.get("codec") in ("none", "gzip", "zstd") + TAR_FILTERS + CONTAINER_METHODS,
        "Unsupported codec",
    )
    check(
        sha_text(r.get("artifact_sha256")) and sha_text(r.get("manifest_sha256")),
        "Invalid checksum",
    )
    for k in ("artifact_bytes", "manifest_bytes", "logical_bytes", "member_count"):
        number(r.get(k), k)
    check(r["member_count"] <= MAX_MEMBERS, "Too many members")
    if r["codec"] in SEVEN_METHODS:
        check("tar_bytes" not in r, "Unexpected TAR length for 7z")
        check(0 < r["member_count"] <= MAX_SEVEN_MEMBERS, "Invalid 7z member count")
        check(
            type(r.get("level")) is int
            and (r["level"] == 0 if r["codec"] == "7z-copy" else 1 <= r["level"] <= 9),
            "Invalid 7z level",
        )
    elif r["codec"] in ZIP_METHODS:
        check("tar_bytes" not in r, "Unexpected TAR length for ZIP")
        check(0 < r["member_count"] <= MAX_ZIP_MEMBERS, "Invalid ZIP member count")
    else:
        number(r.get("tar_bytes"), "tar_bytes")
        check(
            r["tar_bytes"] >= 2 * tarfile.BLOCKSIZE and r["tar_bytes"] % tarfile.BLOCKSIZE == 0,
            "Invalid recorded TAR framing length",
        )
    for key, receipt_key in (
        ("artifact_sha256", "artifact_sha256"),
        ("actual_bytes", "artifact_bytes"),
        ("logical_bytes", "logical_bytes"),
    ):
        if key in reference:
            if key != "artifact_sha256":
                number(reference[key], key)
            check(reference[key] == r[receipt_key], "Catalogue and receipt differ: " + key)
    package_objects(r, reference)
    artifact = located(root, r["artifact"])
    manifest = located(root, r["manifest"])
    check(
        artifact.stat().st_size == r["artifact_bytes"]
        and manifest.stat().st_size == r["manifest_bytes"],
        "Stored length differs from receipt",
    )
    check(file_hash(manifest, progress) == r["manifest_sha256"], "Manifest checksum mismatch")
    if hash_payload:
        check(file_hash(artifact, progress) == r["artifact_sha256"], "Archive checksum mismatch")
    if r.get("native_streams") is not None:
        native = r["native_streams"]
        path = located(root, native["path"])
        check(path.stat().st_size == native["bytes"], "Native stream stored length differs")
        if hash_payload:
            check(
                file_hash(path, progress, "Hash native stream object") == native["sha256"],
                "Native stream object checksum mismatch",
            )
    return r, artifact, manifest


def package_objects(receipt, reference=None):
    """Enumerate every sealed package object for copy and capacity accounting.

    Receipt length is intentionally None: the reference seals its bytes, while
    callers measure the actual receipt file. This function does not perform I/O.
    """
    objects = [
        {
            "path": receipt.get(key),
            "bytes": receipt.get(key + "_bytes"),
            "sha256": receipt.get(key + "_sha256"),
            "role": key,
        }
        for key in ("artifact", "manifest")
    ]
    sidecars = receipt.get("sidecars", [])
    check(isinstance(sidecars, list) and len(sidecars) <= 32, "Invalid recovery sidecar inventory")
    check(
        bool(sidecars) == bool(receipt.get("parity_percent", 0)),
        "Parity declaration differs from its sidecars",
    )
    directory = str(receipt.get("artifact", "")).rpartition("/")[0]
    prefix = directory + "/" if directory else ""
    if receipt.get("preservation", BASE_PROFILE) in NATIVE_PROFILES:
        native = receipt.get("native_streams")
        check(
            isinstance(native, dict)
            and set(native) == {"path", "bytes", "sha256", "role"}
            and native.get("path") == prefix + "native-streams.bin"
            and native.get("role") == "native-streams",
            "Invalid or missing native stream object",
        )
        objects.append(dict(native))
    else:
        check("native_streams" not in receipt, "Undeclared native stream object")
    roles = []
    for item in sidecars:
        check(
            isinstance(item, dict) and set(item) == {"path", "bytes", "sha256", "role"},
            "Invalid sidecar record",
        )
        name = item["path"]
        check(
            isinstance(name, str) and name.startswith(prefix),
            "Sidecar is outside its package directory",
        )
        filename = name[len(prefix) :]
        role = "par2-index" if filename == "recovery.par2" else "par2-volume"
        check(
            re.fullmatch(r"recovery(?:\.vol[0-9]+\+[0-9]+)?\.par2", filename) is not None
            and item["role"] == role,
            "Unsupported recovery sidecar name or role",
        )
        roles.append(role)
        objects.append(dict(item))
    if sidecars:
        check(
            roles.count("par2-index") == 1 and roles.count("par2-volume") >= 1,
            "Incomplete PAR2 recovery set",
        )
    for item in objects:
        parts(item["path"])
        number(item["bytes"], "package object length")
        check(sha_text(item["sha256"]), "Invalid package object digest")
    if reference is not None:
        objects.append(
            {
                "path": reference["receipt"],
                "bytes": None,
                "sha256": reference["receipt_sha256"],
                "role": "receipt",
            }
        )
    names = [item["path"] for item in objects]
    for name in names:
        parts(name)
        check(
            name not in ROOT_CONTROL_FILES, "Package object uses a reserved control path: " + name
        )
    check(len(set(names)) == len(names), "Package objects must use distinct paths")
    return objects


def sidecar_status(root, receipt, progress=None, required=False):
    """Parity loss is visible but does not prevent decoding an intact payload."""
    records = [item for item in package_objects(receipt) if item["role"].startswith("par2-")]
    failures = []
    for item in records:
        try:
            path = located(root, item["path"])
            check(path.stat().st_size == item["bytes"], "PAR2 stored length differs")
            check(
                file_hash(path, progress, "Check PAR2 sidecar") == item["sha256"],
                "PAR2 checksum mismatch",
            )
        except (OSError, RecoveryError) as exc:
            failures.append({"path": item["path"], "error": str(exc)})
    check(
        not required or not failures,
        "Required recovery sidecars are absent or damaged: " + str(failures),
    )
    return {
        "state": "DEGRADED" if failures else "VERIFIED" if records else "NOT_PRESENT",
        "files": len(records),
        "verified": len(records) - len(failures),
        "failures": failures,
        "bytes": sum(item["bytes"] for item in records),
    }


def inspect(root, packages=None, progress=None, *, _pending_copy=None):
    root, kit, refs = inspect_kit(root, packages, progress, _pending_copy=_pending_copy)
    return root, kit["index"], refs


def take_references(refs, missing):
    """Yield requested rows in catalogue order, leaving unmatched IDs in missing."""
    candidates = refs.select(missing) if isinstance(refs, PackagePages) else refs
    for ref in candidates:
        ident = ref.get("package_id")
        if ident in missing:
            missing.remove(ident)
            yield ref
            if not missing:
                return


def inspect_kit(root, packages=None, progress=None, *, _pending_copy=None):
    """Return a selection and its control hashes from a single verified read."""
    root = no_links(Path(root))
    identity = directory_identity(root)
    kit = validate_kit(root, progress=progress, _pending_copy=_pending_copy)
    check(directory_identity(root) == identity, "Archive directory changed during inspection")
    kit["archive_identity"] = identity
    refs = kit["index"]["packages"]
    check(
        packages is None
        or (isinstance(packages, (list, tuple)) and all(isinstance(p, str) for p in packages)),
        "Package selection must be a list of IDs",
    )
    requested = set(packages or [])
    # catalogue_references has already checked identity, uniqueness and count.
    if not requested:
        return root, kit, refs
    selected = list(take_references(refs, requested))
    check(not requested, "Unknown requested packages: " + str(sorted(requested)))
    return root, kit, selected


def check_catalogue(kit, expected):
    """Keep a recorded selection bound to its catalogue across media changes."""
    if expected is not None:
        check(
            sha_text(expected) and kit["catalogue_sha256"] == expected,
            "Archive catalogue differs from the selected set. Check the drive and archive path.",
        )


def same_generation(root, kit, progress=None):
    """Recheck the exact control bytes from inspect_kit before reporting readback."""
    controls = ("ARCHIVE.json", "SHA256SUMS")

    def observed():
        return tuple(_native_owner_signature(located(root, name).stat()) for name in controls)

    # A callback on the second file can run after the first has already
    # passed its digest check. Compare both names once more without callbacks.
    before = observed()
    return (
        file_hash(located(root, controls[0]), progress) == kit["catalogue_sha256"]
        and file_hash(located(root, controls[1]), progress) == kit["seal_sha256"]
        and observed() == before
        and directory_identity(root) == kit["archive_identity"]
    )


def selection_evidence(index, refs, *, include_ids=True):
    """Separate what the set contains from what this operation actually checks."""
    selected_all = len(refs) == len(index["packages"])
    return {
        "scope": index["scope"] if selected_all else "PARTIAL_PLAN",
        "archive_set_scope": index["scope"],
        "verification_selection_scope": "ALL_AVAILABLE_PACKAGES"
        if selected_all
        else "SELECTED_PACKAGES",
        "available_packages": len(index["packages"]),
        "planned_packages": index["planned_packages"],
        **({"selected_package_ids": [ref["package_id"] for ref in refs]} if include_ids else {}),
    }


def create_path_table(db):
    db.execute(
        "CREATE TABLE paths(path TEXT PRIMARY KEY, folded TEXT UNIQUE, kind TEXT NOT NULL, "
        "explicit INTEGER NOT NULL, size INTEGER, mtime_ns INTEGER, mode INTEGER)"
    )


def prepare_manifest_paths(r, manifest, db, progress=None, allocation=None, *, selection=None):
    """Add one already checksum-bound manifest to the shared collision table."""
    n = amount = chosen = chosen_bytes = native_offset = 0
    profile = r.get("preservation", BASE_PROFILE)
    for row in manifest_rows(manifest):
        check_member_profile(row, profile)
        native_offset = native_manifest_extent(row, profile, native_offset)
        n += 1
        amount += row["size"]
        segments = parts(row["name"])
        if profile in NATIVE_PROFILES:
            check(
                segments[0].casefold() != NATIVE_EXPORT_ROOT.casefold(),
                "Archive member uses the reserved native metadata export root",
            )
        if n % 1000 == 0:
            pulse(progress, "Check paths", n, None, row["name"])
            db.commit()
        if selection and not selection.includes(row, observe=True):
            continue
        chosen += 1
        chosen_bytes += row["size"]
        if profile in NATIVE_PROFILES and allocation is not None:
            allocation.observe(row)
        for depth in range(1, len(segments) + 1):
            name = "/".join(segments[:depth])
            explicit = int(depth == len(segments))
            kind = row["kind"] if explicit else "directory"
            key = unicodedata.normalize("NFC", name).casefold()
            prior = db.execute(
                "SELECT path,kind,explicit FROM paths WHERE folded=?", (key,)
            ).fetchone()
            if prior:
                check(prior[0] == name, "Case/Unicode collision on restore: " + name)
                check(
                    prior[1] == "directory" and kind == "directory",
                    "Duplicate file or file-as-parent: " + name,
                )
                check(not (prior[2] and explicit), "Duplicate explicit directory: " + name)
                if explicit:
                    db.execute(
                        "UPDATE paths SET explicit=1,size=?,mtime_ns=?,mode=? WHERE path=?",
                        (row["size"], row["mtime_ns"], row["mode"], name),
                    )
            else:
                db.execute(
                    "INSERT INTO paths VALUES (?,?,?,?,?,?,?)",
                    (
                        name,
                        key,
                        kind,
                        explicit,
                        row["size"] if explicit else None,
                        row["mtime_ns"] if explicit else None,
                        row["mode"] if explicit else None,
                    ),
                )
        if os.name == "nt":
            for part in segments:
                stem = part.split(".")[0].upper()
                reserved = {
                    "CON",
                    "PRN",
                    "AUX",
                    "NUL",
                    *(f"COM{i}" for i in range(1, 10)),
                    *(f"LPT{i}" for i in range(1, 10)),
                }
                check(
                    not re.search(r'[<>:"|?*\x00-\x1f]', part)
                    and not part.endswith((".", " "))
                    and stem not in reserved,
                    "Name cannot be restored safely on Windows: " + repr(part),
                )
    check(
        n == r["member_count"] and amount == r["logical_bytes"],
        "Manifest counts differ from receipt",
    )
    if profile in NATIVE_PROFILES:
        check(
            native_offset == r["native_streams"]["bytes"],
            "Native stream manifest coverage differs from its object length",
        )
    return chosen_bytes, chosen


def prepare_paths(root, refs, db, progress=None, *, allocation=None, selection=None):
    """Preflight every path into a disk-backed table before creating output files."""
    create_path_table(db)
    profiles, checked = set(), set()
    total = count = 0
    for ref in refs:
        r, _, manifest = validate_receipt(root, ref, progress, hash_payload=False)
        require_decoder(r, checked)
        amount, n = prepare_manifest_paths(
            r, manifest, db, progress, allocation, selection=selection
        )
        total += amount
        count += n
        check(total <= MAX_SELECTION_BYTES, "Selected output exceeds the catalogue")
        profiles.add(r.get("preservation", BASE_PROFILE))
    if selection:
        selection.require_matches()
    db.commit()
    return profiles, total, count


def restore_budget(db, allocation, progress=None):
    """Estimate a fresh tree from its unique paths, including implicit parents.

    Sum in Python to keep exact totals beyond a signed SQLite aggregate.
    Payloads, directory blocks and native objects have different costs.
    The path database is in the separately approved scratch location.
    """
    unit, basis = allocation.unit, allocation.basis
    native = allocation.requirements()
    largest = native["largest_file_bytes"]
    data = logical = files = names = 0
    directories = 1  # New output root, also the working tree before publication.
    for count, (path, kind, size) in enumerate(db.execute("SELECT path,kind,size FROM paths"), 1):
        if count % 256 == 0:
            pulse(progress, "Estimate restore allocation", count, None, path)
        names += len(path.rsplit("/", 1)[-1].encode("utf-8"))
        if kind == "directory":
            directories += 1
        else:
            files += 1
            logical += size
            data += allocated_bytes(size, unit)
            largest = max(largest, size)
    directory_bytes = directories * unit + allocated_bytes(names, unit)
    required = data + directory_bytes + native["allocation_bytes"] + unit
    return native, {
        "allocation_unit_bytes": unit,
        "allocation_basis": basis,
        "files": files,
        "directories": directories,
        "known_logical_bytes": logical,
        "largest_file_bytes": largest,
        "expanded_allocation_bytes": data,
        "directory_allowance_bytes": directory_bytes,
        "native_metadata_allocation_bytes": native["allocation_bytes"],
        "reserve_bytes": unit,
        "required_now_bytes": required,
        "basis": "Rounded file data, directory and name estimates, native objects and one publication unit. Scratch is separate.",
    }


def restore_space(budget, parent):
    free = shutil.disk_usage(parent).free
    return dict(budget, free_bytes=free, capacity_ready=free >= budget["required_now_bytes"])


def check_destination_paths(
    db,
    filesystem,
    output,
    progress=None,
    *,
    portable_native=False,
    alternate_outputs=(),
    control_paths=(),
    member_profiles=(),
):
    """Read-only target limits, without guessing an unknown comparison/encoding."""
    limit = filesystem.get("name_max")
    known_limit = (
        isinstance(limit, dict)
        and type(limit.get("value")) is int
        and limit["value"] > 0
        and limit.get("unit") in ("bytes", "UTF-16 code units")
    )
    path_limit = filesystem.get("path_max")
    known_path_limit = (
        isinstance(path_limit, dict)
        and type(path_limit.get("value")) is int
        and path_limit["value"] > 0
        and path_limit.get("unit") in ("bytes", "UTF-16 code units")
    )
    roots = (Path(output), *(Path(path) for path in alternate_outputs))
    driver = str(filesystem.get("driver") or "").lower()
    windows_names = os.name == "nt" or driver in (
        "fat",
        "fat12",
        "fat16",
        "fat32",
        "vfat",
        "msdos",
        "msdosfs",
        "exfat",
    )
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *("COM" + str(i) for i in range(1, 10)),
        *("LPT" + str(i) for i in range(1, 10)),
        *(prefix + digit for prefix in ("COM", "LPT") for digit in "¹²³"),
    }

    def component(name):
        if known_limit:
            size = (
                len(os.fsencode(name))
                if limit["unit"] == "bytes"
                else len(name.encode("utf-16-le")) // 2
            )
            check(
                size <= limit["value"],
                "Name exceeds the destination component limit (%d %s): %r"
                % (limit["value"], limit["unit"], name),
            )
        if windows_names:
            check(
                not re.search(r'[<>:"|?*\x00-\x1f]', name)
                and not name.endswith((".", " "))
                and name.split(".")[0].upper() not in reserved,
                "Name cannot be represented safely on the destination filesystem: " + repr(name),
            )

    # PATH_MAX constrains one pathname syscall. A complete ordinary set
    # can use the independent descriptor-relative writer when all operations
    # are available. Keep roots, control names and other profiles strict.
    allow_relative = (
        bool(member_profiles)
        and all(profile == BASE_PROFILE for profile in member_profiles)
        and sys.platform.startswith("linux")
        and known_limit
        and limit["unit"] == "bytes"
        and known_path_limit
        and path_limit["unit"] == "bytes"
        and path_limit["value"] == 4096
        and all(call in os.supports_dir_fd for call in (os.open, os.mkdir, os.stat))
        and os.stat in os.supports_follow_symlinks
        and os.utime in os.supports_fd
        and hasattr(os, "fchmod")
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
    )
    relative = False

    def full_path(path, member=False):
        nonlocal relative
        if known_path_limit:
            size = (
                len(os.fsencode(path))
                if path_limit["unit"] == "bytes"
                else len(str(path).encode("utf-16-le")) // 2
            )
            # POSIX PATH_MAX includes the terminating NUL. Do not invent a
            # Windows 260-character rule when long-path capability is unknown.
            if member and allow_relative and size >= path_limit["value"]:
                relative = True
                return
            check(
                size < path_limit["value"],
                "Name exceeds the destination total path limit (%d %s including the terminator): %r"
                % (path_limit["value"], path_limit["unit"], str(path)),
            )

    for root in itertools.chain(roots, map(Path, control_paths)):
        try:
            new_components = root.relative_to(Path(output).parent).parts
        except ValueError:
            new_components = (root.name,)
        for name in new_components:
            component(name)
        full_path(root)
    count = 0
    paths = db.execute("SELECT path FROM paths ORDER BY path") if db is not None else ()
    for (path,) in paths:
        # Each ancestor has its own row, so check each component just once.
        component(path.rsplit("/", 1)[-1])
        for root in roots:
            full_path(root.joinpath(*parts(path)), member=True)
        count += 1
        if count % 256 == 0:
            pulse(progress, "Check destination names", count, None, path)
    if portable_native:
        for name in (NATIVE_EXPORT_ROOT, "0" * 64, "metadata.json", "stream-0063.bin"):
            component(name)
        for root in roots:
            full_path(root / NATIVE_EXPORT_ROOT / ("0" * 64) / "stream-0063.bin")
    return {
        "paths_checked": count,
        "component_relative": relative,
        "component_limit": limit,
        "component_limit_checked": bool(known_limit),
        "path_limit": path_limit,
        "path_limit_checked": bool(known_path_limit),
        "output_roots_checked": len(roots),
        "windows_name_rules": windows_names,
        "portable_native_names_checked": bool(portable_native),
        "native_directory_comparison": "Checked with distinct directory identities during execution",
    }


class RelativeRestore:
    """Linux ordinary-file restore beneath a newly created private directory.

    The scratch database already contains the validated hierarchy. Reopen
    components without following links and bind each target parent to the
    identity recorded at creation. Keep at most two directory handles live.
    """

    def __init__(self, root, identity, db):
        self.root = root
        self.identity = identity
        self.db = db
        self.flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

    @contextlib.contextmanager
    def directory(self, name):
        current = os.open(no_links(self.root), self.flags)
        try:
            initial = os.fstat(current)
            check(
                str(initial.st_dev) == self.identity["device"]
                and str(initial.st_ino) == self.identity["inode"],
                "Restore partial directory changed",
            )
            if name:
                for component in parts(name):
                    child = os.open(component, self.flags, dir_fd=current)
                    os.close(current)
                    current = child
                expected = self.db.execute(
                    "SELECT device,inode FROM restored_directories WHERE path=?", (name,)
                ).fetchone()
                observed = os.fstat(current)
                check(
                    expected is not None
                    and tuple(expected) == (str(observed.st_dev), str(observed.st_ino)),
                    "Restore directory identity changed before publication: " + name,
                )
            yield current
        finally:
            os.close(current)

    def create_directory(self, name):
        parent, _, leaf = name.rpartition("/")
        with self.directory(parent) as directory:
            try:
                os.mkdir(leaf, 0o700, dir_fd=directory)
            except FileExistsError as exc:
                raise RecoveryError(
                    "Restore directory names collide on this filesystem: " + name
                ) from exc
            created = os.stat(leaf, dir_fd=directory, follow_symlinks=False)
            check(stat.S_ISDIR(created.st_mode), "Restore directory type differs: " + name)
            return {"device": str(created.st_dev), "inode": str(created.st_ino)}

    def create_file(self, name):
        parent, _, leaf = name.rpartition("/")
        with self.directory(parent) as directory:
            fd = os.open(
                leaf, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
            )
            return os.fdopen(fd, "wb")

    def file_stat(self, name):
        parent, _, leaf = name.rpartition("/")
        with self.directory(parent) as directory:
            return os.stat(leaf, dir_fd=directory, follow_symlinks=False)

    def reopen(self, name):
        parent, _, leaf = name.rpartition("/")
        with self.directory(parent) as directory:
            fd = os.open(leaf, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            return os.fdopen(fd, "r+b")


def prepare_destination_directories(
    output, db, progress=None, *, existing=False, create=True, relative=None
):
    """Create/check each planned directory once before decoding any payload.

    Native comparison rules can equate names that NFC/casefold distinguishes.
    The disk-backed uniqueness table catches aliases without inventing that
    platform's comparison algorithm or retaining an unbounded Python set.
    """
    db.execute(
        "CREATE TABLE restored_directories(path TEXT PRIMARY KEY,device TEXT NOT NULL,"
        "inode TEXT NOT NULL,UNIQUE(device,inode))"
    )
    count = 0
    for (path,) in db.execute(
        "SELECT path FROM paths WHERE kind='directory' ORDER BY LENGTH(path),path"
    ):
        pulse(progress, "Prepare restore directories", count, None, path)
        if relative:
            check(create and not existing, "Relative restore requires a fresh private output")
            identity = relative.create_directory(path)
        else:
            target = output.joinpath(*parts(path))
            no_links(target.parent)
            if not existing or not target.exists():
                check(
                    create, "Published restore directory is missing; it was not recreated: " + path
                )
                try:
                    target.mkdir(mode=0o700)
                except FileExistsError as exc:
                    raise RecoveryError(
                        "Restore directory names collide on this filesystem: " + path
                    ) from exc
            no_links(target)
            check(target.is_dir(), "Restore directory type differs: " + path)
            identity = directory_identity(target)
        try:
            db.execute(
                "INSERT INTO restored_directories VALUES (?,?,?)",
                (path, identity["device"], identity["inode"]),
            )
        except sqlite3.IntegrityError as exc:
            raise RecoveryError(
                "Restore directory names collide on this filesystem: " + path
            ) from exc
        count += 1
    db.commit()
    return count


def verify_destination_directories(output, db, progress=None, *, relative=None):
    count = 0
    for path, device, inode in db.execute("SELECT path,device,inode FROM restored_directories"):
        pulse(progress, "Check restore directory identities", count, None, path)
        if relative:
            with relative.directory(path):
                count += 1
            continue
        target = no_links(output.joinpath(*parts(path)))
        identity = directory_identity(target)
        check(
            target.is_dir() and identity["device"] == device and identity["inode"] == inode,
            "Restore directory identity changed before publication: " + path,
        )
        count += 1
    return count


def require_seekable(stream):
    """Test the open handle before consuming bytes needed for a later pass."""
    try:
        if stream.seekable():
            position = stream.tell()
            if stream.seek(position) == position:
                return
    except (AttributeError, OSError, ValueError):
        pass
    raise RecoveryError(
        "This reader needs a seekable input. Retain the original and use a verified local copy."
    )


class MetadataBudget:
    """Bound library metadata allocations before the underlying read."""

    def __init__(self, raw, size, maximum_read, maximum_total):
        self.maximum_read = maximum_read
        self.maximum_total = maximum_total
        self.raw = raw
        self.size = size
        self.metadata = True
        self.read_bytes = 0

    def read(self, size=-1):
        if self.metadata:
            if size < 0:
                size = max(0, self.size - self.raw.tell())
            check(
                size <= min(self.maximum_read, self.maximum_total - self.read_bytes),
                "Archive metadata read exceeds the configured inspection budget",
            )
        data = self.raw.read(size)
        if self.metadata:
            self.read_bytes += len(data)
        return data

    def seek(self, *args):
        return self.raw.seek(*args)

    def tell(self):
        return self.raw.tell()

    def seekable(self):
        return self.raw.seekable()


def payload_member_limit(codec):
    if codec in SEVEN_METHODS:
        return min(MAX_MEMBERS, MAX_SEVEN_MEMBERS)
    return min(MAX_MEMBERS, MAX_ZIP_MEMBERS) if codec in ZIP_METHODS else MAX_MEMBERS


def zip_time(ns):
    """The ZIP header has two-second UTC precision. Manifest nanoseconds are authoritative."""
    stamp = datetime(1970, 1, 1) + timedelta(seconds=ns // 1_000_000_000)
    stamp = max(datetime(1980, 1, 1), min(datetime(2107, 12, 31, 23, 59, 58), stamp))
    return stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second & ~1


class _SevenHeader:
    """Read only the non-solid, one-coder profile of the 7-Zip 7zFormat specification."""

    def __init__(self, raw, length):
        raw.seek(0)
        start = raw.read(32)
        check(
            len(start) == 32 and start[:8] == SEVEN_SIGNATURE, "Unsupported 7z signature or version"
        )
        crc, offset, size, expected = struct.unpack_from("<IQQI", start, 8)
        check(binascii.crc32(start[12:]) == crc, "7z start header checksum mismatch")
        check(
            0 < size <= MAX_SEVEN_HEADER and 32 + offset + size == length,
            "Invalid 7z header extent or trailing data",
        )
        self.packed = offset
        raw.seek(32 + offset)
        self.data = raw.read(size)
        check(
            len(self.data) == size and binascii.crc32(self.data) == expected,
            "7z header checksum mismatch",
        )
        self.pos = 0
        self.raw = raw

    def unpack_header(self):
        """One local LZMA1 metadata stream, with declared extent, properties and CRC."""
        self.expect(b"\x17\x06")
        offset = self.uint()
        self.expect(b"\x01\x09")
        length = self.uint()
        check(
            0 < length <= MAX_SEVEN_HEADER and offset + length == self.packed,
            "Invalid encoded 7z header extent",
        )
        self.expect(b"\0\x07\x0b\x01\0\x01\x23\x03\x01\x01\x05\x5d")
        dictionary = int.from_bytes(self.take(4), "little")
        check(4096 <= dictionary <= 8 * 1024**2, "Unsupported 7z header dictionary")
        self.expect(b"\x0c")
        size = self.uint()
        check(0 < size <= MAX_SEVEN_HEADER, "Oversized decoded 7z header")
        self.expect(b"\x0a\x01")
        crc = int.from_bytes(self.take(4), "little")
        self.expect(b"\0\0")
        check(self.pos == len(self.data), "Trailing encoded 7z header fields")
        self.raw.seek(32 + offset)
        data = self.raw.read(length)
        check(len(data) == length, "Short encoded 7z header")
        module = wrapper_module("xz")
        try:
            decoder = module.LZMADecompressor(
                format=module.FORMAT_RAW,
                filters=[dict(id=module.FILTER_LZMA1, dict_size=dictionary, lc=3, lp=0, pb=2)],
            )
            # 7-Zip can omit the LZMA1 end marker. Decode only the declared
            # bytes and require the separate folder CRC and full header parse.
            header = decoder.decompress(data, max_length=size)
        except module.LZMAError as exc:
            raise RecoveryError("Invalid encoded 7z header") from exc
        check(
            len(header) == size and not decoder.unused_data and binascii.crc32(header) == crc,
            "Decoded 7z header checksum mismatch",
        )
        self.data, self.pos, self.packed = header, 0, offset

    def take(self, size):
        first = self.pos
        self.pos += size
        check(self.pos <= len(self.data), "Truncated 7z header")
        return self.data[first : self.pos]

    def expect(self, tag):
        check(self.take(len(tag)) == tag, "Unsupported 7z layout or property")

    def byte(self):
        return self.take(1)[0]

    def uint(self):
        first = self.byte()
        value = 0
        for i in range(8):
            bit = 128 >> i
            if not first & bit:
                return value | ((first & (bit - 1)) << (8 * i))
            value |= self.byte() << (8 * i)
        return value

    def streams(self, codec, limit):
        self.expect(b"\x06")
        check(self.uint() == 0, "Unexpected 7z pack offset")
        count = self.uint()
        check(0 < count <= limit, "Invalid 7z stream count")
        self.expect(b"\x09")
        packed = array("Q", (self.uint() for _ in range(count)))
        check(all(packed) and sum(packed) == self.packed, "Invalid 7z packed lengths")
        self.expect(b"\x00\x07\x0b")
        check(self.uint() == count and self.byte() == 0, "Invalid 7z folder table")
        dictionaries = array("I")
        for _ in range(count):
            check(self.uint() == 1, "Unsupported 7z coder chain")
            coder = self.take(2)
            if coder == b"\x01\x00":
                method, dictionary = "7z-copy", 0
            else:
                check(coder == b"\x21\x21" and self.uint() == 1, "Unsupported 7z coder")
                prop = self.byte()
                check(prop <= 28, "7z dictionary exceeds 64 MiB")
                method = "7z-lzma2"
                dictionary = (2 | (prop & 1)) << (11 + (prop >> 1))
            check(codec is None or codec == method, "7z method differs from receipt")
            dictionaries.append(dictionary)
        self.expect(b"\x0c")
        sizes = array("Q", (self.uint() for _ in range(count)))
        check(all(sizes) and sum(sizes) <= MAX_BYTES, "Invalid 7z expanded lengths")
        # One independent stream and one CRC per file. Reject solid streams,
        # external tables, additional filters and undeclared compressed headers.
        self.expect(b"\x00\x08\x0a\x01")
        checksums = (crc for (crc,) in struct.iter_unpack("<I", self.take(4 * count)))
        self.expect(b"\x00\x00")
        return count, zip(packed, sizes, dictionaries, checksums)

    def bits(self, count):
        check(self.uint() == (count + 7) // 8, "Invalid 7z bit vector length")
        data = self.take((count + 7) // 8)
        check(not data[-1] & ((1 << (-count % 8)) - 1), "Invalid 7z padding bits")
        return bytearray(bool(data[i // 8] & (128 >> (i % 8))) for i in range(count))

    def properties(self, count):
        fields = {}
        tag = self.byte()
        while tag:
            length = self.uint()
            if tag == 25:
                check(length <= 16 and not any(self.take(length)), "Invalid 7z property padding")
            else:
                check(tag in (18, 19, 20, 21) and tag not in fields, "Unsupported 7z file property")
                width = 4 if tag == 21 else 8
                check(length == 2 + count * width, "Invalid 7z file property length")
                self.expect(b"\x01\0")
                fields[tag] = self.take(count * width)
            tag = self.byte()
        return fields

    def entries(self, codec, limit):
        if codec is None and self.data[:1] == b"\x17":
            self.unpack_header()
        self.expect(b"\x01")
        tag = self.byte()
        stream_count, streams = 0, iter(())
        if tag == 4:
            stream_count, streams = self.streams(codec, limit)
            tag = self.byte()
        check(tag == 5 and (stream_count or not self.packed), "Missing 7z files table")
        count = self.uint()
        check(0 < count <= limit, "Invalid 7z member count")
        tag = self.byte()
        empty = bytearray(count)
        directories = bytearray(count)
        if tag == 14:
            empty = self.bits(count)
            check(any(empty), "Invalid 7z empty stream flags")
            tag = self.byte()
            if tag == 15:
                files = iter(self.bits(sum(empty)))
                tag = self.byte()
                directories = bytearray(blank and not next(files) for blank in empty)
            else:
                directories = empty
            check(
                codec is None or not any(directories), "Unexpected 7z directory in sealed package"
            )
        check(count - sum(empty) == stream_count, "7z file and stream counts differ")
        if tag == 25:
            padding = self.uint()
            check(padding <= 16 and not any(self.take(padding)), "Invalid 7z header padding")
            tag = self.byte()
        check(tag == 17, "Missing inline 7z names")
        length = self.uint()
        check(length >= 3 and length % 2 and self.byte() == 0, "Invalid 7z name property")
        names = self.take(length - 1)
        fields = self.properties(count)
        check(not fields or codec is None, "Unexpected metadata in sealed 7z package")
        check(not any(directories) or 21 in fields, "Undeclared 7z directory")
        self.expect(b"\0")
        check(self.pos == len(self.data), "Trailing 7z header fields")
        # Validate every name, attribute and stream before exposing the
        # first file. Keep fixed-width locations instead of decoded records.
        self.data = b""
        entries = _SevenEntries(names, fields)
        seen = set()
        offset, start = 32, 0
        for index, blank in enumerate(empty):
            end = names.find(b"\0\0", start)
            while end >= 0 and end % 2:
                # An ASCII high byte followed by a zero low byte crosses a
                # UTF-16 code-unit boundary and is not a terminator.
                end = names.find(b"\0\0", end + 1)
            check(end >= 0, "Invalid 7z name count")
            encoded = names[start:end]
            try:
                parts(encoded.decode("utf-16-le"))
            except UnicodeError as exc:
                raise RecoveryError("Invalid 7z filename encoding") from exc
            check(encoded not in seen, "Duplicate 7z member")
            seen.add(encoded)
            folder = bool(directories[index])
            if 21 in fields:
                attrs = struct.unpack_from("<I", fields[21], 4 * index)[0]
                check(
                    not attrs & 0x400 and bool(attrs & 0x10) == folder,
                    "Inconsistent or reparse 7z member",
                )
                if attrs & 0x8000:
                    check(
                        stat.S_IFMT(attrs >> 16) == (stat.S_IFDIR if folder else stat.S_IFREG),
                        "Unsupported 7z object type",
                    )
            packed, size, dictionary, crc = (0, 0, 0, 0) if blank else next(streams)
            check(dictionary or packed == size, "Invalid 7z Copy length")
            entries.append(start, end, offset, packed, size, dictionary, crc, folder)
            offset += packed
            start = end + 2
        check(start == len(names), "Invalid 7z name count")
        return entries


class _SevenEntries(Sequence):
    """Random access to a checked header without retaining per-member dictionaries."""

    _record = struct.Struct("<IIQQQII?")

    def __init__(self, names, fields):
        self.names, self.fields = names, fields
        self.records = bytearray()
        self.logical_bytes = 0

    def append(self, start, end, offset, packed, size, dictionary, crc, folder):
        self.records.extend(
            self._record.pack(start, end, offset, packed, size, dictionary, crc, folder)
        )
        self.logical_bytes += size

    def __len__(self):
        return len(self.records) // self._record.size

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        start, end, offset, packed, size, dictionary, crc, folder = self._record.unpack_from(
            self.records, index * self._record.size
        )
        metadata = {}
        for tag, label in (
            (18, "created_filetime"),
            (19, "accessed_filetime"),
            (20, "modified_filetime"),
        ):
            if tag in self.fields:
                metadata[label] = str(struct.unpack_from("<Q", self.fields[tag], 8 * index)[0])
        if 21 in self.fields:
            metadata["attributes"] = struct.unpack_from("<I", self.fields[21], 4 * index)[0]
        return dict(
            name=self.names[start:end].decode("utf-16-le"),
            directory=folder,
            metadata=metadata,
            offset=offset,
            packed=packed,
            size=size,
            method="7z-lzma2" if dictionary else "7z-copy" if packed else None,
            dictionary=dictionary,
            crc=crc,
        )


class _SevenMember:
    """A bounded reader. Never return more than the declared logical length."""

    def __init__(self, raw, info):
        self.raw = raw
        raw.seek(info["offset"])
        self.packed = info["packed"]
        self.remaining = info["size"]
        self.crc = 0
        self.expected = info["crc"]
        self.decoder = None
        if info["method"] == "7z-lzma2":
            self.module = wrapper_module("xz")
            self.decoder = self.module.LZMADecompressor(
                format=self.module.FORMAT_RAW,
                filters=[dict(id=self.module.FILTER_LZMA2, dict_size=info["dictionary"])],
            )

    def read(self, size):
        check(0 < size <= CHUNK + 1, "Invalid 7z read size")
        out = bytearray()
        while len(out) < size:
            if self.decoder is None:
                if not self.packed:
                    break
                piece = self.raw.read(min(size - len(out), self.packed))
                check(piece, "Truncated 7z Copy member")
                self.packed -= len(piece)
            else:
                if self.decoder.eof:
                    check(
                        not self.packed and not self.decoder.unused_data,
                        "Unexpected data after 7z LZMA2 member",
                    )
                    break
                chunk = b""
                if self.decoder.needs_input:
                    chunk = self.raw.read(min(65536, self.packed))
                    check(chunk, "Truncated 7z LZMA2 member")
                    self.packed -= len(chunk)
                try:
                    piece = self.decoder.decompress(
                        chunk, max_length=min(size - len(out), self.remaining + 1)
                    )
                except self.module.LZMAError as exc:
                    raise RecoveryError("Invalid 7z LZMA2 data") from exc
            self.remaining -= len(piece)
            check(self.remaining >= 0, "7z member exceeds declared size")
            self.crc = binascii.crc32(piece, self.crc)
            out.extend(piece)
        if len(out) < size:
            check(
                not self.remaining and self.crc == self.expected, "7z member size or CRC mismatch"
            )
        return bytes(out)


class SevenArchive(contextlib.AbstractContextManager):
    """Caller owns the seekable source. Each open selects a single independent stream."""

    def __init__(self, raw, length, codec=None, limit=MAX_SEVEN_MEMBERS):
        self.raw = raw
        require_seekable(raw)
        self._entries = _SevenHeader(raw, length).entries(codec, min(limit, MAX_SEVEN_MEMBERS))

    def __exit__(self, *args):
        pass

    def infolist(self):
        return self._entries

    def open(self, info):
        check(not info["directory"], "Cannot decode a 7z directory as a file")
        return contextlib.nullcontext(_SevenMember(self.raw, info))


def _seven_rows(artifact, receipt, expected):
    with artifact.open("rb") as raw:
        archive = SevenArchive(
            raw, receipt["artifact_bytes"], receipt["codec"], receipt["member_count"]
        )
        entries = archive.infolist()
        check(
            len(entries) == receipt["member_count"]
            and entries.logical_bytes == receipt["logical_bytes"],
            "7z receipt totals differ",
        )
        for entry in entries:
            row = next(expected, None)
            check(
                row
                and row["kind"] == "file"
                and row["name"] == entry["name"]
                and row["size"] == entry["size"],
                "7z manifest sequence or size differs",
            )
            with archive.open(entry) as stream:
                yield row, stream
        check(next(expected, None) is None, "Missing 7z manifest members")


# The generated ZIP profile is seekable, single-disk and in manifest order.
# Ordinary imports may have a different layout and use the general ZIP reader.
_ZIP_END = struct.Struct("<4s4H2IH")
_ZIP_LOCATOR = struct.Struct("<4sIQI")
_ZIP_END64 = struct.Struct("<4sQ2H2I4Q")
_ZIP_ENTRY = struct.Struct("<4s6H3I5H2I")


def _zip_record(source, pos, layout, signature):
    check(pos >= 0, "Truncated ZIP end record")
    source.seek(pos)
    data = source.read(layout.size)
    check(len(data) == layout.size and data[:4] == signature, "Invalid ZIP end record")
    return layout.unpack(data)


def _zip_directory(source):
    require_seekable(source)
    end = source.size - _ZIP_END.size
    _, disk, first, here, total, size, offset, comment = _zip_record(
        source, end, _ZIP_END, b"PK\x05\x06"
    )
    check(not (disk or first or comment) and here == total, "Invalid ZIP disk, count or comment")
    if offset + size != end:
        # A writer may use ZIP64 before the 32-bit fields saturate. Cross-check
        # both end records, including the 65,535 vs 65,536 entry boundary.
        locator = end - _ZIP_LOCATOR.size
        _, disk, pos, disks = _zip_record(source, locator, _ZIP_LOCATOR, b"PK\x06\x07")
        check(
            disk == 0 and disks == 1 and pos + _ZIP_END64.size == locator, "Invalid ZIP64 locator"
        )
        _, length, _, _, disk, first, here, count, length64, offset64 = _zip_record(
            source, pos, _ZIP_END64, b"PK\x06\x06"
        )
        check(
            length == 44
            and not (disk or first)
            and here == count
            and (total, size, offset)
            == (min(count, 0xFFFF), min(length64, 0xFFFFFFFF), min(offset64, 0xFFFFFFFF))
            and offset64 + length64 == pos,
            "Inconsistent ZIP64 end records",
        )
        total, size, offset = count, length64, offset64
    check(
        0 < total <= MAX_ZIP_MEMBERS and size >= total * _ZIP_ENTRY.size, "Invalid ZIP entry count"
    )
    source.seek(offset)
    directory = source.read(size)
    check(len(directory) == size, "Truncated ZIP central directory")
    return offset, total, directory


def _zip_sizes(extra, size, packed, offset):
    fields = [size, packed, offset]
    extended = [i for i, value in enumerate(fields) if value == 0xFFFFFFFF]
    pos = 0
    while pos < len(extra):
        check(pos + 4 <= len(extra), "Truncated ZIP extension")
        tag, length = struct.unpack_from("<HH", extra, pos)
        pos += 4
        check(pos + length <= len(extra), "Invalid ZIP extension length")
        if tag == 1:
            check(extended and length == 8 * len(extended), "Invalid ZIP64 entry sizes or offset")
            for i, field in enumerate(extended):
                fields[field] = struct.unpack_from("<Q", extra, pos + 8 * i)[0]
            extended.clear()
        pos += length
    check(not extended, "Missing ZIP64 entry sizes or offset")
    return fields


class _PackageZip(zipfile.ZipFile):
    """Keep central bytes once. Let ZipFile.open check and decode each local member.

    Override the standard library's eager index hook. No name map, sort or
    retained ZipInfo instances are needed for a sequential manifest.
    """

    def _RealGetContents(self):
        self.start_dir, self.count, self.directory = _zip_directory(self.fp)

    def entries(self):
        data = self.directory
        pos = 0
        for _ in range(self.count):
            check(pos + _ZIP_ENTRY.size <= len(data), "Truncated ZIP entry")
            (
                sig,
                made,
                needed,
                flags,
                method,
                time,
                date,
                crc,
                packed,
                size,
                names,
                extras,
                comment,
                disk,
                _,
                attributes,
                offset,
            ) = _ZIP_ENTRY.unpack_from(data, pos)
            pos += _ZIP_ENTRY.size
            end = pos + names + extras
            check(
                sig == b"PK\x01\x02"
                and end <= len(data)
                and not (disk or comment)
                and needed <= 45
                and not (flags & ~0x800),
                "Invalid ZIP entry header",
            )
            try:
                name = data[pos : pos + names].decode("utf-8" if flags & 0x800 else "cp437")
            except UnicodeError as exc:
                raise RecoveryError("Invalid ZIP member name encoding") from exc
            stamp = (
                1980 + (date >> 9),
                (date >> 5) & 15,
                date & 31,
                time >> 11,
                (time >> 5) & 63,
                2 * (time & 31),
            )
            info = zipfile.ZipInfo(name, stamp)
            info.extra = data[pos + names : end]
            info.file_size, info.compress_size, info.header_offset = _zip_sizes(
                info.extra, size, packed, offset
            )
            info.create_system = made >> 8
            info.external_attr = attributes
            info.flag_bits = flags
            info.compress_type = method
            info.CRC = crc
            yield info
            pos = end
        check(pos == len(data), "Extra ZIP central directory data")


def _zip_rows(artifact, receipt, expected):
    with artifact.open("rb") as raw:
        source = MetadataBudget(
            raw, receipt["artifact_bytes"], MAX_ZIP_CENTRAL, MAX_ZIP_CENTRAL + 131072
        )
        try:
            with _PackageZip(source) as archive:
                source.metadata = False
                check(
                    archive.count == receipt["member_count"],
                    "ZIP entry count or comment differs",
                )
                entries = archive.entries()
                entry = next(entries)
                check(entry.header_offset == 0, "Invalid first ZIP offset")
                while entry is not None:
                    following = next(entries, None)
                    boundary = following.header_offset if following else archive.start_dir
                    row = next(expected, None)
                    check(row is not None and row["kind"] == "file", "Unexpected ZIP member")
                    check(
                        entry.orig_filename == entry.filename == row["name"],
                        "ZIP member sequence differs",
                    )
                    check(
                        entry.compress_type == ZIP_METHODS[receipt["codec"]]
                        and not entry.is_dir()
                        and entry.create_system == 3
                        and entry.external_attr == (stat.S_IFREG | row["mode"]) << 16
                        and entry.date_time == zip_time(row["mtime_ns"])
                        and entry.file_size == row["size"],
                        "ZIP method or metadata differs: " + row["name"],
                    )
                    with archive.open(entry) as stream:
                        # open() leaves the cursor at the start of the compressed
                        # bytes. No data descriptors or intervening gaps are legal.
                        check(
                            source.tell() + entry.compress_size == boundary <= archive.start_dir,
                            "ZIP members overlap or are out of order",
                        )
                        yield row, stream
                    entry = following
                check(next(expected, None) is None, "ZIP archive is missing manifest members")
        except zipfile.BadZipFile as exc:
            raise RecoveryError("Invalid ZIP structure: " + str(exc)) from exc


def _payload_rows(artifact, r, expected, profile, progress):
    if r["codec"] in SEVEN_METHODS:
        yield from _seven_rows(artifact, r, expected)
        return
    if r["codec"] in ZIP_METHODS:
        yield from _zip_rows(artifact, r, expected)
        return
    with decoded(artifact, r["codec"], r["tar_bytes"]) as raw:
        tar_format = r.get("tar_format", "pax")
        reader = {"pax": LimitedTarInfo, "ustar": UstarPayloadInfo, "gnu": GnuPayloadInfo}[
            tar_format
        ]
        with tarfile.open(
            fileobj=raw, mode="r|", tarinfo=reader, bufsize=CHUNK, encoding="utf-8"
        ) as tar:
            # Prevent tarfile from retaining millions of previously read TarInfo objects.
            for entry in tar:
                tar.members.clear()
                row = next(expected, None)
                check(row is not None, "Unexpected extra TAR member")
                name = entry.name.rstrip("/") if entry.isdir() else entry.name
                check(name == row["name"], "TAR/member sequence differs: " + repr(name))
                parts(name)
                check(
                    (entry.isfile() and row["kind"] == "file")
                    or (entry.isdir() and row["kind"] == "directory"),
                    "Link or unsupported TAR object",
                )
                check(entry.size == row["size"], "TAR member length differs")
                check(not entry.issparse(), "Sparse TAR members are not part of this profile")
                validate_member_metadata(entry, row, profile, tar_format)
                if entry.isdir():
                    yield row, None
                else:
                    with tar.extractfile(entry) as stream:
                        yield row, stream
            check(next(expected, None) is None, "TAR archive is missing manifest members")
            validate_tar_trailer(tar, r["tar_bytes"], progress)


@contextlib.contextmanager
def _reader_scope(reader):
    """Release the reader before a retained exception can keep its file open."""
    try:
        yield reader
    except BaseException:
        # Keep the actual decode, cancellation or write error as the primary failure.
        with contextlib.suppress(Exception):
            reader.close()
        raise
    else:
        reader.close()


@contextlib.contextmanager
def decoded_members(artifact, manifest, receipt, progress):
    """Yield checked headers and bounded member readers. Caller checks content hashes."""
    profile = receipt.get("preservation", BASE_PROFILE)
    with _reader_scope(manifest_rows(manifest)) as expected, _reader_scope(
        _payload_rows(artifact, receipt, expected, profile, progress)
    ) as payload:
        yield payload


def verify_package(
    root,
    reference,
    progress=None,
    output=None,
    permissions=False,
    check_hash=True,
    discard_xattrs=False,
    _metadata_application=None,
    _transactional_work=None,
    _defer_directory_xattrs=False,
    _restored_files=None,
    _relative=None,
    _selection=None,
    native_metadata="native",
):
    if _transactional_work is not None:
        _transactional_work = no_links(Path(_transactional_work))
        check(
            output is not None and _transactional_work.is_dir(),
            "Transactional restore requires an owned working directory",
        )
    r, artifact, manifest = validate_receipt(root, reference, progress, hash_payload=check_hash)
    count = done = 0
    profile = r.get("preservation", BASE_PROFILE)
    if _relative:
        check(
            profile == BASE_PROFILE and _restored_files is not None and _transactional_work is None,
            "Relative restore requires an ordinary new set with readback",
        )
    native_policy_check(native_metadata, (profile,), output=output is not None)
    if output is not None and profile == APPLE_PROFILE and native_metadata == "native":
        native_policy_check(
            native_metadata, (profile,), output=True, filesystem=filesystem_facts(output)
        )
    xattrs_count = excluded_xattrs = selected_count = selected_bytes = 0
    own_metadata_report = output is not None and _metadata_application is None
    if own_metadata_report:
        _metadata_application = MetadataApplication(permissions)
    with _reader_scope(NativeStreamReader(root, r, progress)) as native_reader, decoded_members(
        artifact, manifest, r, progress
    ) as payload:
        for row, source in payload:
            name = row["name"]
            if profile == XATTR_PROFILE:
                xattrs_count += len(row["xattrs"])
                excluded_xattrs += len(row["xattr_excluded"])
            count += 1
            selected = _selection is None or _selection.includes(row)
            if selected:
                selected_count += 1
                selected_bytes += row["size"]
            dst = output.joinpath(*parts(name)) if output and selected else None
            if row["kind"] == "directory":
                if dst and _relative:
                    # Precreated and checked by prepare_destination_directories.
                    with _relative.directory(name):
                        pass
                elif dst:
                    dst.mkdir(parents=True, exist_ok=True)
                    no_links(dst)
                    if (
                        profile == XATTR_PROFILE
                        and not discard_xattrs
                        and not _defer_directory_xattrs
                    ):
                        apply_xattrs(dst, row["xattrs"])
                restore_native_member(
                    dst,
                    row,
                    output,
                    native_reader,
                    native_metadata,
                    progress,
                    _transactional_work,
                )
                if dst and _restored_files is not None and profile in NATIVE_PROFILES:
                    _restored_files.execute(
                        "INSERT INTO restored_native VALUES (?,?)",
                        (name, canonical(row).decode("ascii")),
                    )
                continue
            sink = None
            temporary = None
            try:
                if dst and _relative:
                    sink = _relative.create_file(name)
                elif dst:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    no_links(dst.parent)
                    if _transactional_work is not None and dst.exists():
                        no_links(dst)
                        actual = dst.stat()
                        check(
                            stat.S_ISREG(actual.st_mode)
                            and actual.st_nlink == 1
                            and actual.st_size == row["size"],
                            "Existing owned restore member differs: " + name,
                        )
                        check(
                            file_hash(dst, progress, "Check restored member") == row["sha256"],
                            "Existing owned restore member checksum differs: " + name,
                        )
                    elif _transactional_work is not None:
                        check(
                            room_for_member(_transactional_work, row["size"]),
                            "Insufficient space for the next expanded file",
                        )
                        temporary = _transactional_work / (
                            "member-" + uuid.uuid4().hex + ".partial"
                        )
                        sink = temporary.open("xb")
                    else:
                        sink = dst.open("xb")
                h = hashlib.sha256()
                length = 0
                for block in transfer_blocks(source):
                    h.update(block)
                    length += len(block)
                    done += len(block)
                    if sink:
                        sink.write(block)
                    pulse(
                        progress,
                        "Restore" if dst else "Decode verify",
                        done,
                        r["logical_bytes"],
                        name,
                    )
                check(
                    length == row["size"] and h.hexdigest() == row["sha256"],
                    "Member content checksum mismatch: " + name,
                )
                if sink:
                    sink.flush()
                    written = temporary if temporary is not None else dst
                    restore_native_member(
                        written,
                        row,
                        output,
                        native_reader,
                        native_metadata,
                        progress,
                        _transactional_work,
                    )
                    if profile == XATTR_PROFILE and not discard_xattrs:
                        apply_xattrs(written, row["xattrs"])
                    if _restored_files is None:
                        if permissions:
                            os.chmod(written, row["mode"] & 0o777)
                        os.utime(written, ns=(row["mtime_ns"], row["mtime_ns"]))
                        _metadata_application.observe(
                            os.fstat(sink.fileno()), name, "file", row["mtime_ns"], row["mode"]
                        )
                    os.fsync(sink.fileno())
                    if _restored_files is not None:
                        written_stat = os.fstat(sink.fileno())
                        _restored_files.execute(
                            "INSERT INTO restored_files VALUES (?,?,?,?,?,?,?)",
                            (
                                name,
                                str(written_stat.st_dev),
                                str(written_stat.st_ino),
                                row["size"],
                                row["sha256"],
                                row["mtime_ns"],
                                row["mode"],
                            ),
                        )
                    if temporary is not None:
                        sink.close()
                        sink = None
                        publish_new(temporary, dst)
                        sync_directory(dst.parent)
                else:
                    restore_native_member(
                        dst,
                        row,
                        output,
                        native_reader,
                        native_metadata,
                        progress,
                        _transactional_work,
                        existing_file=dst is not None,
                    )
                if dst and _restored_files is not None and profile in NATIVE_PROFILES:
                    _restored_files.execute(
                        "INSERT INTO restored_native VALUES (?,?)",
                        (name, canonical(row).decode("ascii")),
                    )
            finally:
                if sink:
                    sink.close()
        native_reader.finish()
    check(
        count == r["member_count"] and done == r["logical_bytes"], "Verified member totals differ"
    )
    result = {
        "package_id": r["package_id"],
        "artifact_sha256": r["artifact_sha256"],
        "members": count,
        "logical_bytes": done,
        "state": "CONTENTS_VERIFIED",
        "preservation": profile,
        "native_metadata": {
            "state": "NOT_REQUESTED"
            if profile not in NATIVE_PROFILES
            else "VERIFIED"
            if output is None
            else "NATIVE_VERIFIED"
            if native_metadata == "native"
            else "PORTABLE_EXPORTED"
            if native_metadata == "portable"
            else "DISCARDED",
            "policy": native_metadata
            if output is not None and profile in NATIVE_PROFILES
            else None,
            "streams": native_reader.members,
            "stream_bytes": native_reader.done,
            "attributes": native_reader.attributes,
            "excluded_other_attributes": native_reader.excluded,
        },
        "user_xattrs": {
            "state": "DISCARDED"
            if output and discard_xattrs and profile == XATTR_PROFILE
            else "RESTORED"
            if output and profile == XATTR_PROFILE
            else "VERIFIED"
            if profile == XATTR_PROFILE
            else "NOT_REQUESTED",
            "attributes": xattrs_count,
            "excluded_other_attributes": excluded_xattrs,
        },
        "parity": sidecar_status(root, r, progress),
    }
    if _selection:
        result["selected_members"] = selected_count
        result["selected_logical_bytes"] = selected_bytes
        # Profile counters describe the complete decoded package.
        for key in ("native_metadata", "user_xattrs"):
            if result[key]["state"] != "NOT_REQUESTED":
                result[key]["state"] = "VERIFIED"
                result[key]["scope"] = "PACKAGE_CONTENTS"
    if own_metadata_report:
        result["metadata_application"] = _metadata_application.result()
    return result


def readback_restored_files(
    output, db, total, progress, permissions, metadata_application, *, relative=None
):
    """Reopen written bytes independently, with bounded handles and identity checks.

    The private tree has not received restrictive modes yet. Read each file
    before applying its final metadata, retaining its handle through that step.
    A legitimate mode-000 member therefore remains restorable. The handle permits the
    metadata durability flush on Windows, where a read-only handle is inadequate.
    """
    done = count = 0
    for name, device, inode, size, expected, mtime, mode in db.execute(
        "SELECT path,device,inode,size,sha256,mtime_ns,mode FROM restored_files ORDER BY path"
    ):
        pulse(progress, "Read back restored files", done, total, name)
        target = None if relative else no_links(output.joinpath(*parts(name)))

        def current_stat():
            return relative.file_stat(name) if relative else no_links(target).stat()

        def matches(value):
            return (
                stat.S_ISREG(value.st_mode)
                and value.st_nlink == 1
                and str(value.st_dev) == device
                and str(value.st_ino) == inode
                and value.st_size == size
            )

        check(matches(current_stat()), "Restored file identity or length changed: " + name)
        with relative.reopen(name) if relative else target.open("r+b") as stream:
            check(matches(os.fstat(stream.fileno())), "Restored file identity changed: " + name)
            before = os.fstat(stream.fileno())
            check(matches(before), "Restored file identity or length changed: " + name)
            h = hashlib.sha256()
            length = 0
            for block in transfer_blocks(stream):
                length += len(block)
                check(length <= size, "Restored file grew during readback: " + name)
                h.update(block)
                done += len(block)
                pulse(progress, "Read back restored files", done, total, name)
            after = os.fstat(stream.fileno())
            check(
                matches(after)
                and before.st_mtime_ns == after.st_mtime_ns
                and before.st_ctime_ns == after.st_ctime_ns,
                "Restored file changed during readback: " + name,
            )
            check(
                length == size and h.hexdigest() == expected,
                "Restored file checksum mismatch: " + name,
            )
            check(matches(current_stat()), "Restored file identity changed: " + name)
            if relative:
                if permissions:
                    os.fchmod(stream.fileno(), mode & 0o777)
                os.utime(stream.fileno(), ns=(mtime, mtime))
            else:
                if permissions:
                    os.chmod(target, mode & 0o777)
                os.utime(target, ns=(mtime, mtime))
            os.fsync(stream.fileno())
            final = os.fstat(stream.fileno())
            check(matches(final), "Restored file identity or length changed: " + name)
            check(matches(current_stat()), "Restored file identity changed: " + name)
            metadata_application.observe(final, name, "file", mtime, mode)
        count += 1
    check(done == total, "Restored output readback totals differ")
    return {"state": "DESTINATION_READBACK_VERIFIED", "files": count, "logical_bytes": done}


def run(
    root,
    output=None,
    packages=None,
    progress=None,
    permissions=False,
    discard_xattrs=False,
    native_metadata="native",
    *,
    member_paths=None,
    _summary=False,
    _pending_copy=None,
    _output_parent_identity=None,
    _max_file_bytes=None,
    write_approval=None,
    expect_catalogue_sha256=None,
):
    check(
        not _summary or (output is None and packages is None),
        "A compact readback requires verification of all available packages",
    )
    check(
        _pending_copy is None or output is None,
        "Pending-copy verification cannot restore unpublished output",
    )
    output = no_links(Path(output), missing=True) if output is not None else None
    selection = MemberSelection(member_paths) if member_paths is not None else None
    check(not selection or output is not None, "Member selection needs a restore destination")
    parent_identity = None
    destination_filesystem = None
    maximum_file = None
    storage_check = None
    metadata_application = MetadataApplication(permissions) if output is not None else None
    destination_readback = {"state": "NOT_REQUESTED"}
    destination_names = capacity = None
    relative = None

    def destination_identity(path):
        return directory_identity(path)

    def check_parent():
        check(
            destination_identity(output.parent) == parent_identity,
            "Restore destination parent changed; retained partial output must be reviewed",
        )

    if output:
        consent = write_review(root, output, member_paths=member_paths)
        check(
            isinstance(write_approval, str) and write_approval == consent["approval"],
            "Restore writes require the current explicit destination approval",
        )
        check(not output.exists(), "Restore destination must not already exist")
        check(output.parent.is_dir(), "Restore parent directory must exist")
        parent_identity = destination_identity(output.parent)
        check(
            _output_parent_identity is None or parent_identity == _output_parent_identity,
            "Restore destination parent differs from the approved identity",
        )
        destination_filesystem = filesystem_facts(output.parent)
        check(
            destination_filesystem["read_only"] is not True,
            "Restore destination volume is read-only",
        )
        check(
            "ltfs" not in str(destination_filesystem["driver"]).lower(),
            "Restore into an ordinary disk directory, not a mounted LTFS volume",
        )
        check(
            _max_file_bytes is None or (type(_max_file_bytes) is int and _max_file_bytes >= 0),
            "Invalid restore file-size limit",
        )
        limits = [
            value
            for value in (_max_file_bytes, destination_filesystem["max_file_bytes"])
            if value is not None
        ]
        maximum_file = min(limits) if limits else None
    root, kit, refs = inspect_kit(root, packages, progress, _pending_copy=_pending_copy)
    check_catalogue(kit, expect_catalogue_sha256)
    index = kit["index"]
    if output:
        check(
            kit["catalogue_sha256"] == consent["catalogue_sha256"]
            and kit["archive_identity"] == consent["archive_identity"],
            "Archive catalogue changed after approval",
        )
    native_policy_check(
        native_metadata,
        (index.get("preservation", BASE_PROFILE),),
        output=output is not None,
        filesystem=destination_filesystem,
    )
    if output:
        check(
            paths_disjoint(root, output),
            "Restore destination overlaps archive set",
        )
    partial = None
    with temporary_database("ap20-recovery-") as db:
        try:
            allocation = RestoreAllocation(output, native_metadata) if output else None
            profiles, total, members = prepare_paths(
                root, refs, db, progress, allocation=allocation, selection=selection
            )
            native_requirements = None
            if output:
                native_requirements, budget = restore_budget(db, allocation, progress)
                destination_names = check_destination_paths(
                    db,
                    destination_filesystem,
                    output,
                    progress,
                    portable_native=native_metadata == "portable"
                    and native_requirements["members"] > 0,
                    alternate_outputs=(output.with_name("." + output.name + ".partial-00000000"),),
                    member_profiles=profiles,
                )
                # Data and native streams are distinct objects per receipt.
                check(total <= MAX_SELECTION_BYTES, "Selected output exceeds the catalogue")
                db.execute(
                    "CREATE TABLE restored_files(path TEXT PRIMARY KEY,device TEXT,inode TEXT,"
                    "size INTEGER,sha256 TEXT,mtime_ns INTEGER,mode INTEGER)"
                )
                db.execute(
                    "CREATE TABLE restored_native(path TEXT PRIMARY KEY,row_json TEXT NOT NULL)"
                )
                check_parent()
                largest = budget["largest_file_bytes"]
                check(
                    maximum_file is None or largest <= maximum_file,
                    "An expanded file exceeds the restore filesystem's per-file limit; choose a capable destination",
                )
                capacity = restore_space(budget, output.parent)
                check(
                    capacity["capacity_ready"],
                    "Insufficient restore space for expanded logical and native metadata bytes",
                )
                storage_check = probe_storage(
                    output.parent,
                    "restore",
                    progress,
                    native_profiles=(index.get("preservation", BASE_PROFILE),),
                    native_policy=native_metadata,
                )
                check_parent()
                capacity = restore_space(budget, output.parent)
                check(capacity["capacity_ready"], "Insufficient restore space after storage checks")
                partial = output.with_name("." + output.name + ".partial-" + uuid.uuid4().hex[:8])
                partial.mkdir(mode=0o700)
                partial_identity = destination_identity(partial)
                if destination_names["component_relative"]:
                    relative = RelativeRestore(partial, partial_identity, db)
                prepare_destination_directories(partial, db, progress, relative=relative)
            results = []
            parity_states = set()
            # Match the ordered JSONL digest in catalogue_format.verification_record
            # without retaining a verification dictionary for every package.
            summary = hashlib.sha256() if _summary else None
            verified_count = 0
            for reference in refs:
                if output:
                    check_parent()
                    check(
                        destination_identity(partial) == partial_identity,
                        "Restore partial directory changed",
                    )
                item = verify_package(
                    root,
                    reference,
                    progress,
                    partial,
                    permissions,
                    discard_xattrs=discard_xattrs,
                    native_metadata=native_metadata,
                    _metadata_application=metadata_application,
                    _restored_files=db if output else None,
                    _relative=relative,
                    _selection=selection,
                )
                check(
                    item["package_id"] == reference["package_id"], "Readback package order changed"
                )
                parity_states.add(item["parity"]["state"])
                if summary is None:
                    results.append(item)
                else:
                    summary.update(canonical(item))
                    summary.update(b"\n")
                verified_count += 1
            check(verified_count == len(refs), "Incomplete package readback")
            # Do not enumerate paged references or reopen the archive after
            # publishing. Use the IDs returned by the actual package decoders.
            coverage = selection_evidence(index, refs, include_ids=False)
            if summary is None:
                coverage["selected_package_ids"] = [entry["package_id"] for entry in results]
            if partial:
                check_parent()
                check(
                    destination_identity(partial) == partial_identity,
                    "Restore partial directory changed",
                )
                db.commit()
                for name, row_json in db.execute(
                    "SELECT path,row_json FROM restored_native ORDER BY path"
                ):
                    verify_native_output(
                        partial.joinpath(*parts(name)),
                        json.loads(row_json),
                        native_metadata,
                        partial,
                        progress,
                    )
                destination_readback = readback_restored_files(
                    partial,
                    db,
                    total,
                    progress,
                    permissions,
                    metadata_application,
                    relative=relative,
                )
                verify_destination_directories(partial, db, progress, relative=relative)
                for path, mtime, mode, explicit in db.execute(
                    "SELECT path,mtime_ns,mode,explicit FROM paths WHERE kind='directory' ORDER BY LENGTH(path) DESC"
                ):
                    if relative:
                        with relative.directory(path) as fd:
                            if explicit:
                                if permissions:
                                    os.fchmod(fd, mode & 0o777)
                                os.utime(fd, ns=(mtime, mtime))
                                metadata_application.observe(
                                    os.fstat(fd), path, "directory", mtime, mode
                                )
                            os.fsync(fd)
                        continue
                    dst = partial.joinpath(*parts(path))
                    dst.mkdir(parents=True, exist_ok=True)
                    # Open before applying restrictive directory modes. Sync
                    # every directory, including inferred parents, bottom-up.
                    fd = (
                        os.open(dst, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                        if os.name != "nt"
                        else None
                    )
                    try:
                        if explicit:
                            if permissions:
                                os.chmod(dst, mode & 0o777)
                            os.utime(dst, ns=(mtime, mtime))
                            metadata_application.observe(
                                os.fstat(fd) if fd is not None else dst.stat(),
                                path,
                                "directory",
                                mtime,
                                mode,
                            )
                        if fd is not None:
                            os.fsync(fd)
                    finally:
                        if fd is not None:
                            os.close(fd)
                if os.name != "nt":
                    fd = os.open(partial, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            check(same_generation(root, kit, progress), "Archive catalogue changed during readback")
            if partial:
                check(
                    not output.exists(),
                    "Restore destination appeared while restoring; refusing overwrite",
                )
                check_parent()
                check(
                    destination_identity(partial) == partial_identity,
                    "Restore partial directory changed",
                )
                publish_new(partial, output)
                if os.name != "nt":
                    fd = os.open(output.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            return {
                "state": "RESTORED_VERIFIED" if output else "CONTENTS_VERIFIED",
                "output": str(output) if output else None,
                "destination_filesystem": destination_filesystem,
                "storage_check": storage_check,
                "destination_readback": destination_readback,
                "destination_names": destination_names,
                "capacity": capacity,
                "native_metadata_requirements": native_requirements,
                "metadata_application": metadata_application.result()
                if metadata_application
                else {"state": "NOT_REQUESTED"},
                "xattrs_discarded": bool(output and discard_xattrs and XATTR_PROFILE in profiles),
                "native_metadata_policy": native_metadata if output else None,
                "native_metadata_applied": bool(
                    output
                    and native_metadata == "native"
                    and index.get("preservation") in NATIVE_PROFILES
                ),
                "native_metadata_representation": (
                    "NATIVE"
                    if native_metadata == "native"
                    else "PORTABLE_EXPORT"
                    if native_metadata == "portable"
                    else "DISCARDED"
                )
                if output and index.get("preservation") in NATIVE_PROFILES
                else "NOT_REQUESTED",
                "packages": verified_count,
                "members": members,
                "logical_bytes": total,
                **coverage,
                **(selection.evidence() if selection else {}),
                "recovery_kit": "KIT_VERIFIED",
                "publication_state": "INCOMPLETE"
                if _pending_copy is not None
                else "COMMITTED"
                if index.get("publication")
                else "NOT_REQUIRED",
                "catalogue_sha256": kit["catalogue_sha256"],
                **(
                    {"results": results}
                    if summary is None
                    else {"package_results_jsonl_sha256": summary.hexdigest()}
                ),
                "metadata_loss": bool(
                    output
                    and (
                        metadata_application.timestamp_mismatches
                        or metadata_application.mode_mismatches
                        or (discard_xattrs and XATTR_PROFILE in profiles)
                        or (
                            native_metadata == "discard"
                            and index.get("preservation") in NATIVE_PROFILES
                        )
                    )
                ),
                "parity_state": "DEGRADED"
                if "DEGRADED" in parity_states
                else "VERIFIED"
                if "VERIFIED" in parity_states
                else "NOT_PRESENT",
                "authenticity": "Checksums relative to the supplied catalogue; no signature or external trust anchor",
            }
        except BaseException:
            # Never publish incomplete data under the requested final destination.
            if partial and partial.exists():
                print("Partial restore retained: " + str(partial), file=sys.stderr)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_set", type=Path)
    parser.add_argument(
        "--expect-catalogue-sha256",
        help="Require this recorded ARCHIVE.json digest before reading packages or restoring",
    )
    parser.add_argument(
        "--to", type=Path, help="New destination directory; omit for verification only"
    )
    parser.add_argument("--package", action="append", help="Optional package ID; can be repeated")
    parser.add_argument(
        "--member",
        action="append",
        help="Restore this exact archive path or subtree, including its namespace. Repeat for more paths.",
    )
    parser.add_argument(
        "--scratch",
        type=Path,
        required=True,
        help="Explicit existing local scratch directory; never the archive/source directory",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Approve the displayed exact scratch and restore destinations for this operation",
    )
    parser.add_argument(
        "--discard-xattrs",
        action="store_true",
        help="Explicitly restore file bytes while discarding recorded user xattrs; reported as metadata loss",
    )
    parser.add_argument(
        "--native-metadata",
        choices=NATIVE_POLICIES,
        default="native",
        help="Apply native forks/ADS, export portable sidecars, or explicitly discard metadata",
    )
    parser.add_argument(
        "--permissions",
        action="store_true",
        help="Restore ordinary mode bits where supported; never ownership, ACLs or set-id bits",
    )
    args = parser.parse_args()
    try:
        archive = no_links(args.archive_set)
        scratch = no_links(args.scratch)
        check(scratch.is_dir(), "Scratch must be an existing directory")
        check(
            paths_disjoint(archive, scratch),
            "Scratch must be separate from the archive set",
        )
        check(not args.member or args.to, "--member requires --to")
        consent = write_review(archive, args.to, member_paths=args.member) if args.to else None
        if args.to:
            target = no_links(args.to, missing=True)
            check(
                paths_disjoint(scratch, target),
                "Scratch must be separate from restored output",
            )
        selected = {
            "scratch": str(scratch),
            "scratch_identity": directory_identity(scratch),
            "restore": consent,
            "archive_read_only": str(archive),
            "os_read_only_changed": False,
        }
        print(json.dumps(selected, indent=2), file=sys.stderr)
        if not args.yes:
            check(
                sys.stdin.isatty(),
                "Explicit --yes is required for unattended scratch/output writes",
            )
            check(
                input("Approve these write locations for this operation? [no]: ").strip() == "YES",
                "Write approval declined; no output created",
            )
        check(
            directory_identity(no_links(scratch)) == selected["scratch_identity"],
            "Scratch identity changed after review",
        )
        with scratch_scope(scratch):
            print(
                json.dumps(
                    run(
                        archive,
                        args.to,
                        args.package,
                        permissions=args.permissions,
                        discard_xattrs=args.discard_xattrs,
                        native_metadata=args.native_metadata,
                        member_paths=args.member,
                        write_approval=consent["approval"] if consent else None,
                        expect_catalogue_sha256=args.expect_catalogue_sha256,
                    ),
                    indent=2,
                )
            )
    except (OSError, ValueError, RecoveryError, tarfile.TarError) as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
