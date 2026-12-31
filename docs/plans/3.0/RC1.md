# From Beta 1 to a real backup with RC 1

1 January 2027 · Planned acceptance sequence · No release or device qualified by this plan

[Roadmap](../../../ROADMAP.md) · [Current queue](../../../TODO.md) · [Software gates](Delivery.md) · [Foundation tests](Foundation.md) · [Format limits](ScaleQualification.md)

**Decision rule.** A release is eligible only when its exact source, distributed
files and recovery kit pass the applicable checks. Record any skipped capability
and its consequence for real recovery. A changed writer, dependency, migration,
reader or package restarts affected checks. Preserve prior artifacts and findings.

## What moved into Beta 1

The [two-copy route](../../guides/replicas-and-health.md) covers a single
drive bay when an intermediate can hold the selected set. Each transfer
has an independent review, receipt and readback. Preserve these checks in
Beta 2. For smaller scratch space in [Beta 3](Beta3.md), resume by verified package identity,
account for the reader and dependencies at each turn, and record which
parts still need a medium. Stop cleanly if even one required unit cannot fit.
Do not discard an original to make room.

Recovery now carries the selected catalogue SHA-256 through a path change.
Keep this identity check when resuming a shorter transfer in Beta 3. Exercise
two different sets at the same mount, the original set at a new mount, and
a second good copy of that set. Keep physical device evidence separate.

Large lengths and multi-destination placement also arrive early. They
address different limits. A file representable by the reader can still
exceed the chosen filesystem or cartridge. Until segmented recovery has
independent missing-part tests, show that conflict during planning and
offer another placement. Keep hash, catalogue and logical coverage checks
independent of media size, compression estimates and historical readback.

## Work in dependency order

| Milestone | Work to finish | Evidence needed before moving on |
| --- | --- | --- |
| Beta 1 | Preserve the published baseline. Test automatic resources and cancellation under changing RAM and disk pressure. Cover offline edits, mixed staging, conversion, preservation, tape simulation, UI accessibility and identical CLI actions. | G1–G7 software evidence on the actual candidate. Include the million-file and large catalogue controls, native file and metadata cases, clean install, interruption, rollback and recovery from distributed artifacts. Every ordinary and mixed producer/consumer pair must recover full and selected trees. Record any loss or refusal. |
| [Beta 2](Beta2.md) | Reproduce Beta 1 failures, simplify the existing workflow and test upgrade and recovery. | Verify reconnects, stale selections, plan edits, resource pressure and interrupted publication. Keep the old and new reader results separate. |
| [Beta 3](Beta3.md) | Keep unchecked writes visible until later readback. Implement one-drive migration, legacy readers, broader sequential media, codecs and BagIt. | Detach between turns. Stop during spooling, change volume, run out of scratch, omit a decoder and retry. Verify independent recovery at each completed turn. An unchecked copy cannot justify removing the last verified copy. |
| Beta 4 | Add incremental scans, snapshots, richer native preservation, parallel devices, rolling staging, LTFS staging, optical and image paths and repository interchange. | Compare with a fresh enumeration after journal loss. Rotate snapshots during work. Test one capacity pool behind multiple paths, device loss, bounded queues and confirmed retirement. Match content and required metadata across each enabled route. |
| Beta 5 | Complete protection, key recovery, oversized objects, segmentation and multi-volume recovery. | On a clean machine verify recovery with the documented external prerequisites. Withhold one part or key, swap order and damage a part. Report exactly which output is recoverable. No downgrade or complete status for incomplete coverage. |
| Further betas as needed | Resolve findings that change contracts or introduce a new failure mode. | Replay the accumulated corpus. Record a decision and regression for each change. Repeat the affected native and software gates. |
| After the last beta | Exercise the declared real devices and filesystems with disposable data and identified media. | Compare matched enumeration and Everything runs. Include representative 1 TB and dense 10 TB sources, real free-space pressure, long paths, attach/detach, tape unload/reload and independent reads. Repeat on the intended controller and media combinations. |
| RC 1 | Freeze scope, formats and compatibility expectations. Produce the signed-off candidate manifest, recovery kit, migration notes, rollback instructions and immutable downloads. | Repeat software gates on candidate bytes. Compare downloaded digests to the publication receipt. Recover the disposable rehearsal from those downloads and the kit with the project and staging unavailable. List unsupported routes before the real pilot. |

Start development of each next beta while the previous published beta is in use.
Keep the previous controls runnable. Tests on generated metadata, sparse extents,
mounted images and physical writes answer different questions. Record all four
separately. Capacity and RAM extremes remain targets until an identified stack
has demonstrated them.

## Rehearsal before using the source disks

1. Record candidate commit, asset digests, runtime and codec versions. Inventory
   each source, stage and destination by stable device and filesystem identity,
   usable bytes, file-size limit and role. Identify paths sharing a capacity pool.
   Resolve identity conflicts before writing. Treat a changed attachment as a new review.
2. Write down the required preservation policy, exclusions, acceptable metadata
   differences and independent copy requirements. Include the scratch, reader,
   keys and codec tools needed on a replacement machine. Keep a separate copy
   of the recovery instructions and volume map.
3. Use a small disposable collection representative of the real disks. Include
   an empty file and folder, similar names, long and Unicode names, compressed
   and ordinary content, a file near the chosen medium limit and required
   metadata. Keep a separate truth list of paths, types, sizes, content digests
   and required attributes. Record every gap and expected refusal.
4. Plan with defaults, amend one subtree offline and check exact membership.
   Interrupt a staged build and a destination transfer. Resume with a detached
   volume, an incorrect volume and then the correct one. Check retained bytes,
   progress and free space before continuing. Preserve any ambiguous objects.
5. Reattach each finished medium afresh. Verify from the stored media. Remove
   the original source, project, stage and prior caches from the recovery
   machine's view. Recover one file, one multi-package tree and then everything
   into separate new destinations. Use the shipped standalone reader for each
   independent kit and the collection session where multiple sets are required.
6. Compare with the independent list. Require zero unexpected omissions, additions,
   duplicates, changed file bytes or unaccepted metadata differences. Keep the
   report for each volume, including refusals and the exact tools used. Verify
   that a withheld volume leaves the collection incomplete and unpublished.

## RC 1 pilot and stable decision

Begin the real pilot only after the disposable rehearsal passes on the intended
route and the operator chooses the sources and destinations. Keep originals
and the existing independent backup intact. Start with a representative subset.
Read back the stored copy, recover onto a separate destination and reconcile the
result before expanding to the next disk. Stop on an unexpected read error,
changed identity, uncertain coverage, unexplained space use or any mismatch.
Keep the source and prior known-good recovery path available. A successful
software run alone never authorizes source deletion.

For each attempt retain the following information with the evidence.

| Record | Required detail |
| --- | --- |
| Identity | Source and volume identifiers, plan revision and fingerprint, build and reader digests, operating system, filesystem, drive and controller |
| Scope | Included and excluded names, unreadable subtrees, expected and observed file and directory counts, logical bytes and physical allocation |
| Execution | Time, peak memory, scratch and stage peaks, source access end, interruptions, retry, media order, cleanup and remaining dependencies |
| Recovery | Selected and full results, comparison basis, missing or extra paths, digest differences, metadata losses and independent copy status |
| Decision | Findings and fixes, rerun evidence, remaining limitations and operator acceptance or refusal |

If the pilot exposes a release-blocking issue, retain the failing evidence,
restore from the last verified path if needed and issue another candidate after
the fix. Publish stable only after the required real recoveries, compatibility
replay, final qualification and an explicit release decision. Preserve RC 1
and the tested kit so the original backups remain readable.
