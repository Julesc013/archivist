# Archivist release roadmap

Canonical scope for [Julesc013/archivist](https://github.com/Julesc013/archivist).
[TODO.md](TODO.md) is the active-work entry point and historical acceptance ledger;
the [2.x backlog](docs/plans/2.4/compatible-2x-backlog.csv) owns current work;
[validation](docs/validation/README.md) owns observed results.

## Current direction

**Owner revision, 6 December 2026:** continue compatible Archivist 2 now and defer
the breaking 3.0 implementation for later. The previous final-2.4.3 and default
skip-2.5 sequence is superseded. The published stabilization baseline is [v2.4.4](https://github.com/Julesc013/archivist/releases/tag/v2.4.4). 2.5.0-rc.1 remains a published prerelease.

**15 December 2026 · do not promote RC1.** The [field replay](docs/validation/rc1-field-replay.md)
requires [a compatible RC2](docs/plans/2.5/rc2-reset.md). Fix ingestion first, then
automatic small-package grouping, task navigation and the path through verified recovery.
Retain current archive and workspace contracts. Reconsider a breaking redesign only against
a demonstrated limitation. Run every mandatory gate afresh before a new release.

Read the [complete 2.x delivery plan](docs/plans/2.4/compatible-2x-delivery-plan.md),
[24 implementation packages and current status](docs/plans/2.4/compatible-2x-backlog.csv) and
[disposition of all 69 earlier parent tasks](docs/plans/2.4/compatible-2x-trace.csv).

| Release | Current recommendation | Completion boundary |
|---|---|---|
| **2.4.3** | Finite stabilization of current workflows, qualification, UI/CLI, recovery and distribution | Existing AP20/workspace/command/runtime contracts; exact-source required software gates; truthful conditional claims |
| **2.4.4** | [First-use usability correction](docs/plans/2.4/usability-2.4.4.md): coherent themes, responsive approvals, guided archival/recovery workflow and logging | Actual rendered controls and first-use data comparisons; retained software gates; no physical-media claim |
| **Further 2.4 patches** | Only as actual maintenance findings justify | No mandatory patch train or promise of defect-free perfection |
| **2.5.0** | Focused compatible public additions: operation files, complete export, protection-aware Windows-to-Linux binding and runbook | Complete requested handoff to verified staging/copy/independent recovery; hardware pilot separately evidenced |
| **Later 2.x** | Useful compatible recovery/export/acquisition/media features, scoped after first use | New functionality in an appropriate minor; maintenance corrections in patches; no temporary archive replacement |
| **3.0** | Retain future design; implement after practical 2.x learning | Structural/format/runtime retirement only through its explicit future contract and independent recovery gates |

The [2.5.0 implementation handoff](docs/plans/2.4/2.5.0-execution-handoff.md)
provides the next minor release slices. Target a controlled first-use exercise in the coming week (7–13 December 2026),
not an unverified completion promise. A Linux-first rehearsal is useful but does
not close the pre-build Windows-to-Linux handoff gate. Actual tape readiness
requires the named HBA/driver/drive/cartridge pilot, not only software fixtures.

Retain [the 3.0 dossier](docs/plans/3.0/README.md), its inventories, original UI
concept and format experiments. A narrow 2.x adaptation does not complete a whole
V3 parent task. Once real archives exist, reassess the old no-retained-data premise
before removing a recovery path. Keep published artifacts, old helpers and a
tested independent 2.x recovery route available. Historical acceptance/results
below remain tied to their original source and scope.

## 2.5.0 RC1 — candidate

See [spec 24](docs/specs/24-portable-handoff.md), the [operator runbook](docs/guides/portable-handoff.md) and [exact candidate ledger](docs/validation/2.5.0-rc.1-development.md). No automatic stable promotion. The completion campaign closes the documented contextual UI placements, exercises the GUI/CLI handoff and requires all nine native host pairs. Portable changed/offline membership and extended-profile cross-driver reconciliation remain separate future contracts; the candidate refuses rather than silently revising scope. The actual client and named physical-media pilot are still unperformed.

## 2.4.2 — published operation transparency and hardening

The [accepted plan](docs/plans/2.4/operation-transparency-2.4.2.md) is implemented as a shared,
passive explanation for current actions, frozen copyable CLI intent, accessible
Operation details, targeted layout improvements and explicit protected-source-media
policy. The [N242 acceptance map](TODO.md#242-operation-transparency-and-hardening)
and [development ledger](docs/validation/2.4.2-development.md) track actual delivery.

Capability-aware standalone recovery commands, canonical explanations, frozen
CLI invocation, interface details, storage policy and observed outcomes are
integrated. Bounded adversarial campaigns, native cross-host corpora and the
complete retained release matrix gate publication. Root/operator/specification
guidance and the generated tutorial describe those interfaces. Current approval,
no-replace, readback, historical readers and Python/SQLite/browser floors remain
part of the contract. The [published qualification record](docs/validation/v2.4.2.md)
binds the completed software gates and artifacts to the release source; the
implementation summary is not a substitute for that receipt.

This patch does not add autonomous scheduling, permanent media grants, missing
filesystem drivers, native Windows/macOS tape or physical hardware qualification.
Unknown protection or host capability stays explicit and fails closed where the
requested operation requires it. Existing published tags and assets stay immutable.

## 2.4.1 — published explicit storage write authority

The [patch plan](docs/plans/2.4/write-protection-2.4.1.md) tightens the archival
safety boundary without replacing published 2.4.0 assets or sealed archive
readers. The [N241 acceptance items](TODO.md#241-write-authority-acceptance)
and [specification](docs/specs/22-write-authority.md) govern the implementation.

The first approved resource is a deliberately chosen control workspace. Every
media-writing operation then requires its current scoped directory/file/device
review; sources remain protected, scratch stays explicitly assigned, and a
newly created or replaced root cannot inherit an old later-operation approval.
Independent readers enforce their new output/scratch consent contracts while
historical on-media helpers retain their original interfaces. Linux native
inspection/capture opens read-only and separates motion authority from payload
and filemark write authority.

Release gates must cover the exact patch source on Linux, Windows and both macOS
architectures, the full browser/operator workflows, independent readers,
native filesystems/extensions, scaling and distribution packaging. The
[patch ledger](docs/validation/2.4.1-development.md) separates development checks
from the [published receipt](https://github.com/Julesc013/archivist/releases/download/v2.4.1/release-receipt.json).
No OS-wide disk lock, physical HBA/drive qualification or universal host/driver
support is promised by an application guard.

## 2.4.0 — published reliability and interoperability

The [review package](docs/plans/2.4/archivist-2.4-review-and-plan.md) and
[N24 acceptance backlog](TODO.md#24-implementation-and-qualification)
define the implemented core and conditional extensions. The review found reproducible restored-byte
verification, queued approval/exit-status, role-preflight, progress/control and GUI
polling defects. Those corrections precede broader support claims.

The core adds shared operation/storage/progress contracts, native
APFS/HFS+ qualification, explicit names and preservation profiles, stronger
Windows/Linux qualification, sequential bulk archive duplication, external archive
cataloguing/migration, usable settings/reviews and measured performance gates.
Separate filesystem type, host/driver, role, preservation and evidence in the
published support matrix. Shared capacity is distinct from write authorization
identity and physical failure-domain independence.

LTFS index finalization and retention eligibility require explicit evidence. A
dedicated sequential sealed-staging mode, additional native hosts, APFS/VSS
snapshots and bounded parallel execution have separate conditional gates; they
are not enabled by recognizing more filesystem names. Physical tape/drive/HBA
qualification remains separate from disk images and modeled device calls.

Preserve existing archives and sealed readers. New required archive features need
versioned contracts and independent readers; an intentional incompatible public
contract requires an explicit major-version decision. The
[acceptance map](docs/validation/2.4-acceptance.md) connects each N24 requirement
to implemented behavior and its tests. The exact release receipt determines
qualification; a configured fixture or passing earlier commit is insufficient.

The core also includes bounded real-scan performance gates and reviewed private
progress-history export/compaction. Additional Linux filesystem cells retain
their actual availability, driver and cleanup result. Optional parallel-drive
scheduling, APFS/VSS snapshot creation, dedicated LTFS sealed-staging and native
specialist-host qualification remain deferred with their original acceptance
requirements. These do not become implied support through generic mounted reads.

## 2.3.0 — durable multi-disk and media workflows

The accepted [2.3 plan](docs/plans/2.3/archivist-2.3-development-plan.md) extends
the existing logical-file and independent-recovery contracts. The implementation
adds shared settings, durable local jobs, source observation comparison, stable
media attachments, staging pools, verified artifact locations, collection restore,
explicit retention and whole-group sequential transport. The GUI and CLI call
the same services; tests and release evidence travel with the implementation.

| Workstream | Delivered scope | Qualification boundary |
|---|---|---|
| Staging and identity | Multiple explicit members, shared capacity domains, immutable reservations, accepted catalogue generations and full readback before reuse | A path or UUID alone is not an independent physical failure domain |
| Durable work | Persistent intent/attempts/events, progress, pause/cancel, reconciliation and reviewed retry | One coordinator per local workspace; no parallel-drive or multi-host scheduler |
| Settings and sources | Atomic typed defaults and GUI Save/Cancel, filesystem default, opt-in Everything, rescan/diff | An index cannot prove current complete source coverage without reconciliation |
| Recovery and retention | Cross-set owned restore, final no-replace publication, explicit quarantine/undo/reclaim | No automatic eviction; reclaim is irreversible and needs current verified replicas under a stated policy |
| Media and transport | Separate drive/cartridge/recording compatibility, mixed allocations, complete-group transport images and standalone readers | Linux native tape is experimental and model-tested; kernel-emulator and physical evidence remain open |
| UI and release evidence | All workflow controls, actual multi-engine browser runs, hash-bound screenshots and offline tutorial asset | Browser automation does not establish every assistive-technology or operator experience |
| Efficiency | Equivalent indexed join ordering and reproducible 100,000-member metadata measurement without an extra index | Source scan, codec, controller and physical tape throughput need separate measurements |

The Windows omitted-backend default intentionally changes to filesystem traversal.
Explicit backend flags and saved opt-ins remain available; affected scripts must
select Everything when that provider is required. The requested 2.3 product
version retains explicit APIs and valid archive readers but does not claim that
all defaults are behaviorally identical. Workspace schema 3 has verified backups
and explicit migrations; no higher Python or SQLite minimum is introduced.

The final receipt, not a development checkpoint, establishes which exact source
passed the required release gates. No implementation claim closes the physical
Dell/LTO pilot, robotics, intra-artifact segmentation, encryption, additional
metadata profiles or snapshot adapters.

## 2.2.0 — published multi-source staging and media handoff

The immediate workflow is several mounted source disks, one large retained
staging disk, verified disk replicas and an explicit experimental Linux LTFS
destination. New operations and capability reporting make this a minor release;
the release also includes the discovered correctness repairs.

| Workstream | 2.2 implementation | Required evidence |
|---|---|---|
| Storage inspection | Read-only containing-volume/driver/read-only/capacity/name-limit facts, known FAT cap, unknowns retained | Linux parsing, native Windows volume APIs, native macOS ABI oracle and current filesystem reports |
| Safe output | Bound staging ancestor, all recorded source roots protected, early owned write/no-replace exercise, shared standalone restore limits | Replaced/disconnected path regressions, ENOSPC/cancellation/cleanup, real process-exit recovery |
| Multi-disk GUI | Explicit source/package selection and checked Continue build | Real two-source build with the other disk offline on each pass; one completed staging set |
| Staging reconnect | Explicit full-readback rebind after a move or changed mount identity, recoverable marker/catalogue journal | Offline-source relocation, unchanged committed bytes, stale-approval/tamper refusal and interrupted transaction retry |
| Media handoff | Native-capacity LTO presets and measured allocation-to-copy selection/plan binding | No estimated selection becomes an executable handoff; fresh destination review |
| Content evidence | Bounded header hints alongside explicit actual codec experiments | Renamed compressed-file fixture, unknown/binary/text boundaries, immutable plan settings |
| Native filesystem exercise | FAT32, exFAT, NTFS, ext4, XFS, Btrfs on owned images | Each format: source/staging/copy/restore output, all three codecs, actual metadata observations, interruption/resume, readonly remount/refusal and independent restore |

The exact release receipt, rather than this plan, establishes completed gates.
No disk-image test establishes controller power-loss behavior or physical LTO
reliability. Physical tape qualification still needs the identified unit, host
adapter, OS, LTFS driver, firmware and cartridge.

## 2.1.0 — published consolidated release

The 2026-12-02 decision brings the bounded implementation work formerly spread
across 2.1–2.6 into **one 2.1.0 release**. Grouping and preservation remain explicit;
new options do not silently change an existing archive's contract.

| Workstream | Delivered scope | Release evidence |
|---|---|---|
| Review and recovery | Bounded plan/media JSON/HTML review; kind/size/subtree/package search; whole-package restore totals | Shared-operation regressions, native GUI workflow, escaped export/no-replace tests |
| Compression and duplicates | Verified codec/level/profile/data-class history, advisory forecasts, recorded-hash duplicate groups | Missing/corrupt evidence, stale sources, codec mismatch, bounded pages and partial-build regressions |
| Replica lifecycle | Medium marker identity, relocated path verification and separate verification events | Changed medium/receipt rejection, repeated events, source/DB-independent readback |
| Device observations | Explicit `smartctl`/`sg_logs` commands, timeout/output limits, raw evidence and absent/unsupported states | Deterministic executable fixtures; physical observations remain a separate support boundary |
| Frozen source | One owned read-only Linux Btrfs subvolume; no nested subvolumes; guarded reuse/removal | Real kernel Btrfs loop filesystem, source mutation, ownership failures and clean-room restore |
| Preservation | Opt-in bounded POSIX `user.*` xattrs, standard PAX headers, explicit loss acceptance | Actual xattrs on capable hosts, independent GNU TAR oracle, unsupported-host and mutation failures |
| Parity | Per-package PAR2 sidecars, hashes/lengths, capacity cost, degraded-parity reporting | Actual tool binaries, deliberate corruption and repair in an owned copy, normal verification afterward |
| Mounted LTFS | Exclusive copy, bound ownership, append-only prefix retry and commit-last reader protocol | Simulated failure injection plus upstream native FUSE file backend unmount/remount; physical tape remains experimental |
| Engineering | Typed page/measurement contracts, Python 3.8 floor, deterministic portable artifacts, stricter provenance gates | Narrow strict mypy, full native matrix, independent package checks, exact million-entry EFU report |
| Raw tape/library design | Media state, filemarks/spanning, interruption, robot custody and independent-reader criteria | Reviewed spec 09; no device implementation claimed |
| Encryption design | External age format, metadata exposure, recipient custody, validation and recovery criteria | Reviewed spec 10; no encryption implementation claimed |

The consolidated release is usable for inventory, archive planning, disk builds,
disk replicas and explicitly experimental mounted-LTFS copies. Its first snapshot
adapter and first metadata profile are deliberately named, bounded capabilities.
They do not imply every platform snapshot API or filesystem metadata feature.

### Publication conditions

The actual release commit must pass the native OS/Python matrix, browser engines
and dialog fallback, isolated portable/wheel/sdist checks, syntax/lint/narrow
strict typing, live Everything, native Btrfs, native LTFS file backend and the
million-entry benchmark. The preparation helper checks same-version/commit
reports, native extension coverage and qualified distribution hashes. Published
assets retain their receipt, detailed evidence and checksums.

A new main-branch `[release]` commit is intentional publication. Failed gates
block it. Existing tags and assets are not replaced. Native file-backed LTFS
qualification cannot close the physical cartridge/drive gate.

## 2.4.3 — final polish of the current contract

Prioritize reproducible correctness, source-change detection, recovery, path and
filename behavior, interruption/resume, performance regressions and operator
feedback. Each patch must be independently reviewable and exercise the failure
it fixes. Retain old format fixtures and state whether an existing artifact
requires operator action. The final V2 packages also cover meaningful behavioral
qualification oracles, client workflow evidence, focused UI polish, packaging and
the exact-source release receipt; use their acceptance in the
[release backlog](docs/plans/3.0/annexes/15-release-backlog.csv).

Schema compatibility is defined by readers and migration rules, not an absolute
ban on SQL changes. Patches preserve promised operations and valid on-media data.
Valid sealed helpers in existing sets are never silently rewritten during an
application upgrade. Wider type coverage is incremental and must not create a
parallel model whose values drift from the live SQLite/manifest evidence.

## 3.0 — redesigned workflows and contracts

Consolidate remaining 2.4.x ideas and transition work into the V3 plan. Review
source acquisition, inventory, grouping, archive construction, storage copies,
offline search and independent restore as complete operator workflows. Replace
conflicting models, duplicate dispatch and awkward names where the resulting
boundary is clearer; retain effective standard code, archive primitives and
safety tests. Choose new formats and runtime dependencies against explicit
requirements and measured trials, rather than promising a perfect custom format
or rewriting working components merely because they are old.

The reviewed proposals cover concise command and source names, typed shared
operations, native filename/metadata semantics, independently recoverable open
archive payloads, file-level catalogue and restore, bounded storage scheduling,
clearer UI hierarchy, documentation and qualification. The master report and
decision register distinguish the chosen direction from unresolved design
decisions. No prototype or proposal closes an acceptance package.

A public 2.5 remains optional and requires a recorded exception to the default
sequence. It must not create a second throwaway architecture or a compatibility
bridge for nonexistent retained data. Transition packages remain identifiable
even when implemented within 3.0.

Performance reports specify inventory shape, file count, logical bytes,
filesystem, interpreter, process RSS, cache limits, query result sizes and
acquisition/planning phases. Synthetic EFU metadata establishes catalogue/planner
behavior; actual source reads, encoder throughput and physical tape streaming
require their own workloads. Historical compression ranges never authorize a
copy beyond current capacity and file limits.

## Raw tape, libraries and encryption implementation

[Raw-tape/library specification](docs/specs/09-raw-tape-design.md) records the
implemented complete-group format and experimental Linux adapter separately
from deferred spanning and robotics. The [encryption design](docs/specs/10-encryption-design.md)
remains unimplemented. Further acceptance work includes wrong-medium/key cases,
independent readers, interruption recovery, custody and named hardware where
applicable. A model or file-backed test can exercise a state machine; it cannot
establish cartridge behavior.

V3 may redesign these capabilities, but spanning, robotics, encryption and new
native adapters are not implicitly included in the first release merely because
they appear in a design. Their recorded acceptance, independent recovery,
failure handling and applicable hardware evidence determine readiness. No old
recovery-format support or migration path is mandatory for V3. If a legacy reader
is retained, specify its exact supported inputs and isolation; never reinterpret
an existing format identifier as an incompatible new contract.

## Evidence and version rules

`source/__init__.py` owns the current product version and its Python package version.
Product SemVer, SQLite schema, archive formats and operation contracts are
separate. Historical `20.0.0-eval.1` is input lineage, not a newer release in this
repository. Preserve the original MIT notice and historical `.ap20`/format-1
fixtures and published artifacts. This does not require V3 to keep writing those
formats or importing old workspaces; its replacement formats have independent
identifiers, explicit contracts and recovery tests.

Checksums demonstrate consistency with supplied bytes, not author identity or
future readability. A signature requires an actual key/identity process. Keep
native software qualification, physical hardware qualification and application
consistency as separate claims throughout the roadmap.

Version semantics: [Semantic Versioning 2.0.0](https://semver.org/).
