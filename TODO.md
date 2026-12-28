# Archivist development queue

**3.0 Beta 1 · 28 December 2026** · [Campaign](ROADMAP.md) · [RC 1 acceptance plan](docs/plans/3.0/RC1.md) · [Implementation guide](docs/plans/3.0/Implementation.md) · [Qualification](docs/plans/3.0/Delivery.md)

Publish Beta 1 when its **software** is complete and qualified. Start Beta 2 immediately while users try the published Beta 1. Schedule physical qualification after the last beta and before RC 1. This supersedes any earlier requirement to supply physical results for Beta 1. The [numbered candidate](docs/plans/3.0/Beta1.md) is unpublished. Match [source and package digests](docs/guides/installation.md#identify-a-development-build) for every result.

## What works on dev

Use the [validation index](docs/validation/README.md#current-development)
for measured results, failed trials, skips, exact revisions and rerun scripts.
The active checks below still apply to a new candidate.

| Workflow | Current references |
| --- | --- |
| Select sources and plan offline | [Protected roots](docs/validation/3.0-alpha-protected-sources.md) · [Scan options](docs/guides/scan-options.md) · [AP2/12](docs/plans/3.0/AP2.md) · [Offline edits](docs/validation/3.0-alpha-offline-projects.md) |
| Size memory and working space | [Resource choices and cleanup](docs/guides/resources.md) · [Private saves](docs/validation/3.0-alpha-working-data.md#saving-under-memory-pressure) · [Size measurements](review/scale/retention.md) |
| Amend and measure | [Group edits](docs/guides/quickstart.md#change-compression-without-rescanning) · [Compression history](docs/guides/review-and-calibration.md#compression-history) · [Sampling limits](review/scale/README.md#how-much-of-a-mixed-file-is-represented) |
| Stage, convert and copy | [Claims and retries](docs/guides/multiple-staging-disks.md) · [Placement costs](docs/validation/3.0-alpha-collection-placement.md) · [Conversion](docs/guides/quickstart.md#re-encode-a-verified-set-on-dev) · [Independent catalogues](docs/specs/20-archive-fleet.md) |
| Recover without the writer | [Offline selection](docs/guides/archive-fleet.md#keep-an-external-archive-catalogue) · [Selected and interrupted recovery](docs/guides/collection-recovery.md) · [Volume order and full storage](docs/validation/3.0-alpha-reporting-and-restore.md) |
| Run and qualify | [Jobs and cancellation](docs/guides/durable-jobs.md) · [Installation](docs/guides/installation.md) · [Local checks](CONTRIBUTING.md#local-checks) · [Earlier workflow](docs/validation/3.0-beta.1-workflow.md) |

## Qualification status

[Run 301 and the ext4 trials](docs/validation/3.0-beta.1-power-and-refresh.md)
at `2a34b71` include a Windows read queue failure and recovery after two
abrupt stops. Repeat on the amended UI with three overlapping refreshes.
Check paging and late history responses without extending deadlines.

The [small Linux guest and one-bay trials](docs/validation/3.0-beta.1-small-hosts.md)
at `2307165` include the 64 MiB failures, the separate 96 MiB outcomes and
an intermittent missed review heading. Repeat with the current ZIP and
retain both operator observations and machine results.

The [Linux rehearsal at 8f403cc](docs/validation/3.0-beta.1-remount.md)
includes process competition, four million-file trees, copy interruption,
recovery with the wrong drive and automated screen-reader output. Repeat
on the current checkout. Check that the spoken result distinguishes a
selection from the full plan and that changing a destination during review
cannot present an old proposal.

[Run 295](https://github.com/Julesc013/archivist/actions/runs/52152695287)
at `b36aafa90f9272a77f3b64d6944e9fb5b8c58011` passed the 43 development
jobs including release assembly. Two Apple Silicon jobs required a retry.
The rehearsal receipt lists 19 native results and four browser workflows.
The portable ZIP has SHA-256
`13c3b4d788df90944cfadf810599edfde9f0bad37baa112658ccb38b07cb827c`.
Publication and download verification were skipped on dev. Repeat on the
new interface, including focus after navigating back to the archive list.
Record actual speech and touch on the extracted ZIP separately.

[Run 290](https://github.com/Julesc013/archivist/actions/runs/51978001451)
passed on `45756a323de09416fd92884e532e212a5374302f`. [Run 291 and the
Linux copy rehearsal](docs/validation/3.0-beta.1-copy-retries.md) cover
different revisions. [Run 292 and the subsequent local checks](docs/validation/3.0-beta.1-rehearsal.md)
include a reproducible desktop reservation race, the source folder fix
and new two-copy recovery evidence. Run the complete workflow on the
replacement revision. Keep the original cold cancellation deadline.

The [next preflight](https://github.com/Julesc013/archivist/actions/runs/52133108133)
on `7b93ebb` predates the pipe changes. Its local Linux ZIP ran out of
address space verifying a 12 MiB mixed stream under a 64,000,000-byte
process limit. A Zstandard sample also failed to start a worker. Repeat
the [encoder and independent reader trial](docs/guides/qualification.md#constrained-encoder-and-reader-on-linux)
on the replacement ZIP and retain both original failures. Keep this
process limit separate from the minimum physical RAM question.

[Run 294](https://github.com/Julesc013/archivist/actions/runs/52142696437)
on `54583e2` passed the 42 jobs before release assembly. Assembly still
expected the former name of the missing PAR2 sidecar observation. The
browser now also inspects the stored copy. The matching release check
and an early comparison against the browser script must pass on the next
revision. Retain the real parity-loss exercise and all four browser reports.

The extracted Linux ZIP at that revision passed 64 combined encoder,
copy and recovery cases on Python 3.8.20 and 3.12.16 with per-process
ceilings from 64,000,000 to 1,000,000,000,000 bytes. CPU affinity ranged
from one to nine CPUs. The largest ceilings exceeded available memory.
Keep the [full command](docs/guides/qualification.md#constrained-encoder-and-reader-on-linux)
with the evidence for the next candidate. No physical-media result is implied.

1. Run the entire native workflow on the exact new commit. Account for
   every skipped test and unavailable runner. Preserve all nine ordinary
   handoffs, mixed recovery cases and project replays. Check the extracted
   ZIP, TAR.GZ, wheel and source distribution through installation,
   interruption, update, rollback and independent recovery.
2. Repeat the [guided workflow](docs/guides/multiple-staging-disks.md).
   Use an offline edit, pinned archive, two staging roots, shared space,
   interruption after publication and independent recovery of every group.
   Change a marker at the same path. Check one subset, two complete copies
   and an older page. Verify that a degraded check is visible after restart.
   Include the [one-bay route](docs/guides/replicas-and-health.md).
3. Repeat the [four million-file layouts](docs/guides/qualification.md#one-million-filesystem-entries)
   on hosts with suitable space. Record the indexes retained and scratch
   cleanup. Keep the reader length probes separate from sustained I/O.
4. Collect [operator evidence](docs/plans/3.0/Beta1.md) on the actual ZIP.
   Resolve the remaining work below. Publish only after software acceptance,
   then check the downloads. Keep physical qualification before RC 1.

### Earlier runs

[Run 289](https://github.com/Julesc013/archivist/actions/runs/51969533186)
on `10b7165` passed 39 jobs, including both previously failing Intel Mac
checks and all three cross-host recovery jobs. The nine portable handoffs
each matched 120 files after accepting 244 metadata differences in regenerated
inputs. [Firefox](https://github.com/Julesc013/archivist/actions/runs/51969533186/job/160681313406)
reported a page crash while reading the batch destination options. Its cause
is unconfirmed. Apple Silicon core and native filesystem jobs were cancelled
before starting. Release rehearsal did not run. Repeat the full matrix with
the individual destination assertions and the [RAM cleanup change](docs/validation/3.0-beta.1-memory.md).

[Run 288](https://github.com/Julesc013/archivist/actions/runs/51960238827)
passed the instrumented retirement case, all three portable launchers and
the extended Linux software scale checks. Two Intel Mac job tests timed
out and three Apple Silicon jobs never started. Keep the [failure details
and numbered Linux rehearsal](docs/validation/3.0-beta.1-numbered-rehearsal.md)
separate from the next native run.

Run the [candidate checks](docs/plans/3.0/Beta1.md) on a fresh checkout.
Retain the [Linux rehearsal](docs/validation/3.0-alpha-release-checks.md)
as a control. Repeat all nine editable project replays alongside the plan
and archive handoffs. Record actual reader and touch observations separately.
Keep publication and the post-download verification open.

[Run 287](https://github.com/Julesc013/archivist/actions/runs/51951388196)
on `754a33c` passed all three native portable launches and the corrected
source-protection check. The Intel macOS Python 3.14 retirement test
[timed out](docs/validation/3.0-alpha-queues-and-reports.md#native-retirement-interruption).
Repeat the instrumented check and the complete workflow before relying
on any candidate. The local [million-file run](docs/validation/3.0-alpha-queues-and-reports.md)
and [20,000,001-row catalogue](docs/validation/3.0-alpha-reattachment.md)
have distinct input types. The workflow requires both.

[Run 286](https://github.com/Julesc013/archivist/actions/runs/51943789842)
on `0e29814` failed source protection qualification and Windows first use.
Two macOS ARM jobs were cancelled without a runner. Repeat both and
[the failing checks](docs/validation/3.0-alpha-reporting-and-restore.md#qualification-failures)
on the corrected source and its distributed files. The new desktop
check also requires the same ZIP on Linux, Windows and macOS.

[Run 285](https://github.com/Julesc013/archivist/actions/runs/51932447104)
passed 42 required jobs on `303fdf2` after an unassigned macOS ARM job
was retried. Earlier green development runs were
[281](https://github.com/Julesc013/archivist/actions/runs/51899973640),
[282](https://github.com/Julesc013/archivist/actions/runs/51906461020),
[283](https://github.com/Julesc013/archivist/actions/runs/51913571631)
and [284](https://github.com/Julesc013/archivist/actions/runs/51921033293).
Development skips publication and download checks. Record all
[software gates](docs/plans/3.0/Delivery.md#decision-gates), skips and
the same-run release receipt on the exact candidate.

## Remaining Beta 1 software

Bring later work into this beta when it is ready. Review changes against the [cumulative roadmap](ROADMAP.md), including deferred verification, repeated media turns, snapshots, segmentation and recovery without a workspace. Physical testing follows the complete beta series.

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
