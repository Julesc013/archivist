#!/usr/bin/env python3
"""Read-only ordinary TAR/ZIP inspection and selected content hashing.

This experimental reader uses the standard library and the adjacent independent
recovery module. No workspace, external executable, extraction or writes.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True
# ruff: noqa: E402

import argparse
import hashlib
import json
import os
import stat
import tarfile
import unicodedata
import zipfile
import zlib
from pathlib import Path

if __package__:
    from . import recovery
else:
    import recovery

MAX_ENTRIES = 100_000
MAX_METADATA_BYTES = 32 * 1024**2
MAX_METADATA_READ = 8 * 1024**2
MAX_DEPTH = 128
MAX_EXTENSION_DEPTH = 32
MAX_LOGICAL_BYTES = recovery.MAX_BYTES

check = recovery.check


class MetadataBudget:
    """Bound library metadata allocations before the underlying read."""

    def __init__(self, raw, size):
        self.raw = raw
        self.size = size
        self.metadata = True
        self.read_bytes = 0

    def read(self, size=-1):
        if self.metadata:
            if size < 0:
                size = max(0, self.size - self.raw.tell())
            check(
                size <= min(MAX_METADATA_READ, MAX_METADATA_BYTES - self.read_bytes),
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


class OrdinaryTarInfo(recovery.LimitedTarInfo):
    """Use the existing bounded TAR header reader, excluding sparse layouts."""

    def _proc_member(self, archive):
        depth = getattr(archive, "_ordinary_extension_depth", 0)
        check(depth < MAX_EXTENSION_DEPTH, "Too many chained TAR extension records")
        archive._ordinary_extension_depth = depth + 1
        try:
            return super()._proc_member(archive)
        finally:
            archive._ordinary_extension_depth = depth

    def _unsupported_sparse(self, *args):
        raise recovery.RecoveryError("GNU sparse TAR is unavailable in this ordinary-file reader")

    _proc_sparse = _unsupported_sparse
    _proc_gnusparse_00 = _unsupported_sparse
    _proc_gnusparse_01 = _unsupported_sparse
    _proc_gnusparse_10 = _unsupported_sparse


def member_path(raw, kind):
    """Keep the decoded original name and a separate logical mapping."""
    name = raw
    check(len(raw.encode("utf-8")) <= 32768, "Archive member exceeds the name budget")
    if name.startswith("./"):
        name = name[2:]
    if kind == "directory":
        name = name.rstrip("/")
        if name in ("", ".") and raw in ("", ".", "./"):
            check(raw != "", "Empty directory name")
            return "."
    components = recovery.parts(name)
    check(len(components) <= MAX_DEPTH, "Archive member exceeds the component depth budget")
    return name


class Membership:
    """Bounded namespace including implicit ancestors, never just basenames."""

    def __init__(self):
        self.entries = {}
        self.folders = set()
        self.mapped_bytes = 0
        self.portable = {}

    def add(self, raw, kind):
        path = member_path(raw, kind)
        check(len(self.entries) < MAX_ENTRIES, "Archive member count exceeds inspection budget")
        self.mapped_bytes += len(raw.encode("utf-8")) + len(path.encode("utf-8"))
        check(self.mapped_bytes <= MAX_METADATA_BYTES, "Archive name budget exceeded")
        check(path not in self.entries, "Duplicate archive member: " + repr(path))
        check(
            kind == "directory" or path not in self.folders,
            "Archive member is also a parent directory: " + repr(path),
        )
        nodes = path.split("/")
        # Include implicit parent directories in both collision and memory limits.
        for index in range(1, len(nodes) + 1):
            prefix = "/".join(nodes[:index])
            key = unicodedata.normalize("NFC", prefix).casefold()
            existing = self.portable.get(key)
            check(existing in (None, prefix), "Portable name collision: " + repr(prefix))
            if existing is None:
                self.mapped_bytes += len(prefix.encode("utf-8")) + len(key.encode("utf-8"))
                check(self.mapped_bytes <= MAX_METADATA_BYTES, "Archive name budget exceeded")
                self.portable[key] = prefix
            if index < len(nodes):
                check(
                    self.entries.get(prefix) != "file",
                    "Archive parent is a regular file: " + repr(prefix),
                )
                self.folders.add(prefix)
        self.entries[path] = kind
        return path


def tar_record(info):
    check(
        info.type in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE),
        "Unsupported TAR member type: " + repr(info.name),
    )
    check(
        info.sparse is None and not any(k.startswith("GNU.sparse.") for k in info.pax_headers),
        "Unsupported TAR sparse metadata: " + repr(info.name),
    )
    kind = "directory" if info.isdir() else "file"
    check(kind == "file" or info.size == 0, "Directory contains unexpected TAR data")
    return {
        "raw_name": info.name,
        "kind": kind,
        "bytes": info.size,
        "metadata": {
            "mode": info.mode,
            "mtime": str(info.pax_headers.get("mtime", info.mtime)),
            "pax_keys": sorted(info.pax_headers),
        },
    }


def zip_record(info):
    # orig_filename retains the decoded name before zipfile normalises it.
    name = info.orig_filename
    check(name == info.filename, "ZIP name was normalised by the library: " + repr(name))
    check(not info.flag_bits & 1, "Encrypted ZIP members are not supported")
    check(
        info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
        "Unsupported ZIP compression method: " + str(info.compress_type),
    )
    kind = "directory" if info.is_dir() else "file"
    mode = info.external_attr >> 16 if info.create_system == 3 else 0
    check(
        stat.S_IFMT(mode) in (0, stat.S_IFDIR if kind == "directory" else stat.S_IFREG),
        "Unsupported ZIP member type: " + repr(name),
    )
    check(kind == "file" or info.file_size == 0, "Directory contains unexpected ZIP data")
    return {
        "raw_name": name,
        "kind": kind,
        "bytes": info.file_size,
        "metadata": {
            "mode": stat.S_IMODE(mode) if mode else None,
            "local_dos_time": list(info.date_time),
            "crc32": "%08x" % info.CRC,
            "compression_method": info.compress_type,
            "encoded_bytes": info.compress_size,
        },
    }


def signature(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def inspect(path, container, *, verify=False, members=(), progress=None):
    """List structure or hash chosen regular files; never create output.

    Selected names refer to the logical mapping in the listing. ZIP verifies
    CRC through its library on content read; TAR has only header checksums.
    Observed hashes are not reference comparisons or authenticity evidence.
    """
    check(container in ("tar", "zip"), "Choose tar or zip explicitly")
    requested = set(members)
    check(not requested or verify, "Member selection requires content verification")
    path = Path(path).absolute()
    before = recovery.no_links(path).lstat()
    check(stat.S_ISREG(before.st_mode), "Source is not an ordinary archive file")
    membership = Membership()
    records = []
    handles = []
    logical = verified_bytes = report_bytes = 0
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        with os.fdopen(os.open(path, flags), "rb") as raw:
            opened = os.fstat(raw.fileno())
            check(
                stat.S_ISREG(opened.st_mode) and signature(before) == signature(opened),
                "Archive changed while opening",
            )
            stream = MetadataBudget(raw, opened.st_size)
            if container == "tar":
                archive = tarfile.open(
                    fileobj=stream,
                    mode="r:",
                    tarinfo=OrdinaryTarInfo,
                    encoding="utf-8",
                    errors="strict",
                )
                describe = tar_record
            else:
                archive = zipfile.ZipFile(stream, mode="r")
                describe = zip_record
            with archive:
                entries = archive if container == "tar" else archive.infolist()
                for info in entries:
                    recovery.pulse(progress, "Inspect archive", len(records), None, "")
                    record = describe(info)
                    record["path"] = membership.add(record["raw_name"], record["kind"])
                    size = record["bytes"]
                    check(
                        type(size) is int and 0 <= size <= MAX_LOGICAL_BYTES - logical,
                        "Archive logical bytes exceed inspection budget",
                    )
                    logical += size
                    report_bytes += len(json.dumps(record, ensure_ascii=True))
                    check(
                        report_bytes <= MAX_METADATA_BYTES,
                        "Archive listing exceeds inspection budget",
                    )
                    records.append(record)
                    handles.append(info)
                if container == "tar":
                    recovery.validate_tar_trailer(archive, opened.st_size, progress)
                paths = {r["path"] for r in records if r["kind"] == "file"}
                check(requested <= paths, "Selection contains an absent or non-file member")
                stream.metadata = False
                for record, info in zip(records, handles):
                    if (
                        not verify
                        or record["kind"] != "file"
                        or (requested and record["path"] not in requested)
                    ):
                        continue
                    digest, done = hashlib.sha256(), 0
                    source = archive.extractfile(info) if container == "tar" else archive.open(info)
                    with source:
                        while True:
                            recovery.pulse(
                                progress, "Read member", done, record["bytes"], record["path"]
                            )
                            block = source.read(recovery.CHUNK)
                            if not block:
                                break
                            done += len(block)
                            check(done <= record["bytes"], "Member exceeded its recorded size")
                            digest.update(block)
                    check(done == record["bytes"], "Member content length differs from listing")
                    record["observed_sha256"] = digest.hexdigest()
                    verified_bytes += done
            check(
                signature(os.fstat(raw.fileno())) == signature(opened),
                "Archive changed during read",
            )
            check(
                signature(recovery.no_links(path).lstat()) == signature(opened),
                "Archive path changed during read",
            )
    except (
        tarfile.TarError,
        zipfile.BadZipFile,
        UnicodeError,
        ValueError,
        OverflowError,
        NotImplementedError,
        EOFError,
        OSError,
        RecursionError,
        zlib.error,
    ) as exc:
        raise recovery.RecoveryError("Archive inspection failed: " + str(exc)) from exc
    return {
        "container": container,
        "state": "READ_COMPLETE",
        "selection": "selected" if requested else "all" if verify else "listing",
        "entries": records,
        "logical_bytes": logical,
        "files_hashed": sum("observed_sha256" in r for r in records),
        "bytes_hashed": verified_bytes,
        "metadata_bytes_read": stream.read_bytes,
        "integrity": "observed content only; no independent reference or authenticity",
        "metadata_scope": "descriptive only; native metadata and restoration are not qualified",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--format", required=True, choices=("tar", "zip"))
    parser.add_argument(
        "--verify", action="store_true", help="Read regular files and report hashes"
    )
    parser.add_argument(
        "--member", action="append", default=[], help="Exact logical file path to verify"
    )
    args = parser.parse_args(argv)
    try:
        result = inspect(args.archive, args.format, verify=args.verify, members=args.member)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    except (recovery.RecoveryError, OSError) as exc:
        parser.exit(1, "Inspection refused: " + str(exc) + "\n")
    except KeyboardInterrupt:
        parser.exit(130, "Inspection cancelled\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
