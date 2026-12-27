#!/usr/bin/env python3
"""Ordinary TAR/ZIP/7z inspection and explicitly approved data-only recovery.

This experimental reader uses the standard library and the adjacent independent
recovery module. Zstandard needs zstd. No application workspace is needed.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True
# ruff: noqa: E402

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import unicodedata
import uuid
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
# Inspection of untrusted inputs has an independent expansion budget.
MAX_LOGICAL_BYTES = 1 << 48

check = recovery.check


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


def seven_record(info):
    return dict(
        raw_name=info["name"],
        kind="directory" if info["directory"] else "file",
        bytes=info["size"],
        metadata=dict(
            **info["metadata"],
            compression_method=info["method"],
            encoded_bytes=info["packed"],
            crc32="%08x" % info["crc"],
            dictionary_bytes=info["dictionary"],
        ),
    )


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


def inspect(path, container, *, verify=False, members=(), progress=None, allow_auto=False):
    """List structure or hash chosen regular files; never create output.

    Selected names refer to the logical mapping in the listing. ZIP verifies
    CRC through its library on content read; TAR has only header checksums.
    Observed hashes are not reference comparisons or authenticity evidence.
    """
    return _inspect(
        path, container, verify=verify, members=members, progress=progress, allow_auto=allow_auto
    )


WRAPPER_MAGIC = (
    (b"\x1f\x8b", "gzip"),
    (b"\x28\xb5\x2f\xfd", "zstd"),
    (b"BZh", "bzip2"),
    (b"\xfd7zXZ\x00", "xz"),
)


def _wrapper(header):
    # The first field of a plain TAR is a name. Do not mistake an ordinary
    # name starting with "BZh" for a bzip2 stream.
    if header.startswith(b"BZh") and len(header) == 512:
        try:
            tarfile.TarInfo.frombuf(header, "utf-8", "strict")
        except (tarfile.HeaderError, UnicodeError, ValueError):
            pass
        else:
            return None
    return next((codec for magic, codec in WRAPPER_MAGIC if header.startswith(magic)), None)


@contextlib.contextmanager
def _decoder(raw, codec):
    """One decoder for an already opened handle. Never spool unapproved scratch."""
    raw.seek(0)
    if codec == "gzip":
        with gzip.GzipFile(fileobj=raw, mode="rb") as stream:
            yield stream
    elif codec in recovery.TAR_FILTERS:
        with contextlib.closing(recovery.FilterReader(raw, codec)) as stream:
            yield stream
    else:
        check(codec == "zstd", "Unsupported TAR wrapper")
        exe = shutil.which("zstd")
        check(exe is not None, "Install zstd to open this Zstandard archive")
        proc = (recovery._native_command_starter.get() or subprocess.Popen)(
            recovery.decoder_arguments(exe),
            stdin=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        try:
            with proc.stdout as stream:
                yield stream
            check(proc.wait(timeout=30) == 0, "Zstandard decoding failed")
        except subprocess.TimeoutExpired as exc:
            raise recovery.RecoveryError("Zstandard decoder did not finish") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


class _ForwardTar:
    """Adapt ordered tarfile seeks to one forward pass per operation phase.

    Check every header and the complete trailer before an extraction. Replay
    from the same descriptor once for selected payloads, in archive order.
    """

    def __init__(self, raw, codec, progress):
        self.raw, self.codec, self.progress = raw, codec, progress
        self.offset = 0
        self.stack = contextlib.ExitStack()

    def __enter__(self):
        self.stream = self.stack.enter_context(_decoder(self.raw, self.codec))
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)

    def read(self, count):
        check(0 <= count <= max(recovery.CHUNK, MAX_METADATA_READ), "Invalid compressed TAR read")
        recovery.pulse(self.progress, "Decode " + self.codec, self.offset, None, "")
        chunk = self.stream.read(min(count, MAX_LOGICAL_BYTES - self.offset + 1))
        self.offset += len(chunk)
        check(self.offset <= MAX_LOGICAL_BYTES, "Expanded TAR exceeds budget")
        return chunk

    def tell(self):
        return self.offset

    def seekable(self):
        # tarfile can request forward skips. Only replay can rewind.
        return False

    def seek(self, offset, whence=0):
        if whence == 1:
            offset += self.offset
        check(
            whence in (0, 1) and self.offset <= offset <= MAX_LOGICAL_BYTES,
            "Unsupported compressed TAR offset",
        )
        while self.offset < offset:
            check(self.read(min(offset - self.offset, recovery.CHUNK)), "Truncated TAR member")
        return self.offset

    def replay(self):
        self.stack.close()
        self.offset = 0
        self.stream = self.stack.enter_context(_decoder(self.raw, self.codec))

    def finish(self):
        # Do not accept a failed decoder just because its prefix contained TAR
        # end markers. Drain even when only a single early file was selected.
        while self.read(recovery.CHUNK):
            pass
        self.stack.close()


def _detect(stream):
    """Classify the already opened handle. Never retry a failed decoder as another format."""
    header = stream.read(512)
    tar = bool(_wrapper(header)) or (len(header) == 512 and not any(header))
    if not tar:
        try:
            tarfile.TarInfo.frombuf(header, "utf-8", "strict")
        except (tarfile.HeaderError, UnicodeError, ValueError):
            pass
        else:
            tar = True
    stream.seek(0)
    zipped = zipfile.is_zipfile(stream)
    stream.seek(0)
    check(not (zipped and tar), "Ambiguous TAR and ZIP signatures. Choose the format explicitly")
    if header.startswith(recovery.SEVEN_SIGNATURE[:6]):
        check(not (tar or zipped), "Ambiguous 7z signature. Choose the format explicitly")
        return "7z"
    check(tar or zipped, "Unrecognized archive. Choose a supported TAR, ZIP or 7z")
    return "tar" if tar else "zip"


def open_page(path, *, container="auto", cursor=None, limit=100, progress=None):
    """Inspect a bounded ordinary archive. Revalidate its listing on every request."""
    check(
        isinstance(path, (str, Path)) and str(path) and "\0" not in str(path),
        "Choose an archive file",
    )
    check(type(limit) is int and 1 <= limit <= 100, "Choose a page size from 1 to 100")
    start = 0
    if cursor is not None:
        check(
            isinstance(cursor, str) and re.fullmatch(r"[1-9][0-9]{0,5}\.[0-9a-f]{64}", cursor),
            "Invalid archive listing cursor",
        )
        start = int(cursor.split(".")[0])
    report = _inspect(path, container, verify=False, members=(), progress=progress, allow_auto=True)
    records = report.pop("entries")
    binding = recovery.canonical(
        [
            "archive-listing/1",
            str(Path(path).absolute()),
            container,
            report["container"],
            report.get("compression"),
            report.pop("source_signature"),
            listing_hash(records, progress),
        ]
    )

    def page_token(position):
        return (
            str(position)
            + "."
            + hashlib.sha256(binding + str(position).encode("ascii")).hexdigest()
        )

    if cursor is not None:
        check(
            start < len(records) and cursor == page_token(start),
            "Archive listing changed. Start again from the first page",
        )
    entries = []
    size = 0
    for record in records[start : start + limit]:
        cost = len(recovery.canonical(record))
        if size + cost > 512 * 1024:
            check(entries, "One archive record exceeds the page byte budget")
            break
        entries.append(record)
        size += cost
    end = start + len(entries)
    return {
        **report,
        "format": "ArchivistOrdinaryListing/1",
        "entries": entries,
        "offset": start,
        "total": len(records),
        "files": sum(record["kind"] == "file" for record in records),
        "next_cursor": page_token(end) if end < len(records) else None,
        "dialect": "TAR family, exact dialect undetermined"
        if report["container"] == "tar"
        else ("ZIP family" if report["container"] == "zip" else "7z · non-solid"),
        "integrity": "Listing only. File contents have not been verified.",
    }


def _read_content(source, record, progress, destination=None):
    digest, done = hashlib.sha256(), 0
    while True:
        recovery.pulse(progress, "Read member", done, record["bytes"], record["path"])
        block = source.read(recovery.CHUNK)
        if not block:
            break
        done += len(block)
        check(done <= record["bytes"], "Member exceeded its recorded size")
        digest.update(block)
        if destination is not None:
            destination.write(block)
    check(done == record["bytes"], "Member content length differs from listing")
    return digest.hexdigest()


def _inspect(
    path,
    container,
    *,
    verify,
    members,
    progress,
    preflight=None,
    transaction=None,
    allow_auto=False,
):
    check(
        container in ("tar", "zip", "7z") or allow_auto and container == "auto",
        "Choose tar, zip or 7z explicitly",
    )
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
        # The native decoder inherits this descriptor. A buffered signature
        # read could leave the kernel offset ahead of a Python seek to zero.
        with os.fdopen(
            os.open(path, flags), "rb", buffering=0
        ) as raw, contextlib.ExitStack() as codecs:
            opened = os.fstat(raw.fileno())
            check(
                stat.S_ISREG(opened.st_mode) and recovery._native_path_matches(before, opened),
                "Archive changed while opening",
            )
            # Even wrapped TAR needs to replay the same original handle
            # after inspection. Its decoder itself can stay forward-only.
            recovery.require_seekable(raw)
            stream = recovery.MetadataBudget(
                raw, opened.st_size, MAX_METADATA_READ, MAX_METADATA_BYTES
            )
            if container == "auto":
                container = _detect(stream)
            wrapper = None
            if container == "tar":
                wrapper = _wrapper(stream.read(512))
                stream.seek(0)
                if wrapper:
                    wrapped = codecs.enter_context(_ForwardTar(raw, wrapper, progress))
                    stream = recovery.MetadataBudget(
                        wrapped, MAX_LOGICAL_BYTES, MAX_METADATA_READ, MAX_METADATA_BYTES
                    )
                archive = tarfile.open(
                    fileobj=stream,
                    mode="r:",
                    tarinfo=OrdinaryTarInfo,
                    encoding="utf-8",
                    errors="strict",
                )
                describe = tar_record
            elif container == "7z":
                archive = recovery.SevenArchive(stream, opened.st_size, limit=MAX_ENTRIES)
                describe = seven_record
            else:
                archive = zipfile.ZipFile(stream, mode="r")
                describe = zip_record
            inline = wrapper and verify and transaction is None
            replay = wrapper and transaction is not None
            observed = {}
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
                    if (
                        inline
                        and record["kind"] == "file"
                        and (not requested or record["path"] in requested)
                    ):
                        # The stream already has to decode this entry to reach
                        # the next header. Keep hashes separate until the full
                        # metadata-only listing has been bound to the review.
                        stream.metadata = False
                        try:
                            with archive.extractfile(info) as member:
                                observed[record["path"]] = _read_content(member, record, progress)
                        finally:
                            stream.metadata = True
                if container == "tar":
                    recovery.validate_tar_trailer(
                        archive, None if wrapper else opened.st_size, progress
                    )
                    if wrapper:
                        wrapped.finish()
                        if replay:
                            wrapped.replay()
                paths = {r["path"] for r in records if r["kind"] == "file"}
                check(requested <= paths, "Selection contains an absent or non-file member")
                check(
                    signature(os.fstat(raw.fileno())) == signature(opened),
                    "Archive changed during inspection",
                )
                if preflight:
                    preflight(records, list(signature(before)))
                stream.metadata = False

                def selected():
                    for record, info in zip(records, handles):
                        if record["kind"] == "file" and (
                            not requested or record["path"] in requested
                        ):
                            yield record, info

                def open_member(info):
                    return archive.extractfile(info) if container == "tar" else archive.open(info)

                cached = {}
                if transaction is not None:
                    # Small selections can be checked entirely before creating a partial.
                    # For larger selections compute the same proof while streaming the copy.
                    fits = sum(r["bytes"] for r, _ in selected()) <= recovery.CHUNK
                    if fits:
                        for record, info in selected():
                            recovery.pulse(
                                progress, "Check selection", len(cached), None, record["path"]
                            )
                            with open_member(info) as member:
                                data = member.read(record["bytes"] + 1)
                            check(
                                len(data) == record["bytes"],
                                "Member content length differs from listing",
                            )
                            cached[record["path"]] = data
                            record["observed_sha256"] = hashlib.sha256(data).hexdigest()
                    transaction.start(records, progress, fits)
                for record, info in selected() if verify else ():
                    if inline:
                        record["observed_sha256"] = observed[record["path"]]
                    else:
                        source = (
                            io.BytesIO(cached.pop(record["path"])) if cached else open_member(info)
                        )
                        sink = (
                            transaction.member(record) if transaction else contextlib.nullcontext()
                        )
                        with source as member, sink as destination:
                            record["observed_sha256"] = _read_content(
                                member, record, progress, destination
                            )
                    verified_bytes += record["bytes"]
                if replay:
                    wrapped.finish()
            check(
                signature(os.fstat(raw.fileno())) == signature(opened),
                "Archive changed during read",
            )
            check(
                signature(recovery.no_links(path).lstat()) == signature(before),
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
        **({"compression": wrapper, "decode_passes": 2 if replay else 1} if wrapper else {}),
        "source_signature": list(signature(before)),
        "state": "READ_COMPLETE",
        "selection": "selected" if requested else "all" if verify else "listing",
        "entries": records,
        "logical_bytes": logical,
        "files_hashed": sum("observed_sha256" in r for r in records),
        "bytes_hashed": verified_bytes,
        "metadata_bytes_read": stream.read_bytes,
        "integrity": "observed content only; no independent reference or authenticity",
        "metadata_scope": "descriptive only; no source metadata is applied",
    }


def _selected_paths(records, members):
    """File-only named selections include their implicit ancestor directories."""
    requested = set(members)
    paths = {}
    for record in records:
        name, kind = record["path"], record["kind"]
        if name == "." or (requested and name not in requested):
            continue
        components = name.split("/")
        for i in range(1, len(components)):
            paths["/".join(components[:i])] = ("directory", 0)
        paths[name] = (kind, record["bytes"])
    return paths


def _restore_paths(db, paths):
    recovery.create_path_table(db)
    db.executemany(
        "INSERT INTO paths VALUES (?, ?, ?, 1, ?, NULL, NULL)",
        (
            (name, unicodedata.normalize("NFC", name).casefold(), kind, size)
            for name, (kind, size) in paths.items()
        ),
    )
    db.commit()


def listing_hash(records, progress=None):
    digest = hashlib.sha256()
    for index, record in enumerate(records):
        if progress and index % 256 == 0:
            recovery.pulse(progress, "Check listing", index, len(records), "")
        digest.update(recovery.canonical(record) + b"\n")
    return digest.hexdigest()


def _review(path, container, output, members, records, source_signature, db):
    output = Path(output).absolute()
    consent = recovery.output_binding(Path(path).absolute(), output)
    check(
        list(signature(recovery.no_links(Path(path).absolute()).lstat())) == source_signature,
        "Archive changed after inspection",
    )
    facts = recovery.filesystem_facts(output.parent)
    check(
        "ltfs" not in str(facts.get("driver")).lower(),
        "Restore into an ordinary disk directory, not LTFS",
    )
    paths = _selected_paths(records, members)
    _restore_paths(db, paths)
    sizes = [size for kind, size in paths.values() if kind == "file"]
    total = sum(sizes)
    maximum = facts.get("max_file_bytes")
    check(
        maximum is None or max(sizes, default=0) <= maximum,
        "A selected member exceeds the destination file-size limit",
    )
    recovery.check_destination_paths(
        db,
        facts,
        output,
        alternate_outputs=(output.with_name("." + output.name + ".partial-" + "0" * 32),),
    )
    check(
        shutil.disk_usage(output.parent).free >= total + 16 * 1024**2,
        "Insufficient space for expanded data and restore overhead",
    )
    value = {
        "format": "ArchivistForeignDataRestoreReview/2",
        "source": consent["archive"],
        "source_signature": source_signature,
        "container": container,
        "output": consent["output"],
        "output_review": hashlib.sha256(recovery.canonical(consent)).hexdigest(),
        "parent_identity": consent["parent_identity"],
        "members": sorted(set(members)),
        "listing_sha256": listing_hash(records),
        "files": len(sizes),
        "directories": len(paths) - len(sizes),
        "logical_bytes": total,
        "metadata_policy": "data-only; no timestamps, modes, ACLs or other source metadata restored",
    }
    return {**value, "approval": hashlib.sha256(recovery.canonical(value)).hexdigest()}


def review_restore(path, container, output, *, members=(), progress=None):
    """Read-only review of the exact new destination and source selection."""
    members = tuple(members)
    # Plain TAR has no member content checksums. Even when timestamps alias,
    # an approved restore must deliver precisely the bytes selected at review.
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        review = {}

        def prepare(records, signature):
            review.update(_review(path, container, output, members, records, signature, db))

        listing = _inspect(
            path, container, verify=True, members=members, progress=progress, preflight=prepare
        )
        content = listing_hash(listing["entries"])
        return {
            **review,
            "selection_sha256": content,
            "approval": review["approval"] + "." + content,
        }


class _RestoreTransaction:
    """Owned partial output, explicit review and independent byte readback."""

    def __init__(self, path, container, output, members, approval, db):
        self.path = Path(path).absolute()
        self.container = container
        self.output = Path(output).absolute()
        self.members = members
        self.approval = approval
        self.db = db
        self.partial = None
        self.identities = {}

    def guard(self):
        check(
            recovery.directory_identity(self.output.parent) == self.review["parent_identity"],
            "Restore parent identity changed; partial output retained",
        )
        if self.partial is not None:
            check(
                recovery.directory_identity(self.partial) == self.partial_identity,
                "Restore partial directory identity changed",
            )

    def check_content(self, records):
        check(
            self.approval == self.review["approval"] + "." + listing_hash(records),
            "Restore review changed; selected content differs",
        )

    def prepare(self, records, source_signature):
        self.review = _review(
            self.path, self.container, self.output, self.members, records, source_signature, self.db
        )
        check(
            self.approval.partition(".")[0] == self.review["approval"]
            and recovery.sha_text(self.approval.partition(".")[2]),
            "Restore review changed; review and approve again",
        )

    def start(self, records, progress, content_ready):
        if content_ready:
            self.check_content(records)
        self.guard()
        candidate = self.output.with_name("." + self.output.name + ".partial-" + uuid.uuid4().hex)
        candidate.mkdir(mode=0o700)
        self.partial = candidate
        self.partial_identity = recovery.directory_identity(candidate)
        recovery.prepare_destination_directories(candidate, self.db, progress)
        self.guard()

    def target(self, name):
        self.guard()
        target = self.partial.joinpath(*recovery.parts(name))
        parent = target.parent
        wanted = self.partial_identity
        if parent != self.partial:
            relative = parent.relative_to(self.partial).as_posix()
            row = self.db.execute(
                "SELECT device,inode FROM restored_directories WHERE path=?", (relative,)
            ).fetchone()
            check(row is not None, "Unexpected restore parent")
            wanted = {"device": row[0], "inode": row[1], "platform": sys.platform}
        check(recovery.directory_identity(parent) == wanted, "Restore member parent changed")
        return target

    @contextlib.contextmanager
    def member(self, record):
        target = self.target(record["path"])
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(target, flags, 0o600), "wb") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
            written = os.fstat(stream.fileno())
        # Windows can finalise the modification time on close. Pin the path
        # after close, checking it still names the object we just wrote.
        visible = recovery.no_links(target).lstat()
        if sys.platform == "win32":
            check(
                stat.S_ISREG(visible.st_mode)
                and visible.st_nlink == 1
                and (visible.st_dev, visible.st_ino, visible.st_size)
                == (written.st_dev, written.st_ino, written.st_size),
                "Restored file identity changed while closing",
            )
        else:
            check(
                recovery._native_path_matches(visible, written),
                "Restored file identity changed while closing",
            )
        self.identities[record["path"]] = signature(visible)

    def publish(self, report, progress):
        self.check_content(report["entries"])
        for record in report["entries"]:
            if "observed_sha256" not in record:
                continue
            name = record["path"]
            target = self.target(name)
            check(
                signature(recovery.no_links(target).lstat()) == self.identities[name],
                "Restored file identity changed before readback",
            )
            check(
                recovery.file_hash(target, progress, "Read back restored file")
                == record["observed_sha256"],
                "Restored file readback differs",
            )
            check(
                signature(recovery.no_links(target).lstat()) == self.identities[name],
                "Restored file identity changed during readback",
            )
        check(
            len(self.identities) == self.review["files"] == report["files_hashed"]
            and report["bytes_hashed"] == self.review["logical_bytes"],
            "Restore readback scope differs from approved selection",
        )
        recovery.verify_destination_directories(self.partial, self.db, progress)
        for (name,) in self.db.execute(
            "SELECT path FROM paths WHERE kind='directory' ORDER BY length(path) DESC"
        ):
            recovery.sync_directory(self.partial.joinpath(*recovery.parts(name)))
        recovery.sync_directory(self.partial)
        self.guard()
        check(
            list(signature(recovery.no_links(self.path).lstat()))
            == self.review["source_signature"],
            "Archive changed before restore publication",
        )
        binding = recovery.output_binding(self.path, self.output)
        check(
            hashlib.sha256(recovery.canonical(binding)).hexdigest() == self.review["output_review"],
            "Restore destination changed before publication",
        )
        recovery.publish_new(self.partial, self.output)
        self.partial = None
        try:
            recovery.sync_directory(self.output.parent)
        except OSError as exc:
            exc.published_path = str(self.output)
            raise
        report["restore"] = {
            "state": "DATA_READBACK_VERIFIED",
            "output": str(self.output),
            "files": self.review["files"],
            "directories": self.review["directories"],
            "metadata_policy": self.review["metadata_policy"],
        }
        return report


def restore(path, container, output, *, members=(), approval=None, progress=None):
    """Publish a new data-only tree only after current approval and readback."""
    check(isinstance(approval, str) and bool(approval), "Explicit restore approval required")
    members = tuple(members)
    with contextlib.closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        transaction = _RestoreTransaction(path, container, output, members, approval, db)
        try:
            result = _inspect(
                path,
                container,
                verify=True,
                members=members,
                progress=progress,
                preflight=transaction.prepare,
                transaction=transaction,
            )
            return transaction.publish(result, progress)
        except BaseException as exc:
            if transaction.partial is not None:
                exc.partial_path = str(transaction.partial)
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--format", required=True, choices=("tar", "zip", "7z"))
    parser.add_argument(
        "--verify", action="store_true", help="Read regular files and report hashes"
    )
    parser.add_argument(
        "--member", action="append", default=[], help="Exact logical file path to verify"
    )
    parser.add_argument("--to", type=Path, help="New directory for data-only restore")
    parser.add_argument(
        "--data-only", action="store_true", help="Explicitly accept source metadata loss"
    )
    parser.add_argument("--yes", action="store_true", help="Approve the displayed restore review")
    args = parser.parse_args(argv)
    try:
        if args.to is not None:
            check(args.data_only, "Restore requires explicit --data-only metadata policy")
            review = review_restore(args.archive, args.format, args.to, members=args.member)
            replay = [
                sys.executable,
                str(Path(__file__).absolute()),
                review["source"],
                "--format",
                args.format,
                "--to",
                review["output"],
                "--data-only",
            ]
            for member in review["members"]:
                replay.append("--member=" + member)
            display = {
                key: value
                for key, value in review.items()
                if key not in ("approval", "output_review")
            }
            print(json.dumps({**display, "argv": replay}, indent=2), file=sys.stderr)
            check(
                args.yes
                or (sys.stdin.isatty() and input("Approve this restore? [no]: ").strip() == "YES"),
                "Restore approval declined; no output created",
            )
            result = restore(
                args.archive, args.format, args.to, members=args.member, approval=review["approval"]
            )
        else:
            check(not args.yes and not args.data_only, "Restore options require --to")
            result = inspect(args.archive, args.format, verify=args.verify, members=args.member)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    except (recovery.RecoveryError, OSError, sqlite3.Error) as exc:
        if getattr(exc, "published_path", None):
            print(
                "Restore published but final directory sync failed: " + exc.published_path,
                file=sys.stderr,
            )
        if getattr(exc, "partial_path", None):
            print("Partial restore retained: " + exc.partial_path, file=sys.stderr)
        parser.exit(1, "Inspection refused: " + str(exc) + "\n")
    except KeyboardInterrupt as exc:
        if getattr(exc, "partial_path", None):
            print("Partial restore retained: " + exc.partial_path, file=sys.stderr)
        parser.exit(130, "Inspection cancelled\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
