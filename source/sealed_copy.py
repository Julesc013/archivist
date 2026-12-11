"""Complete, non-authorizing checksum inventory for an ordinary sealed disk set."""

from __future__ import annotations

import os
from pathlib import Path

from . import recovery
from .util import fsync_dir, hash_file, no_links, require, uid


def review(bundle, progress):
    root = no_links(Path(bundle))
    kit = recovery.validate_kit(root, progress=progress.recovery_callback())
    require(
        kit["publication_state"] == "NOT_REQUIRED",
        "SEALED_COPY_PROTOCOL",
        "Manual disk-copy recipe is not qualified for an exclusive-copy/LTFS publication",
    )
    return {
        "bundle": str(root),
        "catalogue_sha256": kit["catalogue_sha256"],
        "seal_sha256": kit["seal_sha256"],
        "packages": len(kit["index"]["packages"]),
        "scope": kit["index"]["scope"],
        "recipe": "ordinary GNU/Linux filesystem only",
        "payload_verified": False,
        "execution_approved": False,
    }


def export(bundle, output, progress, *, expected=None):
    root = no_links(Path(bundle))
    current = review(root, progress)
    require(
        expected is None or current == expected,
        "SEALED_COPY_CHANGED",
        "Archive kit changed after reviewed export",
    )
    expected = current
    kit = recovery.validate_kit(root, progress=progress.recovery_callback())
    require(
        kit["catalogue_sha256"] == expected["catalogue_sha256"]
        and kit["seal_sha256"] == expected["seal_sha256"],
        "SEALED_COPY_CHANGED",
        "Archive catalogue changed during inventory",
    )
    target = no_links(Path(output), missing_ok=True)
    require(
        not target.exists() and target.parent.is_dir(),
        "SEALED_COPY_TARGET",
        "Choose a new checksum file",
    )
    partial = target.with_name("." + target.name + ".partial-" + uid("copy-manifest"))
    seen = set()
    count = total = 0
    progress.phase("Hash complete sealed object closure", None, "objects")

    def add(stream, name, sha, length=None):
        nonlocal count, total
        recovery.parts(name)
        # Restrict to names with an unambiguous GNU checksum and manual shell
        # copy representation. No conversion or silent omission.
        require(
            all(ord(c) >= 32 and ord(c) != 127 and c != "\\" for c in name) and name not in seen,
            "SEALED_COPY_NAME",
            "Object path is duplicate or unsupported by this recipe",
            path=name,
        )
        seen.add(name)
        path = recovery.located(root, name)
        actual = path.stat().st_size
        require(
            (length is None or actual == length)
            and recovery.file_hash(path, progress.recovery_callback(), "Hash sealed object") == sha,
            "SEALED_COPY_HASH",
            "Stored object differs from its sealed digest",
            path=name,
        )
        stream.write((sha + "  " + name + "\n").encode("utf-8"))
        count += 1
        total += actual
        progress.set_overall(count, None, "objects")

    with partial.open("xb") as stream:
        # Kit seals already enumerate controls and receipt objects.
        for name, sha in sorted(kit["files"].items()):
            add(stream, name, sha)
        add(stream, "SHA256SUMS", kit["seal_sha256"])
        for ref in kit["index"]["packages"]:
            receipt, _, _ = recovery.validate_receipt(
                root, ref, progress.recovery_callback(), hash_payload=False
            )
            for item in recovery.package_objects(receipt):
                add(stream, item["path"], item["sha256"], item["bytes"])
        stream.flush()
        os.fsync(stream.fileno())
    current = review(root, progress)
    require(current == expected, "SEALED_COPY_CHANGED", "Archive kit changed during inventory")
    # Read the actual just-written manifest independently of the source traversal.
    digest = hash_file(partial, progress)
    progress.check()
    recovery.publish_new(partial, target)
    fsync_dir(target.parent)
    return {
        **expected,
        "state": "OBJECT_DIGESTS_MATCH",
        "path": str(target),
        "sha256": digest,
        "objects": count,
        "stored_bytes": total,
        "payload_decoded": False,
        "manual_copy_verified": False,
        "next": "Use the documented ordinary-filesystem manual recipe, check every digest at the new copy, then run the original sealed reader. Reconcile separately before recording a replica.",
    }
