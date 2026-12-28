"""Shared byte accounting for planned packages, retained builds and replicas.

An estimate is not a promise of physical media occupancy. The allowances below
cover application metadata/headroom; filesystem or LTFS reserves are separate
destination policy, and execution still reconciles observed free space.
"""

from __future__ import annotations
from pathlib import Path
import re

from . import recovery, seven, staging_space
from .util import Problem, no_links, require, sizes

COPY_SET_ALLOWANCE_BYTES = 4 * 1024 * 1024
MANIFEST_ENTRY_ESTIMATE_BYTES = 512
RECEIPT_ESTIMATE_BYTES = 4096


def package_metadata_dependencies(packages):
    """Return source-local dependencies from the saved logical package rows."""
    metadata = {}
    for package in packages:
        if package["kind"] == "directories":
            metadata.setdefault(package["snapshot_id"], []).append(package["id"])
    for values in metadata.values():
        values.sort()
    dependencies = {
        package["id"]: metadata.get(package["snapshot_id"], [])
        for package in packages
        if package["kind"] == "data"
    }
    metadata_ids = sorted(ident for values in metadata.values() for ident in values)
    return dependencies, metadata_ids


def metadata_plan_selection(selected_ids, dependencies, *, known_metadata_ids=()) -> dict:
    """Report dependency coverage without changing selected packages or bytes.

    A missing declaration gives no evidence about metadata completeness. Callers
    with saved plan rows can identify directory-only packages explicitly; a
    standalone copy can identify only the metadata IDs named by its catalogue.
    """
    selected = set(selected_ids)
    if dependencies is None:
        return {
            "required_metadata_package_ids": [],
            "missing_metadata_package_ids": [],
            "metadata_completeness": "unknown",
            "metadata_dependency_basis": "No dependency declaration is available; byte fit does not establish complete directory metadata on this medium",
        }
    if isinstance(dependencies, recovery.DirectoryGroups):
        required = dependencies.required(selected)
        unknown = any(not dependencies.knows(ident) for ident in selected)
    else:
        require(
            isinstance(dependencies, dict),
            "METADATA_DEPENDENCIES",
            "Invalid metadata dependency declaration",
        )
        metadata_ids = set(known_metadata_ids)
        for ident, required in dependencies.items():
            require(
                isinstance(ident, str)
                and re.fullmatch(r"P\d{6,}", ident) is not None
                and isinstance(required, list)
                and all(
                    isinstance(value, str) and re.fullmatch(r"P\d{6,}", value) is not None
                    for value in required
                ),
                "METADATA_DEPENDENCIES",
                "Invalid metadata dependency package IDs",
            )
            require(
                len(required) == len(set(required)) and ident not in required,
                "METADATA_DEPENDENCIES",
                "Duplicate or self-referencing metadata dependency",
            )
            metadata_ids.update(required)
        required = set()
        for ident in selected:
            required.update(dependencies.get(ident, ()))
        unknown = bool(selected - dependencies.keys() - metadata_ids)
    missing = required - selected
    return {
        "required_metadata_package_ids": sorted(required),
        "missing_metadata_package_ids": sorted(missing),
        "metadata_completeness": "missing" if missing else "unknown" if unknown else "complete",
        "metadata_dependency_basis": "Coverage of the selected packages only; missing directory metadata is reported without adding packages or changing byte charges",
    }


def _bytes(value: int) -> int:
    require(
        type(value) is int and value >= 0, "CAPACITY", "Byte counts must be nonnegative integers"
    )
    return value


def package_footprint(
    artifact_bytes: int,
    manifest_bytes: int = 0,
    receipt_bytes: int = 0,
    *,
    basis: str = "measured",
    sidecar_bytes: int = 0,
    largest_sidecar_bytes: int = 0,
    native_stream_bytes: int = 0,
) -> dict:
    """Account for every stored object belonging to one package."""
    require(basis in ("measured", "estimated"), "CAPACITY", "Unknown byte-count basis")
    artifact_bytes, manifest_bytes, receipt_bytes, sidecar_bytes, largest_sidecar_bytes = map(
        _bytes,
        (artifact_bytes, manifest_bytes, receipt_bytes, sidecar_bytes, largest_sidecar_bytes),
    )
    require(
        largest_sidecar_bytes <= sidecar_bytes,
        "CAPACITY",
        "A sidecar cannot exceed the sidecar total",
    )
    native_stream_bytes = _bytes(native_stream_bytes)
    return {
        "artifact_bytes": artifact_bytes,
        "manifest_bytes": manifest_bytes,
        "receipt_bytes": receipt_bytes,
        "sidecar_bytes": sidecar_bytes,
        "largest_sidecar_bytes": largest_sidecar_bytes,
        "native_stream_bytes": native_stream_bytes,
        "package_bytes": artifact_bytes
        + manifest_bytes
        + receipt_bytes
        + sidecar_bytes
        + native_stream_bytes,
        "basis": basis,
    }


