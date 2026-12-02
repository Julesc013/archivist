"""Nominal media capacities, not predictions of usable space or hardware support."""

from __future__ import annotations


DELL_REFERENCE = (
    "https://www.dell.com/support/kbdoc/en-us/000134122/"
    "lto-tape-library-and-drives-frequent-asked-questions-faq"
)


def profiles():
    """Return fresh advisory records. Actual copy always checks the mounted medium."""
    capacities = (
        (5, 1_500_000_000_000),
        (6, 2_500_000_000_000),
        (7, 6_000_000_000_000),
        (8, 12_000_000_000_000),
        (9, 18_000_000_000_000),
    )
    return {
        "format": "ArchivistMediaProfiles/1",
        "profiles": [
            {
                "id": "lto" + str(generation),
                "label": "LTO-" + str(generation) + " (native)",
                "capacity": capacity,
                "kind": "ltfs",
                "hardware_compression_ratio": 1.0,
                "description": (
                    "Nominal decimal native cartridge capacity. Deduct a chosen reserve; "
                    "actual mounted free space and object limits govern copying. "
                    "This profile does not detect, format, mount or qualify a drive."
                ),
                "source_url": DELL_REFERENCE,
            }
            for generation, capacity in capacities
        ],
        "basis": (
            "Nominal native capacity only. No software/hardware compression savings are "
            "assumed. LTFS index, block allocation, existing data and reserves reduce usable "
            "space. Type M/M8 media is not an LTO-7 drive profile."
        ),
        "physical_tape_qualified": False,
    }
