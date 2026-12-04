# Archivist 2.4 planning audit: backend, storage and recovery

## Scope and provenance

- Baseline: Archivist **2.3.0**, commit `2c7fd9f6da818dc551ee831ee35a212347f99de8` in `/workspace/scratch/archivist-24-review`.
- This is **plan-only** work. No production files, release/version state, repository history, devices or physical media were modified. Repository status was clean after the focused exercises.
- Read repository `AGENTS.md`, `README.md`, root TODO/ROADMAP, preservation/safety/storage/staging/publication contracts, collection-recovery/retention/migration guides, and relevant source/tests.
- Reproducer: `reproduce_storage_recovery.py`; recorded output: `reproduce_storage_recovery.json`, both beside this report.
- Environment: Linux 6.18.64 x86_64, glibc 2.41, Python 3.12.16, SQLite 3.53.1, uid 1000; actual owned fixture filesystem reported **ext4**.
- Every fixture directory was created under `/workspace/scratch/archivist-24-audit-notes` and removed. The tests did not fill a filesystem, mount media, open tape devices, or run the full test suite.
- The final focused run exercised a 29-byte source file, its directory metadata package, actual build/readback/restore and two ordinary copies. LTFS and shared-pool reports were explicitly modeled; the underlying filesystem remained ext4.

Classification: **CONFIRMED** means the supplied reproducer observed the stated result. **CODE OBSERVATION** describes a checked source path without native execution of that environment. **HYPOTHESIS** describes an impact still needing a named native test. **INTENDED BOUNDARY** describes an explicit current limitation rather than a failed implementation promise.

Run the frozen reproducer with:

```sh
PYTHONDONTWRITEBYTECODE=1 python /workspace/scratch/archivist-24-audit-notes/reproduce_storage_recovery.py
```

## Findings requiring implementation decisions

### REC-24-01 — Ordinary restore can publish altered output as RESTORED_VERIFIED

**Priority: P0 correctness; CONFIRMED under a bounded destination-corruption injection.**

References:

- `source/recovery.py:1491`, `verify_package()`.
- `source/recovery.py:1590`, destination `sink.write(block)` while the digest is accumulated over the decoded TAR input.
- `source/recovery.py:1652`, `run()`.
- `source/recovery.py:1817`, successful restore returns `RESTORED_VERIFIED`.
- `source/collection_restore.py:642`, `_verify_members()`, provides the contrasting actual destination readback.

The ordinary reader verifies archive/input hashes, writes each member, flushes/fsyncs it and observes metadata, then publishes the output. It never rereads the restored file bytes. Collection restore does reread those bytes before final publication.

The reproducer changes one destination byte at the file's fsync boundary, confined to the owned restore partial. Ordinary restore returned `RESTORED_VERIFIED` and published the directory although its file SHA-256 differed from the original. The archive itself subsequently still returned `CONTENTS_VERIFIED`.

| Evidence | Result |
|---|---|
| Fault injections | 1 |
| Expected output SHA-256 | `b269312959091ae1fe516e4cba6f78cbbf28c7a78cd2a04cc17335f242318969` |
| Actual output SHA-256 | `4da2c01edd560353cbebd992852e1ca64ce977bac12707815f70b27b746dd45f` |
| Ordinary result | `RESTORED_VERIFIED`, final output published |
| Collection control under the same kind of injection | `RESTORE_MEMBER_CHANGED`, final output absent |

**Limit:** this demonstrates missing output verification and a false success under the injected write/mutation fault. It does not demonstrate a naturally occurring ext4 failure, a controller fault, or physical power-loss behavior. A same-user malicious process and a physical device were not the test subjects.

**Plan:** add bounded destination-byte readback before ordinary restore publication, shared with the independent reader; distinguish input verification from output readback in results. Account for restrictive permissions by performing readback before final restrictive mode application or using an already opened descriptor. Preserve primary errors, cancellation and the retained partial.

**Acceptance:** baseline restore remains exact; one changed destination byte, truncated file and changed identity each prevent publication; a cancellation during output readback retains partial state and reports cancellation; restrictive file/directory modes remain recoverable; package selection and xattr behavior remain unchanged. Exercise none/gzip/zstd where available and the generated standalone helper, then the affected native platform gates. A readback pass is not a durability guarantee.

