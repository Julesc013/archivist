# Archivist 2.4.2 — operation transparency, safety verification and interface polish

**Status:** accepted for implementation on 5 December 2026. This document preserves the reviewed proposal and baseline findings; the [development ledger](../../validation/2.4.2-development.md) records implementation and qualification. Requirements are not passing evidence.

**Prepared:** 5 December 2026, Australia/Melbourne (AEDT).

**Audited Archivist baseline:** released 2.4.1, commit `7179d47181a04bcb00bf644391ef766bcc74a3d2`, tree `0fed46e94765c0391e9ac16a47363555d9afb810`. The local checkout and remote `main` were checked against that commit. **DiskTest reference:** 0.8.5, commit `bb5dda89f516231fb27edff3dd56f7c3e63a52c2`.

## 1. Recommended release objective

Make every user-facing operation understandable before it runs. The CLI and GUI should expose the same effective inputs, affected storage, ordered procedure, relevant side effects, supported command equivalent, reasons for consequential choices, approval requirements and expected completion evidence. Add a compact, reusable **Operation details** panel; strengthen tests that prove the explanation agrees with execution; correct the reproduced recovery-command defect; and improve alignment, density and action hierarchy while retaining the existing visual theme.

This is a bounded transparency and hardening release. It does not promise universal filesystem drivers, mathematical absence of all bugs, physical write blocking by Python, new Windows/macOS native tape support, or autonomous archival scheduling. The full inventory must be covered before advertising “every operation.” If implementation is split, release notes must identify the completed coverage rather than use that claim prematurely.

The intended first workflow remains: **scan and plan on an appropriate host → build and verify on explicitly assigned staging → copy to separately approved archive media → verify and restore independently**. Windows-to-Linux handoff transfers evidence and selected intent, never execution authority.

### Evidence language

- **FACT:** observed in inspected source, retained release evidence, the exact-source screenshots, or the bounded checks described here.
- **FINDING:** a reproduced defect or a concrete implementation/UI observation.
- **PROPOSAL:** a design or acceptance requirement to implement; it is not current behavior.
- **UNKNOWN / NOT_PERFORMED:** facts or qualification not established by available evidence.

No elapsed-time or delivery-date estimate is supplied: complete adapter coverage and native qualification should determine the release date. The work packages below are dependency ordered and independently reviewable.

## 2. Findings that change the design

| ID | Status | Evidence and implication |
| --- | --- | --- |
| F01 | FACT | The GUI does **not** run CLI commands underneath. CLI and HTTP adapters call `Application`; durable jobs preserve intent. Add a shared explanation projection here, and retain the common execution path. [A1–A4] |
| F02 | REPRODUCED DEFECT | `source/review.py::_commands()` emits verification/restoration argv without `--scratch`, although newly sealed 2.4.1 readers require it. The parser rejects the emitted arguments with exit 2 before opening an archive. `archive_html.py` already selects the proper helper interface through capabilities. [A5–A7] |
| F03 | FACT | Baseline inventory: **134 Application actions**, comprising 84 read-classified and 50 write-classified actions; 25 actions require current preflight approval; 22 are heavy reads. There are **71 top-level CLI commands**, with nested commands and lifecycle surfaces in addition. Classification is not a physical-effects model. [A2, A3, A8; Appendix A] |
| F04 | FACT | Existing `ArchivistOperationContracts/2` describes queueability, approval and retry policies, but not complete procedures, parameters, effects or command provenance. Existing typed settings resolution supplies defaults and their origins. Reuse that data. [A8, A9] |
| F05 | FACT | GUI preflight is submitted through the durable work path. Reusing it for a passive details button would create jobs and potentially perform substantial reads merely to display help. Keep passive description and explicit live review separate. [A10] |
| F06 | FACT | Scanning/planning write control evidence; verification can write scratch; tape reads change position and some status operations affect counters. A single “read-only” badge is inadequate. [A11, A12] |
| F07 | FACT / POLICY GAP | Current authority protects paths, native aliases, owned subtrees/files and selected devices. A writable sibling directory on a source volume is not whole-medium protection. A stronger source-volume policy needs explicit semantics and evidence. [A11] |
| F08 | FACT | Native processes are launched through several paths: tool runner, zstd encode/decode, sampling, Everything and diagnostic version checks. Most archive work is internal Python/SQLite/TAR/native API work. Explaining only one subprocess wrapper would omit important effects. [A13–A16] |
| F09 | VISUAL OBSERVATION | Exact-release screenshots show crowded archive-row actions, tall repeated job cards, prominent empty/optional sections, lengthy approval reviews, and narrow-screen wrapping. This supports targeted hierarchy and density changes, not a theme rewrite. [A17] |
| F10 | FACT | Filesystem support is already bounded by host, mounted driver, role, preservation profile and observed operation. CI and a detected filesystem name do not provide a missing driver or establish physical SAS/FC/tape qualification. [A18, A19] |
| F11 | FACT | DiskTest shares pure command builders between preview and execution, marks unresolved descriptors as non-runnable, fingerprints material inputs and compares planned versus executed synthetic traces. Its intentionally destructive workloads must not be copied into archival workflows. [D1–D4] |

### F02 reproduction and correction

The current review helper emits an argument vector with this **shortened illustrative structure**. The actual generator resolves the archive/helper to absolute paths; the audit used an intentionally nonexistent archive name:

```json
["python", "AUDIT_ARCHIVE_SET/RESTORE.py", "AUDIT_ARCHIVE_SET", "--package", "P000001"]
```

The current reader parser reports:

```text
error: the following arguments are required: --scratch
```

The bounded check supplied the current reader parser with the equivalent generated option structure lacking `--scratch` and observed exit 2. No archive/source/output was read or created. Existing plan-review tests check command availability and `--package`; they do not execute the emitted argv against the reader interface. This is a command-documentation/interface defect, not evidence that archive data was corrupted.

**First implementation change:** one capability-aware helper-command builder, used by plan review and generated guidance. New helpers require explicitly chosen existing scratch; historical sealed helpers retain their historical flags and bytes. Unknown helper capabilities produce an unverified template or refusal, not a runnable claim. Do not execute an untrusted archive-supplied helper to discover its interface. Test with trusted old/new sealed fixtures and actual tiny verification/restoration runs.

## 3. Shared architecture and authority

### 3.1 One canonical operation intent

Add a backend-owned, versioned explanation representation, provisionally **`ArchivistOperationExplanation/1`**. This is a proposed name, not an existing API. Keep the archive format, workspace schema and existing write-authority contract distinct. An additive explanation should not require changing sealed archive bytes or weakening existing checks.

Both adapters should obtain:

1. The same typed input validation.
2. The same settings/default resolution, including explicit false, zero and empty values.
3. The same plan revision, full package-selection closure, recorded continuation recipe and working-directory interpretation.
4. The same declarative procedure and effect descriptions.
5. The same current preflight and write-authority enforcement when execution is requested.

Do not reconstruct defaults in JavaScript or turn the GUI into a shell executor. Avoid a large rewrite of stable storage algorithms merely to centralize display text; introduce checked projections and common command builders at existing boundaries.

```mermaid
flowchart TD
    CLI["CLI inputs"] --> Intent["Validated operation intent"]
    GUI["GUI inputs"] --> Intent
    Intent --> Details["Passive explanation and copy"]
    Intent --> Review["Explicit current review"]
    Review --> Decision["Current approval and identity checks"]
    Decision --> Execute["Shared application execution"]
    Execute --> Receipt["Observed outcome and evidence"]
    Details -->|"Edited inputs"| Intent
    Review -->|"Changed facts"| Intent
```

### 3.2 Four distinct views of an operation

| View | Permitted behavior | Authority |
| --- | --- | --- |
| Describe | Render form inputs, effective defaults and available/cached evidence. A declared bounded read of the already approved control store is permitted if needed. No new scan, device open, process launch, probe, output, workspace initialization or job submission. | None created |
| Refresh/current review | Explicitly perform the existing live identity/capability/preflight work. Explain its reads and any already approved control/scratch bookkeeping. | Reviews proposed authority; does not grant target writes |
| Approve and execute | Recompute material intent, selection, identity and scoped authority; run only currently permitted work, including disclosed owned write probes. | Existing current, operation-scoped approval |
| Actual outcome | Show completed, skipped, failed and uncertain steps, observed native commands and verification evidence. | Historical evidence, not a reusable grant |

