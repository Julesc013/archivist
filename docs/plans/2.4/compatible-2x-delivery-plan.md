# Archivist 2.x: stabilization and practical archival delivery

> **15 December update.** The [3.0 decision](../3.0/Workshop-Decision.md) now governs sequencing. This document records the compatible 2.x work and its original dates.

**Decision date:** 6 December 2026, Australia/Melbourne (AEDT).
**Status:** implementation plan only. No application behavior, archive format, runtime floor, software version or release is changed by this document.
**Current baseline:** published `v2.4.2` at `051f6ec3b4cf738ec5fd7f995eed36ae108b5663`; inspected `main` at `ca57919a299b042419be5eff05f89d0bdeffba37` and planning `dev` at `5bea27fab0be2c6ce05c5fc1369410ff84ecffac`. The inspected development `source/` tree equals the published release's runtime tree.
**Authority:** the owner's latest instruction supersedes the earlier decision that 2.4.3 would be the final planned V2 release. Continue compatible Archivist 2 development now; retain the breaking 3.0 design for later, informed by actual use. Implementation starts in the following work session.

## 1. Decision and practical objective

Make Archivist 2 usable for the actual workshop workflow: inventory several removable source disks, retain deliberate package/grouping choices, prepare the work on Windows or Linux, execute on a suitable Linux host, build verified retained staging, transfer complete archives to disk or a supported tape path, and recover the data independently. The user must be able to export the plan, inspect the effective commands and run the work from a file without depending on a functioning GUI.

The near-term target is a controlled first-use exercise during the coming week, **7–13 December 2026**, followed by broader real use as its gates pass. This is an owner-priority target, not an engineering duration estimate or a guaranteed release date. This planning session did not establish hardware availability or implementation effort. The next session should report progress against a working end-to-end slice, not against an invented percentage of perfection.

**Recommended release sequence:**

| Delivery | Purpose | Scope boundary |
|---|---|---|
| **2.4.3** | Stabilize and polish the existing product; provide an accurately documented Linux-first route immediately | Correctness, evidence quality, current CLI/GUI behavior, errors/progress, installation, recovery and qualification; existing contracts retained |
| **2.4.4 or another maintenance patch, only if needed** | Correct actual findings from candidate or field use | No mandatory multi-patch train and no wait for hypothetical perfection |
| **2.5.0** | Ship the focused compatible feature release for exported execution files and portable pre-build handoff | Add file-based invocation, complete handoff export, protection-aware rebinding and a reviewable runbook using current operations and AP20 |
| **Later compatible 2.x** | Add independently useful recovery and workflow capabilities after the first operational path works | Exact-file recovery, loose-file export, richer partial acquisition and one-drive orchestration each have a separate compatibility and acceptance gate |
| **3.0, deferred** | Implement the future structural and format redesign | No breaking implementation in this campaign; retain its design, experiments and requirement trace |

The repository's [operations contract](../../specs/06-operations.md#compatibility) distinguishes software SemVer from archive and schema versions. Under [Semantic Versioning](https://semver.org/), new backward-compatible public functionality belongs in a minor release. A new command/file-input/handoff interface therefore fits **2.5.0** better than presenting every addition as a patch. This does not imply a rewrite, a new archive format or a compatibility break. Release size alone does not determine the number.

Work on the maintenance and feature slices as one coherent implementation campaign. Publish 2.4.3 first when its finite gates are satisfied; do not delay the urgent export/handoff work behind unrelated polish. Do not manufacture multiple patch releases merely to reach 2.5. The first complete requested Windows-to-Linux workflow is a **2.5 acceptance gate**; a narrower Linux-only rehearsal must not be reported as completing it.

## 2. What is verified, and what is proposed

This plan used the current repository, existing specifications, the published qualification index, the prior 3.0 dossier, relevant saved planning context and primary platform documentation. Source inspection establishes the following baseline. It does not establish that this session reran the release suite, exercised the user's Windows client, or touched physical media.

