"""One on-media catalogue encoder for build, disk and mounted LTFS.

Keep inline JSON byte-for-byte canonical while it fits. The paged envelope
adds only framing and a required reader feature. It remains a valid single
JSON object and participates in the existing control-file transaction.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import uuid

from . import recovery
from .util import canonical, draft_file, fsync_dir, require


def _canonical_chunks(value):
    """Canonical JSON for a document with one repeatable package sequence."""
    yield b"{"
    for position, key in enumerate(sorted(value)):
        if position:
            yield b","
        yield canonical(key) + b":"
        if key != "packages":
            yield canonical(value[key])
            continue
        yield b"["
        for row, ref in enumerate(value[key]):
            if row:
                yield b","
            yield canonical(ref)
        yield b"]"
    yield b"}"


def selection_digest(selection):
    """Keep the existing copy approval bytes, including for a paged source."""
    digest = hashlib.sha256()
    for block in _canonical_chunks(selection):
        digest.update(block)
    return digest.hexdigest()


def _fits_inline(index):
    remaining = recovery.MAX_JSON - 1  # terminating newline
    for block in _canonical_chunks(index):
        remaining -= len(block)
        if remaining < 0:
            return False
    return True


def for_publication(index, *, html_bytes=0):
    """Decide from encoded size and sealed capability, independently of host RAM."""
    if index.get("catalogue_layout") == recovery.PAGED_CATALOGUE or (
        html_bytes <= recovery.MAX_JSON and _fits_inline(index)
    ):
        return index
    require(
        recovery.PAGED_CATALOGUE in index.get("helper_capabilities", []),
        "CATALOGUE_HELPER",
        "This set needs package pages. Build into a new stage with a current recovery helper.",
    )
    features = set(index.get("required_features", ())) | {recovery.PAGED_CATALOGUE}
    return dict(
        index,
        format="AP20Archive/2",
        catalogue_layout=recovery.PAGED_CATALOGUE,
        required_features=sorted(features),
    )


def chunks(index):
    if "catalogue_layout" not in index:
        remaining = recovery.MAX_JSON - 1
        for block in _canonical_chunks(index):
            remaining -= len(block)
            recovery.check(remaining >= 0, "Oversized inline catalogue")
            yield block
        yield b"\n"
        return

    recovery.format_features(index, "Archive")
    header = dict(index)
    refs = header.pop("packages")
    del header["catalogue_layout"]
    data = canonical(header)[1:-1] + b",\n"
    recovery.check(len(data) <= recovery.MAX_JSON, "Oversized paged catalogue header")
    yield recovery.CATALOGUE_PREFIX
    yield data
    yield recovery.PACKAGE_PREFIX
    count = len(refs)
    for position, ref in enumerate(refs, 1):
        line = canonical(ref) + (b",\n" if position < count else b"\n")
        recovery.check(len(line) <= recovery.MAX_JSON, "Oversized package reference")
        yield line
    yield recovery.CATALOGUE_END


def checksum(index):
    digest = hashlib.sha256()
    for block in chunks(index):
        digest.update(block)
    return digest.hexdigest()


def write(path: Path, index, *, replace=False):
    draft = path.with_name(path.name + ".kit-" + uuid.uuid4().hex) if replace else path
    with draft_file(draft, changed="KIT_DRAFT_CHANGED") as stream:
        stream.writelines(chunks(index))
        stream.flush()
        os.fsync(stream.fileno())
    if replace:
        os.replace(draft, path)
        fsync_dir(path.parent)
