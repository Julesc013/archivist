# Several source disks → one staging disk → LTO

This guide describes logical-file archives with a recoverable copy workflow.
It does not reformat disks, initialize tapes or make a filesystem image. Start
with a small representative set and complete a restore before the large run.

## Choose the storage roles

| Role | Purpose | Requirement |
|---|---|---|
| Source disks | Read original file trees | Mounted and readable by the host; explicit exclusions reviewed |
| Evidence workspace | SQLite inventory, plans, history and preferences | Reliable local disk, separate from source roots; keep an exported copy |
| Staging disk | Retain all completed encoded packages and recovery kit | Enough total space and individual-file capacity; verified write primitives |
| Replica destination | Independently verified copy of selected packages | Registered root and medium marker; fresh capacity and identity checks |
| Restore destination | Demonstrate that the archive is usable | New directory under an existing parent, compatible names and expanded space |

Separate directories can share a disk, but that is not an independent second
copy. Staging is retained storage, not a rolling buffer: plan for all packages,
manifests, receipts, recovery files and optional parity remaining together.
Never erase original data simply because a build finished.

## Inspect the real mounted paths

On Windows use `py -3` in place of `python3`. Substitute your actual paths:

```sh
python3 archivist.py doctor
python3 archivist.py inspect-storage /media/source-A --role source
python3 archivist.py inspect-storage /media/staging --role staging
python3 archivist.py --workspace /local/evidence gui
```

`inspect-storage` is read-only. It identifies the containing volume/mount and
its driver where the OS exposes them, reports free/total bytes and known file
limits, and says when a path is absent. An observation of the nearest existing
ancestor is not proof that a disconnected disk is attached. It does not identify
an HDD, SSD or tape merely from a folder name, nor inspect all attached devices.

| Filesystem | Ordinary source files | Staging/replica considerations | Metadata boundary |
|---|---|---|---|
| FAT/FAT32 | Supported through a readable host mount | FAT-family ceiling of at most 4,294,967,295 bytes per file; usual 100 GB packages do not fit | Limited timestamp/mode semantics; no baseline ACL/link/xattr preservation |
| exFAT | Supported through a readable host mount | Large files can be stored; actual driver write/rename/flush behavior is exercised | No metadata journal or NTFS/POSIX metadata fidelity is assumed |
| NTFS | Ordinary readable files; EFS/offline/recall/reparse exclusions remain explicit | Appropriate large-file host filesystem subject to actual checks; Linux drivers are separately identified | Baseline does not preserve ADS, ACLs, EFS or reparse/link relationships |
| ext4 / XFS | Ordinary readable files | Large-file candidates; actual mount options, space and write capabilities govern | Baseline modes/times are limited; optional profile only preserves bounded `user.*` xattrs |
| Btrfs | Ordinary readable files; optional owned snapshot adapter | Large-file candidate; free-space availability is not an unconditional future allocation promise | One-subvolume snapshot semantics; nested subvolumes and cross-root atomicity are not implied |
| Other, network or FUSE drivers | May expose ordinary readable files | Unknown capabilities stay unknown; early write exercise can fail; network locks/reconnect/durability need separate qualification | No automatic full-metadata claim |

These are role contracts, not a claim to have qualified every OS/driver/version.
The [release evidence](../validation/README.md) identifies actual native tests.
Microsoft documents [FAT32/exFAT/NTFS differences](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison).
The application uses the conservative FAT-family ceiling without assuming a
particular FAT variant solely from Linux's `vfat` or macOS's `msdos` driver name.

## Scan and plan without losing disk identity

Add each source root with a meaningful label, such as a physical disk label and
project family. In the GUI the source root stays visible. Choose **Filesystem**
for ordinary mounted directories; it is the default on every OS. Everything
remains an explicit opt-in alternative with reported index-coverage limitations.

```sh
python3 archivist.py --workspace /local/evidence scan /media/source-A --label Disk-A --backend filesystem --hash-files
python3 archivist.py --workspace /local/evidence scan /media/source-B --label Disk-B --backend filesystem --hash-files
python3 archivist.py --workspace /local/evidence plan SCAN_A SCAN_B --codec gzip
```

Replace `SCAN_A` and `SCAN_B` with returned observation IDs. Scans can be made
with disks attached one at a time; planning uses recorded observations. Included
files, exclusions and errors are separate evidence. Review them before accepting
exclusions. Hashing reads the complete source once and strengthens later source
change checks; every build independently hashes the bytes actually archived.