| Capability | Verified current behavior | Consequence for the new plan |
|---|---|---|
| Operation details | Shared passive descriptions, parameter origins, effects, native recipes and copyable frozen invocation exist | Extend this work; do not replace the CLI/GUI operation boundary |
| Invoke from a file | `invoke` accepts inline `--intent-json` or `--intent-base64`; no `--intent-file` exists | Add a bounded file adapter to the same parser and dispatcher |
| Review export | `review` exports paginated JSON/HTML; its default limit is 100 | A review page is not the complete executable plan; exports must retain full selected membership |
| Copied intent | Binds exact application version, OS platform, absolute workspace and relevant protection context | Never make a Windows intent run on Linux by stripping guards; create a newly reviewed local intent |
| Workspace handoff | Checked export/import and source `bind` exist; imported execution authority is revoked | A guided, planning-preserving cross-host workflow remains to be completed |
| Protected-source transfer | Full workspace export intentionally refuses when protected source-media assignments exist | Add a portable protection-intent contract; do not clear protection as an export workaround |
| Packaging | PAX TAR payloads with `none`, `gzip` and optional `zstd` are implemented | Uncompressed TAR is packaged; loose files plus a manifest are a separate proposed output |
| Staging and copies | Multiple sources/staging roots, reservations, measured allocation, reconnect, verification and copies exist | Expose them in the runbook and prove the complete operator path |
| Native tape | Experimental Linux sequential transport and mounted-LTFS paths exist | Preserve their specific limits; do not describe raw tape as absent or universally supported |
| Recovery/search | Sealed standalone readers and collection/package recovery exist; `find` can search entries in available archive manifests, while adopted offline catalogues retain package/object records | Current matches select whole-package recovery; a retained offline per-file index and exact matched-file extraction are later feature work |
| Qualification | Published v2.4.2 has substantial exact-source software evidence | Actual client-laptop and physical tape qualification remain separate and unperformed in this session |

Sources: [CLI](../../../source/cli.py), [intent contract](../../specs/23-operation-explanations.md), [workspace transfer](../../../source/evidence.py), [source-media policy](../../../source/source_media.py), [compatibility/handoff guide](../../guides/compatibility.md), [collection recovery](../../guides/collection-recovery.md), [sequential transport](../../guides/sequential-transport.md), [published qualification](../../validation/v2.4.2.md).

The source-media refusal is a deliberate unsupported case enforced by [its test](../../../tests/test_source_media_policy.py), not a newly demonstrated data-loss bug. Likewise, the earlier review's qualification-oracle weakness concerns the meaning of evidence, not demonstrated corruption. The earlier WAL/schema documentation contradictions have already been corrected on inspected `dev`; do not rediscover them as outstanding runtime defects.

## 3. Compatibility contract for all 2.x work

1. Retain AP20 identifiers, current valid archives, existing readers and supported legacy recovery. Do not reseal or rewrite previously published helper bytes. Current standalone readers remain available with their archives.
2. Retain valid current workspaces and documented migration behavior. Prefer independently versioned export files and rebuildable indexes to an unnecessary working-database migration. Any necessary additive migration needs backup, interruption, downgrade/refusal and existing-workspace tests of its own.
3. Retain existing public commands, arguments, meaningful defaults, machine-result semantics and runtime/browser floors. Current V2 floors remain Python 3.8, checked SQLite 3.31.0+, ES5 bootstrap and ES2017 application syntax. Optional tooling stays optional.
4. Add capabilities through explicit choices. Do not reinterpret `none` as loose-file output, change default packaging, auto-enable parallel writes, or silently change preservation policy.
5. Preserve immutable observations/revisions, exact logical membership, source-change detection, current write review, owned partials, no-replace publication, readback and independent recovery.
6. Preserve current OS/driver/role/profile support claims and their qualification gates, including existing macOS behavior. The user's urgent Linux/Windows path sets implementation priority; it is not permission to regress another supported path.
7. Existing frozen intents keep their documented version/platform checks. Their deliberately narrow lifetime is different from long-term archive compatibility. A later binary may require reviewed re-export; no old intent is silently upgraded into new authority.
8. A new handoff envelope is a **control export**, not a replacement AP20 archive format. Unsupported readers reject it clearly. Nothing about the new file grants permission to write.

Preserve released tags, assets, fixtures and exact-source evidence. A maintained 2.x download and independent recovery kit must remain accessible in the 3.0 era. This plan does not promise indefinite maintenance of every obsolete host; any future support retirement needs an explicit decision and a retained tested recovery route.

## 4. First release: the finite 2.4.3 maintenance scope

The [active backlog](compatible-2x-backlog.csv) is authoritative for execution status. All implementation work starts open. The following is the required maintenance scope, not an assertion that every named failure currently occurs.

### 4.1 Correct qualification before making new claims

Repair the bounded guard/mutation campaign's result classification. Require a valid unmodified positive control and an observation of the intended invariant. Setup/import/tool errors and unrelated assertion failures are **inconclusive**, not proof that the target mutation was caught. Make release admission consume the same classification as the report. Retain the earlier reports under their original source identity; do not discard unrelated valid evidence.

### 4.2 Exercise the existing complete archival path

Use disposable representative sources to run scan, explicit inclusion/exclusion review, grouping, build, full staging verification, disk copy/readback and clean independent restore. Include multiple source observations, an unrelated offline source, multiple staging placements where selected, and a fresh restore directory. Compare restored content independently from the writer's own success status. Check declared metadata and explicit loss/refusal separately.

