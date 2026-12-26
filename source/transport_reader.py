#!/usr/bin/env python3
"""Independent reader for ArchivistTransport/1 file-backed tape images.

Python 3.8+, standard library only. Tape files are ordinary PAX TAR files.
This reader verifies transport bytes, never executes a supplied RESTORE.py,
never opens a native device and never changes an input volume. Hashes establish
consistency with supplied records, not authorship or authenticity.
"""

from __future__ import annotations
import sys

# Standalone inspection must not create dependency bytecode before consent.
# ruff: noqa: E402
sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import re
import stat
import tarfile
import unicodedata
from pathlib import Path

CHUNK = 1024 * 1024
MAX_JSON = 16 * 1024 * 1024
MAX_FILES = 100_000
MAX_OBJECTS = 4096
MAX_BYTES = 256 * 1024**4
MAX_PATH_BYTES = 32768
MAX_COMPONENT_BYTES = 255
MAX_PAX_BYTES = MAX_PATH_BYTES + 1024
PATH_FEATURE = "portable-object-paths-v1"
ZERO = b"\0" * 512
FORMAT = "ArchivistTransport/1"


class TransportError(Exception):
    pass


def check(ok, message):
    if not ok:
        raise TransportError(message)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        check(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def document(data):
    check(len(data) <= MAX_JSON, "Transport record exceeds the bounded JSON limit")
    try:
        value = json.loads(
            data.decode("ascii"),
            object_pairs_hook=_unique,
            parse_constant=lambda value: check(False, "Non-finite JSON number"),
            parse_float=lambda value: check(
                False, "Floating point is not permitted in transport records"
            ),
            parse_int=lambda value: (
                int(value) if len(value) <= 20 else check(False, "Oversized JSON integer")
            ),
        )
    except (UnicodeError, ValueError) as exc:
        raise TransportError("Invalid transport JSON: " + str(exc)) from exc
    check(isinstance(value, dict), "Transport record must be an object")
    return value


def number(value, maximum=MAX_BYTES):
    check(type(value) is int and 0 <= value <= maximum, "Invalid bounded integer")
    return value


def identifier(value, length=64):
    check(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(length) + "}", value) is not None,
        "Invalid transport identity or checksum",
    )
    return value


