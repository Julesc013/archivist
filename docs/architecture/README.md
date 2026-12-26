# Architecture

For planned Beta 1 responsibilities see the [source map](../plans/3.0/ownership.csv) and [application boundaries](../plans/3.0/Contracts.md).

This page maps the current Archivist 2 implementation. The
[3.0 overhaul plan](../plans/3.0/README.md) proposes replacement boundaries,
names and data contracts; those OPEN work packages have not changed this layout.
V2 maintenance retains the current runtime and AP20 contracts, while V3 may
replace them through deliberate implementation and independent qualification.

On dev, `desktop.py` verifies the default control location before starting the
same local service as the launcher. The sidebar and narrow drawer share one
route list. The independent `foreign_archive.py` reader handles a restricted
ordinary TAR/ZIP profile separately from the sealed archive recovery contract.
It has no permission to adopt a workspace or register an archive set.

Source modules remain directly under `source/`. Setuptools and the portable
launcher map the same Python package namespace to that directory. No generic global `core`
or `planner` Python package is installed.

| Module | Responsibility |
|---|---|
| __init__.py | Product/package version and format compatibility constants |
| application.py / operations.py | Shared operations, locking, orchestration, preflight and common review policies |
| operation_explanation.py / native_command_recipes.py | Pure descriptions of complete effective intent, shell rendering, redacted copy and conditional native recipes shared with execution adapters |
| execution_evidence.py | Bounded observed dispatch/native-launch evidence; no execution authority or inferred syscall trace |
| workspace_access.py / write_access.py / write_policy.py | Explicit control and operation-scoped writable targets, protected inputs, identity checks and guarded mutation authority |
| source_media.py / source_media_native.py | Revisioned explicit source-volume/backing exclusions, durable policy presence and bounded native selected-storage observations |
| compat.py | Runtime floor and verified SQLite connection/capability requirements |
| store.py | Normalized SQLite schema, queries and working evidence |
| schema.py | Versioned schema and verified pre-upgrade backup/transactional migration |
| settings.py / acquisition.py | Typed atomic defaults, effective argument resolution and explicit indexed-source readiness/coverage |
| jobs.py / job_schema.py | Durable intent, attempts/events, one local coordinator, shared schema, separate stop journal and reviewed reconciliation |
| diagnostics.py | Bounded allowlisted support reports, separate from private job intent and live device probes |
| history_maintenance.py | Reviewed verified export and bounded progress-history compaction |
| volumes.py | Stable medium records, observed attachments and same-endpoint rotation |
| contracts.py | Runtime-checked page/measurement records; isolated strict typing scope |
| analytics.py | Verified compression history, no-source-read profile allowances and duplicate coverage |
| review.py | Bounded plan/media JSON and escaped offline HTML; guarded export |
| path_cache.py | Disposable LRU path caches with finite entry/scalar-byte budgets |
| inventory.py / traversal.py | Filesystem/Everything observations, reconciliation, issues and bounded spillable traversal frontier |
| observation_diff.py | Bounded comparison of immutable observations of the same source |
| planning.py | Deterministic grouping, exact-once membership, immutable revisions and allocation |
| selections.py / allocation_freeze.py | Immutable checked package-selection receipts and exact allocation handoff, never approval |
| capacity.py | Explicit package/kit/staging byte accounting |
| artifacts.py | Source guards, encoders, committed package builds and archive-set publication |
| build_service.py / build_history.py | Shared verified-build orchestration and durable accepted catalogue/receipt anchors |
| staging.py / artifact_locations.py | Pool placement, shared capacity/reservations, verified locations and multi-set measured allocation |
| retention.py | Explicit owned quarantine, undo and policy-bound journalled reclaim |
| build_rebind.py | Explicit full-readback staging reconnect with a recoverable marker/catalogue-location journal |
| workflow_review.py | Checked continuation options from owned build markers and sealed catalogues |
| storage_capabilities.py / native_storage.py / storage_probe.py | Read-only storage and allocation-pool observations, separate authorization and capacity identity, approved owned write exercise |
| media_profiles.py / content_signatures.py | Sourced native-capacity references and bounded advisory header hints |
| kit_publication.py | Staged recovery-kit transaction/journal and interrupted-update handling |
| ltfs_publication.py / ltfs_lifecycle.py | Explicit exclusive-copy ownership, checked prefix retry, commit-last publication and index/detach/remount evidence |
| preservation.py / parity.py | Explicit logical, user-attribute and native metadata profiles; standard PAR2 sidecars |
| snapshots.py / snapshot_ioctl.py | Owned Btrfs snapshot lifecycle and narrowly qualified Linux identity-bound deletion ABI |
| health.py / tooling.py | Explicit device observations and bounded optional subprocess lifecycle |
| replicas.py | Separate marker-bound verification events and history |
| destinations.py / destination_repair.py | Registered disk/experimental LTFS roots, copy/readback, replica reconciliation and reviewed empty-registration correction |
| archive_catalogues.py / catalogue_members.py / batches.py | Verified external/offline catalogue evidence and immutable multi-target replication with per-target readback |
| recovery.py | Standalone parser, path checks, seals, decoder, validation and extraction |
| recovery_commands.py | Capability-aware verification/restore argv shared by plan review and generated README/HTML; historical interfaces retained |
| collection_restore.py | Owned multi-set recovery session, verified coverage and final no-replace publication |
| tape_transport.py / transport_reader.py | Complete-group image framing, exact size planning and independently executable transport reader |
| native_transport.py / linux_tape.py | Experimental explicit Linux device adapter, mode/identity guards and separate write/readback passes |
| catalogue.py | Bounded plan diffs and archive-manifest search/dependency diagnostics |
| archive_html.py | Escaped offline catalogue view from the same set selection |
| evidence.py | Data-only transfer and sealed V12/V13 migration |
| sampling.py | Explicit bounded codec samples; no silent plan rewrite |
| progress.py | Structured progress/cancellation and terminal timing |
| cli.py / web.py | Thin operator adapters to shared operations |
| static/ | One browser interface; no separate planning algorithm |
| util.py | Shared path, hashing, identity, serialization and publication primitives |