Reproduce any discovered defect before correcting it. Reuse the existing behavioral suites and strengthen the particular missing outcome. Do not add a test that simply repeats the implementation or count a generic exception as the expected refusal.

### 4.3 Finish control, interruption and progress behavior

Check source/staging replacement, same path with a different medium, changed source files, full destinations, failed verification, process interruption, restart and cancellation. Preserve valid completed work and primary errors when cleanup or progress reporting also fails. An accepted stop request is not evidence that a blocked kernel/device operation has stopped. Uncertain native writes must not be automatically replayed.

Make active work visible independently of job-history pagination. Show the current phase, meaningful item/byte counters, last progress evidence, waiting reason and next available action. Unknown totals stay unknown. Avoid repeating long historical detail in the normal task view. Keep focus, expanded detail and user selection stable as progress updates.

### 4.4 Improve the current interface without redesigning it

Present readable storage units with exact bytes in detail, separate compression from packaging, identify the entire selected package set and show restore cost. If searching one file currently restores its whole package, say so before execution. Present existing exclusions, incomplete scans and unsupported metadata as operational facts rather than hiding them in logs.

Keep existing commands accurate and copyable where their inputs are fully known. Clearly label paginated review export, complete selection receipts, non-runnable native recipes and platform-bound copied intents. Opening details or copying text remains passive; explicit export is a separate reviewed write operation.

### 4.5 Package and qualify the exact patch

Verify supported portable/installed launch paths, existing shell examples, standalone recovery and all required native/browser/filesystem/extension/distribution gates on the final candidate. Update root docs, task guides, help, tutorial and release notes with actual behavior and unresolved support boundaries. The installed version and qualified source/artifact must agree.

A practical Linux-first route may be used while 2.5 is under development: attach sources to Linux, obtain observations and a plan there, build verified staging, copy through the existing supported path, then perform independent recovery. Windows-produced completed sealed archives can also be transferred under the existing contract. Neither route demonstrates that an unbuilt Windows plan has survived handoff; keep that limitation visible.

## 5. Focused 2.5.0: export, inspect and execute from files

### 5.1 Keep one execution engine

Use the existing `Application` operations, durable jobs, reviews and storage guards. The new functionality is a set of bounded adapters and an export contract. Do not add a second packing engine, a shell-evaluation service or a new general-purpose workflow scheduler.

The initial useful unit is **one completely resolved operation in a file**. A human runbook orders those operations. Later phases may depend on measured build output or a newly inserted tape; they become runnable only when their prerequisites are observed and their local intent is generated. Do not pretend that a pre-build export already knows the final compressed size, cartridge identity or every future command.

### 5.2 Proposed command surface

The following syntax is a design proposal for 2.5, **not available in 2.4.2 and not executed during this planning session**. Final parser/help names may be adjusted once against the existing CLI, while retaining the same contract.

```sh
# Read and explain the exported handoff; no source/device probing or execution.
archivist handoff inspect "/work/export/session" --json

# Export the complete selected plan and portable evidence from an approved workspace.
archivist --workspace "/work/control" handoff export PLAN_ID \
  --output "/work/export/session"

# On the execution host, explicitly bind portable decisions to reviewed local resources.
archivist --workspace "/srv/archivist/control" handoff bind \
  "/work/export/session" --bindings "/work/local-bindings.json" \
  --output "/work/bound-session"

# Run one newly bound operation through ordinary current review and approval.
archivist --workspace "/srv/archivist/control" invoke \
  --intent-file "/work/bound-session/operations/build.intent.json"
```

`--intent-file` feeds the same canonical parser used by inline JSON/base64. Its file read is explicit, bounded, non-executable data input; it must not import Python or evaluate shell expressions. Existing inline options remain. Reject duplicate keys, malformed or excessive structures, incompatible required features, invalid digests, stale/mismatched workspace or protection bindings and unresolved selections. Read and validate the input before opening an output workspace or acquiring write authority.

The passive explanation API must not gain hidden file reads. `handoff inspect` explicitly reads its named export, but remains distinct from live preflight. `handoff bind` performs declared observations and approved control/output writes. GUI and CLI call the same operations; the GUI does not paste its own displayed command into a shell.

### 5.3 Proposed export contents

Prefer an ordinary directory with documented relative paths. Use existing verified plan/selection/inventory serialization where suitable; select the exact representation during implementation rather than inventing a second mutable database. Illustrative filenames below are proposed control artifacts, not new mandatory archive files.

