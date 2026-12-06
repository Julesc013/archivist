# Independent challenge review — Archivist 2.4.3 and 3.0

> **Current sequencing superseded, 6 December 2026:** the owner now prioritizes
> compatible Archivist 2 stabilization and useful feature delivery, with breaking
> 3.0 implementation deferred. The [current 2.x plan](../2.4/compatible-2x-delivery-plan.md)
> and [active backlog](../2.4/compatible-2x-backlog.csv) govern work now; the
> [69-parent map](../2.4/compatible-2x-trace.csv) retains this dossier's requirements.
> Final-2.4.3, default-skip-2.5 and zero-retained-artifact assumptions below record
> the earlier design checkpoint, not current release instructions. Reassess future
> retirement against the real archives created during 2.x use. Technical 3.0
> proposals and historical evidence remain available; no runtime change is implied.

**Review date:** 6 December 2026 (AEDT).  
**Examined baseline:** `ca57919a299b042419be5eff05f89d0bdeffba37`; application source tree `e0be123469b594c62b85972858a74c4853cfe6f9`, identical to `v2.4.2`.  
**Scope:** requirements, architectural reasoning, visible interfaces, code and data contracts, retained qualification records, and the initial 3.0 proposal. This is an independent design review, not a claim that the application test matrix was rerun. No production medium, user archive or runtime source was modified.  
**Owner's latest direction:** 2.4.3 is the final Archivist 2 release; 2.5 is optional or omitted; 3.0 may break all earlier public contracts. Existing retained data is reported absent by the owner. Historical release artifacts and evidence remain immutable.

## 1. Review verdict

The contract reset is justified. Archivist can simplify its vocabulary, command surface, data model and storage formats before users depend on them. The strongest opportunity is to make a coherent end-to-end workflow out of the existing reliable primitives. The principal design risk is replacing one collection of mechanisms with a larger collection of new abstractions, optional formats and compatibility profiles before proving the ordinary workshop workflow.

Keep the single operation boundary, explicit storage roles, source-change checks, no-replace publication, immutable observations and plan revisions, independent recovery, actual destination readback, durable jobs and exact-source evidence. Those are proven requirements. Reconsider the specific modules, old schemas, repeated envelope variants, top-level commands, giant UI file and workflow fragmentation. Format changes should solve identified recovery, metadata, portability or media problems; AP20's name alone does not prove that the underlying bytes are proprietary or poor.

The release plan needs two independently assessable completion statements:

1. **2.4.3 maintenance complete:** no open defect within its selected software scope; root/operator documentation agrees with code; usability corrections are observed; exact-source qualification passes; unperformed hardware remains explicit.
2. **3.0 product complete:** the accepted workshop journeys and stable archive contracts pass their own acceptance evidence. Optional robotics, every historical filesystem, every native metadata field and an autonomous scheduler are not implied by the word complete.

“Perfect” should express the quality ambition. Release gates must be finite and testable.

## 2. Highest-priority findings

Severity here is the consequence of ignoring a design issue. **Confirmed** means directly present in examined source/documentation. **Design risk** identifies a proposal that requires a decision or proof. **Coverage gap** means evidence or functionality is absent from the scoped baseline, not that existing code is known to fail.