A passive explanation should not be implemented by invoking the normal operation with an ad hoc `dry_run=True`; side effects before that branch are easy to miss. Unknown data stays unresolved. Describing an unavailable tape or filesystem should still work without attempting to open it.

Do not claim the whole application stops writing while a dialog is open: previously approved background jobs may continue. The testable guarantee is that describing/copying causes no new operational I/O, job submission or permission grant beyond its explicitly declared control read and user-requested clipboard access.

### 3.3 Required explanation fields

| Field group | Required contents |
| --- | --- |
| Identity | Explanation format, application version/source, action, mode, supported host/shell, draft/current/stale status |
| Intent | Normalized typed arguments; selected plan/revision; complete selection digest; explicit missing inputs |
| Parameter origins | Input/flag, resolved value, default/template value, origin, derivation and consequential rationale |
| Storage roles | Source/archive input, control workspace, scratch, staging, replica/restore/export target, tape device; known volume/backing relationships |
| Effects | Metadata reads, content reads, control writes, scratch writes, payload writes, metadata changes, owned cleanup, irreversible deletion, child execution, device control and tape motion |
| Procedure | Ordered semantic steps, conditional branches, validation, partial outputs, verification and publication conditions |
| Commands | Canonical argv; qualified shell rendering; supported Archivist invocation; actual native subprocess recipes; internal API steps labelled as such |
| Preconditions | Needed capabilities/tools/privileges, live versus cached observations, capacity/name/metadata constraints and blockers |
| Authority | Required workspace/current operation reviews and exact writable scope; no approval/session secrets in display/export |
| Interruption | Pause/cancel boundaries, uncertain outcomes, owned partial retention, next required review and unsupported automatic retries |
| Outcome | What establishes completion; what is deliberately not established by that evidence |
| Provenance/privacy | Source and schema version, observation freshness, local exact versus redacted projection, bounded/truncated status |

Use curated, code-owned explanations with stable reason codes. Do not generate rationales from source-file content or introduce an online/AI dependency. Names and archive text are untrusted display data.

### 3.4 Freshness and approval binding

Material changes invalidate the current review: workspace generation, source/target identity, selected role, plan revision, package closure, codec/preservation choice, scratch, relevant settings, capability/backend choice or executable identity. The backend remains authoritative even if the browser misses invalidation.

Keep material semantics separate from volatile presentation data. Observation timestamps, progress counters and harmless free-space fluctuations should not cause endless approval churn. Recheck actual capacity at execution and refuse when insufficient. Do not indiscriminately add every displayed value to the identity digest.

The explanation digest identifies reviewed content; it is not a secret, a signature, authentication, or proof that a human approved it. A copied/exported review never carries a permanent write grant. Imported Windows plans need fresh Linux observation/rebinding and approval.

## 4. Operation details dialog

### 4.1 Placement and reading order

Use the consistent text **Operation details** beside an explicit action or in the operation form footer. Give the same access to reads, writes, planning, settings and job controls. Do not add a separate button to each checkbox, table cell or background poll; document grouped background access in the service/activity details.

Use one reusable renderer in two clearly distinct modes: an informational mode with no Execute action, and the existing current-approval review mode. Avoid nested dialogs or a second independent approval system.

| Order | Visible content | Design reason |
| --- | --- | --- |
| 1 | Action title, selected scope and draft/current/stale label | Establish exactly what is being explained |
| 2 | Compact effects summary and material blockers/warnings | Make the consequences visible before the procedure or command |
| 3 | Short numbered procedure | Explain the sequence and completion condition in plain language |
| 4 | Supported CLI command with shell label and **Copy command** | Put code immediately after its explanation, as requested |
| 5 | Changed/effective values and concise reasons | Explain which inputs differ from defaults and why they matter |
| 6 | Expandable native-command, identity, evidence and full-target details | Preserve audit depth without overwhelming the normal view |
| Footer | **Copy review summary**, **Close**; separate review/approval controls only in the appropriate mode | Copying must never submit or authorize the operation |

Warnings should be specific. Show irreversible deletion, writable destinations, metadata loss, tape movement or an unknown protection state when relevant. Do not put an unrelated warning wall on an offline catalogue query. An unresolved prerequisite is a blocker or unknown, not a green readiness badge.

### 4.2 Illustrative build view

This is a proposed layout example, not an executed operation and not a ready-to-run command. Names are placeholders.

**Build selected packages** — draft explanation

| Role | Effect |
| --- | --- |
| Selected source observations | Read original file metadata and content; no application write grant |
| Assigned staging directory | Create owned partials, archive packages, manifests and recovery kit; read back before publication |
| Approved control workspace/scratch | Write inventory/job/control evidence and bounded temporary working data |
| Source physical protection | Display observed OS/device protection or unknown; do not infer a hardware lock |

**Procedure:** revalidate identities and complete selection; check capacity and native output primitives after approval; read/build into owned staging; verify the required objects; publish without replacing unrelated output; record the actual result. On interruption, retain explicit owned partial state and require a fresh continuation review.

**CLI template — replace all placeholders; ordinary interactive approval remains required:**

```sh
python3 /PATH/TO/archivist.py --workspace /CONTROL_WORKSPACE \
  build PLAN_ID --output /STAGING/NEW_ARCHIVE_SET
```

The real panel must preserve **every material effective value**, including values that happen to equal today's defaults, either explicitly in argv or through a supported versioned frozen intent/selection receipt. Otherwise a later change of workspace defaults could change the copied operation. If the CLI cannot express the complete resolved GUI intent, label the equivalent incomplete/unavailable instead of claiming exact equivalence. If a large selection needs a receipt file, disclose that prerequisite and the separate approved export; do not silently shorten the selection to the visible page. Do not add `--yes` merely to make a copied command convenient.

### 4.3 Size, keyboard and clipboard behavior

**Design targets, not existing measurements:** common scan/build/verify explanations should fit within a 1366×768 CSS-pixel laptop viewport at 100% zoom with advanced evidence collapsed. Start around 760–840 CSS pixels wide on desktop, with a viewport-bounded maximum height and one main vertical scroll region. Keep title/Close accessible; keep the footer visible only when it does not obscure content or keyboard focus. Expand to a single-column near-full-screen layout at narrow widths.

Do not shrink text, hide material warnings or truncate a command to force a one-screen fit. Longer batch/tape/retention explanations may scroll. Tables/code can have their necessary local horizontal scrolling; ordinary prose and controls must reflow. Use desktop, narrow, 200% zoom and 320-CSS-pixel reflow cases as named acceptance fixtures. W3C guidance supports contained keyboard focus, Escape, focus return and sensible initial focus; reflow has explicit exceptions for content requiring two-dimensional layout. [E3, E4]

Buttons must have explicit non-submit behavior where appropriate. Copy succeeds with a short accessible acknowledgement; denied clipboard access falls back to selectable exact text. There is no “paste and execute” function. Closing or copying cannot start a job. The focus returns to the invoking action, including the fallback dialog implementation.

### 4.4 Three useful copy formats

1. **Copy command:** exact qualified-shell invocation, clearly marked as containing local paths; unresolved or unsupported forms do not get a runnable-copy claim.
2. **Copy review summary:** concise Markdown with procedure, effects, consequential values, limitations and provenance; redacted by default for external discussion.
3. **Copy structured details:** bounded JSON intent/argv/effects for technical review; a redacted version is explicitly non-executable.

A user can explicitly choose a full local-path review when needed. Never include live approval/session/idempotency tokens, credentials, source contents or unrestricted free-text logs. Redaction must cover fields inside commands and explanations, not just a top-level `path`. Preserve stable anonymous role/target identifiers and known source–scratch–destination relationships so the reviewer can still detect overlap or role inversion. Do not automatically message, upload or send the review to another person or service.

## 5. Command correctness and explanations

### 5.1 Supported invocation, native command and internal step are different

The primary runnable representation is the supported Archivist CLI entry point for the same resolved intent. It preserves current reviews, source protection, owned partials, manifests, readback and no-replace publication.