### STOR-24-02 — Default disk registration on LTFS creates a wrong-kind marker that the advised correction cannot adopt

**Priority: P1 workflow/role safety; CONFIRMED using modeled LTFS observations.**

References:

- `source/destinations.py:267`, `register()` creates the directory/marker without storage capability inspection for the default disk kind.
- `source/destinations.py:504`, `copy_recipe()` detects LTFS and refuses a disk-kind registration with `DEST_LTFS_KIND`.
- `source/volumes.py:42`, `attach()`; line 49 refuses a changed recording kind for the existing medium ID.

Observed sequence: register the modeled LTFS path using the ordinary default `kind=disk`; `.ap20-destination.json` is written and registration succeeds. Copy preflight returns `DEST_LTFS_KIND` and tells the operator to register the explicit experimental LTFS kind. Re-registering that same marker with `kind=ltfs, experimental=True` returns `DEST_CHANGED`.

**Limit:** the actual files lived on ext4. Native mount identity was modeled so that the registration and correction logic, not a tape driver, could be isolated. No payload copy to the modeled LTFS path ran.

**Plan:** inspect the containing storage and enforce role/kind before creating any registration marker or intermediate directory. Add a separately reviewed repair for an already misregistered empty medium, with exact marker/identity checks and refusal when payload/replica/history makes reinterpretation unsafe. Never automatically relabel populated media.

**Acceptance:** default disk registration on a detected LTFS path fails before a marker/directory is created; explicit LTFS registration still requires experimental acknowledgment and native adapter capability. A known empty wrong-kind registration has a deterministic reviewed repair; unknown, changed or populated registrations remain unchanged and refuse. Test detector absence explicitly instead of silently claiming a known disk type.

### STOR-24-03 — Workspace initialization lacks the LTFS/database role gate

**Priority: P1 early refusal/data-store safety; CONFIRMED absence of the observation call, native behavior UNTESTED.**

References:

- `source/application.py:359`, `Application.__init__()` acquires initialization/writer locks and opens `Store`.
- `source/store.py:93`, `Store.__init__()`; line 103 creates the root, line 104 chooses `workspace.sqlite`.
- `source/storage_capabilities.py:130` warns that mounted LTFS is not an evidence-database disk, but that service is not called by initialization.

With `recovery.filesystem_facts` modeled to report `fuse.ltfs`, constructing `Application(target)` created `workspace.sqlite`; the observation mock recorded **zero calls**. The missing gate exists before both the lock files and SQLite creation. Native LTFS might later reject unsupported SQLite writes, but such failure is not an appropriate role preflight.

**Plan:** perform read-only ancestor/storage-role inspection before any initialization lock, directory or SQLite write. Explicitly reject detected LTFS for workspace and durable job/session databases; preserve the current ability to read a valid archive from LTFS while keeping mutable state on ordinary disk. Unknown/network storage should retain truthful capability status and its separately documented qualification policy.

**Acceptance:** known LTFS or read-only workspace ancestors reject with a structured reason and create no files; ordinary local workspace creation and schema migration still work; unavailable native facts produce the chosen explicit unknown policy. Verify that CLI, GUI and job initialization use the same guard.

### REC-24-04 — Collection preflight approves zero free space and only discovers insufficiency after setup/input reads

**Priority: P1 preflight/operator correctness; CONFIRMED with a free-space model.**

References:

- `source/collection_restore.py:449`, `preflight()` computes logical bytes/member size but does not compare remaining restore work with available space.
- `source/collection_restore.py:798`, `restore()` initializes the session and caches manifests before the member-space check.
- `source/recovery.py:1491`, `verify_package()` validates the encoded payload before reaching the transactional per-file free-space check at line 1574.
- `source/application.py:1105`, `restore_review()` does enforce ordinary restore free space, with `RESTORE_SPACE` at line 1171.

For the same valid 29-byte fixture and modeled `free_bytes=0`, collection preflight returned an approval and `can_complete=true`; ordinary restore preflight returned `RESTORE_SPACE`.

**Limit:** `can_complete` currently principally expresses package coverage, so this is not evidence that the implementation deliberately defines it as a fit guarantee. Execution retains a per-next-file guard and does not silently ignore ENOSPC. The problem is a materially incomplete readiness review and late refusal, not proven loss of source/archive bytes.

