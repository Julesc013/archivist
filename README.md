# Archivist

**2.4.2 — inspect operations, preserve copied intent and protect source media.**

**Operation details** shows effective inputs, storage roles, possible effects,
the procedure and a supported CLI invocation before work starts. Describing or
copying an action performs no new operational I/O and grants no permission.
The CLI and browser share the same application operations. Jobs retain bounded
observations of actual execution, separately from the planned procedure.

Explicit source-media assignments extend recorded-source folder protection to
the observed volume and backing storage, including separation from the control
workspace and scratch. Unknown required separation refuses. Current workspace
and operation approvals, verified recovery, native metadata, archive duplication
and offline catalogues remain part of the workflow.

Read the [operation-details guide](docs/guides/operation-details.md),
[accepted plan](docs/plans/2.4/operation-transparency-2.4.2.md) and
[development ledger](docs/validation/2.4.2-development.md). The
[qualification record](docs/validation/README.md) identifies exact-source evidence;
a development checkout is not qualified merely by its version. Existing sealed
archive readers and earlier published releases remain valid under their recorded
interfaces.

[Repository](https://github.com/Julesc013/archivist) · [Releases](https://github.com/Julesc013/archivist/releases) · [Changelog](CHANGELOG.md) · [TODO](TODO.md) · [Roadmap](ROADMAP.md)

Archivist inventories directory trees, keeps related folders together where
limits permit, plans their placement on finite media, builds ordinary PAX TAR
archives, and verifies copies. Each archive set carries the information and
reader needed to recover without the original disks or application workspace.
The same operations serve a command-line interface and a local browser interface.

The [validation record](docs/validation/README.md) identifies the actual tested
interpreters, operating systems, browsers and artifacts. A successful disk test
does not qualify tape hardware. Mounted LTFS and the new Linux native-tape adapter
are explicitly experimental. Native-device model tests do not qualify a physical
drive, HBA or cartridge. Robotics and optical burning remain outside this release.

## Write permission starts denied

Choose one local **control workspace** for inventory, plans, locks, jobs and
application scratch. The GUI starts before opening that workspace: select
**Review workspace permission**, inspect the path and storage identity, then
**Approve control workspace**. Review itself creates no database or job journal.
Editing the path invalidates the review. Scanning and planning require this
control permission because they record evidence; they still read source files
without granting those files writable status.

Assign each staging, replica, restore, export, import or tape-write target
manually. Its operation review shows the exact writable path, role, observed
identity and owned partial/probe locations. Only approval activates that scope.
Registration writes a medium marker and therefore has its own review; a saved
registration, job or label never permanently unlocks a disk. Recorded source
roots remain protected even when disconnected. File permission covers that
file, directory permission covers its reviewed subtree, and native tape-write
permission covers the selected character device rather than other devices.

Cleanup of a separately created, Archivist-owned filesystem snapshot requires
its own explicit removal review. That operation can remove only the verified
derived snapshot; its original source remains protected.

Permission expires with the operation. Obtain a new review for continuation,
retry or a changed location. Creating a previously missing root changes the
next review's identity; do not cache the original approval for later calls.
Within the active operation, the created root is pinned so replacing it cannot
inherit the grant. The selected control workspace is retained only for the
approved process/session, without authorizing a different path or replacement.

**This is an application boundary, not an OS or hardware write lock.** Archivist
does not remount sources, clear read-only flags or prevent another program from
writing. Host access-time/journal updates can occur during reads of a writable
mount. For media that must remain physically unchanged, prepare an appropriate
read-only mount or independent hardware write blocker before scanning; use
cartridge write protection for tape read/capture work. Unknown protection facts
stay unknown. See the [write-authority contract](docs/specs/22-write-authority.md)
and [operator workflow](docs/guides/operator.md).

### Protect the source's observed storage

Before approving a new workspace, expand **Preserve source media before opening
the workspace** and enter the original source directories, one per line. On the
CLI, repeat `--protect-source PATH` before the command. The control workspace and
every writable role must be separate from those observed source volumes and
backing devices. A sibling folder or another partition on the same observed disk
does not establish separation.

Existing workspaces retain their recorded-source folder protection; whole-media
assignments are explicit. Use **Settings → Preserve source media** or
`source-media show` / `source-media set` to review and change the versioned policy.
Removing an assignment needs a separate current review. Unknown topology remains
unknown, and saved assignments cannot silently disappear after an interrupted
policy write. See the [operator instructions](docs/guides/operator.md#preserve-source-media-explicitly)
for commands, transition behavior and native observation limits.

### Inspect, copy and compare operations

Open **Operation details** beside an action or within its form. Copy the complete
Archivist invocation for local use, or choose the redacted summary/structured
details for sharing. Commands freeze supported effective values and paths; they
contain no approval token or automatic `--yes`. Missing inputs, unresolved
selections, unsafe shell text and unobserved configurable settings disable
executable copying. A later invocation still requires current review.

```sh
python3 archivist.py --workspace /control/evidence explain verify \
  --arguments-json '{"bundle":"/archives/checked-set"}' --json
```

This example describes verification without opening the workspace or archive.
**Jobs → Details and events** shows the observed outcome and bounded native launch
records. Those observations identify what was retained; they are not a complete
system-call transcript or physical-media qualification.

## What changes in 2.4

| Workflow | Implemented behavior | Operating boundary |
|---|---|---|
| Recovery assurance | Reread ordinary and native destination bytes before verified publication; check target names, component/path limits and private working paths | Known incompatibilities refuse in review; native probes and full destination readback remain required. Existing archives keep their sealed readers |
| Apple and Windows preservation | Explicit `apple-forks-v1` and `windows-ads-v1` profiles with bounded streamed objects and native, portable or deliberate-discard recovery policies | Selected metadata only; no complete filesystem image, ACL/ownership, EFS key or allocation-layout preservation |
| Filesystem roles and capacity | Native Apple/Windows/Linux fixtures, source/DB/staging/replica/restore role checks, APFS/ZFS shared-pool accounting and explicit unknowns | Support is tied to the actual host, driver, role, profile and evidence; specialist and physical-hardware cells remain separate |
| Archive duplication and migration | Immutable multi-target manifests, per-target readback, durable partial success and fresh verification before reuse | Sequential execution; byte-preserving package migration retains source archives |
| External and offline catalogues | Fully verify and adopt existing sets without original workspace/plan records; page cached package/object evidence while media are offline | Cached records do not prove current media availability or replace full readback |
| Operator control and progress | Stable Jobs controls/focus, chunk hashing progress, separate target/package/byte counts, bounded status reads, stop requests and uncertain-request reconciliation | A live coordinator does not prove bytes are moving; blocked kernel I/O has no promised shutdown deadline |
| Workspace maintenance | Review, publish and independently verify bounded private progress-history exports before compaction | Job intent, outcomes, errors and recovery evidence remain; reusable SQLite pages do not imply a smaller database file |
| Measured scaling | Disk-spilled traversal frontier, bounded pages/selections and repeated real wide/deep/hashed scan qualification | Fixed-fixture envelopes and the separate million-record catalogue test are not universal disk or tape throughput promises |

Read the [filesystem support matrix](docs/guides/filesystem-support.md),
[native metadata guide](docs/guides/native-metadata.md),
[archive duplication/migration guide](docs/guides/archive-fleet.md), and
[progress-history maintenance guide](docs/guides/progress-history-maintenance.md).
The [2.4 acceptance map](docs/validation/2.4-acceptance.md) connects the accepted
plan to implemented contracts, tests and explicit deferred scope.

## Multi-disk workflows retained from 2.3

| Workflow | Implemented behavior | Operating boundary |
|---|---|---|
| One or many sources and staging disks | Explicit disk pools, durable placement reservations, verified artifact locations and measured allocation across partial sets | Complete packages stay on one staging member; paths sharing a filesystem share capacity |
| Long operations | Persistent jobs, attempts, phase/byte progress, pause, cancel, inspect and reviewed retry through CLI or GUI | One local coordinator; blocked kernel I/O has no promised shutdown deadline |
| Settings and acquisition | One typed settings service with atomic Save/Cancel, revisions, effective defaults, rescan and observation comparison | Filesystem traversal is the default; Everything is opt-in and index freshness is not presumed |
| Removable media | Stable recorded volume identity, attachment history, explicit mixed-capacity and drive/recording compatibility reviews | Identity observations and nominal compatibility do not establish hardware reliability |
| Collection recovery | An owned restore session can accumulate checked packages from separately attached archive sets | Final output is published only after the selected coverage is complete |
| Sequential transport | Complete archive groups in independently readable transport images; explicit Linux native write/capture controls | Manual selected device; native model evidence only; no automatic erase, append or uncertain replay |
| Staging retention | Explicit retire to quarantine, undo, and separately reviewed reclaim after fresh qualifying replica readback | Retained staging remains the default; reclaim is irreversible and requires an operator-specified copy policy |

Read [multiple staging disks](docs/guides/multiple-staging-disks.md),
[durable jobs](docs/guides/durable-jobs.md), [settings](docs/guides/settings.md),
[collection recovery](docs/guides/collection-recovery.md),
[sequential transport](docs/guides/sequential-transport.md) and
[staging retention](docs/guides/staging-retirement.md). The release also includes
an offline screenshot tutorial generated from its exact-source Chromium run;
its provenance and image hashes are retained with the qualification evidence.

Existing schema-1/2/3 workspaces receive verified pre-migration backups before the
schema-4 migration. Older applications refuse the new workspace schema. Existing
sealed archive helpers remain unchanged; use a checked evidence export/import for
transfer and keep the pre-upgrade backup if older workspace tooling is required.

## Start with source disks and retained staging

Use the [multi-disk to tape guide](docs/guides/multi-disk-to-tape.md) together
with the [filesystem support matrix](docs/guides/filesystem-support.md) for the
actual host and storage roles. Readable mounted ordinary files are the source
contract; selected native metadata requires its explicit preservation profile.
An unknown filesystem is reported as unknown, not guessed from a drive letter.

```sh
python3 archivist.py inspect-storage /path/to/source --role source
python3 archivist.py inspect-storage /path/to/staging --role staging
python3 archivist.py media-profiles
```

These commands do not create a workspace or write test files. Fresh build/copy/
restore reviews include actual mount facts and known file-size limits. After
approval, disk operations first exercise exclusive creation, flush, readback and
no-replace publication in a small owned directory, then remove it. A passing
exercise is evidence about current API behavior, not a power-loss guarantee.

In the GUI, select source disks explicitly in **Build scope**. Continue an
existing build using its recorded preservation/parity choices; disconnected
unselected sources do not block the selected build. Completed packages remain
on staging. A measured media allocation can hand its exact package selection
to Copy; final destination review remains required.

If a staging disk is moved or remounted with a changed identity, use **Reconnect
staging** or `build-rebind BUILD_ID --path PATH`. This is a separate reviewed
operation: it reads back the existing sealed set before recording the new
location, preserves committed archive bytes and invalidates earlier approvals.
Ordinary Continue does not silently adopt a replacement at the old path.

For a Linux tower, an explicitly selected SAS or Fibre Channel tape drive needs
its compatible HBA, cable, firmware and kernel driver. The experimental native
adapter uses Linux `st` devices such as `/dev/nst0`; the separate mounted-LTFS
adapter requires a supported LTFS stack and an already mounted filesystem.
Neither an HBA's presence nor CI establishes physical hardware qualification.

A Windows laptop can scan ordinary mounted files, plan, build disk archives and
verify recovery. A checked workspace export transfers evidence, not Linux source
paths or execution approval: reobserve or explicitly rebind attached sources on
the tower before building. Complete sealed sets can be moved intact and verified
on Linux before tape copy. Native Windows/macOS tape is not implemented. Consult
[platform compatibility](docs/guides/compatibility.md#media-scope) for the actual
OS/driver and qualification boundaries.

LTO-7's preset is **6,000,000,000,000 bytes native**, before reserve and filesystem
overhead. It does not assume advertised compressed capacity. Archivist does not
format a tape or turn a device path into a mounted filesystem. Mounted-LTFS
publication remains experimental and Linux-only.

## Features retained from 2.1

The bounded work previously scheduled across 2.1–2.6 was consolidated in 2.1
and is retained in 2.4. Each extension has a specific scope; the [qualification record](docs/validation/README.md)
separates implementation tests from completed native and hardware exercises.

| Capability | Available behavior | Boundary |
|---|---|---|
| Plan review | Bounded JSON/offline HTML export, media selections and recovery command arguments | No source-payload read; page and truncation are explicit |
| Compression forecasts | Verified build history matched by codec, level, preservation profile and data basis | Advisory range; conservative capacity checks remain authoritative |
| Duplicate report | SHA-256 groups from scan hashes or sealed manifests, with hash-coverage counts | No deletion, changed membership or cross-package dependency |
| Recovery search | Subtree, type, size and package filters, selected-package totals and codec checks | Extraction still selects whole packages |
| Replica history | Reverification events tied to replica, medium marker and current mounted path | An operator's remount note does not itself prove cartridge reload |
| Device observations | Explicit bounded `smartctl`/`sg_logs` queries with raw evidence | No automatic discovery or TapeAlert reads; no reliability prediction |
| Frozen sources | Owned read-only Linux Btrfs subvolume snapshots | Linux x86-64, kernel 5.7+; one subvolume, nested subvolumes rejected |
| Extended metadata | Opt-in bounded POSIX `user.*` xattrs, checked during build and restore | ACLs, ADS, ownership and other xattr namespaces remain outside the profile |
| Parity | Optional PAR2 sidecars protecting each encoded payload and member manifest | Consumes space; separate copies and content verification still matter |
| Mounted LTFS | Exclusive creation, checked retry prefixes and a final bound commit record | Linux, explicit experimental opt-in; physical qualification remains separate |

See [review and calibration](docs/guides/review-and-calibration.md),
[snapshots, metadata and parity](docs/guides/extensions.md), and
[replica verification and device observations](docs/guides/replicas-and-health.md).

## Start from an extracted release or checkout

Keep `archivist.py`, `source/` and `launchers/` together. No editable installation
or third-party Python runtime package is required.

| Requirement | Purpose |
|---|---|
| Python 3.8 or newer, including its standard-library modules | Application and standalone reader |
| SQLite 3.31.0 or newer linked to the application's Python | Working evidence, verified safety settings, backup and UPSERT |
| A capable browser | Optional local GUI; the CLI works independently |
| `zstd` executable | Only for Zstandard encoding/decoding; plain TAR and gzip use Python |
| Optional `par2`, Btrfs tools, `smartctl` or `sg_logs` | Only for the explicitly selected extension |

Choose a maintained Python release when available. Compatibility with an older
interpreter does not renew its upstream security support; see the
[Python release status](https://devguide.python.org/versions/). SQLite is checked
independently of the Python version. The diagnostics command works before a
workspace is created and explains unavailable capabilities.

```sh
python3 archivist.py --help
python3 archivist.py doctor
python3 archivist.py --workspace ./evidence gui
```

On Windows, use `py -3` instead of `python3`, or open `launchers/GUI.cmd`.
`launchers/CLI.cmd` opens a guided command prompt. Linux launchers are
`launchers/GUI.sh` and `launchers/CLI.sh`; macOS uses the corresponding `.command`
files. Launchers locate the extracted application independently of the caller's
working directory. Unix launchers accept `ARCHIVIST_PYTHON` to select an interpreter.

An installed wheel provides the `archivist` command. Its distribution metadata
name is `archivist-archive`; the repository name is not a claim that an unrelated
package named `archivist` on a public registry belongs to this project.

## Four stages

| Stage | What you do | Evidence retained |
|---|---|---|
| Sources | Scan/rescan roots or explicitly use Everything; compare observations, exclusions and errors | Immutable observations, stable source identity, counts and issue ledger |
| Plan | Review grouping reasons, change encoding, move/merge members, compare or revert revisions | Immutable memberships, policy, lineage and fingerprint |
| Archive | Review one staging root or a disk pool, build and read back, then copy complete groups to selected media | Reservations, receipts, hashes, durable attempts and replica identity |
| Recover | Search manifests, verify, or continue a collection restore across separately attached sets | Explicit coverage, retained interruption state and verified final publication |

The GUI starts with a small compatibility loader. Its full interface targets
ES2017 and the required browser APIs; missing features or a failed script leave
readable guidance instead of an empty page. Native dialogs are optional, and
basic layout/focus styles remain available without newer CSS features. Feature
detection is not proof that an old browser version has been qualified. The
[compatibility guide](docs/guides/compatibility.md) describes the boundaries.

Closing a browser tab leaves the local service and active job running. Use
**File → Quit service** after work has finished or cancellation has completed.
The server binds to `127.0.0.1`, validates its session token and request origin,
and serves an explicit set of local assets. It needs no cloud account.

## Command-line workflow

Use existing `./data` as the source. Keep the evidence workspace, retained staging,
replica destination and restore output outside that source. Replace
`SNAPSHOT_ID`, `PLAN_ID` and `DESTINATION_ID` with the IDs returned by preceding
commands; they are literal placeholders below.

```sh
python3 archivist.py --workspace ./evidence scan ./data --backend filesystem --hash-files
python3 archivist.py --workspace ./evidence plan SNAPSHOT_ID --codec gzip
python3 archivist.py --workspace ./evidence packages PLAN_ID
python3 archivist.py --workspace ./evidence review PLAN_ID --output ./plan-review.html --format html
python3 archivist.py --workspace ./evidence build PLAN_ID --output ./staging/archive-set
python3 archivist.py --workspace ./evidence dest ./replica-disk --label "Copy A"
python3 archivist.py --workspace ./evidence copy ./staging/archive-set --destination DESTINATION_ID
python3 archivist.py --workspace ./evidence verify ./staging/archive-set
python3 archivist.py --workspace ./evidence find ./staging/archive-set Photos
python3 archivist.py --workspace ./evidence restore ./staging/archive-set --output ./restored-data
```

Each process first requires approval to open the chosen control workspace.
Destination registration, output exports, builds, copies, imports and restores
also require their current operation reviews. For unattended runs, add `--yes`
after deciding every path and selection; it approves those current reviews and
does not disable identity, overlap or read-only checks. An unattended command
without approval refuses before opening the workspace for writes.
`--quiet --json` produces machine-readable results. Global options work before
or after the subcommand. Handled operational failures use JSON on stderr and
exit 2. Argument-parser errors use ordinary text; interruption exits 130.
See the [operator guide](docs/guides/operator.md) and [operation contract](docs/specs/06-operations.md).

Filesystem traversal is the default on every OS. Everything requires an explicit
saved or per-job choice; finding `es.exe` does not enable it. This intentionally
changes 2.2's omitted-backend behavior on Windows. Existing explicit backend
flags and immutable observations retain their meaning. Use `settings show` to
review defaults and `settings check everything --root PATH` for bounded readiness
evidence. An IPC reply does not prove index coverage or freshness. Frozen EFU
import works without the live Windows service. See [Settings](docs/guides/settings.md).

## Media planning and capacity

Allocation uses deterministic first-fit decreasing groups. Each payload is
placed with its source's required directory-metadata packages. Metadata is
counted once within one medium and charged again when another medium needs a
physical copy. A group that cannot fit remains unallocated. Every medium's
`packages` list is a concrete copy selection, with replication costs disclosed.
This is a heuristic, with no claim of global packing optimality.

Measured planning counts payloads, manifests, receipts, the recovery kit and
metadata headroom. Unbuilt packages use labelled estimates; unbuilt PAR2 is excluded because parity
is a separate build option. Its build preflight budgets the requested redundancy,
and measured post-build allocation includes actual sidecars. Predicted software
or hardware compression does not authorize a copy. Copy preflight rechecks
actual free space, reserve, configured capacity and individual file limits.
Checked bytes from an interrupted copy receive appropriate retry credit;
orphaned or conflicting files do not become free space.

Staging retains completed packages. It is not a rolling one-package buffer.
Explicit retention can quarantine a whole owned set and later reclaim it only
under a selected minimum-copy policy. Two directories on one observed filesystem
do not count as independent copies. Quarantine alone frees no space; reclaim
cannot be undone. No retention operation deletes source files.
The [capacity contract](docs/specs/05-capacity-and-planning.md) explains units,
estimates and the distinction between file lengths and physical media occupancy.
Mounted Linux LTFS requires explicit opt-in and its own
[hardware qualification](docs/guides/ltfs-qualification.md).

## Independent recovery

Every newly built set includes `ARCHIVE.json`, `ARCHIVE.html`, `SHA256SUMS`,
`README.txt`, `RESTORE.py`, package receipts, compressed JSONL member manifests,
and `.tar`, `.tar.gz` or `.tar.zst` payloads. Open the HTML catalogue offline.
For a helper shipped with 2.4.1 or 2.4.2, select an existing local scratch directory
separate from the archive and output, then run from the archive-set directory:

```sh
python3 RESTORE.py . --scratch /local/recovery-scratch --yes
python3 RESTORE.py . --to /restore/new-directory --scratch /local/recovery-scratch --yes
python3 RESTORE.py . --to /restore/another-new-directory --permissions --scratch /local/recovery-scratch --yes
```

Verification also writes temporary indexes in the selected scratch directory.
Scratch cannot contain the archive/output or be inside either one. `--yes`
explicitly approves the chosen scratch and any new restore output for this
invocation; omit it for an interactive review requiring `YES`. Application-led
verification uses its approved control workspace as scratch. Transport extraction
and native capture helpers similarly require explicit output approval.

Older sets keep their original sealed helpers and command interfaces. Use their
`--help` and recorded recovery instructions; do not replace a sealed reader to
add newer flags. Programmatic clients must also provide the current workspace
and operation approval values described in the [contract](docs/specs/22-write-authority.md).

The reader uses Python 3.8+ standard-library modules, including `sqlite3` for a
temporary path index; it does not open the original evidence database. Zstandard
payloads additionally require `zstd`. No application installation is required.
Standalone recovery does not use the application's SQLite 3.31 feature set.

Payload packages are independently decodable. Full preservation of a source's
recorded directory metadata additionally requires its directory-only packages.
Search proposes the available dependency closure and reports missing or unknown
metadata. Explicit `--package` options remain exact selections. Searching does
not verify payload contents, and restoring a package can extract more than the
files that matched the search.

The baseline preserves ordinary file bytes, source-namespaced paths, empty
directories, recorded modification times and ordinary modes where supported.
Modes are applied only with `--permissions`. The baseline does not preserve
xattrs. The optional `posix-user-xattrs-v1` profile adds `user.*` xattrs; restore
requires the relevant host capability or explicit `--discard-xattrs` acceptance.
Neither profile preserves ACLs, ADS, EFS, hard-link relationships, sparse
allocation or a complete filesystem image. Ordinary live reads are checked per
file; point-in-time source consistency requires an explicitly managed snapshot.
Checksums establish consistency with the supplied catalogue, not authenticity
against coordinated replacement of the catalogue and seals.

## Maintenance and evidence

Implementation lives directly in `source/`, mapped to the unique `archivist`
Python namespace. CLI and HTTP use shared application operations. Recovery has
one independently executable source; a valid sealed helper from an existing set
is preserved rather than silently upgraded and resealed.

- [Specifications](docs/specs/README.md): preservation, formats, safety, capacity and operations.
- [Architecture](docs/architecture/README.md): module responsibilities and transaction boundaries.
- [Contributing](CONTRIBUTING.md): tests, build checks and release gates.
- [Security](SECURITY.md): threat model, safe failure and reporting.
- [TODO](TODO.md) and [roadmap](ROADMAP.md): delivered code, remaining qualification and small future releases.

Archivist descends from the supplied `ArchivePlanner_v20.0.0-eval.1.zip`.
Its original name, checksum and baseline evidence are retained in the
[transition record](docs/architecture/v20-transition.md). Existing `AP20*/1`
identifiers, `.ap20` evidence bundles and schema 1 remain recognizable. Default
archive sets retain format 1. Sets requiring xattrs, parity or the mounted-LTFS
commit protocol declare format 2 and exact required features; readers fail closed
when those features are unavailable. Software and on-media versions are distinct.
[Import into a new workspace](docs/guides/migration.md); imported sources need
explicit binding and imported destinations start disabled. The original MIT
copyright notice remains intact.