Ordinary live reads are checked per file, not frozen across all disks. Stop
applications that modify the chosen data, or use an explicitly supported snapshot
when consistency requires it. Reconnecting a source at a different path or with
changed identity needs explicit binding/rescanning, not automatic adoption.

Automatic codec selection is a name-based heuristic. **Sample** reads bounded
start/middle/end windows, reports known header hints and measures actual gzip/zstd
round trips. Its result is advisory; a matching header does not fully validate
that format. Already-compressed media often offers little further compression,
but only measured output determines the final allocation. No codec is silently
substituted when a required decoder/encoder is missing.

## Build the staging set in explicit batches

In **Archive → Build**, choose the output on the large staging disk. Use **Build
scope** to choose all plan sources, explicitly checked source disks, or package
IDs. The application includes the chosen payloads' required directory metadata.
An unavailable, unselected disk does not prevent a selected-source build, but
its recorded path remains protected against accidental output reuse.

The review shows retained staging requirements, mount facts and file limits.
After approval, Archivist performs a small owned write exercise before encoding.
It checks actual no-replace behavior rather than trusting a filesystem name.
Passing does not prove power-loss durability. The staging identity is checked
again at execution and publication; losing a disk does not authorize another
directory at the same pathname.

After attaching the next disk, choose **Continue build**. Its plan, path,
preservation profile and parity percentage come from checked recorded build
metadata. Select the next source and review again. Reused packages undergo full
readback; completed packages are not recompressed. A set stays explicitly partial
until the plan is complete. Restarting the browser service does not automatically
resume work. CLI `build-resume BUILD_ID` shows the recorded options; the normal
`build` command with those options performs the reviewed continuation.

If the staging disk is moved or reconnects with a different OS identity, ordinary
continuation refuses the old binding. In the build list choose **Reconnect
staging**, enter the archive-set directory on the actual disk, and review the
old/new paths and verification size. The equivalent CLI operation is:

```sh
python3 archivist.py --workspace /local/evidence build-rebind BUILD_ID --path /media/reconnected-staging/archive-set
```

After confirmation it verifies the existing sealed packages and parity without
needing the original source disks, then records the new location through a
recoverable transaction. It preserves the catalogue, payloads and sealed
standalone helper. Reconnect does not start a build: choose Continue afterward
and obtain a fresh build approval. A pending reconnect can be retried with the
same operation after resolving its reported failure. Do not edit `BUILD.json`
or a transaction journal manually. Unknown/unsealed contents or an obsolete
partial copy cannot be accepted as the current build. Already completed sets
can be verified, copied and independently restored at another path without
rebinding them for further building.

The review exposes a missing workspace generation digest when an interrupted
build did not retain one. Full readback proves the selected set's recorded bytes;
it cannot establish that this is the newest historical partial copy without
that anchor. Its partial/interrupted state stays visible. A pending reconnect
also binds its observed storage identity: process/flush failures can be retried,
but another changed-identity remount during that transaction is refused and its
evidence retained. This is not automatic reconciliation across arbitrary disk
replacement. The sealed files remain independently verifiable and recoverable.

For a recognized owned transaction interrupted before completion and followed
by another attachment change, open **Reconnect staging → An earlier reconnect
was interrupted → Recover pending reconnection**. The same option is offered
after a changed-attachment or journal refusal; opening it never retries the
write automatically. **Review reconnect recovery** checks the current sealed
archive and the original journal. Confirmation reads every committed package,
retains the previous journal and owned marker candidate in the workspace, then
completes the newly reviewed reconnect. Unknown or conflicting evidence still
refuses. The CLI uses `build-rebind-recover BUILD_ID --path CURRENT_ARCHIVE_SET`.

An individual file is never silently divided. A file or package larger than the
chosen hard maximum needs a deliberate plan change. A package too large for a
cartridge remains unallocated; splitting one encoded artifact across cartridges
is not implemented. The separate sequential transport workflow places complete
groups on explicitly selected volumes.

## Copy from staging to a disk or mounted tape

First verify the staged set and inspect its offline `ARCHIVE.html`. Use measured
allocation for tape selection. The **Copy this allocation** handoff carries the
complete chosen package IDs, directory metadata and expected plan into the copy
review; it does not paste a partial display page as if it were a complete list.

