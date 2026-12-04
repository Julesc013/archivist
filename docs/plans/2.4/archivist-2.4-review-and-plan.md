# Archivist 2.4.0 — reliability, interoperability and operator-workflow plan

**Review date:** 3 December 2026, Australia/Melbourne.

**Status:** investigation complete; proposed implementation plan, not a 2.4 release or support claim.

**Reviewed baseline:** [v2.3.0 / 2c7fd9f6da818dc551ee831ee35a212347f99de8](https://github.com/Julesc013/archivist/tree/2c7fd9f6da818dc551ee831ee35a212347f99de8).

**Repository:** [Julesc013/archivist](https://github.com/Julesc013/archivist).

## 1. Decision and scope

Make 2.4 a reliability and interoperability release. The first work is to correct demonstrated verification, job-control, progress and preflight defects. Then add filesystem roles, Apple preservation, bulk archive operations and their native qualification. More filesystem names in a dropdown would not establish these behaviors.

The compatible correctness fixes should remain independently reviewable and backportable to a 2.3.x maintenance release if current users need them before the larger 2.4 work is qualified. Do not make a current recovery-status correction wait for optional new filesystem or hardware adapters.

The user requests one or many sources, staging disks, destination disks, media and drives; HFS/HFS+/APFS and broader Microsoft/IBM/Linux/Sun filesystems; LTFS in source/staging/recovery roles; bulk duplication and migration; consistent CLI/GUI settings; accurate progress; efficient indexing; and dependable recovery. This plan carries those requirements forward while separating implementation, qualification and hardware evidence.

The desired outcome is that an operator can predict what an operation will read, write, preserve, omit, verify and retain after failure. A successful result must say exactly which evidence was established. No finite test set can guarantee that every filesystem, device and failure is bug-free. The release gate should instead close named failure modes and publish the remaining boundaries.

Keep 2.4.0 while valid existing archives and promised explicit APIs remain supported. New preservation/transport features need separately versioned required-feature identifiers and independent readers. Older readers must refuse an unknown required feature. A deliberate incompatible public or recovery-contract change requires an explicit 3.0 decision; never use a new application version to reinterpret old sealed bytes. Workspace migrations need verified backups and interruption recovery. Existing sealed recovery helpers remain unchanged unless an explicit migration creates a new archive.

### Review package

- [Backend/storage/recovery audit](backend-storage-recovery-audit.md): exact functions, observations, reproductions and limitations.
- [UX/progress/performance audit](ux-progress-performance-audit.md): CLI parity, exit status, liveness, cancellation and DOM findings.
- [Filesystem research](filesystem-research.md): primary-source matrix and vendor-specific constraints.
- [Evidence and reproduction instructions](evidence/README.md): frozen baseline outputs, portable reproducers and SHA-256 inventory.
- [Canonical acceptance backlog](../../../TODO.md): N24 IDs remain open until implementation and the stated gates pass.

No production source, shipped tests, workflow, runtime version or release artifact is changed by this review. The previous release's 662-case matrix and 30 successful jobs remain historical evidence for their executed paths, not proof that the new findings or proposed filesystem combinations were covered. The GitHub open-issue list was empty when checked; this does not establish absence of bugs.

## 2. Evidence method and confirmed findings

The repository was freshly recovered from GitHub and checked against the published source. Focused reproductions used owned temporary fixtures on Linux 6.18.64, ext4, Python 3.12.16 and SQLite 3.53.1. No physical device, mount, source collection or tape was modified. The full native/browser matrix was not rerun for this planning-only change.

**CONFIRMED** means a supplied bounded reproduction observed the result. **CODE OBSERVATION** means the source path was inspected. **MODEL** means observations or failures were deliberately injected into an ordinary local fixture. **PROPOSAL** is future behavior or an acceptance target. A model is not native filesystem or physical-hardware qualification.

| Finding | Evidence and practical implication | First change |
|---|---|---|
| Ordinary restore does not reread destination bytes | CONFIRMED/MODEL: change one byte at the destination fsync boundary in a 29-byte fixture. Ordinary restore publishes RESTORED_VERIFIED with a different output digest. The original archive remains valid. Collection restore catches the same class of change and refuses publication. | N24-001: read back destination contents before final publication; separate input verification from destination verification. |
| Foreground durable-job failure exits successfully | CONFIRMED subprocess: missing-source scan with jobs submit --run returns process exit 0, JSON state FAILED, and empty stderr. | N24-003: define enqueue acceptance versus foreground execution status; foreground failure/cancel must be observable to scripts. |
| Queued transport loses its approval handoff | CONFIRMED subprocess: transport_write through jobs submit --yes --run fails with missing approval TypeError. CODE: transport_write/read and tape_write/capture are absent from the approved-operation set used by this path. | N24-002: one action descriptor for validation, approval, execution and retry across direct CLI, jobs and GUI. |
| Default LTFS registration traps the operator | CONFIRMED/MODEL: disk-kind registration writes a marker on reported LTFS; copy refuses and advises explicit LTFS registration; the advised correction fails DEST_CHANGED. | N24-004: detect role/type before writing a marker; add reviewed repair for a known empty wrong-kind registration. |
| Workspace initialization does not inspect its storage role | CONFIRMED/MODEL: no filesystem observation call occurs before lock/SQLite creation when LTFS is modeled. Native SQLite-on-LTFS was not exercised. | N24-004: preflight workspace and session database roles before creating any files. |
| Collection capacity review is incomplete | CONFIRMED/MODEL: zero free bytes still yields approval and can_complete=true for available work; ordinary restore gives RESTORE_SPACE. Collection execution retains a later per-file check. | N24-005: distinguish coverage_complete from capacity_ready, budget remaining expanded output/session state, and refuse earlier. |
| Scan hashing can look idle | CONFIRMED: an actual 8 MiB scan reads eight 1 MiB chunks while sampled progress remains Scan, entries=0, unknown total, empty path. | N24-007: chunk-level hashing byte/path counters with bounded reporting. |
| CLI and GUI liveness disagree | CONFIRMED controlled wait: after about 1.2 seconds, journal/CLI elapsed and idle remain zero while the coordinator view advances. | N24-007: one derived liveness model, heartbeat and last-progress timestamps. |
| GUI cancellation is coupled to journal polling | CONFIRMED/MODEL: a roughly 1-second SQLite exclusive interval blocks Coordinator.list and delays GUI cancel about 0.91 seconds. Direct durable stop inbox accepts in about 0.063 seconds in that run. | N24-007: keep live status and control acceptance off the contended journal/read lock. These timings are measurements, not universal bounds. |
| Jobs polling replaces focused controls | CONFIRMED in the shipped minimal-DOM harness: one poll detaches the focused Details button. Actual renderer/screen-reader behavior was not reproduced in this review. | N24-008: keyed updates preserving controls, focus, scroll, selections and open details; verify in real browsers. |

### Important code-observed risks and intended boundaries

1. **LTFS retention eligibility:** logical COMMITTED/COPY_READBACK correctly does not claim physical index durability. However, current reclaim eligibility can rely on mounted LTFS readback without requiring finalized-index or observed post-remount evidence. N24-006 must connect the selected retention policy to the appropriate finalization evidence. No physical data loss was reproduced.
2. **APFS/ZFS shared pools:** capacity_domain has Btrfs sharing support but no APFS-container/ZFS-pool identity. Synthetic sibling volumes produce separate domains. Native over-allocation has not been reproduced, but this must be closed before a shared-pool support claim. Capacity pool, authorization identity and physical failure domain are different entities.
3. **External archive adoption:** actual fresh-workspace copy and copy-of-copy succeeded with unchanged package receipts. Artifact registration into that empty workspace returns NOT_FOUND because plan records are required. This is an existing catalogue boundary, not broken standalone recovery. Add an external-archive catalogue/adoption contract rather than fabricate original observations or write authority.
4. **Native hosts:** filesystem inspection and no-replace publication have Linux/Windows/macOS adapters. Native AIX/Solaris/BSD operation requires additional adapters and evidence. Reading their filesystem through an existing driver or network share is a different support cell.
5. **Preservation:** logical-files-v1 and bounded POSIX user.* xattrs do not preserve complete Apple resource forks/Finder metadata, NTFS ADS/EFS, ACLs, ownership, hard-link relationships or sparse allocation. These are named boundaries, not properties to silently add to old profiles.
6. **Namespace limits:** current collision checks are conservative; name_max is observed but not fully used for restore readiness. Target comparison, component units, path limits and supported names need explicit planning before payload I/O.
7. **Scaling:** the release million-entry gate imports synthetic EFU metadata. A separate harness includes a 10,000-file warm filesystem fixture, but there is no million-physical-file/hash/tape throughput result. The scanner's pending-directory frontier is not bounded by the existing path-cache limits.

### Interim use of 2.3

Until implemented fixes are qualified, do not treat jobs submit --run exit code alone as completion; inspect the returned terminal job state. Ordinary RESTORED_VERIFIED currently establishes verified archive input plus checked writes/metadata, not a separate output reread; retain originals and independently compare restored bytes before relying on them. Do not manually edit LTFS ownership markers to escape a wrong-kind registration. Keep staging until the chosen LTFS finalization/reload/readback policy has actually been satisfied. These are responses to observed boundaries, not a claim that normal 2.3 restores corrupt data.

## 3. Define support by capability and role

For every advertised combination record:

**host OS/build + architecture + filesystem variant + driver/version/mount options + storage topology + role + preservation profile + operation + evidence.**

Roles must be distinct: source tree, archive source, workspace/job database, temporary scratch, staging archive set, archive replica, expanded restore destination. A source may be read-only; mutable state must live elsewhere. A path accepting ordinary files does not prove metadata fidelity, locking, no-replace publication, independent capacity or durability.

Facts should be yes/no/unknown with their basis: native observation, approved bounded probe, verified receipt, operator declaration or qualification fixture. Preserve useful generic logical-file access when the required contract can be established. Refuse the specific unsupported operation with a usable alternative, rather than refusing an entire brand or filesystem family. Do not allow an override to erase source-overlap, ownership, no-replace, identity or hash failures.

Use separate concepts for:

- path/mount/medium identity used to authorize this write;
- allocation pool and quota/reservation constraints used to budget bytes;
- logical archive/replica identity and verified package coverage;
- operator-selected physical failure-domain policy, whose unknowns remain visible.

APFS sibling volumes share container capacity [S1]. ZFS datasets and thin-provisioned/virtual storage similarly need native pool/quota observations rather than summed mount statistics. Clones, snapshots and two folders on one volume do not become independent backups merely because they have different paths.

Each operation contract must name its atomic unit, idempotency scope, interruption checkpoints, resumable/reconcilable states, undo availability and irreversible boundary. A transaction across one package or local database is not an atomic transaction across several removable devices. Cancellation acceptance is separate from safe stop completion, especially during a blocked kernel/driver call. Quarantine can be undone before reclaim; permanently deleted bytes, tape overwrite and erase cannot be universally rolled back. Retain partial outcomes and evidence instead of promising universal reversibility.

## 4. Filesystem and host programme

All entries below are targets, not new support claims. A missing fixture remains unqualified; it must not be counted as a passing filesystem test.

| Family / native host | 2.4 target | Qualification and restrictions |
|---|---|---|
| APFS / macOS | First-class source, archive source, ordinary staging/replica and restore; four case/encryption variants | Native APFS disk-image volumes; real APFS encryption, container sharing, quotas/reserves, already mounted read-only snapshot inputs and clone semantics. Creating/managing snapshots is conditional N24-024. Encrypted disk-image wrapping is not APFS-volume encryption. |
| HFS+/HFSX / macOS | Native unencrypted readable/writable data-volume roles and explicit Apple preservation | Separate journaled/case variants on supported macOS builds; verify names, forks, Finder metadata and limits. Encrypted CoreStorage/HFS+ is a separate legacy/version-scoped cell. |
| Original HFS | Legacy-source and preservation workstream | Availability is host/driver dependent; do not promise current macOS write support. Linux HFS is documented as unmaintained and has unusual fork exposure [S3]. Qualify read-only ingestion before legacy export. |
| HFS+ / Linux | Read-only source qualification where the native driver is available | No forced journaled/locked-volume writes as the staging strategy; kernel documentation explicitly treats force as risky [S4]. |
| NTFS / Windows | Expand native qualification and preservation, including desktop hosts | ADS, ACL/principal behavior, reparse points, sparse files, long paths, sharing violations and per-directory case sensitivity [S6]. Linux ntfs3 remains a separate driver cell. |
| ReFS / supported Windows Server | Conditional native source/staging/replica/restore cell | Prove VHD/fixture availability, version and actual features. Current Microsoft tables include named streams/hard links and version-dependent EFS; removable media are not a supported ReFS deployment [S5]. |
| FAT32/exFAT / Windows, macOS, Linux | Portable-content roles with actual native driver evidence | File limits, time rounding, forbidden names and explicit metadata-loss reports. A Linux-driver result does not qualify the Windows/macOS driver. |
| ext4/XFS/Btrfs / Linux | Retain and expand native core matrix | Quotas, inode exhaustion, read-only/remount behavior, subvolumes, links, attrs and cross-driver restore. |
| ext2/ext3/F2FS/JFS / Linux | Conditional additional capability-tested cells | Fixture/driver availability first; Linux JFS does not establish AIX JFS2 compatibility. |
| OpenZFS / Linux and separately BSD/illumos | Conditional pool-aware logical workflow and named preservation cells | Version/kernel/module/dataset availability, quotas/reservations/snapshots/clones; platform ACL models differ [S7]. |
| UFS/UFS2 / FreeBSD or Solaris; Oracle ZFS / Solaris | Specialist-host qualification track | Native inspection, no-replace and metadata adapters; Linux UFS access is not native Solaris fidelity [S8]. |
| JFS/JFS2 / AIX; GPFS/Storage Scale | Specialist-host/cluster qualification track | Exact OS/client/kernel/cluster and HSM recall behavior; IBM maintains versioned support matrices [S9]. |
| SMB/NFS and cloud/HSM-backed files | Protocol-specific candidate cells | Reconnect, stale handles, server restart, credentials, locking, cache semantics and placeholders/recall. A share hides some underlying filesystem facts. |
| ISO9660/UDF/optical and other read-only media | Explicit readable-source/archive-source candidates | Burning/finalizing optical media is a separate adapter, not implied by mounted reads. |

For native Apple/Windows fixtures, use owned disk images/VHDs with bounded sizes and cleanup identities. For Linux, use owned loop images or file-backed pools. Prove fixture provisioning first. Never substitute a folder named after a filesystem, a mocked mount label, or a skipped format command for native qualification. Record runner image/build and actual tool versions; hosted runner availability can change.

## 5. Names and preservation must precede broad migration claims

Preserve original source names and an unambiguous manifest representation. Before restoring, assess actual target comparison and representation: case behavior, Unicode equivalence, byte/code-unit component limits, total path length, forbidden names, trailing dots/spaces and file-versus-directory conflicts. NTFS case sensitivity may vary by directory [S6]. Apple's archived Unicode rules are useful fixture inputs, not a reason to hard-code an obsolete Unicode version [S12].

Offer explicit policies: exact restoration where supported; preserved sidecar/portable representation for unsupported native metadata; or acknowledged omission with a complete machine-readable loss report. Never silently normalize, rename or discard. If a reversible export mapping is offered, preserve its original-name map and collision proof; do not alter the sealed source archive.

An Apple profile should enumerate data forks, resource forks, FinderInfo, selected extended attributes, timestamps, flags and ACL semantics. Apple exposes these separately in copyfile/AppleDouble APIs [S2]. Large forks/streams need bounded streaming objects and hashes, not unbounded base64 in a small metadata field. Copying only the data fork can leave vintage files unusable.

A Windows profile should explicitly enumerate ADS, security descriptors, supported attributes, hard-link topology and sparse extents. EFS, reparse points and cloud placeholders need their own handling and permission/recall policy. Do not claim encrypted-file fidelity simply because the current account can read plaintext. Linux/BSD ACL and xattr namespaces also require explicit qualified profiles. Ownership/principal mapping must be reviewed; mode bits alone are not a cross-platform ACL mapping.

Define which attributes are mandatory, optional, unsupported or deliberately omitted; verify the requested result after restore. Archive metadata should be inspectable on a different host even when that host cannot apply it. Required features must survive standalone recovery and reject unsupported readers cleanly.

## 6. LTFS and sequential media

LTFS is appropriate for sequential source/archive reads and sealed archive output, with a different lifecycle from a random-access staging disk. The 2.3 mounted-LTFS publication adapter is experimental and Linux-only. Generic readable source/archive access is a different capability; macOS/Windows publication needs separate adapters and gates. Apple filesystem expansion does not establish those adapters. IBM documents that ordinary fsync/fdatasync/sync do not initiate its LTFS index sync [S10]. It also documents append-based overwrite and deletion that does not reclaim recorded tape capacity [S11].

Keep these states distinct: data accepted; archive manifest/commit validated; current mounted readback verified; implementation-specific index sync/finalization confirmed; safe unmount completed; observed medium reload/remount; fresh post-remount readback verified. Do not overwrite the existing logical commit meaning with an unproven physical claim. Driver-specific sync adapters require explicit version/command/xattr evidence and error handling. A typed operator note is not machine-observed unload/reload.

Define named evidence levels rather than a single tape-verified flag: mounted_readback, index_finalized and post_remount_readback. **Proposed 2.4 default and minimum for counting an LTFS copy toward irreversible staging reclaim:** confirmed implementation-specific index finalization plus observed remount/reload and fresh full readback. The first two evidence levels alone remain ineligible for that retention decision. Operator notes supplement evidence; they do not automatically promote its level. Preserve the operator's explicit required-copy policy, but do not let a lower durability level satisfy it silently. Unsupported finalization/remount observation keeps the copy visible and usable for recovery while retaining staging. Relaxing this minimum requires a separately reviewed policy decision, not an unchecked setting.

For staging requested on LTFS, N24-025 owns a dedicated sequential sealed-staging mode, conditional on its design and qualification gate. Keep SQLite, journals, mutable manifests and scratch on qualified random-access storage. Packages may be produced through bounded disk spooling and appended as complete sealed groups, with full recovery and uncertain-tail reconciliation. Do not enable ordinary disk staging/expanded restore on tape by deleting the current role guard. Expanded files to LTFS, if desired, need a separate export lifecycle and metadata-loss contract. N24-006 finalization work alone does not deliver this staging mode.

For source tapes, separate cheap index/catalogue inspection from payload reads and report positioning/loading waits. Measure open/seek/read passes and avoid unrelated interleaving. A single-drive tape-to-tape migration needs staging or explicit swaps; a two-drive stream is a different resource/safety test.

Media support must distinguish transport, drive identity/firmware, cartridge, density/recording format, partitions, capacity, write-protect/WORM status, block mode and supported read/write operations. Existing LTO profiles do not establish DDS/DAT, DLT/SDLT, AIT or IBM 3592 operation. Add such families only with primary compatibility data and actual named adapter/reader tests. Cleaning, unknown and incompatible media must never be treated as ordinary writable cartridges. No automatic erase, append, robotics or key-custody promise is hidden in a copy option.

## 7. Bulk duplication, migration and adoption

Build on the existing verified copy-of-copy primitive.

**Duplicate:** preserve encoded packages and sealed package receipts, create independent destination/replica evidence, and verify each target. Copying an archive does not require decoding/recompressing its payload. Metadata-only inspection does not become a verified copy.

**Migrate unchanged archives:** move the replica location/media or outer copy protocol while preserving package bytes. Keep source archives until the destination coverage and selected durability policy pass. Removing a source replica is a later explicit retention action.

**Transform an archive:** a codec, preservation, package layout or on-media format change creates a new archive generation/identity with lineage and an independently verifiable logical-content equivalence report. It must never rewrite a sealed source in place. Decode/re-encode paths must bound scratch, handle absent decoders and preserve names/metadata under the selected profile.

**Adopt existing archives:** create a read-only external-archive catalogue or explicitly import validated plan evidence. Do not invent original source observations, source paths that authorize build writes, or old execution approvals. Recovery, duplication and inventory should work from a fresh workspace.

A batch manifest should freeze explicit archive roots/catalogue digests, selected package closure, intended target replicas, policy and requested transformations. A durable parent job owns bounded child operations. Each child obtains a current review and capacity reservation. Success on one target remains valid when another target fails, but the parent reports incomplete coverage. Retry reuses only verified matching work. Support dry-run, per-item diagnostics, deterministic resume, offline media waits, source/output overlap rejection and a final coverage matrix.

Start with dependable sequential execution. Optional local concurrency can follow a resource graph: one writer per tape/medium, shared allocation-pool reservations, CPU/codec and RAM budgets, shared-controller considerations, bounded fan-out queues and cancellation propagation. Default concurrency remains conservative until measured. Multi-host scheduling is a separate operating model.

## 8. Progress, CLI/GUI agreement and operator polish

Create one operation registry describing argument schema, defaults, preflight, approval requirement, execution, progress, result, retry and resource needs. Direct CLI, queued CLI and HTTP must use it. This addresses the demonstrated transport approval divergence; generating an attractive GUI alone does not close it.

Create one progress view with job/attempt/phase, source and target labels, files/directories, read/encoded/written/verified bytes, known or unknown totals, active/waiting elapsed time, heartbeat, last actual progress and specific wait reason. CLI and GUI derive time from the same evidence, including restart/clock-change rules. A coordinator heartbeat shows that its status/control loop responded. A worker checkpoint shows that execution reached a cooperative boundary. Neither establishes new device I/O; only the named counter or verification evidence does. Show a wait reason when instrumented or observed; otherwise show the last known operation and an unknown reason. Inactivity cannot diagnose SQL, network or a blocked kernel call. Do not fabricate total percentages or ETAs.

Decouple bounded live status and durable control acceptance from the contended work journal. Persist attempts and important checkpoints; avoid an unbounded database event for every chunk or a full job-history scan on every poll. Use monotonic timing within a live process and explicit clock/process epochs for persisted evidence.

Add read-request deadlines and a stale-connection watchdog. The current fetch path can wait indefinitely and prevent rescheduling. Test stalled headers and response bodies, bound overlapping reads and preserve uncertain mutation outcomes for durable-ID reconciliation rather than automatic replay. Active and awaited jobs must be tracked independently of the latest-100 history page; test an older running/awaited job among at least 150 historical rows. A paginated absence is not proof that a job disappeared.

Compact status polling must omit unchanged historical event rings and use cursor-based event retrieval. The current count ceiling can reach 100 jobs times 200 retained events, or 20,000 event records per poll; actual wire bytes were not measured. Measure filled-ring serialization, transfer, parsing and rendering. Keep historical evidence retention separate from polling efficiency. Read/control responsiveness and usable lightweight settings/reviews must improve even while payload execution remains sequential; optional parallel-device scheduling is not a dependency for these corrections.

**Proposed controlled-fixture targets, to calibrate and record:** heartbeat age normally at most 2 seconds; stop-request acceptance under 1 second during an injected database lock; visible progress updates at most 1 second apart while the CPU/read loop can cooperate; stable focus/scroll across 100 polling cycles. These are design targets, not measured guarantees for blocked kernel calls or arbitrary storage.

Use keyed DOM updates so polling preserves focused controls, expanded details, text selection and scroll. Distinguish confirmed completion, partial success, waiting, cancellation requested, interrupted, failed and stale/disconnected status in text and icons. Test keyboard-only operation, native/fallback dialogs, 200% zoom, narrow screens, reduced motion and screen-reader announcements. Actual assistive-technology tasks supplement automated assertions.

Keep the four workflow stages, with persistent Jobs and Settings access. Give each review a readable summary of exact sources, targets, preservation/loss, required/available space, verification and recovery action; put raw JSON behind disclosure. Support saved presets, atomic draft Save/Cancel, reset-with-scope, units, origins and effective options. A copyable CLI command should represent the same reviewed operation without leaking tokens or silently broadening a selection.

Current explicit GUI package inputs have a 1,000-ID default limit; source-based build selection caps at 10,000 packages and collects 100-row pages. Some advanced per-job policy choices require changing saved workspace defaults. Replace arbitrary client selection ceilings with bounded server-side frozen selection receipts where needed, show exact selected coverage, and test that per-job overrides do not change future defaults. These are selection/option contract changes, not merely larger text boxes.

Error messages must name the failed condition, preserved state and safe next actions. Unknown capability, unsupported operation, permission denial, read-only mount, full volume and changed identity are different diagnoses. Diagnostics should export a bounded, redactable support bundle with versions, capability facts and relevant job events, never secret keys or an entire private file listing by default.

## 9. Efficiency and maintainability

The reviewed runtime/UI source comprises 58 files and 27,458 physical lines under the measured extensions; recovery.py is 1,905 lines and app.js 1,883 lines/188,160 bytes. These are inventory facts, not proof of bloat or a performance defect. The independent reader's self-contained delivery is intentional.

Instrument before restructuring: physical enumeration, metadata stat, hashing, database insertion/finalization, planning, verification, copy, restore, codec work, UI query/render cost and tape positioning separately. Record syscall/read counts, elapsed/CPU time, RSS, DB/journal/temp bytes, queue width, event count, cancellation acceptance and stop latency. Use warm/cold labels honestly; do not compare different hosts as a controlled speedup.

Benchmark shallow-wide and deep trees, millions of tiny files, large files, millions of directories, inaccessible entries, Unicode names, slow metadata, sparse files, actual hashed scans and Everything export/reconciliation. A fixed path cache does not bound the scanner's whole frontier or all result state. Add a bounded traversal strategy only after measurements identify the offending structure.

Retain immutable-summary caching, streaming manifests and bounded pages. Reduce repeated reads only when equivalently strong evidence survives: hashing while reading source bytes is useful; removing destination readback is not an acceptable shortcut. Consider native fast-copy/reflink APIs behind capability checks, but record shared extents and never count a clone as independent media. Preserve source-change and no-replace checks.

Everything stays disabled by default. Readiness, index coverage, offline roots, exclusions, journal reset/overflow and stale inventory must remain explicit. Size/mtime equality alone is not content proof. Incremental scanning needs a validated continuous change history with fallback to full reconciliation when that history is missing. Do not auto-enable a service or silently accept an incomplete index for a full-coverage archive.

Decompose only the interfaces whose duplication caused divergence: action metadata, storage capabilities, progress views and UI components. Preserve generated standalone-reader delivery, ES5 bootstrap/ES2017 application contracts, CSP, source protection and archive fixtures. Avoid a wholesale framework/language/database rewrite without evidence that it solves a measured constraint.

## 10. Implementation sequence and acceptance IDs

All N24 items are OPEN. Dependencies, not dates, define the sequence.

| Wave | IDs | Deliverable and exit gate |
|---|---|---|
| A — correctness and status | N24-001–004 | Regressions first for restored-output verification, all approval handoffs, foreground exit codes and early storage-role registration/init. No false verified/complete status in injected failure cases. |
| B — shared contracts | N24-005–009 | Coverage/capacity/pool identities, LTFS finalization policy, progress/control separation, stable Jobs rendering and a shared capability/operation registry. |
| C — native interoperability | N24-010–012; conditional N24-024 | Native Apple/Windows/Linux cells and explicit names/metadata profiles. Reading already mounted snapshot inputs is separate from optional snapshot creation/ownership adapters. Readable unknowns remain distinct from qualified fidelity. |
| D — archive fleet workflow | N24-013–015, N24-021–022, N24-025 | Batch copy, adoption/migration, bounded local resource ownership, explicit reconnect-journal recovery, offline catalogue and verification lifecycle; sequential LTFS staging has a separate design/qualification gate. |
| E — operator and performance | N24-016–017, N24-023 | Measured scanner/query/UI improvements, clear settings/reviews/errors, bounded journal/history storage. Can run alongside C/D after contracts stabilize. |
| F — adversarial qualification | N24-018–020 | Interface/role/failure matrices, distribution and independent-reader gates, real operator walkthroughs, and separately labeled physical media cells. |

### Acceptance backlog

| ID | Priority | Required result |
|---|---|---|
| N24-001 | P0 | Ordinary and standalone restore reread destination bytes before success/publication; mutation/truncation/identity/cancel controls pass. Read back before restrictive final modes or through retained readable handles; mode-000 files/directories remain restorable. |
| N24-002 | P1 | Every approval-requiring direct/queued/GUI action uses the same current reviewed-approval contract; transport retry never gains uncertain native-write replay. No new prompts are implied for ordinary scans/settings. |
| N24-003 | P1 | Foreground job failure/cancel/wait has explicit documented exit/result semantics; enqueue-only acceptance stays distinguishable. |
| N24-004 | P1 | Workspace/scratch/staging/restore/replica roles checked before side effects; safe wrong-kind empty-registration repair. |
| N24-005 | P1 | Collection readiness budgets expanded output and session state; APFS/ZFS/shared pool quotas/reservations cannot be double-counted. |
| N24-006 | P0 | Named LTFS evidence levels; default/minimum reclaim eligibility requires confirmed index finalization, observed remount/reload and fresh full readback, alongside the explicit copy-count policy. |
| N24-007 | P1 | Hash byte progress, distinct coordinator/worker/counter liveness, bounded status reads, request deadlines and independent durable stop acceptance. |
| N24-008 | P1 | Keyed Jobs rendering, active/awaited jobs independent of history pagination, and real-browser keyboard/focus/zoom/reconnect/accessibility tests. |
| N24-009 | P1 | Versioned capability and operation descriptors with truthful unknowns, role-specific reasons and identical CLI/GUI option semantics. |
| N24-010 | P1 | Native APFS four variants and HFS+/HFSX cells; original HFS separately scoped; fixture availability is reported honestly. |
| N24-011 | P1 | Target-aware names plus explicit Apple/Windows/Linux metadata profiles; streamed forks/ADS, loss mapping and standalone decoding tests. |
| N24-012 | P1 | Additional native FS/driver cells with exact host/version records; AIX/Solaris/Storage Scale/BSD remain separate specialist gates. |
| N24-013 | P1 | Immutable durable batch replication manifests, per-target readback, partial success and resume without duplicate logical work. |
| N24-014 | P1 | Fresh-workspace external catalogue/adoption and migration lineage; byte-preserving copy distinguished from transformation. |
| N24-015 | P2 | Optional bounded local concurrency with per-medium/resource locks and shared capacity; sequential mode fully works first. |
| N24-016 | P1 | Physical-scan and topology benchmarks; bounded traversal/query/event memory; no unsupported whole-system speed claims. |
| N24-017 | P1 | Readable reviews/settings/error recovery and bounded redacted diagnostics; per-job overrides and large frozen selections; documented CLI/GUI operation parity. |
| N24-018 | P0 | Failure injection, parser fuzz/property tests, adversarial transitions and cross-interface contracts cover new and repaired paths. |
| N24-019 | P1 | Reproducible release artifacts, clean-room readers, signed provenance decision, complete tutorial and operator acceptance evidence. |
| N24-020 | P1 gate | Named physical drive/media/controller tests where claimed; simulation and unavailable hardware stay separately labeled. |
| N24-021 | P1 | Reviewed rollback/rebase protocol for pending staging reconnect after another changed-identity remount; preserve all prior evidence. |
| N24-022 | P2 | Offline archive/media catalogue and explicit scrub/reverify/repair-copy workflows with missing-media and stale-evidence reports. |
| N24-023 | P1 | Bounded event/history/temp growth and recoverable evidence export/compaction; never silently purge authoritative receipts or active state. |
| N24-024 | P2 | Qualified APFS/VSS or other snapshot-source adapters with ownership, privilege, nested-volume and application-consistency limits. |
| N24-025 | P2 gate | Dedicated sequential LTFS sealed-staging contract: bounded disk spool, complete-group append, local mutable state, index finalization, uncertain-tail reconciliation, independent recovery and explicit unsupported-host results. |

P0 is a correctness/release blocker, P1 is required operator/interop work for its advertised scope, P2 is an extension after dependencies. A specialist support cell can remain unqualified without falsely marking its gate passed; the published support matrix must match what actually ran.

**Proposed core 2.4 scope:** demonstrated defect fixes; shared role/operation/progress contracts; native APFS/HFS+ and improved existing Windows/Linux qualification; explicit names/preservation profiles; sequential bulk duplication and external-archive catalogue/migration; usable CLI/GUI settings and diagnostics; and measured performance/regression gates. Specialist hosts, optional concurrency, additional snapshots and sequential LTFS staging enter the released support matrix only when their own contracts and fixtures pass. If a conditional item cannot be delivered, report it as deferred before release, not implemented or implicitly covered by the core work.

## 11. Qualification that goes beyond adding test counts

Build a requirement-to-evidence matrix, not a quota of tests. Pairwise combinations can control the broad space, but high-risk boundaries need direct cases: restored-byte verification, every publication/commit boundary, source/output overlap, wrong-medium identity, archive feature negotiation, parser bounds, loss policies and irreversible reclaim eligibility.

For every implemented operation, test direct CLI, queued foreground/background CLI, GUI/HTTP and the standalone reader where applicable. Check normalized arguments/defaults, approval scope, side effects, terminal state, exit code and evidence. Include explicit false/zero values, stale settings revisions, stale approvals, two sessions, workspace switching, follower disconnect and idempotency reuse with different arguments.

Failure points include before/after marker creation, each package/member publication, catalogue/receipt update, parent directory flush, database commit, LTFS index sync, unmount and final completion receipt. Inject exceptions and actual process termination. Test read/write/close/fsync failures, short I/O, corrupted bytes, ENOSPC, EDQUOT, inode exhaustion, locked files, permissions, readonly targets, source mutation, changed identity, symlinks/hard links/reparse points, foreign partials, codec/PAR2 absence/failure and missing required features. VM power-cut tests and real-device disconnect tests are separate evidence levels.

Test hostile archive inputs: traversal, invalid encoding, duplicate/colliding paths, huge/deep manifests, PAX length contradictions, expansion bombs, unknown required features, malformed parity/transport tails and bounded external-tool output/time. Use independent TAR/metadata oracles where possible. Fuzzing needs retained seeds, resource limits, corpus and failure artifacts; passing a generated corpus does not prove every input safe.

Retain the local-operator security boundary and test request-origin/authentication rules, CSRF protections, escaped filenames/errors, command argument construction, tool discovery, permissions and diagnostic redaction. Do not turn a local GUI into a remotely exposed multi-user service implicitly. Network service accounts, roles, remote authorization and distributed custody require an explicit threat/administration model. Release provenance should document dependency/tool versions, build inputs, checksums and the chosen signing/attestation policy without implying that an unsigned checksum file authenticates a publisher.

For batch migration, inject one failing child among successful copies, a missing medium, same destination chosen twice, shared-pool exhaustion, source/target overlap, wrong recording type, process death and retry. Verify exact selected coverage and fresh-workspace restoration with original sources/workspace removed. Distinguish full content readback from metadata-only catalogue verification.

Proposed performance gates should be calibrated on fixed fixtures/hosts: record repeated medians/tails, byte and syscall counts, RSS and database growth; investigate material regressions rather than blessing a synthetic number. Do not weaken durability, source-change checks or destination readback to meet a throughput target. Test a deliberately stalled dependency so progress can say waiting rather than imply that bytes are moving.

Native browser gates must test stable focus during active polling, partial/waiting/error/retry states and large paged data, not just screenshots of the successful route. Observe an operator completing scan → plan → multi-disk staging → duplicate/migrate → disconnect/reconnect → restore, including a mistaken destination and a controlled failure. Record task completion and confusing points; revise screenshots/tutorial from the exact release source after fixes.

## 12. Release and handoff

Before a 2.4 tag: close P0 findings with original-failure regressions; preserve 2.3 and older archive fixtures; run affected native gates throughout development and the complete declared release gates on the final source; publish the exact support matrix, failures/skips, native fixture provenance and independent-reader results. Recheck actual public assets against qualified distribution hashes. Signing/provenance requires a real identity/key/attestation policy; checksums alone remain integrity comparisons.

Do not rush unrelated robotics, distributed scheduling, raw-filesystem repair, bootable system imaging, encryption/key custody or automatic destructive media administration into this release. They need their own threat/recovery contracts and actual resources. Their absence must be visible before an operator commits to a workflow.

### Instructions for the next development turn

1. Read AGENTS.md, this plan, the two code audits, filesystem research and evidence README. Verify current main/dev against the reviewed baseline; preserve any later user work.
2. Start with N24-001–004 in small verbose dev commits. Convert each supplied reproducer into a meaningful regression before changing behavior. Keep failure evidence and record the new passing result separately.
3. Implement shared operation/capability/progress contracts before new UI settings or broad adapters. Keep archive required-feature versions separate from product/workspace versions.
4. Add native fixture provisioning and qualify one operation/role cell at a time. Use exact filesystem/driver facts, never labels or mocked facts as native proof.
5. Preserve originals and keep all destructive/retention operations explicit. Do not automatically issue tape format/erase, repair unknown markers or replay uncertain native writes.
6. Finish with the exact-source matrix and operator tutorial. Merge/release only after actual required gates pass; do not reinterpret skipped hardware as successful simulation.

The physical matrix still needs actual host OS/build, filesystem layouts, drive/enclosure and HBA/connection, firmware, LTFS implementation/settings and cartridge types. Those details gate hardware-specific claims; they do not block the demonstrated software fixes or native image-backed qualification work.

## Primary references

- **S1:** [Apple Disk Utility filesystem formats and APFS variants/space sharing](https://support.apple.com/guide/disk-utility/file-system-formats-dsku19ed921c/22.7/mac/27).
- **S2:** [Apple-maintained copyfile/AppleDouble interface](https://github.com/apple-oss-distributions/copyfile/blob/main/copyfile.3).
- **S3:** [Linux kernel HFS documentation](https://www.kernel.org/doc/html/latest/filesystems/hfs.html).
- **S4:** [Linux 6.2 HFS+ mount-option documentation](https://docs.kernel.org/6.2/filesystems/hfsplus.html), versioned source; actual tested kernel must be pinned separately.
- **S5:** [Microsoft ReFS overview and version-dependent feature table](https://learn.microsoft.com/en-us/windows-server/storage/refs/refs-overview).
- **S6:** [Microsoft per-directory case sensitivity](https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity).
- **S7:** [OpenZFS ACL and extended-attribute models](https://openzfs.github.io/openzfs-docs/Basic%20Concepts/Datasets/ACLs.html).
- **S8:** [Oracle Solaris 11.4 filesystem overview](https://docs.oracle.com/cd/E37838_01/html/E66174/gpknc.html).
- **S9:** [IBM Storage Scale support FAQ](https://www.ibm.com/docs/en/storage-scale?topic=STXKQY%2Fgpfsclustersfaq.htm).
- **S10:** [IBM Storage Archive SDE 2.4.8 LTFS sync operation](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-sync-operation).
- **S11:** [IBM LTFS overwrite/erase and capacity semantics](https://www.ibm.com/docs/en/storage-archive-sde/2.4.8?topic=tips-overwriting-erasing-file).
- **S12:** [Apple archived APFS FAQ](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/APFS_Guide/FAQ/FAQ.html), explicitly retired; historical test-case guidance only.

Vendor pages can change. Their general constraints do not replace exact-version execution evidence. Audit findings refer to the immutable baseline commit linked above; implementation work must produce new evidence.
