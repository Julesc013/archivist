# Archivist documentation

Start with the [project landing page](../README.md) and the [quickstart](guides/quickstart.md).
This is the navigation index for the maintained guides and contracts. Release
history belongs in the [changelog](../CHANGELOG.md); actual qualification belongs
in the [validation index](validation/README.md), not in a feature description.

## Start and operate

| Task | Guide |
|---|---|
| Install or run; create, copy and recover a small archive | [Quickstart](guides/quickstart.md) |
| Review the RC1 field failures and plan RC2 | [Field replay](validation/rc1-field-replay.md) · [RC2 decision](plans/2.5/rc2-reset.md) · [Interaction design](plans/2.5/rc2-workflow.md) |
| Rehearse a suspect USB source, SAS stage and SAS or FC LTFS replica | [RC2 workshop plan](plans/2.5/rc2-workshop.md) |
| Prepare storage, approve writes and work through the four stages | [Operator workflow](guides/operator.md) |
| Inspect effective arguments, effects, commands and job evidence | [Operation details](guides/operation-details.md) |
| Choose Python, SQLite, browser, OS and media | [Compatibility](guides/compatibility.md), [filesystem support](guides/filesystem-support.md) |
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
- [Accepted development plans](plans/) — versioned design and review material;
  [project history](history/) and [naming](NAMING.md) are historical context.
- [Current 2.x delivery plan](plans/2.4/compatible-2x-delivery-plan.md) — [active work](plans/2.4/compatible-2x-backlog.csv) and [parent-task disposition](plans/2.4/compatible-2x-trace.csv).
- [Deferred 3.0 design](plans/3.0/README.md) — the
  [master report](plans/3.0/Archivist-3.0-Master-Report.md),
  [release plans](plans/3.0/Release-Plans.md),
  [decisions](plans/3.0/Decisions.md) and
  [original design work packages](plans/3.0/annexes/15-release-backlog.csv).
- [Contributing](../CONTRIBUTING.md), [security](../SECURITY.md),
  [third-party notices](../THIRD-PARTY.md) and [license](../LICENSE).

## Project status

- [Releases and downloadable assets](https://github.com/Julesc013/archivist/releases)
- [Changelog](../CHANGELOG.md): delivered changes by product version.
- [TODO](../TODO.md): active-work navigation, historical acceptance IDs and qualification limits.
- [Roadmap](../ROADMAP.md): scope and sequencing of future work.

The current direction is compatible **2.4.3** stabilization and focused **2.5.0**
export/file-execution/handoff additions, with further maintenance driven by use.
Breaking **3.0** implementation is deferred; its design remains available. The
[24-package ledger](plans/2.4/compatible-2x-backlog.csv) records current implementation and qualification states.
The [2.5.0 implementation handoff](plans/2.4/2.5.0-execution-handoff.md) remains proposed. Maintained guides/specifications describe the
current application, while proposed new commands remain explicitly labelled.
Planning does not change the AP20 format or published artifacts.

An implemented feature, a configured CI job, a passing release receipt and
physical-hardware qualification are different assertions. Use the exact receipt
for a released artifact, and do not infer coverage from a version number alone.

- [Portable plan handoff, execution files and manual sealed copy](guides/portable-handoff.md) — compatible 2.5 operator guide.
