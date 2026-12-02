# 15 — Media, formats and drive compatibility

Implemented registry contract, introduced in the 2.3 workstream. This registry
contains advisory published facts. It is not a list of qualified hardware.

## Separate records

`media_profiles` retains `ArchivistMediaProfiles/1` and the legacy `profiles`
array for existing clients. Its `kind: ltfs` is an adapter suggestion only.
Additive `media_types`, `recording_formats` and `drives` arrays make the physical
medium, recorded format and operation-specific drive compatibility explicit.
All calls return fresh records, not mutable shared defaults.

A medium type carries decimal native capacity and recorded density. WORM,
cleaning media, unknown 3592/DLT variants, a barcode and a drive path must not be
silently interpreted as a writable data cartridge. Physical asset identity,
recording incarnation and attachment identity remain separate observations.
No compression ratio increases guaranteed capacity. Mounted allocation,
transport framing, repeated recovery kits, reserve and occupied space are
additional costs.

`compatibility(drive_generation, media_type, operation, recording_format)`
returns `compatible`, `incompatible` or `unknown`, with source and review date.
Only published read/write edges are inferred. Append, erase and format do not
inherit write permission. Unknown generations, formats or identifiers remain
unknown. Even a compatible result requires observed identity and does not
qualify any physical device or installed LTFS implementation.

## Published edges used by the registry

| Drive | Read/write medium types | Extra read-only medium |
|---|---|---|
| LTO-7 | L6, L7 | L5 |
| LTO-8 | L7, M8, L8 | None |
| LTO-9 | L8, L9 | None |
| LTO-10 | LTO-10 30 TB and 40 TB | None |

These edges follow the [LTO Program compatibility matrix](https://www.lto.org/lto-generation-compatibility/),
reviewed 2026-12-02. The older generation rule applies to drives 1–7 only;
it must not be extrapolated to later drives. The two LTO-10 capacities are
separate profiles, as documented by the [LTO Program](https://www.lto.org/lto-10/).

[IBM's M8 description](https://www.ibm.com/docs/en/ts4300-tape-library?topic=cartridges-lto-type-m-cartridge-m8)
establishes 9 TB native capacity and LTO-8-only read/write. It also describes
irreversible initialization from unused LTO-7 media and the possibility of
an M8-labelled cartridge containing ordinary L7 density. Archivist never
initializes media based on a preset; recorded density needs actual evidence.

## Verification boundary

Pure registry tests establish these decision rules, rejection of unknowns and
no mutation of defaults. They do not establish driver, HBA, firmware, tape
capacity, unload/reload or power-loss behavior. Device qualifications must
record the exact stack and exercised operations separately.
