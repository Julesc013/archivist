"""Checked handoffs between catalogue views and execution; never infer write approval."""

from __future__ import annotations

from pathlib import Path

from . import artifacts, build_history, kit_publication, preservation, retention
from .util import json_read, no_links, require, hash_file


def build_resume(store, build_id, progress):
    """Read owned build options without requiring all source disks to be online.

    This validates the marker and available sealed catalogue, not payload bytes.
    The eventual build still needs a fresh preflight and verifies reused packages.
    """
    retention.require_available(store, build_id)
    row = store.need("builds", build_id)
    root = no_links(Path(row["path"]))
    require(root.is_dir(), "BUILD_PATH", "Recorded build is not an available directory")
    marker = json_read(no_links(root / "BUILD.json"))
    plan, _, _ = artifacts.validate_plan(store, row["plan_id"], progress)
    require(
        isinstance(marker, dict)
        and marker.get("format") == "AP20Build/1"
        and marker.get("id") == build_id
        and marker.get("plan_id") == row["plan_id"]
        and marker.get("plan_fingerprint") == plan["fingerprint"],
        "BUILD_IDENTITY",
        "The build marker does not match this workspace's recorded build and plan",
    )
    origin = marker.get("conversion")
    require(
        origin is None
        or (
            isinstance(origin, dict)
            and isinstance(origin.get("path"), str)
            and origin["path"]
            and isinstance(origin.get("parent"), dict)
        ),
        "BUILD_IDENTITY",
        "Invalid conversion marker",
    )
    profile = marker.get("preservation", preservation.BASE)
    parity = marker.get("parity_percent", 0)
    require(profile in preservation.PROFILES, "PRESERVATION", "Unknown build preservation profile")
    require(type(parity) is int and 0 <= parity <= 100, "PARITY_PERCENT", "Invalid recorded parity")
    view = kit_publication.inspect(root, artifacts.recovery_progress(progress))
    index = view["index"]
    if index is not None:
        if not view["pending"]:
            build_history.validate(
                store, index, hash_file(root / "ARCHIVE.json"), allow_extension=True
            )
        require(
            index.get("build_id") == build_id
            and index.get("plan_id") == row["plan_id"]
            and index.get("converted_from") == (origin["parent"] if origin else None)
            and index.get("preservation", preservation.BASE) == profile
            and index.get("parity_percent", 0) == parity,
            "BUILD_IDENTITY",
            "The sealed catalogue differs from the recorded build options",
        )
    return {
        "build_id": build_id,
        **({"from_archive": origin["path"]} if origin else {}),
        "plan_id": row["plan_id"],
        "path": str(root),
        "preservation": profile,
        "parity_percent": parity,
        "state": marker.get("state", row["state"]),
        "completed_package_ids": [item["package_id"] for item in index["packages"]]
        if index
        else [],
        "kit_publication_pending": bool(view["pending"]),
        "payload_verified": False,
        "verification_basis": (
            "Owned marker, immutable plan and available sealed catalogue only. "
            "A fresh build review and payload readback are required before reuse."
        ),
    }
