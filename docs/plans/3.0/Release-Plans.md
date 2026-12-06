# Archivist 2.4.3 closure and 3.0 delivery plan

> **Current sequencing superseded, 6 December 2026:** the owner now prioritizes
> compatible Archivist 2 stabilization and useful feature delivery, with breaking
> 3.0 implementation deferred. The [current 2.x plan](../2.4/compatible-2x-delivery-plan.md)
> and [active backlog](../2.4/compatible-2x-backlog.csv) govern work now; the
> [69-parent map](../2.4/compatible-2x-trace.csv) retains this dossier's requirements.
> Final-2.4.3, default-skip-2.5 and zero-retained-artifact assumptions below record
> the earlier design checkpoint, not current release instructions. Reassess future
> retirement against the real archives created during 2.x use. Technical 3.0
> proposals and historical evidence remain available; no runtime change is implied.

**Decision baseline:** 6 December 2026. **Status:** implementation proposal; no new software release is established by this document. The owner's current direction replaces the former separate 2.4.4/2.4.5 ambitions: finish one bounded final planned V2 maintenance release, then make the structural changes in 3.0. The optional 2.5 decision is explicitly retained, with skipping it recommended.

Read the [master report](Archivist-3.0-Master-Report.md), [format contract](Archive-Contract.md), [interface specification](Interface-Design.md), [historical requirements](Prior-Requirements.md), [independent challenge review](Review-Findings.md), and [decision register](Decisions.md). The machine-readable [69-work-package backlog](annexes/15-release-backlog.csv) owns the acceptance statements, priorities, dependencies and scope classifications. No task is closed merely because its plan or prototype exists.

## 1. What each release means

| Release | Purpose | Permitted change | Exit criterion |
|---|---|---|---|
| 2.4.3 | Close V2 with a coherent, usable, honestly qualified product | Focused correctness, qualification, readability, documentation and installation fixes; retain its current archive and runtime contracts | All required software gates on one exact source, final release receipt, truthful conditional-support labels, no unexplained remaining V2 work |
| 2.5, optional | Only an independently useful transition if one emerges | Prefer additive deprecation/export assistance; do not create a disposable public archive format | Written benefit and cost decision; otherwise skip and perform the transition in 3.0 prereleases |
| 3.0 | Replace the contracts and implementation that obstruct the operator's actual work | Fresh workspace schema, new command language, archive profile/envelope, module boundaries, original UI, support floors and evidence model | End-to-end workflows plus independently recoverable artifacts, verified supported combinations, acceptable operator experience and explicit excluded capabilities |

“Final planned V2 release” is a product roadmap decision, not a promise that an urgent correction can never be issued. A discovered serious defect should be addressed on its merits. “Perfect and polished” becomes concrete acceptance requirements; no finite suite proves absence of every possible defect.

### Scope classes

- **Core:** required for the first stable release of the new product's stated core. An unmet item blocks that claim and normally blocks stable release.
- **Core optional profile:** the architecture and implementation support an opt-in profile such as parity, but ordinary archives do not require it. Its advertised profile must pass its own gates.
- **Claim-gated:** an exact hardware or client claim requires actual evidence. Unavailable hardware remains `NOT_PERFORMED`; modeled calls never close that claim.
- **Conditional extension:** design the relevant boundaries now; implement and advertise only when the use case, dependency and qualification costs are accepted.
- **Deferred beyond first stable:** retain the requirement and integration boundary, but do not imply the first stable release implements it.

This division prevents two failures: silently dropping remembered requirements, and blocking the useful core on every conceivable tape library, operating system and filesystem.

## 2.4.3 — final V2 maintenance release

### 2.1 Start from an immutable, known baseline

`243-01` records the published v2.4.2 source, current dev, package identities, relevant instructions and known limitations. Preserve any interrupted work in a named commit or patch before changing it. An old process ID, stale UI page or leftover journal is not proof of resumable work. Inspect its actual process/worktree/job state before deciding how to continue. The audit's initial main/dev baseline is `ca57919a299b042419be5eff05f89d0bdeffba37`, whose application source tree matches v2.4.2.