Where Archivist invokes an external utility, show its actual argv, condition, resolved executable/version when observed, relevant cwd and input/output routing. Label descriptor-bound or not-yet-created paths as non-runnable review information. A native fragment alone usually omits the application safeguards and should not be labelled an equivalent standalone archival procedure.

For internal work, say “performed internally by Archivist” and describe the APIs/effects. Do not fabricate `dd`, `cp`, `rsync` or shell TAR pipelines to make every step look like a command. There must be no unrestricted shell executor, `eval`, or execution of displayed text.

### 5.2 Canonical argv and shell renderers

Store executable arguments as arrays. Shell strings are views of those arrays, never the execution authority. Implement and qualify POSIX-shell rendering for Linux, plus PowerShell rendering for the Windows versions actually supported. Do not treat `cmd.exe`, PowerShell 5.1 and PowerShell 7 as interchangeable. Python documents that `shlex.quote` is for Unix shells; Microsoft documents native argument-passing changes in PowerShell. [E1, E2]

Round-trip through real shells into an inert argv-echo fixture, covering spaces, quotes, trailing backslashes, Unicode, UNC paths, `$`, backticks, percent/exclamation/caret, semicolon/ampersand, leading options, empty strings and long values. Reject NUL and unsupported representations. For visually deceptive control/bidirectional characters, display escaped code points and disable runnable copying if exact safe interpretation cannot be guaranteed. Never silently alter the selected path to make it easier to quote.

Offer canonical JSON argv when a shell renderer is unavailable. Show the interpreter/launcher and working-directory requirements. A Linux command shown on Windows is labelled Linux and does not translate the user's paths or guess a tape device.

### 5.3 Parameter-origin table

| Parameter type | Origin to show | Useful explanation |
| --- | --- | --- |
| Source/path/package selection | Explicit user input or frozen recorded selection | Which complete objects are selected, including directory metadata closure |
| Codec and level | User override, workspace default or existing build recipe | Why this codec is selected; tool availability and compatibility consequences |
| Hashing/acquisition | User/default and actual backend | Metadata-only versus content read cost; Everything freshness versus filesystem traversal |
| Preservation profile | Explicit selected profile | What is captured, omitted or unsupported on this host/target |
| Scratch/control storage | Explicit workspace/reader choice | Temporary/control writes, separation and cleanup behavior |
| Capacity and reserve | User input, measured bytes or documented estimate | What is known, what is reserved and why compression savings are not assumed |
| Restore metadata policy | Native, portable or explicit discard | Fidelity, target compatibility and declared loss |
| Target/device | Manual selection plus observed identity | Role and scope; how later identity changes invalidate review |

Show consequential differences first; allow all resolved values to be expanded. Explain actual choices, not a generic essay about every possible alternative. Keep reasons linked to tests/contracts so changes to behavior require updating the corresponding explanation.

## 6. Interface polish based on the released UI

The visual audit used exact 2.4.1 Chromium release captures of Sources, Plan in light/narrow modes, Archive, Jobs, recovery results, build review and transport review. These are real product captures, not a new interactive usability study. Full-page capture/sticky-position artifacts must not be declared live layout defects without reproduction.

| Observed area | Proposed change | Acceptance |
| --- | --- | --- |
| Archive rows show many peer buttons and wrap into extra lines | Keep one primary contextual action and one common secondary action; place less common maintenance/evidence operations in a labelled More menu or selected-item panel | Every existing action remains reachable and keyboard-labelled; no dangerous action becomes the default |
| Sources/Archive optional or empty sections consume prominent space | Compact empty states; collapse optional advanced tools; keep the current task and selected objects near the top | No lost capability or hidden current blocker; fewer tall empty panels |
| Jobs repeat large cards with tiny adjacent state text and much unused width | Compact list columns for action, state, scope, progress and time; expand one selected job's detailed evidence | Status and failure remain visible; live updates do not move focus or discard expansion |
| Form controls share wrapping toolbars with actions | Use consistent field grids and dedicated action rows; align button baselines; let long paths wrap in details rather than stretch controls | Long labels, paths and validation errors do not overlap controls at target viewports |
| Approval dialogs repeat detailed target facts before the procedure | Compact role/effect summary, relevant warnings, procedure and command; expandable full identities and scopes | Every granted target remains reviewable; scope is not omitted or broadened for brevity |
| Many surfaces use similar border/emphasis treatment | Retain theme; use spacing/type tokens and clear primary/secondary/danger hierarchy | Primary action is unambiguous; semantic state uses text as well as color |
| Completed activity bars and record notices can dominate narrow screens | Compact idle/completed summary, expand progress/evidence on demand; preserve active/uncertain controls | Cancellation and uncertainty remain visible and usable; no fixed region obscures focused content |
| Narrow Plan view becomes a long sequence of controls and reports | Use progressive disclosure and selected-item detail; keep essential context and next action together | Reflow works without shrinking text; tables retain accessible headers and scrolling |

Use a small spacing scale (for example 4/8/12/16/24 CSS pixels), shared control heights and stable alignment rules. These are proposed design tokens. Keep meaningful whitespace between groups while reducing empty panels and repeated boilerplate. Retain both light/dark themes; verify normal-text contrast against the 4.5:1 WCAG criterion, with applicable exceptions, rather than assuming existing colors pass everywhere. [E5]

The new detail button should not add a ninth peer button to a crowded row. Integrate it into the common action/form component and show the current selection in its title. Disabled actions should expose their reason and details without enabling execution.

## 7. Protection policy and safety boundaries

### 7.1 Preserve current safeguards

Retain default denial, explicit workspace consent, current operation approval, path/object/storage binding, source/archive-input exclusion, native alias checks, owned partial/probe restrictions, no-replace publication, post-write readback, independent recovery and explicit uncertain outcomes. New details must not become an alternative authorization path. Changing labels or adding a “safe” badge cannot widen a scope.

Test paths reachable from CLI, HTTP, jobs, native metadata, helper scripts and cleanup. A failed validation must occur before the unsafe mutation. A cleanup or progress-observer failure must not replace the primary failure or turn incomplete work into success. Registration, exports, diagnostics output, selection files, imported workspaces, retention and snapshot removal remain real writing operations with their own scope.

### 7.2 Explicit protected-source-media policy

**Proposed stronger policy, not an existing whole-disk guarantee:** distinguish protection of a selected source subtree from protection of its observed source volume and known backing storage.

The review should show each selected source, control workspace, scratch, staging and destination with its known volume identity and any evidenced shared backing/pool relationship. A strict **Preserve source media** policy should:

1. Deny **every writable role** on a designated protected source volume, including workspace, scratch, staging, replica, export, import, restore, transport, snapshot creation/removal and cleanup. The examples are not an allowlist of other permitted writes; unknown new writable roles also fail closed.
2. Deny a known shared physical/backing/pool domain when that would write storage covered by the strict source-media designation.
3. Keep volume identity, physical disk, shared pool, enclosure and HBA separate. Sharing an HBA alone does not prove sharing writable media.
4. Fail closed when the required separation cannot be established. State the missing fact and the supported way to obtain evidence; provide no generic force button or silent downgrade.
5. Retain path/alias guards as an additional protection, including offline lexical roots. A volume policy must not replace fine-grained output grants.
6. Bind policy revision and material observed identity to current review. Remounts, replacements and cross-host imports require current checks.

For a laptop scanning a system volume designated as protected archival source media, the control workspace must be on separate acceptable storage. Otherwise the selected whole-volume promise is incompatible with writing scan evidence to that system volume. Explain this before creating a workspace; do not silently choose a sibling directory.

Creating a native Btrfs snapshot changes filesystem metadata even when the resulting snapshot is read-only. Source-side snapshot creation/removal therefore cannot satisfy strict unchanged-source-media policy and must be refused for a protected source volume. Existing owned-snapshot lifecycle exceptions must not bypass the stronger policy. A snapshot is not an automatic workaround for physical source preservation. [A11]

**Product decision to settle before coding this policy:** how new source assignments designate protected volumes, and how existing workspaces acknowledge/migrate the distinction. Recommended behavior for designated archival originals is strict separation with no inferred exception. Ordinary folder protection must remain accurately labelled. The patch must not claim “protected source disk” until this policy and its native identity tests are implemented. Introducing persistence for the policy must use existing typed settings/evidence where suitable; any required schema migration receives its own reviewed compatibility plan.

