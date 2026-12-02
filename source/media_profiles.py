"""Nominal media facts and operation-specific compatibility, never device proof.

Media, recorded format and the attached drive are independent facts.  In
particular, a capacity preset is not a format command or a qualification record.
"""

from __future__ import annotations


DELL_REFERENCE = (
    "https://www.dell.com/support/kbdoc/en-us/000134122/"
    "lto-tape-library-and-drives-frequent-asked-questions-faq"
)
LTO_REFERENCE = "https://www.lto.org/lto-generation-compatibility/"
IBM_M8_REFERENCE = (
    "https://www.ibm.com/docs/en/ts4300-tape-library?topic=cartridges-lto-type-m-cartridge-m8"
)
LTO10_REFERENCE = "https://www.lto.org/lto-10/"
FACTS_REVIEWED = "2026-12-02"

# Bytes are decimal native capacities. No predicted software or hardware
# compression multiplier can increase a capacity allowance.
_MEDIA = (
    ("lto5", 5, "L5", 1_500_000_000_000, DELL_REFERENCE),
    ("lto6", 6, "L6", 2_500_000_000_000, DELL_REFERENCE),
    ("lto7", 7, "L7", 6_000_000_000_000, DELL_REFERENCE),
    ("lto7-m8", 7, "M8", 9_000_000_000_000, IBM_M8_REFERENCE),
    ("lto8", 8, "L8", 12_000_000_000_000, DELL_REFERENCE),
    ("lto9", 9, "L9", 18_000_000_000_000, DELL_REFERENCE),
    ("lto10-30", 10, "L10", 30_000_000_000_000, LTO10_REFERENCE),
    ("lto10-40", 10, "L10", 40_000_000_000_000, LTO10_REFERENCE),
)
_FORMATS = ("ltfs", "archivist-raw-v1")


def _edges(generation):
    """Explicitly retain the compatibility change at LTO-8, 9 and 10."""
    if 1 <= generation <= 7:
        return {
            "read": ["lto" + str(i) for i in range(max(1, generation - 2), generation + 1)],
            "write": ["lto" + str(i) for i in range(max(1, generation - 1), generation + 1)],
        }
    if generation == 8:
        media = ["lto7", "lto7-m8", "lto8"]
    elif generation == 9:
        media = ["lto8", "lto9"]
    else:
        media = ["lto10-30", "lto10-40"]
    return {"read": list(media), "write": list(media)}


def compatibility(drive_generation, media_type, operation="write", recording_format="ltfs"):
    """Return a generation-level assessment with execution qualification separate.

    Only read/write compatibility is established by the cited matrix. Append,
    erase, partitioning, WORM and driver-specific format support are not inferred.
    Unknown inputs are observations to resolve, not permission to write.
    """
    result = {
        "drive_generation": drive_generation,
        "media_type": media_type,
        "operation": operation,
        "recording_format": recording_format,
        "status": "unknown",
        "reason": "No published compatibility rule for the supplied identifiers",
        "basis": "generation-level published matrix; not attached-device evidence",
        "source_url": LTO_REFERENCE,
        "reviewed": FACTS_REVIEWED,
        "physical_tape_qualified": False,
        "requires_observed_identity": True,
    }
    known_media = {m[0] for m in _MEDIA} | {"lto" + str(i) for i in range(1, 5)}
    if type(drive_generation) is not int or not 1 <= drive_generation <= 10:
        return result
    if (
        not isinstance(media_type, str)
        or media_type not in known_media
        or operation not in ("read", "write")
    ):
        return result
    if recording_format not in _FORMATS:
        result["reason"] = "Recording format is unknown; physical compatibility is insufficient"
        return result
    if recording_format == "ltfs" and (
        drive_generation < 5 or media_type in {"lto" + str(i) for i in range(1, 5)}
    ):
        result.update(
            status="incompatible", reason="LTFS requires a partition-capable LTO-5 or later stack"
        )
        return result
    compatible = media_type in _edges(drive_generation)[operation]
    result.update(
        status="compatible" if compatible else "incompatible",
        reason=(
            "Published generation-level read/write compatibility; actual driver/format remains to be checked"
            if compatible
            else "The published matrix does not permit this drive/media operation"
        ),
    )
    if media_type == "lto7-m8":
        result["source_url"] = IBM_M8_REFERENCE
        result["recorded_density_must_be_observed"] = True
        result["barcode_is_not_density_proof"] = True
    return result


def profiles():
    """Return fresh advisory records, retaining the v2.2 preset IDs and fields."""
    media_types = [
        {
            "id": ident,
            "family": "lto",
            "cartridge_generation": generation,
            "recorded_density": density,
            "native_capacity": capacity,
            "rewritability": "rewritable-data",
            "source_url": source,
            "reviewed": FACTS_REVIEWED,
            "capacity_is_nominal": True,
        }
        for ident, generation, density, capacity, source in _MEDIA
    ]
    return {
        "format": "ArchivistMediaProfiles/1",
        "profiles": [
            {
                "id": m["id"],
                "label": (
                    "LTO-7 Type M (M8; LTO-8 drive only)"
                    if m["id"] == "lto7-m8"
                    else "LTO-"
                    + str(m["cartridge_generation"])
                    + (
                        " " + str(m["native_capacity"] // 10**12) + " TB"
                        if m["cartridge_generation"] == 10
                        else ""
                    )
                    + " (native)"
                ),
                "capacity": m["native_capacity"],
                # Kept for older callers. This is a suggested mounted adapter,
                # not the physical medium's mandatory recording format.
                "kind": "ltfs",
                "medium_id": m["id"],
                "hardware_compression_ratio": 1.0,
                "description": (
                    "Nominal decimal native capacity before reserve and transport overhead. "
                    "Actual mounted space, object limits and drive compatibility govern execution. "
                    "This preset does not detect, initialize, format or qualify a device."
                ),
                "source_url": m["source_url"],
            }
            for m in media_types
        ],
        "media_types": media_types,
        "recording_formats": [
            {
                "id": "ltfs",
                "adapter": "mounted-filesystem",
                "state": "experimental",
                "physical_tape_qualified": False,
            },
            {
                "id": "archivist-raw-v1",
                "adapter": "sequential-transport",
                "state": "file-backed-and-experimental-linux-st",
                "physical_tape_qualified": False,
            },
        ],
        "drives": [
            {
                "family": "lto",
                "generation": generation,
                "operations": _edges(generation),
                "source_url": LTO_REFERENCE,
                "reviewed": FACTS_REVIEWED,
            }
            for generation in range(1, 11)
        ],
        "basis": (
            "Medium, recording format and drive are separate. Native bytes only; no compression "
            "credit. Reserve, index, tape-file overhead and existing occupancy reduce usable space. "
            "An M8 barcode does not establish recorded density. Compatibility is not qualification."
        ),
        "physical_tape_qualified": False,
    }