Correct the confirmed documentation contradictions: SQLite WAL is capability/version gated in current code, rather than universally mandatory; the current workspace schema is 4, rather than the stale schema-3 statement. Record the new release direction in the canonical root documents. Those documentation corrections may land with the plan; they do not close the whole software-maintenance gate.

### 2.2 Repair the meaning of qualification evidence

`243-02` is the first code work. The challenge review identifies a classification gap: an unsuccessful selected test can be counted as detecting a targeted mutation without establishing the intended behavioral cause. This is a qualification-quality finding, not demonstrated unsafe application behavior.

Require a valid positive control, an observable expected invariant, and a classification that distinguishes the expected detection from setup/import/tool failure and an unrelated assertion. Inconclusive results block the affected claim. Release admission must consume the same meaning as the report. Keep the work bounded to owned disposable fixtures and the existing defensive regression programme.

### 2.3 Finish the operator experience within V2's design

`243-05`, `243-07`, `243-09` and `243-10` cover units, selected-row detail, active jobs, progress, errors, launchers, command examples and first-run guidance. Preserve current operations so this maintenance release does not become a half-converted V3.

Review actual screenshots and task runs, not merely DOM existence. Use realistic long paths, unavailable source media, a failed copy, several active/history rows, empty state and narrow window. Preserve keyboard focus during updates. Put current work ahead of repetitive history. Give settings human units with exact stored values available in detail. Explain a refusal with its reason and next available action.

The evergreen README remains a concise introduction, first archive tutorial and navigation page. Release details belong in the changelog and validation receipt. Align root files, guides, help text and generated tutorial with the exact candidate.

### 2.4 Recheck consequential workflows

`243-06` and `243-08` cover scan → plan → build → copy → verify → independent restore, multi-source and multi-staging behavior, changed attachments, foreground exit semantics, cancellation and restart. Preserve original and unselected data. Independently compare restored output and declared metadata. A cancelled copy must not become a verified replica, and an accepted stop request must not be shown as a stopped kernel operation.

Retain primary errors when cleanup also fails. Reconcile ambiguous media state before retrying. Do not claim cross-platform coverage merely because the adapter recognizes a filesystem label.

### 2.5 Run the relevant final gates and publish once

`243-03` and `243-04` separately track actual Windows client and physical media evidence. Run them when the named hardware is available; withhold the associated support claim if not. Mandatory software qualification still covers the declared runtime, native host, browser, filesystem fixture, package and reader matrix. Each result must identify source, artifact, environment, workload, failures and skips.

`243-11` admits release only after the exact-source matrix passes. Use the existing release procedure deliberately, verify downloaded artifacts and checksums, and preserve old tags/assets. `243-12` closes the V2 ledger by moving every unfinished idea to an explicit V3 or deferred task. No 2.4.4/2.4.5 requirement disappears because its former version number is no longer used.

### Proposed coherent commits for 2.4.3

1. Baseline/documentation reconciliation and current acceptance ledger.
2. Qualification result classification with focused behavioral evidence.
3. Any independently reproduced restore/copy/control corrections, one cause per commit.
4. Readability, units, active-work presentation and related interface regressions.
5. CLI/help/tutorial/install consistency.
6. Exact-source qualification record, retained failures/skips and release preparation.
7. Intended release commit only after the gates pass; then publication verification.

Commit bodies explain why, changed behavior, focused evidence and remaining limitations. Do not create an artificial commit for every file or mark a phase complete before its evidence exists.

## 3. Transition — inside 3.0 prereleases by default

### 3.1 Decision: skip a public 2.5 unless it earns its place

The owner reports no retained archives/workspaces or users needing migration. A public transition release therefore lacks the usual migration justification. The default recommendation is `2.4.3 → 3.0.0-alpha → beta → release candidate → 3.0.0`. These are stages, not promises of dates or an arbitrary fixed number of prereleases.