This still does not prevent another process, the host OS, a driver or privileged native code from writing. Python states its audit hooks are not a security sandbox. Filesystem mounting itself can have effects: Linux documents ext4 journal replay on a read-only mount and the consistency tradeoff of suppressing replay. Therefore the UI must not offer a generic automatic remount or equate an application grant with hardware protection. [A11, E6, E7]

### 7.3 Effects of reads and native tools

Declare source metadata/payload reads, archive reads, control/scratch writes and device effects independently. Reads can cause host access-time activity on writable mounts; mounting/recovery and tape commands have their own behavior. Tape capture can move the medium, lock/reserve the drive and rewind under reviewed choices; status inspection can consume a recovered-error counter. Source payload “read-only” does not imply a motionless or globally unchanged device. [A11, A12, E8]

Inventory all actual child-launch sites. Where material, declare executable identity/version, argv, cwd, stdin/stdout/stderr routing, output targets and inherited descriptors. Consider a centralized immutable command recipe plus a narrow execution wrapper, but preserve compatible environments and current cancellation semantics. An executable replacement, unknown changed capability or unexpected output target must invalidate the corresponding current review before the child is launched. Document that this guards trusted selected tools; it is not containment of an already malicious host binary.

## 8. Platform, filesystem and handoff plan

The acceptance rule is: **every supported request executes through an evidenced compatible path, and every incompatible/unknown request gives a truthful explanation and safe refusal before unsafe output**. It is not “every filesystem works on every OS.” Archivist uses files exposed by the host driver. Mounted readability, writable archive layout, native metadata preservation and durability are separate capabilities. [A18]

| Platform/storage cell | Existing baseline boundary | 2.4.2 acceptance work |
| --- | --- | --- |
| Linux ext4, XFS, Btrfs, NTFS, FAT32, exFAT | Required owned-image driver workflows | Retain source/staging/copy/restore/read-only/no-replace gates; add effect/preview correspondence and representative failure schedules |
| Linux ext2/ext3/F2FS/JFS | Additional available native cells | Preserve actual format/driver evidence and explicit UNAVAILABLE results; do not infer equivalent coverage from a shared driver name |
| Original HFS on Linux | Narrow read-only logical-source cell | Keep data-fork/legacy-name limits explicit; no native classic-Mac metadata/output claim |
| Native Windows NTFS/exFAT/FAT32 | Windows Server 2022 VHDX evidence | Retain; test actual PowerShell versions, long/UNC/case-sensitive/reparse paths and approved readonly/output behavior |
| User's Windows client laptop | No client-edition result established by Server CI | Run a named ordinary-user smoke/acceptance worksheet on disposable data; record actual Windows build, shell, Python and filesystem |
| Native macOS Intel/Apple silicon | APFS case/encryption and HFS+/HFSX case/journal image variants | Retain case/normalization, shared capacity and metadata-profile gates; verify changed UI/CLI behavior |
| Cross-host archives | Logical data and selected native profiles | Capture trusted fixtures on Linux/Windows/macOS; restore on each target with compatible native or explicit portable policy; verify declared loss/refusal |
| WSL and third-party filesystem drivers | Distinct host/driver path, not native-Windows equivalence | Treat as separately identified and qualified cells; no automatic driver installation, mounting, privilege escalation or claimed generic readonly recipe |
| SMB/NFS/general FUSE/ZFS/ReFS and specialist hosts | Conditional mounted reads or limited observations; no blanket native output qualification | Explain unknowns; add separately scoped fixtures only when available; do not silently promote to qualified support |
| Mounted LTFS | Experimental Linux replica adapter with actual FUSE file-backend software evidence | Preserve role restrictions and finalization/remount/readback lifecycle; do not imply mutable workspace/scratch/staging support |
| Native Linux tape through SAS/FC | Experimental Linux adapter and software/device-model evidence | Preserve read/write/control distinctions and identity/uncertainty guards; require named physical evidence for hardware claims |
| Native Windows/macOS tape | Not implemented | Explain unavailable capability and Linux handoff; show no apparently executable unsupported command |

Microsoft documents that Windows filesystem capabilities differ, including stream support. Its WSL mounting path has separate prerequisites and restrictions; generic `ro`/`rw`/`noatime` options are not accepted through that command's mount-option interface. Do not turn an attractive cross-platform button into unreviewed disk attachment or an unsupported readonly assertion. [E9, E10]

### Golden cross-host corpus

Include ordinary data, empty files/directories, zero-byte and large/boundary-sized metadata declarations, Unicode/normalization variants, case collisions, timestamp/mode differences, Windows ADS and Apple forks, plus supported POSIX attributes. Clearly distinguish synthetic huge-size declarations from actually written large files.

For each source/target/profile cell, assert one of: byte/native-metadata preservation, explicit portable representation, explicit deliberate loss, or safe refusal. Never silently discard metadata to make a green test. Test current and historical standalone readers; preserve old helper bytes. Do not execute untrusted helper content as part of discovery.

### Windows laptop → Linux tower

1. Use explicit control storage and source assignments on the laptop. Show whether a request is cached planning, metadata scanning or content hashing.
2. Export checked observations/plans through the existing approved export workflow. The transfer contains no live approval.
3. On the tower, review the import destination; explicitly observe/rebind the actual source and staging locations. Windows drive letters are not automatically translated into Linux mounts.
4. Recheck complete package selection, native metadata requirements, effective codec/tools and current capacity before building.
5. Build/read back on staging; retain staging. Review the selected tape or mounted LTFS path separately, then copy and verify using the supported adapter.
6. Show what is immediate readback, what is post-remount/reload evidence, and whether independent recovery has actually been demonstrated.

### Physical hardware worksheet

Record Linux distribution/kernel/architecture, HBA model/firmware/driver, SAS/FC transport, tape model/serial/firmware, cartridge identity/type/protection, driver mode/block size/compression settings, explicit device identity and tool versions. Unknown fields remain unknown.

Use explicitly designated sacrificial cartridges and owned staging for write/fault qualification. Separate read-only inspection/capture, initial write/readback, unload/reload with full re-read, and independent-drive recovery. A second drive must actually be tested to claim the last item. Preserve NOT_PERFORMED where equipment is absent. File-backed LTFS and a simulated tape cannot close these physical gates. Do not cut power or reset buses against valuable archival media.

## 9. Adversarial verification programme

The goal is measurable resistance to classes of failure, not a literal claim to test every possible input, scheduling interleaving, driver or hardware fault. Existing targeted regressions and randomized planning cases remain valuable. Add systematic state, parser, fault and command-contract coverage; report what the suite actually exercised.

### 9.1 Threat and failure model

In scope: hostile filenames/archive/catalogue input, malformed API/CLI arguments, stale and replayed requests, confused user selections, resource exhaustion, realistic concurrent modifications, tool failures, process death, partial I/O and recoverable device uncertainty.

Separate assurance boundaries: arbitrary code execution inside the interpreter, a malicious kernel/driver/executable, adversarial administrators and physical media failure are not contained by the current Python guard. New OS isolation or a minimal privileged tape broker would need a separate design and qualification effort.

### 9.2 Test matrix and independent oracle