def require_readable_count(count):
    require(
        0 < count <= recovery.MAX_MEMBERS,
        "PACKAGE_MEMBER_LIMIT",
        f"Independent recovery accepts at most {recovery.MAX_MEMBERS:,} members per package. Split the group before continuing.",
        members=count,
        maximum=recovery.MAX_MEMBERS,
    )


def container_limits(codec):
    """Starting header cost and reader ceiling before any member is included."""
    if codec in recovery.SEVEN_METHODS:
        return 128, recovery.MAX_SEVEN_HEADER
    return 0, recovery.MAX_ZIP_CENTRAL


def container_entry(codec, name, length):
    """Return reader header and conservative artifact increments for one full name."""
    if codec in recovery.SEVEN_METHODS:
        header = seven.header_cost(name)
        # Independent LZMA2 termination and allowance for incompressible chunks.
        extra = 64 + length // 100 if codec == "7z-lzma2" else 0
        return header, length + header + extra
    # Central directory, name and maximum ZIP64 extra. Allow two copies of
    # the name, both headers and worst-case Deflate expansion in the artifact.
    width = len(name.encode("utf-8"))
    extra = 64 + length // 100 if codec == "zip-deflate" else 0
    return 46 + width + 28, length + 2 * width + 192 + extra


def codec_allowance(package, tar_bytes):
    """Planning margin for TAR wrappers, never an encoder size guarantee.

    ZIP or 7z already has its own per-member expansion and framing in estimated_bytes.
    Plain TAR needs no extra wrapper. Charge before PAR2 and reserve checks.
    """
    codec = package["codec"] if "codec" in package.keys() else "none"
    return (
        0
        if codec == "none" or codec in recovery.CONTAINER_METHODS
        else _bytes(tar_bytes) // 100 + 65536
    )


def estimated_footprint(package: dict, *, extra_tar_bytes=0, extra_receipt_bytes=0) -> dict:
    """Conservative planning inputs, with no predicted compression credit."""
    members = _bytes(package["file_count"]) + _bytes(package["dir_count"])
    require_readable_count(members)
    margin = codec_allowance(package, package["estimated_bytes"] + _bytes(extra_tar_bytes))
    result = package_footprint(
        package["estimated_bytes"] + margin,
        members * MANIFEST_ENTRY_ESTIMATE_BYTES,
        RECEIPT_ESTIMATE_BYTES + _bytes(extra_receipt_bytes),
        basis="estimated",
    )
    result["codec_allowance_bytes"] = margin
    return result


def recovery_kit_footprint(root: str | Path) -> dict:
    """Measure a previously validated kit, excluding per-package objects.

    A selected replica may use a smaller catalogue. Charging the full source kit
    is a conservative bound that both allocation and copy preflight can share.
    The extra copy allowance bounds newly generated replica/job receipts.
    """
    root = no_links(Path(root))
    names = ["ARCHIVE.json", "README.txt", "RESTORE.py", "SHA256SUMS"]
    if (root / "ARCHIVE.html").exists():
        names.append("ARCHIVE.html")
    files = {}
    for name in names:
        path = no_links(root / name)
        require(
            path.is_file(),
            "RECOVERY_KIT",
            "Recovery-kit member is not a regular file",
            path=str(path),
        )
        files[name] = path.stat().st_size
    return {
        "files": files,
        "recovery_kit_bytes": sum(files.values()),
        "largest_file_bytes": max(files.values(), default=0),
        "basis": "Measured full source recovery kit; conservative for subset replicas",
    }


