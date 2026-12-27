"""Explicit bounded compression experiments; no extension-based savings guarantees."""

from __future__ import annotations

from . import compression, composition, membership, recovery, resources, seven
from . import codec_pipes, execution_evidence
from contextlib import closing
import errno
import gzip
import io
import zipfile
import hashlib
import json
import os
import shutil
import subprocess
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass
import time
import tarfile
from pathlib import Path
from .artifacts import source_check, tar_info, TAR_FORMATS
from . import native_command_recipes
from .content_signatures import inspect_prefix
from .util import (
    Problem,
    canonical,
    digest,
    root_identity,
    no_links,
    now,
    regular_source,
    require,
    uid,
)


CODEC_TIMEOUT = 180


class _Comparison:
    """Compare incrementally and still drain a mismatched stream through EOF."""

    def __init__(self, data):
        self.view = memoryview(data)
        self.offset = 0
        self.equal = True

    def write(self, chunk):
        end = self.offset + len(chunk)
        self.equal = self.equal and chunk == self.view[self.offset : end]
        self.offset = end

    def matches(self):
        return self.equal and self.offset == len(self.view)


def _matches(stream, data, progress=None):
    compared = _Comparison(data)
    while True:
        if progress is not None:
            progress.check()
        chunk = stream.read(recovery.CHUNK)
        if not chunk:
            return compared.matches()
        compared.write(chunk)


def _feed(stream, payload):
    try:
        with stream:
            stream.write(payload)
    except OSError as exc:
        # Windows may report EINVAL when the child exits before stdin drains.
        if isinstance(exc, BrokenPipeError) or (os.name == "nt" and exc.errno == errno.EINVAL):
            return False
        raise
    return True


def _drain(stream, consume):
    while chunk := stream.read(recovery.CHUNK):
        consume(chunk)


def _threaded_exchange(proc, payload, check, readers):
    # Windows pipe handles cannot be polled by a socket selector. Keep the
    # calling thread available for cancellation while the child is stalled.
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="sample") as worker:
        try:
            try:
                sent = worker.submit(_feed, proc.stdin, payload)
                pending = {sent}
                for stream, consume in readers:
                    pending.add(worker.submit(_drain, stream, consume))
            except RuntimeError as exc:
                raise Problem(
                    "SAMPLE_LIMIT", "Cannot start codec workers. Free resources and retry."
                ) from exc
            while pending:
                check()
                done, pending = wait(pending, timeout=0.1, return_when=FIRST_EXCEPTION)
                for task in done:
                    task.result()
            return sent.result()
        except BaseException:
            # Release blocked workers before the executor joins them.
            if proc.poll() is None:
                proc.kill()
            raise


def _exchange(proc, payload, check, readers):
    if not codec_pipes.POLLABLE:
        return _threaded_exchange(proc, payload, check, readers)
    with closing(codec_pipes.PipeWriter(proc.stdin, check, readers)) as writer:
        sent = True
        try:
            writer.write(payload)
        except BrokenPipeError:
            sent = False
        writer.finish()
        return sent


