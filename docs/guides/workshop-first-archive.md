# Workshop first archive: FAT32, exFAT and NTFS → ext4/Btrfs → tape

This is the compatible Archivist 2.x Linux-first route for a technician's removable-disk collection. For preparation on Windows with execution on Linux see [portable handoff](portable-handoff.md).
Use disposable originals and a designated expendable cartridge for the first
rehearsal. Never use the only existing copy for a first experiment. The software
release and the physical media pilot have separate acceptance decisions.

**Suspect originals and offline transfers** · Read the [USB, SAS and LTFS workshop plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.5/rc2-workshop.md) before connecting a deteriorating disk. A designated protected source may need to remain online for later write approvals. Rehearse that boundary with disposable data first.

## Minimal release-candidate workshop acceptance

Do this **once on the actual intended host**, after the candidate's exact-source
automated release receipt is available. The matrix already exercises algorithms,
native filesystems, browser workflows, adapters and independent recovery on
owned software fixtures; do not repeat those permutations manually.

| Record | One selected pilot and retained evidence |
|---|---|
| Exact release | Tag/version, portable asset SHA-256 or installed wheel, release receipt, OS/Python/SQLite/browser and tools. |
| Original media | Use disposable or independently backed-up representative files. Verify actual mount/driver identity and separate backing storage; designate each protected source *before* opening control storage. Do not weaken the protection if any required separation is unknown. |
| Source and plan | Scan and hash representative roots, review exclusions/selected package count and retained staging fit. If used, transfer the full portable file and review actual receiving roots; reject changed logical scope. |
| Stage and copy | Build, verify, register the chosen separate destination, approve copy and readback. Keep staging and originals. Store the selected revision, durable job IDs, result/receipt and complete checksum inventory for an ordinary disk set. |
| Physical tape (only if intended) | On a known expendable cartridge, record HBA/driver, drive/firmware/cartridge, chosen adapter, observed identity, write, explicit finalization/detach/remount or supported native readback. Do not perform erase/format or replay an uncertain operation. If unavailable record NOT_PERFORMED. |
| Independent recovery | Use the original sealed helper with explicit separate scratch/new restore output; compare restored paths and bytes and required empty directories against the selected original fixture. Retain originals and staging regardless of outcome. |
| Usability and unexpected behavior | Note any actual blocked, ambiguous, unreadable or sluggish step and its exact job/operation evidence. Export a redacted diagnostics report if useful, keeping path disclosure off by default. |

Only the actual field observations should decide whether the next candidate
needs changes. A complete software pass is not evidence of a physical tape
stack or human comprehension. A candidate can publish without these physical
claims, but stable promotion requires an explicit review of the operator
results and the appropriate remaining limitations. Never replace published
candidate assets.

## Roles and limits

| Medium | Role | What to keep in mind |
|---|---|---|
| FAT32, exFAT | Read-only source | Logical files are the intended scope; timestamps and mode fidelity are limited. FAT32's per-file ceiling is not a limit on a set built on ext4/Btrfs. |
| NTFS (Linux mounted driver) | Read-only source | Record the driver. Logical files are not a full NTFS image; Windows ADS, EFS, ACLs and reparse semantics are not guaranteed by Linux scans. Examine exclusions. |
| ext4 | Retained staging | Use observed free space and explicit allocation. Leave space for work files, optional parity, and later transport images. |
| Btrfs | Retained staging | Observe shared capacity domains and actual mounts. Two subvolumes on one filesystem are not two independent capacity or failure domains. Snapshots are optional, not an independent replica. |
| Local separate filesystem | Control workspace and scratch | Keep it outside protected original media, staged sets and tapes. Require actual identity/separation checks. |
| Mounted LTFS | Experimental replica destination | Use a compatible already-mounted writable filesystem and actual free space; explicitly finalize, detach, reload/remount and verify again. |
| Raw sequential tape | Experimental Linux transport | A verified transport image and compatible device, drive mode and known blank cartridge are required. No append, erase, format or automatic uncertain-write retry. |

The [filesystem matrix](filesystem-support.md) explains preservation and native
test scope. The [sequential transport guide](sequential-transport.md) defines the
raw adapter's exact prerequisites. Neither LTO nor DLT as a family is an
unconditional compatibility claim. A legacy DLT cartridge is not automatically
an LTFS target, and a readable drive is not necessarily a supported raw writer.
If inspection shows unknown or unsupported capabilities, stop at verified staging.
Do not change device settings to force a result.

## 1. Establish identities before allowing any writes

Read the host's mounted paths and identity reports; substitute your actual paths.
These examples assume separate source mounts and a new local control path. They
do not mount, format or repair anything. In particular do not mount a dirty or
hibernated NTFS original writable merely to obtain access.

```sh
python3 archivist.py doctor
python3 archivist.py inspect-storage /media/source-fat32 --role source
python3 archivist.py inspect-storage /media/source-exfat --role source
python3 archivist.py inspect-storage /media/source-ntfs --role source
python3 archivist.py inspect-storage /media/stage-ext4 --role staging
python3 archivist.py inspect-storage /media/stage-btrfs --role staging
```

Confirm that each mount exists (not merely a nearest ancestor), labels and
identities match the physical inventory, originals are mounted read-only where
possible, and all writable roles have separate backing storage. Start the
application with explicit source protection **before** approving a new workspace:

```sh
python3 archivist.py --workspace /local/archivist-control \
  --protect-source /media/source-fat32 \
  --protect-source /media/source-exfat \
  --protect-source /media/source-ntfs gui
```

Review and approve the control location in the GUI. Whole-media protection is
an application guard, not an OS-wide or hardware write blocker. Unknown separation
must refuse; do not clear designations to make a failing operation succeed.

