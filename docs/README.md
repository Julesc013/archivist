# Archivist documentation

Start with the [project landing page](../README.md) and the [quickstart](guides/quickstart.md).
This is the navigation index for the maintained guides and contracts. Release
history belongs in the [changelog](../CHANGELOG.md); actual qualification belongs
in the [validation index](validation/README.md), not in a feature description.

## Start and operate

| Task | Guide |
|---|---|
| Install or run; create, copy and recover a small archive | [Quickstart](guides/quickstart.md) |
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
- [Current overhaul plan](plans/3.0/README.md) — the
  [master report](plans/3.0/Archivist-3.0-Master-Report.md),
  [release plans](plans/3.0/Release-Plans.md),
  [decisions](plans/3.0/Decisions.md) and
  [current work packages](plans/3.0/annexes/15-release-backlog.csv).
- [Contributing](../CONTRIBUTING.md), [security](../SECURITY.md),
  [third-party notices](../THIRD-PARTY.md) and [license](../LICENSE).

## Project status

- [Releases and downloadable assets](https://github.com/Julesc013/archivist/releases)
- [Changelog](../CHANGELOG.md): delivered changes by product version.
- [TODO](../TODO.md): active-work navigation, historical acceptance IDs and qualification limits.
- [Roadmap](../ROADMAP.md): scope and sequencing of future work.

The current release direction is final V2 polish in **2.4.3**, no public **2.5**
by default, and a deliberately breaking **3.0** overhaul. Transition work belongs
in 3.0 unless a documented exception justifies a separate release. The 69 current
work packages remain OPEN; earlier 2.4.4/2.4.5 sequencing is superseded. Maintained
operator guides and V2 specifications continue to describe the current application.
Future designs do not change the installed commands, runtime or AP20 contracts.

An implemented feature, a configured CI job, a passing release receipt and
physical-hardware qualification are different assertions. Use the exact receipt
for a released artifact, and do not infer coverage from a version number alone.
