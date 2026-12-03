# Archivist 2.4.0 filesystem compatibility and qualification research

**As of: 2026-12-03 (UTC).**

**Scope:** Plan-only research for Archivist 2.4.0, using the released 2.3.0 baseline identified as commit `2c7fd9f6da818dc551ee831ee35a212347f99de8`. This report does not claim that the current Archivist implementation passes the proposed qualification gates. No production changes, native filesystem tests, physical tape tests, or external writes were performed for this research.

**Evidence convention:** FACT identifies a documented behavior; INFERENCE identifies a conclusion drawn from it; PROPOSAL identifies intended implementation or qualification work; UNCERTAINTY identifies a material evidence gap. Primary-source links are included next to the associated claims. Live documentation can change; preserve the actual OS, driver, image, and documentation versions used during implementation qualification.

## 1. Recommended qualification model

**PROPOSAL:** Archivist 2.4.0 should promise a tested **OS × filesystem variant × driver/version × mount configuration × operation** combination, rather than “supports Apple/Microsoft/IBM/Linux/Sun filesystems.”

Distinguish four roles:

1. **Source:** enumerate and read accessible files, streams, and supported metadata.
2. **Staging:** hold mutable work files, resumable state, indexes, and temporary outputs.
3. **Archive destination:** store a completed archive and establish its required durability.
4. **Recovery destination:** restore an Archivist archive into an already mounted writable filesystem.

“Recovery” should not imply raw-filesystem repair, deleted-file recovery, encrypted-volume unlocking, bootable-system cloning, or replication of all native filesystem structures.

Each qualified combination also needs independent fidelity claims:

- **Content:** file data and any separately represented streams/forks.
- **Namespace:** names, directories, empty entries, links, and collision handling.
- **Metadata:** an explicitly enumerated profile.
- **Durability:** the completion condition actually established on that backend.

A mounted filesystem accepting ordinary reads and writes establishes only part of this contract.

## 2. Proposed release matrix

Everything labeled “qualify” below is a proposed release gate, **not a claim that the current Archivist implementation passes it**.

