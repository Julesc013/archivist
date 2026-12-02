# Archivist 2.3 development plan and 3.0 decision record

**Status: accepted implementation plan for development on `dev`.**

The observations below describe the reviewed 2.2.0 baseline. Implementation and current qualification are tracked in `docs/development/2.3-progress.md`; this review is not evidence for changed source.  
**Review date:** 2 December 2026, Australia/Melbourne.  
**Baseline:** Archivist 2.2.0, commit `e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6`.  
**Repository:** <https://github.com/Julesc013/archivist>.  
**Scope:** one or many source disks; one or many staging disks; disk replicas; heterogeneous mounted-LTFS and sequential-tape destinations; a shared CLI/GUI workflow; independent recovery.

## 1. Decision: target 2.3, reserve 3.0 for an actual compatibility break

Build this as **2.3.0** while keeping the existing valid archives readable and established CLI operations meaningful. The size of the engineering effort, a new job system, or an additive raw-tape adapter does not alone require a major version. Use **3.0.0** if the agreed implementation deliberately breaks a promised public API, recovery contract, on-media interpretation or compatibility guarantee. Decide that before implementing the break. Product version, SQLite schema, job protocol and on-media format each need their own version.

The requested Windows scanning-default change is behaviorally significant. Preserve explicit backend flags and explicit saved opt-ins, and record a compatibility decision before tagging: if the old omitted-backend behavior is treated as a stable public promise, changing it requires 3.0 or an explicit compatible migration design. Do not describe that default change as purely additive. A stricter mandatory SQLite runtime floor needs the same review unless a qualified compatibility mode preserves supported use.

A new workspace schema does not justify hiding new entities inside unversioned JSON. Specify an explicit migration, verified pre-migration backup, invariant checks and safe refusal by older applications. Preserve existing sealed recovery-helper bytes. Importing evidence must revoke live approvals, attachment authority, leases and queued execution authority.

The proposed work is divided into gates rather than promised dates. The requested full workflow remains the objective; a capability becomes enabled when its implementation and stated qualification gates pass. Simulator success does not remove a physical-device gate. A nominal profile is not a verified drive.