def copy_requirement(
    remaining_package_bytes: int,
    *,
    recovery_kit_bytes: int = 0,
    protocol_metadata_bytes: int = 0,
) -> dict:
    """Shared replica budget, charged once per used destination allocation."""
    remaining_package_bytes = _bytes(remaining_package_bytes)
    recovery_kit_bytes = _bytes(recovery_kit_bytes)
    protocol_metadata_bytes = _bytes(protocol_metadata_bytes)
    return {
        "package_bytes": remaining_package_bytes,
        "recovery_kit_bytes": recovery_kit_bytes,
        "set_allowance_bytes": COPY_SET_ALLOWANCE_BYTES,
        "protocol_metadata_bytes": protocol_metadata_bytes,
        "required_bytes": remaining_package_bytes
        + recovery_kit_bytes
        + COPY_SET_ALLOWANCE_BYTES
        + protocol_metadata_bytes,
        "basis": "Package objects plus recovery kit and bounded metadata headroom; destination reserve is separate",
    }


def require_copy_space(breakdown, space, configured_remaining, reserve):
    """Keep pool headroom and the medium's own budget separate, including on retry."""
    required = breakdown["required_bytes"]
    free = space["observed_free_bytes"]
    disk_gap = max(0, required - free)
    budget_gap = 0 if configured_remaining is None else max(0, required - configured_remaining)
    if not (disk_gap or budget_gap):
        return

    def amount(value):
        return f"{value:,} B" if value < 1024 else sizes(value)

    reasons = [f"This copy needs {amount(required)} of additional space."]
    if disk_gap:
        reasons.append(
            f"The disk has {amount(free)} available after reservations, short by {amount(disk_gap)}."
        )
    if budget_gap:
        reasons.append(f"The configured destination budget is short by {amount(budget_gap)}.")
    reasons.append("Choose another destination or review a smaller package selection.")
    # Preserve the original error codes and fields for existing job consumers.
    raise Problem(
        "DEST_SPACE" if disk_gap else "DEST_CAPACITY",
        " ".join(reasons),
        required=required,
        free=free,
        available=configured_remaining,
        observed_shortfall_bytes=disk_gap,
        configured_shortfall_bytes=budget_gap,
        destination_reserve_bytes=reserve,
        capacity_breakdown=breakdown,
        **space,
    )


def staging_requirement(
    packages: list[dict],
    parity_percent: int = 0,
    preservation: str = "logical-files-v1",
    extended_metadata_by_package=None,
    *,
    receipt_extras=None,
    control_bytes=None,
) -> dict:
    """Budget all selected packages retained in the build; no rolling eviction."""
    metadata = extended_metadata_by_package or {}
    footprints = [
        estimated_footprint(
            package,
            extra_receipt_bytes=(receipt_extras or {}).get(package["id"], 0),
            extra_tar_bytes=metadata.get(package["id"], 0)
            if preservation == recovery.XATTR_PROFILE
            else 0,
        )
        for package in packages
    ]
    fields = {
        key: sum(item[key] for item in footprints)
        for key in (
            "artifact_bytes",
            "manifest_bytes",
            "receipt_bytes",
            "package_bytes",
            "codec_allowance_bytes",
        )
    }
    require(
        preservation == "logical-files-v1"
        or all(package["id"] in metadata for package in packages),
        "METADATA_ESTIMATE",
        "Extended preservation needs a current metadata-only capacity review",
    )
    extended = sum(_bytes(metadata.get(package["id"], 0)) for package in packages)
    from .parity import estimate_bytes

    parity_bytes = sum(
        estimate_bytes(
            item["artifact_bytes"] + item["manifest_bytes"] + metadata.get(package["id"], 0),
            parity_percent,
        )
        for item, package in zip(footprints, packages)
    )
    fields["extended_metadata_allowance_bytes"] = extended
    fields["sidecar_bytes"] = parity_bytes
    fields["package_bytes"] += extended + parity_bytes
    if control_bytes is None:
        controls = staging_space.Controls()
        control_bytes = controls.reserve(sum(controls.row(p) for p in packages))
    return {
        **fields,
        "set_allowance_bytes": control_bytes,
        "required_bytes": fields["package_bytes"] + control_bytes,
        "mode": "retained-build",
        "basis": "Estimated remaining selected packages retained together; no rolling staging",
    }