LTO-7's native capacity is **6 TB decimal**. Its advertised **15 TB** assumes
2.5:1 compression and must not be budgeted for already-compressed archives.
LTFS metadata, allocation, existing data and an operator reserve reduce useful
capacity. The nominal preset is not a measured mount free-space report.
See [Dell's drive specifications](https://www.delltechnologies.com/asset/en-us/products/storage/technical-support/powervault-tape-compare-sheet.pdf)
and [media capacities](https://www.dell.com/en-us/shop/ipovw/dell-ultrium-lto-media).
LTO-7 Type M/M8 media is not a 9 TB upgrade usable in an LTO-7 drive.

This guide's tape path is **Linux with an already mounted LTFS filesystem** and
explicit experimental opt-in. The separate [sequential transport guide](sequential-transport.md)
describes reviewed raw-tape operations and their experimental qualification boundary.
An external Dell SAS drive needs a supported host
bus adapter, cable, driver and vendor-supported LTFS stack. A Windows build can
be staged and verified before transferring the staged set to a Linux tape host;
do not choose ordinary `disk` to bypass an unsupported tape adapter.

Record the exact drive/enclosure model, firmware, HBA, OS, LTFS version and media
identifier. Then follow the [physical qualification worksheet](ltfs-qualification.md)
with expendable test data and your actual setup. Archivist never automatically
formats, erases, partitions, loads or unloads a cartridge. Those are separate
operator actions with hardware-specific instructions.

Immediate copy readback confirms the bytes returned by the current filesystem.
Finalize and cleanly unmount using the installed LTFS tool, reload/remount, and
perform a new readback. Independent-drive readback is a stronger separate check.
Keep staging and source data until your chosen independent copies and recovery
test have succeeded. A note saying “remounted” is operator context, not proof
that physical reloading occurred.

For a registered LTFS replica, **Archive → LTFS lifecycle** exposes each step:
review and confirm index finalization while mounted writable, unmount through
the supported vendor procedure, select **Record detached mount** while the old
filesystem is absent, remount, then select **Verify after remount**. Finalization
reads the archive and parity before the LTFS index-sync request. Recording
detachment observes the host; it does not unmount or eject anything. Verification
reaches post-remount evidence only when the native volume, index and mount
transition agree with complete readback. An unchanged attachment stays at mounted
readback. The history records these operations separately, including failures.

## Recover and keep the evidence

### Allocate copies from several staged sets

In **Plan → Check fit on media**, enable **Use all staged sets for this plan**
after building across several staging roots. This uses the shared `freeze_allocation` operation with `collection: true`,
also available through CLI `allocate-collection --freeze-selections`. It records
exact immutable group membership in the workspace; ordinary CLI allocation
remains read-only. It uses available recorded artifacts
and their actual preservation profiles. The optional single-set directory and
report preservation selector do not override those profiles.

Each medium lists separate staged groups. **Copy this staged group…** carries
that group's exact source directory, complete frozen selection (including
required directory metadata) and expected plan into ordinary copy preflight.
The displayed IDs are bounded previews. The full checked membership crosses the
copy boundary through a compact receipt, so large groups do not need a client
package-ID limit or a download of every package page. Run each group separately on
the intended mounted destination. Every group includes its own recovery kit;
capacity accounting charges those kits and publication allowance individually.
The displayed medium number is a plan label, not a detected cartridge identity.

An unavailable staged root is reported. Historical measurements on offline
disks do not count as copyable data. Packages that have not been built or cannot
currently be found are listed separately from available packages that exceed
the chosen capacity. Reconnect or build what is missing and calculate again.
Changing the plan, workspace or media controls invalidates old copy handoffs.
Copy preflight always checks current identities, capacity and artifacts again.

### Verify an independent recovery

From a copied archive-set directory, with source disks and the evidence database
unavailable:

```sh
python3 RESTORE.py .
python3 RESTORE.py . --to /path/to/new-restored-directory
```

Compare restored file bytes and needed metadata with the originals for the pilot
set. Check `metadata_application`: timestamp precision and ordinary permission
support differ by filesystem. A successful byte restore can report actual
timestamp/mode differences with `metadata_loss: true`; that is distinct from
explicitly accepting xattr loss. Preserve the copy/verification receipts, media labels and an exported
workspace on another device. The archive itself contains the standalone reader,
catalogue, manifests and checksums; it does not depend on the original workspace.
Existing archives retain their original sealed reader when the application is
upgraded. PAR2 aids explicit repair of some damage; it is not another independent
copy or a guarantee of cartridge lifespan.
