"""Derive a replica catalogue and size its selected recovery controls."""

from __future__ import annotations

import hashlib
from typing import NamedTuple

from . import archive_html, catalogue_format, kit_publication
from .util import canonical, no_links, require


def selected_index(index, refs, kit, *, exclusive=False, approval=None):
    """Negotiate publication for this destination, including copies of copies."""
    value = {
        **index,
        "packages": refs,
        "scope": "COMPLETE_PLAN" if len(refs) == index["planned_packages"] else "PARTIAL_PLAN",
    }
    features = [item for item in index.get("required_features", []) if item != "exclusive-copy-v1"]
    value.pop("publication", None)
    value.pop("copy_approval", None)
    if exclusive:
        require(
            "exclusive-copy-v1" in index.get("helper_capabilities", []),
            "LTFS_READER_CAPABILITY",
            "This sealed recovery helper predates the LTFS commit protocol. Rebuild with the current helper before copying to LTFS; disk copies remain supported.",
        )
        value.update(publication="exclusive-copy-v1", copy_approval=approval)
        features.append("exclusive-copy-v1")
    if features:
        value["format"] = "AP20Archive/2"
        value["required_features"] = sorted(features)
    else:
        value["format"] = "AP20Archive/1"
        value.pop("required_features", None)
    if "ARCHIVE.html" in kit["files"]:
        value["human_manifest"] = "ARCHIVE.html"
    return catalogue_format.for_publication(value)


def readme_bytes(source, expected_sha, scope):
    data = source.read_bytes()
    require(
        hashlib.sha256(data).hexdigest() == expected_sha,
        "COPY_KIT_CHANGED",
        "Recovery documentation changed after preflight",
    )
    return (
        data.decode("utf-8")
        .replace("\r\n", "\n")
        .replace("Scope: COMPLETE_PLAN.", "Scope: " + scope + ".")
        .encode("utf-8")
    )


class Rows(NamedTuple):
    """Additive wire costs. A rejected placement cannot affect later attempts."""

    count: int = 0
    catalogue: int = 0
    html: int = 0
    seals: int = 0

    def add(self, other):
        return Rows(
            self.count + other.count,
            self.catalogue + other.catalogue,
            self.html + other.html,
            self.seals + other.seals,
        )

    def footprint(self, frame):
        files = frame.copy()
        # Each row includes a comma and LF. The last row has only the LF.
        files["ARCHIVE.json"] += self.catalogue - 1
        files["SHA256SUMS"] += self.seals
        if "ARCHIVE.html" in files:
            # The frame counts a one-digit placeholder for packages present.
            files["ARCHIVE.html"] += self.html + len(str(self.count)) - 1
        return dict(
            files=files,
            recovery_kit_bytes=sum(files.values()),
            largest_file_bytes=max(files.values()),
        )


def package_sizes(ref, receipt):
    return Rows(
        1,
        len(canonical(ref)) + 2,
        len(archive_html.package_row(ref, receipt).encode("utf-8")),
        len(kit_publication.seal_line(ref["receipt"], ref["receipt_sha256"])),
    )


def frame(root, index, kit):
    """Encode the fixed part once per scope and publication protocol."""
    header = dict(index, packages=[])
    files = {
        "ARCHIVE.json": sum(map(len, catalogue_format.chunks(header))),
        "RESTORE.py": no_links(root / "RESTORE.py").stat().st_size,
        "README.txt": len(
            readme_bytes(no_links(root / "README.txt"), kit["files"]["README.txt"], header["scope"])
        ),
    }
    if header.get("human_manifest") == "ARCHIVE.html":
        files["ARCHIVE.html"] = archive_html.frame_bytes(header)
    files["SHA256SUMS"] = sum(len(kit_publication.seal_line(name, "0" * 64)) for name in files)
    return files


def placement_frames(root, index, kit):
    """A digest is always 64 ASCII bytes, even before selecting a destination."""
    frames = {}
    for kind in ("disk", "ltfs"):
        if kind == "ltfs" and "exclusive-copy-v1" not in index.get("helper_capabilities", []):
            continue
        candidate = selected_index(index, [], kit, exclusive=kind == "ltfs", approval="0" * 64)
        frames[kind] = {
            scope: frame(root, dict(candidate, scope=scope), kit)
            for scope in ("PARTIAL_PLAN", "COMPLETE_PLAN")
        }
    return dict(planned_packages=index["planned_packages"], frames=frames)
