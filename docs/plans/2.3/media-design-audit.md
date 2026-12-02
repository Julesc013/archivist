# Archivist media design audit and qualification plan

Review date: 2 December 2026, Australia/Melbourne. Baseline: Archivist 2.2.0 at commit [e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6](https://github.com/Julesc013/archivist/tree/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6).

This is a read-only source review and proposed implementation plan. No product source was changed, no new hardware test was performed, and proposed features below are not claims of implemented support. Recommendations are version-agnostic; format and API compatibility should determine release numbering.

## 1. Findings in the released implementation

| Component and exact anchor | Observed behavior | Design consequence |
|---|---|---|
| [Media profiles](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/media_profiles.py#L12) | Advisory LTO-5 through LTO-9 native capacities; all presets select LTFS; no hardware qualification is claimed. | Separate medium characteristics, recording format and drive compatibility. |
| [Allocation](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L635) | Different capacities, reserves, occupancy and maximum file sizes are accepted. Complete payload groups include required directory metadata. Only disk and LTFS kinds are accepted. | Heterogeneous capacity planning already exists; compatibility-aware placement and raw transport accounting are additional work. |
| [Allocation result](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L803) | First-fit decreasing, explicitly not globally optimal; no predicted compression credit. | Preserve these honest labels; packing success is not guaranteed physical capacity. |
| [Measured allocation](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L958) | Uses measured object footprints when a build is supplied and reports metadata closure. | Use immutable staged objects as the tape-writing input. |
| [Destination registration](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/destinations.py#L266) | Disk and experimental mounted Linux LTFS are implemented; raw tape and optical burning are not. | An additional preset cannot enable an absent transport adapter. |
| [Copy preflight](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/destinations.py#L491) | Checks destination identity, read-only state, per-file limits, actual free space, configured capacity and reserve. | Retain execution-time checks after offline planning. |
| [LTFS publication](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/destinations.py#L980) | Exclusive mounted-filesystem publication with owned-prefix continuation and commit-last controls. | Raw tape needs its own positioning, filemark and interruption protocol. |
| [Raw tape specification](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/09-raw-tape-design.md#L1) | Explicitly a design contract; no writer, spanning reader or robotics adapter. | Refine the contract before implementation and qualification. |
| [Health observations](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/health.py#L1) | Explicit queries; deliberately avoids TapeAlert reads that may clear alert state. | Describe diagnostic side effects accurately; avoid unrestricted automatic device probing. |

Two concrete raw-design refinements are needed:

1. **Charge the actual transport layout.** The [allocator charges the recovery kit once per medium](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L749), whereas the [raw layout proposes complete archive-set groups](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/09-raw-tape-design.md#L47), each containing recovery material. Charge kit duplication per actual group, outer TAR headers and padding, bootstrap/terminal records, qualified tape-file overhead and reserve.
2. **Separate writing from verification.** The [proposed state table](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/09-raw-tape-design.md#L90) requires full group readback before the next group. A streaming implementation should distinguish written, synchronized, volume-closed, readback-verified and unload/reload-verified states. A sequential write pass followed by a separate verification pass can avoid repeated repositioning without claiming premature verification.

## 2. Separate identities and capabilities

Proposed entities or records should preserve these distinctions. This does not require separate services or an elaborate plugin framework.

| Concept | Minimum useful facts | Reason |
|---|---|---|
| Physical medium asset | Internal asset ID; cartridge/disk family and subtype; observed manufacturer identifier; barcode; rewritable/WORM/cleaning classification | A printed label is evidence, not sufficient identity. |
| Recorded volume | Volume UUID, recording incarnation, creation event, set membership | Reformatting a reusable cartridge creates a different recorded volume on the same physical asset. |
| Attachment | Observed path/device mapping, mount or device-session identity, connection context, observation time | The same volume can move between machines, mount points and drives. A path is not a permanent volume identity. |
| Drive or endpoint | Vendor/model/serial, firmware, HBA/connection, OS driver, relevant block and partition capabilities | Determines available operations for a particular attachment. |
| Recording format | Density, partition layout, filesystem/LTFS/raw transport version, required reader features | Separates physical compatibility from interpretation of recorded bytes. |
| Artifact and replica location | Immutable hash and length; volume identity plus file/group position | Content identity survives copying and movement. |
| Capability observation | Operation; supported/unsupported/unknown; configured versus observed value; source and timestamp; qualification tuple | Explains availability without turning unknown into supported. |

Do not infer HDD/SSD, cartridge generation or transport reliability from a filesystem name. Keep read, write, append, format, erase, load and unload capabilities separate. A generic supported boolean conceals important differences.

## 3. Compatibility facts that affect the design

### LTO generation compatibility

The LTO Program currently publishes this generation-level compatibility [O1]:

| Drive | Read/write media | Additional read-only media |
|---|---|---|
| LTO-7 | LTO-6 and LTO-7 | LTO-5 |
| LTO-8 | LTO-7, M8 and LTO-8 | None listed |
| LTO-9 | LTO-8 and LTO-9 | None listed |
| LTO-10 | LTO-10, including 30 TB and 40 TB variants | None listed |

A universal two-generations-back rule is incorrect. The application's compatibility registry should express operation-specific edges between the observed medium/format and drive/stack.

IBM documents that M8 initialization requires unused LTO-7 media, is irreversible to ordinary L7, and produces media readable/writable only in an LTO-8 drive. An M8 barcode can also be attached to a cartridge inadvertently initialized at L7 density [O2]. Barcode recognition therefore cannot establish recorded density.

IBM 3592 compatibility additionally depends on cartridge type, recording density, drive model and encryption state. Its matrix distinguishes JC densities and newer JF/70F media; some combinations offer reformatting rather than reading [O3]. DLT/SDLT require their own manufacturer compatibility entries [O4].

### LTFS versus raw tape

LTFS defines one index partition and one data partition, separately from a particular implementation [O5]. IBM's supported-media documentation distinguishes native capacity from usable LTFS capacity, describes data-dependent hardware compression and excludes WORM from that Storage Archive implementation [O6]. Avoid treating those implementation restrictions or default partition sizes as universal constants.

The Linux tape driver documents block-size constraints, synchronous versus immediate filemarks, early-warning EOM behavior, possible loss of position after reset and compression commands that may succeed without establishing compression capability. MTEOM positions at end of recorded data; it does not query free capacity [O7]. These are sequential transport semantics, not ordinary filesystem append semantics.

GNU tar's own multi-volume archives cannot use tar's compression pipeline [O8]. An uncompressed outer TAR containing already compressed artifacts is a distinct and suitable candidate construction.

## 4. Proposed allocation and compression policy

Keep the logical package plan separate from its physical placements. A package may have several replicas; metadata required for independent recovery must be present and charged on every applicable medium.

For each candidate placement, account for:

- Measured encoded payload and sidecar lengths, or clearly identified conservative estimates before building.
- Metadata and recovery material at their actual duplication frequency.
- Transport-specific headers, padding and completion records.
- Known occupied/consumed capacity, an explicit reserve and relevant maximum-object limits.
- A compatible drive/format path and the requested replica policy.

Software compression and drive hardware compression are independent settings. Budget no extra hardware-compression benefit for encoded objects. A qualified adapter can expose a requested and read-back hardware setting; otherwise record its state as unknown. Advertising a compression ratio must never increase guaranteed available capacity.

After cancellation or an incomplete tape write, do not free consumed media capacity merely because a journal entry or catalogue selection was rolled back. Refresh actual observations where possible and retain conservative uncertainty where it cannot be measured.

An allocation should explain unallocated groups: insufficient usable bytes, maximum object size, incompatible drive, unsupported format, missing required metadata or unavailable medium. Optimizing utilization can remain a secondary objective behind recoverability and compatibility.

## 5. Proposed raw-tape MVP and spanning policy

Initial scope: Linux, one explicitly selected non-rewinding SCSI drive, a named qualified drive/media profile, manual changes and already-built content-verified staged artifacts. Preserve the staged originals throughout writing and verification.

Use the existing proposed sequence of a bounded bootstrap, complete ordinary archive-set groups in outer PAX TAR, and a terminal inventory. Before implementation, fix canonical records, maximum lengths, block/record-size rules, feature negotiation and standalone-reader behavior.

The implementation should:

- Own one device session; bind the observed drive, loaded volume, position/configuration and selected staged hashes.
- Revalidate after load, reset, cancellation or ambiguous errors.
- Record device-acknowledged bytes, synchronization and verified readback as separate observations.
- Treat a terminal record as an inventory/completeness statement; a subsequent readback event establishes verification.
- Retain completed earlier groups when a tail is incomplete. Show the incomplete volume state explicitly.
- Avoid automatic byte-offset resume, rewind or rewrite after uncertainty.
- Keep native tape control separate from existing disk/LTFS prefix-resume code.

**First spanning policy:** change cartridges only between complete transport groups. Mixed capacities are allowed when the drive/media compatibility edges permit them. If one group cannot fit, assign a larger compatible volume or require rebuilding smaller logical packages while sources remain available.

**Later encoded-object segmentation:** implement and test an independent reassembler before enabling its writer. Segment records must bind artifact identity, ordinal, offset, length, segment digest and total artifact length/digest. Reject gaps, overlap, conflicting duplicates and incomplete tails. Reassemble and verify before ordinary extraction; identify exactly which artifacts depend on missing volumes. Every cartridge needs a useful local inventory and recovery instructions.

Windows raw support should be a separate adapter against Windows tape facilities [O9], with its own qualification. Legacy media and robotics should follow the proven manual workflow rather than widening the first writer's scope.

## 6. Irreversible operations and transaction terminology

An application journal provides durable intent, evidence and reconciliation. It cannot undo tape overwrite. IBM's driver reference explicitly treats write, write-filemark and erase as overwrite-capable operations and distinguishes append-only protection from deliberate overwrite authorization [O10].

Keep these operations visibly distinct:

| Operation | Proposed policy |
|---|---|
| Inspect a specified attachment | Bounded documented queries; report diagnostic side effects and uncertainty. |
| Write a designated new recorded volume | Explicit volume-creation operation with observed medium identity and appropriate authorization. |
| Append to a recognized volume | Require valid prior records and a freshly established append position. |
| Reformat, repartition, erase or change an irreversible density | Separate destructive operation; never invoke automatically to satisfy a compatibility check. |
| Recover after uncertain write | Read-only diagnosis and journal reconciliation first; retained staged bytes remain the retry source. |
| Move media through robotics | Bind expected slot/drive/media and verify resulting custody; ambiguous moves remain unresolved. |

Filemark and synchronization success is not a claim of long-term media reliability. Verification reports should distinguish ordinary readback from an independent unload/reload event and, where exercised, another compatible drive.

## 7. Implementation gates

| Gate | Required evidence | Claim it establishes |
|---|---|---|
| Pure model and parser | Deterministic fault injection, malformed input, capacity and compatibility invariants | State-machine and format behavior in the model. |
| Independent recovery | Standard TAR interoperability; sealed standalone reader; original workspace, application and sources absent | Recovery independence for tested fixtures. |
| Native virtual tape | Pinned emulator, OS/driver/tool versions, actual device-interface execution | Native interface behavior against that emulator. |
| Mounted LTFS qualification | Exact implementation/backend; interruption, publication and remount evidence | The tested mounted-filesystem scope. |
| Physical drive/media tuple | Drive/HBA/firmware/OS/media identity; full-capacity EOM, interruption, finalization, unload/reload and restored hashes | Only the named physical configuration and exercised operations. |
| Robotics | Actual inventory, slot/drive moves, ambiguous results, wrong media and operator intervention | The named library workflow. |

The upstream mhVTL project provides a pseudo HBA and userspace SCSI processing [O11]. It is a useful candidate native simulation layer when pinned and run in disposable infrastructure. Its emulated product names are not evidence about physical drives with those names.

Essential fault cases include positive short writes, deferred synchronization errors, early/late EOM, filemark failures, reset/lost position, process death, cancellation, callback failures, wrong volume with the expected barcode, unsupported compression controls, missing terminal records and contradictory segment coverage. Include bounded outer-TAR parsing and path/link attacks.

Small virtual volumes and application-imposed limits can exercise modeled EOM logic. Physical EOM qualification requires actual media-exhaustion evidence on designated test media. Do not substitute a compressible dummy stream for a measured physical-capacity result without recording the drive's actual compression behavior.

## 8. Recommended implementation sequence

1. Finalize the identity/capability records and compatibility registry; add clear UI explanations.
2. Extend the existing allocator with compatibility edges and transport-specific accounting while preserving metadata closure and measured-size behavior.
3. Integrate durable multi-location jobs and attachment revalidation through the shared application layer.
4. Refine the raw transport contract and implement its independent reader plus deterministic model.
5. Add the native virtual-tape gate and one narrow Linux writer.
6. Qualify the named physical configuration before making the corresponding stable hardware-support claim.
7. Add segmentation, additional OS/media adapters and robotics independently when their own readers and gates pass.

Feature size does not determine a major version. Public archive/API/CLI/workspace compatibility does. Keep product versions, transport format versions and required reader features independent; unknown required features must fail closed.

## Primary references

- **O1:** LTO Program, [LTO generation compatibility](https://www.lto.org/lto-generation-compatibility/).
- **O2:** IBM TS4500 documentation, [LTO Type M cartridge (M8)](https://www.ibm.com/docs/en/ts4500-tape-library/1.12.3?topic=media-lto-type-m-cartridge-m8).
- **O3:** IBM, [Cartridges compatible with 3592 tape drives](https://www.ibm.com/docs/en/3592-rackmount?topic=cartridges-that-are-compatible-3592-tape-drives).
- **O4:** Quantum, [Media compatibility](https://www.quantum.com/en/service-support/compatibilityguides/media/).
- **O5:** SNIA, [LTFS format specification](https://www.snia.org/tech_activities/standards/curr_standards/ltfs), including the [version 2.5 technical position](https://www.snia.org/sites/default/files/2025-03/SNIA-LTFS-Format-v2.5-Technical-Position.pdf).
- **O6:** IBM Storage Archive Library Edition, [Supported tape drives and media](https://www.ibm.com/docs/en/storage-archive-le/2.4.8?topic=planning-supported-tape-drives-media).
- **O7:** Linux kernel documentation, [The SCSI Tape Driver](https://docs.kernel.org/scsi/st.html).
- **O8:** GNU tar manual, [Using Less Space through Compression](https://www.gnu.org/software/tar/manual/html_section/Compression.html) and [Using Multiple Tapes](https://www.gnu.org/software/tar/manual/html_section/Using-Multiple-Tapes.html).
- **O9:** Microsoft, [Tape Backup](https://learn.microsoft.com/en-us/windows/win32/backup/tape-backup).
- **O10:** IBM, [Tape Device Drivers Programming Reference, GA32-0566-09](https://www.ibm.com/support/pages/system/files/inline-files/%24FILE/GA32-0566-09_0.pdf), data-safe/append-only mode section. This is a historical programming reference; qualify the actual installed driver and firmware independently.
- **O11:** Upstream [mhVTL project](https://github.com/markh794/mhvtl), README and installation documentation.

These references were reviewed on 2 December 2026. Mutable vendor pages should be retained with a retrieval date and specific applicable product/version when converted into shipped compatibility records.