| ID | Attack or fault family | Required observable result |
| --- | --- | --- |
| T01 | Omitted approval, wrong role/kind, stale digest, changed settings/selection/workspace, forged nested scope, expired operation scope | Approval-required jobs reject missing approval at admission; stale well-formed approval fails before target mutation; no unauthorized execution or false completion; protected/unselected sentinels unchanged |
| T02 | Source/output alias, casefold variant, moved source, hardlink, symlink/junction/reparse, replaced ancestor, bind/mount alias, offline source path reuse | Input exclusion wins; stale path cannot inherit authority; distinct case-sensitive objects remain distinct |
| T03 | `..`, absolute/device/UNC forms, ADS syntax, reserved/trailing-dot names, quotes/metacharacters, Unicode collisions, controls/bidi, extreme path length | Literal accurate rendering or clear refusal; no shell/HTML/terminal injection; no escape from owned output |
| T04 | Description/copy before workspace approval, unknown/offline device, missing tools, unavailable clipboard | No new source/device/probe/process/job/output effect; unresolved facts remain unknown; copy never submits |
| T05 | CLI/GUI/HTTP/queued intent with omitted defaults, false/zero/empty, cwd differences, continued-build recipes and full/partial selections | Equal canonical intent, effect declarations and selected closure; no page-limited command silently narrows work |
| T06 | POSIX/PowerShell rendering with hostile literal arguments and real supported shell versions | Inert echo receives exact argv; unsupported forms cannot be copied as runnable; no extra process or redirection |
| T07 | Untrusted TAR/PAX/ZIP/JSON/SQLite/transport metadata: duplicate names/keys, link/device entries, bad sizes/hashes/features, truncation, decompression bomb | Bounded parsing and memory/disk use; unsafe extraction/publication refused; selected closure and kit seals checked |
| T08 | Full disk/quota/inodes, scratch/FD exhaustion, permission loss, readonly remount, disappearing/replaced medium | Clear failure/waiting/uncertainty; retained owned partial where required; originals unchanged; no generic cleanup |
| T09 | Short read/write or error at each write, flush, close, rename, metadata and cleanup boundary | Correct durable state after fresh-process reopen; no incomplete final publication or false verification; primary error retained |
| T10 | Abrupt process exit at journal, publish, receipt and cleanup boundaries | Restart reconciles exactly the evidenced state; no lost ownership, duplicate logical acceptance or automatic unsafe replay |
| T11 | Two GUI tabs plus CLI, duplicate clicks, delayed/reordered responses, workspace switch, drop after submit, cancellation at each phase | Stable captured intent; no cross-workspace execution; uncertain acknowledgement reconciled rather than resent; focus/state remains usable |
| T12 | Native executable/PATH/capability replacement, hostile/huge output, blocked pipe, nonzero-after-partial, surviving child | Launch rechecks; declared target boundary retained; bounded diagnostics and owned-child handling; no false success |
| T13 | Active SQLite WAL/journal, replaced sidecars, URI-like filenames, immutable-source change, locked/full store | No source sidecar creation or false immutable assumption; correct refusal and primary failure preservation |
| T14 | Tape short write/filemark failure/EOD, lost reservation, reset/position uncertainty, wrong medium, LTFS finalization/reload mismatch | Stop with explicit uncertainty; no automatic erase/append/rewrite/retry; retention eligibility requires actual evidence |
| T15 | API origin/session/workspace checks, malicious displayed names, missing schema/effects, stale explanations, clipboard failure | Authentication and escaping remain; missing contract fails closed; no approving a different displayed operation |
| T16 | Light/dark, narrow/zoom, keyboard/fallback dialogs, long names/errors, live job refresh, forced colors/reduced motion | Readable effects and code; focus retained and returned; no clipped required action, hidden blocker or accidental submit |
| T17 | Native metadata to incompatible targets, source/restore collisions, permissions becoming restrictive before readback | Preservation or explicit chosen loss/refusal; exact output bytes verified before final publication |
| T18 | Retention/snapshot/history cleanup with altered ownership, failed replica evidence, foreign files, partial exported evidence | Only exact reviewed owned objects affected; no original-source deletion; authoritative evidence retained |

### 9.3 Method and campaign budgets

- **Contract completeness:** enumerate the real action registry and lifecycle surfaces in CI. Require a descriptor or explicit internal-only mapping; fail on an undocumented new action/effect.
- **Trace correspondence:** compare normalized intent and semantic effects against execution traces from independent instrumentation. For native tools compare actual argv/cwd/targets. Account for declared conditional branches; do not pretend a forecast is a complete future syscall trace.
- **Generated state tests:** bounded generators for approval lifetime, nested scopes, input changes, submit/timeout/cancel/retry and source replacement. Persist random seed and minimized failure. Existing seeded randomized tests are a starting point, not a comprehensive state model.
- **Grammar-aware fuzzing:** corpora for archive/manifest/transport/name/CLI/API parsing. Retain crashing or invariant-breaking inputs as inert regression fixtures. Cap input size, decompressed bytes, time, process count and scratch consumption.
- **Fault schedule sweeps:** enumerate meaningful durability boundaries and inject each modeled failure, including cleanup failure after a primary error. Test OS error returns and actual process death separately.
- **Targeted mutation testing:** in a disposable source copy, deliberately remove/weaken approval, source separation, no-replace, readback and incomplete-success checks. Each named critical mutation must be detected by a behavioral regression. A surviving mutant is an investigated gap, not hidden in an aggregate score.
- **Independent oracles:** protected-input byte/metadata inventories, unselected sentinels, explicit effect tracing, native API observations, fresh-process reopen and standalone recovery. Do not rely only on the same serializer validating its own output.

**Proposed starting CI budgets, to calibrate from measurements:** PR campaigns up to 5 minutes per selected generated/fuzz target; scheduled campaigns 30–60 minutes per target; release candidate campaigns use the retained seeds/corpus plus the required deterministic fault sweep. Start with a 2 GiB aggregate scratch cap for new parser/state campaigns, with explicit smaller per-case limits. Native filesystem/large-scan gates retain their separately declared existing budgets. These are workload caps, not claims of achieved coverage, expected duration or safe capacity for every host.

Run all destructive fixtures on owned regular-file images or designated test media. The harness must reject arbitrary device arguments, foreign cleanup roots and substituted symlinks. Separate fixture provisioning privileges from ordinary application execution. Record allocated storage and cleanup ownership; cleanup failures fail the gate. Reuse task tooling and delete only owned expendable intermediates after evidence is retained. Do not accumulate full duplicate worktrees or unbounded build/media images.

## 10. Implementation sequence and reviewable changes

All rows below are planned, not completed. Keep focused commits and preserve useful evidence checkpoints. Do not place a release marker in intermediate commits.

| Phase | Concrete work | Main change locations | Exit condition |
| --- | --- | --- | --- |
| 0 — Correct observed drift | Repair F02; centralize new/old helper-capability selection; add emitted-command execution regressions | `review.py`, `archive_html.py`, trusted reader fixtures and review tests | New-reader command works with explicit scratch; old readers retain their own interface; unknown/truncated selections are not called runnable |
| 1 — Establish the contract | Inventory actions/lifecycle surfaces; define effects, typed explanation, canonical intent and parameter origins; settle source-media policy semantics | `operations.py`, `application.py`, `settings.py`, `write_policy.py`, new focused explanation module/spec | Registry completeness and intent/effects unit tests; current approval behavior unchanged |
| 2A — CLI and command representation | Add proposed explain/JSON interface; freeze material values; implement tested POSIX/PowerShell renderers and capability-aware helper commands | `cli.py`, explanation/command builders, subprocess seams | Real shell round trips and CLI/API intent parity; unavailable representations explicit |
| 2B — GUI details and layout | Add one reusable panel, modes, copy functions and invalidation; integrate every operation family; polish action groups, forms and job lists | `web.py`, `static/app.js`, `index.html`, `app.css` | Named browser workflows including no-effect description/copy, fallback dialog and long-path/zoom/error states |
| 2C — Storage-policy and native effects | Implement only the agreed source-volume policy; expose observed protection/separation; audit native recipes and launch rechecks | `write_access.py`, `write_policy.py`, `storage_capabilities.py`, `storage_probe.py`, `native_storage.py`, tooling/codec/Everything/tape boundaries | Known overlap blocks; strict unknowns stay blocked; no driver/remount/elevation workaround; existing source guards pass |
| 3 — Observed evidence and sharing | Link actual execution steps/argv to reviewed intent; bounded redacted review export; Jobs “planned versus observed” display | Jobs/evidence/diagnostics and shared projection modules | No token/path leak in redacted form; exact causal steps and uncertainty recorded without unbounded logs |
| 4 — Adversarial closure | Build fault schedule, state generators, parser corpora, critical mutants and independent oracles | Existing tests plus focused new harnesses | Every declared P0 invariant has passing negative evidence; survivors/gaps resolved or explicitly scoped |
| 5 — Native qualification | Re-run exact-source OS/shell/browser/filesystem/packaging gates; cross-host corpus and client worksheet; physical worksheet only where available | Workflow, qualification scripts, evidence schema | Required software cells pass; skips/unavailable/NOT_PERFORMED accurately retained |
| 6 — Release assembly | Reconcile TODO/ROADMAP/specs/operator guide/tutorial; attach exact-source evidence and tested artifact hashes; intended commit/merge/tag/release | Release tooling and documentation | Final artifacts and receipt agree with the single qualified commit; old releases unchanged |

