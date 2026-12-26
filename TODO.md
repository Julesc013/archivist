# Archivist development queue

**3.0 Beta 1 · 26 December 2026** · [Campaign](ROADMAP.md) · [RC 1 acceptance plan](docs/plans/3.0/RC1.md) · [Implementation guide](docs/plans/3.0/Implementation.md) · [Qualification](docs/plans/3.0/Delivery.md)

Publish Beta 1 when its **software** is complete and qualified. Start Beta 2 immediately while users try the published Beta 1. Schedule physical qualification after the last beta and before RC 1. This supersedes any earlier requirement to supply physical results for Beta 1. Development builds use [3.0.0 alpha with the Git revision](docs/guides/installation.md#identify-a-development-build).

## What works on dev

- [Offline projects](docs/validation/3.0-alpha-offline-projects.md) checks the multi-source
  AP2 round trip, replay under a lower address limit and two-tab discard.

- [Workspace review and restart](docs/validation/3.0-alpha-workspace-review.md) checks
  all 640 protections, the exported operation and keyboard use in the portable ZIP.

- [Protected sources](docs/validation/3.0-alpha-protected-sources.md) compares
  2,048 modelled sources with 2,048 targets and checks a final backing conflict.

- [Recovery after uninstall](docs/validation/3.0-alpha-installed-recovery.md) verifies
  one member and the full tree after removing the writer, source and workspace.

- [Offline sizing](docs/validation/3.0-alpha-offline-sizing.md) compares automatic
  plans and explicit changes over 60 plans on 0.5 to 10 TB sparse trees.

- [Job acknowledgements and disk pressure](docs/validation/3.0-alpha-job-results.md)
  covers duplicate submissions, deferred details and space failures on
  either side of a commit.

- [Sequential image planning and recovery](docs/validation/3.0-alpha-transport.md)
  checks ordered positions and a damaged tail. Modelled media use
  aggregate capacity and reserve. Each file must still fit its reader and
  filesystem. Recheck real attachment and reload after the beta series.

- [Memory pressure and deep Unicode names](docs/validation/3.0-alpha-memory-and-names.md)
  covers low-memory deferral, AP2 scratch choice, a real 29,705-byte path
  and recovery through four writers. Repeat on native storage and check
  extended attributes near the encoded record limit.

- [Interrupted collection recovery](docs/validation/3.0-alpha-recovery-orders.md)
  checked six orders, 36 forced stops and 18 independent restores on
  Linux. Check both logical and allocated retained work where available.
  Repeat on native hosts and the exact candidate.

- [Planning limits and first launch](docs/validation/3.0-alpha-portable-and-scale.md)
  records 20,000,001 synthetic entries, the exact 100 TB TAR boundary and
  a separately built Linux ZIP. Compare the same download on Windows and
  macOS. Verify human screen reader use and actual browser zoom separately.
- [Queued archive selection](docs/guides/durable-jobs.md) checks attached
  directory and control file identities before and after kit inspection.
  Verify remount and disconnected submissions with native providers.
- [Standalone reader and AP2 checks](docs/validation/3.0-alpha-reader-memory.md)
  cover ZIP64 and 7z restores under a process limit, automatic splitting
  and a real million-file scan. Repeat with larger dictionaries, longer
  names and different native storage. Measure the AP2 save peak separately
  from the SQLite allowance.
- [Queue shutdown and catalogue memory](docs/validation/3.0-alpha-queue-and-catalogue.md)
  covers the two-runtime cancellation correction, stops during AP2 import
  and grouped catalogue keys at the 64,000,000-byte process boundary.
  Continue with fragmented keys and real receipts.

- [Whole-package trials](docs/validation/3.0-alpha-trials-and-controls.md)
  matched their builds for 1,800 long names and four 64 MiB workloads.
  A one-byte competing reservation reproduced a test failure. The test
  now exercises both sides of that boundary.
- [Jobs](docs/guides/durable-jobs.md) checks the displayed attempt before
  applying delayed controls. The durable queue can outgrow the status window.
  The desktop refreshes visible IDs in batches and releases older pages.

- [Verified recovery handoff and index storage](docs/validation/3.0-alpha-recovery-handoff.md)
  records a failed ordinary restore and its repair. Deep shared names
  reduced allocation across three measured cache tables. Repeat with
  unrelated short names and native filesystems before generalising.

- [Offline catalogue measurements](docs/validation/3.0-alpha-offline-catalogues.md)
  cover detached name and digest lookup, optional index cost, sparse
  planning and independent recovery. A fresh review checks the collection
  and plan for [paths chosen offline](docs/guides/archive-fleet.md#keep-an-external-archive-catalogue).
  Recheck a mid-approval media change on each native host.

- [Checkpoints and staging space](docs/validation/3.0-alpha-build-checkpoints.md)
  cover package reuse after a hard stop, measured control allocation, compact
  directory dependencies and complete independent reads. Recheck native flush
  and media failure boundaries on the candidate.
- [Selected restore](docs/guides/collection-recovery.md) accepts exact paths
  and subtrees. The copied reader verifies complete package contents while
  writing only selected entries and parents. An existing session retains its
  selection. Require the extended native handoff matrix on the release source.

- [AP2/12](docs/plans/3.0/AP2.md) is the current editable project.
  [Indexed catalogues](docs/specs/20-archive-fleet.md) retain a verified
  header and per-package object lists. The earlier
  [Linux checks](docs/validation/3.0-alpha-ap2-11.md) cover a schema 10
  handoff, exact counts above 8 EiB, offline plan changes and recovery.
  Older software needs an older copy. Keep the [AP2/10 baseline](docs/validation/3.0-alpha-ap2-10.md)
  for comparisons.

- [Automatic sizing and cleanup](docs/guides/resources.md) include AP2
  claims across participating Linux processes and destination-specific
  restore estimates. [Linux trials](docs/validation/3.0-alpha-restore-allocation.md)
  cover two restores on one 8 MiB target, all six attachment orders, shared
  claims and large receipt sets. Repeat measurements on other filesystems
  and native hosts. Extend process coordination where supported.

- [Paged recovery catalogues](docs/validation/3.0-alpha-catalogue-pages.md)
  crossed the former inline limit on Linux. Exercise real high-count builds,
  selective restore and cross-host media next. Measure build time per sealed
  generation, peak memory for detailed results and the size of dependency
  headers. Keep independent checks for each record, codec and storage limit.

- Earlier [AP2 projects](docs/plans/3.0/AP2.md) remain readable. [Measured Linux results](docs/validation/3.0-alpha-ap2.md) cover a million-file collection, 64 offline changes, independent recovery across six media orders, inventory report checks, large ZIP/7z splits and 216 forecast trials. Repeat on Windows, then macOS. Keep previous transfer and recovery fixtures.

- [Staging reservations](docs/guides/multiple-staging-disks.md#when-a-smaller-selection-still-does-not-fit) remain charged across partial retries and filesystem aliases. Keep the [interruption and exact-capacity cases](tests/test_staging_v23.py) in qualification. Extend to mixed removable sets and native shared allocation pools.
- [Recovery, working storage and forecast checks](docs/validation/3.0-alpha-recovery-and-sampling.md) records the 89b1f57e kit results, including both Intel macOS failures. The CLI now selects the shared jobs parser directly and resolves build identity on demand. Recheck cancellation during exclusive SQL under contention. Keep approval drift diagnostics and the [mixed and repeating sample controls](review/scale/README.md#how-much-of-a-mixed-file-is-represented) in subsequent trials.

- [Collection recovery](docs/guides/collection-recovery.md#interruption-and-publication) reports retained partial files at the last capacity check. Repeat the [six attachment orders](review/scale/README.md#rotate-three-sets-and-interrupt-the-same-restore-six-times) on Windows and macOS, including independent restore from each set before full recovery. Matching names give no authority to delete files.

- [What a million files cost](docs/validation/3.0-alpha-million-files.md) compares summaries, in-memory planning, persistent SQLite, report depths, scratch space, checked saves and process recovery on Linux.

- [Editing and measuring temporary projects](docs/validation/3.0-alpha-shared-planning.md) covers the shared Plan screen, offline replay, full control storage and 207 verified payloads. A partial forecast can still miss the actual size by more than 100%. Local replay now checks a linked history with an eight-byte row index per change. [Regression coverage](tests/test_ram_recovery_v3.py) includes 66 changes. Wider archive merges can use reviewed [decoded scratch](docs/guides/quickstart.md#re-encode-a-verified-set-on-dev).

- [One scan workflow](docs/validation/3.0-alpha-scan-workflow.md) covers a shared planning form, the direct workspace copy, offline summary and forecast parity and 72 measured builds. Preserve the direct path through large-project and interruption trials.

- [Whole projects and archive estimates](docs/validation/3.0-alpha-workspace.md) compares working databases, checked exports, memory and 72 matched archive builds. Test mixed warning rates, larger workspaces and elapsed cost under controlled load before generalising.

- [Edit groups and measure the planned setting](docs/validation/3.0-alpha-group-editing.md) covers protected revisions, splits, merges, cross-plan conversion, lower memory use and standalone recovery of 65,536 files or 150 levels on Linux.

- [Checked RAM saves and fresh staging reviews](docs/validation/3.0-alpha-checkpoints.md) cover offline recovery, a failed first save, both sides of package publication and twelve independent restores on Linux. Compare the ordinary sample with the opt-in whole-package measurement on the same inputs.

- [Disk copy recovery](docs/validation/3.0-alpha-copy-recovery.md) covers exact-budget continuation and isolated restores after five interruptions on Linux. Repeat across native hosts, media and real storage failures.

- [Desktop continuity](docs/validation/3.0-alpha-desktop.md) covers the storage and service indicators, explicit exit decisions, two-tab project changes, a reviewed import and a real copy across interrupted browser delivery. Repeat the constraints on native launchers, assistive technology and broader interruption cases.

- [Memory pressure and file access](docs/validation/3.0-alpha-working-data.md#saving-under-memory-pressure) cover the two failed allocations and separate listing from opening original data. Automatic saves can use approved scratch. Strict saves stay in memory.
- [Grouping and compression controls](docs/validation/3.0-alpha-fit.md) measure merge thresholds over sparse trees from 0.5 to 10 TB and a table of extension, codec and level across changing content. Desktop reviews now accept depth, RAM and scratch choices. Keep session operations local.

- [Nested residuals and interrupted project saves](docs/validation/3.0-alpha-working-data.md#sparse-trees-and-project-interruption) cover the eight-terabyte logical fixture, sizing correction, forced process exits and independent recovery. Continue qualifying checkpoints and real storage limits.
- [Working mode and forecast measurements](docs/validation/3.0-alpha-working-data.md) cover one million real directory entries, two checked save policies and 66 paired builds. Full samples matched tested outputs. Six partial cases still missed 10%.
- [Survey and planning controls](docs/guides/scan-options.md) include streaming live and recorded summaries, compressed reports, optional type counts, matching depth preferences, target flexibility and optional forecast caches.
- [Working data trials](review/scale/retention.md) compare full project saves, in-memory copies and four preview depths. The same six default compression methods on five populations still miss a 10% individual target in some cases even with every byte sampled. Those trials predate the streaming summary. Automatic cleanup remains open.
- [Adaptive ownership, forecast checks and conversion](docs/validation/3.0-beta.1-conversion.md) covers schema 9, verified TAR, ZIP and non-solid 7z builds, and the first archive-to-archive path. [Combine sealed partial sets](docs/validation/3.0-beta.1-location-merge.md) from multiple locations. [Regroup and re-encode a verified set](docs/guides/quickstart.md#re-encode-a-verified-set-on-dev) while original payloads stay offline. [See the million-entry trials, reader boundaries and conversion checks](docs/validation/3.0-beta.1-regroup.md). [Check actual errors](docs/guides/review-and-calibration.md#reading-the-comparison-after-a-build) before trusting a forecast.

- [Compression projections and lookup measurements](docs/validation/3.0-beta.1-projections.md) cover 238 actual builds across design, repeat and validation runs. See [how to compare settings](docs/guides/review-and-calibration.md#compression-history). Full-plan estimates use the same evidence as package review. Never spend a predicted saving in placement.
- [Private installation](docs/guides/installation.md) supports doctor, install, upgrade, validate, rollback, repair and uninstall. The source and portable package checks exercise it. Use [parallel tests](CONTRIBUTING.md#local-checks) to shorten local iteration.
- [Encoding and folder edits](docs/guides/quickstart.md#change-compression-without-rescanning) cover the whole plan, selected groups and individual overrides. Move recorded files and subtrees without renaming. Sample the planned and trial settings on one bounded source read. [Measurements and reader limits](docs/validation/3.0-beta.1-compression.md).
- [Schema 8, mixed sets and original comparison](docs/validation/3.0-beta.1-range-workflow.md) cover streaming membership, integer keys, binary digests, directory indexing, range ownership, preference depth, shared revisions, PAX and ZIP payloads and explicit original comparison. [Read budgeting and continuation](docs/guides/scan-options.md#compare-current-originals-on-dev).
- [Acquisition and delivery](docs/validation/3.0-beta.1-workflow.md) cover the operating desktop, sidebar, scan options, staging, copies and independent restore. Each recorded result applies only to its tested tree and environment.

## Qualification status

[Development run 281](https://github.com/Julesc013/archivist/actions/runs/51899973640)
passed all 42 required jobs on `32c249d`. Publication and download checks
were skipped on dev. [Run 282](https://github.com/Julesc013/archivist/actions/runs/51906461020)
passed all 42 required jobs on `3ad3ece` after retrying a macOS producer
that had no assigned runner. [Run 283](https://github.com/Julesc013/archivist/actions/runs/51913571631)
passed all 42 required jobs on `7a1320b`. [Run 284](https://github.com/Julesc013/archivist/actions/runs/51921033293)
passed all 42 required jobs on `2507582` after retrying the unassigned
macOS ARM interpreter job. This covered the compact ZIP and 7z readers.
[Run 285](https://github.com/Julesc013/archivist/actions/runs/51932447104)
passed all 42 required jobs on `303fdf2` after retrying an unassigned macOS ARM
job. It includes transport, desktop launch and recovery order checks.
The installed recovery and later workspace changes still need qualification.
For the candidate, record the [software gates](docs/plans/3.0/Delivery.md#decision-gates)
against the exact revision, including skips and the same-run release receipt.

## Remaining Beta 1 software

Bring later work into this beta when it is ready. Review changes against the [cumulative roadmap](ROADMAP.md), including deferred verification, repeated media turns, snapshots, segmentation and recovery without a workspace. Physical testing follows the complete beta series.

| Area | Finish and demonstrate |
| --- | --- |
| Working data and save options | [Detail and size decisions](docs/plans/3.0/RetentionAndFit.md) · [Retention design and next experiments](docs/plans/3.0/WorkingData.md#implementation-order). The desktop and shell can retain a private scan for offline replanning, export or direct continuation in a new workspace. Repeat the isolated Linux ENOSPC and restart tests across native filesystem and delayed flush boundaries. Repeat the Linux process competition trials at live headroom boundaries and on native shared pools. Rehearse compact copies on disposable workspaces before choosing a rewrite policy. Keep the current narrow reclamation rule for private unpublished drafts. Define recovery or safe retirement of hard-stop leftovers without deleting uncertain data. |
| Inventory and resources | Repeat the written, sparse and mixed million-file trials across native hosts, retaining optional indexes and mixed-size subtrees. Compare repeated runs and peak process memory during save and reopen. Measure transient cost of packing drafts and the remaining full-walk overhead. Extend the [hybrid observation trials](review/scale/observations.md) to deep mixed shapes and reverse filename lookup. Compare a bounded decoded cache against the indexed store and an independent expanded list. Budget journal, scratch, concurrent projects, reserve and recovery from full storage. |
| Scan and source lifetime | Reproduce the reported terabyte failure with software controls. Extend the Linux long-path enumeration and restore trials across native hosts and mount transitions. Report gaps, read budgets, cancellation latency, actual last source access and when disconnection is possible. Keep source disposal outside this decision. |
| Planner and layout | Repeat the [262,144-file deep replay](docs/validation/3.0-alpha-folder-replay.md) with long components. Extend the [offline trials](docs/validation/3.0-alpha-offline-projects.md) to more observations and native filesystems. Keep single-scan recovery pressure separate from multi-source disk revisions. Complete inheritance and exceptions for whole-subtree and residual placement. Keep exact membership through fragmented edits. Extend projection tests to more real workloads, non-default levels and archive orders. Keep [complete measurements](docs/validation/3.0-alpha-workspace.md) exact and reduce error when concentrated data falls outside the read budget. Keep placement on conservative allowances or actual measured objects. Test recovery costs alongside storage and time. |
| Formats and conversion | Extend the tested non-solid 7z profile across native readers and larger boundaries. Extend TAR and ZIP64 interoperability and metadata coverage. Exercise large offsets, counts, times, names, unsupported variants and missing providers. Extend the compatible-parent path to different generations and metadata profiles. Repeat the Linux 64-input, short-space and interrupted conversion checks with larger streams on other native hosts. Check explicit metadata fidelity and interruptions during resume. Keep all accepted inputs immutable. |
| Build, transfer and recovery | Complete multi-location reservations, partial sets, evidence and cross-location restore. Repeat staging and disk copy publication tests with storage faults and native hosts. Reconcile prior attempts without duplicating writes. Verify contents and metadata in a clean restore with source, project and stage unavailable. Repeat all nine native producer/consumer pairs for ordinary and mixed sets. |
| Media and providers | Exercise disk, parity, native metadata, Everything, snapshot, LTFS, sequential tape and image paths in the software matrix. Withhold a volume, change attachment and exhaust scratch. Report exactly which data can still be recovered. Hardware tests belong after the beta series. |
| CLI, jobs and desktop | Verify exact CLI equivalents, interruption handling and durable cancellation for all shared actions, including those below. Finish Windows workspace launch, project switching, task views, readable errors, keyboard, focus, zoom, touch, screen-reader and narrow-window tests. Remove obsolete routes after parity checks. |
| Packaging and distribution | Exercise the [future-feature examples](docs/plans/3.0/Foundation.md) before freezing data contracts. Prepare the actual 3.0.0-beta.1 source, portable ZIP and TAR.GZ, 3.0.0b1 wheel and source distribution, matching recovery kit, operator instructions, dependency notes and release receipt. Repeat clean installs, early interruption, update, rollback, uninstall and standalone readback on all target hosts using the exact candidate. Publish the qualified prerelease through main. |

## Outstanding operation decisions

[The operation registry](docs/plans/3.0/operation-surfaces.csv) and the
[shared policy](source/operations.py) cover reviewed writes and 18 direct
actions. Check the actual authority and outcome on all clients. Avoid an
extra confirmation for stopping work or changing a harmless preference.

| Direct actions | Remaining checks |
| --- | --- |
| Job submit, stop, pause, resume, reconcile and batch cancel | Delay acknowledgements, interrupt status publication and compare CLI, HTTP and desktop results on the same job generation. |
| Preferences, migration, catalogue adoption and artifact registration | Change workspace or input between selection and use. Reject stale identities and preserve unrelated history. |
| Drive health, replica detachment, staging pool save, release and frozen allocation | Withhold media or change the selected record during work. Verify ownership and restart behaviour. |
| Verify, calibrate and discard temporary projects | Check verification and calibration effects and scratch limits. Repeat the [two-tab close](docs/plans/3.0/Delivery.md#portable-desktop-evidence) against the same ZIP on all three platforms. |

## Scale controls to retain

Keep all eight scan-option combinations, nested-name holdouts, per-pool high-water marks, desktop integer precision, revision cursors, the 88 MB residual, exact-cost cases, 20,000,001-entry split, long-component descent, recovery beyond PATH_MAX and the 65,000-byte relative name. Repeat synthetic ancestry, 1 MiB relative-name and 16 MiB parser refusal tests on the candidate. An earlier deep checked open proves neither full acquisition nor a physical workload. The billion-file working budget remains unproven.

[Directory plans](docs/plans/3.0/DirectoryPlans.md) · [Owner trials](docs/validation/3.0-beta.1-owner-pages.md) · [Schema 7 control](docs/validation/3.0-beta.1-compact-runtime.md) · [Byte ledger](docs/validation/3.0-beta.1-index-bytes.md) · [Index options](docs/validation/3.0-beta.1-index-options.md) · [Integration handoff](docs/plans/3.0/IndexExecution.md) · [Limits](docs/validation/3.0-beta.1-boundaries.md) · [Scale architecture](docs/plans/3.0/ScaleArchitecture.md) · [Scale qualification](docs/plans/3.0/ScaleQualification.md) · [Development results](docs/validation/3.0-beta.1-implementation.md) · [Earlier review](docs/validation/3.0-beta.1-scale-review.md)

## Traceability

- [35 field cases](docs/plans/3.0/field-cases.csv) and [workshop evidence sheet](docs/plans/3.0/workshop-record.csv)
- [69 work packages](docs/plans/3.0/scope.psv) and [312 earlier requirements](docs/plans/3.0/historical-routing.csv)
- [Current measurements and limits](docs/validation/workshop-development.md) and [2.4 acceptance map](docs/validation/2.4-acceptance.md)
- [Complete historical acceptance IDs and prior backlog](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/TODO.md)
