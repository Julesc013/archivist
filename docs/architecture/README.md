# Architecture

One local application boundary and one authoritative recovery reader. Source
modules remain directly under `source/`; a unique Python package namespace is
mapped there by setuptools and the portable launcher. No generic global `core`
or `planner` Python package is installed.

| Module | Responsibility |
|---|---|
| application.py | Shared operations, locking, orchestration and preflight boundary |
| compat.py | Runtime floor and verified SQLite connection/capability requirements |
| store.py | Normalized SQLite schema, queries and working evidence |
| contracts.py | Runtime-checked page/measurement records; isolated strict typing scope |
| analytics.py | Verified compression history, no-source-read profile allowances and duplicate coverage |
| review.py | Bounded plan/media JSON and escaped offline HTML; guarded export |
| path_cache.py | Disposable LRU path caches with finite entry/scalar-byte budgets |
| inventory.py | Filesystem/Everything observations, reconciliation and issues |
| planning.py | Deterministic grouping, exact-once membership, immutable revisions and allocation |
| capacity.py | Explicit package/kit/staging byte accounting |
| artifacts.py | Source guards, encoders, committed package builds and archive-set publication |
| build_rebind.py | Explicit full-readback staging reconnect with a recoverable marker/catalogue-location journal |
| workflow_review.py | Checked continuation options from owned build markers and sealed catalogues |
| storage_capabilities.py / storage_probe.py | Read-only storage observations and an approved owned write exercise using shared standalone primitives |
| media_profiles.py / content_signatures.py | Sourced native-capacity references and bounded advisory header hints |
| kit_publication.py | Staged recovery-kit transaction/journal and interrupted-update handling |
| ltfs_publication.py | Explicit exclusive-copy ownership, checked prefix retry and commit-last publication |
| preservation.py / parity.py | Optional bounded user-xattr capture and standard PAR2 sidecars |
| snapshots.py / snapshot_ioctl.py | Owned Btrfs snapshot lifecycle and narrowly qualified Linux identity-bound deletion ABI |
| health.py / tooling.py | Explicit device observations and bounded optional subprocess lifecycle |
| replicas.py | Separate marker-bound verification events and history |
| destinations.py | Registered disk/experimental LTFS roots, copy/readback and replica reconciliation |
| recovery.py | Standalone parser, path checks, seals, decoder, validation and extraction |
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
expanded JSON trees. Writes use a cross-process workspace lock, checked SQLite foreign
keys, WAL and full synchronous mode. Runtime compatibility is checked before
workspace creation; safety settings are confirmed on actual connections. Builds publish individually verified package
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

Compression measurements reuse the existing measurements store; replica
verification uses the existing operation journal. Owned filesystem snapshot
records remain local lifecycle evidence; transferring a `.ap20` database does
not convey ownership or cleanup authority over an external snapshot container.
No mandatory database migration or alternate archival payload format is needed
for these working records. Format-2 archive feature requirements are independent
of the unchanged workspace schema.