| File or component | Required contents and meaning |
|---|---|
| `handoff.json` | Export schema/required features, producer version, original plan/revision identities, source references, options, counts and digests, payload inclusion statement |
| Immutable plan and selection data | Complete selected membership, source namespaces, grouping, package settings, empty-directory/metadata dependencies and explicit exclusions; not just visible UI rows |
| Inventory evidence | Recorded observations and optional content hashes, completeness/error information and acquisition provenance; streamed/bounded for large inventories |
| `source-policy.json` | Portable protection designations and historical evidence; no reusable native identity authority or approval tokens |
| `bindings.template.json` | Logical source/staging/destination roles needing current local paths and identities; placeholders remain non-runnable |
| `REVIEW.md` | Human procedure, source/output roles, selection totals, capacity assumptions, preservation policy, prerequisites and limitations |
| `COMMANDS.md` | Exact runnable commands only for resolved operations; conditional templates clearly identified; supported shell named |
| `operations/` in the **bound** export | Newly generated host/workspace-bound frozen operation files, including complete selected receipts where required |
| Digest manifest | Integrity checks over the exported components and complete logical membership; a digest is not publisher authentication or permission |
| Execution records, separately written | Observed job attempts/results, actual hashes/sizes, copy/verification receipts and incomplete/uncertain states; immutable planning input is not rewritten into success |

The exporter must acquire a consistent logical revision. Every selected page belongs to that same revision; changing membership while exporting must retry safely or refuse rather than mixing generations. Streaming all pages is required. Bound memory and record sizes; do not turn the existing command-size limit into an unbounded JSON parser. Count and digest the complete selection and its recovery dependencies.

The export contains planning/control evidence by default, **not source file payloads**. It does not make offline data magically buildable. Captured filenames or an ADS listing are not copies of the corresponding bytes. Make any intentionally included sensitive path/metadata scope explicit.

### 5.4 Review, approval and changed plans

Review binds the exact selected plan, relevant effective settings, local mapping, protection policy and destination identity. Rebinding, editing consequential data or changing an observed target produces a new review. Recomputing a digest after an edit does not establish human approval. Imported files, LLM suggestions and generated wrappers remain untrusted input.

Provide **Export execution files**, **Copy command**, **Export review** and **Export redacted review** as distinct actions. Redacted output is explicitly non-executable. Never upload the export to an LLM or third party automatically. Retain the current omission of automatic `--yes` in copied commands.

Do not add a full DAG runner to the first 2.5 scope. The initial runbook can give one command per phase and a clear next step. A later resumable coordinator is justified only if actual operator use shows that this manual phase boundary is the remaining problem.

## 6. Windows-to-Linux handoff that preserves the user's decisions

Treat Windows `E:\\` or a Linux `/mnt/source` path as an attachment, not a portable source identity. Preserve original observations, relative membership, grouping, coding choices and protection designations in the export. On Linux:

1. Inspect the handoff without granting authority. Select an appropriate control workspace and explicitly assigned export/scratch/staging paths.
2. Map each needed logical source to the current mounted source. Observe available filesystem/volume/backing identity and compare corroborating evidence. A label or cloned filesystem UUID alone is insufficient proof of the intended medium.
3. Establish the current source-protection assignments and required separation before any affected write. Include control, export, scratch and staging writes in that decision. Unknown required separation stays a blocker.
4. Revalidate membership and source evidence under the receiving host's driver. A historical size/mtime record is not proof of unchanged content. Reuse recorded hashes only under their documented provenance; report when the historical scan had no content hashes. Building verifies the bytes actually acquired.
5. Compare name representation, timestamps and metadata availability. Different host/driver precision must be handled through explicit observation/revision rules, not by weakening a check until it passes.
6. Preserve package/grouping decisions where the evidence supports them. If a new observation is needed, derive a new local plan revision with an explicit old-to-new mapping and a reviewable difference. Do not silently regroup everything or pretend new local identifiers are the old immutable ones.
7. Recheck current capacity, optional codecs, preservation profile, individual-object limits and paths. Generate a new local frozen operation file, then obtain ordinary approval before execution.

A changed, missing, unreadable or newly discovered source entry must have an explicit disposition. The operator can retain the historical plan, supply the missing medium, or review a revised scope. Existing current guards may permit an independent available subset; unrelated missing media must not silently enter that selection or invalidate already verified work.

### Source-protection transfer is a release blocker for this feature

The current full-workspace exporter refuses protected-source assignments. Keep that refusal until a reviewed replacement contract exists. The new handoff may transfer **designation intent and evidence** separately from local enforcement bindings. It must preserve the original workspace's protection and establish fresh receiving-host protection. Never suggest clearing the policy, exporting, and hoping to restore it afterward. A partial exporter that omits the protection requirement does not satisfy this feature.

