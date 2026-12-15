# RC2 workshop plan for a USB original, SAS stage and LTO-7 replica

**15 December update** · Follow the [RC2 reset](rc2-reset.md) before this hardware pilot. The [field replay](../../validation/rc1-field-replay.md) supersedes the earlier assumption that the first task is gallery review. This plan retains the route, fault and evidence requirements.

**Baseline** · Published [2.5.0 RC1](https://github.com/Julesc013/archivist/releases/tag/v2.5.0-rc.1) at `7a26163d50967ac00067fdb54a3f9df130be522d`. Prepared 14 December 2026 for the 15 December Linux rehearsal. This plan belongs to 2X-18. All physical routes start **NOT_PERFORMED**. RC2 is a decision after review. Retain 2.4.4 as stable.

**Decision for the first session** · Use disposable files and an expendable, already prepared tape. Prove recovery on ordinary disk first. If the only original may be failing, prioritise a recoverable image or professional recovery. Do not use that drive to discover how retries, USB disconnects, controller resets or tape failures behave.

## 1. Decide how to acquire the source

- Record ownership, importance, known faults and whether another verified copy exists. Stop on mechanical distress or repeated resets. For an irreplaceable original, assess professional recovery before powering it again.
- If reads are suspect, keep the source unmounted and arrange a separate recovery acquisition. The [GNU ddrescue manual](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html) describes copying readable ranges first with a persistent mapfile. Use a new image on proven independent healthy storage, keep its mapfile safe, and check device serials, direction, sizes and free space independently. Work on a read-only view of a copy of the image. Never repair the original. Retain unresolved range counts and any uncertainty about which files they affect. Successfully archiving an image with holes cannot prove the missing bytes.
- For a healthy source or a verified clone, use a read-only mount appropriate for that filesystem. Prevent journal replay and automatic repairs on the original. Keep control data, logs, scratch, mapfile, image, stage, replica and restored output off the original. Budget for all simultaneous copies.
- Archivist performs **file-level** work. Scanning, optional hashing and building can each cause reads. Compression cannot recover missing sectors. One job does not guarantee one physical pass. Do not run DiskTest write procedures, format, partition, initialise tape, use raw device destinations or use a blind block copy here.
- An unreadable file is a gap. Keep its identity, offset if known, error, last good checkpoint and outstanding membership. Preserve good evidence. Do not silently skip it, substitute zeros, drop it from the plan or assert that the complete selection is safe. Resume only through documented operations on revalidated media. A partial recovery feature needs its own contract under 2X-20.

## 2. Identify roles before approving writes

| Role | Intended route | Record before and after each attachment |
| --- | --- | --- |
| Original | USB bridge to SATA HDD, read-only | Disk serial and bridge ID separately, capacity, partition, filesystem, UUID, mount ID and access mode |
| Control | Healthy independent local storage | Real workspace, scratch and log paths, filesystem, available bytes and inodes |
| Stage | SAS HDD on SAS HBA | WWN, HBA and port, driver, firmware, filesystem, mount, independent backing and space |
| Replica | Ordinary disk first, then mounted LTFS on LTO-7 | Drive model, serial and interface, HBA, vendor software, barcode, volume/index identity, write protection and usable capacity |
| Restore | New empty directory on independent healthy storage | Canonical path, backing, capacity, metadata support and comparison method |

Use the [operator guide](../../guides/operator.md) to inspect each existing mount and designate protected sources **before opening a new workspace**. Example for verified fixture paths only, after confirming the mounts are present and independent.

```sh
python3 archivist.py doctor
python3 archivist.py inspect-storage /media/fixture-usb --role source
python3 archivist.py --workspace /control/rehearsal --protect-source /media/fixture-usb gui
```

Check the actual mounted filesystem at every boundary. An empty directory underneath a vanished mount, a reused device name or a different disk at the same path is a refusal. Never approve a fallback to the host root filesystem. Keep identifying records private and use aliases in shared reports.

**Two preflight risks in RC1** · The whole-media policy re-observes designated sources when authorising writes. Disconnecting a protected USB disk may therefore prevent later replica operations even when every byte is staged. Linux backing checks can also refuse a virtual LTFS mount that lacks an observable block-device relationship. Test both independently on fixtures. Keep the policy enabled. If either refuses, retain the verified stage and stop that route. Do not clear assignments, accept an unknown target or improvise a raw tape write. See [source policy](../../../source/source_media.py) and [Linux observation](../../../source/source_media_native.py).

## 3. Review the seven views before changing the UI

Capture the real RC1 client using disposable data. Include first use and approval, Sources, Plan, Archive, Restore, Media, Jobs and Settings. Include advanced options, revision review, refusals, keyboard focus, small screens and both themes. Record source SHA, runtime, viewport and fixture limitations. Keep images in a [review directory](https://github.com/Julesc013/archivist/tree/dev/review/rc2-workshop) outside downloadable packages. Review image IDs with the operator before deciding which controls to change.

| Need | RC1 behaviour to exercise | Acceptance check or gap |
| --- | --- | --- |
| Choose source membership | Scan two independent trees, review issues, select immutable scans | Include empty directories, nested names, duplicates, Unicode, incompressible and already compressed data. Reconcile counts and bytes with an independent manifest. |
| Tune package sizes | Enter decimal GB minimum goal, target and maximum | Try equal bounds, just below/at/above a boundary and a single oversize file. Refuse invalid ordering. Explain a blocked package and distinguish estimates from hard capacity. |
| Set packing policy | Vary depth, whole subtrees, merge threshold and automatic text share | Compare package membership and count, small tails and predicted sizes. Avoid promising that filename heuristics predict compression. |
| Choose codec | Compare plain PAX TAR, gzip, zstd and automatic choice, including levels and per-package overrides | Verify actual format and standalone reader dependencies. Test missing codecs. Do not budget advertised compressed tape capacity or assume that LTFS hardware compression will help. |
| Move, split or merge | Move selected file nodes into another eligible package or a new one. Merge compatible packages within a scan. Compare prior revisions. | Exact-once logical membership, retained directory metadata, no cross-scan moves, no accidental duplicates. Recheck dependencies, approval and space after each change. |
| Insert, remove, replace or reorder | Distinguish editing a proposed package from editing originals. Change the source selection through a new observation and plan where needed. | Record absent operations. No arbitrary original mutation or silent exclusion. A proposed visual reorder must state whether it affects build sequence, membership or tape order. |
| Refine quickly | Review numeric controls, units, advanced discoverability, revision differences and undo | Consider bounded sliders alongside exact input, presets and an impact preview only after image review. Never lose precise values on rounding or authorise writes through a preview. |

## 4. Prove one chain end to end

1. Generate a small known corpus and an independent manifest of relative paths, types, lengths, digests and expected metadata. Store the manifest off the source. Include a second source, repeated content, empty files and directories, long names, a large member, and a controlled unreadable case in a separate run.
2. Review a fresh scan and plan. Record immutable revision, dependencies, selected packages and actual command details. Check free space for pessimistic output, parity, metadata, temporary files, recovery kit and margin. Check per-file limits separately. Staging must hold the whole selected set for the offline trial.
3. Approve only the current targets. Build to the SAS fixture. Record package and job IDs, failures, temporary generations and final seals. Check that prior output survived and the input manifest stayed unchanged. Require a full stage readback and a successful independent sample restore before considering disconnect.
4. **USB removal checkpoint** · Reconcile every intended member, all required generations and recovery files. Require no unresolved errors, no active jobs or open handles, and a clean OS unmount. First reproduce offline behaviour on a disposable fixture. If the policy still requires the USB root, keep it connected for that supported rehearsal or stop. A good stage may be the sole surviving copy. Retain it throughout.
5. Copy the complete sealed selection to a separate ordinary disk. Compare digests and restore everything into fresh scratch using the shipped independent recovery kit with the original workspace inaccessible. Verify path coverage, bytes and metadata exceptions. Repeat with a missing member, tampered byte and pre-existing restore path. Require explicit failure and preservation of earlier data.
6. Only after the disk rehearsal, use the [LTFS worksheet](../../guides/ltfs-qualification.md) and [multi-disk procedure](../../guides/multi-disk-to-tape.md). Use a supported, already mounted experimental LTFS destination and explicit cartridge identity. Check separation and capacity again. Copy from stage. Require ownership, exclusive creation, commit record last and **COPY_READBACK**. Never overwrite a foreign or incomplete prefix.
7. Finalise the replica, perform vendor-supported sync and clean unmount, record the detached state while absent, unload/reload and remount the same cartridge read-only where supported. Verify after remount. Require fresh native identity and index evidence plus **POST_REMOUNT_READBACK**. A cached read, elapsed time, file close or an operator note cannot establish this. Follow the installed driver's procedure, for example [IBM sync semantics](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-sync-operation).
8. Independently restore the tape contents to a new location with workspace, source and stage unavailable to the reader. Compare the full manifest, including additions, omissions and byte mismatches. Keep all originals and intermediate evidence. No automatic cleanup or stable promotion.

## 5. Separate transport coverage from software coverage

| Route | Fixture arrangement | Distinct question |
| --- | --- | --- |
| D | USB → SAS stage → separate disk → restore | Can the full ordinary-file chain recover independently? |
| S1 | USB → SAS HDD and SAS LTO-7 sharing a supported HBA | Does either path disappear or stall when both are busy? Record shared controller failure exposure. |
| S2 | USB → SAS HDD and SAS LTO-7 on separate supported HBAs | Can independent controllers isolate a shared-path problem? |
| F | USB → SAS HDD → FC LTO-7 | Confirm actual FC drive variant, initiator and target WWPNs, link, zoning if applicable, driver and path stability. |
| R | Reload each tested medium → independent restore disk | Repeat with the same reader and a second compatible reader where available. Never reverse-write into originals. |

A drive may expose only one transport. Check the exact enclosure and HBA support first. A SAS pass cannot qualify FC. Use a different supported unit for an unavailable interface. Do not recable live equipment or inject real resets. Record unsupported, unavailable and failed cases separately.

Extend by **role**, recording one row per actual combination. For mounted source and stage candidates inventory USB/SATA, direct SATA, SAS, NVMe and FC block storage, then ordinary local replicas and separately mounted SAS/FC LTFS. Include ext4 and Btrfs, read-only FAT32/exFAT/NTFS sources and any other actually supported filesystem from the [support matrix](../../guides/filesystem-support.md). Vary source, stage, replica and restore independently, including mixed sources and split stages. Reject overlap and unknown backing. Rotate only disposable media into different roles. Treat remote filesystems, virtual mounts, adapters and unsupported metadata as separate capability questions. Record the exact tuple, never extrapolate from a directory fixture to a transport.

## 6. Fault campaign on controlled fixtures

Borrow the independent expected outcomes, fault points and replayable observations from DiskTest's [read faults](https://github.com/Julesc013/disktest/blob/b6a924736ab329056ceb248a8c4e7d79423e84a1/tests/support/read_faults.py), [stage faults](https://github.com/Julesc013/disktest/blob/b6a924736ab329056ceb248a8c4e7d79423e84a1/tests/support/stage_faults.py) and [field replay](https://github.com/Julesc013/disktest/blob/b6a924736ab329056ceb248a8c4e7d79423e84a1/tests/support/field_replay.py). Keep all raw and destructive routines out of Archivist. Pair each fault with a successful control. Inject at the application or disposable filesystem boundary. Capture the first failure and cleanup failures separately.

| ID | Inject before, during or after | Required result |
| --- | --- | --- |
| W01 | Missing source, short read, EIO, stale metadata, changed content, vanished USB root | Identify affected member. No false success, incomplete set never declared complete. |
| W02 | Stale approval, changed serial, alias, same disk partition, mountpoint reused, unknown backing | Refuse before any affected write. No fallback to an underlying directory. |
| W03 | Stage ENOSPC, inode exhaustion, read-only transition, codec failure, close or sync error | Preserve original and earlier generation. Expose residue and required retry. |
| W04 | Cancel, process death or lost UI during build, copy, publication and readback | Reopen workspace. Reconcile durable job and commit state. Never infer completion from directory existence. |
| W05 | Simulated shared SAS loss versus isolated FC loss, I/O stall or repeated transport error | Distinguish source, stage and replica failures. Bound application retries. Report an in-kernel wait honestly. |
| W06 | Existing output, conflicting concurrent writer, interrupted LTFS prefix, wrong barcode, full cartridge | No replacement or merge into unowned data. Inspect ownership and committed contents before any recovery. |
| W07 | USB offline after sealing, disconnected stage, wrong remount, missing native index proof | No source reread for a genuinely independent recovery. Fail closed on missing authority or unproven detach. |
| W08 | Truncated, swapped or corrupt archive, missing recovery tool, hostile path, occupied restore path | Independent reader refuses damage or conflicts and cannot escape destination. Retain verified data. |
| W09 | Revision after review, invalid settings, selected dependency missing, double submit | Preserve original snapshot and exact membership. Require current review. One intended operation. |

Record the reproduction command, seed, source SHA, fixture manifest, before/after inventory, expected and actual operation sequence, primary error, residue, retry and independent verification. Use [the blank record](workshop-record.csv) for every route and fault. A simulated failure is evidence only for that injected behaviour.

## 7. Review and release decision

- **P0** · Establish a protected, independent route from a fully sealed stage to a positively identified destination. If RC1 refuses offline or virtual targets, design a separate verifiable transfer authority with retained source exclusions, explicit destination proof and fresh approval. No blanket FUSE exemption. Require negative controls for stale, swapped, overlapping and incomplete sets.
- **P1** · Surface the first actionable refusal before a long build, distinguish staged, copied, reloaded and independently recovered states, show incomplete coverage, and make the next safe action unambiguous. Prefer a small wording or preflight fix when sufficient.
- **P2** · Decide on presets, numeric aids, grouping previews and revision comparisons from annotated captures. Keep later 2X-19 through 2X-22 and 3.0 separate.
- Log results in [validation](../../validation/README.md). Keep AP20, workspace schemas, historical readers, Python 3.8, SQLite 3.31 capability checks and browser floors. Any shipped change requires fresh exact-source gates. Preserve RC1. Require operator acceptance for stable. Leave untested physical routes explicitly unqualified.