## State and transactions

The database retains normalized observations and memberships rather than repeated
expanded JSON trees. Writes use a cross-process workspace lock, checked SQLite
foreign keys and FULL synchronization. Known fixed SQLite versions use WAL;
other supported versions use checked DELETE rollback journalling. Runtime
compatibility is checked before workspace creation; settings are confirmed on
actual connections. Schema-1/2/3 upgrades make a verified backup before the atomic
schema-4 migration. Builds publish individually verified package
directories; a set catalogue is a separately sealed scope of those packages.

Filesystem publication and SQL insertion are not one atomic transaction. Replica
receipts are therefore durable identity evidence for idempotent reconciliation.
Archive-set metadata is several flat files, so kit updates stage complete
generations with a journal rather than pretending a single file rename makes all
files atomic. Mounted LTFS uses a separate explicitly negotiated commit-last
copy envelope because its filesystem semantics differ. A durable immutable marker
and per-object ownership records support append-only retries; the independent
reader requires final bound commit evidence. Readers do not execute journal or helper data. Actual power-cut
behaviour depends on qualified OS/filesystem/device durability semantics.

Staging reconnect is another explicit two-resource transition. A workspace
journal records the exact old/new mutable BUILD marker and catalogue record;
full existing payload/parity readback precedes acceptance. Retry only recognizes
the recorded marker/database states and repeats durability fences. Sealed
catalogues, package bytes and recovery helpers are unchanged. Root/mount changes
during a pending reconnect are refused, and missing historical generation
anchors remain visible rather than being inferred from a valid archive.

Durable jobs freeze effective options and host paths at submission. One local
coordinator claims attempts; a separate durable stop journal allows cancellation
while a payload holds a long database transaction. Process death leaves prior
attempt evidence and requires explicit reconciliation. A job state never proves
that a payload is valid, a medium is online or a native command had no effect.

Operation details use a separate passive route over complete form inputs and
cached settings/protection records. Describing and copying do not enter the
workspace writer, run preflight or create a job. A copied version/platform-bound
intent re-enters ordinary Application dispatch and fresh approvals when invoked.
The current review and observed job outcome remain separate evidence layers; see
the [operation-explanation contract](../specs/23-operation-explanations.md).

Multi-staging placement records retain complete-package assignments and account
for shared filesystems once. Accepted catalogue generations and immutable package
receipt hashes survive later attempt failures. Collection recovery keeps its own
owned session database so separately attached archive sets can contribute verified
members without the original workspace. Retention uses a separate inventory and
deletion journal: quarantine is reversible before reclamation, while reclaim is
explicitly irreversible and requires fresh qualifying replicas.

## Deliberate limits

No daemon framework, plugin ecosystem, ORM, remote service, UI component
framework or mandatory Python dependency was added. This is not a prohibition
against future dependencies; each must solve a measured need and preserve
independent recovery. The standalone reader must not import application internals. Application path
guards reuse its narrow system-alias normalization without introducing a reverse
dependency. Keep external-decoding and independently executable recovery tests
rather than generating an unreadable mini-application.

Critical modules retain untyped historical interfaces in places. Syntax/lint and
runtime invariants are checked. `source/contracts.py` additionally passes strict
mypy under the Python 3.8 target, using runtime-validated page and compression
measurement records. This is a narrow, actual type-checking gate, not a universal
strict-typing claim. Grow typed boundaries where they clarify evidence rather
than duplicating every SQLite row in a second object hierarchy.

Compression measurements reuse the measurements store; replica verification
links operation evidence through a normalized indexed relation. Owned filesystem snapshot
records remain local lifecycle evidence; transferring an AP2 (`.ap2`) snapshot does
not convey ownership or cleanup authority over an external snapshot container.
The workspace migration changes working evidence, not existing sealed archive
bytes. Format-1/2 payload feature requirements and version-1 sequential transport
are separate from the product version and workspace schema (4 in the published control, 5 on dev).