| Host and driver | Filesystem/variant | Source | Staging/archive destination | Recovery destination | Qualification boundary |
|---|---|---|---|---|---|
| macOS native | APFS case-insensitive, case-sensitive, encrypted, case-sensitive encrypted | Qualify all four | Qualify ordinary writable data volumes | Qualify bytes/tree plus explicitly implemented Apple metadata | Disk-image fixtures; test actual APFS encryption, capacity sharing, quotas, clones, and snapshot sources |
| macOS native | Unencrypted HFS+/HFSX, journaled variants | Qualify | Qualify where the tested OS exposes writable native support | Qualify Apple metadata profile | Separate result for each filesystem/format and macOS version |
| macOS legacy host/native driver | Original HFS | Legacy qualification only | No default staging commitment | No modern-host commitment | Current availability must be probed; an archived Apple guide is insufficient evidence for present macOS support |
| Linux kernel `hfs` | Original HFS | Optional legacy-source qualification | Exclude from default staging/destination set | Optional explicit legacy export only | Resource-fork handling requires dedicated tests; kernel documentation says the driver has no maintainer |
| Linux kernel `hfsplus` | HFS+, especially journaled volumes | Optional read-only qualification | Do not qualify forced journaled writes | Do not qualify forced journaled writes | Pin kernel, mount options, case/normalization behavior, and metadata exposure |
| Windows native | NTFS | Core qualification | Core qualification | Core qualification with Windows metadata profile | ADS, security descriptors, reparse points, sparse files, long names, and per-directory case sensitivity |
| Windows Server native | ReFS | Conditional qualification | Conditional qualification on supported Server hosts | Conditional qualification | Pin Server/build/ReFS version; establish feature capability rather than reusing old NTFS-versus-ReFS assumptions |
| Native Windows/macOS/Linux drivers | exFAT and FAT32 | Portable-content qualification | Conditional on file sizes and staging semantics | Portable-content recovery with metadata-loss report | No promise of NTFS/POSIX/Apple metadata fidelity |
| Linux native | ext4, XFS, Btrfs | Core Linux qualification targets | Core qualification targets | Core qualification targets with Linux metadata profile | Each must receive its own mounted-volume suite; ordinary tests on the runner’s default disk do not qualify all three |
| Linux native | ext2/ext3, F2FS, JFS | Optional additional qualification | Conditional | Conditional | Pin actual driver/kernel/features; “JFS on Linux” does not establish AIX JFS/JFS2 fidelity |
| Linux OpenZFS | ZFS | Optional qualified combination | Optional qualified combination | Optional qualified combination | Pin OpenZFS/kernel pair and dataset properties; Linux evidence does not qualify FreeBSD, illumos, or Oracle ZFS |
| FreeBSD native/OpenZFS | UFS/UFS2, ZFS | Specialist-host qualification | Specialist-host qualification | Specialist-host qualification | Native FreeBSD metadata/ACL suite |
| Oracle Solaris native | UFS and Oracle ZFS | Specialist-host qualification | Specialist-host qualification | Specialist-host qualification | Separate from Linux UFS and OpenZFS testing |
| AIX native | JFS/JFS2 | Specialist-host qualification | Specialist-host qualification | Specialist-host qualification | Native AIX build/runtime and ACL/EA tests |
| Supported IBM Storage Scale client | GPFS/Storage Scale | Specialist-cluster qualification | Specialist-cluster qualification | Specialist-cluster qualification | Exact client/kernel/cluster/protocol configuration, ACLs, HSM/recall behavior |
| Named LTFS implementation | Mounted real tape | Sequential source qualification | Archive destination only after vendor-specific durability qualification; exclude mutable staging by default | Conditional sequential recovery/export destination | Actual host, driver, HBA, drive firmware, cartridge generation, implementation/version, and mount settings |
| LTFS reference implementation with file backend | Simulated tape | Simulation qualification | Simulation qualification | Simulation qualification | Exercises LTFS code paths, not drive/media durability, interchange, transport, or physical failure behavior |
| Other mounts/third-party drivers | APFS on Linux/Windows, vendor filesystems through SMB/NFS, other legacy formats | Compatibility candidate | Capability-gated candidate | Capability-gated candidate | No blanket native or metadata-fidelity claim |

**FACT:** GitHub’s current documentation provides Linux/macOS runners with passwordless `sudo` and Windows runners running as administrators. Its image catalog changes over time; the catalog retrieved during this research included Ubuntu 22.04/24.04/26.04, Windows Server 2022/2025, and macOS 15/26. The exact image release must therefore accompany evidence; avoid `*-latest` as the sole qualification identity.