**Bootstrap ordering is part of the contract.** Ordinary CLI commands currently open the application workspace before operation dispatch. The handoff entry point must parse/validate the proposed bindings and protection designations, establish required current separation, and only then create/open a writable destination workspace. Test a previously absent control-workspace path on a protected source volume: no database, lock, policy, export or partial may be created there. Interrupted bootstrap/import must leave an explicitly incomplete state that cannot resume with protection omitted. Installing the protection policy after ordinary workspace creation is too late.

### Preservation cannot be inferred across drivers

An NTFS source may expose metadata on Windows that the chosen Linux driver/profile does not capture. Before building, offer only qualified ways to fulfill the selected policy: use a qualified capture path on the host that exposes the data, choose a demonstrated receiving-host profile, or explicitly accept a permitted limited profile. If required data streams cannot be captured, refuse that claimed preservation level. A source inventory alone cannot transport payload streams that were never acquired.

## 7. Staging, output choices and capacity

### Existing modes retained

| Choice | First usable 2.x treatment | What must be disclosed |
|---|---|---|
| Uncompressed package | Retain existing AP20/PAX TAR `none` | Packaged data; metadata/recovery kit and verification still apply |
| Gzip package | Retain and qualify existing path | Actual encoded size measured; late-member recovery may require substantial decoding |
| Zstandard package | Retain optional existing path | Required executable/capability; no silent codec substitution if unavailable |
| Loose files with manifests | Separate later compatible directory-export feature | New collision, metadata, verification and publication contract; not silently labelled AP20 |

For staging, account for payloads, archive metadata/recovery kit, optional parity, partial output, scratch, allocation overhead/reserve and any native transport image. Do not count the same filesystem/pool capacity twice through aliases. Use measured built-object sizes for final media allocation. Compression predictions remain estimates and cannot grant nonexistent space.

FAT32 is a useful source filesystem but an individual staging/output object cannot exceed **4,294,967,295 bytes** under the documented limit. Split package membership using existing qualified grouping when that solves the problem; reject a single unrepresentable object with an actionable explanation. Do not silently introduce intra-file segmentation or arbitrary split streams. The source of the limit is [Microsoft MS-FSA, product behavior note 180](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/4e3695bd-7574-4f24-a223-b4679c065b63).

Write owned partials, verify expected content and manifests, then publish without replacing unrelated outputs. Resume only verified completed boundaries supported by the current implementation. Keep source and staging copies by default until an explicit existing retention policy and current evidence permit reclaim; this plan does not assume the user's desired number of independent copies.

### Loose-file export is valuable but separate

Retain this user goal in the backlog rather than mislabel uncompressed TAR as satisfying it. The proposed compatible operation writes a new directory tree plus per-file digests, original-name mapping, source identity, metadata/loss declarations and a standalone verifier/restore description. It must use no-replace publication, represent case/reserved-name collisions safely and test preservation on the actual destination. If its semantics cannot fit existing independent recovery, present it as a clearly named directory export, not as a new AP20 profile that old readers are expected to understand.

## 8. Tape and manual operation

### 8.1 Two existing tape paths

**Mounted LTFS:** use the existing experimental Linux path with qualified mounting/tool prerequisites. Keep mutable workspace/database and ordinary scratch on suitable disk. Copy complete sealed sets and follow the existing index-finalization, detach/remount or reload, and fresh readback lifecycle. A successful file copy alone does not establish the required tape lifecycle evidence.

**Native sequential transport:** preserve the current conservative Linux implementation. It consumes a verified transport image, writes complete groups to explicitly selected suitable non-rewinding devices, requires observed drive/medium identity and a blank-medium state, synchronizes marks and performs full sequential readback. It refuses incompatible/LTFS-formatted media and does not offer generic erase, append, automatic uncertain retry, robotics or intra-group spanning. Account for the additional disk space needed for the transport image. Native Windows/macOS tape is not added by this plan.

The user may attach a drive through SAS or Fibre Channel. Those are connection paths, not proof that the driver, recording format, LTFS stack or cartridge state is compatible. Record the actual host/kernel, HBA/driver, drive/firmware, medium, tools and selected backend in the pilot evidence.

