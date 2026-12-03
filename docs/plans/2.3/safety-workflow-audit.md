# Archivist: multi-volume workflow, durable jobs and recovery audit

**Review date:** 2026-12-02, Australia/Melbourne (AEDT).  
**Reviewer:** GPT-6 Astra Pro, review and planning mode.  
**Pinned baseline:** [`e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6`](https://github.com/Julesc013/archivist/tree/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6), Archivist 2.2.0.  
**Scope:** many source disks, several staging disks, heterogeneous destination sets, durable jobs, audit, interruption/recovery, compatibility and SQLite runtime policy.  
**Authority:** review and planning only. No repository source/test edits, commits, issues or releases were made. One bounded same-path registration reproduction used owned temporary directories outside the checkout and was cleaned. This document is also outside the checkout.

## Executive recommendation

Make **2.3 the durable, local multi-volume workflow release**. Its essential additions are separate identities for media and attachment paths, a durable job coordinator, an artifact-location registry, and checked allocation across several staging volumes. Extend the existing immutable packages, recovery kits, reviewed approvals and publication journals.

Keep raw-tape writing, spanning encoded objects across cartridges, robotics, and multi-host execution behind the separately qualified 3.0 work. Necessary raw-tape safety decisions already exist in the repository's design specification; those are not implemented writers or readers.


> Synthesis note: this independent audit used “3.0 work” as a suggested scope boundary. The combined development plan makes the version decision depend on compatibility: an additive, qualified raw-tape feature may ship in 2.x; 3.0 is reserved for an actual public-contract break. The qualification gates below remain applicable regardless of release number.

The facts below describe the pinned source or an explicitly executed experiment. Architecture and policy sections are **proposals**, not claims about features already shipped.

## 1. Current implementation and material constraints

### 1.1 Reproduced limitation: different media at one mount path

The current schema conflates a registered destination with its current attachment path:

```sql
destinations(..., path TEXT NOT NULL UNIQUE, ...)
```

`destinations.register()` writes a medium marker before inserting its destination record. Its SQL handles conflict on `id`, but a different medium at an already registered `path` violates the separate uniqueness constraint.

Sources: [`source/store.py`, `SCHEMA`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py); [`source/destinations.py`, `register()` and `check_destination()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/destinations.py).

#### Executed reproduction

This used shipped `Application.call("destination", ...)` operations, an owned `TemporaryDirectory` under `/workspace`, and ordinary directories. It did not mount devices, use tape hardware, modify source code, or modify a user's files.

1. Create a temporary workspace and an ordinary directory representing medium A.
2. Register A with `kind="disk"` and an explicit synthetic `media_id`.
3. Rename A's directory aside.
4. Create a different empty directory at A's former path to represent medium B.
5. Register B through the same application operation, at the same path, with a distinct media ID.
6. Inspect destination records, both markers, operation history and SQLite integrity.
7. Ask the existing destination guard to check A while B occupies the path.
8. Restore A to the path and re-register it.

Observed output:

```json
{
  "second_registration_error": {
    "type": "IntegrityError",
    "message": "UNIQUE constraint failed: destinations.path"
  },
  "registered_destination_count": 1,
  "stored_destination_is_A": true,
  "stored_path_unchanged": true,
  "A_marker_unchanged": true,
  "B_marker_created_before_database_failure": true,
  "B_marker_distinct_id": true,
  "A_guard_with_B_attached": {
    "code": "DEST_CHANGED",
    "message": "Destination identity or marker changed; no write was started",
    "detail": {}
  },
  "sqlite_integrity": "ok",
  "failed_operation_recorded": true,
  "A_re_registration_after_reconnect": true
}
```

**Interpretation:** the wrong-medium guard works. The demonstrated limitation is registration and workflow continuity, not silent writing to the wrong medium or database corruption. B retains a newly created marker without a corresponding destination row. Rotating cartridges through one LTFS mount point, or removable disks through one drive letter, therefore needs an explicit volume/attachment model and a registration reconciliation protocol.

The fixture was cleaned. `git status --short` was empty afterward.

### 1.2 One-root builds and retained staging

`builds` has one unique `path`. `artifacts.preflight_build()` and `build()` work on one output root and its owned marker/recovery kit. Selected packages can be built while unrelated source disks are offline; that existing capability should be preserved.

`capacity.staging_requirement()` explicitly budgets all selected packages retained in a build, including pending artifacts, manifests, receipts, parity and set overhead. It is not a largest-package-only rolling-buffer estimate. Rolling staging and eviction are new capabilities with additional correctness requirements.

Sources: [`source/artifacts.py`, `preflight_build()`, `build_package()`, `build()`, `publish_bundle()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py); [`source/capacity.py`, `staging_requirement()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/capacity.py).

### 1.3 Allocation is already multi-media; measured resolution is single-build

`planning.allocate()` already supports heterogeneous disk/LTFS bins with separate capacity, reserve, occupied space and maximum-file limits. It keeps complete payload groups together with their required directory metadata, charges duplicated metadata and recovery-kit costs per medium, and does not claim globally optimal packing. Preserve this useful accounting.

However, `allocation_packages()` uses this query when no explicit bundle is supplied:

```sql
SELECT * FROM builds
WHERE plan_id=? AND state IN ('COMPLETE','PARTIAL_PLAN')
ORDER BY updated DESC,id DESC LIMIT 1
```

It fills one receipts dictionary from that one bundle. Packages lacking receipts use conservative estimates. If the selected/latest bundle is offline, it does not search every other build or staging location for measured copies. An explicit bundle also supplies only one root. `allocate_plan()` invokes this resolver once, then invokes the allocator.

Keep evidence labels accurate: measured allocation uses sealed catalogue/receipt evidence and checked object lengths. It does not claim to freshly rehash every payload during allocation. Copying subsequently performs stronger checks.

Source: [`source/planning.py`, `allocate()`, `allocation_packages()`, `allocate_plan()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py).

### 1.4 Shared application service, non-durable web queue

CLI and HTTP already share `Application.call()`. Write actions take the cross-process workspace writer lock for the whole mutation, including long-running I/O, and record operation outcomes. Primary-error preservation during rollback or operation-journal failure is implemented.

The web queue is different evidence:

- `web.Tasks` uses `ThreadPoolExecutor(max_workers=1)` and an in-memory task dictionary.
- It admits up to 16 queued/running tasks and prunes terminal task history above approximately 100 records.
- Queued work has no durable operation row until execution starts.
- Task IDs are not persisted job/attempt relationships.
- `Store.operation()` marks prior running operations interrupted when the next write starts; there is no general startup queue/reconciliation engine.
- Web cancellation can be `CANCELLED` while its stored operation is `FAILED` with a cancellation error.
- `Progress` retains a 200-event memory ring; the application persists only the last 50 events on failure. Successful progress history is not a complete durable audit.
- Settings currently support appearance, view and selected plan/snapshot, not a unified execution-policy registry.

Increasing the HTTP executor's worker count would not establish safe parallel execution while the application still holds one workspace writer lock across each entire operation.

Sources: [`source/application.py`, `Application.call()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py); [`source/web.py`, `Tasks`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/web.py); [`source/store.py`, `operation()`, `finish()`, `set_setting()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py); [`source/progress.py`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/progress.py).

### 1.5 Existing recovery protocols worth extending

The current application has owned publication journals, sealed recovery kits, checked no-replace publication, explicit reviewed staging reconnect, and reconciliation when filesystem publication precedes database registration.

`build_rebind.preflight()/run()` validate a sealed set and, after approval, read back payload/member/parity data before updating marker and database state. Unknown or unsealed data refuses. It also exposes two real boundaries: a missing previous database catalogue digest cannot prove that a selected copy is the latest generation, and a second remount during a pending reconnect can invalidate its recorded identity and require further reconciliation.

An improvement for 2.3 is to preserve the last accepted catalogue digest in an immutable generation record. Starting or failing build continuation currently overwrites `builds.detail`, which can remove the prior external catalogue anchor. Do not conflate job status details with historical content evidence.

Replica verification distinguishes readback, after-remount and independent readback contexts, but the latter contexts can be operator-declared; the code does not claim physical tape qualification. Replica history currently searches operation argument JSON using `LIKE`, which should become indexed relationships as event volumes grow.

Sources: [`source/kit_publication.py`, `inspect()`, `recover()`, `publish()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/kit_publication.py); [`source/build_rebind.py`, `preflight()`, `run()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/build_rebind.py); [`source/destinations.py`, `reconcile_replica()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/destinations.py); [`source/replicas.py`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/replicas.py).

## 2. Proposed 2.3 domain and storage architecture

| Model | Responsibility |
|---|---|
| Medium/volume | Durable identity, label, role, capacity policy and verification history, independent of current path. |
| Attachment | Current endpoint/path, observed filesystem identity, binding epoch and capabilities. A drive or mount point is not a cartridge. |
| Capacity domain | Shared free-space accounting; two directories or subvolumes must not create fictitious extra capacity. |
| Artifact descriptor | Immutable encoded hash plus manifest, receipt, codec and preservation evidence. |
| Artifact location | Where an artifact copy is expected, whether its medium is online, and the last verification observation. |
| Archive job/group | One immutable plan plus requested outputs, policy and component sets across volumes. Preserve existing single-root build semantics. |
| Placement revision/reservation | Complete-object assignments, the evidence supporting their sizes, and reserved capacity. |
| Job/step/attempt/event | Durable intent, execution attempts, lifecycle history and reconciliation outcomes. |

The existing model already defines encoded identity by SHA-256 and deliberately stores artifact evidence in receipts. A database registry should index this evidence without redefining identity or introducing automatic destructive deduplication/hard-linking.

Source: [`docs/specs/01-object-model.md`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/01-object-model.md).

An offline artifact's recorded measured size remains useful historical evidence; it is not proof of current availability or readability. Separate availability, integrity observations, evidence age and coverage. Detect cloned medium markers or ambiguous identities rather than silently adopting them.

### 2.1 Multi-staging operation

A job should resolve compatible artifacts across all staging roots, schedule complete packages onto suitable volumes, and preserve metadata dependency closure. Before build, reserve conservative space; after build, replace estimates with measured sizes and create a new immutable placement revision when required.

Keep artifact boundaries intact in 2.3. Splitting one compressed object across disks/cartridges introduces a separate transport/reassembly contract.

Default to retained staging. Rolling staging must be an explicit policy with evidence that its required external copies exist. Do not infer the operator's acceptable number of remaining copies. Never evict an artifact with an active lease, and never make source deletion part of staging reclamation.

Once eviction exists, staging behaves as a cache. Its local catalogue must describe resident objects honestly; it cannot claim a complete local archive set after deleting constituent payloads. Record retirement and external locations separately, while final replicas remain immutable.

## 3. Proposed durable job and recovery protocol

### 3.1 States and shared settings

Persist jobs before acknowledging queue acceptance. Use the same stable job ID from CLI and GUI; retries create new attempts attached to a logical step.

Separate these dimensions:

- **Execution:** queued, running, waiting, pause requested, paused, cancellation requested, cancelled, interrupted, failed, succeeded.
- **Content evidence:** planned, encoded, readback verified, replicated, replica verified, degraded or incomplete.
- **Availability:** online, offline, wrong medium, missing or unknown.

Waiting must identify the cause: medium, capacity, resource or approval. Cancellation may leave valid completed objects and consumed destination space.

Freeze requested/effective settings, immutable plan revision, selected artifacts, destination identities and approval bindings into the job. One validated option schema should serve CLI, GUI and machine-readable capability output. Keep appearance preferences separate from execution policy; do not let compatibility settings silently weaken integrity rules.

### 3.2 Coordinator and resource ownership

Start with one local durable coordinator, short SQLite transactions and bounded I/O workers. Introduce concurrency only after explicit claims exist for destination writers, drives, shared capacity domains, source-read concurrency and compressor budgets.

A heartbeat timeout does not prove that a worker blocked in the kernel has stopped accessing a drive. Do not authorize a second writer solely because a lease expired. Require owner termination or reconciliation. Use stable idempotency keys and committed receipts to prevent duplicate committed effects; do not promise literally exactly-once execution of external actions.

### 3.3 Recovery sequence

1. Persist reviewed intent and an owned journal.
2. Create an owned temporary object or claim.
3. Write and perform the supported durability fences.
4. Verify content.
5. Publish immutable objects.
6. Commit catalogue state.
7. Retire the journal.

Filesystem publication may succeed before SQLite registration. Reconcile from matching owned receipts and identifiers. Preserve primary I/O failures if cleanup or audit persistence also fails.

At startup, classify interrupted work before retrying: committed, checked resumable prefix, foreign/unclaimed, corrupt, offline or uncertain. Names and database status alone are insufficient proof. Changed attachment epochs invalidate affected pending approvals without invalidating completed verified content.

This is a recoverable application protocol, not a universal atomic transaction spanning a filesystem, SQLite and physical media, and not an unconditional power-loss guarantee.

### 3.4 Durable audit

Persist lifecycle transitions and verification outcomes with job, attempt, medium and artifact references, effective settings digest, timestamps, and primary/secondary errors. Throttle ordinary progress snapshots instead of recording every byte callback.

Use indexed relationships for job/replica/volume histories. Export understandable audit records and their hashes. A hash chain is not inherently authenticated or tamper-proof; signatures, external anchoring and access control are separate requirements.

## 4. Multi-volume recovery and compatibility

Each destination should remain independently interpretable: local payloads, local catalogue, receipts, recovery instructions and required metadata. A global catalogue helps discovery, but losing the last cartridge must not make earlier cartridges uninterpretable.

Seal logical set intent before all encoded hashes exist if needed. Do not invent future artifact hashes. Later placement and completion evidence can be append-only; existing tapes should not need rewriting whenever another staging disk finishes.

A collection-level restore needs an owned partial session into a new destination, verified exact-once file coverage, and directory metadata applied at completion. It must handle wrong/missing/reordered media and resume the owned session safely. It must not weaken the current prohibition on merging arbitrary existing trees.

Source: [`docs/specs/03-bundle-format.md`, particularly REC-03](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/03-bundle-format.md).

### 4.1 Explicit version boundaries

The current workspace requires SQLite `user_version=1`. The exporter/importer validates this schema and the `AP20Workspace/1` format, with import disabling destinations and rebinding source authority. New execution/volume models need explicit schema evolution.

For 2.3:

- Freeze writers, create a verified original backup, migrate with integrity/foreign-key/domain checks, and publish the new workspace deliberately.
- Allow old releases to refuse newer workspaces safely; do not promise downgrade by opening a newer database in an older executable.
- Update evidence format descriptors and import checks; imported work must lose reusable approvals, leases and live attachment authority.
- Preserve old TAR/gzip/zstd payloads and existing archive-format readers.
- Version collection/job protocols separately from package formats.
- Preserve sealed recovery-helper bytes; do not silently upgrade old kits during migration.
- Retain Python 3.8 syntax/API support unless a separately justified compatibility decision changes it.

Do not conceal a materially different execution schema in miscellaneous JSON solely to keep the old schema version number.

Source: [`source/evidence.py`, `check_database()`, `export_workspace()`, `import_workspace()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/evidence.py).

## 5. Prioritized acceptance gates

| Priority | Required evidence |
|---|---|
| P0: identity | A → B → A at one endpoint; all media remain registered; wrong-medium refusal; marker-before-SQL interruption reconciles safely. |
| P0: allocation | Aggregate measured sizes across multiple staging volumes, including offline ones; avoid double-counting aliases/shared filesystems; charge metadata and recovery kits on every medium. |
| P0: interruption | Kill at every journal/write/fsync/publication/database fence; retry twice; stale approvals and owners refuse; no duplicate committed effect. |
| P0: limits | ENOSPC, EFBIG, read-only mounts, unplug and replacement; explicit unknown capabilities; no source modification or assumed compression capacity. |
| P0: durable workflow | Restart service/browser; attach through CLI; recover queue and cancellation state; identical effective settings, error codes and results. |
| P0: restore | Recover without sources/workspace/application; missing/wrong/reordered media; interrupted owned restore; exact file coverage and final directory metadata. |
| P1: concurrency | Independent devices progress concurrently; shared drives/capacity remain constrained; no unsafe lease stealing; bounded workers and database contention. |
| P1: eviction | Never remove the last policy-qualified copy or active transfer input; failed cleanup remains in space accounting. |
| P1: migration/audit | Checked upgrade/export/import; authority revoked on import; old sealed helpers unchanged; durable success and failure history. |

Engineering sequence: identity/schema → durable jobs/settings → artifact registry and multi-staging → bounded concurrency → rolling staging and collection restore.

## 6. Keep the physical tape boundary explicit

The accepted raw-tape design requires staged immutable artifacts, per-cartridge recovery metadata, explicit uncertain states and read-only reconciliation after ambiguous writes or robotics actions. It is design-only in the audited baseline.

A failed tape operation may consume capacity or leave uncertain physical position. Software cancellation cannot roll back those effects. A robot timeout may occur after a cartridge has moved. Neither event permits blind retry, rewind, append, erase or reformat.

File-backed simulators qualify protocol behavior, not physical drive/firmware/media behavior or unload/remount readback. Multi-host coordination, authenticated workers and enterprise access control likewise require explicit operating models and acceptance evidence beyond a durable local queue.

Source: [`docs/specs/09-raw-tape-design.md`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/docs/specs/09-raw-tape-design.md).

## 7. SQLite WAL-reset advisory: current exposure and proposed runtime policy

### 7.1 Official advisory, verified 2026-12-02

SQLite documents a rare WAL-reset race involving multiple connections to the same database and concurrent checkpoint/write activity. The fix is in 3.51.3 and newer, with upstream backports on the 3.44 and 3.50 branches. Passing an ordinary stress run cannot certify an unpatched library safe. This is an upgrade requirement for expanded concurrency, not evidence that Archivist has suffered corruption.

Official sources:

- [SQLite WAL documentation, section 11](https://www.sqlite.org/wal.html#the_wal_reset_bug).
- [SQLite 3.51.3 release notes, 2026-03-13](https://www.sqlite.org/releaselog/3_51_3.html): explicitly records the fix.
- [Upstream 3.44.6 branch/version check-in](https://sqlite.org/src/info/863c171b76cd36e0): preceding check-in records the writer/checkpointer race fix.
- [Upstream 3.50.7 branch/version check-in](https://sqlite.org/src/info/c7facf7ac58d2cda): preceding check-in records the same backport.
- [SQLite checkpoint API](https://www.sqlite.org/c3ref/wal_checkpoint_v2.html): checkpoint modes and their locking/blocked-result semantics.

### 7.2 Actual connection and checkpoint patterns

| Code path | Observed behavior | Relevance |
|---|---|---|
| `Application.call()` write action | Acquires `.writer.lock` before opening `Store`; holds it through commits, completion/error recording and `Store.close()`. | Serializes cooperative application mutation connections across threads/processes, including their automatic commit checkpoints. |
| `Application.call()` read action | Opens ordinary `Store` outside `.writer.lock`. | Concurrent database connections exist; these are not URI read-only connections. |
| `Application.__init__()` | Opens/closes `Store` under a separate `.initialise.lock`. | Initialization/configuration is not governed by the writer lock. On an existing workspace it normally makes no domain-data change. |
| `Store.__init__()` | Uses `sqlite3.connect(path, timeout=10)`, applies `query_only=0`, requires WAL and FULL synchronization. | Current runtime policy accepts SQLite 3.31+, including versions without this fix. |
| Checkpoint configuration | No explicit `wal_checkpoint`, `wal_autocheckpoint` override or background checkpoint worker found in shipped application source. | Normal automatic checkpoints are the relevant behavior; there is no intentionally concurrent application checkpointer. |
| Read dispatch | Reviewed branches query workspace state; duplicate reporting writes only a separate temporary database. | No workspace DML path was identified in those normal read operations. |
| Evidence export | Uses source connection under the writer operation, backs up into a separate owned database, then selects DELETE mode for that export target. | Two different database files; not two writers to the same workspace. |
| Import/legacy evidence reads | Uses URI `mode=ro`, `query_only=1`, and refuses a nonempty live journal. Import mutation is in a new owned temporary database. | Different ownership model from live workspace reads. |
| Standalone recovery/analytics index | Separate temporary database, one connection, no WAL mode selection. | Does not share the workspace's multi-connection WAL condition. |

Sources: [`source/application.py`, `Application.__init__()`, `call()`, `_read()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py); [`source/store.py`, `Store.__init__()/close()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py); [`source/util.py`, `locked()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/util.py); [`source/compat.py`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/compat.py); [`source/evidence.py`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/evidence.py); [`source/recovery.py`, `run()`/`prepare_paths()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/recovery.py); [`source/analytics.py`, `duplicates()`](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/analytics.py).

### 7.3 Exposure assessment

**Inference from source:** the existing application writer lock materially limits the advisory's race. It remains held across the entire commit call, including a checkpoint invoked by that commit, before another cooperative mutation can open and use its connection. No separate application checkpointer was found.

This is stronger than merely saying SQLite serializes write transactions: the application lock also covers work performed after an individual SQLite transaction releases its internal write lock.

Do not overstate it. Current reads and initialization still use writable handles outside that lock. Connection teardown can involve SQLite's internal cleanup/checkpoint machinery; its own locking normally protects that cleanup. The audit did not establish that such teardown is a reachable trigger here, and it would be misleading to claim that every unlocked read races a writer. External SQLite tools do not honor Archivist's sidecar lock, and a future parallel writer/checkpointer refactor could change the exposure materially.

**Conclusion:** a meaningful current mitigation, not a patched-runtime determination or proof of universal immunity. No WAL-reset corruption or triggering execution path was reproduced during this review. No probability estimate for Archivist is supportable from these observations.

The disposable in-memory runtime observation on this review host was:

```json
{
  "python": "3.12.16",
  "sqlite": "3.53.1",
  "sqlite_source_id": "2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9",
  "default_wal_autocheckpoint": 1000
}
```

This identifies the review host only. It is not evidence about the user's Python installation or every released CI environment. No workspace was modified for this observation.

### 7.4 Proposed precise 2.3 capability policy

Keep the Python syntax/API floor and SQLite safety status separate. Python 3.8 support does not require accepting an unpatched SQLite for arbitrary concurrent access. Inspect the library linked to the running interpreter, not a different `sqlite3` command found on PATH.

Record at least:

- Python version and actual `sqlite3.sqlite_version`.
- `SELECT sqlite_source_id()` and relevant compile/runtime capability evidence.
- WAL-reset fix status and its basis: recognized upstream fixed release, verified vendor backport, or affected/unknown.
- Effective database access mode and connection ownership.
- Observed journal, synchronization and read-only safety settings.

Recognized upstream version policy for this specific issue:

```python
version >= (3, 51, 3)
or (version[:2] == (3, 44) and version[2] >= 6)
or (version[:2] == (3, 50) and version[2] >= 7)
```

Branch membership matters: a plain `>= 3.44.6` test would incorrectly accept unpatched intermediate branches such as 3.45. Vendor backports that retain older version strings need recorded vendor/source provenance; absence of that evidence is unknown, not an invented patch determination. Passing UPSERT/backup/PRAGMA probes establishes capabilities, not this race fix.

| Runtime/access mode | Proposed decision |
|---|---|
| Known fixed upstream runtime, or independently verified vendor backport | Permit the qualified multi-connection policy, with one owner for writes/checkpoint scheduling and true read-only query connections. |
| Unpatched/unknown linked SQLite, but the full single-owner compatibility contract is enforced and qualified | Permit explicit serialized-database compatibility mode. Keep I/O concurrency separate from database concurrency. |
| Unpatched/unknown runtime and requested multi-connection writers/checkpointers | Refuse that mode before opening the live workspace; explain the runtime remediation and compatibility option. |
| Standalone recovery using its private single-connection temporary index | Do not impose an unrelated live-workspace WAL requirement on old sealed recovery helpers. |

The proposed compatibility contract is stricter than today's writer lock:

1. One coordinator owns exactly one connection to each live workspace database; all CLI/GUI metadata access is routed through it.
2. Enforce process ownership and SQLite exclusion before first database access, with a tested exclusive-locking design; direct second-process database access must refuse. Do not rely on a convention that workers will not open another connection.
3. Workers perform payload I/O and submit metadata commands to the owner; they do not directly open the live workspace.
4. Commits, automatic/manual checkpoints, initialization, migration, backup access and final close remain under that owner's serialization.
5. Mode changes require a quiescent workspace and an explicit reopening protocol.
6. If exclusivity cannot be demonstrated on the actual workspace, refuse this fallback. It is a proposal requiring implementation and qualification, not a claim about 2.2.0.

This can retain feature breadth on older Python while limiting database access, but it introduces coordinator/IPC and lifecycle work. Prefer a maintained interpreter linked to a patched SQLite when available. Do not suggest that installing an unrelated SQLite executable patches Python's linked library.

Keep FULL synchronization and existing integrity guards. Do not solve this by weakening synchronization, marking a live database `immutable`, or deleting live `-wal`/`-shm` files. Do not introduce an unlocked background checkpointer as a performance shortcut. Existing WAL databases require a deliberate transition if a different journal mode is ever offered; no silent fallback is recommended.

### 7.5 SQLite-specific acceptance gates

- Version classification tests include 3.44.5/3.44.6, an unpatched 3.45 branch, 3.50.6/3.50.7, 3.51.2/3.51.3, and vendor-backport evidence/unknown cases.
- Native qualification reports actual linked SQLite version and source ID for each Python/OS target; Python version alone is insufficient.
- All live workspace connection creation goes through the enforced owner/factory. Read connections are genuinely read-only and do not configure the journal.
- Checkpoint scheduling, automatic commit checkpoints and final connection teardown are included in access-policy tests.
- Compatibility-mode tests prove a second process cannot open a competing live connection, exercise CLI/GUI attachment through the owner, and cover crashes before/after ownership acquisition and release.
- Stress and interruption tests assess the coordinator and recovery implementation; they are not used as proof that an unpatched SQLite library no longer contains the race.
- Export, import, migration and standalone restore remain separately tested; do not accidentally disable independent recovery because the application workspace requires a newer concurrency policy.
- Keep the workspace local to one qualified host/filesystem. A multi-host design must not treat a shared WAL database on a network filesystem as a coordination service; use an explicit server/worker protocol instead.

## Review completion

The checkout remained pinned to `e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6` with an empty `git status --short` after the reproduction and SQLite source review. No implementation was performed. The proposed 2.3 and 3.0 behavior above remains subject to design approval, implementation, qualification and release evidence.