Sources: [GitHub-hosted runner privileges and specifications](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [GitHub runner-image catalog](https://github.com/actions/runner-images).

## 3. Material vendor constraints

### 3.1 Apple

**FACT:** Apple documents four APFS formats distinguished by case sensitivity and encryption. Multiple volumes in one APFS container share free space, with optional volume reserves and quotas. Summing reported free space from sibling volumes would therefore overstate independent capacity.

Source: [Apple Disk Utility filesystem formats](https://support.apple.com/guide/disk-utility/file-system-formats-dsku19ed921c/mac).

**FACT:** APFS clones share unchanged blocks. An APFS snapshot is a read-only point-in-time view. These properties are useful for stable inputs and efficient local copies, but **INFERENCE:** neither establishes independent backup media or an independent failure domain.

Sources: [About Apple File System](https://developer.apple.com/documentation/foundation/about-apple-file-system), [View APFS snapshots](https://support.apple.com/en-gb/guide/disk-utility/dskuf82354dc/22.7/mac/26).

**FACT:** Apple’s retired APFS guide documents normalization-preserving APFS names, normalization-insensitive comparisons in High Sierra-era implementations, and different HFS+ normalization rules. Because that guide is explicitly retired, use it to identify test cases—not to hard-code a supposedly current Unicode version.

Source: [Archived APFS FAQ](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/APFS_Guide/FAQ/FAQ.html).

**PROPOSAL:** Preserve the original name representation in the archive; do not normalize or lowercase names on ingestion. Before restore, detect collisions under the actual destination directory’s comparison behavior. Test composed/decomposed accents, case-only differences, non-BMP characters, invalid POSIX byte names from Linux, and names forbidden on the target.

**FACT:** Apple’s `copyfile` interface explicitly handles extended attributes, ACLs, resource forks, Finder information, and AppleDouble serialization. Copying the ordinary data stream alone is not a complete Apple metadata model.

Source: [Apple-maintained copyfile documentation/source](https://github.com/apple-oss-distributions/copyfile/blob/main/copyfile.3).

**FACT — FUTURE DOCUMENTED BOUNDARY:** As of the 2026-12-03 research date, Apple has published a notice stating that **macOS 28 and later will retain unencrypted HFS+ support but discontinue encrypted Mac OS Extended/CoreStorage volume support**. This is a published future compatibility boundary. It is not evidence that macOS 28 is currently deployed, available on hosted CI, or qualified for Archivist.

Source: [Apple notice: support for encrypted Mac OS Extended disks in macOS 28 or later](https://support.apple.com/en-us/125615).

**FACT / UNCERTAINTY:** Apple’s archived filesystem guide says original HFS was read-only from macOS 10.6 onward; it does not establish availability on today’s macOS releases. Linux documents original HFS as unmaintained and exposes fork/metadata semantics that can be lost by naïve copies. Do not advertise original HFS as an ordinary current macOS writable format.

Sources: [Archived Apple filesystem guide](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/FileSystemProgrammingGuide/FileSystemDetails/FileSystemDetails.html), [Linux HFS documentation](https://www.kernel.org/doc/html/latest/filesystems/hfs.html).

**FACT:** The historical HFS format uses 31-byte filename strings and does not store script information with the filename. HFS+ is a different format with a broader naming model. Preserve this distinction in any legacy fixture and name-conversion policy.

Source: [Apple Technical Note TN1150: HFS Plus Volume Format](https://developer.apple.com/library/archive/technotes/tn/tn1150.html).

**FACT:** Linux `hfsplus` documentation describes forced writes to journaled or locked volumes as use-at-own-risk; retrieved kernel code otherwise mounts journaled volumes read-only.

Sources: [Linux HFS+ documentation](https://docs.kernel.org/6.2/filesystems/hfsplus.html), [Linux HFS+ mount implementation](https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/+/8934827db5403eae57d4537114a9ff88b0a8460f/fs/hfsplus/super.c).

### 3.2 Microsoft and Linux

**FACT:** NTFS case sensitivity can be set per directory. ext4 also supports per-directory case-insensitive lookup when the filesystem enables casefolding. A filesystem name alone does not determine collision behavior.

Sources: [NTFS case sensitivity](https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity), [ext4 general information](https://www.kernel.org/doc/html/latest/admin-guide/ext4.html).

**FACT:** Current Microsoft ReFS documentation lists hard links, named streams, ACLs, sparse files, and other capabilities that older summaries often say are absent. EFS support is listed for Windows Server 2025 only; removable media remain unsupported. Therefore, feature checks and version-specific fixtures are essential.

Source: [Microsoft ReFS overview](https://learn.microsoft.com/en-us/windows-server/storage/refs/refs-overview).

**FACT:** Linux’s NTFS3 driver documents read/write support and its own mount options, ACL behavior, stream interface, and dirty-volume handling. This is a different qualification cell from native Windows NTFS; documentation for a current kernel is not evidence for the kernel shipped on a selected CI image.

Source: [Linux NTFS3 documentation](https://www.kernel.org/doc/html/latest/filesystems/ntfs3.html).

**FACT:** Microsoft documents different functionality for NTFS, exFAT, UDF, and FAT32, including differences in links, sparse files, extended attributes, and named streams. Portable archive storage on a filesystem is separate from restoring all source metadata directly into that filesystem.

Source: [Microsoft filesystem functionality comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison/).

**FACT:** Linux fscrypt documentation explains that encrypted data is exposed as plaintext when an appropriate key is available, while names presented without a key have special encodings and are not a stable archive naming contract. Qualification must include readable/unlocked inputs and missing-key failure behavior rather than treating encryption as a filename-only property.

Source: [Linux filesystem-level encryption documentation](https://docs.kernel.org/filesystems/fscrypt.html).

### 3.3 IBM, Sun/Oracle, and BSD

**FACT:** OpenZFS documents materially different ACL models by platform: Linux POSIX ACLs versus FreeBSD NFSv4-style ACLs. Dataset properties can also disable effective ACL support.

Source: [OpenZFS ACLs and extended attributes](https://openzfs.github.io/openzfs-docs/Basic%20Concepts/Datasets/ACLs.html).

**FACT:** OpenZFS’s supported kernel range depends on the chosen release. The project identifies its branch `META` file’s `Linux-Minimum`/`Linux-Maximum` values as the authoritative range. Therefore, installing an arbitrary OpenZFS release on a hosted image is not a sound fixture assumption.

Source: [OpenZFS project FAQ](https://openzfs.github.io/openzfs-docs/Project%20and%20Community/FAQ.html).

**FACT:** Oracle Solaris documents both UFS and ZFS; UFS is legacy and not a supported bootable root filesystem. Linux UFS documentation requires selecting the UFS variant because implementations differ.

**UNCERTAINTY:** Indexed Linux sources conflict over write-support descriptions: the current UFS user documentation labels several variants read/write, whereas an indexed Kconfig still describes write support as dangerous/experimental and UFS2 as read-only. Pin the actual kernel/configuration and keep Linux UFS write qualification out of the default plan until this discrepancy is resolved for that tested build.

Sources: [Oracle Solaris filesystems](https://docs.oracle.com/cd/E37838_01/html/E66174/gpknc.html), [Linux UFS documentation](https://docs.kernel.org/admin-guide/ufs.html), [Indexed Linux UFS Kconfig](https://kernel.googlesource.com/pub/scm/linux/kernel/git/modules/linux/+/refs/heads/master/fs/ufs/Kconfig).

**FACT:** AIX JFS2 extended-attribute formats and security support are configuration-sensitive; IBM Storage Scale support is explicitly versioned by OS, architecture, and kernel. Native access through an ordinary filesystem API does not establish complete metadata fidelity.

Sources: [AIX 7.3 JFS2 `crfs` command](https://www.ibm.com/docs/en/aix/7.3.0?topic=c-crfs-command), [AIX filesystem configuration](https://www.ibm.com/docs/en/aix/7.2.0?topic=management-filesystem-configuration), [IBM Storage Scale support FAQ](https://www.ibm.com/docs/en/storage-scale?topic=STXKQY%2Fgpfsclustersfaq.htm).

**FACT:** Linux JFS documentation describes Linux-specific mount and character-encoding options. This must be qualified separately from AIX JFS/JFS2.

Source: [IBM’s JFS for Linux documentation](https://docs.kernel.org/6.5/admin-guide/jfs.html).

**FACT:** IBM’s archive/HSM integration has distinct file migration/save behavior, and its documented tape migration omits permissions/ACLs. An Archivist integration must define its own fidelity contract rather than inherit a broad “IBM filesystem supported” claim.

Sources: [IBM file migration](https://www.ibm.com/docs/en/storage-archive-ee/1.3.5?topic=tape-managing-file-migration), [IBM file save](https://www.ibm.com/docs/en/storage-archive-ee/1.3.6?topic=tape-managing-file-save).

**FACT:** IBM documents recall failures caused by absent tape, inconsistent metadata, unavailable space-management services, and media errors. Reading a file through an HSM-backed namespace can therefore depend on a separate recall workflow and physical media availability.

Source: [IBM troubleshooting failed recalls](https://www.ibm.com/docs/en/storage-archive-ee/1.3.5?topic=troubleshooting-failed-recalls).

## 4. LTFS requires its own completion protocol

**FACT:** IBM SDE 2.4.8 says ordinary `sync`, `fdatasync`, and `fsync` do **not** initiate LTFS index synchronization. A file’s bytes can be on tape while its updated index remains uncommitted. Its supported sync mechanisms include configured close/time behavior, unmount, and the `ltfs.sync` virtual extended attribute.

Source: [IBM SDE sync operation](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-sync-operation).

**PROPOSAL:** Expose separate states:

`content written → archive manifest validated → implementation-specific LTFS index sync confirmed → completed`

For tape-qualified verification, add unmount completion, remount/reload, and fresh read-back checks. Do not silently label a successful file copy as physically tape-verified.

**FACT:** IBM LTFS overwrites append new data rather than reclaiming the previous tape region; deleting an index entry does not restore tape capacity. IBM also limits ordinary ownership/permission changes and warns that extended attributes are not universally portable.

Sources: [IBM overwrite/delete semantics](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-overwriting-erasing-file), [IBM tape access limitations](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=systems-accessing-tape-media).

**PROPOSAL:** Keep mutable staging/state on qualified random-access storage. Use LTFS for sequential sources and completed archive payloads. Single-drive migration needs disk staging or explicit media swaps; dual-drive streaming is a separate qualification case.

**FACT:** LTFS format interchange does not itself establish physical media interchange: ISO explicitly separates format compatibility from media/device compatibility. IBM SDE support matrices name particular operating systems, HBAs, and drive generations; the researched 2.4.8 requirements exclude WORM media.

Sources: [ISO/IEC 20919:2021 LTFS specification](https://www.iso.org/standard/80598.html), [IBM SDE 2.4.8 system requirements](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=planning-system-requirements), [SNIA LTFS specification 2.5.1](https://www.snia.org/sites/default/files/technical-work/ltfs/release/SNIA-LTFS-Format-2-5-1-Standard.pdf).

**FACT:** The LTFS reference implementation provides a filesystem interface for LTFS-formatted tape and identifies its targeted format specification. Its own issue tracker records a version-specific file-backend problem with non-LTO5 formatting. The file backend is therefore a useful simulation candidate, not evidence for current reliability across all emulated generations.

Sources: [LTFS reference implementation](https://github.com/LinearTapeFileSystem/ltfs), [File-backend generation issue](https://github.com/LinearTapeFileSystem/ltfs/issues/535).

**EVIDENCE LIMIT:** The project’s file-backend wiki was not directly retrievable during this research. Detailed emulator mechanics observed through a mirror are deliberately not relied upon as independently verified primary-source claims here. Implementation work should inspect the pinned reference source and its own documentation.

**FACT:** IBM documented historical implementation-specific filename bugs in Spectrum Archive SDE 2.4.0.1–2.4.1.0 and related editions that could produce invalid tapes and index rollback. This is historical evidence motivating exact implementation/version qualification, not an assertion that current releases retain the bug.

Source: [IBM filename-encoding defect notice](https://www.ibm.com/support/pages/node/871930).

**FACT:** IBM’s symbolic-link support and compatibility depend on implementation/version and mount settings. Its documentation describes older versions failing to mount tapes with unsupported symbolic-link information.

Source: [IBM LTFS enabling symbolic links](https://www.ibm.com/docs/en/storage-archive-sde/2.4.7?topic=ltfs-enabling-symbolic-links).

## 5. Concrete fixture and failure-test proposal

### 5.1 Feasible hosted fixture candidates

The following are engineering proposals subject to an initial provisioning check on each exact runner image. No native fixtures were executed for this report.

- **macOS:** isolated `hdiutil`/`diskutil` disk images for APFS/APFS case-sensitive and native HFS+ variants; actual encrypted APFS volumes with temporary credentials; two sibling APFS volumes sharing one container; quotas/reserves; clone files; read-only snapshot inputs. Discover accepted format options from the actual host rather than assuming aliases remain identical across releases. Apple documents creating filesystem-bearing disk images, including APFS and case-sensitive APFS: [Apple disk-image creation guide](https://support.apple.com/en-ca/guide/disk-utility/dskutl11888/mac).
- **Windows Server:** isolated VHD/VHDX volumes for NTFS; ReFS if supported by that runner build and virtual-disk path; exFAT/FAT32; NTFS case-sensitive directories, ADS, hard links, sparse files, security descriptors, and reparse points. Microsoft documents attaching VHDs as local drives, including read-only attachment: [VHD attachment](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/attach-vdisk).
- **Linux:** loopback images for ext4/XFS/Btrfs/exFAT/FAT32; optional JFS/HFS/HFS+/NTFS3 if the selected kernel exposes those drivers; file-backed OpenZFS pools if a compatible module is available; LTFS reference file backend under FUSE.
- **Specialist qualification:** AIX, Solaris/illumos, native FreeBSD, Storage Scale clusters, HSM recall, tape HBAs/drives/media, and power/interconnect failure. Hosted simulation is not a substitute.

### 5.2 Critical test distinctions

1. An encrypted `.dmg` containing ordinary APFS does not test **APFS volume encryption**.
2. A folder named “APFS” on ext4 does not test APFS.
3. Running Linux tools against a Windows-mounted share does not test native Linux filesystem semantics.
4. A logical file copy, filesystem clone, and independently stored archive copy need distinct recorded outcomes.
5. Skipped fixture creation must remain **unqualified/skipped**, never become a green filesystem-support result.
6. Metadata exposed through SMB/NFS is the client/protocol/server combination’s view; it is not automatically the underlying native filesystem’s complete metadata model.

### 5.3 Shared end-to-end cases

- Empty files/directories; large and sparse files; hard-link groups; symlink cycles; metadata on symlinks; Apple resource forks/Finder information; Windows streams; ACLs/xattrs; timestamps with target-resolution differences.
- Case/Unicode collisions, reserved target names, trailing spaces/dots, long components/paths, and unreadable names.
- Read-only source and target, quota exhaustion, out-of-space, missing encryption keys, permission-denied metadata, source mutation during enumeration/copy, and inaccessible HSM content.
- Interrupted copy at each commit boundary; short/failed writes; injected corruption; stale checkpoint; renamed/replaced source; target disconnect; repeated resume; archive-format/version mismatch.
- Bulk migration with several archives, duplicates, pre-existing targets, corrupt members, one failing archive among successful ones, bounded concurrency, resumability, and per-archive verification.
- Recovery verifies content and metadata separately; strict policy fails on unsupported fidelity, while an explicit portable policy produces a machine-readable loss report.
- Physical tape qualification additionally covers end-of-media, index-sync failure, unmount completion, cartridge swap, read-only media, reload/read-back, and exact cross-drive/media interchange combinations.

### 5.4 Proposed evidence artifact

Produce one machine-readable record per test cell containing:

- OS/build and architecture.
- Runner image identity.
- Filesystem and variant.
- Driver version.
- Mount/dataset options.
- Volume identity and role.
- Fixture hash.
- Tests executed.
- Content-hash and metadata comparisons.
- Skips and failures.
- Final qualified capability set.

This makes “supported” auditable and prevents new host images from silently inheriting old qualification.

## 6. Implementation boundaries and unresolved qualification work

**PROPOSAL:** Keep filesystem administration outside automatic archive operations. Archive operations should use already mounted accessible volumes and their available capabilities. The compatibility layer should not automatically format devices, force dirty-volume writes, disable journaling, change encryption, repair filesystems, or downgrade metadata preservation silently.

**PROPOSAL:** Represent source and destination identity separately from a displayed path. A bind mount, alias, APFS sibling volume, clone, or filesystem share can make two paths appear distinct while they share capacity or a failure domain. Detect the relationships the platform can report, and record uncertainty when physical independence cannot be established.

**PROPOSAL:** A bulk archive copy should preserve immutable archive content identifiers and provenance while recording a separate transfer/copy identity and destination verification result. A format migration that transforms archive structure is a distinct operation with its own compatibility and re-verification gates.

**UNCERTAINTY:** This research establishes documentation-backed constraints and feasible testing approaches, not actual Archivist metadata support, OS build support, runtime portability, or physical tape qualification. Those claims require the repository audit and the proposed execution evidence.

**UNCERTAINTY:** Original HFS availability on current macOS, the actual Linux UFS write configuration of a chosen kernel, ReFS fixture provisioning on a chosen hosted image, APFS snapshot fixture privileges, optional Linux modules, and LTFS simulator behavior all require targeted provisioning checks. Specialist-host and hardware gaps must remain visible in release documentation.