Linux documents auto-rewind versus non-rewind nodes, fixed/variable block behavior, synchronizing versus immediate filemarks, and position loss after reset. These are reasons to keep the existing guarded adapter, not to emit an unconditional generic `dd` command. See [Linux SCSI tape documentation](https://docs.kernel.org/scsi/st.html).

### 8.2 What the runbook must show

The tape page shows the staged archive and complete package closure; measured bytes and required reserve; backend; current drive/cartridge identity; selected operation and expected position constraints; exact supported command; required finalization/readback; interruption limitations; and the independent recovery procedure. Before physical identifiers or a verified transport image exist, show a template as unresolved, without a runnable-copy claim.

Keep separate states for prepared image, written payload, finalized medium, readback verified, independent recovery demonstrated and retention eligibility. A reset, early end-of-medium or interrupted write may leave an **uncertain** position/outcome. Require reconciliation supported by the backend before any retry. Do not let a successful API return or cached catalogue status certify a later loaded cartridge.

### 8.3 Manual fallback has explicit fidelity levels

| Situation | Required supported fallback | Boundary |
|---|---|---|
| GUI is unavailable | Run the same checked operation file through the installed/portable CLI | Uses the same application guards and actual implementation |
| Want independent review | Read the full plan, membership, arguments, effects, manifests and human procedure; optionally export a redacted review | Review does not execute or approve anything |
| Need to copy an already sealed archive manually | Export complete relative object lists and digests plus a tested native-copy/readback recipe for a qualified ordinary-filesystem destination | Copy exactly the closure; import/reconcile the result before treating it as an application-verified replica |
| Need recovery without the application workspace | Use the sealed standalone reader and documented conventional TAR/codec extraction for supported payloads | Conventional extraction alone may not restore every recorded metadata stream/name mapping |
| Want to build entirely with external utilities | Treat as a separately qualified ordinary-file acquisition/export profile with exact member lists, manifest generation and independent verification | A raw shell TAR command is not claimed to reproduce AP20 seals, metadata or authority; do not add a second general writer in the first release |
| Need terminal-driven tape writing | Run the existing guarded tape operation through the portable/installed CLI; retain a readable recording and recovery procedure | Application-independent writing needs separate implementation and qualification; internal device calls and displayed native fragments are not a standalone shell writer |

The first feature release must at least make every **supported** stage reproducible through the CLI and make sealed-archive copy and recovery independently inspectable. Internal Python work is identified as internal. External tool recipes show actual argv, conditional use and I/O routing; descriptor-bound fragments remain review information. Native-copy wrappers must round-trip supported names, fail on errors, avoid overwrite and never evaluate imported shell text.

### 8.4 One-drive migration retained as a later compatible goal

For source and destination cartridges sharing a drive, model explicit media turns: source tape to verified disk spool; release/request the destination medium; verify its identity; write/finalize/reload/read back; decide retention separately. Show required spool before beginning. A manual checkpointed runbook may precede automated swap coordination. Durable orchestration, bounded spool reuse and partial migration need their own acceptance; do not imply a two-path copy command already solves this workflow.

## 9. Focused interface design

Retain existing navigation and operations. Add one cohesive **Export and run** section to the current plan/build/copy/tape detail view rather than creating a parallel application.

| Surface | Primary content | Actions and state |
|---|---|---|
| Sources | Complete selected source list, observation age, coverage/errors, current or offline attachment, protection scope | Inspect details; review changes; map receiving-host source |
| Plan | Exact selected packages, compression, grouping, required dependencies, estimated versus measured sizes | Export review; export complete handoff; inspect full membership |
| Bind on this computer | Logical role beside current path/device and observed identity; compatibility differences and blockers | Review mapping; create new local plan/intent; no execute button while unresolved |
| Build/copy review | Procedure, reads/writes, target identity, current space, effective settings and next command | Copy command; export operation file; execute through ordinary review |
| Jobs | Active phase and counters, last evidence, actual waiting/error reason, retained completed work | Inspect outcome; request stop; reconcile; resume when supported |
| Tape | Current medium, backend, complete group/image, required lifecycle evidence and recovery route | Prepare/inspect; review write; verify; export runbook |
| Recovery | Matched item plus actual package/media/read/decode/output requirements | Restore existing package scope; later exact-file mode only when implemented |

`Copy command` is enabled only for a fully resolved supported invocation. `Export review` is always labelled by whether it is paginated, complete or redacted. Saving a file reports the exact destination and success/failure; it does not submit the operation. Preserve keyboard labels, focus return, narrow layout, zoom and explicit clipboard-failure fallback. Long paths and error text may wrap; do not hide a material blocker to make the dialog shorter.

## 10. Later compatible capabilities and deliberate deferrals

### High-value features after the urgent handoff

- **Offline file-level catalogue and exact file/folder recovery:** derive an index from existing immutable archive data where sufficient, include required media and metadata closure, and extend a new independent reader's selection without rewriting old archives. Preserve whole-package recovery and old helper bytes. Show actual bytes read/decompressed versus bytes restored; indexing does not grant random access through a whole-stream compressed package.
- **Partial acquisition and targeted retry:** preserve an explicit included/excluded/unreadable/changing ledger. A complete accepted subset is not a complete source disk. Keep verified good work, never synthesize missing bytes, and revise scope explicitly. If old formats cannot faithfully express the claim, do not smuggle new completeness semantics into them.
- **Loose-file export:** the explicit directory profile described above, with independent verification and preservation limits.
- **One-drive migration and richer media waits:** bounded spool, persistent expected-medium state, verified group checkpoints and explicit swap instructions before automation.
- **Performance:** measure actual small/deep/wide trees, large files, repeat planning, hashing/encoding/copying, late-member restore, memory, history and scratch growth. Optimize the observed bottleneck. Do not enable parallel writes or timestamp-only hash reuse as a shortcut to a performance claim.

Each genuine new public feature belongs in an appropriate compatible minor release. Patch releases fix and polish already released capabilities. These items do not all become prerequisites for the first exported-plan workflow.

### Deferred from this campaign

Keep the 3.0 source relocation, fresh schema, replacement archive envelope, renamed/removed commands, higher runtime/browser floors and removal of AP20/legacy paths in the future programme. Also retain separate decisions for encryption/key custody, intra-file segmentation/spanning, tape robotics, extra snapshot adapters, specialist native hosts, generalized scheduling and automatic retention. Existing qualified optional PAR2, snapshots, metadata and tape functions remain available; deferring new breadth is not removal of current support.

## 11. Acceptance and release evidence

Use the following outcome-based gate families. Exact fixtures and affected matrix cells belong in the implementation commits and candidate receipt. Only run broader checks to cover a concrete changed risk or a required release gate.

| Gate | Required observation | Applies to |
|---|---|---|
| G01 Compatibility | Golden current/legacy AP20 artifacts and untouched historical readers inspect/verify/restore as promised; old commands and valid workspaces still work | Every 2.x release |
| G02 Evidence quality | Positive control and intended invariant distinguish detection from setup/import/unrelated failure; inconclusive cannot pass admission | 2.4.3 and later |
| G03 Ordinary workflow | Multiple independently observed sources to verified staging, verified copy and fresh standalone recovery; actual bytes compared | Every release |
| G04 Intent file | Inline/file forms resolve to the same accepted operation; malformed, tampered, incompatible, huge, duplicate-key and unresolved data refuse before unsafe mutation | 2.5 |
| G05 Complete export | Full frozen membership and metadata closure survive pagination/large selections; consistent revision/count/digest; bounded processing | 2.5 |
| G06 Protected handoff | Windows export preserves protection intent; Linux binding requires fresh identities and separation before workspace bootstrap; an absent workspace on protected media creates no files; interrupted import cannot omit protection; original policy unchanged; no transferred grant | 2.5 |
| G07 Cross-host decisions | Selection/grouping/options retained when valid; changed content/name/metadata/driver evidence yields explicit differences or refusal; Windows paths never guessed | 2.5 |
| G08 Resource/identity failure | Missing/replaced/cloned-label disk, alias, read-only mount, individual-file limit, full spool/output, vanished codec and changing source yield the documented outcome | Affected paths, every release |
| G09 Interruption | Real process stops at meaningful publication/job boundaries preserve ownership and valid work; primary failures survive secondary failures; no false success | Every release |
| G10 Native/manual interoperability | Exact argv through supported POSIX/PowerShell forms; sealed manual-copy output matches object digests; external extraction checks supported payloads | Affected additions and every reader change |
| G11 Tape software | Existing image/LTFS/native models cover wrong media, write protection, mode errors, end-of-medium, reset/uncertainty and verification failure | Affected tape paths |
| G12 Tape hardware | Named designated test medium and exact stack demonstrate required finalization/reload/readback and recovery; independent-drive recovery only if actually tested | Physical claim only |
| G13 Actual client | Ordinary-user Windows client launch/scan/plan/export and the intended Linux receiving-host exercise, with exact versions and results | Named client claim; 2.5 handoff needs actual cross-host software evidence |
| G14 Product/distribution | Useful current UI, focus/zoom/narrow states, truthful progress/errors, clean install/portable use, exact command examples, required candidate matrix and immutable receipt | Every release |

The mixed-source corpus must cover exFAT, NTFS, FAT32 and ext4 through qualified host/driver paths, plus retained supported regression cells. It should include empty files/directories, a large file, deeply nested/long names, Unicode/case collisions, shell metacharacters, unavailable or changing files and supported native metadata. A simulated filesystem name is not a native filesystem fixture. A disk-image fixture is not physical media evidence.

**Two readiness decisions must stay separate:** (a) the software candidate passes its declared required gates; (b) the user's actual tape stack has passed the physical pilot. A software release may retain an explicitly experimental/unqualified hardware path. The user's tape workflow is not considered proven until the real pilot passes. Unavailable hardware is `NOT_PERFORMED`, not PASS and not a demonstrated defect.

**First requested workflow accepted:** a Windows-prepared plan is exported, inspected and rebound on Linux without weakening protection or losing intended membership; it builds verified retained staging; the operator can run the next supported copy/tape phase from a file/command; and recovery is demonstrated without the original workspace or source disks. If the physical tape step is unavailable, report precisely that the disk and handoff slice passed while the tape pilot remains open.

## 12. Implementation order and recoverable commits

1. Re-read the current branch, instructions and active plan; preserve any interrupted work. Record source, dirty state and relevant still-running jobs rather than trusting a stale process ID.
2. Establish the finite 2.4.3 acceptance ledger and correct the qualification oracle first. Reproduce specific workflow defects before fixes.
3. Land maintenance corrections in coherent commits with focused behavior evidence, then UI/units/error/help improvements. Maintain the current runtime and archive contract.
4. Qualify and publish 2.4.3 only if its exact candidate passes the mandatory gates. Keep real client/tape claims separate. Do not require another patch solely for numbering.
5. Implement 2.5 file input/export using the shared parser and operations. Prove same-host export-to-build-to-restore before adding portable binding complexity.
6. Implement portable protection designations, complete membership export and fresh receiving-host bindings together. Prove the Windows-to-Linux scenario and explicit change/refusal paths.
7. Add the human runbook, GUI export surfaces, sealed manual-copy recipe and existing tape phase instructions. Generate runnable later-phase intents only after their actual prerequisites exist.
8. Perform the controlled first-use exercise, then exact-source 2.5 qualification and release packaging. Record field findings as concrete defects or named later features, not as reason to restart the architecture.
9. Retain a concise session handoff: branch and commit, files changed, gates actually run, failures/skips, unresolved decisions, next task and device boundaries. Update the active backlog by evidence. Never mark a work package complete because this plan exists.

Planning commits belong on `dev`, with no release marker, version bump, main merge or runtime changes. Implementation commits should state why, behavior changed, focused validation and remaining limits. Existing release workflow rules still govern publication. Check remote head before advancing it; retain concurrent work rather than overwriting it.

## 13. Use 2.x evidence to improve 3.0

Capture the operator's actual steps, confusing labels, missing choices, failure/recovery cost, resource consumption, package sizes, compression benefit and restore latency. Record the exact workload and environment; synthetic and actual-source observations remain distinct. Keep a small sanitized or synthetic reproducer for each useful finding and a decision link into the future plan.

After real 2.x archives exist, reconsider the older assumption that there is no data requiring a retained recovery path. Revisit 3.0 decisions D04/D19 and work packages `250-01`, `250-11` and `300-44` before retiring anything. This does not cancel 3.0 or promise an automatic working-database migration. It requires that actual archived data remain recoverable through a retained, tested 2.x reader/distribution or an explicitly qualified alternative.

The [69-item disposition map](compatible-2x-trace.csv) covers every existing `243-*`, `250-*` and `300-*` parent. A small compatible adaptation does not close a whole redesign task. Original findings, design concepts, inventories and historical requirement traces remain useful. The [future 3.0 dossier](../3.0/README.md) continues to hold structural proposals; the [active 2.x backlog](compatible-2x-backlog.csv) owns the current implementation campaign.

## 14. Sources and limits

Repository statements were checked against the inspected `5bea27f` tree. Important anchors include the [published qualification index](../../validation/v2.4.2.md), [current CLI](../../../source/cli.py), [intent parser/description](../../../source/operation_explanation.py), [source protection](../../../source/source_media.py), [transfer implementation](../../../source/evidence.py), [build checks](../../../source/artifacts.py), [format contract](../../specs/03-bundle-format.md), [capacity contract](../../specs/05-capacity-and-planning.md), [write authority](../../specs/22-write-authority.md), [multi-disk guide](../../guides/multi-disk-to-tape.md), [sequential tape guide](../../guides/sequential-transport.md), [collection recovery](../../guides/collection-recovery.md) and [future design review](../3.0/Review-Findings.md).

External constraints were checked on 6 December 2026 against [SemVer](https://semver.org/), [Microsoft filesystem comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison), [Microsoft MS-FSA product behavior](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/4e3695bd-7574-4f24-a223-b4679c065b63) and [Linux tape documentation](https://docs.kernel.org/scsi/st.html). Filesystem recognition, mounted readability, metadata fidelity, durable writes and physical hardware reliability are separate claims.

This is a source-grounded plan and scope decision. Application tests, performance measurements, real source acquisitions, physical device operations and software publication were not performed by this documentation change. No finite plan or test suite proves the absence of all defects; readiness is established by the stated outcomes, exact evidence and visible limits.