| ID | Class / severity | Finding | Required placement |
|---|---|---|---|
| CR-01 | Confirmed / P0 qualification | The test campaign's local result can credit an arbitrary unsuccessful behavioral test as a detected mutation; release evidence admission is stricter but still does not prove the intended invariant by the existence of any assertion failure. | 2.4.3: strengthen oracle semantics and negative self-tests. Carry the same rule into 3.0. |
| CR-02 | Confirmed / P1 docs | Compatibility guide says workspace connections require WAL; actual code chooses WAL for known-fixed libraries and DELETE otherwise. | 2.4.3 documentation correction and consistency checks. |
| CR-03 | Confirmed / P1 docs | Architecture page's ending still names workspace schema 3 despite current schema 4 and earlier correct descriptions. | 2.4.3 documentation correction. |
| CR-04 | Confirmed / P0 decision accuracy | Current AP20 packages already carry ordinary PAX TAR, optionally gzip/zstd. A new custom binary container is not required merely to retire AP20 names/envelopes. | 3.0 format decision must start from concrete measured alternatives. |
| CR-05 | Design risk / P0 scope | Earlier draft mandates 2.4.5 → 2.5 → 3.0. Latest owner decision is 2.4.3 final V2 and optional 2.5. | All active plans/backlog/README navigation must adopt latest sequence. |
| CR-06 | Design risk / P0 data contract | Making the working database disposable is sound; accidentally omitting recovery metadata, media locators or loss records from the on-media contract would make it essential again. | 3.0: restore with project/database/source absent is mandatory. |
| CR-07 | Coverage gap / P1 product | Windows planning → Linux execution before archive construction remains cumbersome: current guide requires fresh observations/plans on Linux. | 3.0: explicit reviewed transfer and source rebinding design; do not count post-build adoption as completion. |
| CR-08 | Confirmed / P1 UX | Baseline whole-package restore can extract much more than a file search match; default package target is 100 GB, maximum 200 GB. | 2.4.3 clearly explains selection cost; 3.0 file/folder restoration and retrieval-cost benchmark. |
| CR-09 | Coverage gap / P1 product | Offline catalogue mainly retains package/object records; complete file-level search and media request are not yet the primary recovery experience. | 3.0: rebuildable file index, exact selection closure, missing-medium workflow. |
| CR-10 | Design risk / P0 integrity | Immutable archive identity, copy identity, physical availability, verification scope and current write authority must remain different facts. | New domain and schema review, constraint tests and UI labels. |
| CR-11 | Design risk / P1 implementation | One declarative operation registry could become another giant schema that owns UI layout, algorithms and tool behavior. | 3.0: registry owns contracts; domains own behavior; task UI composes views. |
| CR-12 | Design risk / P1 accessibility | A pleasing screenshot cannot establish a useful interface. Scale, empty/error/wait/stale states and keyboard-only completion matter. | 2.4.3 observed polish; 3.0 novice/operator task acceptance. |

### CR-01 — exact qualification-harness boundary

**Source:** [check_adversarial.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/scripts/check_adversarial.py), especially `_child` around lines 235–251 and `run_campaign` around 445–475; [patch_release_support.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/scripts/patch_release_support.py), `adversarial_evidence` around 518–546; [test_adversarial_qualification.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/tests/test_adversarial_qualification.py).

The campaign checks successful baseline tests, exact selected test counts, no skips, known failure test names and certain import/collection failures. It then marks a mutation detected when the modified test is unsuccessful. The release evidence parser additionally requires at least one assertion failure. That additional requirement matters: an error-only campaign result does not pass release admission. Neither predicate alone establishes that a failure arose from the intended invariant rather than an incidental exception or unrelated assertion.

**Correct finding:** a weakness in the campaign's evidence quality and reporting; not proof that an application storage boundary was bypassed, and not grounds to discard all 2.4.2 qualification.

**Acceptance:** each selected campaign case declares a behavior-level expected observation; positive unmodified controls pass; expected refusal/scope/output/unchanged-fixture assertions are independently recorded; errors and unrelated failures remain inconclusive or failed qualification, not detected; self-tests demonstrate that unrelated errors and unrelated assertion failures are rejected; source identity and owned scratch are retained; summaries report actual intended assertions. Do not use aggregate failure count as a substitute.

### CR-02 / CR-03 — documentation drift is measurable, not hypothetical

- [compatibility.md](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/guides/compatibility.md) lines 19–22 says connections require WAL and FULL synchronization. [compat.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/compat.py) lines 57–73 implements known-fixed-version WAL selection and checked DELETE fallback. [spec 13](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/13-workspace-evolution.md) already describes the actual behavior.
- [architecture/README.md](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/architecture/README.md) lines 134–136 still refers to workspace schema 3; `source/schema.py` has schema version 4.

These are good candidates for 2.4.3 because they affect operator understanding and can be corrected without changing runtime behavior. A link checker alone will not find semantic drift. Add a concise inventory of authoritative constants/contracts and manual doc assertions; generate simple version/schema/help facts where feasible. Do not build an oversized documentation framework to solve two lines.

### CR-04 — challenge “bad custom format” framing

[spec 03](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/03-bundle-format.md) and `source/artifacts.py` identify plain PAX TAR, gzip or zstd payloads. AP20 names primarily describe Archivist catalogues, receipts, manifests, transfer bundles, publication envelopes and ownership markers. The current format has useful properties: clear encoded hashes, per-file manifests, independent decoding, exact feature declarations, explicit partial scope, no workspace dependency and external TAR-oracle evidence.

