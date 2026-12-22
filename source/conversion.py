"""Re-encode verified, unchanged logical packages without reopening originals."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from . import build_history, recovery
from .util import disjoint, no_links, require, root_identity, within


def review(store, path, output, packages, sources, profile, parity_percent, progress):
    require(
        isinstance(path, str) and path.strip(),
        "CONVERSION_PATH",
        "Choose a sealed input archive directory",
    )
    root = no_links(Path(path))
    require(
        root.is_dir() and disjoint(root, output) and not within(store.root, root),
        "CONVERSION_OVERLAP",
        "The input archive must be separate from the output and cannot contain the workspace",
    )
    identity = root_identity(root)
    kit = recovery.validate_kit(root, progress=progress)
    index, digest = kit["index"], kit["catalogue_sha256"]
    require(
        build_history.validate(store, index, digest) is not None,
        "CONVERSION_HISTORY",
        "Select a catalogue generation accepted in this workspace",
    )
    require(
        profile == index.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE,
        "CONVERSION_PROFILE",
        "Re-encoding requires ordinary files and directories at both ends",
    )
    require(
        parity_percent >= index.get("parity_percent", 0),
        "CONVERSION_PARITY",
        "Retain at least the input set's PAR2 percentage when re-encoding",
    )
    refs = {r["package_id"]: r for r in index["packages"]}
    namespaces = {s["snapshot_id"]: s["namespace"] for s in index["sources"]}
    require(
        all(namespaces.get(s["snapshot_id"]) == s["namespace"] for s in sources),
        "CONVERSION_SOURCE",
        "Input and output must use the same observations and namespaces",
    )
    for package in packages:
        pid = package["id"]
        require(
            pid in refs, "CONVERSION_MISSING", "Input archive lacks a required package", package=pid
        )
        ref = refs[pid]
        # The kit has already checked every receipt. Hash the actual payload
        # and manifest at execution before exposing even the first member.
        r = recovery.read_json(recovery.located(root, ref["receipt"]))
        require(
            r["package_id"] == pid
            and r["plan_id"] == index["plan_id"]
            and r["logical_package_id"] == package["logical_id"]
            and r["member_count"] == package["file_count"] + package["dir_count"]
            and r["logical_bytes"] == package["logical_bytes"]
            and r["source_namespace"] == namespaces[package["snapshot_id"]]
            and r["artifact_sha256"] == ref["artifact_sha256"]
            and r.get("verification") == "DECODE_VERIFIED",
            "CONVERSION_MEMBERSHIP",
            "Only verified packages with unchanged membership can be re-encoded",
            package=pid,
        )
    return {
        "path": str(root),
        "identity": identity,
        "seal_sha256": kit["seal_sha256"],
        "parent": {
            "build_id": index["build_id"],
            "plan_id": index["plan_id"],
            "catalogue_sha256": digest,
            "parity_percent": index.get("parity_percent", 0),
        },
        "original_payload_passes": 0,
        "input_archive_passes": 2,
    }


def reopen(binding, progress):
    root = no_links(Path(binding["path"]))
    kit = recovery.validate_kit(root, progress=progress)
    require(
        root_identity(root) == binding["identity"]
        and kit["seal_sha256"] == binding["seal_sha256"]
        and kit["catalogue_sha256"] == binding["parent"]["catalogue_sha256"],
        "CONVERSION_CHANGED",
        "Input archive changed after review",
    )
    return {r["package_id"]: r for r in kit["index"]["packages"]}


def lineage(binding, ref=None):
    if binding is None:
        return None
    if ref is None:
        return binding["parent"]
    return {
        **binding["parent"],
        "receipt_sha256": ref["receipt_sha256"],
        "artifact_sha256": ref["artifact_sha256"],
    }


@contextmanager
def members(binding, ref, progress):
    root = no_links(Path(binding["path"]))
    require(
        root_identity(root) == binding["identity"],
        "CONVERSION_CHANGED",
        "Input archive was replaced",
    )
    r, artifact, manifest = recovery.validate_receipt(root, ref, progress)
    require(
        r.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE
        and r["artifact_sha256"] == ref["artifact_sha256"]
        and r["plan_id"] == binding["parent"]["plan_id"],
        "CONVERSION_RECEIPT",
        "Input package differs from the approved generation",
    )
    with recovery.decoded_members(artifact, manifest, r, progress) as rows:
        yield rows
        # Exhaust through the format trailer and the manifest end. Never
        # commit an output prefix if there are extra input members.
        require(next(rows, None) is None, "CONVERSION_EXTRA", "Unexpected input member")
    require(
        root_identity(no_links(root)) == binding["identity"],
        "CONVERSION_CHANGED",
        "Input archive changed during re-encoding",
    )


def take(rows):
    item = next(rows, None)
    require(item is not None, "CONVERSION_SHORT", "Missing member in input package")
    return item