def run_codec(arguments, payload, progress, *, expected=None):
    deadline = time.monotonic() + CODEC_TIMEOUT
    errors = bytearray()
    output = io.BytesIO() if expected is None else _Comparison(expected)

    def check():
        progress.check()
        require(
            time.monotonic() < deadline,
            "SAMPLE_TIMEOUT",
            "Codec experiment exceeded its time limit",
        )

    def diagnostic(chunk):
        errors.extend(chunk[: 4096 - len(errors)])

    with execution_evidence.start(
        arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as proc:
        try:
            sent = _exchange(
                proc, payload, check, ((proc.stderr, diagnostic), (proc.stdout, output.write))
            )
            code = codec_pipes.wait_for_exit(proc, check)
            require(
                code == 0 and sent,
                "SAMPLE_CODEC",
                "Codec experiment failed",
                error=errors.decode(errors="replace"),
            )
            if expected is None:
                return output.getvalue()
            require(
                output.matches(),
                "SAMPLE_ROUNDTRIP",
                "Compression sample round trip differs",
                codec="zstd",
            )
        finally:
            if proc.poll() is None:
                proc.kill()


# Model the input, Python rows, framing, encoder output and verification
# buffers together. This is an admission estimate, never a preallocation.
_TRIAL_COPIES = 8


def _trial_bytes(payload, files, names=0):
    # Allow a TAR record, end blocks, per-entry header, extended records,
    # rounding and data padding. Container entries also retain name tables.
    overhead = tarfile.RECORDSIZE + (2 + 5 * files) * tarfile.BLOCKSIZE + 2 * names
    return _TRIAL_COPIES * (payload + overhead)


def _trial_room():
    budget = resources.window(fresh=True)
    return max(
        0, min(resources.ADDRESSABLE, budget.working) - resources.image_claims.pending("ram")
    )


def automatic_read():
    """Round down within the live cache budget to stabilize repeated reviews."""
    available = max(1024, resources.window(fresh=True).cache)
    return 1 << (available.bit_length() - 1)


def _partial_windows(store, package, maximum, progress, *, linked):
    """Cost a partial trial before materialising its selected observations."""
    room = _trial_room()
    fixed = _trial_bytes(0, 0)
    prefix = composition.SAMPLE_PREFIX
    per_file = _trial_bytes(prefix, 1) - fixed
    slots = max(1, min(maximum // prefix, (room - fixed) // per_file))
    require(room >= _trial_bytes(1, 1), "SAMPLE_LIMIT", "Insufficient memory for one trial file")
    basis, chosen = composition.select_files(
        store, package["plan_id"], package["id"], maximum, slots, progress, linked=linked
    )
    require(chosen, "EMPTY_SAMPLE", "No nonempty files in this package")
    namespace = store.one(
        "SELECT namespace FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
        (package["plan_id"], package["snapshot_id"]),
    )["namespace"]
    count = sum(map(len, chosen.values()))
    names = (len(namespace.encode()) + 1) * count
    for group in chosen.values():
        for node in group:
            if progress:
                progress.check()
            names += len(store.path(node).encode())
    available = (room - _trial_bytes(0, count, names)) // _TRIAL_COPIES
    require(
        available >= count,
        "SAMPLE_LIMIT",
        "The selected names and file headers exceed available memory. Review a smaller read.",
    )
    # Stabilise the approval under small fluctuations in observed headroom.
    if available < maximum:
        maximum = max(count, 1 << (available.bit_length() - 1))
    windows = composition.sample_windows(store, basis, chosen, maximum, progress)
    amount = sum(n for _, regions in windows for _, n in regions)
    return basis, windows, _trial_bytes(amount, len(windows), names)


def _whole_windows(store, package, maximum, progress, *, optional=False):
    """Decide full coverage from catalogue data before opening any source file."""
    files, length = package["file_count"], package["logical_bytes"]
    room = _trial_room()

    def insufficient(reason):
        if optional:
            return None
        raise Problem(
            "SAMPLE_WHOLE",
            reason + " You can also choose a sample.",
            files=files,
            bytes=length,
            limit=maximum,
            available_trial_bytes=room,
        )

    if length > maximum:
        return insufficient(
            f"This package needs {length:,} bytes. Increase the {maximum:,}-byte read limit."
        )
    if _trial_bytes(length, files) > room:
        return insufficient(f"The data and headers for {files:,} files exceed available memory.")
    prefix = store.one(
        "SELECT namespace FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
        (package["plan_id"], package["snapshot_id"]),
    )["namespace"]
    prefix_size = len(prefix.encode()) + 1
    groups, windows = {}, []
    names = count = total = 0
    with membership.ordered(store, package["plan_id"], package["id"]) as rows:
        for row in rows:
            if progress:
                progress.check()
            size = row["size"]
            count += 1
            total += size
            names += prefix_size + len(store.observed_path(row).encode())
            require(count <= files and total <= length, "SAMPLE_WHOLE", "Package totals changed")
            if _trial_bytes(length, files, names) > room:
                return insufficient("The data, headers and member names exceed available memory.")
            if row["mtime_ns"] is None:
                return insufficient("A full trial needs known modification times.")
            band = composition.include(groups, size, row["class"], row["extension"], row["name"])
            if size:
                windows.append((dict(row, band=band), [(0, size)]))
    require(
        (count, total) == (package["file_count"], package["logical_bytes"]),
        "SAMPLE_WHOLE",
        "Package membership no longer matches the selected plan.",
    )
    # The measurement buffer uses contiguous bands. The TAR framer restores
    # writer order from node IDs and adds headers for the empty files.
    windows.sort(key=lambda item: item[0]["band"])
    return composition.describe(groups), windows, _trial_bytes(length, files, names)


@dataclass(frozen=True)
class _Methods:
    executable: str | None
    choices: list
    selected: tuple
    extra: tuple | None
    compare_common: bool


def _inputs(
    store, plan_id, package_id, max_bytes, trial=None, progress=None, *, whole=False, planned=False
):
    if max_bytes is None:
        max_bytes = automatic_read()
    require(
        type(max_bytes) is int and 1024 <= max_bytes <= resources.ADDRESSABLE,
        "SAMPLE_LIMIT",
        "Choose an addressable read allowance of at least 1 KiB",
    )
    require(
        isinstance(plan_id, str) and isinstance(package_id, str),
        "SAMPLE_PACKAGE",
        "Select a payload package",
    )
    package = store.one("SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, package_id))
    require(package and package["kind"] == "data", "SAMPLE_PACKAGE", "Select a payload package")
    src = store.one(
        "SELECT s.* FROM snapshots sn JOIN sources s ON s.id=sn.source_id WHERE sn.id=?",
        (package["snapshot_id"],),
    )
    require(
        not json.loads(src["identity"]).get("unbound"),
        "SOURCE_UNBOUND",
        "Bind the source before reading samples",
    )
    extra = None
    if trial is not None:
        require(
            isinstance(trial, dict)
            and "codec" in trial
            and set(trial) <= {"codec", "level"}
            and trial["codec"] != "auto"
            and ("level" not in trial or type(trial["level"]) is int),
            "SAMPLE_TRIAL",
            "Choose a trial method and optionally its level",
        )
        extra = compression.recipe(trial["codec"], trial.get("level"))
    require(
        type(whole) is bool and type(planned) is bool and not (whole and planned),
        "SAMPLE_WHOLE",
        "Choose one measurement mode",
    )
    compare_common = not (whole or planned)
    needs_zstd = package["codec"] == "zstd" or (extra and extra[0] == "zstd")
    exe = shutil.which("zstd") if needs_zstd or compare_common else None
    require(
        not needs_zstd or exe,
        "ZSTD_MISSING",
        "Install zstd to sample the requested methods",
    )
    experiments = [("gzip", 3), ("gzip", 6)] if compare_common else []
    if exe and compare_common:
        experiments.extend(("zstd", level) for level in (1, 3, 6))
    selected = compression.recipe(package["codec"], package["level"])
    for choice in (selected, extra, ("none", 0) if compare_common else None):
        if choice and choice not in experiments:
            experiments.append(choice)
    for codec, _ in experiments:
        if codec in recovery.TAR_FILTERS or codec == "7z-lzma2":
            try:
                recovery.wrapper_module("xz" if codec == "7z-lzma2" else codec)
            except recovery.RecoveryError as exc:
                require(False, "CODEC_MISSING", str(exc))
    # The methods share one read. Their count must not exclude affordable files.
    complete = _whole_windows(store, package, max_bytes, progress, optional=not whole)
    if complete:
        basis, windows, required = complete
    else:
        basis, windows, required = _partial_windows(
            store, package, max_bytes, progress, linked=selected[0] in composition.LINKED
        )
    require(windows, "EMPTY_SAMPLE", "No nonempty files in this package")
    return (
        package,
        src,
        windows,
        _Methods(exe, experiments, selected, extra, compare_common),
        basis,
        complete is not None,
        required,
    )


def _selection_digest(store, windows, progress):
    """Match the canonical JSON list without duplicating its full set of paths."""
    checksum = hashlib.sha256(b"[")
    for index, (row, regions) in enumerate(windows):
        if progress:
            progress.check()
        if index:
            checksum.update(b",")
        checksum.update(canonical([row["id"], store.path(row["id"]), regions]))
    checksum.update(b"]")
    return checksum.hexdigest()


def review(store, args, progress=None, *, session=None):
    value, _ = _prepare(store, args, progress, session=session)
    return value


def _prepare(store, args, progress, *, session):
    """Resolve actual read intervals from the offline catalogue only."""
    require(
        set(args) <= {"plan_id", "package_id", "max_bytes", "trial", "whole", "planned"},
        "ARGUMENTS",
        "Unknown sample field",
    )
    allowance = args["max_bytes"] if "max_bytes" in args else automatic_read()
    require(type(allowance) is int, "SAMPLE_LIMIT", "Supply a whole-byte read allowance")
    package, src, windows, methods, basis, whole, required = _inputs(
        store,
        args.get("plan_id"),
        args.get("package_id"),
        allowance,
        args.get("trial"),
        progress,
        whole=args.get("whole", False),
        planned=args.get("planned", False),
    )
    control = session[0] if session else store
    value = {
        "operation": "sample",
        "arguments": dict(args, plan_id=session[1]) if session else args,
        "workspace": str(control.root),
        "workspace_identity": root_identity(control.root),
        "plan_fingerprint": store.need("plans", args["plan_id"])["fingerprint"],
        "logical_id": package["logical_id"],
        "source": src["root"],
        "source_identity": digest(src["identity"]),
        "files": len(windows),
        "population": basis,
        "read_bytes": sum(n for _, regions in windows for _, n in regions),
        "selection_sha256": _selection_digest(store, windows, progress),
        "zstd": methods.executable,
        "whole": whole,
        "experiments": [{"codec": codec, "level": level} for codec, level in methods.choices],
        "effect": "Read every nonempty file once. Compare all listed settings in memory and save the measurements in this workspace. No archive is written."
        if whole and methods.compare_common
        else "Read all nonempty original files in this package once. Measure the planned setting and any selected comparison in RAM. Keep the result in this workspace. No archive is written."
        if whole
        else "The complete package does not fit the trial limits. Estimate from the selected regions using only the requested settings. Unread files may differ."
        if args.get("planned")
        else "Read the selected original files once per region and save measurements in the workspace. No plan or archive changes.",
    }
    if session:
        value["memory_project"] = dict(project=session[2], root=src["root"])
        value["effect"] = (
            "Read the reviewed original bytes once. Keep measurements in the temporary project "
            "and the report in local history. Save a new copy to take the results with you."
        )
    # Approval binds the exact regions and decisions. An allowance that still
    # produces those same reads may change with memory pressure.
    reviewed = {
        **value,
        "approval": digest(value),
        "read_allowance_bytes": allowance,
        "estimated_working_bytes": required,
    }
    return reviewed, (package, src, windows, methods, basis, whole)


def _measure(data, codec, level, exe, version, progress, lengths=None, names=None):
    start = time.perf_counter()
    if codec == "none":
        encoded = data
        label = "Input bytes, no wrapper or TAR framing"
    elif codec == "gzip":
        if lengths:
            # Widely separated members must not gain dictionary matches simply
            # because the sampler removed the intervening original bytes.
            offset = 0
            encoded = bytearray()
            for length in lengths:
                progress.check()
                encoded.extend(
                    gzip.compress(data[offset : offset + length], compresslevel=level, mtime=0)
                )
                offset += length
            label = "Python gzip / independent windows per distant member"
        else:
            encoded = gzip.compress(data, compresslevel=level, mtime=0)
            label = "Python gzip / linked zlib"
    elif codec == "zstd":
        threads = resources.zstd_threads(len(data), level)
        encoded = run_codec(native_command_recipes.zstd_encode(exe, level, threads), data, progress)
        label = version
    elif codec in recovery.TAR_FILTERS:
        module = recovery.wrapper_module(codec)
        encoded = (
            module.compress(data, preset=level)
            if codec == "xz"
            else module.compress(data, compresslevel=level)
        )
        label = "Python " + module.__name__
    elif codec in recovery.SEVEN_METHODS:
        stream = io.BytesIO()
        writer = seven.Writer(stream, codec, level)
        source = io.BytesIO(data)
        for index, length in enumerate(lengths or [len(data)]):
            progress.check()
            writer.add(names[index] if names else str(index), length, source)
        compressed = stream.tell() - 32
        writer.finish()
        encoded = stream.getvalue()
        label = "7z non-solid / " + ("Copy" if codec == "7z-copy" else "Python lzma")
    else:
        stream = io.BytesIO()
        with zipfile.ZipFile(
            stream,
            "w",
            compression=recovery.ZIP_METHODS[codec],
            compresslevel=level if codec == "zip-deflate" else None,
        ) as archive:
            offset = 0
            for index, length in enumerate(lengths or [len(data)]):
                archive.writestr(
                    names[index] if names else str(index),
                    memoryview(data)[offset : offset + length],
                )
                offset += length
            compressed = sum(member.compress_size for member in archive.infolist())
        encoded = stream.getvalue()
        label = "Python zipfile, one member per sampled file"
    elapsed = time.perf_counter() - start
    progress.check()
    start = time.perf_counter()
    if codec == "zstd":
        run_codec(native_command_recipes.zstd_decode(exe), encoded, progress, expected=data)
    elif codec in recovery.CONTAINER_METHODS:
        archive = (
            recovery.SevenArchive(io.BytesIO(encoded), len(encoded), codec)
            if codec in recovery.SEVEN_METHODS
            else zipfile.ZipFile(io.BytesIO(encoded))
        )
        with archive:
            entries = archive.infolist()
            sizes = lengths or [len(data)]
            require(len(entries) == len(sizes), "SAMPLE_ROUNDTRIP", "Unexpected member count")
            offset = 0
            view = memoryview(data)
            for entry, length in zip(entries, sizes):
                with archive.open(entry) as member:
                    require(
                        _matches(member, view[offset : offset + length], progress),
                        "SAMPLE_ROUNDTRIP",
                        "Member length or content differs",
                        codec=codec,
                    )
                offset += length
            require(offset == len(data), "SAMPLE_ROUNDTRIP", "Incomplete container sample")
    elif codec != "none":
        reader = gzip if codec == "gzip" else module
        with reader.open(io.BytesIO(encoded), "rb") as stream:
            require(
                _matches(stream, data, progress),
                "SAMPLE_ROUNDTRIP",
                "Compression sample round trip differs",
                codec=codec,
            )
    duration = time.perf_counter() - start
    return {
        "codec": codec,
        "level": level,
        "input_bytes": len(data),
        "output_bytes": len(encoded),
        "encoded_payload_bytes": compressed
        if codec in recovery.CONTAINER_METHODS
        else len(encoded),
        "encoded_input_ratio": len(encoded) / len(data),
        "encode_seconds": elapsed,
        "decode_seconds": duration,
        "roundtrip_sha256": hashlib.sha256(data).hexdigest(),
        "implementation": label,
        **({"threads": threads} if codec == "zstd" else {}),
    }


def _framed(band, block):
    """Reproduce PAX repetition and padding when entire small files fit the review."""
    if len(block) > 4096 * len(band["lengths"]) or band["paths"] > 256 * 1024 or band["partial"]:
        return None
    return _pax(band["nodes"], block)


def _pax(nodes, block):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as archive:
        stream = io.BytesIO(block)
        for name, node in nodes:
            header = tar_info(
                name, node["mode"] if node["mode"] is not None else 0o644, node["mtime_ns"], "pax"
            )
            header.size = node["size"]
            archive.addfile(header, stream)
    return out.getvalue()


def _ordered_frame(
    store, package, namespace, data, bands, dialect, progress, *, need_tar, claim, working
):
    """Reassemble approved bytes in writer order. Omit gaps and use the observed lengths."""
    count = package["file_count"]
    if not composition.stream_coverage(len(data), package["logical_bytes"]):
        return None
    names = sum(band["paths"] for band in bands.values())
    if not claim.resize(max(claim.amount, _trial_bytes(len(data), count, names)), working):
        return None
    entries = {}
    offset = 0
    for band in bands.values():
        for (name, node), length in zip(band["nodes"], band["lengths"]):
            progress.check()
            if not composition.stream_coverage(length, node["size"]):
                return None
            entries[node["id"]] = name, dict(node, size=length), offset
            offset += length
    require(offset == len(data), "SAMPLE_ROUNDTRIP", "Sample layout differs from the population")
    if len(entries) < count:
        # Empty members are absent from the byte sample but still cost headers.
        with membership.ordered(store, package["plan_id"], package["id"]) as rows:
            for item in rows:
                progress.check()
                if item["size"] == 0:
                    name = namespace + "/" + store.observed_path(item)
                    names += len(name.encode())
                    need = _trial_bytes(len(data), count, names)
                    if need > claim.amount and not claim.resize(need, working):
                        return None
                    entries[item["id"]] = (name, dict(item), None)
    if len(entries) != count:
        return None
    members = [(name, node["size"]) for name, node, _ in entries.values()]
    if not need_tar:
        # Each ZIP/7z member has an independent stream. No TAR image is read.
        return None, hashlib.sha256(data).hexdigest(), members
    frame = io.BytesIO()
    slices = []
    payload = memoryview(data)
    for ident in sorted(entries):
        progress.check()
        name, node, start = entries[ident]
        if node["mtime_ns"] is None:
            return None
        header = tar_info(
            name, node["mode"] if node["mode"] is not None else 0o644, node["mtime_ns"], dialect
        )
        size = header.size = node["size"]
        try:
            raw = header.tobuf(TAR_FORMATS[dialect], "utf-8", "strict")
        except (ValueError, OverflowError):
            # The ordinary planner owns format refusals. Other trials can still be displayed.
            return None
        frame.write(raw)
        if start is not None:
            slices.append((start, frame.tell(), size))
            frame.write(payload[start : start + size])
            frame.write(bytes((-size) % 512))
    frame.write(bytes(1024))
    frame.write(bytes((-frame.tell()) % tarfile.RECORDSIZE))
    if frame.tell() * _TRIAL_COPIES > claim.amount:
        return None
    framed = frame.getvalue()
    checked = hashlib.sha256()
    for start, pos, size in sorted(slices):
        progress.check()
        block = memoryview(framed)[pos : pos + size]
        require(
            block == payload[start : start + size],
            "SAMPLE_ROUNDTRIP",
            "TAR data differs from approved bytes",
        )
        checked.update(block)
    return framed, checked.hexdigest(), members


def _stream_experiment(data, frame, bands, codec, level, exe, version, progress, logical):
    # One codec pass including headers and padding. Verify the decoded stream.
    raw, payload_digest, members = frame
    container = codec in recovery.CONTAINER_METHODS
    if container:
        # ZIP and non-solid 7z restart for each file. Keep sample order, actual
        # names and every empty member. A permutation does not change byte cost.
        names, lengths = zip(*members)
        result = _measure(data, codec, level, exe, version, progress, lengths, names)
        extra = {}
    elif codec == "none":
        result = _measure(data, codec, level, exe, version, progress)
        extra = {
            "framed_input_bytes": len(raw),
            "framed_roundtrip_sha256": hashlib.sha256(raw).hexdigest(),
        }
    else:
        result = _measure(raw, codec, level, exe, version, progress)
        extra = {
            "framed_input_bytes": len(raw),
            "framed_roundtrip_sha256": result["roundtrip_sha256"],
        }
    measured = len(raw) if codec == "none" else result["output_bytes"]
    coverage = {
        key: {"input_bytes": sum(band["lengths"]), "files": len(band["nodes"])}
        for key, band in bands.items()
    }
    seen = sum(row["input_bytes"] for row in coverage.values())
    return {
        **result,
        **extra,
        "roundtrip_sha256": payload_digest,
        "input_bytes": seen,
        "encoded_input_ratio": result["output_bytes"] / seen,
        "bands": coverage,
        **composition.stream_projection(measured, seen, logical, container=container),
    }


def _period(block, regions):
    """Accept only a pattern that agrees byte-for-byte at every reviewed offset."""
    if len(regions) < 3:
        return None
    start, length = max(regions, key=lambda r: r[1])
    index = sum(n for off, n in regions if off < start)
    section = bytes(block[index : index + length])
    width = section.find(section[: length // 3], 1)
    if width < 1 or width > len(block) // 2:
        return None
    tile = section[:width]
    shift = -start % width
    tile = tile[shift:] + tile[:shift]
    index = 0
    for offset, count in regions:
        shift = offset % width
        expected = tile * ((count + shift + width - 1) // width)
        if block[index : index + count] != expected[shift : shift + count]:
            return None
        index += count
    return tile if index == len(block) else None


def _member_frames(band, block, group):
    """Test a recurring header or footer only on whole equal-sized records."""
    files = len(band["lengths"])
    width = band["lengths"][0]
    if (
        band["partial"]
        or not composition.record_sample(group, files, width)
        or len(set(band["lengths"])) > 1
        or band["paths"] > 32768
    ):
        return None
    edge = width // 4
    if not any(
        all(
            block[i + pos : i + pos + edge] == block[pos : pos + edge]
            for i in range(width, len(block), width)
        )
        for pos in (0, width - edge)
    ):
        return None
    half = files // 2
    prefix = _pax(band["nodes"][:half], block[: half * width])
    full = _pax(band["nodes"], block)
    return (prefix, full) if len(prefix) + len(full) <= 1048576 else None


def _experiment(data, bands, basis, codec, level, exe, version, progress, dialect):
    results = {}
    offset = 0
    verified = hashlib.sha256()
    for name, band in bands.items():
        progress.check()
        end = offset + sum(band["lengths"])
        block = memoryview(data)[offset:end]
        lengths = band["lengths"]
        if codec == "gzip":
            header = 1536 if dialect == "pax" else 512
            if not any(node["size"] + header >= 32768 for _, node in band["nodes"]):
                lengths = None
        part = _measure(block, codec, level, exe, version, progress, lengths)
        # Test either a matching pattern or two independently encoded halves.
        # Bound diagnostic work to one extra MiB per recipe. No rereads
        # and no inferred history across independent streams or distinct bands.
        group = basis["groups"][name]
        if (
            codec in composition.GROWTH_CODECS
            and (codec != "bzip2" or len(block) < 100000 * level)
            and group["files"] == 1
            and 32768 <= len(block) <= 1048576
            and group["bytes"] > len(block)
            and part["encoded_payload_bytes"] * 4 < len(block) * 3
            and not any("diagnostic_seconds" in value for value in results.values())
        ):
            started = time.perf_counter()
            tile = (
                _period(block, band["regions"])
                if codec in ("gzip", "zip-deflate", "bzip2")
                else None
            )
            if tile:
                # A model of consecutive repetitions, never evidence of having
                # observed the gaps. Retain only lengths, not the pattern.
                part["period_bytes"] = len(tile)
                lengths = composition.repeat_lengths(group["bytes"], codec, level)
                segments = ((tile * ((n + len(tile) - 1) // len(tile)))[:n] for n in lengths)
                field = "repeat_costs"
            else:
                half = len(block) // 2
                segments = (block[:half], block[half:])
                field = "half_payload_bytes"
            part[field] = []
            for segment in segments:
                progress.check()
                test = _measure(segment, codec, level, exe, version, progress)
                part[field].append(test["encoded_payload_bytes"])
            part["diagnostic_seconds"] = time.perf_counter() - started
        # _measure has compared every decoded byte with this input.
        verified.update(block)
        part["mean_path_bytes"] = round(band["paths"] / len(band["lengths"]))
        part["files"] = len(band["lengths"])
        if codec in recovery.SEVEN_METHODS:
            part["mean_path_bytes"] = round(
                sum(len(path.encode("utf-16-le")) for path, _ in band["nodes"]) / part["files"]
            )
        if dialect == "pax" and codec not in recovery.CONTAINER_METHODS and codec != "none":
            if "framed" not in band:
                band["framed"] = _framed(band, block)
            if band["framed"]:
                frame = _measure(band["framed"], codec, level, exe, version, progress)
                part["framed_bytes"] = frame["output_bytes"]
            elif len(bands) == 1 and codec in composition.LINKED:
                if "member_frames" not in band:
                    band["member_frames"] = _member_frames(band, block, group)
                pair = band["member_frames"]
                if pair and (codec != "bzip2" or len(pair[1]) < 100000 * level):
                    started = time.perf_counter()
                    for field, raw in zip(("prefix_bytes", "framed_bytes"), pair):
                        progress.check()
                        part[field] = _measure(raw, codec, level, exe, version, progress)[
                            "output_bytes"
                        ]
                    part["diagnostic_seconds"] = time.perf_counter() - started
        results[name] = part
        offset = end
    require(offset == len(data), "SAMPLE_ROUNDTRIP", "Incomplete sample coverage")
    total = sum(p["output_bytes"] for p in results.values())
    return {
        "codec": codec,
        "level": level,
        "input_bytes": len(data),
        "output_bytes": total,
        "encoded_input_ratio": total / len(data),
        "roundtrip_sha256": verified.hexdigest(),
        "implementation": part["implementation"],
        **({"threads": max(p["threads"] for p in results.values())} if codec == "zstd" else {}),
        "encode_seconds": sum(p["encode_seconds"] for p in results.values()),
        "decode_seconds": sum(p["decode_seconds"] for p in results.values()),
        "bands": results,
        **composition.project(basis, codec, dialect, results, level=level),
    }


def _recommend(results):
    smallest = min(r["forecast_encoded_bytes"] for r in results)
    close = [r for r in results if r["forecast_encoded_bytes"] * 100 <= smallest * 102]
    choice = min(close, key=lambda r: r["encode_seconds"] + r["decode_seconds"])
    contenders = [
        {k: r[k] for k in ("codec", "level", "forecast_encoded_bytes")}
        for r in sorted(close, key=lambda item: item["forecast_encoded_bytes"])
    ]
    tied = sum(r["forecast_encoded_bytes"] == smallest for r in close)
    criterion = (
        "Fastest measured encode plus decode within 2% of the smallest projected archive "
        "among tested settings. Timings include startup and vary between runs."
    )
    if tied > 1:
        criterion = (
            f"{tied} settings tie for the smallest projection. "
            "Their full archive sizes may differ. " + criterion
        )
    return {
        "codec": choice["codec"],
        "level": choice["level"],
        "forecast_encoded_bytes": choice["forecast_encoded_bytes"],
        "minimum_forecast_bytes": smallest,
        "within_two_percent": contenders,
        "minimum_ties": tied,
        "criterion": criterion,
    }


def _projection_record(report):
    """Keep the evidence needed for offline replay. Job history owns the detailed report."""
    fields = (
        "id",
        "logical_id",
        "namespace",
        "tar_format",
        "logical_bytes",
        "sample_bytes",
        "sample_sha256",
        "sampled_files",
        "total_files",
        "population",
    )
    record = {name: report[name] for name in fields}
    bands = (
        "files",
        "input_bytes",
        "encoded_payload_bytes",
        "mean_path_bytes",
        "framed_bytes",
        "half_payload_bytes",
        "prefix_bytes",
        "period_bytes",
        "repeat_costs",
    )
    keep = (
        "codec",
        "level",
        "input_bytes",
        "output_bytes",
        "roundtrip_sha256",
        "forecast_encoded_bytes",
        "recorded_layout",
        "projection_method",
        "framed_input_bytes",
        "framed_roundtrip_sha256",
        "planned",
        "trial",
    )
    results = []
    for trial in report["results"]:
        row = {name: trial[name] for name in keep if name in trial}
        if trial.get("projection_method"):
            for key in (
                "no_further_savings_bytes",
                "linear_forecast_bytes",
                "shared_history_adjustment_bytes",
                "projected_framed_groups_bytes",
                "projected_data_bytes",
                "assumed_framing_bytes",
            ):
                row[key] = trial[key]
        row["bands"] = {
            key: {k: band[k] for k in bands if k in band} for key, band in trial["bands"].items()
        }
        results.append(row)
    return dict(record, format="ArchivistProjection/1", results=results)


def apply(store, args, progress, *, commit=True, session=None):
    request = dict(args)
    expected = request.pop("_checked_sample")
    reviewed, inputs = _prepare(store, request, progress, session=session)
    require(
        reviewed["approval"] == expected,
        "APPROVAL",
        "The selected regions, project or settings changed. Review the measurement again.",
    )
    with resources.image_claims.claim("ram") as claim:
        budget = resources.window(fresh=True)
        working = min(resources.ADDRESSABLE, budget.working)
        require(
            claim.resize(reviewed["estimated_working_bytes"], working),
            "SAMPLE_LIMIT",
            "The reviewed trial no longer fits in memory. Review a smaller read or free memory.",
            selected_bytes=reviewed["read_bytes"],
            available_bytes=budget.available,
        )
        report = _sample(
            store,
            request["plan_id"],
            request["package_id"],
            progress,
            inputs,
            claim,
            working,
        )
    remember(store, args["plan_id"], observation(report))
    if commit:
        store.commit()
    return report


def observation(report):
    return report["package_id"], report["created"], _projection_record(report)


def remember(store, plan_id, observation):
    """Keep advisory evidence against the local plan, including after offline replay."""
    package_id, created, report = observation
    package = store.one(
        "SELECT logical_id FROM packages WHERE plan_id=? AND id=?", (plan_id, package_id)
    )
    require(
        package and package["logical_id"] == report["logical_id"],
        "MEASUREMENT",
        "The measured package no longer matches the plan",
    )
    store.db.execute(
        "INSERT INTO measurements VALUES (?,?,?,?,?)",
        (
            report["id"],
            plan_id,
            package_id,
            created,
            canonical(report).decode(),
        ),
    )


def _sample(store, plan_id, package_id, progress, inputs, claim, working):
    package, src, windows, methods, basis, whole = inputs
    experiments, exe = methods.choices, methods.executable
    from .planning import Policy

    policy = Policy(**json.loads(store.need("plans", plan_id)["policy"]))
    namespace = store.one(
        "SELECT namespace FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
        (plan_id, package["snapshot_id"]),
    )["namespace"]
    root = Path(src["root"])
    expected = json.loads(src["identity"])

    def check_root():
        actual = root_identity(no_links(root))
        require(
            all(actual[k] == expected.get(k) for k in ("device", "inode", "platform")),
            "SOURCE_ROOT_CHANGED",
            "The original folder changed. Reconnect it or rebind a disk project before measuring.",
        )

    check_root()
    bands = {}
    samples = []
    signatures = []
    sample_buffer = io.BytesIO()
    progress.phase("Read sample", sum(n for _, regions in windows for _, n in regions), "bytes")
    for node, regions in windows:
        progress.check()
        relative = store.path(node["id"])
        band = bands.setdefault(
            node["band"], {"lengths": [], "paths": 0, "nodes": [], "partial": False}
        )
        band["regions"] = regions if not band["lengths"] else None
        band["lengths"].append(sum(length for _, length in regions))
        name = namespace + "/" + relative
        band["nodes"].append((name, node))
        band["partial"] |= band["lengths"][-1] != node["size"]
        band["paths"] += len(name.encode("utf-8"))
        # Request only the reviewed offsets even for sub-block trials. The OS
        # and device may still read ahead independently of this process.
        with regular_source(root, relative, buffering=0) as (stream, st):
            source_check(st, node, expected.get("rebound", False))
            for offset, length in regions:
                progress.check()
                stream.seek(offset)
                remaining = length
                while remaining:
                    progress.check()
                    chunk = stream.read(min(1024**2, remaining))
                    require(chunk, "SAMPLE_CHANGED", "Short read during sampling")
                    sample_buffer.write(chunk)
                    remaining -= len(chunk)
                    progress.advance(len(chunk), relative)
                # A full comparison can cover millions of files. Keep one
                # representative prefix per band instead of a second inventory.
                if (
                    methods.compare_common
                    and offset == 0
                    and (not whole or len(band["nodes"]) == 1)
                ):
                    start = sample_buffer.tell() - length
                    with sample_buffer.getbuffer() as view:
                        signatures.append(
                            {
                                "path": relative,
                                "extension_class": node["class"],
                                **inspect_prefix(
                                    bytes(
                                        view[start : start + min(composition.SAMPLE_PREFIX, length)]
                                    )
                                ),
                            }
                        )
                if not whole:
                    samples.append(
                        {"path": relative, "offset": offset, "bytes": length, "band": node["band"]}
                    )
            after = os.fstat(stream.fileno())
            require(
                (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                == (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
                "SAMPLE_CHANGED",
                "File changed during sampling",
            )
    check_root()
    data = sample_buffer.getvalue()
    sample_buffer.close()
    require(data, "EMPTY_SAMPLE", "No nonempty files in this package")
    sampled_bytes = len(data)
    original = hashlib.sha256(data).hexdigest()
    complete = sampled_bytes == package["logical_bytes"]

    filters = {c for c, _ in experiments if c != "none" and c not in recovery.CONTAINER_METHODS}
    frame = None
    if complete or filters:
        frame = _ordered_frame(
            store,
            package,
            namespace,
            data,
            bands,
            policy.tar_format,
            progress,
            need_tar=bool(filters) or ("none", 0) in experiments,
            claim=claim,
            working=working,
        )
    require(
        not whole or frame is not None,
        "SAMPLE_WHOLE",
        "Could not reproduce every member. No partial projection was saved.",
    )
    if frame is not None:
        require(frame[1] == original, "SAMPLE_ROUNDTRIP", "TAR trial has different input bytes")
    if frame is not None and all(c in filters for c, _ in experiments):
        # Every requested codec consumes the ordered TAR image directly.
        data = None
    results = []
    progress.phase("Measure codecs", len(experiments), "experiments")
    version = None
    if exe:
        version = execution_evidence.run(
            native_command_recipes.version(exe), capture_output=True, text=True, timeout=10
        ).stdout.strip()
    for codec, level in experiments:
        progress.check()
        if frame is not None and (complete or codec in filters):
            result = _stream_experiment(
                data, frame, bands, codec, level, exe, version, progress, package["logical_bytes"]
            )
        else:
            result = _experiment(
                data, bands, basis, codec, level, exe, version, progress, policy.tar_format
            )
        if codec in composition.STORED and result.get("projection_method") != "complete_container":
            _, layout = composition.stored_layout(store, package, namespace, codec, progress)
            result.update(
                layout,
                linear_forecast_bytes=layout["forecast_encoded_bytes"],
                no_further_savings_bytes=layout["forecast_encoded_bytes"],
            )
        result["planned"] = (codec, level) == methods.selected
        result["trial"] = (codec, level) == methods.extra
        results.append(result)
        progress.update(len(results))
    progress.check()
    report = {
        "format": "ArchivistSample/2",
        "id": composition.ranked_key(
            composition.sample_key(package["logical_id"], namespace, policy.tar_format),
            results,
            sampled_bytes,
            len(windows),
            uid(now()),
        ),
        "logical_id": package["logical_id"],
        "tar_format": policy.tar_format,
        "namespace": namespace,
        "logical_bytes": package["logical_bytes"],
        "sampled_files": len(windows),
        "total_files": package["file_count"],
        "whole": whole,
        "recommendation": _recommend(results) if len(results) > 1 else None,
        "plan_id": plan_id,
        "package_id": package_id,
        "created": now(),
        "sample_bytes": sampled_bytes,
        "sample_sha256": original,
        "positions": samples,
        "population": basis,
        "content_signatures": signatures,
        "content_sniffing": "Off for the planned setting."
        if not methods.compare_common
        else "One prefix per file type and size band, up to 4 KiB each. These are examples only."
        if whole
        else "At most 4 KiB from each sampled file's beginning. Signatures are hints. No archive decoding or settings changes.",
        "results": results,
        "basis": (
            "All file data was covered. TAR trials used one ordered stream including headers and padding. ZIP and 7z restarted per file with the actual member names. Sizes remain advisory. No settings or reservations changed."
            if frame is not None and complete
            else "Partial sample. Compressed TAR trials use observed portions of every file in archive order. Unread bytes are estimated at the measured rate. Other methods use type and size bands. Unread content and framing can differ."
            if any(r.get("projection_method") == "sampled_tar" for r in results)
            else "Selected files use disjoint windows within the reviewed read and memory budgets. Projections weight each type and size band by its full byte count. ZIP and 7z restart per sampled file. A repeated pattern or similar compressed halves can suggest shared data. Framing can vary. Unread data may differ. No settings or reservations changed."
        ),
        "memory_peak_measured": False,
    }
    return report