Phases 2A/2B can run in parallel only after the shared schema/default-resolution contract is fixed. Native effect and policy changes must not be implemented independently with conflicting identities or grants. Avoid spending time polishing screenshots before command/procedure truth is established.

The broad request is more than a cosmetic quick fix. F02 is a small independently valuable correction; full transparency needs the registry/equivalence work. A release may be staged, but it must not claim universal operation coverage until the completeness gate passes. New automatic scheduling, permanent policies authorizing unattended media writes, universal drivers, OS sandboxing, native Windows tape, robotics and new archive formats remain separately scoped work.

## 11. Requirements and release acceptance map

P0 means safety/correctness; P1 means required operator behavior/qualification for the promised feature. A conditional row blocks its associated support claim, not every correctly scoped software release.

| Requirement | Priority | Verifiable acceptance |
| --- | --- | --- |
| N242-001 Helper command correctness | P1 required | Trusted new and historical helper fixtures execute emitted verify/restore argv; scratch and profile flags match capabilities; unknown interfaces are not assumed |
| N242-002 Complete operation inventory | P1 required | Every registered action, GUI action and bootstrap/service/reader surface has an explanation or explicit internal mapping; CI fails when an unclassified action appears |
| N242-003 One resolved intent | P0 | Equivalent CLI/GUI/HTTP/job inputs yield equal canonical arguments, full selection closure, defaults and continuation recipe |
| N242-004 Explicit effects | P0 | All source/control/scratch/output/metadata/cleanup/device effects appear in the contract; unknown effects cannot default to safe/read-only |
| N242-005 Passive description | P0 | Describing/copying does not initialize workspaces, open devices, start tools/probes/jobs or grant authority; any control read is declared |
| N242-006 Correct native/internal representation | P0 | Actual subprocess seams are covered; internal work is labelled; native descriptor templates are not called standalone runnable commands |
| N242-007 Frozen copied meaning | P0 | Every material effective value is explicit or bound to a supported frozen receipt; later default/cwd changes cannot silently change the represented intent |
| N242-008 Shell correctness | P0 | Qualified shell echo fixtures receive the exact intended argv for accepted inputs; unsupported/deceptive forms are safely refused or JSON-only |
| N242-009 Approval unchanged | P0 | Copy/export/description creates no token or grant; no automatic `--yes`, privilege elevation, force remount or device guessing |
| N242-010 Staleness enforced | P0 | Input/settings/selection/workspace/device/tool changes invalidate material review; delayed UI responses cannot re-enable stale execution; backend rechecks remain |
| N242-011 Safe sharing | P0 | Bounded default-redacted output contains no credentials/tokens/source contents/unapproved paths; anonymous target relationships remain reviewable |
| N242-012 Accessible details | P1 required | Keyboard, Escape/focus return, copy failure, fallback modal, zoom/narrow and long-error fixtures work; Copy never submits |
| N242-013 Consistent UI hierarchy | P1 required | Primary/secondary/danger actions, form alignment, compact job/empty states and selected-item detail preserve all existing workflows |
| N242-014 Protection granularity | P0 | UI distinguishes path, volume and independent OS/device protection; no whole-medium claim without an implemented explicit policy and native evidence |
| N242-015 Strict source-media policy | P0 conditional claim | Known protected-volume/backing overlaps refuse; required unknown separation refuses; no implicit policy downgrade; historical-workspace transition is explicit |
| N242-016 Protected data invariants | P0 | Adversarial source/target/alias/descriptor tests leave protected and unselected fixtures unchanged and prevent unauthorized creation/publication |
| N242-017 Failure and restart correctness | P0 | Fault schedules and process-exit tests retain primary error, valid ownership and truthful incomplete state; no automatic uncertain replay |
| N242-018 Generated state/parser coverage | P1 required | Bounded seeded state/grammar campaigns run with recorded corpus/seeds/results and regression retention; no claim of exhaustive coverage |
| N242-019 Critical guard mutations | P1 required | Every selected high-risk mutant is detected or investigated with an explicit resolution; no hidden surviving approval/source/readback mutation |
| N242-020 Actual execution evidence | P1 required | Planned, conditional, executed, skipped and uncertain steps stay distinct; outcome evidence links to the reviewed intent with bounded storage |
| N242-021 Exact native matrix | P1 required | Final source passes existing native Python, browser, filesystem, extension, packaging and evidence gates; previous-version results do not qualify it |
| N242-022 Cross-host preservation | P1 required | Selected Linux/Windows/macOS golden-corpus paths preserve bytes and declared metadata or report explicit policy loss/refusal; old helpers unchanged |
| N242-023 Windows client workflow | P1 conditional claim | Actual named client/laptop report covers ordinary-user scan/plan/details/export with its OS/shell/filesystem versions; Server CI is not substituted |
| N242-024 Physical tape workflow | P1 conditional claim | Actual named HBA/drive/cartridge and reload/readback evidence; independent-drive recovery only where performed; otherwise NOT_PERFORMED |
| N242-025 Performance and boundedness | P1 required | Explanation work is bounded by selected metadata, not source tree size; no surprise hashing/probing; existing scan/queue/evidence limits preserved |
| N242-026 Safe qualification harness | P0 | Explicit owned scratch/images, caps, no arbitrary device arguments, cleanup identity checks and reported leftover resources |
| N242-027 Compatibility | P0 | Python 3.8/SQLite floor and ES5/ES2017 contracts preserved; no undocumented archive/workspace/reader changes; new descriptor version negotiated |
| N242-028 Release truth | P0 | Changelog/tutorial/support matrix match implemented coverage and exact receipt; artifacts hash correctly; prior tags/artifacts remain untouched |

### Release gates to retain

The historical 2.4.1 release workflow produced 19 native reports and four browser paths, plus filesystem, extensions, scaling, packaging and release-evidence checks. Each native report contains 1,177 test records; across the 19 reports there were 21,090 PASS and 1,273 SKIP records, with zero failure/error records. These are repeated native executions of the suite, **not 22,363 unique tests**, and they qualify only `7179d47`. Four browser paths each recorded 59 checks and 33 tutorial captures. [A19, A20]

For 2.4.2, retain the Linux and Windows Python 3.8–3.14 matrix; Intel Mac 3.8/3.12/3.14; Apple silicon 3.12/3.14; Chromium/Firefox/WebKit and Chromium dialog fallback; native image filesystems; Everything, Btrfs and actual LTFS file-backend gates; scaling and isolated distribution/recovery checks. Add new tests to the relevant gates and update evidence schemas where necessary. Counts must come from final reports, not be frozen to the old numbers.

Measure new panel latency, payload size and retained evidence growth using fixed fixtures. Set justified regression budgets after measurement. Rendering a million-item plan must use bounded summaries and complete frozen selection references; it must not serialize every file to open a modal or silently drop undisplayed members. A large-history/explanation test must exercise truncation and disclosure, not just a happy-path empty workspace.

At release assembly, verify exact commit binding, failures/skips, all required gate outcomes, shell/driver versions, seeds/corpus digests, tutorial screenshot provenance, output artifact hashes and cleanup state. Hardware limits remain explicit. Do not convert a failed or unavailable cell to a pass by weakening its assertion or changing its name.

## 12. Future automation: prepare the representation, defer new authority

The explanation/intent format is a useful foundation for future batch automation. In 2.4.2, make it serializable and versioned, with explicit inputs, capabilities, effects, conditions and outcome requirements. Preserve current explicitly invoked unattended semantics; do not silently add automatic approvals to copied commands.

A later automation design needs a separate threat model: exact resource allowlists and lifetimes, schedule ownership, local reobservation, current approvals/policy, per-medium concurrency, bounded retries, stale/changed-plan handling, failure notifications and auditable revocation. A message from another person or an AI review is advice, not local disk-write permission. Imported intent remains untrusted data and cannot supply arbitrary executable commands.

Never automatically replay uncertain tape writes or irreversible retention. Never convert a saved path, media label, old job or reviewed screenshot into a permanent device grant.

## 13. Work actually performed for this plan

