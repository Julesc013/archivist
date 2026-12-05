# Filesystem roles, preservation and qualification

Archivist 2.4 works with files exposed by an operating system's mounted driver.
Support depends on **the host, driver, storage role, preservation profile and
observed operation**. A recognizable filesystem name is not a certification of
every device or mount using that name. Completed results must come from the
[release evidence](../validation/README.md) for the exact release commit.

This guide describes implemented role checks and the configured qualification
cells. A configured cell is not a passing result. In particular, the additional
Linux report distinguishes `PASS`, `FAIL` and `UNAVAILABLE` for each format.
Missing tools or kernel support do not count as successful native tests.

Explicit [source-media protection](operator.md#preserve-source-media-explicitly)
also checks observed volume/backing separation for every writable role. This is
independent of whether a filesystem is readable: an unsupported or unavailable
backing topology may prevent strict protected-media operation even when ordinary
mounted files are accessible. The cross-host corpus gate tests selected archive
bytes and metadata policies; it does not make one OS natively mount another OS's
filesystem or qualify an unseen controller.

## Inspect the path and choose its role

```sh
python3 archivist.py inspect-storage /media/source --role source
python3 archivist.py inspect-storage /media/staging --role staging
python3 archivist.py inspect-storage /media/archive --role archive_source
python3 archivist.py inspect-storage /media/recovered --role restore
```

These observations are read-only and do not create a workspace or probe file.
For a nonexistent path they describe the nearest existing ancestor; that is not
evidence that an absent removable disk is attached. The report includes native
driver/mount identity, observed read-only state, space, known file/name limits,
shared-pool observations where available, and remaining uncertainty. It does
not infer SSD/HDD, a tape generation or a controller from a filesystem name.

| Role | Required behavior |
|---|---|
| Source | Read selected ordinary files and directories; report excluded objects, unreadable paths and source changes. A read-only mount is permitted. |
| Recovery/archive source | Read and validate sealed recovery data and the archive's own helper. A read-only mount is permitted. Ordinary recovery can report degraded optional parity while intact payload/native objects remain recoverable. |
| Staging | Retain encoded packages and evidence with adequate space and file limits; pass the owned write/readback/flush/no-replace exercise. Ordinary staging requires random-access storage. |
| Replica destination | Register an identity-bound destination; copy the complete selected package closure and perform fresh readback. LTFS uses its explicit separate adapter. |
| Restore destination | Use a new owned output directory; validate target names and file sizes, expanded capacity and the selected metadata policy; verify the output actually written. |
| Workspace and scratch | Provide reliable local random-access database and temporary-file semantics. Known read-only and LTFS output roles refuse before locks, markers or database creation. |

Mounted readability does not imply that a format can hold Archivist's archive
layout or perform exclusive output publication. Generic disk outputs fail closed
if their native no-replace operation is unavailable. The application never
formats a disk, forces a mount, enables a driver, decrypts a volume or elevates
itself to make a role work.

Copying, external catalogue adoption and completed batch-target reuse require
every declared sidecar, including optional PAR2 objects. This is stricter than
ordinary recovery, which can recover intact data while reporting missing or
damaged optional parity as degraded. Neither path ignores corrupt required
payload, manifest, receipt or native-stream objects.

## Filesystem and host matrix

The rows below describe the available implementation and configured test scope.
Use the exact report to determine whether that cell passed for a release; driver
versions, mount options and native metadata behavior remain part of its scope.

| Filesystem / host | Source and recovery reads | Staging, replica and restore outputs | Qualification boundary |
|---|---|---|---|
| APFS on native macOS | Mounted and unlocked ordinary files; optional `apple-forks-v1` capture | Ordinary output roles with actual probes; native Apple metadata on compatible targets | Owned images on Apple silicon and Intel: ordinary, case-sensitive, encrypted, and case-sensitive encrypted APFS. Shared-container/quota fixture is separate from those volume variants. |
| HFS+ / HFSX on native macOS | Ordinary files; optional `apple-forks-v1` capture | Ordinary output roles with native Apple metadata policy | Owned images cover case-insensitive/case-sensitive and journaled/unjournaled variants. This does not qualify CoreStorage encryption, original HFS, or old macOS versions. |
| Original HFS on Linux | Additional **read-only logical-source** cell, when `hformat` and the kernel HFS driver are available | No output-role or archive-layout qualification | Uses short ASCII fixture names and verifies data-fork bytes after independent recovery to host storage. Resource forks, Finder metadata, legacy encodings and native classic-Mac behavior are outside this cell. |
| HFS+ through Linux `hfsplus` | Ordinary logical reads can use a readable mount | No Linux HFS+ output qualification; no forced journaled/locked writes | Native Apple metadata preservation requires macOS. Linux source access is not a native HFS+/APFS preservation result. |
| NTFS on native Windows | Ordinary files; optional `windows-ads-v1` capture | Ordinary output roles; native ADS requires a supporting destination | Owned VHDX cell on Windows Server 2022. This does not establish Windows client editions, ReFS, EFS key preservation or every NTFS option. |
| NTFS on Linux | Logical files through the actual mounted driver | Ordinary output roles subject to probes | Required owned-image cell records `ntfs3` or the actual NTFS-3G/FUSE driver. Generic `fuseblk` is not relabelled as detected NTFS in runtime inspection. Windows ADS capture is not inferred. |
| FAT32 / exFAT on Linux and native Windows | Ordinary logical files; read-only archive sources | Ordinary output roles with per-file limits and observed timestamp/mode losses | Required native cells include both host families. FAT's known upper bound is 4,294,967,295 bytes per file. Native ADS restore refuses; use explicit portable export when required. |
| ext4 / XFS on Linux | Ordinary logical files; optional bounded POSIX user attributes | Ordinary output roles | Required owned-image driver cells. Extended metadata still requires the actual selected profile and APIs. |
| Btrfs on Linux | Ordinary files and a separate managed snapshot adapter | Ordinary output roles with shared subvolume accounting | Required owned-image cell plus separate native snapshot lifecycle gate. Snapshot support has its own architecture/kernel/permission limits. |
| ext2 / ext3 on Linux | Additional mounted source cells | Additional full output/readback/remount/recovery cells when host tools/drivers exist | The on-disk format is independently recorded. ext3 uses the current ext4 driver; an ext4 driver observation alone does not certify the image as ext3. |
| F2FS on Linux | Additional mounted source cell | Additional full output/readback/remount/recovery cell when available | A loop image tests software behavior; it does not qualify flash translation, endurance or power-loss behavior of an SSD. |
| IBM JFS for Linux | Additional mounted source cell | Additional full output/readback/remount/recovery cell when available | Uses Linux `jfs` with UTF-8 conversion. It is not qualification of AIX JFS/JFS2, OS/2 JFS, or every on-disk implementation sharing the name. |
| ZFS / OpenZFS | Generic mounted logical reads; native mount-source pool accounting when exposed | Generic disk capabilities remain operation-dependent; no complete native ZFS output cell in this release workflow | Optional bounded `zfs`/`zpool` queries enrich capacity facts. Parser tests do not qualify a Solaris or OpenZFS installation. |
| ReFS, IBM JFS2/GPFS/Spectrum Scale, Sun/Oracle UFS, BSD UFS/UFS2, other specialist filesystems | May expose ordinary mounted files on a supported host; no dedicated native qualification | No blanket output support claim; actual primitive checks are necessary and do not substitute for qualification | No native AIX, Solaris, BSD, GPFS cluster or ReFS matrix is established by Linux/macOS/Windows image tests. |
| NFS / SMB / other network or FUSE storage | Readable mounted logical data subject to identity and change checks | Separate locking, reconnect, publication and durability qualification required | A local loop image, filesystem label or successful small probe does not establish a network failure contract. |
| Mounted LTFS | Readable mounted sources and archive sources use ordinary logical access | Explicit experimental LTFS replica adapter; workspace, scratch, ordinary staging and restore-output roles refuse | Real FUSE/file-backend qualification exercises the LTFS stack. It does not qualify a physical cartridge, drive firmware, transport or tape library. |

Apple documents the four APFS variants and shared container space in its
[Disk Utility format guide](https://support.apple.com/guide/disk-utility/file-system-formats-dsku19ed921c/mac).
Microsoft's [filesystem comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison)
describes the different native stream, metadata and file-limit semantics; it
does not replace Archivist's actual mounted observations. Kernel documentation
specifies [ext3 access through ext4](https://docs.kernel.org/filesystems/ext3.html),
[Linux JFS UTF-8 conversion](https://docs.kernel.org/6.5/admin-guide/jfs.html),
[original HFS fork limitations](https://docs.kernel.org/filesystems/hfs.html),
and the special risk of forced writes to
[journaled/locked HFS+](https://www.kernel.org/doc/html/latest/filesystems/hfsplus.html).

## Preserve bytes and selected metadata deliberately

| Profile / policy | What it records or applies | Boundary |
|---|---|---|
| `logical-files-v1` | Ordinary file bytes, directory structure and recorded baseline file metadata | No complete ACL, ownership, ADS, resource-fork, link-topology or physical-allocation preservation. Restore reports observed timestamp/mode degradation. |
| `posix-user-xattrs-v1` | The baseline plus bounded selected `user.*` attributes | Requires working attribute APIs and supporting filesystems; no full security-label or ACL copy. |
| `apple-forks-v1` | Data fork, streamed resource fork, FinderInfo, selected Apple metadata and `user.*` attributes | Native macOS capture; declared omissions remain explicit. No full filesystem image, ACL/ownership, creation-time, hard-link or allocation fidelity. |
| `windows-ads-v1` | Ordinary unnamed data plus enumerated named `$DATA` streams on selected files/directories | Native Windows APIs and a supporting source filesystem; EFS objects refuse. No security-descriptor, principal, key-custody or sparse/compression-layout preservation. |
| Recovery `native` | Apply the recorded native representation and independently read it back | Requires matching host APIs, target capabilities and successful owned write probes. It never silently changes to portable export. |
| Recovery `portable` | Export selected native metadata and stream bytes with deterministic sidecar names and JSON mappings | Preserves a portable representation; does not claim the target filesystem has native resource forks or ADS. |
| Recovery `discard` | Restore ordinary data after checking archive stream integrity | Must be explicit and reports native metadata loss. |

See the [native metadata contract](../specs/18-native-metadata-streams.md) for
precise selected names, limits, stream closure, omission reporting and recovery
negotiation. An archive captured without a native profile cannot later recreate
metadata it never recorded. Case sensitivity, Unicode normalization, reserved
names and component limits can make a source tree unrepresentable on a target;
target review must resolve those differences before publication.

## Shared capacity and bulk archive movement

Two APFS volumes in one container or two ZFS datasets in one pool share capacity.
They must not become separate free-space budgets or independent retention copies
merely because their directory/volume identifiers differ. Archivist keeps the
authorization identity of each selected root separate from its accounting
domain. Native quotas constrain available space; reserves are not added as free
bytes. Apple documents its
[reserve/quota distinction](https://support.apple.com/guide/disk-utility/add-delete-or-erase-apfs-volumes-dskua9e6a110/mac);
Oracle documents [ZFS pooled space accounting](https://docs.oracle.com/cd/E26505_01/pdf/E37384.pdf).

If an APFS/ZFS pool cannot be identified, aggregate staging, replication-batch
capacity and independent-replica retirement decisions refuse with
`STORAGE_POOL_UNKNOWN`. Restore native inspection and review again. Ordinary
single-path builds and copies remain available with their current capacity and
identity checks. A known pool or volume ID still does not prove independence of
physical drives, enclosures, controllers or power supplies.

Batch replication and archive migration copy verified selected package objects,
catalogues, receipts, optional parity and the original sealed helper. Each
target has its own review, progress, journal and final result. A partial batch
retains completed copies and exact retry evidence; retry reads completed copies
again before reuse. Copying an archive to a different filesystem does not change
its preservation profile. Restoring native metadata onto an incompatible target
requires an explicitly compatible policy, such as portable export.

LTFS retirement has additional conditions: index finalization, an observed
detach, remount identity and a new complete post-remount readback. An immediate
copy verification is not interchangeable with that evidence. See
[LTFS qualification](ltfs-qualification.md),
[staging retirement](staging-retirement.md) and
[sequential transport](sequential-transport.md) for the separate tape workflows.

## Reproduce the additional native cells

On a disposable ordinary-user Linux runner with the declared system packages
and bounded passwordless sudo available:

```sh
python scripts/qualify_filesystems.py --parent /path/to/existing-scratch --output evidence/filesystems.json
python scripts/qualify_additional_filesystems.py --parent /path/to/existing-scratch --output evidence/additional-filesystems.json
```

The first command retains the required six-format gate. The second separately
probes ext2, ext3, F2FS, Linux JFS and original HFS, then exercises available cells
using new owned 512 MiB regular-file images. Neither command accepts a format
target device path. Tools, package versions, image formats, actual drivers,
operation results and cleanup state are recorded. A functional or cleanup
failure fails the run; an absent driver is an explicit coverage gap.

The original-HFS formatter is the upstream
[hfsutils `hformat`](https://www.mars.org/home/rob/proj/hfs/) tool. It requires a
temporary `.hcwd` state entry at its normal location. The harness refuses an
existing entry, creates the new entry exclusively and removes only the same
owned inode; it does not change HOME or reuse unrelated state. Its image is
seeded and remounted read-only before any Archivist source operation. No forced
HFS+ write mode is used.

The reports explicitly state that physical media and native AIX/Solaris
qualification were not performed. Broader hardware, filesystem-version,
power-loss, network-disconnection and application-level fidelity claims require
their own representative qualification evidence.
