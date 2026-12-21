"""Explicit bounded compression experiments; no extension-based savings guarantees."""

from __future__ import annotations

from . import compression, membership, recovery
from . import execution_evidence
import gzip
import io
import zipfile
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from .artifacts import source_check
from . import native_command_recipes
from .content_signatures import inspect_prefix
from .util import canonical, digest, root_identity, now, regular_source, require, uid


def run_codec(arguments, payload, progress):
    proc = execution_evidence.start(
        arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    started = time.monotonic()
    try:
        initial = payload
        while True:
            progress.check()
            require(
                time.monotonic() - started < 180,
                "SAMPLE_TIMEOUT",
                "Codec experiment exceeded its time limit",
            )
            try:
                output, error = proc.communicate(input=initial, timeout=0.25)
                require(
                    proc.returncode == 0,
                    "SAMPLE_CODEC",
                    "Codec experiment failed",
                    error=error[:4096].decode(errors="replace"),
                )
                return output
            except subprocess.TimeoutExpired:
                initial = None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.communicate()


def _windows(rows, maximum):
    """Choose disjoint regions. Middle and tail can overlap in small files."""
    remaining = maximum
    for node in rows:
        if not remaining:
            break
        length = node["size"]
        take = min(1024**2, remaining, length)
        regions = []
        end = 0
        for start in sorted({0, (length - take) // 2, length - take}):
            offset = max(start, end)
            count = min(remaining, start + take - offset)
            if count > 0:
                regions.append((offset, count))
                remaining -= count
                end = offset + count
        if regions:
            yield node, regions


def _inputs(store, plan_id, package_id, max_bytes, trial=None):
    require(
        type(max_bytes) is int and 1024 <= max_bytes <= 64 * 1024**2,
        "SAMPLE_LIMIT",
        "Sample limit must be 1 KiB to 64 MiB",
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
    exe = shutil.which("zstd")
    require(
        (package["codec"] != "zstd" and (not extra or extra[0] != "zstd")) or exe,
        "ZSTD_MISSING",
        "Install zstd to sample the requested methods",
    )
    experiments = [("gzip", 3), ("gzip", 6)]
    if exe:
        experiments.extend(("zstd", level) for level in (1, 3, 6))
    selected = compression.recipe(package["codec"], package["level"])
    for choice in (selected, extra, ("none", 0)):
        if choice and choice not in experiments:
            experiments.append(choice)
    for codec, _ in experiments:
        if codec in recovery.TAR_FILTERS:
            try:
                recovery.wrapper_module(codec)
            except recovery.RecoveryError as exc:
                require(False, "CODEC_MISSING", str(exc))
    windows = list(_windows(membership.sample(store, plan_id, package_id), max_bytes))
    require(windows, "EMPTY_SAMPLE", "No nonempty files in this package")
    return package, src, windows, exe, experiments, selected, extra


def review(store, args):
    """Resolve actual read intervals from the offline catalogue only."""
    require(
        set(args) <= {"plan_id", "package_id", "max_bytes", "trial"},
        "ARGUMENTS",
        "Unknown sample field",
    )
    package, src, windows, exe, experiments, _, _ = _inputs(
        store,
        args.get("plan_id"),
        args.get("package_id"),
        args.get("max_bytes", 32 * 1024**2),
        args.get("trial"),
    )
    value = {
        "operation": "sample",
        "arguments": args,
        "workspace": str(store.root),
        "workspace_identity": root_identity(store.root),
        "plan_fingerprint": store.need("plans", args["plan_id"])["fingerprint"],
        "logical_id": package["logical_id"],
        "source": src["root"],
        "source_identity": digest(src["identity"]),
        "files": len(windows),
        "read_bytes": sum(n for _, regions in windows for _, n in regions),
        "selection_sha256": digest(
            [[row["id"], store.path(row["id"]), regions] for row, regions in windows]
        ),
        "zstd": exe,
        "experiments": [{"codec": codec, "level": level} for codec, level in experiments],
        "effect": "Read the selected original files once per region and save measurements in the workspace. No plan or archive changes.",
    }
    return {**value, "approval": digest(value)}


def _measure(data, codec, level, exe, version, progress):
    start = time.perf_counter()
    if codec == "none":
        encoded = data
        label = "Input bytes, no wrapper or TAR framing"
    elif codec == "gzip":
        encoded = gzip.compress(data, compresslevel=level, mtime=0)
        label = "Python gzip / linked zlib"
    elif codec == "zstd":
        encoded = run_codec(native_command_recipes.zstd_encode(exe, level), data, progress)
        label = version
    elif codec in recovery.TAR_FILTERS:
        module = recovery.wrapper_module(codec)
        encoded = (
            module.compress(data, preset=level)
            if codec == "xz"
            else module.compress(data, compresslevel=level)
        )
        label = "Python " + module.__name__
    else:
        stream = io.BytesIO()
        with zipfile.ZipFile(
            stream,
            "w",
            compression=recovery.ZIP_METHODS[codec],
            compresslevel=level if codec == "zip-deflate" else None,
        ) as archive:
            archive.writestr("sample", bytes(data))
        encoded = stream.getvalue()
        label = "Python zipfile, one concatenated member including ZIP framing"
    elapsed = time.perf_counter() - start
    progress.check()
    start = time.perf_counter()
    if codec == "none":
        decoded = encoded
    elif codec == "gzip":
        decoded = gzip.decompress(encoded)
    elif codec == "zstd":
        decoded = run_codec(native_command_recipes.zstd_decode(exe), encoded, progress)
    elif codec in recovery.TAR_FILTERS:
        decoded = module.decompress(encoded)
    else:
        with zipfile.ZipFile(io.BytesIO(encoded)) as archive:
            decoded = archive.read("sample")
    duration = time.perf_counter() - start
    require(
        decoded == data, "SAMPLE_ROUNDTRIP", "Compression sample round trip differs", codec=codec
    )
    return {
        "codec": codec,
        "level": level,
        "input_bytes": len(data),
        "output_bytes": len(encoded),
        "encoded_input_ratio": len(encoded) / len(data),
        "encode_seconds": elapsed,
        "decode_seconds": duration,
        "roundtrip_sha256": hashlib.sha256(decoded).hexdigest(),
        "implementation": label,
        **({"threads": 1 if level > 19 else 2} if codec == "zstd" else {}),
    }


def sample(store, plan_id, package_id, progress, max_bytes=32 * 1024**2, trial=None):
    package, src, windows, exe, experiments, selected, extra = _inputs(
        store, plan_id, package_id, max_bytes, trial
    )
    root = Path(src["root"])
    samples = []
    signatures = []
    data = bytearray()
    progress.phase("Read sample", sum(n for _, regions in windows for _, n in regions), "bytes")
    for node, regions in windows:
        progress.check()
        relative = store.path(node["id"])
        with regular_source(root, relative) as (stream, st):
            source_check(st, node, json.loads(src["identity"]).get("rebound", False))
            for offset, length in regions:
                progress.check()
                stream.seek(offset)
                block = stream.read(length)
                require(len(block) == length, "SAMPLE_CHANGED", "Short read during sampling")
                if offset == 0:
                    signatures.append(
                        {
                            "path": relative,
                            "extension_class": node["class"],
                            **inspect_prefix(block),
                        }
                    )
                data.extend(block)
                samples.append({"path": relative, "offset": offset, "bytes": len(block)})
                progress.advance(len(block), relative)
            after = os.fstat(stream.fileno())
            require(
                (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                == (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
                "SAMPLE_CHANGED",
                "File changed during sampling",
            )
    require(data, "EMPTY_SAMPLE", "No nonempty files in this package")
    original = hashlib.sha256(data).hexdigest()
    results = []
    progress.phase("Measure codecs", len(experiments), "experiments")
    version = None
    if exe:
        version = execution_evidence.run(
            native_command_recipes.version(exe), capture_output=True, text=True, timeout=10
        ).stdout.strip()
    for codec, level in experiments:
        progress.check()
        result = _measure(data, codec, level, exe, version, progress)
        result["planned"] = (codec, level) == selected
        result["trial"] = (codec, level) == extra
        results.append(result)
        progress.update(len(results))
    progress.check()
    report = {
        "id": uid("sample"),
        "plan_id": plan_id,
        "package_id": package_id,
        "created": now(),
        "sample_bytes": len(data),
        "sample_sha256": original,
        "positions": samples,
        "content_signatures": signatures,
        "content_sniffing": "At most 4 KiB from each sampled file's beginning; known signatures are hints, not complete format validation. No archive decoding or settings changes.",
        "results": results,
        "basis": "Disjoint windows from up to 16 large files, concatenated once. TAR headers are excluded. ZIP includes one framed member. Ratios apply only to this sample. No settings changed.",
        "memory_peak_measured": False,
    }
    store.db.execute(
        "INSERT INTO measurements VALUES (?,?,?,?,?)",
        (report["id"], plan_id, package_id, now(), canonical(report).decode()),
    )
    store.commit()
    return report
