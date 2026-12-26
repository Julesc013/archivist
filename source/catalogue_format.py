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


def _fits_inline(index):
    # Count the header with empty brackets, then add each item and delimiter.
    remaining = recovery.MAX_JSON - len(canonical(dict(index, packages=[]))) - 1
    for position, ref in enumerate(index["packages"]):
        remaining -= len(canonical(ref)) + int(position > 0)
        if remaining < 0:
            return False
    return True


def for_publication(index):
    """Decide from encoded size and sealed capability, independently of host RAM."""
    if index.get("catalogue_layout") == recovery.PAGED_CATALOGUE or _fits_inline(index):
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
        data = canonical(index) + b"\n"
        recovery.check(len(data) <= recovery.MAX_JSON, "Oversized inline catalogue")
        yield data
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