Conventional Semantic Versioning assigns incompatible public changes to a major version. If a proposed 2.5 removes commands or replaces archive/workspace contracts, call it a 3.0 prerelease instead of obscuring the break in a minor release. The owner can choose another version policy, but the policy must be explicit. See [SemVer](https://semver.org/).

Keep `250-12` as an actual stop/go decision. A 2.5 could be justified by a useful long-lived reader/export utility or a polished compatible maintenance capability that should ship independently. “We have already started refactoring” is insufficient. Never publish an interim archive format merely to demonstrate activity.

### 3.2 Transition proof sequence

1. **Accept the reset boundary (`250-01`).** Historic releases and fixtures remain accessible. No old active writer, workspace migration or command alias is mandatory in 3.0. Unknown real data is never automatically erased, even under the no-retained-data premise.
2. **Choose ownership (`250-02`).** Start with a handful of cohesive domains and one import namespace. Map current modules/functions to responsibilities. Use concise names; avoid both catch-all files and dozens of one-function abstractions.
3. **Prove one operation contract (`250-03`).** Normalize one build/verify/restore workflow once, then feed the same intent to the CLI, local HTTP interface and durable worker. Description remains passive; planned steps do not impersonate observed execution.
4. **Prove the fresh model (`250-04`).** Separate logical archives, copies, media, attachments, observations and job attempts. Import an external archive without fabricating a source scan or producer plan.
5. **Preserve authority (`250-05`).** Carry current source exclusion, exact target review, ownership and no-replace invariants into the new IO boundary. Imported plans and receipts confer no write permission.
6. **Qualify format candidates (`250-06`).** Compare the thin standard-PAX profile against a BagIt envelope and selected alternatives using the actual operator workloads. Measure selective restore, metadata fidelity, damaged/missing objects, tape sequencing and bounded spool.
7. **Reader before trusted writer (`250-07`).** Build the independent inspector/verifier/selected reader and frozen conformance corpus. Ensure basic ordinary file extraction works through independent conventional tools where the chosen payload promises that.
8. **Complete the first useful slice (`250-08`).** Fresh project → observation → plan → build → copy → verify → selected restore, with an interruption and recovery path. This is the first point at which architectural simplicity can be judged by working behavior.
9. **Evaluate the original interface (`250-09`).** Use the supplied prototype and design board to test next-action clarity, roles, recovery cost, partial outcomes and keyboard operation. Iterate against observed user confusion.
10. **Choose supported runtimes and packages (`250-10`).** Qualify the actual intended hosts, portable launcher, installed entry point and independent reader. Modern runtime recommendations remain proposals until this gate passes.
11. **Delete replaced active paths (`250-11`).** Remove compatibility branches once their required behaviors have a proven owner. Keep historical evidence; do not leave two competing production writers indefinitely.
12. **Record the release decision (`250-12`).** Skip 2.5 unless a concrete lasting benefit exceeds the second qualification/support burden.

Several proof activities may run in parallel, but do not freeze a format before its reader, name fidelity and important extension boundaries have been exercised. The backlog dependencies express implementation prerequisites; prototype sketches and requirement review can start earlier.

## 4. 3.0 — ordered delivery stages

### Stage A: product and data contract

**Work:** `300-01` through `300-08`, `300-41`, architecture groundwork and the transition slice.

Define the operator's jobs and language, the field dictionary, identity/evidence distinctions, bounded observation, current capabilities, typed operations and durable attempt state. Preserve source bytes and honest incomplete outcomes. Decide what a partial acquisition means before implementing progress labels or the archive seal.

**Exit evidence:** a disposable source is observed with explicit included/excluded/unreadable/changing entries; a fresh plan can be transported without carrying authority; the same intent is understood by CLI/UI/worker; a process exit leaves a reconcilable state. The database has explicit types, units, null meanings, foreign keys and uniqueness rules. The plan is not judged by line count or directory aesthetics.

### Stage B: independently recoverable archive and selected restore

**Work:** `300-09`, `300-10`, `300-12`, `300-13`, `300-14`, `300-19`, `300-41`, `300-43`; format decisions for `300-22` and `300-24` before freeze.

Finish the chosen standard payload/profile, immutable archive manifest, file entry index, pack self-containment, physical-copy coverage and independent recovery kit. Separate immutable preservation data from local history, execution authority and disposable indexes. Demonstrate names that are illegal or collide on a target platform, optional metadata streams, missing packs and unsupported required features.

**Exit evidence:** with the original source and workspace unavailable, search the offline catalogue, identify required media, restore one file and a folder into a new output, and compare final bytes independently. Rebuild the catalogue from archive artifacts. Record bytes read/decompressed for an early and late member of several pack sizes. Reject an index design that offers apparent random access without actually bounding retrieval work.

### Stage C: removable media and constrained workflows

**Work:** `300-06`, `300-10`, `300-11`, `300-16`, `300-17`, `300-20`, `300-23`, `300-26`, `300-42`; optional raw tape `300-18`.

Complete real media identity/reconnection, shared capacity, whole transfer groups, one-drive tape migration and disk-spool limits. A Windows-selected plan must be usable for reviewed Linux execution before building. Preserve logical selections while rebinding host-specific paths/tools and repeating capability and source-change checks. No old token or device path gains authority through transport.

The one-drive workflow is source tape → verified bounded spool → request destination → check current cartridge identity → write → finalize/reload/readback → eligible-for-reclaim decision. Different states and media turns remain resumable. Design the resource scheduler around real shared devices, CPU and spool rather than starting parallel workers indiscriminately.

**Exit evidence:** multi-source/multi-staging and changed attachment fixtures; one-drive source/destination turns; insufficient spool and partial copy handling; no duplicate capacity accounting; no “verified” state before the defined readback. Physical evidence qualifies only the actually tested combination. Retention cannot rely on stale catalogue counts or copies that share an unexamined failure domain.

### Stage D: useful daily interface and complete command language

**Work:** `300-28` through `300-32`, `300-38`, `300-40`, `300-45`.

Implement the chosen task-led table/detail design. Use Archives, Find & restore, Media and Jobs for the principal work, Sources as a supporting observation shortcut, and Settings below the main tasks; distinguish source-selection planning from archived-file retrieval. Keep advanced policies and exact steps available without forcing internal schema names on the primary path. One review presents what will be read/written, why, where, expected cost, loss policy and the next safe action.

The CLI shares the operation model, not a collection of GUI-only shell strings. Stable machine results contain structured states/errors/units. Human output supports quiet progress and actionable detail. A copied command is a representation of intent, never a copied approval or a promise that every later conditional syscall has already been chosen.

**Exit evidence:** actual task observation and screenshots across the required states; keyboard and zoom; focus/selection preserved while jobs update; recover from a failure without restarting the whole wizard; first archive and independent recovery tutorial followed without undocumented steps. The concept HTML is a design aid and cannot substitute for these production checks.

### Stage E: qualification, packaging and deliberate retirement

**Work:** `300-33` through `300-39`, `300-43`, `300-44`, plus all earlier core exit evidence.

Run meaningful independent behavior checks at parser, model, storage, process, UI and package boundaries. Validate final output with independent tools/data rather than relying only on the writer and reader sharing the same implementation mistake. Bound memory, descriptors, queue/history growth and shutdown behavior. Use actual declared platforms, with client and physical claims separately evidenced.

Remove superseded code, aliases, old active schema migrators, duplicate workflow routes and unused settings. If an optional AP20 reader is kept, isolate it and demonstrate that it cannot constrain new production writes or core schema. If its dependency/test burden is excessive, retain the old release instead.

**Exit evidence:** a source/package-bound release receipt; clean install and portable run; independent recovery; complete current docs; declared support matrix; resolved core gates; no silently enabled unqualified extension. The final operator review is a gate, not a cosmetic sign-off after the format has become irreversible.

## 5. Explicit decisions for remembered extensions

| Idea | First stable 3.0 treatment | Why |
|---|---|---|
| Offline file search and file/folder restore | Core | Central recovery journey; source/project independence is essential |
| Windows planning, Linux/tape execution | Core | Closes the owner's actual split-host workflow before archive creation |
| Partial acquisition and constrained spool | Core | Real sources and limited storage cannot be treated as always complete/online |
| Multiple sources/staging/copies; manual retention | Core | Existing useful capabilities must survive the redesign |
| Standard PAR2 repair profile | Optional profile with its own gates | Useful redundancy; cannot replace independent copies or readback |
| Bounded local independent-device scheduling | Core resource model; enable concurrency only when proven | Avoid redesigning ownership later, without promising unbounded parallelism |
| Native metadata and portable loss policy | Core declared profiles | Preserve exact meaning or explicitly report degradation |
| Additional APFS/VSS/ZFS/LVM snapshots | Conditional adapters | A recognized filesystem name does not supply snapshot semantics |
| Encryption | Design privacy/key/format boundary before freeze; implementation conditional | Prevent a later redesign while avoiding unreviewed cryptography |
| Oversized-file segmentation and media spanning | Decide representation before freeze; implementation conditional | Affects format and recovery dependencies; cannot be added as arbitrary splitting |
| Automated scrub/retention schedules | Manual core first; scheduling conditional | Offline media and current authority need deliberate behavior |
| Raw tape framing | Isolated conditional profile | Device/recording/EOM semantics need independent reader and qualification |
| Robotic libraries | Deferred unless an actual testable need is accepted | Motion, inventory and custody expand scope substantially |
| Cloud/multi-host distributed service | Not a first-stable assumption | No demonstrated requirement justifies turning the local product into a distributed platform |
| Mandatory V2 migration and old writers | Remove from V3 obligations | Owner reports no artifacts requiring migration; preserve historic software separately |

## 6. Commit, branch and documentation discipline

Use `dev` for reviewed coherent increments and keep `main` at a released or deliberately accepted stable state. Preserve interrupted work before recovery. Avoid mixing a broad rename with a behavioral change unless inseparable; make old→new responsibility mapping reviewable. Every changed public command or schema field brings its help/spec/example change in the same work package.

Keep one backlog with stable IDs and append factual evidence on completion. Status vocabulary should distinguish planned, in progress, implemented awaiting qualification, qualified, deferred, superseded and rejected. A green unit test does not imply qualification of an actual Windows laptop or tape drive. A documentation commit can close a documentation subtask without closing the larger release gate.

Recommended structural commit sequence is contract and fixtures → smallest working service slice → interface adapters → current docs → independent evidence → deletion of replaced implementation. Commit often enough that each logical change can be reviewed, reverted and recovered; do not target a meaningless numeric commit count.

The documentation owners are: README for introduction/tutorial/navigation; ROADMAP for current release scope and sequence; TODO/backlog for task state; specs for accepted contracts; guides for supported operator procedures; architecture for code ownership; validation for exact observed evidence; CHANGELOG for actual delivered changes; this plan for proposals and decisions. Link rather than maintaining incompatible copies of the same requirement in every file.

## 7. Release and completion gates

Before calling 3.0 complete, answer all of the following with retained evidence:

1. Can a new operator identify sources, select intended files, understand staging/copy roles, run the plan and recognize what succeeded or failed?
2. Can Windows planning be reviewed and executed on Linux without rebuilding the user's logical selection from scratch or inheriting stale authority?
3. Can an offline catalogue find the desired file and identify required media and expected retrieval cost?
4. Can a fresh machine restore from the archived artifacts without the original workspace, original source, installed application or live network?
5. Do selected restored bytes and declared metadata agree with independent fixtures, including difficult names and cross-platform loss policy?
6. Does interruption preserve verified work, primary failure and truthful partial state, with no uncertain automatic destructive replay?
7. Does a one-drive tape migration work within declared spool capacity and explicit media turns?
8. Are copy counts, capacity and failure-domain claims grounded in evidence rather than path names or identifiers alone?
9. Are all current public operations implemented once at the service/contract boundary and represented consistently by CLI and GUI?
10. Are current commands, help, root files, guides, screenshots and release evidence mutually consistent?
11. Are outdated active contracts deleted or explicitly isolated, with historic release evidence preserved?
12. Are unsupported, experimental, deferred and untested combinations visible instead of implied by a green summary?

This is the practical definition of the overhaul. The full task register follows in the CSV; dates and effort estimates should be added only after the first vertical slice and format experiments establish the actual work.