The redesign should ask which metadata is duplicated, which fields improperly depend on producer plans/paths, which metadata dependencies make selection cumbersome, whether a copy protocol changes logical archive identity, and how big the smallest independently recoverable unit should be. A new name or extension is not the answer to those questions. Retain ordinary PAX payload encoding unless a candidate proves superior against the actual workload and recovery constraints.

## 3. Requirements that need explicit product acceptance

### CR-13 — portable pre-build planning

**Evidence:** [compatibility guide, Windows/Linux handoff](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/guides/compatibility.md#planning-on-windows-and-executing-on-linux), [2.4.2 plan](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.4/operation-transparency-2.4.2.md).

A laptop can review sources and plan while another machine performs archive/tape work. An exported plan must contain logical origin IDs, original relative names and immutable decisions; the Linux host chooses actual source attachments. Imported paths or identity claims do not confer authority. Reconciliation must establish which content was actually observed and which must be rescanned or rehashed before execution. A digest of an imported manifest does not prove the attached disk matches it.

**3.0 acceptance:** create and edit a plan on Windows, import it on Linux with all source and destination grants revoked, bind a corresponding source explicitly, detect changed/missing/conflicting entries, preserve grouping/namespace decisions where supported, obtain current target review and produce the requested archive. A different physical source with identical chosen bytes must have an explicit adoption policy rather than silently replacing provenance. If full pre-build portability is deliberately deferred, state that separately from post-build copy adoption.

### CR-14 — granular recovery and actual retrieval cost

**Evidence:** [preservation spec PRES-05/06](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/02-preservation.md); [planning.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/planning.py) lines 17–26.

Default minimum/target/maximum package sizes are 10/100/200 billion bytes. Those are source policy defaults, not recommendations for the redesigned format. A one-file restore from a large compressed stream can require substantial reading even if only one file is written. Tape adds positioning and loading costs. Directories grouped together may be valuable, yet should not force unreasonable recovery or corruption blast radius.

**2.4.3 acceptance:** search results and restore review identify additional whole-package extraction, required packs, required directory metadata, bytes read/decoded/written where known and missing media. No promise of instant per-file restore.

**3.0 acceptance:** select a file, directory or full archive without restoring unrelated file bytes to output; determine closure and media requirements before writing. Benchmark retrieval from beginning/middle/end of representative plain and compressed packs, include many-small-files and large-file cases, measure seek/read/decode/write/verify separately, memory and scratch, and independently recoverable unit size. Choose profile defaults from those measurements. Seekable compression or smaller independent frames cannot be accepted solely on a codec's marketing capability; standard-tool behavior and partial-damage boundaries must be demonstrated.

### CR-15 — one-drive tape-to-tape migration

**Evidence:** [2.4 plan, LTFS/sequential media](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.4/archivist-2.4-review-and-plan.md#6-ltfs-and-sequential-media).

The user may own one drive and insufficient staging for the whole source medium. “Copy to another tape” is therefore a physical media rotation and spool planning workflow, not merely two paths. Source catalogue inspection, staged verified groups, target writing, reload/readback and resuming the next source section must have clear states. A two-drive direct stream uses a different resource model and test evidence.

**3.0 acceptance:** simulate owned source/target media identities, constrained spool, manual swaps and process restarts; prove no group lost or falsely complete and no source write; show exact media request, partial coverage and required remaining space. Physical claims still need named hardware. If sequential sealed staging cannot be qualified for the stable release, expose it as an explicitly separate experimental capability with bounded scope.

### CR-16 — incomplete or deteriorating sources

The baseline marks acquisition issues and refuses unsafe/inconsistent builds. Retained completed packs already provide useful recovery granularity. A workshop source may include unreadable files or repeatedly changing content, however. “Archive everything” must not silently mean “archive only what happened to be readable.” Conversely, a failure should not erase completed verified work or force reprocessing unrelated sources.

**3.0 decision:** support explicit complete-archive and partial-acquisition outcomes. If the operator chooses an incomplete archive, preserve a complete exclusion/error ledger with exact chosen scope and retry linkage. Do not invent missing bytes, label it complete, or confuse ordinary logical acquisition with forensic imaging or failing-media recovery. A separate image-acquisition integration may be useful but requires its own brief; it is not an automatic consequence of supporting a filesystem name.

**Acceptance:** one unreadable member, one changed source, one offline source and completed unrelated packs yield clear retained state, retry choices and scope. The final manifest makes incompleteness obvious in both GUI and standalone recovery.

### CR-17 — original names, relationships and native metadata

**Evidence:** [preservation spec](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/02-preservation.md), [native stream spec](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/18-native-metadata-streams.md).

The new model must decide field by field: raw name encoding, Unicode display mapping, case comparison, forbidden names, empty directory identity, timestamps/precision, permissions/ownership/ACL mapping, alternate streams/forks, extended attributes, hard-link relationships, sparse extents, symbolic links, reparse points, placeholders and encrypted-source behavior. Current baseline exclusions are deliberate; absence is not necessarily a bug. “Preserve metadata” is not a sufficient contract.

**3.0 acceptance:** each profile enumerates captured, required, optional, excluded and unsupported features; verification proves declared restoration; portable sidecar/name mappings are reversible and collision checked; path comparison uses target-specific observed semantics. Link objects can be stored as logical objects without following them, but restoration requires a distinct policy. Never restore an arbitrary on-media path as a device/absolute path. Required unknown features refuse exact restoration, while a separately selected bytes-only salvage mode clearly reports lost semantics.

### CR-18 — offline search is a recovery tool

**Evidence:** `archive_catalogues.py` stores package and object records; `package_page` around lines 251–260 returns package metadata. The original application database can browse scan entries, but that does not make external file-level archive indexing complete.

**3.0 acceptance:** adopt a sealed external archive with source/project absent, derive a file index from manifests with no invented local source rows, disconnect all media and search by path/name/type/time/known hash/source. Show archive version, logical file identity, location, copy availability, last verification scope/date and exact media required. Renaming a medium label does not rewrite an archive. Search must be bounded, cancellable and able to distinguish absence from unindexed/unavailable content. Media labels/barcodes are operator aids, not security/identity proofs.

### CR-19 — duplication, repacking and retirement are separate jobs

**Evidence:** [archive fleet spec](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/20-archive-fleet.md), [retirement spec](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/17-staging-retirement.md).

Byte-preserving duplicate/migration should reuse immutable encoded objects. Repacking changes data identity and needs logical equivalence and metadata-loss accounting. Deleting the old copy is a separate explicit retention decision. Successful new publication must not silently erase original media or owned staging that still supplies the last required recoverable copy.

**Acceptance:** partial batch success remains useful; retry neither rewrites verified independent copies nor multiplies evidence; transform creates lineage and a new identity; retirement's qualifying-copy policy is visible and actual backing independence is observed or unknown. Automatic retention remains opt-in and separately qualified.

## 4. Challenge the proposed architecture before committing to it

### CR-20 — use fewer concepts in operator vocabulary

The draft introduces project, source, medium, attachment, role, observation, entry, snapshot, pack plan, pack, blob, archive, copy, location, verification, catalogue, selection, review, intent, job, attempt, event, restore session and retention case. These distinctions may be useful internally. They should not all become obligatory user vocabulary or primary navigation.

A practical primary model can be **Sources → Archive plan → Archives/Copies → Find/Restore**, with **Media** and **Jobs** persistently accessible. “Observation” can be displayed as “Scan from 6 Dec”; “attachment” as “Connected at …”; “blob” stays internal; “pack” may be “Archive part” if testing shows that clearer. Keep exact terms in technical details and docs.

**Acceptance:** a novice can explain what will be read, where work is stored and what constitutes a usable verified copy after the review. They should not need to know the schema to complete a task.

### CR-21 — registry consolidation is valuable; auto-generated UX has limits

A single typed operation descriptor should own arguments, defaults/origins, effect policy, progress/result schema and executor association. Code handling archive construction and preservation belongs to the domain, not the descriptor. GUI layout and natural CLI presentation should compose the operation, not mechanically show every registry field.

**Acceptance:** the same normalized material intent through CLI/UI/HTTP/job produces the same behavior; optional false/zero versus omitted values remain distinct; operation explanation is passive; displayed native invocation matches the actual resolved launch; unclassified new operations fail a contract check. Task screens can still use media pickers, role diagrams, grouped forms and a single meaningful primary action.

### CR-22 — avoid a second model hidden in JSON

The existing schema has typed SQL relationships plus JSON-encoded policy, detail and results. The proposed schema risks proliferating entities while retaining arbitrary JSON fields. Domain types, DB rows, transport DTOs and UI shapes can also become four drifting representations.

**Acceptance:** one specified external contract and explicit conversion layer, FK/unique constraints for identity and membership, typed versioned JSON for genuinely flexible evidence, measured indexes for queries. Decimal byte/time values and large integers must be exact at the JSON/JavaScript boundary. Null/unknown/unsupported/error are not interchangeable. Do not require an ORM or generic repository framework merely because subpackages were added.

### CR-23 — package layout and runtime upgrades need a concrete benefit

Moving `source/` to a conventional package layout can improve imports and ownership, but path motion alone does not simplify behavior. The current package already installs under a unique namespace. Likewise, moving Python 3.8 support to a maintained floor reduces test and shim cost but is a new platform policy, not a formatting change.

**Acceptance:** portable ZIP and wheel install use the same source, tests and generated local UI bundle; clean-room import/launch/restore works; resources included exactly once; docs/launchers/build scripts agree. Separate app runtime from recovery-runtime/tool requirements. Access to vintage source filesystems does not necessarily require execution on vintage OSes; do not import platform promises from unrelated user projects.

### CR-24 — preserve strict independent recovery after modularizing

The current 3,860-line `recovery.py` is also the standalone reader. That makes it large, but it carries a crucial independence guarantee. Splitting it into modules must not make recoveries depend on the application database, a package index, cloud service, producer host, or the original UI.

**Acceptance:** one authoritative readable recovery implementation distributed in a reproducible self-contained capsule, plus an independently specified standard-tool basic extraction path. Tests run with source tree, installed app, project and original source absent; verify exact requested bytes and profile-specific metadata. A producer/reader pair sharing the same mistake can pass roundtrip tests, so retain external readers and independent expected-output oracles. Do not ship only a platform-specific opaque executable as the long-term recovery story.

### CR-25 — concurrency should follow resource evidence

Existing single-coordinator execution is a limitation, but also reduces complexity. More workers should not solve UI responsiveness by racing storage writes. A queue/lease timeout does not prove a blocked worker stopped accessing a tape.

**Acceptance:** short DB transactions, status/control responsiveness, explicit device and capacity claims, bounded worker queues, cancellation propagation, fenced ownership and confirmed process/resource state. Begin with safe sequential tasks; add parallel encoding or genuinely separate media only when throughput measurements justify it. Test shared capacity and unknown backing relations. Multi-host scheduling is a separate product requirement.

### CR-26 — compatibility is not free

Zero retained user data allows historic writers, workspace migrations, aliases and helper negotiation to leave the active product. Even a read-only legacy importer has maintenance, input-validation, packaging, documentation and qualification costs.

**Decision rule:** keep a legacy reader only when it remains isolated, uses no new core abstractions, supports a real accepted use case and has a small clearly owned test/distribution surface. Otherwise point to the immutable old release and documented external conversion. Do not preserve a second active writer solely for imagined users. Do not remove old fixtures or commit history that supply evidence.

## 5. Qualification, privacy, release and operations

### CR-27 — scale evidence must match the workload

**Evidence:** [benchmark_v2.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/scripts/benchmark_v2.py), [benchmark_queries.py](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/scripts/benchmark_queries.py), [2.4 performance plan](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/plans/2.4/ux-progress-performance-audit.md).

A million-entry synthetic EFU corpus exercises metadata ingestion/planning, not a million real filesystem operations. Query warm-cache timing is not source hashing speed. File-backed LTFS does not measure physical tape behavior. Peak process RSS needs whole-process and temporary-disk accounting, not merely cache-entry bounds.

**Acceptance:** retain comparable old corpus and add real file-tree scenarios, cold/warm labels, shallow/wide/deep layouts, few huge/many tiny files, mixed compressibility, metadata-rich objects, unavailable media and concurrent UI/status access. Record repetitions, environment, bytes read/written, per-phase time, maximum/median service latency, memory slope and scratch high water. Proposed targets are thresholds for controlled fixtures, not universal hardware guarantees. Investigate regressions against the same fixture rather than cherry-picking one best run.

### CR-28 — test quality and support coverage require traceability

The 19 native suite reports repeat many test cases. Total passing outcomes are useful matrix evidence but not unique test count, branch coverage or exhaustive edge-case coverage. Existing release receipts make this distinction well. Preserve it.

**Acceptance:** a requirement→operation→invariant→fixture→result→source mapping; shared/generated schemas also tested against independent expected behavior; property/state tests exercise useful boundaries with replayable seeds; process-interruption evidence at real commit boundaries; selected external oracles; skipped/unsupported/unavailable/failed remain distinct. No test should pass merely because any exception occurred when a specific outcome is required.

Faster local checks should be separated from full native release qualification. The current workflow runs older interpreters and has long native-host test budgets; once 3.0's new floor is adopted, reduce obsolete configurations intentionally while expanding actual user/client/platform cases. Do not remove an expensive test because it exposed a real hang or timing defect.

### CR-29 — physical support is a gate, not an obstacle to all planning

**Evidence:** [v2.4.2 qualification](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/validation/v2.4.2.md), [LTFS guide](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/guides/ltfs-qualification.md), [filesystem roles](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/guides/filesystem-support.md).

Claims must identify host/OS/build, driver, tool, filesystem, storage role, preservation profile, controller/drive/firmware and media where relevant. Windows Server CI does not establish the actual Windows laptop. Linux mounted reads do not establish AIX/Solaris native fidelity. File-backed models remain worthwhile but cannot close physical reload/readback, physical power-loss or independent-drive recovery.

**Acceptance:** explicit matrix and owned pilot worksheet. 2.4.3 can finish its software scope with conditional hardware boundaries. 3.0 can ship qualified capabilities without pretending universal support. UI should identify why a requested role is unavailable and offer a valid alternate workflow; never silently convert an unsupported write to another medium or disable required protection.

### CR-30 — protect private paths and secrets throughout the new UI

**Evidence:** [SECURITY.md](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/SECURITY.md), `source/web.py`, `source/diagnostics.py`, `source/operation_explanation.py`.

Local-only does not remove privacy considerations. Exact commands and archive manifests may include personal filenames, machine identifiers and directories. Redacted sharing must be distinct from a runnable local command. Future encryption must not expose secret recipients' private keys, passphrases or private paths in ordinary logs, process arguments, browser URL or support export.

**Acceptance:** loopback-only service, current Host/Origin/session/CSP protections retained; bounded inputs/outputs and safe text rendering; explicit export scope, sensitive diagnostic fields excluded by default; exact action output and redacted sharing independently tested. Optional encryption uses an established format and explicit key-custody/restore drills, not new crypto. Confidentiality, consistency, authenticity and future media readability are different claims.

### CR-31 — cleanup and evidence retention must be intentional

A more polished app should not leave confusing private journals, unbounded temp data or redundant copies, yet these files may be the only evidence of partial work. The current retirement/history mechanisms already distinguish reversible quarantine, verified export and irreversible reclaim.

**Acceptance:** Settings/storage view identifies current cache, scratch, partial work, active reservations, retained archive data and history separately. Show actual reclaimable space and why protected data cannot be reclaimed. Quarantine/undo and permanent deletion differ. Stale foreign paths and substituted directories are never treated as owned cleanup. Retain original failures even if cleanup also fails.

### CR-32 — reproducibility, dependency lifecycle and release provenance

**Evidence:** [.github/workflows/test.yml](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/.github/workflows/test.yml), [THIRD-PARTY.md](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/THIRD-PARTY.md), [spec 08](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/08-publication-and-qualification.md).

The baseline already pins workflow actions and optional downloaded tools, builds repeatable portable artifacts, rehearses release assembly using source-bound evidence, and refuses existing release tags. Preserve that work. Modern UI/runtime changes introduce dependencies whose licences, lockfiles, build artifacts and offline distribution must be owned.

**Acceptance:** build manifest, dependency/licence inventory, exact toolchain records, independent repeat build where supported, signed provenance decision made explicitly, checksums and source-bound receipts, generated tutorial from qualified actual UI, no stale docs masquerading as observed behavior. A checksum does not independently authenticate a publisher. Maintenance and 3.0 need their own tested source/asset identities.

### CR-33 — the documentation must be usable as a product

The root README is already an evergreen landing page with succinct capabilities, quickstart, safety and recovery links. Preserve that structure. The overhaul should not replace it with a giant release report. Current guide/spec/history boundaries are useful but duplicate status pages and ambiguous historical requirements can become confusing.

**Acceptance:** one normative 3.0 spec per domain, one active backlog, one sequencing roadmap; historical plans/evidence linked and marked historical; task guides match the actual CLI/UI; package includes all recovery/tool instructions; definitions/terms generated or checked against current contracts; exact examples exercised with disposable data; no root TODO checkmark claims a conditional physical gate passed. Root files, changelog, contributions, security, licence/attribution, launchers, dependency manifests and CI are included in the same commit plan.

## 6. Concrete changes to the plan package

Before treating the full plan as accepted, ensure these are present:

1. **Latest release sequencing:** final 2.4.3, optional 2.5, stable breaking 3.0; no mandatory 2.4.4/2.4.5 train.
2. **A finite 2.4.3 backlog:** confirmed harness/doc issues, actual UI/settings/recovery polish, supported-platform evidence, bounded performance checks and final-source gates; no large replacement architecture hidden in a patch.
3. **A statement of cost:** maintain one active writer/model, no permanent double-stack migration; staged replacement preserves validated primitives and independent fixtures.
4. **A format comparison with a decision experiment:** compare current thinner PAX-based layout and standards-oriented alternatives against restore cost, streaming, metadata, corruption boundaries, tool availability, limits and media placement. Avoid declaring any “perfect” format before evidence.
5. **A machine-readable inventory:** all current runtime files, actions, CLI paths/options, schemas/fields/settings and format identifiers with reasoned dispositions, plus source-bound historical requirement trace. Inventory breadth does not equal finished dynamic API specification.
6. **Real proposed designs:** primary workflow, source/media/role chooser, plan review, one-file recovery/media request, progress/error/paused/uncertain views, settings and exact-operation review; light/dark/narrow/dense/keyboard states.
7. **Explicit priority decisions:** granular offline recovery and handoff before broad robot/scheduler/cloud features; specialist host and encryption profiles separately bounded.
8. **Implementation slices and stop conditions:** simple scan→plan→build→copy→verify→standalone restore first; source absent/cross-host/partial-media proof next; broaden only after the stable contracts pass.
9. **Source-control delivery:** detailed coherent commits to `dev`, no runtime/release version bump merely for plan files, no `[release]` marker, verify branch tree after push. The user asked for committed plans; a chat answer and a local draft alone are incomplete.
10. **Visible uncertainty:** source acquisition and historic chat coverage limits, no claim tests reran or hardware qualified, every undecided format/profile named as a design decision with a concrete gate.

## 7. Recommended release gate order

| Gate | Required result | Release applicability |
|---|---|---|
| R0 — baseline evidence | Pinned source, clean tree, accurate old capability inventory and preserved history. | Both. |
| R1 — maintainable contract | Terms, data fields, scopes, errors, operation effects and standalone format spec agree. | 2.4.3 existing contract; 3.0 new contract. |
| R2 — ordinary workflow | Two independently acquired sources, one retained staging, copied archive, fresh independent restore and equal bytes. | Both; new 3.0 vertical slice mandatory before breadth. |
| R3 — interrupted work | Expected restart/reconciliation across actual durable boundaries, current identities, preserved first error and valid completed work. | Both. |
| R4 — target fidelity | Names/metadata/capacity and explicit loss/refusal on named host/FS/profile combinations. | Both; new profiles independently gated. |
| R5 — usable product | Unassisted task completion, readable status/units, keyboard/focus, empty/error/wait/narrow/zoom/assistive checks. | Both; 3.0 evaluated against original redesigned interface. |
| R6 — scale/resource | Controlled representative workload, bounded RSS/temp/history/polling, recovery cost and throughput observations. | Both; 3.0 format default decisions use measurements. |
| R7 — native/physical | Current exact platform cells and conditional hardware evidence; no substitution. | Claims only where observed. |
| R8 — distribution/docs | Portable/wheel/source bundles, offline app/reader, reproducible build, docs/tutorial/receipt all bound to final source. | Every release. |
| R9 — deletion of old active stack | No accidental old schema/writer/command imports in 3.0; optional legacy unit isolated; user assets never automatically removed. | 3.0 only. |

## 8. Review limits

This review inspected the files and code named above and the initial design inventory. It did not perform a line-by-line correctness proof of all 43,818 application lines, run the 19-platform release matrix, install competitors, test physical devices, or reconstruct every unavailable historical chat message. It supplies a reasoned challenge to the redesign and concrete acceptance work. Parent report may incorporate later evidence and completed corrections; the baseline findings remain tied to the named commit.