Source: [Semantic Versioning 2.0.0](https://semver.org/); [current roadmap and compatibility policy](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/ROADMAP.md).

## 2. What the review established

### Current execution evidence

A clean checkout of the released commit was reviewed. The following checks were executed in this review, using Python 3.12.16 and SQLite 3.53.1 on Linux:

| Evidence | Result | Boundary |
|---|---|---|
| Full backend suite | 456 cases: 447 passed, 9 skipped, no failures or errors; 26.207 seconds as recorded by the JSON report | Six skips require PAR2; two require Windows; one requires the macOS oracle. This is one Linux environment. |
| Shipped GUI state handlers | 63 checks passed | Minimal DOM execution; not browser rendering, CSS or CSP qualification. |
| Compatibility bootstrap | 4 checks passed | Controlled capability tests; not historical-browser qualification. |
| Same-endpoint media rotation reproduction | Distinct medium B fails registration at medium A's former path; wrong-medium use is refused | Synthetic owned directories, not physical mounts. A marker is left on B before the SQL failure. |
| SQL query-plan experiments | Two avoidable temporary-sort candidates identified | Empty in-memory database with the committed schema; no timing speedup demonstrated. |

The released Chromium artifact was downloaded and its SHA-256 matched `7320a91d5a38b2ec795a54118fb9f970a4b9c6409453f82e5ff33db2929f9ffc`. Its native and fallback reports each record 37 checks at this exact commit. Its images are historical release evidence, not newly captured review images.

The original backend JSON has a null `source_commit` field because it was run outside GitHub Actions. The accompanying review evidence records the independently checked Git commit and report hash; the original result has not been rewritten to invent embedded provenance.

### Material implementation findings

| Finding | Why it matters | Proposed action |
|---|---|---|
| `destinations.path` is unique | Different disks or cartridges often reuse one drive letter or LTFS mount path | Separate persistent volume identity from temporary attachment; reconcile interrupted registration. |
| One build has one staging root | Several disks cannot yet form a coordinated artifact pool | Add artifact locations, staging pools and per-capacity-domain reservations. |
| Measured allocation uses one selected/latest build | Other measured artifacts can be missed or estimated despite existing elsewhere | Resolve artifact evidence across all eligible locations, including explicit offline evidence. |
| Queue and most progress are in memory | Service restart cannot reconstruct a durable queue and its attempts | Persist jobs before acceptance, journal steps and reconcile interruptions. |
| Workspace writer lock spans long I/O | More HTTP threads would not create safe parallel operation | Introduce a local coordinator and short transactions, then explicit device/resource ownership. |
| Preference updates commit one field at a time (reproduced) | A valid appearance change persisted after an invalid view caused the overall operation to fail | Validate the entire batch, then commit once with a revision guard. |
| Windows defaults to required Everything in backend and GUI | Conflicts with the requested opt-in default | Filesystem default everywhere; explicit Everything choice remains available. |
| Repeated tree navigation recalculates immutable summaries | Large observations can incur unnecessary full-observation queries | Cache/load summaries by observation identity. |
| New GUI scans do not reuse source registration | Rescanning can create a second source instead of a new observation of the same source | Add explicit Rescan and observation comparison. |
| Raw writer, spanning reader, robotics and encryption are design-only | Existing specifications do not make these executable capabilities | Implement and qualify separately, with an independent reader first. |

Source anchors and reproduction details are in `safety-workflow-audit.md`, `ux-scanning-audit.md` and `media-design-audit.md`. The current [Application](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py), [Store](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py), [planner](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py) and [web tasks](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/web.py) are the reviewed implementation, not a proposed rewrite.

## 3. Operating model and identity

Retain the existing logical chain of collection, observation, package, encoded artifact and replica. Add orchestration around those meanings rather than redefining them.

| Entity | Meaning and invariant |
|---|---|
| Source | A registered source identity. A rescan creates another immutable observation. |
| Physical medium | A disk or cartridge asset; optional serial/barcode is evidence, not sole identity. |
| Recorded volume | A particular recording incarnation on that medium. Reformatting cannot silently preserve its prior identity. |
| Attachment | Current mount point, drive letter or device endpoint, observed identity and binding epoch. It can change without changing the medium. |
| Drive | A physical drive and its capabilities, firmware, host interface and operating-system adapter. |
| Capacity domain | Shared free-space accounting. Two directories on one filesystem do not double the available bytes. |
| Artifact location | One expected copy of an immutable encoded artifact, with availability and verification observations. |
| Staging pool | Explicit member volumes and placement/resource/retention policy. |
| Placement revision | Immutable assignments, size evidence, dependency closure and unallocated reasons. |
| Job, step and attempt | Durable requested work, logical checkpoints and retry history. |

Do not infer distinct failure domains from different pathnames. Filesystem UUIDs can be cloned, device names can be reused and labels can be duplicated. Detect contradictory evidence and require a reviewed rebind. Keep availability, identity confidence, content verification and verification age separate.

A source may be offline while unrelated source packages are built. An offline staging location can contribute a previously measured size to planning, but cannot count as a freshly readable artifact. Source roots and writable staging, replica and restore directory trees must obey the existing overlap exclusions. Separate paths on the same filesystem remain one capacity domain and do not establish independent failure domains.

### Multi-staging placement

Assign complete encoded artifacts to individual staging volumes initially. Track artifacts by identity across all volumes, so replication can reuse existing encoded bytes without reading or recompressing the sources. Placement must account for actual free space, configured reserve, existing owned objects, active reservations, per-file limits, recovery-kit and metadata dependencies, optional parity and temporary work.

Do not assume a compressed object will fit based on an advisory ratio. Reserve a conservative bound before build; record actual bytes afterward and revise placement if needed. Detect external disk fills between planning and execution. A reservation is coordination evidence, not an operating-system guarantee of future free space.

**Retained staging is the default.** Rolling staging is an explicit later gate within this work: it needs a selected minimum-copy policy, verified qualifying destinations, no active readers/writers, durable retirement records and interruption-safe reclamation. It must never delete source data or silently remove the last policy-qualified copy. If payloads are evicted, the local catalogue must describe a partial cache honestly.

## 4. Durable execution, transactions and interruption

The initial execution service should remain local to one host and one workspace. Both CLI and GUI submit the same validated operation specification and obtain the same stable job identifier. The CLI can submit, follow, inspect, pause, cancel and reconcile jobs without a browser.

Persist a job before acknowledging that it is queued. Record the immutable plan, selected artifacts, effective settings, capability observations, identity bindings and reviewed approval. A retry creates a new attempt. Browser closure or reconnection does not create a duplicate job.

Every attempt rechecks current source, attachment and destination identity, relevant capabilities and available capacity before writing. Stored approval remains applicable only when its bound operation and identity evidence still match. Changed approval-bound evidence requires a new review; unchanged intent does not require gratuitous reapproval. A capacity shortfall can simply refuse execution without changing the identity binding.

Use separate state dimensions:

- **Execution:** queued, running, waiting, pause requested, paused, cancellation requested, cancelled, interrupted, failed, succeeded.
- **Content:** planned, encoded, build readback verified, replicated, replica verified, incomplete or degraded.
- **Availability:** online, offline, wrong medium, missing or unknown.

Waiting must name its cause and next safe action: attach Source B, insert cartridge C, free staging space, release a device or review changed evidence. A cancelled job can retain valid completed artifacts and consumed space. Cancellation is not deletion.

### Commit and reconciliation protocol

1. Persist reviewed intent and an ownership journal.
2. Claim the output/resource and create owned temporary objects.
3. Stream work with bounded buffers and cooperative cancellation.
4. Apply supported flush/durability fences and verify the required content.
5. Publish immutable objects under the adapter's no-replace/commit protocol.
6. Record the result in the catalogue.
7. Retire the journal after all required evidence exists.

A crash can occur between any two steps, including after publication but before the database update. Startup must reconcile durable intent against actual owned objects. Classify committed, resumable, incomplete, foreign, corrupt, offline and uncertain states. Never infer completion from a filename or database flag alone. Preserve the primary failure even when rollback, logging or cleanup also fails.

Use short SQLite transactions and a bounded worker pool. Acquire resource ownership for physical drives, destination writers, source-read limits, shared capacity domains and compressor CPU/memory budgets. A heartbeat timeout is insufficient proof that a worker stopped touching a device; do not steal a tape writer's lease while blocked I/O may still be active. Use fencing and confirmed termination/reconciliation.

The existing kit-publication, rebind and replica-reconciliation code is the starting point. Preserve the last accepted catalogue digest in durable generation history instead of overwriting its only anchor during build continuation. Replace replica history searches through JSON text with indexed relationships as that schema evolves.

### Meaning of reversible

Plan edits, settings revisions, placement and uncommitted owned disk work can have explicit undo or safe abandonment. Raw-tape writes, erase, reformat, overwrite and some robotic actions cannot be rolled back by a database transaction. Recovery means identifying what happened and retaining trustworthy data, not promising physical reversal. Never combine automatic erase/reformat with ordinary copy or resume.

## 5. Storage and media capability negotiation

Readable mounted ordinary files are a broad source interface. Complete preservation of ACLs, ownership, alternate streams, hardlinks, symlinks, sparse allocation, timestamps and native snapshots is a collection of separate capabilities. The existing base profile and optional POSIX `user.*` profile must retain their documented boundaries.

For every operation, distinguish **supported**, **unsupported**, **unknown**, **temporarily unavailable** and **qualified for this stack**. Store the observation method, host, driver/tool versions, time and identity binding. Discovery must not itself grant write permission or enable an optional provider. Expose unavailable operations with a concrete reason and remediation; do not enable every adapter globally just because a fixture passed. Additive codec, snapshot and metadata adapters need their own producer/independent-reader contracts and qualification.

| Layer | Needed facts |
|---|---|
| Source filesystem | Readability, stable identity, case/normalization behavior, links/reparse points, timestamp granularity, snapshot/change-history capability, preservation losses |
| Staging/disk destination | Capacity domain, free/reserved bytes, read-only state, per-file/name limits, exclusive-create/no-replace behavior, flush support, reconnect identity |
| Cartridge | Physical identity, recording incarnation, generation/type, density, WORM state, encryption state and available volume inventory |
| Drive | Read/write compatibility, block-size constraints, status operations, firmware and transport; current loaded medium |
| Adapter | Mounted filesystem/LTFS versus sequential device protocol, qualified sync/close/reload behavior and recovery reader requirements |
| Codec | Encoder/decoder availability, format, version, level/resource settings and required recovery capability |

FAT32's file-size ceiling must affect package placement and restore preflight. The NTFS/exFAT/FAT32 name and metadata differences also require explicit handling; an OS driver's capabilities matter more than a filesystem label alone. Do not promise arbitrary-byte POSIX filenames will round-trip through Windows unchanged. Define escaped manifest representations and collision checks without silently normalizing distinct names. Sources: [Microsoft filesystem comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison/), [Microsoft product behavior](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/4e3695bd-7574-4f24-a223-b4679c065b63).

### Heterogeneous tape

Separate the medium profile from LTFS/raw format selection; current presets conflate these. Store explicit read and write compatibility by drive/media/recording format. As checked on 2 December 2026, the LTO consortium documents:

| Drive | Read/write | Additional read-only |
|---|---|---|
| LTO-7 | LTO-6 and LTO-7 | LTO-5 |
| LTO-8 | LTO-7, LTO-7 Type M and LTO-8 | No general two-generation assumption |
| LTO-9 | LTO-8 and LTO-9 | None from a generic rule |
| LTO-10 | LTO-10, including its 30 TB and 40 TB variants | None from a generic rule |

Source: [LTO generation compatibility](https://www.lto.org/lto-generation-compatibility/). Type M initialization and WORM constraints need their own vendor-specific checks; barcode text alone is not recording-format proof. IBM 3592 and DLT/SDLT need separate verified matrices, not extrapolation from LTO.

Budget native capacity and observed usable space. Keep software compression, hardware compression and encryption distinct. Do not budget a second compression multiplier for already encoded objects, or assume a universal LTFS overhead percentage. Mixed-media allocation must show complete groups, required recovery/metadata bytes, per-file limits and reasons that a group cannot fit.

### Raw-tape implementation path

Start with one explicitly selected Linux non-rewinding device, staged verified artifacts and manual cartridge changes. Implement an independent sequential reader before enabling writes. Define an on-tape bootstrap, volume identity, record framing, complete transport-group manifest, digests, filemarks, terminal inventory and required decoder features.

Span collections between complete groups first. Splitting one encoded artifact across cartridges is a distinct feature requiring segment ordinals, offsets, lengths, per-segment and whole-object hashes, coverage checks and missing/overlap detection. It must not become an accidental side effect of end-of-media.

Correct two design issues before coding: charge the recovery kit and framing at the actual per-group repetition level; and choose a write/close/sync then readback pass that avoids unnecessary per-group tape repositioning. Distinguish written, synchronized, readback verified and independently reloaded evidence.

A short write, EOM, reset or disconnect can leave uncertain position or a partial tail. Retain staging, quarantine the uncertain group, and reconcile read-only. Do not blindly replay write, rewind, append or erase. The Linux tape interface has its own filemark, blocking and end-of-media semantics; a regular file simulator does not reproduce all of them. Source: [Linux st documentation](https://docs.kernel.org/scsi/st.html).

Next gates are native SCSI emulation, then the named physical drive/firmware/HBA/OS/cartridge stack. Robotics adds a custody state machine: a timed-out move may have physically completed, so inventory/reconciliation precedes retry. Multi-host scheduling and remote authentication remain separately specified operating models, not implicit consequences of a local queue.

## 6. Unified Settings and Everything opt-in

Create one typed, versioned settings schema and service used by both interfaces. Precedence is built-in defaults, saved workspace defaults, then explicit job options. Preserve the distinction between omitted, false and zero arguments. Safety invariants are constraints, not preferences.

The Settings page should have Acquisition, Optional tools, Planning, Build/preservation, Resources and Appearance sections. Use a draft with **Save** and **Cancel**, units, applicability and a visible workspace identity. Validate the whole batch before a single transaction; reject stale revisions. Changing settings affects new work, never silently changes a queued job, approved operation, plan or existing build.

Proposed CLI vocabulary, not shipped commands:

```text
archivist settings show --json
archivist settings set defaults.scan.backend filesystem
archivist settings check everything
archivist jobs list --json
archivist jobs follow JOB_ID --progress-jsonl
archivist jobs pause JOB_ID
archivist jobs reconcile JOB_ID
```

**Filesystem traversal is the built-in default on all OSes.** An installed Everything executable must not enable itself. Fresh and upgraded workspaces without an explicit saved choice remain opted out. Explicit per-job or saved opt-in is available; required mode fails visibly, and an explicitly selected fallback policy records why and how fallback happened.

When enabled, test the configured executable/instance, supported version/protocol, IPC availability, database-loaded state, required indexed fields, selected root coverage, exclusions, volume online state and available freshness evidence. Show unknown coverage honestly. Everything's `IsDBLoaded` means the database finished loading; it does not certify that a particular source tree is current and complete. The field-indexed check is another distinct property. Sources: [IsDBLoaded](https://www.voidtools.com/support/everything/sdk/everything_isdbloaded/), [IsFileInfoIndexed](https://www.voidtools.com/en-us/support/everything/sdk/everything_isfileinfoindexed/), [index configuration](https://www.voidtools.com/support/everything/indexes/).

Verifying only the files present in a stale index cannot discover an omitted new file. If freshness or coverage cannot be established to the selected policy, required Everything reports the limitation or fails. Filesystem reconciliation or fallback occurs only when the user explicitly selected that policy, and its actual acquisition method and reason are recorded. A sentinel or a maximum age threshold alone is not proof of complete indexing.

Add Rescan for the same Source ID, producing a new immutable observation and a diff. Incremental reuse requires validated continuous change history, including reset/wrap/overflow/offline-gap handling. Size and mtime equality alone do not prove unchanged contents. Existing observations and plan fingerprints remain immutable.

## 7. Progress, UI and operator workflow

Preserve the four main stages—Sources, Plan, Archive, Recover—and add persistent **Jobs** and **Settings** access. Keep advanced details available, but make the next safe action visible without reading raw JSON.

| Surface | Proposed improvement |
|---|---|
| Sources | Source cards with stable identity, online state, observation age/method, coverage/hash evidence, included/excluded/error counts and Rescan. |
| Plan | Package reason, membership, preservation/codec, exact-once status; separate logical package design from physical placement. |
| Staging | A per-volume occupancy/reservation view, artifact locations and explicit offline/waiting state. No fictitious pooled free space. |
| Media | Drive compatibility and recorded-medium identity; expected cartridge label; capacity/metadata/sidecar costs; explicit unallocated reasons. |
| Archive | Durable jobs with overall work and current phase, per-package evidence, pause/cancel semantics and a specific recovery action. |
| Recover | Collection search, packages/media required, matched versus extracted scope, owned restore-session continuation and final coverage report. |
| Settings | Shared defaults and effective values, explicit tool connection tests, atomic Save/Cancel and changed-setting explanations. |

Progress must separately report source bytes read, encoded bytes produced, destination bytes accepted, verified bytes and package counts. Use indeterminate progress for unknown enumeration totals. An ETA requires known scope and a stable rate; report waiting time separately from active time. SQL, CPU, hashing, media loading and index synchronization are different phases; a generic zero-byte warning must not mislabel legitimate work as stalled.

Add cancellation hooks to SQLite progress handlers and long export/freezing/hash loops, with bounded callback rate. Keep external-process cancellation and reaping. A blocked kernel/device call can delay cancellation; show that state rather than claim an immediate stop. Pause initially stops at documented safe object boundaries; within-compressed-stream continuation requires a separate format design.

Persist lifecycle events and throttled progress checkpoints. Follow by event cursor or bounded polling; do not retransmit an unlimited log. Keep CLI JSONL progress separate from the final JSON result. GUI and CLI should show the same effective job, reasons, errors and final evidence.

UI acceptance includes keyboard-only use, focus restoration, native and fallback dialogs, narrow screens, large text, labels/contrast, no color-only status, stale tabs, disconnect/reconnect and explicit next actions. Keep current CSP, loopback binding, token/origin checks and workspace-generation protections. A local GUI is not automatically a remotely safe administration server.

## 8. Time and space efficiency

Measure before making architectural replacements. Preserve streaming enumeration, bounded result pages, exact-once membership, source-change checks and durable writes.

1. Stop recomputing immutable type/issue summaries during every tree navigation. Cache by observation identity and invalidate only on a genuine change.
2. Benchmark equivalent join-key ordering that removes a temporary sort. Evaluate the candidate `(snapshot_id,id)` index against ingestion time and database size; the current experiment proves query-plan differences only.
3. Batch validated inserts and path resolution without hiding collisions or treating `INSERT OR IGNORE` as error handling. Measure finalization and reconciliation independently from enumeration.
4. Freeze an Everything export once where ownership permits, with streaming hash/progress. Bound temporary bytes and diagnostic output, not merely the number of lines displayed afterward.
5. Batch plan edits into one immutable revision before considering structural sharing. Current revision cloning is proportional to membership size; a delta design needs compaction, export and corruption-recovery rules.
6. Use explicit CPU/thread and I/O budgets. Current zstd uses two threads; more is not automatically faster for a shared HDD, several drives or a memory-constrained host.
7. Keep per-device scheduling and readback passes aware of physical seek costs. Do not interleave unrelated writers onto one tape to satisfy nominal worker parallelism.

Benchmark actual filesystem enumeration, synthetic metadata ingestion, plan finalization, GUI queries, compression, copying and restore separately. Use shallow-wide, deep, tiny-file, large-file, Unicode/collision and duplicate-rich workloads. Record count/bytes, filesystem/driver, interpreter/SQLite/tool versions, cold/warm cache conditions, elapsed/CPU time, peak RSS, DB/WAL/temp bytes, query count and cancellation latency. Run repeated comparisons on the same host. Do not extrapolate a metadata-only million-entry test into real tape throughput.

### SQLite compatibility discovered during review

SQLite's current official documentation describes a WAL-reset corruption race in unpatched versions, fixed in 3.51.3 and later, with backports including 3.44.6 and 3.50.7. It requires particular concurrent write/checkpoint behavior. Current normal mutation connections are enclosed by Archivist's cross-process writer lock, and there is no application background checkpoint thread; this reduces the relevant exposure. Read/init handles remain writable outside that lock. No corruption or triggering production path was reproduced in this review.

Before expanding database concurrency, require a known patched SQLite build for that operating mode. An older linked library may use only an explicitly qualified serialized compatibility mode, if implemented; do not claim that keeping an old Python parser automatically makes its SQLite safe. Check the actual linked runtime and known fixed branches/backports, not the Python version or a simplistic `>=3.44.6` comparison. Retain durability settings. WAL's same-host shared-memory requirement also means the live workspace must not be treated as a multi-host database on a network share.

Source: [SQLite WAL documentation and advisory](https://www.sqlite.org/wal.html#the_wal_reset_bug). See the separate safety audit for the reviewed lock/connection paths.

## 9. Recovery, retention and audit

Treat archive manifests, member names and compressed streams as untrusted inputs. Keep traversal/link/collision defenses, verify declared lengths and hashes, and enforce bounded manifest, expanded-data, temporary-index and external-decoder resources. Missing codecs or preservation capabilities must produce the same actionable refusal in CLI and GUI; magic-byte hints never authorize decoding or silent format substitution.

Every medium must contain enough local inventory and decoding instructions to identify and recover its stored objects without the central workspace or the last cartridge. A collection catalogue can improve discovery, but must not become a new single point of recoverability. Record required features and fail closed when the reader cannot honor them.

For collection-wide restore, add an owned restore session into a new target. It records exact verified file coverage across reordered media, resumes only its own partial output, and applies final directory metadata after all dependent packages. It must refuse foreign paths and conflicting contents. This is distinct from silently merging into an arbitrary existing directory.

Retain standalone-reader fixtures for every released format. Test source/workspace/application removal, missing and corrupt media, wrong decoder, damaged catalogue, unsupported metadata and interrupted restore. Repair should act on an owned copy and pass ordinary verification afterward. Checksums detect inconsistency; authenticity needs a trusted external digest or signing identity.

Audit lifecycle transitions and verification outcomes with job/attempt/source/volume/artifact references, effective settings digest, exact error classification and before/after evidence. Preserve success as well as failure histories. Hash chains alone are not authenticated or tamper-proof without an external trust anchor.

Separate source retention from artifact-cache reclamation. Document that an archive job never deletes sources. Add evidence backup/restore drills, retention pins and an explainable garbage-collection preview before enabling automated reclamation. Remote multiuser RBAC, enterprise identity, key custody, regulatory retention and WORM enforcement require explicit requirements and their own design; they cannot be inferred from the word enterprise.

## 10. Acceptance matrix and release gates

| Gate | Essential tests | Pass condition |
|---|---|---|
| G0: baseline and contracts | Existing formats, CLI behavior, schemas, reader fixtures and current release tests | No unexplained regression; proposed contract changes documented. |
| G1: identity and migration | A→B→A at one path; duplicate/cloned markers; aliases sharing capacity; marker-before-SQL crash; upgrade/backup/import | Both volumes remain identifiable; no wrong-medium write; recoverable registration; imported authority revoked. |
| G2: settings and durable jobs | Whole-batch invalid setting, stale revision, explicit false/zero, restart queued/running job, wait then substituted medium, changed mount identity/capacity, two clients, cancellation/retry | Same CLI/GUI effective options; no partial settings save or duplicate effect; durable honest state. |
| G3: staging and placement | Multiple staging roots, offline measured artifacts, external disk fills, EFBIG/ENOSPC, overlapping sources, dependency/sidecar costs | No double capacity or compression credit; complete artifact placement and explicit unallocated reasons. |
| G4: crash consistency | Process kill at journal/write/flush/publish/DB boundaries; failed cleanup/audit; retry twice; missing/wrong medium | Owned committed data retained; unknown state blocked; original failure preserved; no silent duplication/replacement. |
| G5: recovery and retention | Workspace/source/app absent; ordered and reordered volumes; partial restore; stale/corrupt replicas; active-reader eviction | Exact selected content coverage; metadata checked against its declared profile, permitted loss or degradation explicitly reported/accepted; no last policy-qualified copy or active input removed. |
| G6: scanner/performance | Everything off by default; successful query with unknown coverage; stale/partial index; journal gaps; inaccessible tree; query/RSS/temp limits; cancellation | Explicit coverage evidence; validated fallback; measured improvements without removed safety checks. |
| G7: frontend parity | Same fixture through service, CLI and actual GUI; three engines/fallback, keyboard, mobile, large text, stale tab/reconnect | Equivalent logical results and evidence; actual screenshots for each workflow checkpoint. |
| G8: media software | Raw reader/writer model, framing/EOM/short writes, native SCSI emulator, LTFS native file backend | Format/protocol evidence with explicit simulator limitations. |
| G9: physical media | Named Dell drive, HBA/cable, OS/driver/firmware, cartridge; unload/reload, full readback, interruption, EOM and safe recovery | Retained hardware report for exactly the tested combination; no expansion to untested generations. |
| G10: publication | Exact final commit matrix, packaged launches, independent restore, migration, signed/checksummed provenance as configured | Release receipt binds source, tests and downloaded distribution bytes; truthful support table. |

Use the existing six filesystem-image workflows plus native Windows/macOS coverage; add cross-filesystem pairs selected for the specific limits being exercised. Exhaustive testing of every filesystem, driver, controller, medium, codec and setting combination is not attainable. Pairwise coverage plus explicit high-risk combinations is a defensible strategy, with unsupported and unknown states tested as outcomes.

Dummy tools are appropriate for deterministic failure injection; real tools test process/protocol integration; native filesystems test actual OS behavior; physical hardware tests controller/media behavior. Keep those categories visible in reports. A skip is not a pass. Record exact source/version and cleanup status for every qualification run.

## 11. Implementation order and draft backlog

These identifiers are planning labels, not created GitHub issues. Each item needs a specification change, code change, regression and documentation before closure.

| ID | Priority | Deliverable | Dependencies |
|---|---|---|---|
| N23-01 | P0 | Persistent medium/volume identity, attachment epochs and registration reconciliation | G0 |
| N23-02 | P0 | Versioned workspace migration, evidence export/import and last-catalogue generation history | N23-01 |
| N23-03 | P0 | Typed atomic Settings service; defaults/explicit values; Everything off | G0 |
| N23-04 | P0 | Durable jobs, attempts, event cursor, idempotency and interrupted-state reconciliation | N23-02, N23-03 |
| N23-05 | P0 | Artifact-location registry and aggregate measured allocation | N23-02 |
| N23-06 | P0 | Multi-staging reservations and complete-object placement | N23-04, N23-05 |
| N23-07 | P1 | Source Rescan, coverage provenance and Everything readiness/fallback | N23-03 |
| N23-08 | P1 | GUI Settings/Jobs/Staging/Media views and CLI equivalents | N23-03 through N23-07 |
| N23-09 | P1 | Phase-aware progress, cancellable SQL/export loops and bounded logs | N23-04 |
| N23-10 | P1 | Measured query/ingestion/revision improvements and resource budgets | Baseline benchmarks |
| N23-11 | P0 | Patched-SQLite capability gate and qualified compatibility behavior | Before new concurrency |
| N23-12 | P0 | Multi-volume owned restore sessions and independent collection inventory | N23-02, N23-05 |
| N23-13 | P1 | Resource ownership, bounded parallel devices and retention-safe rolling staging | N23-04, N23-06, N23-12 |
| N23-14 | P1 | Medium/format/drive compatibility catalogue and expanded profiles | N23-01 |
| N23-15 | P0 | Raw transport specification corrections and independent reader | N23-14 |
| N23-16 | P0 | Raw writer, complete-group spanning and EOM reconciliation | N23-15, G8 |
| N23-17 | P1 | Physical LTFS/raw Dell qualification and operator tutorial | G9, relevant adapters |
| N23-18 | P1 | Full frontend/CLI parity, crash matrix and release provenance | All enabled operations |
| N23-19 | Extension | Encoded-artifact segmentation, library robotics, additional metadata/snapshot adapters, encryption | Separate feature contracts and gates |

N23-19 preserves the broader scope without pretending those unrelated adapters are already implemented or qualified. Decide which are required for the first 2.3 release in the next development turn. If included, they must meet the same reader-first, capability and exact-source evidence standards. A 3.0 label does not bypass any gate.

## 12. Maintenance and compatibility rules

Keep code directly under `source/`, retaining the unique installed namespace. Extract settings, jobs, volume/location and resource services around clear invariants as necessary; avoid a cosmetic mass move that obscures safety changes. CLI and HTTP remain adapters. Share errors, validation and effective settings. Grow type coverage at real service boundaries, with useful data models rather than a second shadow representation of SQLite rows.

Retain Python 3.8 syntax/API compatibility unless a specific feature makes an explicit floor change necessary. Runtime capabilities are checked independently. Keep the current browser feature baseline and useful failure guidance; progressive enhancement does not mean an engine that cannot parse the application becomes fully featured. Native dialog, streaming updates and newer CSS should have tested fallbacks where feasible.

Update CHANGELOG with actual delivered changes and operator implications; TODO with acceptance state; ROADMAP with bounded next scope; normative specs with versioned contracts; validation with executed evidence. Do not close an item merely because a design document or fixture exists.

The next development turn should begin with G0 and the small identity/settings correctness changes, then the schema and durable execution foundation. This review creates no release, tag, issue, commit or product modification.
