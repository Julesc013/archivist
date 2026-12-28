# Archivist documentation

Start with the [project landing page](../README.md) and the [quickstart](guides/quickstart.md).
This is the navigation index for the maintained guides and contracts. Release
history belongs in the [changelog](../CHANGELOG.md); actual qualification belongs
in the [validation index](validation/README.md), not in a feature description.

## Start and operate

| Task | Guide |
|---|---|
| Estimate CPU, memory and storage | [System requirements](guides/system-requirements.md) |
| Install or run; create, copy and recover a small archive | [Quickstart](guides/quickstart.md) · [Installation and rollback](guides/installation.md) |
| Choose scan data, estimate space and time, review observed costs | [Index choices and forecasts](guides/scan-options.md) |
| Follow development | [Beta 2 work order](plans/3.0/Beta2.md) · [Release candidate criteria](plans/3.0/RC1.md) |
| Check 3.0 Beta 1 | [Candidate and operator checks](plans/3.0/Beta1.md) · [Start here](plans/3.0/Implementation.md) · [Design reference](../review/workbench/README.md) · [Foundation](plans/3.0/Foundation.md) · [Delivery](plans/3.0/Delivery.md) |
| Check current evidence | [Workshop results](validation/workshop-development.md) · [Measurements](validation/acquisition-study.md) · [Field replay](validation/rc1-field-replay.md) |
| Rehearse a suspect USB source, SAS stage and SAS or FC LTFS replica | [RC2 workshop plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.5/rc2-workshop.md) |
| Prepare storage, approve writes and work through the four stages | [Operator workflow](guides/operator.md) |
| Inspect effective arguments, effects, commands and job evidence | [Operation details](guides/operation-details.md) |
| Choose Python, SQLite, browser, OS and media | [Compatibility](guides/compatibility.md), [filesystem support](guides/filesystem-support.md) |
| Size jobs, limit memory and understand cleanup | [Automatic resource use](guides/resources.md) |
| Configure acquisition and defaults | [Settings](guides/settings.md), [Everything on Windows](guides/everything-windows.md) |
| Review grouping, capacity, compression estimates and duplicate evidence | [Review and calibration](guides/review-and-calibration.md) |
| Control long work and reconnect safely | [Durable jobs](guides/durable-jobs.md), [Jobs page](guides/jobs.md), [GUI recovery](guides/gui-recovery.md) |

## Archive, preserve and recover

| Task | Guide |
|---|---|
| Work with multiple staging disks | [Staging pools](guides/multiple-staging-disks.md) |
| Copy existing sets, migrate storage or use offline catalogues | [Archive fleet](guides/archive-fleet.md) |
| Verify replicas and collect explicit device evidence | [Replicas and health](guides/replicas-and-health.md) |
| Recover sets or a multi-set collection | [Quickstart recovery](guides/quickstart.md#independent-recovery), [collection recovery](guides/collection-recovery.md) |
| Capture supported native metadata or optional attributes, snapshots and parity | [Native metadata](guides/native-metadata.md), [extensions](guides/extensions.md) |
| First workshop archive using FAT32/exFAT/NTFS, ext4/Btrfs and tape | [Workshop first archive](guides/workshop-first-archive.md) |
| Archive from source disks through staging to tape | [Multi-disk to tape](guides/multi-disk-to-tape.md), [sequential transport](guides/sequential-transport.md), [physical LTFS qualification](guides/ltfs-qualification.md) |
| Review quarantine, undo and explicitly reclaim staging | [Staging retirement](guides/staging-retirement.md) |
| Repair a known empty legacy destination registration | [Registration repair](guides/destination-registration-repair.md) |
| Move checked workspace evidence or compact private progress history | [Migration](guides/migration.md), [history maintenance](guides/progress-history-maintenance.md) |

## Engineering and evidence

- [Architecture and module map](architecture/README.md) — source layout, shared
  operations, transactions and deliberate limits.
- [Specifications](specs/README.md) — public operations, data formats, preservation,
  capacity, safety, write authority, recovery and conditional extensions.
- [Qualification procedure](guides/qualification.md) — how to reproduce the
  bounded software fixtures and distinguish native observations from models.
- [Validation records](validation/README.md) — exact-source release receipts,
  historical development and test evidence; [source references](SOURCES.md).
- [3.0 beta campaign](plans/3.0/README.md) · [release sequence](../ROADMAP.md) · [active work](../TODO.md)
- [Earlier plans and review material](https://github.com/Julesc013/archivist/tree/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans) · [project history](history/) · [naming](NAMING.md)
- [Contributing](../CONTRIBUTING.md), [security](../SECURITY.md),
  [third-party notices](../THIRD-PARTY.md) and [license](../LICENSE).

## Project status

- [Releases and downloadable assets](https://github.com/Julesc013/archivist/releases)
- [Changelog](../CHANGELOG.md): delivered changes by product version.
- [TODO](../TODO.md): active-work navigation, historical acceptance IDs and qualification limits.
- [Roadmap](../ROADMAP.md): scope and sequencing of future work.

Keep 2.4.4 stable. The published 2.5 RC1 is on hold for promotion.
[3.0 Beta 1](plans/3.0/Beta1.md) is for disposable data. Check its
[release record](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1)
and the receipt supplied with the download.
Maintained guides and specifications describe current behaviour.
Planning changes no format, version or published artifact.

An implemented feature, a configured CI job, a passing release receipt and
physical-hardware qualification are different assertions. Use the exact receipt
for a released artifact, and do not infer coverage from a version number alone.

- [Portable plan handoff, execution files and manual sealed copy](guides/portable-handoff.md) — compatible 2.5 operator guide.