## 2. Observe, choose membership and build retained staging

With the same reviewed workspace, scan each attached source via Filesystem and
hash files where practical. For CLI use a terminal and keep current approvals:

```sh
python3 archivist.py --workspace /local/archivist-control scan /media/source-fat32 --label FAT32 --backend filesystem --hash-files
python3 archivist.py --workspace /local/archivist-control scan /media/source-exfat --label exFAT --backend filesystem --hash-files
python3 archivist.py --workspace /local/archivist-control scan /media/source-ntfs --label NTFS --backend filesystem --hash-files
python3 archivist.py --workspace /local/archivist-control plan FAT_SCAN EXFAT_SCAN NTFS_SCAN --codec gzip
```

Replace the IDs with the returned scan IDs. If starting with CLI rather than
GUI, give the same repeated `--protect-source` flags at first workspace
approval. Review exclusions, changes, metadata profiles, package groups and
estimates. For noncompressible data consider `--codec none` (uncompressed PAX TAR,
not a loose-file tree). Do not decide capacity from advertised compression ratios.

In Archive, register the existing ext4 and Btrfs roots as ordinary disk
destinations, set a reserve for each and create a retained staging pool using the
[staging pool guide](multiple-staging-disks.md). Review allocation before build.
Use the entire reviewed plan or a frozen selection; never manually copy a visible
page of package IDs as if it represented the entire selection. Unreadable or
excluded observations require explicit review; do not silently accept them.

Build the selected scope, then verify each resulting set:

```sh
python3 archivist.py --workspace /local/archivist-control staging allocate POOL_ID PLAN_ID
python3 archivist.py --workspace /local/archivist-control staging build POOL_ID PLAN_ID
python3 archivist.py --workspace /local/archivist-control verify /media/stage-ext4/ACTUAL_SET
python3 archivist.py --workspace /local/archivist-control verify /media/stage-btrfs/ACTUAL_SET
```

Use actual returned paths (a pool may allocate one or both roots). For a selected
build, pass the same explicit package scope or frozen selection to allocation
and build. A verified set is not a separate verified replica. Retain both origins
and staging; if storage fills, add reviewed capacity rather than deleting work.
If a removable disk reconnects with a different identity, pause and review its
current binding rather than guessing or changing a journal.

## 3. Prove recovery on a disk copy before using tape

Register an independent expendable disk target and copy one verified set to it.
Repeat for every selected set using its actual path and returned destination ID.

```sh
python3 archivist.py --workspace /local/archivist-control dest /media/test-replica --label rehearsal-disk --kind disk
python3 archivist.py --workspace /local/archivist-control copy /media/stage-ext4/ACTUAL_SET --destination DEST_ID
```

Review measured bytes, expected medium identity and output path before approval.
The copied set must have fresh readback. In a fresh scratch directory, recover
from the copy without depending on the old workspace or source media. The
reader bundled with that exact set is authoritative:

```sh
cd /media/test-replica/ACTUAL_COPY
python3 RESTORE.py . --scratch /local/existing-recovery-scratch
python3 RESTORE.py . --scratch /local/existing-recovery-scratch --to /restore/new-output
```

Review the reader's prompts. The scratch directory must exist and the restore
output must be new. Verify all expected relative paths, sizes and independently
computed checksums, including empty files/directories; record deliberate
metadata limitations. Multiple sets are individually recoverable; for a
joint restore with exact collection membership see [collection recovery](collection-recovery.md).

## 4. Choose one tape path, never mix them

- **LTFS:** follow the [mounted LTFS pilot](ltfs-qualification.md) and
  [copy/finalization guide](multi-disk-to-tape.md#copy-from-staging-to-a-disk-or-mounted-tape).
  Use the actual vendor mount stack and named test cartridge. Review registration,
  exact copy, independent index finalization, unmount, reload/remount and fresh
  readback as distinct steps. Do not treat an immediate filesystem readback as a
  physical reload test.
- **Raw:** follow [sequential transport](sequential-transport.md). Build and
  verify the complete-group transport image on random-access staging first;
  budget its space separately. Inspect the explicitly selected non-rewinding
  device, exact drive/medium identities and capability blockers. Only proceed
  with a newly designated blank expendable cartridge after actual preflight
  accepts it. Preserve the image and journal on any uncertainty. A captured
  image is decoded and checked back onto random-access storage before recovery.

No device is operated by this guide. Drive/media/firmware/HBA combinations are
qualified one at a time, with exact identities and actual observations. A failed
or unavailable driver or mode is a stop, not a reason to force a write.

## 5. Retain a pilot receipt

Record application version and release receipt hash; host OS/kernel/Python/SQLite,
actual drivers and mount options; source/target roles, selection IDs and
checksums; planned/actual bytes, build/copy/verification timings, failures and
metadata losses. For tape, record drive/HBA/firmware, cartridge/format, transport,
finalization, reload/readback and restored file comparison separately. Record
`NOT_PERFORMED` for every unavailable physical observation.

Keep sources, verified retained staging and independent verified copies until
the selected recovery policy is demonstrated. Do not run retention reclaim
merely to make space. Preserve the original sealed helper and trusted hashes.

## Not part of 2.4.3

The current review export is a bounded report; copied intents are version-,
platform-, workspace- and protection-bound. Preparing an unbuilt plan on Windows
and automatically executing it on Linux from a file is a [2.5.0 feature](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.4/2.5.0-execution-handoff.md),
not an existing universal workflow. Until it qualifies, produce a fresh reviewed
Linux plan or transfer already sealed verified sets using the existing contract.