- Read Archivist project instructions, current architecture/specifications, backlog/roadmap, relevant adapters/services/guards, qualification configuration and tests at the pinned release commit.
- Checked the local and remote main baseline; the product repository remained clean. No source, version, branch, tag, release or product behavior was changed.
- Inspected the exact action registry and argparse parser without instantiating a workspace; retained the 134-action/71-command inventory.
- Reproduced F02 using parser-only arguments, without archive/source/output access.
- Visually inspected eight selected exact-release Chromium captures, including desktop and narrow Plan layouts. This was screenshot/source review, not a new live browser or assistive-technology study. Other downloaded captures were not used to imply extra visual inspection.
- Read DiskTest's workshop procedure, architecture, settings/policy, support matrix, release UI notes, requirements, builders/execution and tests at its pinned revision. Fourteen selected source/document/test files were checked against their Git blob hashes; the snapshot is approximately 1 MiB.
- Ran the two directly relevant existing DiskTest command-plan/guard regression files on the inspected bytes: **25 tests passed in 0.558 seconds**, Linux/Python 3.12.16, synthetic/mocked operations only. This is not Archivist qualification or physical-device testing.
- Reviewed official Python, Linux, Microsoft and W3C references for command quoting, audit boundaries, filesystem/tape behavior and dialog accessibility.
- Independently reviewed the draft's command/authority design and corrected a material-defaults ambiguity: exact copied intent must freeze relevant defaults, not only explicit overrides. Added relationship-preserving redaction, every-writable-role coverage for protected volumes, explicit snapshot consequences, and a precise distinction between queue admission and execution authority. A second inventory comparison confirmed all 134 action rows and their classifications/mappings.

No complete Archivist suite or new native matrix was rerun during this planning audit. No physical drive, HBA, cartridge or user's source media was accessed. The proposal identifies one reproduced command-interface defect and test/design targets; other adversarial scenarios are not asserted as demonstrated vulnerabilities.

**DiskTest documentation limitation:** its pinned workshop procedure references `COMMAND_PRESERVATION_AUDIT.md`, but that file is absent from the complete inspected tree. The plan relies on available current code/tests/documentation and does not claim that missing audit was read. DiskTest's crosswalk also acknowledges gaps in universal backend/manual/source coverage. [D1, D5]

## 14. Source index

Repository citations are pinned to the inspected revisions so future branch changes do not change what this plan relied on. Official web references were checked on 5 December 2026 AEDT.

### Archivist