**Plan:** expose separate coverage and capacity readiness. Account for remaining unverified files, checked reusable output, cached manifests/session DB, bounded scratch and reserve. For sequential-media collection recovery, explicitly mark unknown future coverage/size instead of inventing a full fit. Recheck space before expensive payload reads/writes and at member boundaries.

**Acceptance:** zero-space review rejects the immediately available work before session creation; resumed completed files receive only verified reuse credit; unknown future media remains `WAITING_MEDIA`; a shrinking-volume execution fails without final publication and remains retryable. Test expanded byte requirements, not compressed artifact sizes alone.

## LTFS finalization and reclaim eligibility

### LTFS-24-05 — Existing logical commit is honest; irreversible retention needs an explicit stronger LTFS policy

**Priority: P0 plan gate for LTFS-dependent reclaim; CODE OBSERVATION, no physical-loss reproduction.**

References:

- `source/destinations.py:118`, `exclusive_replica()` records `COPY_READBACK` and explicitly instructs unmount/remount plus independent verification before reliance on a cartridge.
- `source/destinations.py:993`, `copy_exclusive()` performs logical readback and commit-last publication, returns `COPY_READBACK` plus logical `publication_state=COMMITTED`.
- `docs/specs/08-publication-and-qualification.md`, LTFS-06 explicitly disclaims vendor index/power-loss guarantees from fsync/readback and separates finalization/unmount/reload observations.
- `source/replicas.py:28`, `preflight()` marks after-remount/independent-readback context as `operator_declared`.
- `source/retention.py:449`, `_replica_reviews()` accepts `COPY_READBACK` replicas and does not exclude LTFS or require finalized/remounted evidence.
- `source/retention.py:643`, `_verify_replicas()` performs current logical readback and required sidecar checks.

Do **not** report the existing COMMITTED record as a claim of tape index durability: the current code/specs explicitly distinguish them. The missing connection is that irreversible staging reclaim may rely on an LTFS replica that has only current mounted readback, despite the receipt's instruction to finalize/reload before relying on it.

**Plan:** retain logical commit state, and add separately recorded driver index-sync/finalization, safe unmount, observed reload/remount identity, and fresh post-remount readback states. Native vendor commands must be explicit, bounded and version-qualified; do not substitute generic `fsync` for vendor index behavior. A user note cannot become machine-observed remount evidence. Require the selected retention policy to state which LTFS evidence qualifies before reclaim. Unknown finalization or an uncertain write remains ineligible under a policy requiring durable tape handoff.

**Acceptance:** same-mount `COPY_READBACK` alone cannot satisfy a policy requiring finalized/reloaded tape; missing/mismatched marker, failed sync/finalization, interrupted unload, stale readback and changed catalogue each block reclaim. Logical copies stay independently readable and staging stays retained. Deterministic adapter tests and native file-backed LTFS tests are distinct from physical named drive/HBA/driver/firmware/cartridge evidence.

## Wider filesystem boundaries

### FS-24-06 — Capacity-domain model needs shared-pool inputs before claiming APFS/ZFS pool accounting

**Priority: P1 expansion gate; CODE OBSERVATION plus CONFIRMED synthetic domain results; native over-allocation impact remains a HYPOTHESIS.**

`source/storage_capabilities.py:17`, `capacity_domain()`, special-cases Btrfs by mount source; other drivers use observed volume ID, source or device. There is no storage-pool/container identity field. Synthetic APFS volumes and ZFS datasets with distinct volume IDs but a shared pool are classified into different domains. `source/staging.py:175`, `_members()`, then budgets by those domains; retention uses the same domain function.

The code already states that capacity domains do not prove physical failure-domain independence. Preserve that distinction. A filesystem/volume identifier, a shared free-space pool and an independent physical replica are three different facts.

**Plan:** add optional observed allocation-pool identity and quota/reservation facts, with scope/basis and unknowns. Keep path/mount identity used for write authorization separate from shared-pool accounting and from replica policy. Collapse unproven shared capacity conservatively or disclose its unknown status; do not claim two APFS volumes or ZFS datasets are independently budgeted just from different volume IDs.

