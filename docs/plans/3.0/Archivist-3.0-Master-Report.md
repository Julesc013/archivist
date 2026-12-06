# Archivist — product, architecture and release redesign

> **Current sequencing superseded, 6 December 2026:** the owner now prioritizes
> compatible Archivist 2 stabilization and useful feature delivery, with breaking
> 3.0 implementation deferred. The [current 2.x plan](../2.4/compatible-2x-delivery-plan.md)
> and [active backlog](../2.4/compatible-2x-backlog.csv) govern work now; the
> [69-parent map](../2.4/compatible-2x-trace.csv) retains this dossier's requirements.
> Final-2.4.3, default-skip-2.5 and zero-retained-artifact assumptions below record
> the earlier design checkpoint, not current release instructions. Reassess future
> retirement against the real archives created during 2.x use. Technical 3.0
> proposals and historical evidence remain available; no runtime change is implied.

**Decision dossier: Final 2.4.3 → 3.0.0; optional 2.5 transition**  
**Evidence date:** 6 December 2026 (AEDT)  
**Status:** committed planning baseline for the owner-selected release direction; technical choices labelled proposed remain subject to the experiments and gates in this dossier. This is a planning change, not an implementation or release claim.  
**Scope:** the whole Archivist repository and the previously recorded 2.0–2.4.x product direction.  
**Repository:** [Julesc013/archivist](https://github.com/Julesc013/archivist)  
**Baseline:** [ca57919a299b042419be5eff05f89d0bdeffba37](https://github.com/Julesc013/archivist/tree/ca57919a299b042419be5eff05f89d0bdeffba37), both main and dev; released [v2.4.2](https://github.com/Julesc013/archivist/releases/tag/v2.4.2) = 051f6ec3b4cf738ec5fd7f995eed36ae108b5663. The source subtree is identical at both: e0be123469b594c62b85972858a74c4853cfe6f9.

## Contents

1. Verdict and release decision
2. Product requirements and operator journeys
3. Evidence and archaeology
4. What to retain, retire, replace and defer
5. Target architecture and development conventions
6. Domain model, data, state and authority
7. Archive packaging and independent recovery
8. Acquisition, planning, storage, transfer and restoration
9. CLI, job contract, API and operation transparency
10. Original UI/UX direction and comparative design research
11. Platforms, media, preservation, support matrix
12. Assurance, performance, release and documentation
13. Detailed sequence for 2.4.3, 2.5.0 and 3.0.0
14. Open decisions, scope limits, and acceptance
15. References, annexes and evidence method

See also the [decision register](Decisions.md), [historical requirements synthesis](Prior-Requirements.md), [independent review findings](Review-Findings.md), and separately actionable [release plans](Release-Plans.md), [backlog](annexes/15-release-backlog.csv), [baseline inventory](annexes/baseline.json), [source migration](annexes/01-source-migration.csv), [previous-requirement trace](annexes/12-requirement-trace.csv), [archive contract decision worksheet](Archive-Contract.md) and [original interface concept](Interface-Concept.html). This document is the governing architectural proposal; the plans describe order and objective gates. None of the proposed names/fields/contracts are a released promise until reviewed and frozen.

# 1. Verdict and release decision

## 1.1 The product should be redesigned, not discarded

**Recommendation:** a purposeful 3.0 contract reset with a staged in-place replacement of the architecture. Do not attempt to rewrite all 39,349 Python lines before the first working archive. Keep the repository, history, independent tests, and proven storage/verification primitives. Replace the application structure, user-facing model, and mutable schema where they obstruct the simpler model. Build one end-to-end working vertical slice of the new contract before adding breadth. Remove the old active implementation rather than maintain both stacks indefinitely.

The old reason to keep an existing archive reader or database conversion path was the possibility of real users with real data. The owner states that there are no existing retained archives, workspaces, scans, backups, or recoveries and no users. **That is an owner-supplied project constraint, not an independently measured adoption statistic.** This is a rare, valuable opportunity to remove storage format debt before real data depends on it. Historic releases, fixtures, receipts, and source remain accessible. Do not rewrite a published tag or silently destroy any directory; start fresh explicitly and refuse an unrecognized workspace with a clear route to the historical reader.

There is a distinction between a legacy application contract and a durable data guarantee. We can break the former now. We should design the latter to last decades. In particular, preserving source bytes, comprehensible checksums, directory/metadata closure, truthful evidence, repeatable recovery, scoped write authority, and no silent data loss are non-negotiable across any redesign.

## 1.2 Version recommendation

| Train | Purpose | Contract policy | Recommendation |
|---|---|---|---|
| 2.4.3 | Last clean maintenance release of the old architecture. Fix demonstrated issues and make existing workflows easier. Establish baseline, retain old readers and verified results. | No breaking data, CLI or public interface changes. No new archive writer. | Final Archivist 2 release after exact-source gates. Earlier 2.4.4/2.4.5 work is consolidated here or in 3.0; no extra release trains are created. |
| 2.5.0 | Engineering convergence checkpoint before the long-lived format exists: decide, prototype, reduce duplicated execution contracts, rebuild the task model, modernize internals, prove one vertical slice. | Optional transition only. Default: fold its engineering tasks into 3.0 alpha. If a stable 2.5 is chosen later, explicitly resolve public compatibility/versioning; do not ship a disposable archive format. | Skip by default. A transition release is justified only by a useful independently deliverable workflow and no second throwaway format/architecture. |
| 3.0.0 | Simplified, stable user and data contract for a workshop archivist: plan/archive/catalogue/verify/recover across heterogeneous media, with open recovery and qualified support. | Intentional incompatible public contracts, fresh schema, distinct format versions. New longevity promise. | Only after vertical slice, interoperability, fault/restart, actual operator UX and new exact-source gates. |

The latest direction places the intentional breaks in 3.0.0, consistent with SemVer's major-version rule for incompatible public API changes [R18]. The engineering transition is still specified, but it does not require a public 2.5 release. Public experimental builds can be 3.0.0-alpha/beta/rc. The permanent archive format freezes independently of the application release number; prerelease test packs carry an explicit experimental profile and must never be mistaken for the promised archival format.

**The desired outcome is not three large feature bundles.** It is one trustworthy new product baseline, with an inexpensive exit from 2.4.

## 1.3 Definition of success

A technically capable operator can sit at a modern Windows or Linux machine, connect an unfamiliar removable medium, know exactly what will be read/written and where, inventory multiple sources across several sessions, choose an intelligible packaging plan, produce and verify independently recoverable packages, distribute them to intended independent media, find a particular old file even when media are offline, insert only necessary media, and recover to a new selected directory. They do not need to read a programming manual, understand internal table names, or maintain the original application workspace. They can repeat that process through an equivalent scriptable CLI using a frozen reviewable intent.

A successful archive is not just a green job row. It is an immutable, complete or explicitly bounded set of data, identity and evidence that a separate reader can verify and recover. A successful copy is not just an OS return code. A physical tape is not qualified just because its file-backed model passed. Data safety, intelligibility, and recoverability are design constraints, not optional extras.

# 2. Requirements and actual operator journeys

## 2.1 Primary persona and domain

The application is principally a **local-first archival workbench for removable and legacy source media**, not merely a general backup scheduler, compression GUI or file manager. It must accommodate workshop situations where a source is unavailable until connected, a writable destination may be a different disk or a tape, drives can be rotated at the same mount point, disk capacity is finite, and the person performing the recovery might not be the archive's creator.

| Requirement | Why it matters / failure if missing |
|---|---|
| Local operation, no account or cloud required | Networks, services and vendors may not be available in recovery years later. |
| Read-only originals by default | Preserve the only copy; a logical path exclusion is not a hardware write blocker. Separate path, filesystem, physical backing and explicit media-protection observations. |
| Explicit physical roles | Source, control workspace, scratch, staging, replica, restore target, transport and snapshot container are different. Multiple folders may share one disk and cannot be counted as independent. |
| Heterogeneous media and host adapters | Actual mounted paths and driver capabilities differ; native metadata and name collisions require policy. No universal filesystem driver claim. |
| Offline acquisition and planning | Acquire source A then B; build eligible subsets while others offline; know exactly what remains. Never pretend a stale scan proves current bytes. |
| Directory-first grouping | Preserve human navigability and meaningful directories. Allow size caps, selected subtrees, empty directories, cross-pack metadata dependencies and oversized-file choices. |
| Fit actual media | Logical bytes ≠ encoded bytes ≠ filesystem footprint ≠ remaining capacity. Conservative allocation and measured evidence; respect actual maximum file size. |
| Independent archive format | Standard tools must read ordinary payloads; complete published contract and standalone verifier/restore path accompany the data. |
| Search/recovery sans producer | Index original relative paths, sizes, times and provenance on catalogues; search while media offline. Fresh catalogue rebuild and targeted restoration. |
| Media copy/migration | Make selected multiple copies with per-target verification. Distinguish exact copy, repack/transform, medium movement, and retention. Never automatically delete source after migration. |
| Durable work | Visible progress, pause/cancel/reconcile/retry, partial success, explicit attachment requests and immutable receipts. |
| Command transparency | At each task, understand intended effects, options/defaults, equivalent invocation, conditional native step and actual result. Copying never grants authority. |
| Observable evidence | Byte hashes, metadata preservation/loss, support status and job results are different kinds of evidence; no implied authenticity, device write blocker or durable physical readback. |
| Human-accessible UI/UX | Task language, compact stable tables, immediate next action, clear status, readable units, keyboard and assistive access. |
| Measured efficiency | Bounded memory/queue/history/cache, predictable IO, responsiveness during long scans/encodes/reads, resource-limited concurrency. |
| Reproducible support | Honest release/host/FS/driver/role matrix, exact source, independent corpus; physical qualification explicit. |

Ownership clarifications:

- The producer wants useful logical preservation across vintage systems; there is no established requirement that Archivist itself execute on every vintage host. Access those filesystems via supported, owned, read-only OS drivers/adapters. Complete forensic images and sector-by-sector preservation are a separate workflow, not silently equivalent to file archives.
- Default data model should not require automatic recurring backups, system-image restoration, messaging, cloud, enterprise multi-tenant RBAC, internet-facing service or automatic tape robots. Such features have a cost and are not needed to solve primary tasks.
- Archivist can be production-quality without pretending that unavailable physical drives were tested. Differentiate software-qualified, file-backed-qualified, physical-pilot-qualified, supported-by-documentation-only, read-only, degraded, and not tested.

## 2.2 Journeys and critical tests

| ID | Starting situation | Expected workflow and visible output | Critical boundary |
|---|---|---|---|
| J01 | First launch, no project | Choose New archive, select local workspace/scratch, designate read-only source media and staging; wizard checks role map, lets user review all writes before control creation. | No implicit writes to original disks; ordinary-user operation. |
| J02 | Several source disks, only one connected at a time | Attach/label A, scan, browse exclusions/issues; later B; retain immutable observations. Build scoped selected complete packs when eligible sources present. | No false completeness if missing source or errors; no unnecessary rescan of unrelated sources. |
| J03 | Existing directory collection, finite staging disks | Plan directory groups, change policy and revise; show included/omitted files, predicted vs measured sizes, group dependencies and not-fit reasons; allocate staging across members. | Exact-once membership; physical pool counted once; measured allocation before copy. |
| J04 | Many small files, rare large file, files > FAT cap | Choose target and compression profile; see worst-case size/file limits before building. Standard split-object profile if independently qualified; otherwise explicitly refuse and offer different medium/size. | No silent omission/splitting promise; oversized file never disappears. |
| J05 | Archive source changed since scan | Report exact affected observation/entries; require new observation/revision or clear policy. | No mixed stale plan presented as exact verified observation. |
| J06 | Build to retained staging | Freeze plan/intent, review current target. Build and verify packs, publish immutable generation. View active phase, counters and receipt. | No overwrite, recoverable partials, source unchanged, no output marked complete before validation. |
| J07 | One staged archive to two disks and LTFS | Choose target matrix, independent domains and exact required pack closure; run copy jobs and retain partial successes. Finalize LTFS index, reload and verify. | Same bytes for copies; physical confirmation distinct; multiple folders on same disk are not redundant. |
| J08 | Device/mount path changed after unplug | Identify expected medium and observed current attachment; reconcile owned partials or ask for correct media. | Path alone grants no authority; failed attempt cannot erase accepted evidence. |
| J09 | Several external archives with no old workspace | Import only catalogue/index data with explicit local writes, label location and offline availability; rebuild index from sealed manifests. | No fabricated producer plan/source rows, no inherited grants, no implicit execution. |
| J10 | Find old file from offline archive | Search path/name/type, optionally exact known hash/date/source/size/media. Show archived evidence age, matching versions, exact required packs/media. Choose file/folder/whole archive and new target. | Search hit is not byte verification; request missing dependencies. |
| J11 | Complete or partial archive on multiple media | One restore session records requested selection, verified member/metadata closure, missing media, applied target policy; resume after insert; publish new folder only after verifying restored bytes. | Existing output untouched; no claim of full restore on partial scope; metadata loss explicit. |
| J12 | Verify historical copy alone | Open a trusted receipt/manifest, choose verify scope (inventory/encoded/decoded/restore test/remount physical readback), record evidence. Standalone recovery without original source/workspace or installed app. | Evidence scope, fresh vs historical status, present availability and authenticity remain distinct. |
| J13 | Move archive to new format/device | Copy unchanged if possible; repack is a distinct new archive with lineage and new proof. Verify destination and desired restore scope. | Old archive remains until separate explicit eligible retention decision. |
| J14 | Long-running job with interruption/failed disk | Foreground/UI follow same durable job, pause or cancel, wait for media, reconnect, inspect owned partials and resume with fresh review. Show clear outcome/next step. | No automatic uncertain replay, no false exit success, bounded shutdown/control acceptance. |
| J15 | Staging space pressure | Preview space and independent verified copies; quarantine an owned completed staging copy, undo, and only later separately approve permanent reclaim. | No source delete, no automatic eviction, no reclaim if evidence stale/unknown. |
| J16 | Need to audit/share an action | Show effects, exact chosen values, command/intent file, conditional native tool and observed outcome. Redact private paths by default. | Passive inspection never starts probes, touches media, writes config or authorizes. |
| J17 | Different filesystem/host at recovery | Preflight names and metadata, list loss/portability options, select strict or explicit portable sidecar/degradation. Compare restored logical content. | Never silently normalize ambiguous paths, discard a required stream, or claim native metadata fidelity not performed. |
| J18 | A release years later cannot install | Open static README and manifest; use ordinary TAR+codec independently for bytes, portable documented verifier for declared exact profile. | No external server, original DB, GUI or producer-host identity needed. |

These journeys—not the count of implemented buttons—are the product backlog's spine. Every newly proposed operation must serve a journey or a clear invariant. Anything else is a design candidate, not a requirement.

# 3. Evidence, archaeology and current state

## 3.1 What was actually examined

- Resolved the public repository, fetched both branch references and tag, cloned fresh, confirmed clean source. At audit start main/dev were both ca57919; source-tree identity equals tagged 2.4.2. This dossier subsequently adds planning documents and current documentation corrections on dev; no runtime source changes are included.
- Read current root instructions, architecture, TODO/ROADMAP, object/format/workspace/job/write/explanation contracts, 2.3 and 2.4 planning/evidence indexes, prior recorded workflow and release assessments; cross-checked actual registered actions, CLI parser, settings registry, source files, schema in an in-memory SQLite instance, literal format IDs/markers, and published release metadata. The latest owner instruction supersedes the earlier compatibility preference for future versions only.
- Downloaded the published 2.4.2 screenshot tutorial and decoded its 36 actual captured images; visually inspected first-start, settings, scan explanation, sources, plan, jobs, staging, catalogue, recovery and batch views. The existing release qualification is historical exact-source evidence, not a retransmission of all tests in this audit.
- Reviewed official archival/container standards and official documentation for related product workflows (section 10, references). Visual discussion is anchored principally in actual Archivist captures and comparable products' official manuals/screenshots or descriptions, not claims of personally operating every competitor. No competitor software was installed or benchmarked.
- The trace inventories 312 historical requirement, finding and gate records: 116 AP-/N24-/N241-/N242- records in annex 12 and 196 additional N23, document-scoped G0–G10, UX24/storage/transparency findings and numbered specification requirements in annex 17. Original texts, exact source locations, proposed treatment and mapped work packages are retained. The historical synthesis separately explains 36 consolidated requirements. These counts measure reachable records, not completion or every utterance in unavailable/truncated past chats.

## 3.2 Inventory (measured static counts, exact baseline)

| Surface | Count | Meaning |
|---|---:|---|
| Tracked files | 415 | Entire Git tree, includes tests/tools/docs/fixtures. |
| Python application modules | 74 | 39,349 physical lines, including comments and blanks. |
| Browser assets | 4 | 43,818 total physical lines incl application Python. |
| Registered read / write-or-control application actions | 87 / 51 | 138; 22 designated heavy reads; 8 additional lifecycle descriptions. The label is not a physical read/write assurance. |
| Top-level CLI command names | 74 | 112 total parser command paths, including nested families; 333 argument records. |
| SQLite schema | 37 tables | 281 columns, 65 indexes including SQLite autoindexes. Fresh in-memory schema from actual code. |
| Typed setting definitions | 21 | Separate UI preferences and typed defaults also exist. |
| Literal versioned format IDs | 67 | AST/text inventory, includes internal records, public evidence, transport and on-media names; not 67 archive file formats. |
| Literal marker/file-name candidates | 34 | Static match; not proof all are exported contracts. |
| Literal dictionary key candidates | 1,323 | Discovery aid. Not 1,323 independent public fields; dynamic values/keys require contract review. |
| Python function/class definitions | 1,062 | AST definitions, including nested scopes, with signatures/source lines and proposed owning modules; not a proof of every runtime path. |

Largest application files: recovery.py 3,860 lines; static/app.js 3,116; operation_explanation.py 2,483; jobs.py 1,738; application.py 1,506; collection_restore.py 1,443; cli.py 1,408; artifacts.py 1,319; retention.py 1,254; destinations.py 1,120; app.css 1,115; write_access.py 1,071; linux_tape.py 1,066; planning.py 1,033. This is evidence of concentration of responsibilities, not proof that all long code is bad. The specific issue is multiple reasons to change a unit and duplicated representation of responsibilities across interfaces.

## 3.3 Current qualification — what is already good

Published 2.4.2 on 5 Dec 2026 (21:55:25 AEDT):
- 19 actual native OS/interpreter reports, 1,307 outcomes each: 24,833 total case outcomes, 23,489 passed, 1,344 skipped, zero reported failure/error. These are repeated configurations, not 24,833 unique tests.
- Chromium/Firefox/WebKit native and Chromium fallback browser paths: 60 workflow checks and 36 hash-bound captures per path.
- Required six Linux image FS workflows; additional ext2/ext3/F2FS/JFS and original HFS read-only; eight native Apple cells per architecture and three Windows Server cells; actual named runtime/driver matrix governs each claim.
- Live Everything, Btrfs owned snapshot fixtures, upstream Linux LTFS FUSE file backend, synthetic million-entry EFU and nine measured filesystem scan runs. The synthetic corpus does not prove million-real-file traversal or production tape throughput.
- Cross-host golden corpus: nine source/target combinations, 30 policy/scenario cells, 26 verified restores and four expected incompatible-host refusals, with explicit degradation observations. No universal exact metadata claim.
- Independent portable/wheel/sdist/restore checks and sealed qualification release, plus previous clean local tag run (1,281 passed, 26 skipped).
- Prior post-publication receipt and assets hash checked. This audit verified tag/source/metadata and inspected the tutorial, not all 19 suites again.

2.4.2 is a credible scoped maintenance baseline. It is not proof of physical LTO/HBA/FC/SAS performance, actual Windows client laptop, every filesystem driver, OS-level write protection, recovery from all power loss, or all assistive workflows. Physical tape remains NOT_PERFORMED. Source: [tagged qualification index](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/validation/v2.4.2.md), [release](https://github.com/Julesc013/archivist/releases/tag/v2.4.2), [run](https://github.com/Julesc013/archivist/actions/runs/47507264433).

## 3.4 Historical themes to preserve, not merely the implementation

| Era | Established requirement | 3.0 treatment |
|---|---|---|
| V12/V13/V20 → 2.0 | Verified input history, logical TAR artifacts, directory-first planning, portable independent readback, no-replace publication. | Keep provenance and invariant tests. Remove active V12/V13 data migration and historical naming from new writer. |
| 2.1 | Plan/media review, verified compression estimates, duplicate groups, health evidence, Btrfs, POSIX metadata, PAR2, mounted LTFS. | Retain as isolated domain capabilities; separate optional supported profiles. |
| 2.2 | Multiple independently acquired source disks → retained staging → measured copy to disk/tape; real filesystem role checks and reattach. | Make this the first-class task, not advanced forms. |
| 2.3 | Typed settings, observations vs snapshots, durable jobs/cancel/reconcile, volumes and attachments, multi-pool placement, collections, retention and sequential transport. | Normalize identities and state; remove fragmented duplicate state surfaces. |
| 2.4.0 | Reliable restored-byte verification, role/capacity split, native filesystem and metadata, GUI focus/progress, archive fleet/adoption and batch migration. | Retain behavior; elevate search, medium workflow and copy proof. |
| 2.4.1 | Explicit workspace approval, scoped current external write authority, scratch, proof-bound storage and tape policies. | Preserve or strengthen invariants; streamline presentation only. |
| 2.4.2 | Passive operation explanations, exact intent, shell rendering, shared native recipes, redacted diagnostics, current source-volume protection. | Unify descriptor, CLI, UI, job and actual execution; human review first, exact evidence expandable. |

Historical specifications and accepted plans are worth retaining intact as design provenance, including failures. They should not remain parallel normative documents for 3.0.

## 3.5 Gaps and partially realized ideas

**Implemented but incomplete at the product level:** catalogue adoption searchable by package/object but not ideal offline file-level index; selected recovery effectively whole packages plus metadata closure rather than intuitive per-file restore; sequential multi-target batches (not a resource scheduler); review and display contain all necessary information but often expose internal IDs, byte counts and repetitive commands; native streams are explicit only for bounded supported Apple forks/FinderInfo and Windows ADS selections; file-backed tape/transport evidence is distinct from physical qualification; metadata observations and actual snapshots remain separate but names still confuse.

**Deferred/conditional:** bounded safe local concurrency; autonomous scheduling/scrub and lifecycle policies; dedicated LTFS sequential sealed staging with an explicit local spool; intra-object and cross-medium spanning; robotics; encryption/key custody; more native metadata (ACLs, ownership, hard links, sparse, EFS etc.); APFS/VSS/LVM/ZFS snapshot creation; verified specialist/native drivers and actual client/tape hardware; efficient trustworthy incremental acquisition with changes/reconciliation. Preserve intentional limits; choose when to deliver instead of claiming everything already works.

**Assurance weakness from prior assessment:** the historical detection campaign could credit an unrelated failing test as detection rather than require evidence of the intended behavioral invariant. This is a *qualification harness quality finding*, not evidence that the released application's data-safety rules were violated. 2.4.3 must strengthen the evidence admission: valid positive controls, explicit behavior/outcome assertions, independent observation, and separate error/inconclusive classification. Do not inflate results by test count, reuse prior receipts for new source, or use arbitrary real devices as test fixtures.

# 4. Legacy audit and decision ledger

## 4.1 Important boundaries

Do not equate legacy with old date or ugly name. A reliable implementation of a hard storage invariant is valuable. A clean small new abstraction that weakens recoverability is worse. Count deletion of code only after the substitute passes equivalent behavioral evidence. There should be one writer and one canonical model after convergence.

| Current feature/debt | 2.4.3 | 2.5/3.0 decision and rationale |
|---|---|---|
| AP20Archive/1 and /2, AP20Package/1 and /2 | Preserve writers/readers and exact bytes. | Retire active writers after format decision. Existing PAX payload is already standard: retain its useful implementation and compare a thinner standard-first envelope. Use existing released reader for historic data; isolated reader only if its cost is small. |
| .ap20 transfer; AP20Workspace/1–4; SQLite APP_ID 0x41503230; schema 1–4 migrations | Preserve existing functionality. | Fresh distinct database identifier and schema 1 under new contract; no active historic migrators. Export/import typed catalogue data with no execution authority. Optional isolated read-only conversion, never attach old data as new workspace. |
| AP20-* marker/folder/lock and ArchivePlannerKitTransaction/1 | Keep valid old protocol. | Retire old prefixes, replace ownership/publication private markers with one specified typed protocol; public on-media names legible and stable. No shared meaning across unrelated record types. |
| V12/V13 legacy_refs and migration executable paths | Historic evidence intact. | Delete active command/writer and table; optionally keep a separately maintained offline importer if demanded. Never load old executable artifacts. |
| Frozen standalone RESTORE.py coupled to recovery.py monolith | Maintain original helper semantics. | Reusable small recovery library with deterministic standalone capsule, readable format spec + conventional tools. Existing sealed helpers remain unchanged. No second implementation of safety logic. |
| Archive helper HTML/README regenerated for subset or envelope | Keep exact historic contract. | Separate immutable archive-wide manifest from physically present copy/volume; human report generated from it, never separate source of authority. Optional static report not required for data validity. |
| 74 top-level commands, 138 action IDs, preflight_ duplication | Fix consistency and discoverability. | Group nouns/tasks; one operation descriptor manages normalized input, effect policies, review, executor/result. Old names not dual maintained unless tiny aliases actually help. |
| operation_explanation.py and native recipes (long and overlapping) | Correct actual defects, not cosmetic changes. | Split into ops/explain.py, ops/intent.py, cli/quote.py, ops/recipes.py/registry.py. Same material inputs and resolved commands used by execution—not hand-curated duplicate lists. |
| SQL table snapshots represents scans | Clarify labels. | Rename observation in code and schema; filesystem snapshot separate. No migration obligation. |
| Legacy path-based destinations / volumes layered on earlier model | Maintain reviewed rebind behavior. | New medium + attachment + role + evidence model; only current binding supplies IO target, no persistent write grant; attachments rotate while immutable history stays. |
| Mutable build/catalogue generations and many storage-specific milestones | Keep correct recovery. | Explicit immutable archive manifest/generation and content objects, publication receipt per copy, working job attempt separately. One reconcile contract per adapter. Keep separate sequential constraints. |
| Older compatibility floors Python 3.8/SQLite 3.31, ES5 bootstrap and ES2017 app | Preserve advertised floor. | Prefer maintained modern Python 3.12+ (check runtime lifecycle at freeze) and tested SQLite capabilities; supported modern browsers, no legacy JS scaffolding. Recovery can have a separate practical floor. Access vintage filesystems from supported hosts, don't require old interpreter. |
| Legacy Windows PowerShell encoded inline intent transport | Preserve working exact command. | Canonical UTF-8 intent file plus standard argv and a clean stdin option where appropriate; shorter portable invocation. Keep shell-specific rendering only where independently qualified. Do not rely on shell evaluation or allow guessed commands. |
| Giant static HTML/app.js and repeated form/state mapping | Targeted polish only. | Componentized TypeScript or well-typed JS modules, build-time tooling only, compiled local bundle. Shared generated descriptor forms/validation, task-specific UI where warranted. |
| jobs and operations overlapping state, large history payloads | Improve outcome/quality. | One durable job/attempt model and independent immutable evidence receipts; bounded cursor events/summaries; distinguish device uncertainty. |
| settings keys intermixed with UI defaults | Improve human units and grouping. | Separate project policy, source/preset/medium policy, per-intent override, local preference/supported capability. One resolution with origins; material changes stale review. |
| Generic util module and many untyped dicts | Only focused regression. | Narrow typed boundary modules with concise names. No blanket type hierarchy or ORM; use dataclasses/typed records + actual validation. |
| Historical release/provenance docs, old test fixtures | Keep. | Preserve as history; create new normative docs; never edit old receipts to match design. |
| Experimental raw transport and native Linux tape | Honest conditional scope. | Isolate in adapter; format decision for sequential media distinct from common archive format. Do not make custom raw tape mandatory for 3.0 or quietly drop user workflow. |
| PAR2, snapshots, Everything, health tools | Retain functioning optional feature. | Plugin-like explicit adapters (not arbitrary third-party plugin framework). Optional, bounded, qualified, discoverable. Delete any adapter only if not serving accepted scope and document alternate. |
| Source protection, readback, no-replace, cancellation, authority, original-helper independent recovery | Non-negotiable. | Transfer intact behavioral contract, consolidate implementation. No convenience-based removal. |

The exact disposition of all 74 modules and 4 assets is in annex 01; 138 registered operations and 8 lifecycle surfaces in 02/03; 112 CLI paths and 333 option records in 04/05; 37 tables, 281 columns and 65 indexes in 06–08; 21 settings in 09; format/marker candidates in 10/11; 415 tracked files in 13; typed-record discovery list in 14. “Retire” means remove from **new** active contract after equivalent requirements are addressed, not remove history or delete user data.

## 4.2 Things to stop doing

1. Do not build new features as a new command family plus a separate page plus a hand-coded explanation plus a new JSON envelope when the existing concept suffices.
2. Do not let implementation names leak as essential user vocabulary: users seek “Scan source”, “Build archive”, “Copies”, “Restore files”, not catalogue generation, frozen-selection ID, or internal action key.
3. Do not display exact raw bytes/UUIDs/long paths as the primary information; keep them one click away.
4. Do not conflate a successful scan, a plan, a verified data object, a copy, a physically independent replica, a restorable set, and a retained stable archive.
5. Do not preserve old schemas or behaviors to avoid an imagined consumer if they are complicating the new design. Preserve a documented exit path and immutable historical artifacts.
6. Do not write a bespoke filesystem, compression codec, encryption algorithm, or parity system. Own only the domain format and orchestration that standards cannot supply.
7. Do not rewrite because a file is long. Separate responsibilities, introduce invariant tests, move proven behavior, then delete obsolete entry points. Measure before replacing efficient code.

# 5. Target architecture

## 5.1 A single modular product

Proposed dependency direction (not a promise about exact directory count):

```mermaid
flowchart TD
  CLI[CLI] --> OPS[Typed operations]
  UI[Local UI] --> OPS
  OPS --> JOB[Jobs and current review]
  JOB --> DOM[Domain services]
  DOM --> DB[Local catalogue]
  DOM --> MED[Media adapters]
  DOM --> FMT[Archive contract]
  MED --> OS[OS and tools]
  FMT --> REC[Independent reader]
  FMT --> STD[Conventional tools]
```

Domain models and archive/recovery libraries do not import presentation or workspace policy. Database repositories implement explicit transactional queries. Platform/tool adapters expose capabilities and actual IO; presenters never implement planning, authorization or copy steps. Core services receive resolved typed intent and constrained role handles; do not parse arbitrary shell commands. UI and CLI consume exactly the same public operation descriptor and result schema. Local HTTP is a UI transport, not a remote service product.

Proposal: retain one `archivist` Python namespace and introduce a small number of domain subpackages under the existing `source/` root first. Evaluate moving to conventional `src/archivist/` only as one atomic packaging change if it improves the portable/installable workflow; the directory spelling itself is not an architectural improvement. Retain a small portable entry point and independently packaged recovery capsule. The baseline AGENTS.md required flat `source/`; the planning update scopes that rule to V2 maintenance and explicitly authorizes a deliberate V3 structure change. This dossier does not move runtime code. Prefer a handful of domain subpackages over dozens of nested generic layers. The following are ownership boundaries, not an instruction to create every listed subpackage and file on day one; start with 5–7 cohesive domains and split only when responsibility and tests justify it. Examples:

| Package | Concise responsibility |
|---|---|
| domain/ | typed IDs, byte units, errors, policy and records; no IO |
| ops/ | registry.py, dispatch.py, intent.py, explain.py, review.py, authority.py, recipes.py, events.py |
| db/ | schema.sql, connection.py, narrowly scoped repositories; no domain/UI algorithms in SQL glue |
| scan/ | acquire, walk, backends, index, classify, diff |
| plan/ | group, revisions, selection, capacity, allocate, sample |
| archive/ | format, encode, build, verify, publish, copy, parity, metadata, report |
| catalog/ | search/index, imports/exports, copies, metrics; rebuildable file index |
| restore/ | select, session, apply, verify, publish |
| recoverlib/ | standard format reader, manifest/codec, verification, safe extraction, portable path mapping; no project dependency |
| media/ | identity, attach, capabilities, protection, staging, retention, health; optional ltfs/tape/snapshot adapters and platform observations |
| jobs/ | state, queue, worker, control, progress, history and resource admission |
| platform/ | checked paths, IO, locks, hashing, tool execution/runtime |
| cli/, http/, ui/ | presentation and adapters only |

Start with fewer files if responsibilities fit. Split by stable reason to change and testability, not arbitrary line count. Short readable names: use `ops/explain.py`, not `operation_explanation.py`; qualifiers supplied by namespace. Names should describe work rather than generic `helper`, `manager`, `util`, `data`, `thing`; allow simple conventional `types`, `config`, `io` when meaning is clear. Do not produce a zoo of one-function modules.

### Runtimes and dependencies
- Keep Python as primary engine unless actual benchmark establishes language bottleneck that native libraries/IO cannot address. A full C++/Rust rewrite has large validation and packaging cost and does not solve conceptual problems.
- Aim Python 3.12+ as the proposed floor (upstream security lifecycle through October 2028 [R21]) or a maintained newer floor at release freeze; test exact runtime/SQLite combinations. Remove old syntax/stdlib compatibility code only when new floor explicit. SQLite stays suitable for local transactions and indexed metadata; select a proven safe supported journal mode per actual library and storage; no unsupported concurrency on network/LTFS DB.
- Prefer standard libraries and selected mature components (codec, browser build/test, schema validation if genuinely useful). Evaluate licences, offline packaging, dependencies, security updates and startup. No default external service/network.
- Modern local browser with modular, typed build artifacts; standard DOM and accessibility primitives, modest build-time dependency. Evaluate Preact/Svelte/vanilla TS with a representative complex table and focus test; choose one, not multiple frameworks. Native Qt/Tauri/Electron packaging only if a measured offline/OS integration problem justifies it. Keep browser UI local, loopback-bound, short-lived session authority, no arbitrary remote operation endpoints.
- Independent recovery contract and supported libraries have their own lifecycle; basic recovery through common tools should not require the modern app runtime.

## 5.2 Avoid replacing one monolith with another

- `ops/registry` should be the sole typed operation schema (input, defaults, effects, availability, handlers, result, queue/review policy, UI/CLI names). It is declarative; no duplicated execution algorithm.
- `ops/explain` renders normalized intent with cached evidence only; `ops/recipes` provides actual typed tool invocations; both read from the same resolved descriptors used by runtime, and distinguish planned, conditional and observed steps.
- Separate task orchestration from actual physical IO. Audit and test storage capability policy once, then invoke an adapter only through the constrained role/identity boundary.
- All working-state transactions have consistent ownership with documented IO/DB order: durable intent; validate/review; attempt; write only owned partials; verify; commit externally; append receipt; reconcile DB. Do not falsely presume one transaction across SQLite and media.
- Read models and caches are reconstructible; immutable manifests, receipts, observations and accepted decisions are facts. No cache or UI selection becomes authority.

# 6. New domain and schema

## 6.1 Vocabulary and objects

| Name | Meaning and identity |
|---|---|
| Project | Local control context and policy, independent of physical source. UUID; not needed to restore data. |
| Source | Named logical origin and operator selection, potentially different attachment over time. Stable source ID. |
| Medium | Operator-labelled logical storage carrier or defined backing object; UUID/marker; not equal to manufacturer serial or mount point. |
| Attachment | Host, observed storage/backing identity, mount/path and observed capabilities at a specific time; active or historical. |
| Role | Source, control, scratch, staging, replica, recovery, transport; defined allowed operations and observed scope. |
| Observation | Immutable scan result with method, inclusion rules, completeness, errors and provenance. Not a filesystem snapshot. |
| Entry | Original relative name segments and kind, logical bytes, metadata claims, content digest when learned, observation ID. |
| Snapshot | Actual filesystem frozen-source object where supported, owned lifecycle; never a synonym for observation. |
| Plan revision | Immutable selected observations, policy and exact membership; revision lineage, explicit exclusions. |
| Pack plan / pack | Planned logical group vs immutable encoded payload and manifest; no claim of encoded size until measured. |
| Blob | Encoded immutable object identity (algorithm, digest, length); pack/copy refers to blob. |
| Archive | One immutable sealed generation: archive_id plus exact manifest digest. Optional collection_id groups generations; additional packs, changed selection/names/metadata or encoded references create a new ID with lineage. |
| Copy / location | Manifest + enumerated present objects at a specific medium/attachment. Durable copy ID independent of present path. |
| Verification | Timestamped observed evidence, method, checked selection, result, reader version and context. No perpetual “verified” boolean. |
| Catalogue | Rebuildable offline search/lookup and medium locator, imported from sealed manifests. Not required for restore. |
| Selection / review | Freeze exact entry/pack/target closure, effective parameters and current observations. No permanent permission. |
| Job / attempt / event | Durable requested intent, one or more attempts, phase/event, primary failure, result; retry and control receipts. |
| Restore session | Owned selected target and scratch, verified closure and partials, requested vs restored evidence; no final publish until complete scope. |
| Retention case | Reviewed eligible owned copy, quarantine/undo/reclaim actions and qualifying evidence. Defaults off. |

The distinction between archive identity and copy identity solves many current problems. One immutable archive-wide manifest can be found on several media, each with its own present coverage. Changing target path, operator label or mount must not change archive content digest. Retaining different encoded payloads requires new content identity and archive generation. Copies, catalogue derivations and receipts bind archive_id and exact manifest digest. Repacking is a transformation with lineage, not a copy. Local display labels can change separately; preserved recovery namespaces/path mappings cannot change inside a sealed generation.

## 6.2 Proposed normalized working schema (not final DDL)

| Domain | Entities and main relationships |
|---|---|
| Project/config | project(id, schema_version, created_at), policy_revision(project_id, rev, typed_policy, digest), preference(local, key, value) |
| Storage | medium(id, label, type), attachment(id, medium_id, host_id, observed_identity, path, capabilities, observed_at, detached_at), role_binding(id, project_id, role, attachment_id, scope); capacity_domain observed separately from failure_domain. |
| Acquisition | source(id, label, scope), observation(id, source_id, attachment evidence, acquisition_policy_digest, state, coverage, observation_digest, times), entry(id, observation_id, parent_id, original_name, type, size_bytes, times, metadata_ref, content_digest?), finding(entry_id/observation_id, code, severity, evidence) and snapshot(id, lifecycle, provenance). |
| Planning | plan_revision(id, parent_revision_id, immutable_policy, digest), plan_input(plan_revision_id, observation_id, namespace), pack_plan(id, plan_revision_id, reason, requested codec, limits), pack_member(pack_plan_id, entry_id) unique once in plan, selector + selection_member; allocation + placement. |
| Data | blob(digest_alg, digest, size_bytes, kind), pack(id, pack_plan_id? external optional, manifest_blob, payload_blob(s), profile, actual lengths), archive(id, manifest_digest, defined logical scope, complete declared plan or partial), archive_pack(archive_id, pack_id, required, dependency). No invented local plan/source FK for external archive. |
| Copies | copy(id, archive_id, medium_id, publication_digest), copy_object(copy_id, blob_digest, path), location_history(copy_id, attachment_id, observed_at, status), verification(id, copy/archive_id, scope, method, observed context, result, evidence_digest). |
| Index | indexed_entry(archive_id, pack_id, entry_ref, original relative path, path-key, type, bytes, time, digest?), generated search indexes with explicit normalization for querying; index versions tied to manifest digest. |
| Staging | pool(id, policy_revision), pool_member(pool_id, medium/attachment, role), reservation(id, pool, capacity_domain, pack, bytes, state); uniqueness and actual capacity recheck. |
| Jobs | intent(id, normalized typed input, digest, selection_ref, policy_revision), job(id, intent_id, state, times), target(job_id, selected copy/target), attempt(id, job_id, lease owner, times, result), event/id/cursor, current progress, control_receipt(request_id, job_id, generation); evidence receipts separate. |
| Lifecycle | restore_session(id, selection_ref, target_binding, scope, state), completed_member evidence, publication_receipt; media_event, retention_case, lineage(transformation), measurement(codec/data profile evidence). |

The fresh schema is a one-time V2→V3 reset, not a policy of discarding future user projects. Before stable 3.0, define supported upgrades or an explicit export/rebuild path, consistent backup and interruption recovery, newer-version refusal without writes, and retained-evidence preservation. Database evolution never rewrites immutable archives.

Prefer local SQL with actual FK and unique constraints, transactional reservations, explicit indexes justified by measured query plans. No document-shaped opaque tables for data that must be searched. Typed versioned JSON fields are fine for sparsely queried structured evidence; not a dumping ground. Do not invent tables to hit a target number.

**Field decisions**:
- Rename `snapshots`→observation, `snapshot_id`→observation_id. Preserve actual native snapshot ID separately.
- Replace ambiguous `id`, `state`, `detail`, `size`, `bytes`, `capacity` at interface boundaries with domain names and units. SQL primary key id is fine when table meaning clear. Use enums for states, errors and operation names; presentation words separate.
- `logical_bytes`, `encoded_bytes`, `decoded_bytes`, `footprint_bytes`, `free_bytes_observed`, `reserve_bytes`, `reserved_bytes`, `max_file_bytes` distinct. Store exact signed integers with limits; JSON representation of large integers and nanosecond times as defined exact decimal strings where JS cannot safely represent them, UI displays human units with exact expandable value.
- Use UTC RFC 3339 human/event timestamps with precision declared; stable UTC ordering, display local zone; original filesystem timestamps as integer nanoseconds or other actual precision; do not fake birthtime/ctime or infer cross-system relation.
- Digest is algorithm+domain+bytes, not filename, UUID, signature or authority. Use raw sealed bytes for file integrity; deterministic serializers for newly generated manifests/intent if needed. RFC 8785 JCS has specific number/string rules [R8]; restrict inputs or use decimal strings, use tested implementation before claiming conformance. Do not “sort JSON” by hand and claim canonical cross-language hashing.
- Name identity: store original path **segments** with explicit source-platform encoding, display string separately, preserve raw Unix byte names where legal and supported via reversible representation, Windows name semantics explicitly; never use normalized UI text as authority or sole identity. Relative payload names generated safe; path mapping and collisions explicit. No absolute, parent-relative or device paths from an on-media manifest in target extraction.
- Distinguish not applicable, not observed, unsupported, omitted, intentionally degraded, error, verified. No empty string or zero that means all of these.
- No stored token, approval identifier or historical job flag authorizes future control/media writes. Imported project/catalog data rebinds only after explicit local approval.
- Avoid separately mutable job/operation tables declaring the same completion. Job completion and archive/copy publication are separate facts. Use versioned typed results rather than ad hoc detail/error dumps.
- Define precision and maximums in schema and actual builder and reader. Measure limits: do not merely copy the old 16 MiB JSON, 128 KiB manifest line, 20 million members, 100,000 references, 256 TiB caps as an asserted scalability promise.

Annexes 06–08 provide exact current table/column/index inventory and proposed target rule for each; 14 lists candidate literal keys with source locations. Before 3.0 contract freeze, classify dynamic/public records by owner, version, lifecycle, required/optional semantics, type, unit, nullability, default, validation, forward behavior and privacy—not just replace names mechanically.

## 6.3 Authority and state

Permission and storage facts are distinct. Ask the operator to assign roles and choose intended resources before any application write; allow a passive initial review without creating control. One operation review shows what is material, one explicit approval covers only that current reviewed scope. Read-only source roles and protected backing domains override writable scopes. Unknown required separation refuses. Use real independent OS/media/hardware write protection when required; software is not an OS-wide lock. OS access-time or other read side effects may exist, communicated honestly.

Use explicit states with reasons:

| State | Meaning / next action |
|---|---|
| Draft | No work accepted; description only. |
| Reviewed | Material intent and observed requirements bound. No write authority until approved; stale means re-review. |
| Queued | Durable accepted work pending resource admission; recheck applicable review/identity at execution. |
| Running | Owned attempt, current phase and progress; device and transformation evidence as applicable. |
| Waiting | Need media, space, user decision, unsupported capability or explicit current review; reason and next step, no hidden writes. |
| Paused | Safe checkpoint with retained owned work; resumption revalidates meaning and target. |
| Interrupted | Previous process/connection ended unexpectedly. Reconcile observed state and current target. No uncertain automatic replay. |
| Failed | Primary failure and retained partial/evidence; possible reviewed retry. |
| Cancelled | Accepted stop, actual end/cleanup state explicit; retained useful bytes stay bounded and owned. |
| Completed | Exact requested operation outcome satisfied. This is not necessarily physical durability of every file. |

Controls (pause requested, cancel requested) are distinct from confirmed worker state; no toggling “success” because a button was pressed. State transitions checked by a single model. Browser loss does not cancel job; command/session status and final exit match job outcome.

**Resource safety:** one local coordinator first, short DB transactions, independent control path. For future concurrency, schedule only jobs with distinct proven resource claims; shared capacity reservations atomically accounted, per-medium/tape-drive exclusive use, dependency DAG, memory/CPU/temp IO ceilings; uncertain backing/identity is not independently schedulable. No multi-host shared writer initially.


# 7. Archive format: standard payloads and a smaller durable contract

The detailed format decision, layout candidates, data records and experiments are in [Archive-Contract.md](Archive-Contract.md). This section records the product decision and tradeoffs; the final wire profile must follow the reader/interoperability experiments.

## 7.1 What we own and what standards already solve

Archivist 2 already writes PAX TAR, optionally gzip/Zstandard. AP20 names the surrounding catalogue/package/workspace/receipt contracts; `.ap20` is an evidence transfer, not the payload codec. Replacing AP20 therefore does not require abandoning standard TAR. The existing standard payload is one of the strongest longevity properties to keep.

| Candidate | Useful property | Limitation for this project | Proposed disposition |
|---|---|---|---|
| PAX TAR, optionally gzip or Zstandard | Mature streaming container and ordinary extraction; fits sequential storage. | Single-file retrieval from a large compressed stream can require much decoding; native metadata interpretation varies. | Preferred payload foundation; benchmark pack granularity and document metadata profile. [R2, R6] |
| ZIP/ZIP64 | Familiar directory/index, independently compressed members and broad user tools. | Cross-platform metadata, large sequential write/read behavior and damaged-directory recovery need comparison; encryption extensions are not a universal common contract. | Benchmark alternative for small-file/random-access workflows; do not select merely for familiarity. [R5] |
| BagIt | Standard directory package with payload and fixity manifests, understandable with ordinary tools. | It does not implement Archivist's job state, copy coverage, native metadata, file selection, media scheduling or source consistency. | Strong candidate for interchange envelope/profile around immutable packs; genuine conformance or clearly distinguish own format. [R1] |
| OCFL | Versioned preservation object layout with content inventories and fixity. | A repository object/version model is not automatically the best removable-media or single-drive tape model. | Evaluate export/storage adapter or influence; do not impose full OCFL repository behavior without a use case. [R3] |
| Restic/Borg/Kopia style repository | Deduplication, repeated snapshots and rich recovery in their intended models. | Repository graph/keys/index/garbage collection and cross-object dependencies may conflict with independently recoverable removable packs. | Study proven techniques; do not silently turn Archivist into a general shared-dedup backup repository. [R11, R12, R14] |
| New custom binary container | Could tailor framing, direct offsets and native metadata exactly. | Parser, ecosystem, repair tooling, fuzzing, specification and independent-reader cost become ours permanently. | Reject as default. Reconsider only if measured requirements cannot be met with established primitives. |

There is no universal perfect format. Tape favors long sequential IO and complete independently checkable groups. Interactive recovery favors small read amplification and quick file lookup. Maximum portability favors a simple conventional layout. Compression and deduplication improve capacity at the cost of extra dependencies and failure coupling. Evaluate these tradeoffs using the actual workloads; do not choose them by aesthetics or algorithm novelty.

## 7.2 Proposed common contract

The stable profile should separate five concepts:

1. **Logical archive manifest:** what the archive claims to contain; source namespaces, entry selection and required preservation profile, pack references and dependencies. Immutable. It must not embed current host paths or transient approvals.
2. **Pack payload and entry manifest:** ordinary payload bytes plus exact entry identity, original names, lengths, digests and required metadata. Derived container metadata and authoritative manifest must agree. No conflicting mutable copy of the same fact.
3. **Physical copy/volume manifest:** which immutable objects are present here, where, with what measured hashes and sizes. This can be a proper subset of an archive; missing dependencies remain known. No rewriting the logical identity just because data was copied to another medium.
4. **Publication and verification evidence:** what was written, committed and observed at a particular time, with clear declared scope. A recent full decoded readback is stronger evidence than a cached catalogue check. Neither inherently authenticates the publisher or proves a hardware reload.
5. **Recovery kit:** versioned human instructions, a readable machine specification, known test corpus and independently executable reader. Optional static HTML is generated display. Helper bytes are data until deliberately executed from a trusted source; opening an archive never runs its helper automatically.

Use simple public names and an explicit format declaration. A candidate might contain `archive.json`, `packs/`, `files.jsonl.gz`, `copy.json`, `checksums.sha256` and a `recovery/` folder. The final exact layout belongs to the selected profile in the format worksheet; these illustrative names are not a frozen promise. If BagIt is selected, follow its exact normative names and directory rules rather than relabeling it while claiming conformance. Do not replace sensible standard names merely to remove an old brand.

Separate versions for archive profile, metadata features, working database, operation intent, job events and app. Unknown **required** features refuse. Optional display-only fields may be preserved/ignored under an explicit rule. A newer app does not rewrite old committed archive metadata. Public records remain compact and bounded; record limits are writer/reader contracts with tested examples, not promises that all maximum values perform well.

## 7.3 Targeted recovery and pack size are linked

Current defaults target approximately 100 GB logical packages, with 10/200 GB minimum/maximum policy values. That may be reasonable for some sequential jobs, but it can make restoring one small file costly. 3.0 should show **files to restore**, **bytes to write**, **estimated bytes to read/decode**, **required packs**, and **required media** separately. A file picker that extracts an entire 100 GB package is not adequate selected-file recovery.

Candidate approaches include smaller independent packs, deterministic within-pack member order with indexes, individually compressed objects, or supported independently decodable frame blocks. An offset into a compressed stream is not automatically a valid seek point. Indexes must be hash-bound to the actual encoding and exact frame semantics. Recovery should skip writing unrelated files while still honestly reporting whatever preceding data must be read to validate/reach a member. A tiny-file workload, a huge-file workload and LTO streaming must all be benchmarked before defaults are frozen.

Use workload presets as transparent starting policies: directory-oriented general archive, mostly already-compressed media, many small documents, fast selective restore, sequential tape transfer. Show actual encoder/profile and size goals; no opaque magic recommendation. Keep gzip/plain TAR as portable options when zstd is unavailable; never silently substitute encodings after review.

## 7.4 Features and their constraints

- **Checksums:** SHA-256 remains a conservative interoperability default. Another hash is optional only with explicit algorithm identifiers and independent tooling; replacing the hash cannot substitute for reading the data or create authenticity. Archive digest and per-file digest have different meanings.
- **Deduplication:** retain duplicate detection. Default new packs should recover independently, without a global shared chunk repository. Consider per-pack or bounded within-archive dedup only when measured benefit pays for reference validation and restoration dependency. A later repository mode would be a separate explicit profile.
- **Parity:** standard PAR2 sidecars can remain optional. Declare data coverage, overhead and verification. Repair to a new owned copy, then perform ordinary integrity verification; never mutate the only archive silently. [R10]
- **Encryption:** use a documented external format such as age if adopted; design offline key recovery, recipients, changing recipients, metadata exposure and tool packaging together. No custom cryptography. Key loss cannot be repaired with parity. Encryption may hide searchable filenames from external catalogues, so expose that policy. [R9]
- **Oversized files/spanning:** decide whether first stable 3.0 must split a logical file. If supported, independently framed segments carry offsets/lengths/digests, full-file digest and exact required segment list. Medium splitting must not create an undocumented byte stream that can be reassembled only by the original project DB. If deferred, explicit preflight refusal and alternative-medium guidance remain required. Include design in format review before freezing it.
- **TAR interoperability:** ordinary extraction can recover ordinary file bytes; exact native metadata/profile verification may require the documented reader. State which promise is satisfied, and prove both paths separately. Do not promise forensic or complete filesystem image fidelity from logical archives.

# 8. Acquisition, planning, transfer and recovery services

## 8.1 Acquisition

Keep filesystem traversal the cross-platform default and indexed providers optional. An Everything/EFU export is a recorded index observation, not proof that all current source files were enumerated or read. Record acquisition method, source attachment, coverage rules, elapsed stages, errors, skips, link policy, mount boundary policy and any content hashes. Prefer streaming/batched ingestion and bounded frontier/path cache. Hash actual source bytes at build time with before/after consistency checks; a content hash from an earlier scan is evidence of that earlier observation.

Read failures should produce useful partial evidence and a clear decision: retry selected failures, rescan affected subtrees, continue with a deliberately reduced selection or stop. Do not drop failures from totals or treat a scan with errors as complete. Completed immutable observations remain comparable. Planning from partial observations is allowed only when scope is visibly partial and the selection excludes unresolved claims. New source observations do not mutate prior plans.

Preserve names, directory hierarchy and empty directories. Distinguish original names from portable target mappings. Unsupported symlinks, hard links, special nodes, alternate streams and metadata have explicit rules. Logical file mode defaults should remain narrow; additional metadata fidelity must be named and independently verified. A raw filesystem-image workflow may be linked or integrated later, but it is a distinct acquisition profile and recovery obligation.

## 8.2 Portable Windows planning to Linux execution

This deserves its own first-class workflow. The current transfer/import path does not justify reusing host-specific observed identities as if a Linux mount were the original Windows attachment. Preserve the logical package decisions through a portable plan bundle: selected source namespace, relative entries, observed content basis, policy, membership and intent. Import into a new local project with no inherited authority. Let the operator map each logical source to its current Linux root, inspect actual driver/name semantics, and reconcile the source against the promised observation basis.

A source with robust content evidence can retain the plan when the logical selection/content and current capability agree. Where observation fidelity is insufficient, perform a new scan/hash/diff and create a new revision, explaining exactly why. The goal is to avoid needless reconfiguration and loss of grouping decisions while refusing unsafe identity inference. Everything cached paths, drive letters, inodes and device IDs are not portable source identity. Test partial/offline sources, long paths and cross-platform name mappings. An already-built archive copy is a different simpler workflow and must not be used to claim this one is complete.

## 8.3 Planning and placement

Plan in logical groups with immutable revisions. Existing directory-first grouping is useful. Operators need to see the selected sources/subtrees, grouping reason, files and directories, codec/profile, estimated size and confidence/basis, and dependencies. Support meaningful label changes, split/merge/move operations with a stable selection preview; revisions preserve prior decisions and lineage.

Measured allocation occurs after building or from already verified objects. Account for encoded payload, manifest/receipt/recovery kit, native sidecars, parity, encryption framing if selected, destination filesystem footprint and allocation granularity, spool needs and reserve. Distinguish a filesystem capacity domain from a physical failure domain; several volumes may share one pool, and several mount points may resolve to one device. Show not-fit reasons before writes. Never use advertised compressed tape capacity as free space evidence.

**Proposed spool equation:** required working allowance = retained completed objects + in-flight encoder/decoder buffers + index/manifest work + pending publication objects + explicit reserve. This is an accounting definition, not a universal fixed multiplier. Use the maximum simultaneously live set from the actual job plan, rather than adding mutually exclusive phases or forgetting them.

## 8.4 Copy, migration and media turns

Copy means the encoded immutable objects retain their digests. Selecting a subset creates physical-copy coverage with the relevant dependencies. Repack means new objects and a new manifest with source lineage and new verification; compression change is never “the same copy.” Bulk replication freezes each source selection and each target intent, reports per-target state and retains successful targets when another is missing. Resume identifies the original batch and existing verified objects; it does not duplicate logical work.

Support a single tape drive explicitly: inspect/select source tape → read selected complete groups into reviewed disk spool → verify retained groups → request destination tape → recheck current medium identity → write/verify → request original or next source when necessary. A waiting swap is a durable job state; do not call it a failure. The capacity plan must show which already verified groups stay available and whether the chosen spool can support the workflow. No simultaneous two-tape assumption. Do not format or overwrite a cartridge as a hidden prerequisite; device preparation remains a separate explicit operation, outside default archival behavior.

## 8.5 Unified restore

Use one restore session for one file, a directory, selected packs or a complete archive across several media. Resolve logical selected entries and required directory/native metadata closure. Find verified available copies and present exact needed offline media. Select a new output and explicit scratch, then preflight target names, capacity and metadata policy. The same session can gather contributions across media and survive restarts. Record verified partial coverage without declaring the requested selection finished.

Verify the actual restored bytes before publishing a new final directory without replacement. Do not merge into an existing tree by default. If an optional merge/overwrite mode is ever proposed, give it a separate contract and evidence; it should not slip in as a convenience during the overhaul. Source archive and original sources remain unchanged. The report identifies retained partials and the next safe recovery step.

Metadata restoration must distinguish capture evidence, desired target policy, operations attempted and actual restored outcome. On incompatible hosts, allow an explicitly chosen portable sidecar/mapping profile where the format supports it, or refuse strict restoration. Loss acceptance is specific and visible. A green “restore completed” cannot imply native fidelity for discarded ACLs, forks, streams or original ownership.

# 9. CLI, operation details and machine contract

## 9.1 Proposed command language

Annexes 02–05 map every current action/parser path and option. The proposed user vocabulary groups related actions and leaves implementation-only review mechanics behind the shared contract:

| Family | Tasks | Human benefit |
|---|---|---|
| `project` | init, open, export-plan, import-plan | Clearly chosen local control context and host handoff. |
| `source` / `scan` | attach/bind, protect, scan; list, browse, issues, diff; optional owned snapshot | Acquisition separated from packaging and actual snapshots. |
| `plan` | create, show, revise, diff, allocate, estimate | One discoverable planning family. |
| `archive` | build, list, show, import, copy, copies, verify, finalize | One concept for archived data and its copies. |
| `find` / `restore` | offline file search, select and restore | File-oriented recovery without knowing pack IDs first. |
| `media` | list, inspect, attach, detach, profiles, history; explicit tape/transport subfamilies | Physical identity and recording capability are visible. |
| `stage` | configure, list, reconcile, retire | Limited staging is a managed role, not an implied backup. |
| `jobs` | list, show, submit, pause, cancel, resume, history | One execution lifecycle across all clients. |
| `settings` | show, set, reset, resolve | Defaults and effective policy readable and inspectable. |
| `review`, `explain`, `run` | inspect draft, review current conditions, run a frozen intent file | Short command and exact meaning, without giant opaque shell literals. |
| `doctor`, `ui` | runtime checks, redacted report, start/stop UI service | Maintenance and presentation separated from archive actions. |

These are **proposed** commands, not runnable 2.4.2 syntax. Final names are chosen together with the component specification and generated help. The objective is coherent grouping, not minimising keystrokes at the expense of discoverability. Expert users can still use stable IDs and machine JSON. Any convenience aliases should be generated from the same registry and should not carry different semantics.

Example proposed sequence (illustrative IDs, explicit approval handled by each operation):

```text
archivist project init workshop
archivist source scan /mnt/source --label "Source A"
archivist plan create --observation scan-123 --preset general
archivist plan show plan-456
archivist archive build plan-456 --stage /mnt/staging
archivist archive copy archive-789 --to media-a --to media-b
archivist find files "project-notes" --offline
archivist restore --selection selection-321 --to /mnt/recovery/new-folder
```

The exact replay artifact should be a portable UTF-8 intent file with a supported schema and bounded selections. `archivist run --intent reviewed-build.json` is preferable to a huge base64 argument in ordinary workflow. The file contains intended operation and effective values, never a reusable grant. Runtime still checks current scope, source/target identity, capabilities and approval. Relative paths are resolved and frozen with their intended execution host; cross-host transfer maps them explicitly.

## 9.2 Four distinct views

| View | IO and authority | Content |
|---|---|---|
| Explain draft | Pure description using input and cached records; no undeclared source/tool/device access or write. | What it intends to do, values/default origins, conditional steps, caveats. |
| Review current | Declared inspect/probe work with no hidden payload mutation; enumerate any owned write exercise. | Actual attachment/capacity/name limits, source separation, selection closure, plan digest, prerequisites. |
| Approve/execute | Current scoped operation after material checks; approval invalidated by meaningful changes. | Durable job/attempt with observed progress and actual tool starts/outcomes. |
| Inspect result | Read recorded evidence. | Completed, skipped, failed or uncertain steps; changed/missing media, verified bytes/profile, retained partials and next action. |

The existing “GUI runs the CLI underneath” framing is unnecessary. Both should call the same operation services; the GUI can show the equivalent supported CLI invocation. Internally implemented Python steps are not invented OS shell commands. External tools have structured argv templates linked to actual executable/version at execution. The exact tool actually launched and its outcome are recorded separately. Copying any command never begins work, adds `--yes`, elevates privileges or grants storage access.

## 9.3 Output, error and exit policy

Default human output should identify task, phase, target/source label, meaningful counters and next action. Display source paths/long IDs only where needed or in detail. Machine mode uses one stable schema, stdout for structured results/events, stderr for diagnostics, explicit exit code. Do not interleave decorative progress into machine JSON. Support noninteractive execution only with an explicitly selected policy and current scope; never turn missing approval into inferred consent.

Proposed error structure: stable code, short message, affected role/object, evidence context, retryability and next action, primary error and secondary cleanup/observer errors. Keep underlying tool output bounded and available in details. A recoverable media wait can have a distinct nonzero result from a fatal failure; cancellation and incomplete jobs must not report successful completion. Final exit values should be frozen as part of public CLI contract after compatibility review, not copied accidentally from ad hoc exceptions.

# 10. UI/UX and visual design

The [implementation-oriented interface specification](Interface-Design.md), [interactive local concept](Interface-Concept.html) and [original design board](Interface-Workbench.svg) make this direction reviewable. The following is a design drawing using synthetic data, not a production screenshot or evidence of a browser test.

![Proposed Archivist archive workbench](Interface-Workbench.png)

See [Interface-Design.md](Interface-Design.md), [interactive concept](Interface-Concept.html) and the original design board included with this dossier. Synthetic example figures are design content, not benchmark or project data. The prototype demonstrates task organization and local presentation; it performs no disk operation.

## 10.1 Diagnosis of the current experience

The actual 2.4.2 captures show useful table/detail foundations, a consistent dark/light treatment, explicit scope reviews and a real attempt to expose operational evidence. They also show excessive vertical growth: Settings is one long series of advanced fields, job history expands many rows into verbose evidence, and review/plan pages give significant space to reports before the operator's immediate decision. Internal IDs, repeated dual byte units, large command strings and technical states compete with labels and actions.

The earlier user feedback consistently asks for less instruction burden and easier navigation. More warnings and more documentation cannot substitute for a clear next step. Keep evidence discoverable, but make the main decision the most readable part of the screen. Remove repetitive generic safety paragraphs after the current task's exact risks and target are stated. Keep critical instructions specific to the actual state, not a permanent warning wallpaper.

## 10.2 Research lessons, applied to an original interface

| Reference | Observed/documented workflow lesson | Adopt for Archivist | Avoid importing without need |
|---|---|---|---|
| Apple Time Machine [R13a] | Select location/item and browse backed-up versions, then restore. | Start recovery with the thing the person wants; display versions and a clear target. | Its assumptions of one native platform/original-location restore are unsuitable as defaults for this heterogeneous archival tool. |
| Kopia [R14] | Snapshot browsing offers mount, full restore or individual download. | Make file-level retrieval obvious and distinct from full recovery; similar CLI/GUI concepts. | Do not assume one continuously online deduplicated repository or adopt another product's layout verbatim. |
| Proxmox Backup Server [R13] | Separate datastore content, verification, jobs and tape inventory/drive/media management; compact administrative tables. | A selected object has relevant tabs/actions; background task detail stays inspectable. | Server administration, accounts and telemetry charts do not belong on a solo user's archive starting screen. |
| FreeFileSync [R15] | Compare before synchronisation, show selected directions and preview. | Review source → staging/copy target and exact planned effect, especially selected packages. | Bidirectional destructive synchronization is not Archivist's default workflow. |
| Archiware P5 [R16] | Search/browse catalogue, select data and restoration destination. | Restore catalogue is a primary surface, with required offline media and selected scope. | Enterprise navigation density and multiple parallel product categories need not be inherited. |
| YoYotta [R17] | Project/source browser, verification state and media-aware operations. | Label real media, report per-file verification scope and make re-verification meaningful. | Do not copy visual styling, colour-only result signaling or assume media-driver setup is solved by GUI. |

These sources inform interaction principles. They do not establish a universal ranking of “best” software. The proposed Archivist visual treatment is original and tailored to the journeys in section 2; no visually indistinguishable copy is proposed.

## 10.3 Recommended information architecture

Use a persistent project selector with **Archives**, **Find & restore**, **Media** and **Jobs** as the main work areas, **Sources** as supporting access to reusable observations, and **Settings** below the main tasks. The archive workflow includes source selection and planning in context; the Sources destination is an optional shortcut for managing observations, not an additional mandatory wizard stage. A first-run start panel offers Create archive, Open archive, Restore files and Resume work. Existing projects land on the most relevant current task, not an empty statistics dashboard.

The desktop workbench has a narrow contextual collection/source list, one main table/tree and a selected-item inspector. A compact task header carries the primary action, selection count and constraints. The job strip shows current work without duplicating all its evidence. On smaller screens, columns become sequential regions with persistent context; inspector becomes a clear detail view with Back. Do not hide core actions behind hover or make essential labels truncate irretrievably.

Main screens:

- **Archive:** choose sources/observations; visible inclusion and error summary; package/entry table; selected-pack policy and grouping reasons; storage role/capacity strip; one Review build or Review copy action. Keep compression prediction in its detail panel unless it blocks capacity.
- **Find & restore:** search/filter across offline catalogues; file/version table showing origin, archive, size and media availability; selection summary shows data to write, required reads and media; restore policy and new target reviewed together.
- **Media:** labelled device/volume/attachment, roles, observed free capacity/max file, last seen and last verified context; related copies and next required media action. Distinguish logical marker, physical serial observation and independent failure-domain evidence.
- **Jobs:** compact rows with status/phase, current item, progress, fresh/idle/worker status and next action; details only for selected job. Active and waiting work remain independent of history pagination; pause requested and paused different.
- **Settings:** searchable categories with concise labels, units, current source/default and per-task override guidance; Advanced fields collapsed; reset one/all and clear Save/Cancel. Optional integrations show missing/available/disabled distinctly.

## 10.4 Visual rules and accessibility

Prefer restrained neutral surfaces, strong text hierarchy, modest 4/8 spacing system, ordinary bordered inputs and tables, and a single accent for actionable selection. Use semantic success/waiting/failure colour only with text/icon. Avoid giant cards, gratuitous gradients, excessive pill badges, decoration, or dashboard graphs that compete with the actual archival task. Offer comfortable and compact table density without shrinking text below useful legibility; exact IDs/paths use monospace only in details. Show a chosen unit convention consistently; make exact bytes available rather than repeating decimal and binary values on every cell.

Use standard semantic HTML controls with visible labels, real focus, keyboard activation and escape behavior. Keep focus and selected row stable across progress refresh. Dialogs have a clear title, bounded reading flow, a safely named primary action and predictable cancellation; close never accidentally approves. Announce changed phase/errors at useful cadence, not every byte counter. Reduced motion follows user settings. Errors attach to fields and summarized next steps. Colour alone never conveys file verification or medium availability.

The target is a WCAG 2.2 AA-oriented test plan, including reflow, visible/unobscured focus, keyboard operation and minimum target sizing [R19]. A claim of conformance requires actual audit of the implementation; this design proposal is not such a certification. Test at 320 CSS px and desktop/narrow/zoom modes, screen readers on named hosts, high contrast and long filenames/errors. Data tables may need local scrolling, but selected data/actions must remain usable without page-wide clipping.

## 10.5 Design acceptance tasks

A new operator should complete the first synthetic archive, identify a wrong target, find an offline file, satisfy a media request, pause/resume and recover a selected directory without a tutorial. Measure errors and points of hesitation before setting hard time thresholds. Use the same script for an expert path and a keyboard-only path. Record issues and design revisions. Documentation becomes a helpful reference, not compensation for an unclear workflow.

The original concept is a design decision aid, not a production UI commitment. The accepted design is the version tested against these tasks and backend states; one cannot validate a workflow solely from a pretty screenshot.

# 11. Platform, preservation and media support

## 11.1 A support claim is a tuple

Publish support as **app version + host OS/architecture + runtime + driver/tool + filesystem/media + operation role + preservation profile + evidence level**. “Supports APFS” without role/driver/preservation is insufficient. A mounted source readable on Linux might be appropriate for logical acquisition but not writable destination/metadata restoration. Generic path access is useful without claiming native semantic fidelity.

| Group | Baseline target / decision | Evidence required |
|---|---|---|
| Linux workshop | Modern maintained distribution, filesystem traversal, local staging/copies/recovery, optional qualified tools and tape. | Actual named distributions/versions and permissions; owned image fixtures plus separately named hardware. Debian primary workflow; qualify additional distributions by installation/tool and driver capability. |
| Windows client | Windows 10/11 client where chosen maintained runtime works; ordinary-user GUI/CLI planning, disk IO, cross-host handoff and recovery. | Actual named client OS/filesystem/shell/browser; Server CI alone insufficient. OS vendor maintenance status separate from app compatibility. |
| macOS | Intel and Apple Silicon where qualified; native APFS/HFS+ logical and selected metadata. | Actual architectures and filesystems, cross-host corpus and names. No universal old macOS guarantee from Python syntax. |
| Legacy source formats | HFS/HFS+/APFS, FAT/exFAT/NTFS, ext/XFS/Btrfs and other requested IBM/Sun/BSD formats accessible through qualified external host/driver or image mount. | Explicit source/read-only scope first; no writable behavior inferred. Specialist driver/host uncertainty retained. |
| Control and scratch | Local locking-capable filesystem; deliberate small writable role outside protected originals. | Locking, SQLite mode, durability, source separation and supported name semantics; no active DB on LTFS/network filesystem by assumption. |
| Network mounts | Potential source or copy path only when role-specific behavior qualified. | Disconnect, rename/no-replace, locks, permissions, sparse/metadata and readback. Same path may be a different endpoint after reconnect. |
| Tape/LTFS | Named recording format, cartridge, drive, HBA and driver; sequential behavior with local spool/control. | File backend is software evidence; physical write/finalize/reload/readback must be recorded separately. |
| Robotics/raw capture | Optional separate adapter scope. | Explicit device/motion authority, custody, EOM and interrupted-position contracts; named hardware gate. |

A longer filesystem-name list is not itself more support. When an OS cannot safely mount a format, explain the supported route: use a different host/driver, read-only image tooling or a separately documented export. Never guess that all Apple/Microsoft/IBM/Sun metadata can be faithfully restored onto any target filesystem.

## 11.2 Preservation tiers to decide before freeze

| Tier | Contents | Default recommendation |
|---|---|---|
| Portable logical | Regular file bytes, relative hierarchy, empty directories, supported times/modes and explicit original-name mapping. | Required and independently recoverable. |
| Extended metadata | Bounded named user attributes, Apple forks/FinderInfo, Windows ADS and portable sidecars. | Existing useful capability retained with explicit profile and tests; no silent loss. |
| Native system metadata | ACLs/ownership, extended security descriptors, flags, hard links, sparse extents, compression/encryption status, application-specific attributes. | Prioritize actual user need; field-by-field capture/restore evidence, privileges and cross-host losses; no blanket checkbox. |
| Frozen source | Qualified owned filesystem snapshot, with crash/application consistency explicitly distinguished. | Retain Btrfs; add adapters by separate evidence gate. |
| Image/forensic | Sector image, boot/partition/FS structures, slack and deleted content etc. | Separate product profile/integration if requested; logical archive is not a substitute. No implied 3.0 core promise. |

Hard links and symlinks need explicit policy: preserve relationship/link text where safe and supported; materialize/flatten only under selected policy with consequences visible; never follow arbitrary links while recovering or scan outside configured sources. Sparse restoration should preserve logical bytes regardless of actual allocated representation and report any physical space cost. Permissions/ownership changes should not prevent verification access before final publication. EFS or encrypted source data requires an explicit authorized key/export story; cannot be “supported” solely by storing a flag.

# 12. Assurance, performance, documentation and release

## 12.1 Evidence hierarchy and test strategy

Reuse all still-relevant positive and negative behavioral tests, but map each to the new contract. Tests whose sole purpose is a retired legacy reader can move to a separate historical suite; archive their fixtures even if no longer in default CI. Do not retain a misleading test only to keep a count high. A single independent recovered-byte mismatch matters more than thousands of duplicated successful configurations.

| Level | Purpose | Examples / acceptance |
|---|---|---|
| Pure contract | Prove deterministic policy, typed fields and state invariants. | Membership exact once, capacity units, enum/required-feature validation, canonical intent, state transition, privacy redaction. |
| Service integration | Same behavior across operation adapters and durable worker. | CLI/UI/HTTP input parity; authority checks and stale review; controlled output/cleanup; transactional events. |
| Archive oracle | Producer does not validate only its own interpretation. | Independent TAR/codec tools, golden pack from outside producer, clean recovery capsule, byte and metadata comparison. |
| Controlled resilience | Intentional faults at known persistence/IO boundaries on owned fixtures. | Full disk, interrupted process, removed/replaced attachment, partial publication, cancellation, read errors, DB contention. Every fixture has a valid positive control. |
| Native OS/FS | Check actual path/driver/name/permission behavior. | Cross-host metadata corpus, native image filesystems, shell argument roundtrip, installed launcher/packaging. |
| Browser/operator | Verify meaningful workflow and accessible interaction. | Real renderer, stable focus/selection, stale async response, narrow layout, key tasks, screen reader. |
| Physical media | Check properties software models cannot demonstrate. | Named drive/HBA/media, finalization/reload/readback, manual swap, physical throughput and supported interruption context. |

Negative tests must assert the intended observable behavior (e.g. refused before output, originals unchanged, correct failure class, no false verified state), not just “something failed.” Infrastructure/setup failures and unrelated assertions are inconclusive; neither success nor evidence of intended detection. Seed/corpus hashes and resource limits are retained for reproducibility. The old harness issue gets a precise regression in 2.4.3 and stays a 3.0 evidence-admission rule. No fixtures operate on arbitrary user disks or real media without independently chosen test scope.

Hardening covers parsing boundaries, permissions, unexpected source change, path identity, malformed/truncated data, required features, size/count budgets, job state race conditions, remote/UI trust boundaries, and optional tool results. Local browser service remains loopback/session-bound; documentation and HTML generated from archived names are escaped; support report has bounded redaction; no automatic archive-embedded code execution. Keep tests defensive and scoped to the product's stated invariants.

## 12.2 Proposed measurement programme

Run actual source workloads: many tiny files, wide/shallow and deep directories, a large file, mostly compressed media, mixed native metadata, duplicate content, offline sources, sources changing during read, large catalogue and long job history. Synthetic metadata ingestion isolates catalogue/planner performance and remains a separate measurement from file IO. Record host/runtime, filesystem/driver, memory/disk, cold/warm condition, run count, median/range and tail measurements where sample size supports them.

Suggested **initial experiment targets**, not promised performance or observed results:

| Metric | Proposed target to validate | Boundary |
|---|---|---|
| Local UI action acknowledgement | Typical cached interaction under 100 ms; asynchronous task acceptance visibly acknowledged within 500 ms on reference hardware. | Backend operation time separate; test actual tail behavior, no false acceptance. |
| Progress freshness | Active IO counters or meaningful phase heartbeat typically visible within 1 second. | No invented percent/throughput if total unknown; frozen UI vs no progress vs idle worker distinct. |
| Cancel/pause control acceptance | Durable request within 1 second where local control system available. | Completion can wait for kernel/driver boundary; explain pending rather than promise instantaneous stop. |
| Bounded list/search | Page-sized output, cursor and lazy details; total scan avoided on each refresh. | Search latency calibrated against actual catalogue size and indexes. |
| Memory | Demonstrate bounded traversal, encoding, verification and event-cache growth with workload-independent buffers. | Metadata index disk grows with entry count; no invented one global MiB ceiling. |
| Recovery latency | Report first requested file latency, bytes read per restored byte and required media turns for representative placements. | Large compressed packs and tape seeking inherently affect latency; choose defaults from evidence. |
| Tape/spool pipeline | Sustained throughput, pauses and spool occupancy measured per actual hardware/driver/media. | File-backed model cannot establish hardware streaming/shoe-shining behavior. |
| Resource concurrency | Useful improvement on truly independent devices without capacity/identity/cancel regression. | Unknown shared backing stays serialized; CPU and temp limits explicit. |

The table is an experimental starting point. Commit measured baselines and adjust targets with explicit reasons before using them as release blockers. Do not cut safety readback to make a benchmark appear better. Profile SQL/indexing, metadata work, serialization, IO and codec separately before selecting caching, parallelism, alternate formats or language changes.

## 12.3 Documentation and repository structure

The README must stay a landing page: short explanation, main tasks, first archive/restore example, download/run and links to current guides. It should not be a current-release announcement or sprawling implementation specification. Keep detailed release notes in CHANGELOG and qualification receipts under versioned validation.

| Document | Single responsibility / rule |
|---|---|
| README.md | Evergreen introduction and quick first-use path, succinct bullets and stable links. |
| TODO.md | Canonical active requirement IDs, state and acceptance; no unverified completion. |
| ROADMAP.md | Sequence, scope and dependencies; final 2.4.3, optional 2.5, breaking 3.0. |
| CHANGELOG.md | Delivered changes only; proposed plans in an explicitly Unreleased planning entry if recorded. |
| AGENTS.md / CONTRIBUTING.md | Implementation boundaries and validation; branch-aware V2/V3 compatibility policy; concise source naming and frequent cohesive commits. |
| docs/README.md | Task navigation, current normative contracts, plans and historical evidence. |
| docs/specs/ | Normative current implemented contracts. Design candidates remain in plan documents until frozen/implemented; explicit version navigation. |
| docs/guides/ | First archive, recovery, portable handoff, multi-disk/tape, data fidelity, jobs/control, troubleshooting, support matrix. |
| docs/plans/3.0/ | This complete proposal, decisions, original designs, acceptance backlog and inventories. |
| docs/validation/ | Immutable exact-source results, failures/skips, hardware/workload and artifacts; current claim index. |
| SECURITY.md / THIRD-PARTY.md / LICENSE | Real boundary/reporting path, dependency/license/source provenance, no inferred audits/signature. |
| Root manifests/launchers | One version source, correct included docs/assets, isolated install and portable entrypoints; no stale packaging allowlists. |

Generate machine references (CLI flags, operation effects, config keys, JSON schema and field dictionary) from authoritative code when implemented. Explanatory guides still need a human task narrative. Link-check every changed document and script-execute safe examples against disposable fixtures. Historical duplicate BACKLOG/ROADMAP pages should remain short redirects/history links; do not create new active planning sources.

Commit format specs and architecture decisions before corresponding implementation. Every coherent change has rationale, behavior, test evidence and accepted limitations. Avoid mixing format changes, broad renames, state migrations and UI redesign into one review. Preserve a small running end-to-end feature while changing each domain; one final removal commit eliminates superseded active paths once their necessary behavior is replaced.

## 12.4 Release assurance

Select supported Python/OS/browser/tool combinations explicitly and repeat qualification on the exact source and artifacts. Keep digest-pinned dependencies/actions/tools, meaningful licence inventory/SBOM, deterministic same-input builds, isolated portable/wheel/sdist tests, independent reader and offline recovery. Decide artifact signing/attestation and key custody before claiming publisher authenticity. Unsigned checksums only establish consistency with a supplied reference; they are not authentication.

A release receipt must identify source tree, commit, build inputs, distribution digests, tests/workloads/environments, skips/failures, qualification category, known limits and reader/profile versions. Published tags and assets remain immutable. Final release is not allowed merely because the release workflow exists or an earlier candidate passed. Physical and specialist-host gates block the associated support claim; if user-required first stable workflows depend on them, they also block that workflow's readiness.

# 13. Implementation sequence and release boundaries

The full [Release-Plans.md](Release-Plans.md) and [69-work-package backlog](annexes/15-release-backlog.csv) are actionable descriptions with priorities, dependencies and acceptance. All new rows are **OPEN/planned** in this dossier. A plan commit does not mark software complete.

## 13.1 Final 2.4.3

Close the current contract through reproducible defect correction and operator polish: harness outcome quality; confirmed documentation contradictions; readable forms/settings/job history; exact command/intent parity; interruption/resume and copy/restore regressions; real-scan/UI performance baseline; packages/tutorial/root consistency; complete required same-source qualification. The actual Windows client and physical-media conditions remain explicitly claim-gated if unavailable. Consolidate unfinished 2.4.4/2.4.5 ideas into either this bounded maintenance scope or named 3.0 tasks.

No new archive format, major namespace restructuring, broad runtime-floor removal or speculative extension belongs in the final patch. “Perfect and polish” is translated into a finite acceptance contract: no known unresolved release-blocking bug in supported workflows, all selected tasks exercised, all residual risks and unqualified cells explicit. Zero possible future defects cannot be promised.

## 13.2 Transition — default inside 3.0 alpha

Use transition work package IDs 250-01…250-12 for traceability, without requiring a public 2.5 tag. Record compatibility reset and module/field ownership, prove typed operations and current authority, create fresh schema, compare candidate formats and independent readers, execute the first full new workflow, validate UI prototype, choose runtime/packaging, remove old active paths. Only release 2.5 separately if it delivers lasting value without committing another disposable storage format.

## 13.3 3.0 phases

1. **Requirements and contracts:** accept workflows, explicit non-goals, support levels, format experiment protocol, names/metadata and object identities. Reconcile every old ID and new request.
2. **Reader and one vertical slice:** new fresh project, scan, grouping/plan, build, copy, verification and selected restore; independent bytes/profile proof. Establish public input/result and source-target authority model.
3. **Workflow migration:** reattach, durable multi-media restore, offline catalogue, multiple staging pools, per-target copies, cross-host pre-build handoff, optional existing preservation/parity/snapshot support, LTFS software lifecycle.
4. **Interface implementation:** task workbench, command grouping, exact intent/review/result, settings and all non-happy-path states; operator/keyboard/zoom testing. Build frontend to backend contract, not a separate prototype implementation.
5. **Efficiency and resource scheduling:** measured defaults, pack granularity, bounded ingestion/readback/search, resource claims and eligible concurrency; controlled history retention. Do not parallelize uncertain storage ownership.
6. **Qualification and freeze:** native/cross-host/independent recovery, command and accessibility task evidence, installation/artifacts, privacy/format compatibility declaration, physical-media claims only with evidence, all residual work recorded. Remove every superseded active path then rerun relevant final gates.

```mermaid
flowchart TD
  A[Final V2 maintenance] --> B[2.4.3 release]
  C[Requirements and experiments] --> D[Reader and vertical slice]
  B --> D
  D --> E[Workflow migration]
  D --> F[Original UI implementation]
  E --> G[Performance and qualification]
  F --> G
  G --> H[Format and release freeze]
  H --> I[3.0 stable]
```

Optional advanced adapters (robotics, extra snapshot APIs, encryption implementation, intra-file spanning or automated lifecycle) have separate entry gates. The first 3.0 stable scope must state whether each is implemented, experimental, deferred or unsupported. “Major overhaul” cannot turn absent hardware or an unfinished format extension into a support claim. If spanning/encryption is required for the user's first real archive, implement and qualify it before the stable format claim; otherwise ensure the format's required-feature negotiation permits a later independent profile.

## 13.4 Replace in place, retire once

Work on a development branch with traceable commits. When building a new subsystem alongside old code temporarily, label it experimental/internal and do not let it produce a stable on-media artifact. Maintain one clear entrypoint for each test stage. Once the new subsystem passes equivalent useful behavior and deliberate changed-contract tests, switch its consumers and remove the superseded path. Do not carry permanent old/new write modes just to avoid deciding.

Keep rollback as source/history and independent old reader availability; do not design automatic downgrading of new archives into old databases. The owner has no data requiring active in-place conversion, so fresh project initialization is the simpler legitimate path. Still inspect and refuse a nonempty/unrecognized target rather than erase it.

# 14. Decisions and boundaries requiring evidence

## 14.1 Adopt now from the owner's direction

- 2.4.3 is the final planned Archivist 2 release; 2.4.4/2.4.5 planning ideas do not require those releases.
- 3.0 may break CLI, API, workspace/data formats, internal modules, filenames and implementation conventions.
- Existing retained user archives/workspaces are not a migration obligation, based on the owner's statement.
- AP20 support is optional and must not obstruct the better design; old published release/history remains intact.
- Reuse reliable code where useful; full product redesign is permitted without a mandatory clean-room rewrite.
- Human clarity, accessibility, practical workflow, stability, testing and trustworthy recovery are primary goals.
- Plans and root documentation are committed, not left as an isolated chat summary.

## 14.2 Recommended technical decisions, pending concrete validation

| Decision | Recommendation | What resolves it |
|---|---|---|
| Public 2.5 | Skip; transition engineering inside 3.0 prereleases. | Only a distinct useful transitional product could justify separate release. |
| Payload | Keep standard PAX TAR family as main candidate. | Restore-latency/media-streaming/metadata benchmarks against alternatives. |
| Envelope | Prototype a conformant BagIt delivery envelope around immutable packs; choose a thin explicit delivery manifest if its measured interoperability/complexity tradeoff is better. | Independent validator and exact required data/metadata/coverage demonstration. |
| Global dedup | Not default for independent packs. | Quantified duplication and acceptable dependency/recovery model. |
| Pack size | Workload-informed presets, include recovery amplification. | Real files/codec/FS and tape measurements, not old 100 GB default by inertia. |
| Runtime | Maintained modern Python, proposed 3.12+, current browsers; recovery separately specified. | Actual Windows/Linux/macOS packaging/support needs and upstream lifecycle. |
| Frontend | Small modular typed UI with offline compiled assets; no server/cloud dependency. | Representative task/table/focus prototype implementation and complexity comparison. |
| New working schema | Fresh typed normalized project DB; no active old migrations. | One end-to-end workflow and external catalogue/handoff proof. |
| Legacy reader | Old release first; isolated optional read-only importer if demanded. | Concrete maintenance/dependency inventory; no implicit zero-cost assumption. |
| Parallelism | One coordinator plus explicit bounded resource scheduler. | Distinct-backings proof, capacity/cancel/restart correctness and useful benchmark. |
| First release extras | Keep useful qualified existing profiles; gate new encryption/spanning/snapshots/robots separately. | Owner's first real workload and independently verifiable implementation/equipment. |

These decisions need experiments and operator feedback, not another broad speculative architecture discussion. The backlog identifies the work that makes them concrete; none requires stopping the planning delivery now.

## 14.3 Limits of this audit

This is a broad source/document/contract/visual audit with reproducible static inventories. It does not prove every execution path correct or review every individual line with equal depth. Earlier conversation excerpts and reachable saved/repository plans may omit some past statements; the trace records exactly what was available. Historical defect reports are not automatically current open runtime bugs. Actual source and follow-up evidence determine current status.

No runtime software change or new release is claimed by this planning commit. No physical source media, tape/HBA, Windows client or new native browser qualification was executed as part of the report. Screenshots from v2.4.2 are historical actual captures; proposed interface visuals are original concepts with synthetic data. Any rendering/testing limit for the concept is documented with the design artifact. Performance targets are proposed experiments, not observed improvements. The owner-supplied no-users/no-data premise guides compatibility cost; it does not eliminate duties to preserve originals during future operations.

# 15. References and annexes

## 15.1 Repository evidence

All baseline repository links resolve under [ca57919](https://github.com/Julesc013/archivist/tree/ca57919a299b042419be5eff05f89d0bdeffba37). Main/dev and source tree were checked on 6 Dec 2026. Current source invariants and accepted older goals are in:

- [Object model](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/01-object-model.md), [format](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/03-bundle-format.md), [workspace](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/13-workspace-evolution.md), [durable jobs](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/14-durable-jobs.md), [write authority](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/22-write-authority.md), [operation explanation](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/23-operation-explanations.md).
- [2.3 plan](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.3/archivist-2.3-development-plan.md), [2.4 plan](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.4/archivist-2.4-review-and-plan.md), [2.4.2 plan](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.4/operation-transparency-2.4.2.md), [TODO](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/TODO.md).
- [Published qualification](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/validation/v2.4.2.md), [actual source](https://github.com/Julesc013/archivist/tree/ca57919a299b042419be5eff05f89d0bdeffba37/source), [test source](https://github.com/Julesc013/archivist/tree/ca57919a299b042419be5eff05f89d0bdeffba37/tests), [release assets and screenshot tutorial](https://github.com/Julesc013/archivist/releases/tag/v2.4.2).

## 15.2 Primary external references

Checked for this design review on 6 Dec 2026, except where an individual annex clearly states otherwise. References describe standards/products; the choice of applying them here is a design recommendation.

- **R1:** [RFC 8493 — BagIt 1.0](https://www.rfc-editor.org/rfc/rfc8493.html).
- **R2:** [GNU TAR: extended attributes and POSIX archive handling](https://www.gnu.org/software/tar/manual/tar.html).
- **R3:** [Oxford Common File Layout 1.1](https://ocfl.io/1.1.0/spec/).
- **R4:** [SNIA LTFS Format Specification 2.5](https://www.snia.org/sites/default/files/2025-03/SNIA-LTFS-Format-v2.5-Technical-Position.pdf).
- **R5:** [PKWARE ZIP Application Note](https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT).
- **R6:** [RFC 8878 — Zstandard format](https://www.rfc-editor.org/rfc/rfc8878.html).
- **R7:** [SQLite WAL](https://sqlite.org/wal.html), [file format](https://www.sqlite.org/fileformat2.html), [online backup API](https://www.sqlite.org/backup.html).
- **R8:** [RFC 8785 — JSON Canonicalization Scheme](https://www.rfc-editor.org/rfc/rfc8785.html).
- **R9:** [age format specification](https://c2sp.org/age@v1.1.0).
- **R10:** [PAR2 specification](https://parchive.sourceforge.net/docs/specifications/parity-volume-spec/article-spec.html).
- **R11:** [Restic design documentation](https://restic.readthedocs.io/en/stable/100_references.html).
- **R12:** [Borg internals](https://borgbackup.readthedocs.io/en/stable/internals/data-structures.html).
- **R13:** [Proxmox Backup Server GUI documentation](https://pbs.proxmox.com/docs/gui.html), [current manual](https://pbs.proxmox.com/docs/proxmox-backup.pdf).
- **R13a:** [Apple Time Machine item restoration](https://support.apple.com/en-au/guide/mac-help/mh11422/mac).
- **R14:** [Kopia getting started and restoration](https://kopia.io/docs/getting-started/), [features](https://kopia.io/docs/features/).
- **R15:** [FreeFileSync quick start](https://freefilesync.org/manual.php?topic=freefilesync).
- **R16:** [Archiware P5 Desktop LTO quickstart](https://www.archiware.com/sites/default/files/2023-02/P5_Desktop_LTO_Edition_Quickstart_Guide_2023.pdf).
- **R17:** [YoYotta verification workflow](https://yoyotta.com/help/verifyLTFS.html), [project browser](https://yoyotta.com/help/projectBrowser.html).
- **R18:** [Semantic Versioning 2.0.0](https://semver.org/).
- **R19:** [W3C WCAG 2.2](https://www.w3.org/TR/WCAG22/).
- **R20:** [WAI ARIA Authoring Practices](https://www.w3.org/WAI/ARIA/apg/).
- **R21:** [Python version lifecycle](https://devguide.python.org/versions/).

## 15.3 How to use the annexes

1. Start with the report and original UI/format documents; assess the recommended product and constraints.
2. Use the release plans/backlog to select a work package and objective acceptance. Every row is currently planned, not complete.
3. Open the corresponding module/operation/CLI/schema/format inventory; it contains actual baseline source names, locations and proposed disposition.
4. Check old requirement trace before retiring a behavior. If an old requirement is obsolete, record the reason; do not silently drop it.
5. Implement in cohesive commits with focused outcome evidence and documentation. Update canonical backlog state; rerun required gates on final source.
6. Preserve final receipts, source IDs and deliberate limitations with release artifacts. Do not update historical artifacts to make a new narrative look complete.