- **A1:** [Shared operations specification](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/docs/specs/06-operations.md).
- **A2:** [Application registry and execution boundary](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/application.py).
- **A3:** [CLI parser and adapter](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/cli.py).
- **A4:** [HTTP adapter](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/web.py).
- **A5:** [Plan-review command generation](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/review.py).
- **A6:** [Standalone recovery implementation/parser](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/recovery.py).
- **A7:** [Archive HTML helper capability handling](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/archive_html.py).
- **A8:** [Existing operation descriptors](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/operations.py).
- **A9:** [Typed settings and origin resolution](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/settings.py) and [job intent/path binding](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/jobs.py).
- **A10:** [GUI actions and review](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/static/app.js).
- **A11:** [Write-authority specification](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/docs/specs/22-write-authority.md), [write access guard](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/write_access.py) and [write policy](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/write_policy.py).
- **A12:** [Linux native tape adapter](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/linux_tape.py).
- **A13:** [Tool execution wrapper](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/tooling.py).
- **A14:** [Archive encoder/build](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/artifacts.py).
- **A15:** [Inventory/Everything acquisition](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/inventory.py).
- **A16:** [Compression sampling](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/sampling.py).
- **A17:** [Released exact-source screenshot tutorial](https://github.com/Julesc013/archivist/releases/download/v2.4.1/archivist-2.4.1-tutorial.zip), [GUI structure](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/static/index.html) and [styles](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/source/static/app.css).
- **A18:** [Filesystem support and role matrix](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/docs/guides/filesystem-support.md).
- **A19:** [Qualification scope](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/docs/validation/README.md) and [workflow definition](https://github.com/Julesc013/archivist/blob/7179d47181a04bcb00bf644391ef766bcc74a3d2/.github/workflows/test.yml).
- **A20:** [2.4.1 release receipt](https://github.com/Julesc013/archivist/releases/download/v2.4.1/release-receipt.json), [qualification archive](https://github.com/Julesc013/archivist/releases/download/v2.4.1/qualification-evidence.zip) and [successful release run](https://github.com/Julesc013/archivist/actions/runs/47340991625).
- **A21:** [Regression corpus](https://github.com/Julesc013/archivist/tree/7179d47181a04bcb00bf644391ef766bcc74a3d2/tests), particularly `test_write_access`, `test_write_namespaces`, `test_source_alias_boundaries`, `test_native_write_guards`, `test_independent_write_approvals`, `test_restore_readback`, `test_publication_v2`, `test_restore_names`, `test_transport_reader`, `test_jobs`, `test_linux_tape`, `test_tape_read_only_v241`, `test_analytics_v21`, `test_core`, and the GUI state tests.

### DiskTest

- **D1:** [Workshop procedure](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/docs/WORKSHOP_PROCEDURE.md).
- **D2:** [Architecture](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/docs/ARCHITECTURE.md).
- **D3:** [Pure command builders, review and executor](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/disktest.py).
- **D4:** [Preview/execution and purity tests](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/tests/test_command_plans.py) and [argument/guard regressions](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/tests/test_command_polish_081.py).
- **D5:** [Requirements crosswalk and limits](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/docs/REQUIREMENTS_CROSSWALK.md).
- **D6:** [0.8.5 release UI decisions](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/docs/RELEASE_0.8.5.md) and [settings/policy](https://github.com/Julesc013/disktest/blob/bb5dda89f516231fb27edff3dd56f7c3e63a52c2/docs/SETTINGS_AND_POLICY.md).

### Official technical references

- **E1:** [Python `shlex` and POSIX quoting limits](https://docs.python.org/3.14/library/shlex.html).
- **E2:** [Microsoft PowerShell parsing/native argument passing](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_parsing).
- **E3:** [W3C modal dialog keyboard/focus pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/).
- **E4:** [W3C WCAG 2.2 reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow).
- **E5:** [W3C WCAG minimum text contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum).
- **E6:** [Python audit hook assurance limits](https://docs.python.org/3.14/library/sys.html#sys.addaudithook).
- **E7:** [Linux ext4 mount/journal behavior](https://docs.kernel.org/admin-guide/ext4.html).
- **E8:** [Linux SCSI tape driver](https://docs.kernel.org/scsi/st.html).
- **E9:** [Microsoft filesystem feature comparison](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison).
- **E10:** [Microsoft WSL disk mounting boundaries](https://learn.microsoft.com/en-us/windows/wsl/wsl2-mount-disk).
- **E11:** [SQLite URI and immutable-file semantics](https://www.sqlite.org/uri.html).

## Appendix A — exact baseline operation inventory

The following inventory was obtained from safe registry/parser inspection of the pinned Archivist source without creating an Application/workspace. “Read” and “Write” below are **existing dispatcher classifications**, not complete physical effects. Each actual operation will need the richer description above. Preflight names link an operation to its current approval path; a dash means no separate media preflight in this table, not permission to write without workspace consent.

| Action | Current class | Heavy read | Separate preflight |
| --- | --- | --- | --- |
| `allocate` | Read | Yes | — |
| `artifact_locations` | Read | — | — |
| `batch` | Read | — | — |
| `batch_cancel` | Write | — | — |
| `batch_copy` | Write | — | `preflight_batch_copy` |
| `batch_history` | Read | — | — |
| `batch_plan` | Read | Yes | — |
| `batches` | Read | — | — |
| `bind` | Write | — | — |
| `browse` | Read | — | — |
| `build` | Write | — | `preflight_build` |
| `build_resume` | Read | — | — |
| `builds` | Read | — | — |
| `calibrate` | Write | — | — |
| `catalogue` | Read | — | — |
| `catalogue_adopt` | Write | — | — |
| `catalogue_packages` | Read | — | — |
| `catalogues` | Read | — | — |
| `collection_allocate` | Read | Yes | — |
| `collection_restore` | Write | — | `preflight_collection_restore` |
| `copy` | Write | — | `preflight_copy` |
| `destination` | Write | — | `preflight_destination` |
| `destination_repair` | Write | — | `preflight_destination_repair` |
| `destinations` | Read | — | — |
| `diagnostics_report` | Read | — | — |
| `doctor` | Read | — | — |
| `drive_health` | Write | — | — |
| `duplicates` | Read | Yes | — |
| `estimates` | Read | Yes | — |
| `export` | Write | — | `preflight_export` |
| `export_diagnostics` | Write | — | `preflight_export_diagnostics` |
| `export_inventory` | Write | — | `preflight_export_inventory` |
| `export_review` | Write | — | `preflight_export_review` |
| `filesystem_snapshots` | Read | — | — |
| `freeze_allocation` | Write | — | — |
| `history` | Read | — | — |
| `history_compact` | Write | — | `preflight_history_compact` |
| `history_inspect` | Read | Yes | — |
| `history_review` | Read | Yes | — |
| `import` | Write | — | `preflight_import` |
| `import_efu` | Write | — | — |
| `issues` | Read | — | — |
| `job` | Read | — | — |
| `job_cancel` | Write/control | — | — |
| `job_events` | Read | — | — |
| `job_lookup` | Read | — | — |
| `job_pause` | Write/control | — | — |
| `job_reconcile` | Read | — | — |
| `job_resume` | Write/control | — | — |
| `job_submit` | Write/control | — | — |
| `jobs` | Read | — | — |
| `media_compatibility` | Read | — | — |
| `media_profiles` | Read | — | — |
| `members` | Read | — | — |
| `migrate` | Write | — | — |
| `operations` | Read | — | — |
| `package` | Read | — | — |
| `package_selection` | Read | Yes | — |
| `packages` | Read | — | — |
| `plan` | Write | — | — |
| `plan_diff` | Read | — | — |
| `plan_review` | Read | Yes | — |
| `plans` | Read | — | — |
| `preferences` | Read | — | — |
| `preflight_batch_copy` | Read | Yes | — |
| `preflight_build` | Read | — | — |
| `preflight_collection_restore` | Read | — | — |
| `preflight_copy` | Read | — | — |
| `preflight_destination` | Read | — | — |
| `preflight_destination_repair` | Read | — | — |
| `preflight_export` | Read | — | — |
| `preflight_export_diagnostics` | Read | — | — |
| `preflight_export_inventory` | Read | — | — |
| `preflight_export_review` | Read | — | — |
| `preflight_history_compact` | Read | Yes | — |
| `preflight_import` | Read | — | — |
| `preflight_rebase_rebind` | Read | — | — |
| `preflight_rebind_build` | Read | — | — |
| `preflight_replica_finalize` | Read | — | — |
| `preflight_replica_verify` | Read | — | — |
| `preflight_restore` | Read | — | — |
| `preflight_snapshot_create` | Read | — | — |
| `preflight_snapshot_remove` | Read | — | — |
| `preflight_staging_build` | Read | Yes | — |
| `preflight_staging_retire` | Read | Yes | — |
| `preflight_tape_capture` | Read | Yes | — |
| `preflight_tape_write` | Read | Yes | — |
| `preflight_transport_read` | Read | Yes | — |
| `preflight_transport_write` | Read | Yes | — |
| `rebase_rebind` | Write | — | `preflight_rebase_rebind` |
| `rebind_build` | Write | — | `preflight_rebind_build` |
| `recovery_find` | Read | Yes | — |
| `register_artifacts` | Write | — | — |
| `replica_detached` | Write | — | — |
| `replica_finalize` | Write | — | `preflight_replica_finalize` |
| `replica_history` | Read | — | — |
| `replica_verify` | Write | — | `preflight_replica_verify` |
| `replicas` | Read | — | — |
| `restore` | Write | — | `preflight_restore` |
| `revert` | Write | — | — |
| `revise` | Write | — | — |
| `sample` | Write | — | — |
| `scan` | Write | — | — |
| `scan_diff` | Read | Yes | — |
| `scans` | Read | — | — |
| `set_preferences` | Write | — | — |
| `settings` | Read | — | — |
| `settings_check` | Read | — | — |
| `settings_reset` | Write | — | — |
| `settings_resolve` | Read | — | — |
| `settings_schema` | Read | — | — |
| `settings_update` | Write | — | — |
| `snapshot_create` | Write | — | `preflight_snapshot_create` |
| `snapshot_remove` | Write | — | `preflight_snapshot_remove` |
| `sources` | Read | — | — |
| `staging_allocate` | Read | Yes | — |
| `staging_build` | Write | — | `preflight_staging_build` |
| `staging_pool_save` | Write | — | — |
| `staging_pools` | Read | — | — |
| `staging_release` | Write | — | — |
| `staging_reservations` | Read | — | — |
| `staging_retire` | Write | — | `preflight_staging_retire` |
| `status` | Read | — | — |
| `storage_inspect` | Read | — | — |
| `tape_capture` | Write | — | `preflight_tape_capture` |
| `tape_inspect` | Read | Yes | — |
| `tape_write` | Write | — | `preflight_tape_write` |
| `transport_inspect` | Read | Yes | — |
| `transport_read` | Write | — | `preflight_transport_read` |
| `transport_write` | Write | — | `preflight_transport_write` |
| `types` | Read | — | — |
| `verify` | Write | — | — |
| `volume_history` | Read | — | — |
| `volumes` | Read | — | — |

### Top-level CLI commands (71)

`operations`, `history`, `settings`, `scan`, `import-efu`, `list`, `browse`, `types`, `scan-diff`, `issues`, `plan`, `packages`, `package-selection`, `members`, `edit`, `allocate`, `batch`, `catalogue`, `artifact-locations`, `register-artifacts`, `allocate-collection`, `diff`, `revert`, `find`, `build`, `dest`, `dest-repair`, `copy`, `verify`, `restore`, `collection-restore`, `verify-replica`, `finalize-replica`, `replica-detached`, `volume-history`, `replica-history`, `bind`, `sample`, `review`, `estimates`, `duplicates`, `calibrate`, `health`, `snapshot-create`, `snapshot-list`, `snapshot-remove`, `export`, `export-inventory`, `import`, `migrate-v13`, `transport-plan`, `transport-write`, `transport-inspect`, `transport-read`, `tape-inspect`, `tape-write`, `tape-capture`, `media-compatibility`, `doctor`, `diagnostics`, `inspect-storage`, `media-profiles`, `build-resume`, `build-rebind`, `build-rebind-recover`, `status`, `staging-retire`, `staging`, `jobs`, `gui`, `shell`

### Nested CLI command families

| Family | Subcommands |
| --- | --- |
| `history` | `review`, `compact`, `inspect` |
| `settings` | `show`, `schema`, `set`, `reset`, `check` |
| `batch` | `plan`, `review`, `copy`, `list`, `show`, `history`, `cancel` |
| `catalogue` | `adopt`, `list`, `show`, `packages` |
| `staging` | `list`, `save`, `reservations`, `release`, `allocate`, `build` |
| `jobs` | `list`, `show`, `follow`, `cancel`, `pause`, `resume`, `retry`, `reconcile`, `events`, `submit`, `run` |

### Lifecycle surfaces beyond the action sets

Workspace permission review/acceptance and switching; GUI service start/stop; first-open schema backup/migration; launcher/help/version paths; current and historical standalone RESTORE, READ_TAPE and READ_NATIVE_TAPE helpers; explicitly grouped background polling and control bookkeeping. These need separate description coverage and do not disappear because they are outside the 134-entry set.

## Appendix B — named visual evidence inspected

The reviewed exact-release Chromium captures are `tutorial-03-sources.png`, `plan-light.png`, `plan-mobile.png`, `tutorial-05-archive.png`, `tutorial-08-build-review.png`, `tutorial-02-jobs.png`, `tutorial-06-recover.png`, and `tutorial-19-transport-review.png`. Their enclosing release evidence binds them to the audited commit. The narrow Plan captures show responsive wrapping; the review-dialog captures show the currently visible scroll viewport. Neither demonstrates that every action or scroll position was manually exercised in this audit.

The design recommendations are observational inferences from these captures and the inspected HTML/CSS/action code. Confirm live geometry, keyboard order, loading/error states and perceived task flow during implementation acceptance. Do not treat a stitched full-page screenshot's sticky-bar position as a proven live-position bug.
