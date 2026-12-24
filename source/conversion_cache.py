"""Optional, per-build decoded payload storage for interleaved archive groups."""

from __future__ import annotations

from pathlib import Path
import shutil

from . import recovery, settings
from .util import CHUNK, no_links, require, root_identity


# An interleaved lane holds one manifest and one membership iterator. Its
# payload may use the shared file instead of an open archive decoder.
MAX_LANES = 64


def review(store, schedules, refs, uses, limit, decoders):
    """Choose whole inputs deterministically. Never write beyond the reviewed total."""
    cached = set()
    spent = 0

    def cost(lane):
        return sum(refs[k]["logical_bytes"] for k in lane if k not in cached)

    # First meet the decoder ceiling. The same cached input can serve other outputs.
    # This greedy fit is deterministic, not a global minimum across all outputs.
    for lanes in schedules:
        if len(lanes) > decoders:
            for lane in sorted(lanes, key=cost)[: len(lanes) - decoders]:
                spent += cost(lane)
                cached.update(lane)
    require(
        spent <= limit,
        "CONVERSION_SCRATCH",
        "Interleaved inputs need more temporary space. Increase the limit or merge fewer groups.",
        required_bytes=spent,
        limit_bytes=limit,
    )

    def saving(k):
        return 2 * (uses[k] - 1) * refs[k]["actual_bytes"]

    # A split need not re-read a sealed package for every destination.
    candidates = [k for k in uses if uses[k] > 1 and k not in cached]
    for key in sorted(candidates, key=lambda k: (-saving(k), k)):
        size = refs[key]["logical_bytes"]
        if spent + size <= limit:
            cached.add(key)
            spent += size
    peak = max(
        (sum(any(k not in cached for k in lane) for lane in lanes) for lanes in schedules),
        default=0,
    )
    require(peak <= decoders, "CONVERSION_FAN_IN", "Too many simultaneous archive decoders")
    root = no_links(store.root)
    facts = recovery.filesystem_facts(root)
    ceiling = facts.get("max_file_bytes")
    require(
        ceiling is None or spent <= ceiling,
        "CONVERSION_SCRATCH",
        "The decoded file would exceed the workspace filesystem limit",
        required_bytes=spent,
        maximum=ceiling,
    )
    return {
        "limit_bytes": limit,
        "bytes": spent,
        "path": str(root),
        "identity": root_identity(root),
        "reserve_bytes": settings.read(store)["values"]["resources.workspace_reserve"],
        "inputs": sorted(cached),
        "archive_read_bytes_saved": sum(saving(k) for k in cached),
        "read_bytes_upper": sum(refs[k]["logical_bytes"] * uses[k] for k in cached),
        "maximum_open_manifests": max((len(lanes) for lanes in schedules), default=1),
    }, max(peak, 1)


def check_space(scratch, staging, staging_bytes):
    if not scratch or not scratch["inputs"]:
        return
    root = no_links(Path(scratch["path"]))
    require(
        root_identity(root) == scratch["identity"],
        "CONVERSION_CHANGED",
        "The approved scratch workspace changed",
    )
    extra = staging_bytes if root.stat().st_dev == staging.stat().st_dev else 0
    required = scratch["bytes"] + scratch["reserve_bytes"] + extra
    free = shutil.disk_usage(root).free
    require(
        free >= required,
        "CONVERSION_SPACE",
        "Insufficient workspace space for decoded data, reserve and any shared staging",
        required_bytes=required,
        available=free,
        shared_staging_bytes=extra,
    )


class Slice:
    """One sequential file within a shared seekable stream, without a per-file index."""

    def __init__(self, stream, offset, length):
        self.stream = stream
        self.offset = offset
        self.remaining = length

    def read(self, n=-1):
        if n < 0:
            n = CHUNK
        if not self.remaining or not n:
            return b""
        self.stream.seek(self.offset)
        data = self.stream.read(min(n, self.remaining))
        require(data, "CONVERSION_SHORT", "Decoded scratch file was truncated")
        self.offset += len(data)
        self.remaining -= len(data)
        return data


def replay(stream, start, length, rows):
    """Trust only the rechecked parent manifest. The writer verifies every selected digest."""
    offset = start
    for row in rows:
        size = row["size"]
        require(
            row["kind"] == "file" and offset + size <= start + length,
            "CONVERSION_MEMBER",
            "Invalid cached member extent",
        )
        yield row, Slice(stream, offset, size)
        offset += size
    require(offset == start + length, "CONVERSION_SHORT", "Incomplete cached package")
