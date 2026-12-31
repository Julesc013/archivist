# Archivist development queue

**3.0 Beta 2 consolidation · 1 January 2027** · [Campaign](ROADMAP.md) · [RC 1 acceptance plan](docs/plans/3.0/RC1.md) · [Implementation guide](docs/plans/3.0/Implementation.md) · [Qualification](docs/plans/3.0/Delivery.md)

Follow the [Beta 2 work order](docs/plans/3.0/Beta2.md).
Keep the [Beta 1 portable release](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1)
as a separate baseline. Match [source and package digests](docs/guides/installation.md#identify-a-development-build)
for every result.

## What works on dev

Use the [validation index](docs/validation/README.md#current-development)
for measured results, failed trials, skips, exact revisions and rerun scripts.
The active checks below still apply to a new candidate.

| Workflow | Current references |
| --- | --- |
| Select sources and plan offline | [Protected roots](docs/validation/3.0-alpha-protected-sources.md) · [Scan options](docs/guides/scan-options.md) · [AP2/12](docs/plans/3.0/AP2.md) · [Offline edits](docs/validation/3.0-alpha-offline-projects.md) |
| Size memory and working space | [Resource choices and cleanup](docs/guides/resources.md) · [Private saves](docs/validation/3.0-alpha-working-data.md#saving-under-memory-pressure) · [Size measurements](review/scale/retention.md) |
| Amend and measure | [Group edits](docs/guides/quickstart.md#change-compression-without-rescanning) · [Compression history](docs/guides/review-and-calibration.md#compression-history) · [Sampling limits](review/scale/README.md#how-much-of-a-mixed-file-is-represented) |
| Stage, convert and copy | [Claims and retries](docs/guides/multiple-staging-disks.md) · [Placement costs](docs/validation/3.0-alpha-collection-placement.md) · [Conversion](docs/guides/quickstart.md#re-encode-a-verified-set) · [Independent catalogues](docs/specs/20-archive-fleet.md) |
| Recover without the writer | [Offline selection](docs/guides/archive-fleet.md#keep-an-external-archive-catalogue) · [Selected and interrupted recovery](docs/guides/collection-recovery.md) · [Volume order and full storage](docs/validation/3.0-alpha-reporting-and-restore.md) |
| Run and qualify | [Jobs and cancellation](docs/guides/durable-jobs.md) · [Installation](docs/guides/installation.md) · [Local checks](CONTRIBUTING.md#local-checks) · [Earlier workflow](docs/validation/3.0-beta.1-workflow.md) |

## Qualification status

[Run 302 and the previous host measurements](docs/validation/3.0-beta.1-requirements.md)
cover development revision `9d0bcdf`. The Windows Stage to Copy failure
was corrected and all 43 development jobs passed after an unassigned
macOS restore job was retried. [Earlier runs and outstanding controls](https://github.com/Julesc013/archivist/blob/96c4ef3a9bf5430465d3094ec4b2bce912fcf1fe/TODO.md#qualification-status)
retain the failures, skips and reproduction routes.

[Beta 1 was published and checked](docs/validation/3.0-beta.1-publication.md)
from main at `7f68c8a`. Preserve its eight downloads and the separate
[operator trials](docs/plans/3.0/Beta1.md#operator-check-on-a-fresh-extraction).
Use that ZIP as the earlier installation for every Beta 2 upgrade check.
The unexplained Intel macOS staging interruption needs another observation
with the new pool diagnostics if it recurs. [Run 308](docs/validation/3.0-beta.2-consolidation.md#native-staging-review)
isolated a change to a storage binding on Intel macOS. Compare the individual
fields on any recurrence. Keep the volume and pool checks active.

## First work on dev

1. Start from a fresh extraction. Repeat first use and reopening after an
   interruption. Record which click, command, device and version first differ
   from the expected result. Compare CLI, HTTP and desktop receipts.
2. Run the [two-version trial](docs/guides/qualification.md#upgrading-from-a-published-kit)
   on the three desktop systems. Add delayed write and interruption cases.
   Distinguish a successful write, successful readback and independent restore.
3. Investigate remaining subtree and residual placement exceptions. Compare
   exact coverage and metadata on native filesystems before changing any
   grouping rule. Reproduce the Intel Mac staging interruption if possible.
4. Exercise keyboard, focus and task switching under load. Record manual
   screen reader and touch findings separately from automation.

The [one-drive migration plan](docs/plans/3.0/Beta3.md) starts after this
consolidation. Keep the existing [two-copy route](docs/guides/replicas-and-health.md)
and three-turn disposable buffer test as controls. Automatic scheduling
and later verification are still pending.

## Software carried into Beta 2

Keep the [existing behaviour](docs/plans/3.0/Beta1.md#scope-for-publication)
covered while simplifying it. Limit Beta 2 to faults, repeated work and
verification of existing capabilities. The [cumulative roadmap](ROADMAP.md) assigns
snapshots, segmentation and physical qualification to later milestones.
Treat any loss, wrong-target write or false verification as an immediate
defect regardless of milestone.

| Area | Finish and demonstrate |
| --- | --- |
| Working data and save options | [Detail and size decisions](docs/plans/3.0/RetentionAndFit.md) · [Retention design and next experiments](docs/plans/3.0/WorkingData.md#implementation-order). The desktop and shell can retain a private scan for offline replanning, export or direct continuation in a new workspace. Repeat the isolated Linux ENOSPC and restart tests across native filesystem and delayed flush boundaries. Repeat the Linux process competition trials at live headroom boundaries and on native shared pools. Rehearse compact copies on disposable workspaces before choosing a rewrite policy. Keep the current narrow reclamation rule for private unpublished drafts. Define recovery or safe retirement of hard-stop leftovers without deleting uncertain data. |
| Inventory and resources | Repeat the written, sparse and mixed million-file trials across native hosts, retaining optional indexes and mixed-size subtrees. Compare repeated runs and peak process memory during save and reopen. Measure transient cost of packing drafts, detailed results, dependency headers and the remaining full-walk overhead. Time each sealed generation on a real high-count tree. Extend the [hybrid observation trials](review/scale/observations.md) to deep mixed shapes and reverse filename lookup. Compare a bounded decoded cache against the indexed store and an independent expanded list. Budget journal, scratch, concurrent projects, reserve and recovery from full storage. |
| Scan and source lifetime | Keep the [timestamp and terabyte control](docs/validation/3.0-alpha-field-and-migration.md) and repeat on native hosts. Extend the Linux long-path enumeration and restore trials across native hosts and mount transitions. Report gaps, read budgets, cancellation latency, actual last source access and when disconnection is possible. Keep source disposal outside this decision. |
| Planner and layout | Retain the [262,144-file packed and streaming comparison](docs/validation/3.0-alpha-long-folder-replay.md) through release. Extend the [offline trials](docs/validation/3.0-alpha-offline-projects.md) to more observations and native filesystems. Keep single-scan recovery pressure separate from multi-source disk revisions. Complete inheritance and exceptions for whole-subtree and residual placement. Keep exact membership through fragmented edits. Extend projection tests to more real workloads, non-default levels and archive orders. Keep the [six repeated forecast cases](review/scale/forecast-complete.md) exact when full coverage is affordable. The 2 MiB application trial still missed 10 of 30 by more than 10%. Keep [complete measurements](docs/validation/3.0-alpha-workspace.md) exact and reduce error when concentrated data falls outside the read budget. Keep placement on conservative allowances or actual measured objects. Test recovery costs alongside storage and time. |
| Formats and conversion | Extend the tested non-solid 7z profile across native readers and larger boundaries. Extend TAR and ZIP64 interoperability and metadata coverage. Exercise large offsets, counts, times, names, dictionaries, extended attributes near the encoded record limit, unsupported variants and missing providers. Extend the compatible-parent path to different generations and metadata profiles. Repeat the Linux 64-input, short-space and interrupted conversion checks with larger streams on other native hosts. Check explicit metadata fidelity and interruptions during resume. Keep all accepted inputs immutable. |
| Build, transfer and recovery | Complete multi-location reservations, partial sets, evidence and cross-location restore. Repeat staging and disk copy publication tests with storage faults and native hosts. Reconcile prior attempts without duplicating writes. Verify contents and metadata in a clean restore with source, project and stage unavailable. Repeat all nine native producer/consumer pairs for ordinary and mixed sets. |
| Media and providers | Exercise disk, parity, native metadata, Everything, snapshot, LTFS, sequential tape and image paths in the software matrix. Withhold a volume, change attachment and exhaust scratch. Report exactly which data can still be recovered. Hardware tests belong after the beta series. |
| CLI, jobs and desktop | Verify exact CLI equivalents, interruption handling and durable cancellation for all shared actions, including those below. Finish Windows workspace launch, project switching, task views, readable errors, keyboard, focus, zoom, touch, screen-reader and narrow-window tests. Remove obsolete routes after parity checks. |
| Packaging and distribution | Preserve the published reader and exact release evidence. Recheck upgrades from Beta 1, interrupted install, rollback, uninstall and reader independence on every later kit. |

## Outstanding operation decisions

[The operation registry](docs/plans/3.0/operation-surfaces.csv) and the
[shared policy](source/operations.py) cover reviewed writes and 18 direct
actions. Check the actual authority and outcome on all clients. Avoid an
extra confirmation for stopping work or changing a harmless preference.

| Direct actions | Remaining checks |
| --- | --- |
| Job submit, stop, pause, resume, reconcile and batch cancel | Delay acknowledgements, interrupt status publication and compare CLI, HTTP and desktop results on the same job generation. |
| Preferences, migration, catalogue adoption and artifact registration | Change workspace or input between selection and use. Reject stale identities and preserve unrelated history. |
| Drive health, replica detachment, staging pool save, release and frozen allocation | Keep [stale attachment and device checks](docs/validation/3.0-alpha-queues-and-reports.md). Exercise opaque addresses separately. Verify ownership and restart behaviour. |
| Verify, calibrate and discard temporary projects | Check verification and calibration effects and scratch limits. Repeat the [two-tab close](docs/plans/3.0/Delivery.md#portable-desktop-evidence) against the same ZIP on all three platforms. |

## Scale controls to retain

Keep all eight scan-option combinations, nested-name holdouts, per-pool high-water marks, desktop integer precision, revision cursors, the 88 MB residual, exact-cost cases, 20,000,001-entry split, long-component descent, recovery beyond PATH_MAX and the 65,000-byte relative name. Repeat synthetic ancestry, 1 MiB relative-name and 16 MiB parser refusal tests on the candidate. An earlier deep checked open proves neither full acquisition nor a physical workload. The billion-file working budget remains unproven.

[Directory plans](docs/plans/3.0/DirectoryPlans.md) · [Owner trials](docs/validation/3.0-beta.1-owner-pages.md) · [Schema 7 control](docs/validation/3.0-beta.1-compact-runtime.md) · [Byte ledger](docs/validation/3.0-beta.1-index-bytes.md) · [Index options](docs/validation/3.0-beta.1-index-options.md) · [Integration handoff](docs/plans/3.0/IndexExecution.md) · [Limits](docs/validation/3.0-beta.1-boundaries.md) · [Scale architecture](docs/plans/3.0/ScaleArchitecture.md) · [Scale qualification](docs/plans/3.0/ScaleQualification.md) · [Development results](docs/validation/3.0-beta.1-implementation.md) · [Earlier review](docs/validation/3.0-beta.1-scale-review.md)

## Traceability

- [35 field cases](docs/plans/3.0/field-cases.csv) and [workshop evidence sheet](docs/plans/3.0/workshop-record.csv)
- [69 work packages](docs/plans/3.0/scope.psv) and [312 earlier requirements](docs/plans/3.0/historical-routing.csv)
- [Current measurements and limits](docs/validation/workshop-development.md) and [2.4 acceptance map](docs/validation/2.4-acceptance.md)
- [Complete historical acceptance IDs and prior backlog](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/TODO.md)