**Acceptance:** named native same-container APFS volumes and same-pool ZFS datasets never promise more shared allocatable bytes than observed, including quotas/reservations and other active jobs. Different directories/bind mounts/subvolumes remain grouped correctly; independently backed pools remain separate. Test one passing budget and one oversubscription refusal per topology. Test retention policy separately from free-space accounting.

### Other intended platform/preservation boundaries

- `source/recovery.py:561`, `filesystem_facts()`, has native inspection adapters for Linux, Windows and macOS. AIX/Solaris are explicit unknowns. `source/recovery.py:621`, `publish_new()`, has Windows/Linux/macOS no-replace adapters; other OS families fail closed. Supporting an IBM/Sun filesystem through a mounted driver on a supported OS is a different claim from supporting native AIX/Solaris execution.
- HFS/HFS+/APFS driver detection is not a complete preservation profile. `logical-files-v1` and the optional bounded POSIX `user.*` xattr profile intentionally omit complete Mac metadata/resource-fork semantics, ACLs, NTFS ADS/EFS, ownership, hardlink relationships, sparse allocation, and filesystem images. No plan should silently widen an existing sealed profile.
- `source/recovery.py:1406`, `prepare_manifest_paths()`, uses conservative NFC+casefold collision rejection and Windows syntax/reserved-name checks. Storage reports expose `name_max`, but ordinary/collection restore do not consume component limits in their preflight. Native HFS/APFS/Windows equivalence, byte/code-unit lengths and long path behavior need named filesystem/driver/mount-option fixtures before a universal-name support claim.
- Mounted LTFS is already usable as a generic readable source/archive location. Disk staging, expanded restore and mutable database roles intentionally need ordinary random-access storage. Giving LTFS a staging role would require a separate sequential lifecycle design, not removing the current string/type guard.

## Existing migration primitives verified and useful 2.4 scope

The focused fixture copied a valid archive into a **fresh workspace**, then copied that replica to a second ordinary destination. Both operations returned `COPY_READBACK`, subsequent verification returned `CONTENTS_VERIFIED`, and package receipt hashes were unchanged. These are real application-level copies on ext4, not models. The two destination directories were on one filesystem and are not independent physical copies.

`source/destinations.py:45`, `selected_index()`, already negotiates the copy envelope/protocol without re-encoding package payloads. This is a sound basis for archive duplication and media migration.

Conversely, `register_artifacts` in that fresh workspace returned `NOT_FOUND`, because `source/artifact_locations.py:12`, `record_verified()`, requires the original plan/catalogue records. This is a **current operation boundary**, not a failure of independent recovery. Bulk adoption should state whether it imports plan evidence or creates a separate external-archive catalogue; it must not fabricate the original observation/build authority.

Recommended bounded 2.4 batch contract:

1. Persist an immutable manifest of explicit archive roots, catalogue digests, exact package/dependency selections and target media. Different plans remain separate sealed sets unless a new, independently readable transformation is deliberately selected.
2. Create durable child operations using existing copy/preflight/readback services. Current capacity, medium identity, codec/helper capability and file limits are rechecked per child.
3. Preserve source archives and existing package bytes; expose copy, format conversion and evidence import as different operations. Content-duplicate reports do not imply cross-package deduplication or deletion.
4. On partial batch success, retain successful independently verified targets and failed-child evidence. Resume only the identical intended child or require a new review. Never summarize incomplete fan-out as complete.
5. Serialize physical tape operations and respect the existing single local coordinator unless a separate qualified multi-device scheduler is added. Parallel copies must acquire resource/medium locks and share real capacity budgets.
6. Define batch acceptance with wrong tape, destination swap, missing source set, partial catalogue, case/Unicode/name limit, per-file limit, cancellation, process death, ENOSPC and retry cases. Include fresh-workspace duplication and clean-room recovery without original sources/workspace. State explicit bounds for archive count, packages, path rows, memory and DB cursor/page sizes.

## Evidence limits and completion

This audit establishes the listed deterministic logic observations and owned-fixture outcomes. It does not establish exhaustive correctness, every filesystem/driver equivalence class, tape reliability, device endurance, crash/power-loss durability, or throughput. No existing release test count is used as proof that these boundaries are closed. Production implementation and release qualification remain future authorized work.
