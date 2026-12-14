# Archivist 2.5 RC1 screen review

68 original Chromium PNGs across all seven views. Start with [advanced grouping](a04-grouping.png), [moving files](a09-move.png), [verified staging](c04-stage-verified.png), [mounted LTFS](c01-ltfs-full.png) and [restore](c09-restored.png). Use the W-number when recording feedback for the [workshop plan](../../docs/plans/2.5/rc2-workshop.md).

Captured on 14 December 2026 in Linux from [the documentation commit](https://github.com/Julesc013/archivist/commit/976774c8627d03949844151964189ea25bd72037). Application and browser code are unchanged from [published RC1](https://github.com/Julesc013/archivist/releases/tag/v2.5.0-rc.1). See [dimensions, versions and SHA-256 digests](manifest.json). Images retain the application's own text, scrolling, focus, synthetic names and identifiers. A long task may extend below the visible viewport.

- **Planning rehearsal** used two scanned temporary folders and the real local web application. Draft moves, merges, codec edits and the LTFS form were inspected without applying them.
- **Zstandard rehearsal** built and verified an equivalent two-source fixture, renamed both original directories, copied to an ordinary directory, read it back and restored. A separate run of the replica's RESTORE.py with isolated Python, the workspace, stage and first replica paths renamed, compared all six files and both empty directories. These captures use ordinary recorded-folder protection. They do not demonstrate offline approval under whole-media protection.
- **Tutorial** comes from the repository's [browser workflow](../../scripts/check_gui.py) in Chromium with 5% parity and user xattrs. This includes a simulated LTFS registration that deliberately fails native observation. The other transport images use ordinary fixture files. None of the images establishes physical USB, SAS, FC or tape behaviour.

## Sources

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W01 | [Approve the control workspace before its first write](tutorial-00-workspace-permission.png) | Tutorial | 830 × 860 |
| W02 | [Review protected sources](b02-source-protection.png) | Planning rehearsal | 1440 × 1000 |
| W03 | [Sources · two observations](a01-sources.png) | Planning rehearsal | 1440 × 1000 |
| W04 | [Scan · missing path](a02-scan-error.png) | Planning rehearsal | 1440 × 1000 |
| W05 | [Scan and review each source](tutorial-03-sources.png) | Tutorial | 1440 × 1000 |

## Plan

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W06 | [Create a plan · two sources](a03-create.png) | Planning rehearsal | 1440 × 1000 |
| W07 | [Advanced grouping and compression](a04-grouping.png) | Planning rehearsal | 1440 × 1450 |
| W08 | [Create a plan · small screen](a05-small.png) | Planning rehearsal | 390 × 790 |
| W09 | [Invalid size limits](a06-invalid.png) | Planning rehearsal | 1440 × 1000 |
| W10 | [Plan · package list](a07-plan.png) | Planning rehearsal | 1440 × 1000 |
| W11 | [Change one package encoding](a08-encoding.png) | Planning rehearsal | 1440 × 1000 |
| W12 | [Move selected files](a09-move.png) | Planning rehearsal | 1440 × 1000 |
| W13 | [Merge whole packages](a10-merge.png) | Planning rehearsal | 1440 × 1000 |
| W14 | [Plan · 320 pixels](a11-narrow-plan.png) | Planning rehearsal | 320 × 2513 |
| W15 | [Review the combined plan](tutorial-04-plan.png) | Tutorial | 1440 × 1000 |
| W16 | [Combined plan · light](plan-light.png) | Tutorial | 1440 × 1000 |
| W17 | [Combined plan · dark](plan-dark.png) | Tutorial | 1440 × 1000 |
| W18 | [Plan · 390 pixels](plan-mobile.png) | Tutorial | 390 × 4358 |
| W19 | [Plan different media](tutorial-07-mixed-media.png) | Tutorial | 1440 × 1000 |

## Archive

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W20 | [Archive · before staging](tab-archive.png) | Planning rehearsal | 1440 × 1000 |
| W21 | [Stage · choose a directory](c02-stage-target.png) | Zstandard rehearsal | 1440 × 1150 |
| W22 | [Stage · review before writing](c03-stage-review.png) | Zstandard rehearsal | 1440 × 1150 |
| W23 | [Stage · contents verified](c04-stage-verified.png) | Zstandard rehearsal | 1440 × 1150 |
| W24 | [Register a separate directory](c05-register.png) | Zstandard rehearsal | 1440 × 1150 |
| W25 | [Copy · review the sealed stage](c06-copy.png) | Zstandard rehearsal | 1440 × 1150 |
| W26 | [Copy · readback complete](c07-copy-readback.png) | Zstandard rehearsal | 1440 × 1150 |
| W27 | [Continue one retained staging set](tutorial-05-archive.png) | Tutorial | 1440 × 1000 |
| W28 | [Approve a direct build](tutorial-08-build-review.png) | Tutorial | 1440 × 1000 |
| W29 | [Approve the measured copy selection](tutorial-09-copy-review.png) | Tutorial | 1440 × 1000 |
| W30 | [Inspect a separate readback event](tutorial-10-copy-readback.png) | Tutorial | 1440 × 1000 |
| W31 | [Reconnect moved staging](staging-reconnect-review.png) | Tutorial | 1440 × 1000 |
| W32 | [Choose staging disks](tutorial-11-pool-members.png) | Tutorial | 1440 × 1000 |
| W33 | [Review package placement](tutorial-12-pool-review.png) | Tutorial | 1440 × 1000 |
| W34 | [Inspect retained staging](tutorial-13-reservations.png) | Tutorial | 1440 × 1000 |
| W35 | [Register checked archive locations](tutorial-14-register-existing.png) | Tutorial | 1440 × 1000 |
| W36 | [Review medium attachment history](tutorial-15-attachment-history.png) | Tutorial | 1440 × 1000 |
| W37 | [Review independent-copy retention](tutorial-22-retention-boundary.png) | Tutorial | 1440 × 1000 |
| W38 | [Inspect an archive while its source is offline](tutorial-29-offline-catalogue.png) | Tutorial | 1440 × 1000 |
| W39 | [Review every replication target](tutorial-30-batch-review.png) | Tutorial | 1440 × 1000 |
| W40 | [Continue the same batch after reattachment](tutorial-31-batch-complete.png) | Tutorial | 1440 × 1000 |

## Recover

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W41 | [Recover · before selection](tab-restore.png) | Planning rehearsal | 1440 × 1000 |
| W42 | [Restore · review the replica](c08-restore-review.png) | Zstandard rehearsal | 1440 × 1150 |
| W43 | [Restore · verified](c09-restored.png) | Zstandard rehearsal | 1440 × 1150 |
| W44 | [Restore from a verified copy](tutorial-06-recover.png) | Tutorial | 1440 × 1000 |
| W45 | [Choose native metadata recovery policy](tutorial-27-native-metadata-policy.png) | Tutorial | 1440 × 1000 |
| W46 | [Start multi-medium recovery](tutorial-16-collection-review.png) | Tutorial | 1440 × 1000 |
| W47 | [Keep the owned recovery session](tutorial-17-collection-waiting.png) | Tutorial | 1440 × 1000 |
| W48 | [Complete and verify collection recovery](tutorial-18-collection-complete.png) | Tutorial | 1440 × 1000 |
| W49 | [Review sequential transport images](tutorial-19-transport-review.png) | Tutorial | 1440 × 1000 |
| W50 | [Inspect the recorded transport](tutorial-20-transport-inspection.png) | Tutorial | 1440 × 1000 |
| W51 | [Recover verified archive groups](tutorial-21-transport-recovery.png) | Tutorial | 1440 × 1000 |

## Media

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W52 | [Media · before registration](tab-media.png) | Planning rehearsal | 1440 × 1000 |
| W53 | [Media · registered replica](c10-media.png) | Zstandard rehearsal | 1440 × 1150 |
| W54 | [Mounted LTFS · typical window](b01-ltfs-form.png) | Planning rehearsal | 1440 × 1000 |
| W55 | [Mounted LTFS · full form](c01-ltfs-full.png) | Zstandard rehearsal | 1440 × 1520 |
| W56 | [Review the LTFS copy lifecycle](tutorial-28-ltfs-lifecycle.png) | Tutorial | 1440 × 1000 |

## Jobs

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W57 | [Jobs · planning history](tab-jobs.png) | Planning rehearsal | 1440 × 1000 |
| W58 | [Jobs · after recovery](c11-jobs.png) | Zstandard rehearsal | 1440 × 1150 |
| W59 | [Pause and review a durable job](tutorial-02-jobs.png) | Tutorial | 1440 × 1000 |
| W60 | [Preview a redacted support report](tutorial-25-diagnostics-preview.png) | Tutorial | 1440 × 1000 |
| W61 | [Keep the diagnostic export receipt](tutorial-26-diagnostics-export.png) | Tutorial | 1440 × 1000 |
| W62 | [Review export before progress compaction](tutorial-32-history-compaction.png) | Tutorial | 1440 × 1000 |

## Settings

| ID | Open original | Session | Dimensions |
| --- | --- | --- | --- |
| W63 | [Settings · workspace defaults](tab-settings.png) | Planning rehearsal | 1440 × 1000 |
| W64 | [Review saved settings](tutorial-01-settings.png) | Tutorial | 1440 × 1000 |
| W65 | [Reset one saved default](tutorial-24-scoped-reset.png) | Tutorial | 1440 × 1000 |
| W66 | [Inspect an operation beside its draft](tutorial-33-operation-details.png) | Tutorial | 1366 × 768 |
| W67 | [Read operation details on a narrow screen](tutorial-34-operation-details-narrow.png) | Tutorial | 320 × 700 |
| W68 | [Copy a redacted review for another person](tutorial-35-operation-copy-review.png) | Tutorial | 1440 × 1000 |