def safe_parts(name):
    # Package paths retain source anchor names and PAR2's '+' volume separator.
    # Validate relative portable paths before either framing or extraction; never
    # infer safety merely because a field came from a staged package receipt.
    check(isinstance(name, str) and name, "Unsafe transport object path")
    try:
        encoded = name.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise TransportError("Invalid Unicode transport path") from exc
    check(
        len(encoded) <= MAX_PATH_BYTES
        and not name.startswith("/")
        and not any(
            character in '\\:*?"<>|' or unicodedata.category(character) in ("Cc", "Cs")
            for character in name
        ),
        "Unsafe transport object path",
    )
    parts = name.split("/")
    check(
        all(
            part
            and part not in (".", "..")
            and not part.endswith((".", " "))
            and len(part.encode("utf-8")) <= MAX_COMPONENT_BYTES
            for part in parts
        ),
        "Unsafe transport path component",
    )
    reserved = (
        {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
        | {"COM" + n for n in "123456789¹²³"}
        | {"LPT" + n for n in "123456789¹²³"}
    )
    check(
        all(part.split(".")[0].rstrip(" ").upper() not in reserved for part in parts),
        "Reserved device name",
    )
    return parts


def legacy_name(name):
    """Whether an already validated name fits the original narrow framing."""
    return len(name) <= 100 and re.fullmatch(r"[A-Za-z0-9_./-]+", name) is not None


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


def no_links(path, missing=False):
    path = normalize_system_path(path)
    for component in [*reversed(path.parents), path]:
        try:
            value = component.lstat()
        except FileNotFoundError:
            check(missing, "Missing path: " + str(component))
            continue
        check(
            not stat.S_ISLNK(value.st_mode)
            and not (getattr(value, "st_file_attributes", 0) & 0x400),
            "Symlink or reparse point in transport path: " + str(component),
        )
    return path


def read_record(path):
    path = no_links(path)
    before = path.stat()
    check(
        stat.S_ISREG(before.st_mode) and before.st_size <= MAX_JSON,
        "Missing or oversized transport record",
    )
    with path.open("rb") as stream:
        check(os.path.samestat(before, os.fstat(stream.fileno())), "Transport record changed")
        data = stream.read(before.st_size + 1)
    check(len(data) == before.st_size, "Transport record length changed")
    return document(data)


def _positions(tape):
    """Retain one presence byte per six-digit position, even for an unpaired tail."""
    present = bytearray()
    with os.scandir(tape) as entries:
        for count, entry in enumerate(entries, 1):
            check(count <= 2 * MAX_FILES, "Oversized tape-file inventory")
            check(
                re.fullmatch(r"[0-9]{6}\.(tar|mark\.json)", entry.name),
                "Unrecognized tape-file tail",
            )
            position = int(entry.name[:6])
            if position >= len(present):
                present.extend(bytes(position + 1 - len(present)))
            present[position] = 1
    check(present and present[0], "Missing bootstrap tape file")
    return (position for position, found in enumerate(present) if found)


def _path_identity(path):
    value = no_links(path).stat()
    return {"device": str(value.st_dev), "inode": str(value.st_ino), "platform": sys.platform}


def _paths_disjoint(first, second):
    """The independent reader cannot import a supplied recovery/application file."""
    first, second = Path(first).resolve(), Path(second).resolve()
    if first == second or first in second.parents or second in first.parents:
        return False
    identities = {}

    def identity(path):
        if path not in identities:
            try:
                value = path.lstat()
            except (FileNotFoundError, NotADirectoryError):
                identities[path] = None
            else:
                identities[path] = (value.st_dev, value.st_ino, stat.S_IFMT(value.st_mode))
        return identities[path]

    for root, candidate in ((first, second), (second, first)):
        native = identity(root)
        if native is not None and any(
            identity(path) == native for path in (candidate, *candidate.parents)
        ):
            return False
    return True


def write_review(image, output, expected_volume=None):
    """Describe one explicitly selected extraction target without writing it."""
    root = no_links(image)
    check(root.is_dir(), "Select a file-backed transport image directory, not a device")
    device_path = root / "DEVICE.json"
    device = read_record(device_path)
    check(device.get("format") == "ArchivistTapeImage/1", "Not an Archivist tape image")
    volume_id = identifier(device.get("volume_id"), 32)
    check(expected_volume is None or volume_id == expected_volume, "Wrong loaded volume identity")
    target = no_links(output, missing=True)
    check(not target.exists(), "Recovery output must be a new directory")
    check(target.parent.is_dir(), "Recovery output parent must already exist")
    check(
        _paths_disjoint(root, target),
        "Recovery output and input image must be separate",
    )
    read_only = None
    if hasattr(os, "statvfs"):
        read_only = bool(os.statvfs(target.parent).f_flag & getattr(os, "ST_RDONLY", 1))
    check(read_only is not True, "Recovery output volume is read-only")
    parent_identity = _path_identity(target.parent)
    value = {
        "format": "ArchivistTransportWriteApproval/1",
        "image": str(root),
        "image_identity": _path_identity(root),
        "device_identity": _path_identity(device_path),
        "device_sha256": hashlib.sha256(canonical(device)).hexdigest(),
        "volume_id": volume_id,
        "output": str(target),
        "default_access": "read-only",
        "write_targets": [
            {
                "path": str(target),
                "role": "transport-recovery",
                "anchor": str(target.parent),
                "identity": parent_identity,
                "storage_identity": {"device": parent_identity["device"]},
                "read_only": read_only,
                "scope": "This extraction and its group partials only; no permanent media unlock",
            }
        ],
    }
    return {**value, "approval": hashlib.sha256(canonical(value)).hexdigest()}


class _ExtractionScope:
    """Limit internal extraction helpers to the newly approved output tree."""

    def __init__(self, image, output, volume, approval):
        self.root = no_links(output, missing=True)
        self.image = image
        self.volume = volume
        self.approval = approval
        self.identity = None

    def begin(self, output):
        check(output == self.root, "Extraction requires the approved output")
        if self.identity is None:
            check(
                self.approval == write_review(self.image, output, self.volume)["approval"],
                "Recovery source or output changed before creation; review and approve again",
            )
            self.root.mkdir(mode=0o700)
            self.identity = _path_identity(self.root)
            self.parent_identity = _path_identity(self.root.parent)
        self.check(output)

    def check(self, path):
        candidate = no_links(path, missing=True)
        check(
            candidate == self.root or self.root in candidate.parents,
            "Extraction path is outside the approved output",
        )
        check(
            _path_identity(self.root) == self.identity
            and _path_identity(self.root.parent) == self.parent_identity,
            "Approved extraction output identity changed",
        )


def feature_record(value, kind):
    check(
        value.get("format") == "ArchivistTransport" + kind + "/1", "Unknown transport record format"
    )
    features = value.get("required_features")
    check(
        isinstance(features, list)
        and all(isinstance(feature, str) and feature == PATH_FEATURE for feature in features)
        and len(features) == len(set(features)),
        "Unknown or missing required transport features",
    )


class CountingReader:
    """Bounded reader that handles positive short reads and hashes all framing."""

    def __init__(self, stream, length, progress=None):
        self.stream, self.length, self.progress = stream, number(length), progress
        self.done = 0
        self.sha = hashlib.sha256()

    def read(self, count):
        check(type(count) is int and 0 <= count <= CHUNK, "Unbounded transport read")
        count = min(count, self.length - self.done)
        if not count:
            return b""
        block = self.stream.read(count)
        check(isinstance(block, bytes) and len(block) <= count, "Invalid transport read result")
        self.done += len(block)
        self.sha.update(block)
        if self.progress:
            self.progress("Read transport", self.done, self.length, "")
        return block

    def exact(self, count):
        chunks = []
        while count:
            block = self.read(min(CHUNK, count))
            check(block, "Truncated tape file")
            chunks.append(block)
            count -= len(block)
        return b"".join(chunks)


def _pax_fields(data):
    """Decode only bounded local PAX size/path; no global or link extensions."""
    fields = {}
    while data:
        length_text, separator, _ = data.partition(b" ")
        check(
            separator and re.fullmatch(b"[1-9][0-9]{0,6}", length_text) is not None,
            "Invalid bounded PAX record",
        )
        length = int(length_text)
        check(len(length_text) + 3 <= length <= len(data), "Invalid PAX length")
        entry, data = data[len(length_text) + 1 : length], data[length:]
        check(entry.endswith(b"\n"), "Incomplete PAX record")
        key, separator, value = entry[:-1].partition(b"=")
        check(separator and key in (b"size", b"path"), "Unsupported PAX extension")
        check(key not in fields, "Duplicate PAX extension")
        if key == b"size":
            check(re.fullmatch(b"[0-9]{1,16}", value) is not None, "Invalid PAX size")
            fields[key] = number(int(value))
        else:
            try:
                path = value.decode("utf-8", "strict")
            except UnicodeError as exc:
                raise TransportError("Invalid UTF-8 PAX path") from exc
            safe_parts(path)
            fields[key] = path
    check(fields, "Absent PAX extension")
    return fields


def read_tar(stream, length, visit, progress=None):
    """Read a tightly bounded subset of ordinary PAX TAR, without extractall."""
    reader = CountingReader(stream, length, progress)
    check(length >= 1024 and length % 512 == 0, "Invalid tape-file TAR length")
    pending = None
    count = 0
    while True:
        block = reader.exact(512)
        if block == ZERO:
            check(pending is None and reader.exact(512) == ZERO, "Incomplete TAR end marker")
            while reader.done < reader.length:
                check(
                    not reader.exact(min(CHUNK, reader.length - reader.done)).strip(b"\0"),
                    "Nonzero data after TAR end marker",
                )
            check(not stream.read(1), "Tape-file length differs from filemark")
            return {"bytes": reader.done, "sha256": reader.sha.hexdigest(), "members": count}
        try:
            info = tarfile.TarInfo.frombuf(block, "ascii", "strict")
        except (tarfile.TarError, UnicodeError, ValueError) as exc:
            raise TransportError("Invalid transport TAR header: " + str(exc)) from exc
        if info.type == tarfile.XHDTYPE:
            check(
                pending is None and 0 < info.size <= MAX_PAX_BYTES,
                "Oversized or repeated PAX header",
            )
            pending = _pax_fields(reader.exact(info.size))
            check(not reader.exact((-info.size) % 512).strip(b"\0"), "Nonzero PAX padding")
            continue
        check(
            info.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not info.linkname,
            "Only ordinary transport files are permitted; links/devices/directories are rejected",
        )
        name = pending.get(b"path", info.name) if pending else info.name
        safe_parts(name)
        size = number(pending.get(b"size", info.size) if pending else info.size)
        pending = None
        count += 1
        check(count <= MAX_OBJECTS + 1, "Too many objects in one transport group")
        start = reader.done
        visit(name, size, reader)
        check(reader.done - start == size, "Transport visitor did not consume the exact member")
        check(not reader.exact((-size) % 512).strip(b"\0"), "Nonzero object padding")


def group_document(value):
    feature_record(value, "Group")
    ident = identifier(value.get("group_id"))
    unsigned = {key: item for key, item in value.items() if key != "group_id"}
    check(
        hashlib.sha256(canonical(unsigned)).hexdigest() == ident,
        "Group identity differs from its inventory",
    )
    objects = value.get("objects")
    check(
        isinstance(objects, list) and 1 <= len(objects) <= MAX_OBJECTS, "Invalid group object list"
    )
    names = []
    for item in objects:
        check(
            isinstance(item, dict) and set(item) == {"path", "bytes", "sha256"},
            "Invalid group object",
        )
        safe_parts(item["path"])
        check(
            legacy_name("archive/" + item["path"]) or PATH_FEATURE in value["required_features"],
            "Portable transport paths require their declared reader feature",
        )
        number(item["bytes"])
        identifier(item["sha256"])
        names.append(item["path"])
    check(names == sorted(set(names)), "Group paths must be unique and sorted")
    check(
        {"ARCHIVE.json", "SHA256SUMS", "RESTORE.py", "README.txt"} <= set(names),
        "Group lacks its complete recovery kit",
    )
    return value


def read_tape_file(
    path, mark, kind, output=None, progress=None, *, _write_scope=None, _expected=None
):
    if output is not None:
        check(
            isinstance(_write_scope, _ExtractionScope),
            "Extraction helper requires an explicitly approved output scope",
        )
        check(kind == "group" and _expected is not None, "Missing approved group position")
    path = no_links(path)
    check(
        path.is_file() and path.stat().st_size == number(mark.get("bytes")),
        "Tape-file length differs from filemark",
    )
    identifier(mark.get("sha256"))
    control = [None]
    objects = []
    observed = []
    group_dir = [None]

    def visit(name, size, stream):
        if control[0] is None:
            check(
                name == kind.upper() + ".json" and size <= MAX_JSON,
                "Missing first transport control record",
            )
            control[0] = document(stream.exact(size))
            feature_record(control[0], kind.title())
            if kind == "volume":
                check(control[0].get("record_bytes") == CHUNK, "Unsupported transport record size")
                initial = control[0].get("bootstrap_objects", [])
                check(
                    isinstance(initial, list) and len(initial) <= 3,
                    "Invalid bootstrap object inventory",
                )
                for item in initial:
                    check(
                        isinstance(item, dict)
                        and set(item) == {"path", "bytes", "sha256"}
                        and item["path"] in ("README.txt", "READ_NATIVE_TAPE.py", "READ_TAPE.py"),
                        "Unknown bootstrap object",
                    )
                    number(item["bytes"], MAX_JSON)
                    identifier(item["sha256"])
                check(
                    [item["path"] for item in initial]
                    == sorted(set(item["path"] for item in initial)),
                    "Duplicate bootstrap object",
                )
                objects.extend(initial)
            if kind == "group":
                record = group_document(control[0])
                # Validate the ordered volume contract before the first group
                # object or any output. A good checksum alone is insufficient.
                if _expected is not None:
                    group_id, features = _expected
                    check(
                        set(record["required_features"]) <= set(features),
                        "Group reader features are absent from the volume bootstrap",
                    )
                    check(record["group_id"] == group_id, "Wrong group at tape-file position")
                objects.extend(record["objects"])
                if output is not None:
                    _write_scope.begin(output)
                    group_dir[0] = output / (control[0]["group_id"] + ".partial")
                    _write_scope.check(group_dir[0])
                    group_dir[0].mkdir(mode=0o700)
            return
        check(
            kind in ("group", "volume") and len(observed) < len(objects),
            "Unexpected transport member",
        )
        expected = objects[len(observed)]
        check(
            name == ("archive/" if kind == "group" else "") + expected["path"]
            and size == expected["bytes"],
            "Transport object differs from the ordered inventory",
        )
        sha = hashlib.sha256()
        target = None
        try:
            if group_dir[0] is not None:
                target_path = group_dir[0].joinpath(*safe_parts(expected["path"]))
                _write_scope.check(target_path)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                _write_scope.check(target_path)
                target = target_path.open("xb")
            remaining = size
            while remaining:
                block = stream.exact(min(CHUNK, remaining))
                sha.update(block)
                if target is not None:
                    target.write(block)
                remaining -= len(block)
            if target is not None:
                target.flush()
                os.fsync(target.fileno())
        finally:
            if target is not None:
                target.close()
        check(
            sha.hexdigest() == expected["sha256"],
            "Transport object checksum mismatch: " + expected["path"],
        )
        observed.append(name)

    with path.open("rb") as source:
        result = read_tar(source, mark["bytes"], visit, progress)
    check(result["sha256"] == mark["sha256"], "Tape-file checksum differs from filemark")
    check(
        control[0] is not None and len(observed) == len(objects), "Incomplete transport inventory"
    )
    if group_dir[0] is not None:
        final = output / control[0]["group_id"]
        _write_scope.check(group_dir[0])
        _write_scope.check(final)
        check(not final.exists(), "Refusing to replace a recovered group")
        group_dir[0].rename(final)
        result["output"] = str(final)
    return {**result, "record": control[0]}


def inspect_volume(path, expected_volume=None, output=None, progress=None, *, write_approval=None):
    """Verify complete marked groups; a damaged or missing tail stays incomplete.

    Output, when supplied, must be a new directory. Earlier groups stay usable
    after an interrupted tail. A bad bootstrap or wrong volume is a hard error.
    """
    if output is not None:
        check(write_approval is not None, "Recovery output requires explicit write approval")
        check(
            write_approval == write_review(path, output, expected_volume)["approval"],
            "Recovery source or output changed; review and approve again",
        )
    root = no_links(path)
    check(root.is_dir(), "Select a file-backed transport image directory, not a device")
    device = read_record(root / "DEVICE.json")
    check(device.get("format") == "ArchivistTapeImage/1", "Not an Archivist tape image")
    volume_id = identifier(device.get("volume_id"), 32)
    check(expected_volume is None or volume_id == expected_volume, "Wrong loaded volume identity")
    tape = no_links(root / "tape")
    numbers = _positions(tape)
    write_scope = (
        _ExtractionScope(root, output, expected_volume, write_approval)
        if output is not None
        else None
    )
    report = {
        "format": FORMAT,
        "volume_id": volume_id,
        "state": "INCOMPLETE",
        "groups": [],
        "issues": [],
        "physical_tape_qualified": False,
        "readback": "file-backed-model",
        "unload_reload_verified": False,
        "output": None,
    }
    bootstrap = None
    terminal = None
    for expected_number, position in enumerate(numbers):
        try:
            check(position == expected_number, "Noncontiguous tape-file positions")
            marker = read_record(tape / ("%06d.mark.json" % position))
            check(
                marker.get("format") == "ArchivistTapeFilemark/1"
                and type(marker.get("position")) is int
                and marker["position"] == position
                and marker.get("volume_id") == volume_id,
                "Wrong filemark identity",
            )
            kind = (
                "volume"
                if position == 0
                else ("group" if bootstrap and position <= len(bootstrap["groups"]) else "terminal")
            )
            item = read_tape_file(
                tape / ("%06d.tar" % position),
                marker,
                kind,
                write_scope.root if write_scope is not None and kind == "group" else None,
                progress,
                _write_scope=write_scope,
                _expected=(bootstrap["groups"][position - 1], bootstrap["required_features"])
                if kind == "group"
                else None,
            )
            record = item["record"]
            if kind == "volume":
                bootstrap = record
                check(
                    record.get("volume_id") == volume_id, "Bootstrap and medium identities differ"
                )
                identifier(record.get("set_id"), 32)
                check(
                    type(record.get("sequence")) is int and 1 <= record["sequence"] <= MAX_FILES,
                    "Invalid volume sequence",
                )
                groups = record.get("groups")
                check(
                    isinstance(groups, list) and 1 <= len(groups) < MAX_FILES,
                    "Invalid planned group list",
                )
                for ident in groups:
                    identifier(ident)
                check(len(groups) == len(set(groups)), "Invalid planned group list")
                report["bootstrap_sha256"] = item["sha256"]
                report["set_id"], report["sequence"] = record["set_id"], record["sequence"]
            elif kind == "group":
                report["groups"].append(
                    {
                        "group_id": record["group_id"],
                        "tape_file": position,
                        "bytes": item["bytes"],
                        "sha256": item["sha256"],
                        **({"output": item["output"]} if "output" in item else {}),
                    }
                )
            else:
                check(
                    record["required_features"] == bootstrap["required_features"],
                    "Terminal reader features differ from the volume bootstrap",
                )
                check(
                    terminal is None
                    and record.get("volume_id") == volume_id
                    and record.get("set_id") == report["set_id"],
                    "Wrong or repeated terminal record",
                )
                check(
                    record.get("sequence") == report["sequence"],
                    "Terminal volume sequence mismatch",
                )
                check(
                    record.get("bootstrap_sha256") == report["bootstrap_sha256"],
                    "Terminal bootstrap digest mismatch",
                )
                groups = [
                    {k: v for k, v in item.items() if k != "output"} for item in report["groups"]
                ]
                check(
                    record.get("groups") == groups
                    and record.get("state") == "COMPLETE"
                    and len(groups) == len(bootstrap["groups"]),
                    "Terminal group inventory mismatch",
                )
                terminal = record
                report["terminal_sha256"] = item["sha256"]
        except (TransportError, FileNotFoundError) as exc:
            if position == 0:
                raise TransportError("Invalid bootstrap: " + str(exc)) from exc
            report["issues"].append({"tape_file": position, "message": str(exc)})
            break
    if terminal is not None and not report["issues"]:
        report["state"] = "READBACK_VERIFIED"
    elif not report["issues"]:
        report["issues"].append(
            {"message": "No complete terminal inventory; no append is permitted"}
        )
    if write_scope is not None and write_scope.identity is not None:
        report["output"] = str(write_scope.root)
    # Stop at the first gap. Every reported group matched its exact position.
    report["missing_group_ids"] = bootstrap["groups"][len(report["groups"]) :]
    report["append_allowed"] = False
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Explicit file-backed transport image directory")
    parser.add_argument("--expected-volume")
    parser.add_argument(
        "--output", help="NEW output directory for complete independent archive groups"
    )
    parser.add_argument(
        "--yes", action="store_true", help="Approve the exact selected output for this extraction"
    )
    args = parser.parse_args(argv)
    try:
        approval = None
        if args.output is not None:
            review = write_review(args.image, args.output, args.expected_volume)
            print(json.dumps(review, indent=2, sort_keys=True), file=sys.stderr)
            if not args.yes:
                check(
                    sys.stdin.isatty(),
                    "Recovery output requires explicit approval; review and repeat with --yes",
                )
                check(
                    input("Type YES to approve this output for this extraction: ").strip() == "YES",
                    "Recovery output was not approved",
                )
            approval = review["approval"]
        result = inspect_volume(
            args.image, args.expected_volume, args.output, write_approval=approval
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["state"] == "READBACK_VERIFIED" else 2
    except (TransportError, OSError) as exc:
        print("Transport recovery failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
