# Archivist 3.0 — interface and workflow design

> **Current sequencing superseded, 6 December 2026:** the owner now prioritizes
> compatible Archivist 2 stabilization and useful feature delivery, with breaking
> 3.0 implementation deferred. The [current 2.x plan](../2.4/compatible-2x-delivery-plan.md)
> and [active backlog](../2.4/compatible-2x-backlog.csv) govern work now; the
> [69-parent map](../2.4/compatible-2x-trace.csv) retains this dossier's requirements.
> Final-2.4.3, default-skip-2.5 and zero-retained-artifact assumptions below record
> the earlier design checkpoint, not current release instructions. Reassess future
> retirement against the real archives created during 2.x use. Technical 3.0
> proposals and historical evidence remain available; no runtime change is implied.

**Status:** proposed design and acceptance specification, 6 December 2026 (Australia/Melbourne). This document describes work to implement, not capabilities already delivered. It accompanies an original [interactive interface concept](Interface-Concept.html), an exportable [SVG workbench drawing](Interface-Workbench.svg), and its [PNG rendering](Interface-Workbench.png). Every name, filename, capacity, date and job in these artifacts is synthetic. The drawing is not a captured application screenshot.

**Decision:** organise Archivist around the operator's work: identify a source, record what is there, select related material, build and verify an archive, place independently recorded copies, and recover selected material when needed. Keep one local project and several concurrent tasks. Make the important object and next decision visible; place evidence behind a deliberate expansion without suppressing a blocker or material effect.

**Release scope:** 2.4.3 finishes bounded polish and fixes for Archivist 2. The substantial navigation, state model, commands, package format integration and component restructure belong to 3.0. An optional 2.5 bridge must have a specific useful purpose; this design does not require one. Backwards compatibility is not a reason to retain confusing presentation or duplicate APIs.

## 1. What this proposal is grounded in

The inspected source baseline was `ca57919a299b042419be5eff05f89d0bdeffba37`, with released 2.4.2 source at `051f6ec3b4cf738ec5fd7f995eed36ae108b5663`. The review included `source/static/index.html`, existing release screenshots, and these repository records:

- `docs/plans/2.3/ux-scanning-audit.md`: source acquisition, repeated registrations, preferences, provenance, progress and frontend concerns at its older baseline.
- `docs/plans/2.4/ux-progress-performance-audit.md`: earlier progress, cancellation, liveness, focus and bounded-history findings, including their reproduction limits.
- `docs/plans/2.4/operation-transparency-2.4.2.md`: common intent, procedure, effects, command equivalents, storage roles, exact options, shell correctness and readable review.
- `docs/guides/operation-details.md`, `docs/validation/2.4-gui-contract.md` and the current release evidence distinguish requirements from completed qualification.

**Observed visual facts:** the released Plan screenshot places substantial reports and estimates before the package decision. Jobs presents repeated identifiers, event/checkpoint information and large historical entries. These are useful facts presented at the wrong visual priority for a frequent task. The current application already contains important safety, recovery and operation-transparency concepts; removing those concepts would be a regression. The design changes their hierarchy and integration.

**Historical findings are not automatically current defects.** The older audits describe problems at older commits. This proposal carries their acceptance intent forward, and does not claim that every described bug remains in 2.4.2. Screenshot inspection also does not establish keyboard behaviour, screen-reader support, response time, correctness under a million records or safety on physical tape.

**Inference from the owner's requirements:** the main need is a workshop tool for mixed old and current storage, uncertain availability, finite staging, deliberate packaging, offline finding and trustworthy recovery. A decorative health dashboard is a poor default for that work. The operator needs to know what the application knows, what it will actually do, and what must be connected next.

## 2. Design principles with practical consequences

1. **Use the task as the page title.** “Create archive”, “Find & restore”, “Verify Photo archive 2023”, and “Attach Vault disk 02” are clearer than a wall of subsystem names. Internal identifiers remain searchable and selectable in details.
2. **Keep identity, availability, authority and evidence separate.** A label is not identity; a connected path is not permission; a previous check is not current readability. Every view uses the same distinctions.
3. **Prioritise the next decision.** Put a package list before its statistical appendix; put required media before a waiting job's log; put selected content and output before native subprocess detail.
4. **Keep expert information exact.** Progressive detail reduces initial clutter, not fidelity. A full intent, effective settings, original names, native metadata coverage, command arguments and observed receipts remain reachable.
5. **Never invent a reassuring status.** Use “Not checked”, “Observed on…”, “Offline”, “Incomplete”, “Unsupported here”, or “Needs media” when those are the facts. A single green “Healthy” badge cannot represent the archive's different claims.
6. **Preserve operator context.** Polling must not replace the focused control, erase selection, collapse a disclosure, reset a filter or jump the scroll position. A task may continue while the operator inspects something else.
7. **Make the ordinary flow direct.** Choose sources, inspect groups, review, run. Use extra confirmation for a new consequential decision, not every navigation event. Passive inspection must not quietly enqueue a job or perform a full read.
8. **Keep the application local and understandable.** The interface and CLI share a typed application service. The GUI does not execute a displayed shell command. Optional capabilities do not create mandatory configuration for ordinary disk workflows.

## 3. Vocabulary and visible objects

These names are a proposed product vocabulary. Freeze them alongside the data model before implementing the new screens.

| Term | Meaning shown to the operator | What it must not imply |
| --- | --- | --- |
| Project | Local working collection of source records, plans, search data, settings and job history | Required to recover a sealed archive |
| Source | A named origin and its identity evidence; a disk, chosen folder, image or supported acquisition source | A path that will remain valid forever |
| Observation | Recorded scan of a source scope at a stated time with coverage and provenance | A coherent filesystem snapshot unless actually acquired as one |
| Plan | Editable selection and grouping policy with immutable revisions | A completed archive or current source contents |
| Package | A related subset of files and required metadata chosen for bounded encoding/recovery | A physical cartridge or complete copy |
| Archive | A sealed, independently interpretable record of content and metadata | Every declared object is presently accessible or verified |
| Copy | A recorded placement of archive objects on media, with its own evidence | A byte-identical and verified copy merely because a path exists |
| Medium | A disk, cartridge or supported storage target with observed identity | Its label, mount point or capacity is authoritative |
| Job / attempt | Durable task intent / a particular execution of it | Closing a page stops a worker, or retrying grants permission |
| Check / verification | A named scope and method, result and timestamp | Universal integrity, physical unload/reload, or future readability |

Use “snapshot” only for a real filesystem snapshot or a clearly identified third-party concept. Use “volume” when referring to an actual filesystem volume or a format-defined volume; do not reuse it for a package, disk, archive and cartridge. Prefer `intent.py`, `effects.py`, `commands.py` and `review.py` for focused implementation responsibilities over a new catch-all file with a long explanatory name. Naming changes follow boundaries; shortening a monolithic module alone would not fix it.

## 4. Information architecture

The five primary task areas are **Archiving, Find & restore, Media, Jobs and Settings**. **Sources** is supporting acquisition navigation within archiving, exposed as a separate visible destination because the operator repeatedly reconnects and rescans media. The six visible destinations in the concept therefore do not create six independent workflows.

The project header is stable. Its normal state shows the project name and local control location, with a compact current-job count. Project switching is explicit. The single-project first run has no enterprise workspace picker or account setup. Multiple projects can be added later through the header without changing the task model.

| Visible destination | First screen | Secondary surfaces | Primary action |
| --- | --- | --- | --- |
| Archives | Drafts and sealed archives in a compact list | Archive files, packages, copies, checks, recovery instructions | Create archive |
| Find & restore | Search and browse recorded files across archives | Versions, exact file evidence, restore selection, required media | Review restore |
| Sources | Named sources, availability, last observation and coverage | Source tree, observations, changes, errors, acquisition options | Scan selected source |
| Media | Known and currently observed media, roles and pending work | Identity, contents, capacity, verification history, attachment review | Review attachment |
| Jobs | Needs attention and active tasks, then recent history | Intent, attempts, progress, events and result receipt | Resolve the selected job's next step |
| Settings | Appearance, task defaults, storage roles and optional tools | Effective value origins, support report, capability diagnostics | Save the edited section |

Do not create equal top-level navigation items for every CLI command. “Calibration”, “Registry repair”, “Staging retirement”, “Progress maintenance” and adapter diagnostics belong in the relevant object detail or maintenance section. They remain discoverable through help and search. A file search is a real recovery entry point, not an advanced diagnostic attached to an archive row.

Within Create archive, show the sequence **Sources → Packages → Review → Build & verify → Copies**. It is a task outline, not a forced modal wizard: return to earlier choices, preserve drafts, and create a new revision when a material input changes. Building selected available packages does not remove deferred offline packages from the plan.

## 5. First run and storage-role onboarding

First run has two entry points: **Create an archive** and **Recover an existing archive**. Recovery must not require creating source scans, configuring a build workflow or possessing the old project database.

For new archival work:

1. Name the project and choose its local control directory. Explain that this stores working records and jobs; it is not the archive payload. Validate the location and show effects before creation.
2. Add a source with a readable label and chosen path/device. Display current mounted-volume/backing evidence when available. Explain the difference between application source protection, OS read-only state, and hardware write protection. “Unknown” is valid and must stay visible.
3. Choose acquisition scope. Default to ordinary filesystem traversal on supported hosts. An indexed provider such as Everything is an explicit option with its provenance and coverage limits. Content hashing is a named additional read, not hidden inside a lightweight inventory request.
4. Add staging/output and explicit scratch when required. A role diagram is unnecessary for the ordinary case: a table with **Read source / Write archive / Write control and scratch** is clearer. Expose same-backing conflicts, shared capacity and unresolved identities before the task is executable.
5. Review the source scan or import. The application may remember harmless presentation choices, but a prior grant does not authorise arbitrary future writes or newly attached devices.

Do not force tape, compression calibration, encryption, replica counts, retention or advanced adapters into this first pass. Explain each only when selected. For recovery, start from a sealed archive or portable catalogue, show passive format/scope inspection, then separately review local index creation or extraction. Never execute an untrusted helper merely to learn what the archive contains.

## 6. Sources: browse what was observed, then decide what to preserve

### Source list and detail

Each source row shows a name, present availability, last complete observation time, coverage summary and protection level. The detail contains the exact selected path, native identifier evidence, filesystem/driver/host, read-only observations, aliases, timestamp and uncertainty. A disconnected source retains its recorded tree. A newly observed path does not silently replace a recorded identity; ambiguous clones are shown as a conflict.

Rescan means a new observation of the same source registration. It does not create a duplicate source by default or mutate an old plan. An observation comparison reports added, removed and changed entries relative to the chosen baseline. Reused evidence is labelled with the mechanism and freshness; metadata similarity alone is not proof that content is unchanged.

The file browser supports a tree and a bounded list with name, type, logical size, modified time and coverage status. Filters for excluded, unreadable and unsupported entries are first-class. Long paths wrap in detail and have an exact-text action; table truncation is a view choice, never a change to the stored name. Raw/non-Unicode names, alternate streams, resource forks, links, sparse files and unusual metadata get a faithful technical view plus a plain-language consequence for the chosen archive policy.

### Acquisition and preservation decisions

Show acquisition mode, traversal boundary, link policy, exclusions, content-read mode and preservation profile as grouped controls. Every control has a visible label; help text describes the effect of that choice. Keep provider-specific fields inside the selected provider section. Show effective defaults and origins on demand, plus a visible marker when the current task differs from defaults.

A scan with errors is “Completed with omissions” or “Incomplete”, with included/excluded/error counts. Do not equate a process exit of zero with full source coverage. A build based on partial evidence explicitly carries those limits into review and archive provenance.

## 7. Archive workbench

### 7.1 Default composition

The original design uses a quiet left navigation, a compact project header, and a task workbench with one main list and one selected-object inspector. At laptop widths the inspector moves below the list. At wide widths it does not stretch the text into unreadably long lines.

The top of a draft shows name, revision, save state and the primary action. Source summaries establish what the packages depend on. The package table then receives the largest area. The inspector explains the selected package's grouping, preservation, encoding and evidence. Capacity and the build-selection summary sit close to Review. Detailed estimate reports, all object IDs and benchmark evidence are available without dominating the task.

### 7.2 Package list and grouping

The default columns are selection, readable package/folder name, file count, logical bytes, encoding and source availability. Selecting a name changes the inspector; toggling its checkbox changes the build selection. These are separate actions and separate accessible names.

The grouping policy should preserve related folder structure, combine small folders within an explicitly selected ancestor, respect target/hard sizes, and expose an oversized individual file decision. Show “Why this group” based on the actual planner decision. A file's required directory/native-metadata closure is part of selection, not hidden work omitted from totals. The user can rename, split, combine or move package membership through a keyboard-operable editor with a before/after preview; drag-and-drop can be an additional convenience.

Changes produce a plan revision. Running jobs retain their original selection and resolved values. Revision conflicts need a diff and reload/merge choice; no silent last-write-wins overwrite. If the UI is filtered or paginated, selection explicitly says **This page**, **All matching results**, or **These N selected objects**. Invisible results are never silently selected or omitted from a requested complete selection.

### 7.3 Size and encoding

Always distinguish logical bytes, conservative space bound, predicted encoded size, actual encoded size, filesystem free space and budget after reserve. Display one chosen human unit per table, with exact integer bytes in details. Binary units use KiB/MiB/GiB; decimal units use kB/MB/GB. Do not place duplicate binary and decimal numbers in every cell.

A compression estimate names its sample/method and uncertainty. It does not manufacture a capacity guarantee. Use a neutral capacity bar with a readable text equation. For the synthetic concept, 712 GB free minus 50 GB reserve gives 662 GB; selected logical size is 118.2 GB with a conservative example bound of 118.9 GB. Those figures are illustrative, not a measured policy or universal TAR overhead formula.

Offer the supported encoding profiles with a one-line consequence: portability, decoder availability, CPU/memory cost, independent recovery and likely benefit. “Plain TAR”, “Gzip” and “Zstandard” are more helpful than displaying only internal format IDs. The archive-format specification decides their exact framing, canonical metadata and reader requirements. The UI cannot declare a codec universally optimal from file extensions alone; a suggested profile must be explainable and overridable within supported constraints.

### 7.4 Archive after build

A sealed archive opens on a useful overview: content scope, build result, manifest identity, recorded omissions, available copies, latest scoped checks and direct actions **Browse files**, **Verify**, **Make a copy**, **Restore**. Internal package IDs move to a package detail table. A completed build with a failed verification is visibly distinct from a fully checked publication.

Copies are listed by medium, object coverage, current availability, latest verification method/result/date and any missing portions. “Two copies” is not a sufficient protection claim. Two directories on one observed device cannot be presented as independent media merely because their labels differ. Unknown backing relationships remain unknown.

Retiring staging is a separate, reviewed action. Show the exact owned paths eligible for removal and the qualifying retained-copy evidence. Never hide a deletion inside “Finish”, “Clean up” or “Archive complete”. Evidence/history maintenance is also scoped and separate from archive payload deletion.

## 8. Find, restore and media handling

### 8.1 Offline finding

Search accepts a name or original path, with optional archive, source, time, type, size and availability filters. Text matching rules are documented; exact-match and case-sensitive modes are available without requiring an operator to learn a query language. Browse by archive/source/date remains an equal alternative.

Each result shows original name/path, content size, archive/version, current copy availability, and historical check evidence. Same-path different-content versions stay distinct. Result ranking may prefer currently available verified copies, but never merge versions or silently choose a different revision. Catalogued does not mean present; present does not mean verified.

A restore basket persists across searches and filters. It shows selected files/folders, closure, exact versions, total logical bytes and the necessary media. A user can remove a selection without losing search context. Duplicate path collisions from multiple archives are resolved before writing.

### 8.2 Restore review

Choose a new output directory and explicit scratch. Preview the destination tree, no-replace policy, supported native fidelity and any deliberate portable representation. Show case collisions, illegal target names, normalization conflicts, missing data, unsupported metadata and insufficient capacity together in a bounded issues list with per-item detail. “Restore anyway” cannot silently discard material; an accepted loss policy names what will change and records it.

The review connects selected file identity to required archive objects and media. It explains verification before final publication. Lost local state is a normal recovery case: sealed archive metadata and independently documented tools must be sufficient for supported recovery. The friendly UI may orchestrate this, but must not be the only interpreter of a format.

### 8.3 Waiting for media

The job says exactly what is needed: **Attach Vault disk 02, label V02, to recover these 3 files**. Show alternate known copies when they are acceptable. Include approximate work remaining only when the needed objects and credible measurements support it. No spinning progress indicator implies reading while waiting.

An attachment flow compares expected media identity with current observations. Results are match, changed attachment, possible clone, unknown, or mismatch. The operator can inspect evidence and select an alternative; merely dismissing a warning cannot turn the wrong medium into the expected one. Any changed write target or resumed write requires a valid current review for the actual effects.

Tape tasks show the current cartridge, next requested cartridge, useful object order, checkpoint, and the next action. Request media at the point needed, grouping reads to reduce unnecessary swaps where the format permits. A request must remain visible in Jobs after navigating away; no compulsory desktop notification permission.

### 8.4 Verification and qualification language

Keep separate records for manifest checks, encoded-object hashes, decoded-content readback, restore verification, independent reader use, and physical unload/reload where applicable. Each has scope, outcome, time and environment. A green “Readback passed · 28 Nov 2026” in a historical receipt is valid; a green “Safe” claim on an offline disk is not.

Media detail includes label, observed identity, role, availability, capacity evidence timestamp, contents, jobs and checks. A declared LTO model is not evidence of useful capacity or a qualified adapter. Physical qualification reports identify the host/driver/HBA/drive/firmware/cartridge path; file-backed tests are labelled separately.

## 9. Jobs, progress and interruption

### Job state contract

The frontend renders backend state; it does not infer task completion from a stopped spinner, closed connection or local timer.

| State | Primary visible message | Available operator action | Evidence retained |
| --- | --- | --- | --- |
| Draft | Inputs need review | Edit / Review | Draft and revision |
| Reviewed | Scope and targets checked at a stated time | Start while valid / Change inputs | Reviewed facts and validity |
| Queued | Waiting for worker or required resource | Inspect / Cancel queued task | Frozen intent |
| Checking | Validating current inputs and targets | Request cancellation | Observed checks |
| Running | Current phase and actual work unit | Pause if supported / Cancel | Attempt, heartbeat, progress, events |
| Needs media | Named medium and why it is needed | Attach / Select valid alternate / Cancel | Required objects and checkpoint |
| Needs decision | Specific conflict or unsupported choice | Resolve / Inspect / Cancel | Conflict facts and choices |
| Pausing | Stopping at a supported checkpoint | Inspect | Pause request and worker response |
| Paused | Work is durably checkpointed | Review continuation / Cancel | Continuation recipe |
| Cancelling | Stop requested; current boundary named | Inspect | Request/acknowledgement timestamps |
| Cancelled | Attempt stopped; partial output disposition stated | Inspect / Review new attempt | Owned partials and completed objects |
| Interrupted | Worker exit or lost execution lease | Inspect / Review recovery | Last durable checkpoint; uncertain work |
| Failed | Concrete error, affected scope and safe next step | Inspect / Review retry | Error and partial outcomes |
| Completed with issues | Requested scope not fully achieved | Inspect omissions / Plan repair | Successes and failures separately |
| Completed | Named completion contract satisfied | View result / Next task | Observed receipt |

“Connection lost” is a UI connectivity state, independent of the worker state. Show the age of the last observed update; reconnect without duplicate execution. A cancellation request is not immediate cancellation. Unsupported pause is absent or disabled with a reason; do not pretend a killed process is a safe pause.

### Progress presentation

Show current phase, processed/total bytes or items when the denominator is known, elapsed active time and a credible rate. Enumerating an unknown tree can show discovered counts and activity without a fabricated percentage. During a long file hash/read, show byte progress within that file. Use a bounded estimate range for remaining duration only when stable observations justify it; otherwise say “Estimating”. Waiting time and active work time are distinct.

The current-work area is independent of paginated history. Each compact history row names the task, object, outcome, timestamp and useful summary. Selecting it opens one inspector. Attempt IDs, raw events, subprocess output and checkpoints are not repeated in every row. Large logs load bounded pages and allow filtering/download; auto-follow is optional and stops when the user scrolls back.

## 10. Review, command parity and effect transparency

### Two layers, one underlying contract

The primary review answers: **What content? Which read source? Which output? What control/scratch writes? What important limits? What happens next?** A concise ordered procedure sits under the role table. The call to action states the operation, such as “Build 3 packages”, rather than “OK”.

“Command & exact intent” exposes the supported CLI equivalent, resolved values/origins, canonical identity references, exact argv of real subprocesses, internal work, review freshness and expected evidence. Do not make technical detail a gate through which every novice must scroll. Material blockers and changed effects stay in the primary layer.

Proposed command families include `archivist archive build`, `archivist find files`, `archivist restore`, and a complete intent-file entry point `archivist run --intent FILE`. These are 3.0 proposals; the concept does not claim they exist in Archivist 2. The final CLI specification must settle exact options and naming.

A copied command preserves the complete resolved operation, including values equal to today's defaults and selections larger than the visible page. A frozen intent file is useful when argv would become incomplete or unwieldy. Display its prerequisite and the export action; never imply an illustrative JSON blob is an accepted production schema. Redacted intent is explanatory and non-executable. A command does not carry approval tokens or authorise another host.

Native commands are shown only where the implementation really uses them. Describe internal Python/SQLite/TAR operations as internal operations. Never invent `dd`, `cp`, `rsync` or shell pipelines to make every procedure appear executable. A resolved argv and a human shell rendering are different representations; shell round-trip qualification is required for supported shells.

### Review invalidation

Material selection/revision changes, source or target identity changes, changed effects, changed preservation policy, changed tool capability, or stale required observations invalidate the affected review. Show a concise diff and why re-review is required. Switching theme or opening a log does not invalidate a review. Remembering the user's task intent reduces repeated entry but does not convert a past permission into an unlimited grant.

A review's labels must distinguish passive explanation, current observed checks, granted scope and actual execution. Details/copy/close never submit. The production copy action reports clipboard success or provides selectable text; it cannot claim success before the actual action succeeds. Exported support summaries redact secrets and local paths by default while preserving anonymous role relationships needed to assess conflicts.

## 11. Forms, defaults and settings

Use responsibility-based groups: **Content**, **Packaging**, **Output and capacity**, **Preservation**, and optional **Advanced tools**. A source/target selector shows a readable label plus exact location and observed identity beneath it. Units are visible beside numeric controls. Do not encode units in a placeholder that disappears while editing.

| Input | Normal presentation | Exact representation / validation |
| --- | --- | --- |
| Package target / ceiling | Numeric value + GB/GiB unit | Integer bytes; ceiling must exceed target unless an explicitly supported policy says otherwise |
| Reserve | Fixed bytes or percentage with a clear basis | Record basis, observed capacity and resulting bytes; account shared backing once |
| Encoding | Supported named profile | Codec identifier, format version and exact level/options |
| Preservation | Named profile plus included/unsupported summary | Versioned metadata policy and per-entry exceptions |
| Scan scope | Source tree plus explicit exclusions | Stable source/observation references, exact paths and traversal rules |
| Output | Chosen medium and new archive/restore location | Exact path and current identity; no silent overwrite |
| Date/time | Local human-readable time with timezone | Exact timestamp and offset; original filesystem precision/semantics separately preserved |
| Defaults | Value with optional origin disclosure | Explicit user/task override versus project/builtin default; false/zero/empty preserved |

Avoid “Basic/Advanced” modes that produce separate inconsistent workflows. Most people need the same sound defaults and concise review; experts expand exact choices. A remembered density or disclosure state is a presentation preference. A changed operational default affects new tasks, not a sealed archive, existing plan revision or queued intent.

Save an edited settings group atomically; Cancel discards the draft. Reset previews changed fields and their resulting values. A failed save keeps the draft and identifies the invalid field. Unknown fields in imported data need a versioned handling policy. Concurrency conflicts show the updated values rather than silently discarding another change.

## 12. Component and state specification

The components below are implementation boundaries and testable contracts, not a demand for a particular framework. Prefer standard HTML controls and tables until a concrete requirement justifies a custom widget.

| Component | Inputs / states | Required behaviour |
| --- | --- | --- |
| Project header | Project, location, connectivity, active-job count | Stable navigation; switching preserves or explicitly resolves unsaved drafts |
| Object list | Bounded page, sort, filters, selection token | Stable row identity; keyboard access; full-selection semantics explicit |
| Source summary | Name, observation, current attachment, protection evidence | Show historical versus current facts independently |
| Package inspector | Selected package + revision | One selected object; exact membership/reason; revisions for edits |
| Capacity summary | Logical, bound, measured encoded, free, reserve, freshness | Label each quantity; unknown values remain unknown; no compression guarantee |
| Evidence status | Method, scope, outcome, time, environment | Text and date before colour; missing evidence is not a failed check |
| Role table | Source/control/scratch/output effects + identity relationships | Expose overlap, inferred relationships and unknowns; no blanket read-only claim |
| Review panel | Typed intent, passive details, current checks, validity | Primary summary plus technical layer; no execute-on-open |
| Exact command | Supported shell, argv or intent dependency, completeness | Select/copy exact text; unresolved form labelled non-runnable |
| Job row / inspector | Durable state, attempt, heartbeat, progress, receipt | No focus detachment on updates; current work separate from history |
| Media request | Required object set, expected identity, alternate copies | Exact next action; attachment review; no fabricated read progress |
| Error panel | Error code, affected scope, context, remedies | Human explanation, actionable next step, technical detail; preserve draft |
| Form field | Effective value, origin, units, validation | Visible label, inline error, accessible relationship, exact type preserved |
| Empty state | Empty project / no match / unavailable / failed query | Different explanations and recovery actions; no “0 results” for query failure |
| Dialog | Title, content, invoker, mode | Focus entry/containment/return, Escape where appropriate, visible Close |

For each component, implement loading, empty, populated, stale, blocked and error states where relevant. A skeleton is only a temporary loading aid; it must not erase a previously readable state on every poll. Stale async responses cannot overwrite a newer selection, project or form draft. Data from filenames, media labels and imported catalogues is untrusted display text, never HTML or command authority.

## 13. Visual system

### Direction

Use a restrained technical workbench: neutral surfaces, readable typography, modest corners, compact tables, and one deep green action colour. Avoid decorative gradients, glass effects, oversized metric cards, repeated coloured pills and a hero section inside the application. Brand character comes from useful hierarchy and consistent language. A future project icon can be distinctive without making every panel a marketing card.

The original HTML concept implements light, dark and system modes, plus comfortable/compact rows. The production values below are a starting token set, not a fixed visual constraint that overrides accessibility.

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| Canvas | `#F4F5F3` | `#17201F` | Quiet page background |
| Surface | `#FFFFFF` | `#202B29` | Main data and controls |
| Navigation | `#EDF0ED` | `#1B2523` | Stable app navigation |
| Main text | `#1D2827` | `#E6EEEA` | Content and headings |
| Secondary text | `#596765` | `#AEBDB5` | Supporting labels, never critical low-contrast text |
| Divider | `#D4DDDA` | `#40524B` | Nonessential separation |
| Control edge | `#75877E` | `#687E72` | Visible form/button boundaries |
| Action | `#176559` | `#8BD4B0` | Buttons, links, active navigation |
| Action text | `#FFFFFF` | `#123328` | Text on action surface |
| Selected surface | `#E6F1EB` | `#304A3D` | Selected row/context |
| Selected text | `#144D40` | `#CEEFD9` | Selection text |
| Passed evidence | `#236448` | `#9AD1AB` | A named successful check, not universal health |
| Attention text / surface | `#865506` / `#FBF2DD` | `#F0CC80` / `#3B3525` | Required action or unresolved limit |
| Failure | `#A33831` | `#FFB6B0` | Named error or failed check |
| Focus | `#1677C4` | `#8AC7FF` | A visible 3px focus outline |

Calculated colour-pair contrast for the concept: main text/surface 15.16:1 light and 12.36:1 dark; secondary text/canvas 5.40:1 and 8.51:1; action text/action 6.90:1 and 7.94:1; warning text/surface 5.68:1 and 7.93:1. Control edges against the principal surface are 3.80:1 and 3.35:1. These are arithmetic checks of named pairs, not a whole-interface accessibility audit.

Use system UI typography, 15–16px main copy, approximately 14px table content, 12–13px supporting metadata, and 24–28px page titles. Critical instructions do not use the smallest style. Keep line length moderate, use tabular numerals for comparable counts and right-align numeric columns. Monospace belongs to exact paths/IDs/commands, not every sentence.

Spacing follows a 4px base with 8/12/16/24px grouping. Normal controls target roughly 40–44px height; dense desktop tools can be smaller with adequate target spacing. Comfortable and compact row modes change spacing, not meaning or font size. Icons supplement labels. Motion is limited to informative transitions and respects reduced-motion preferences; no animated decorative status pulse.

### Responsive and accessible behaviour

At wide desktop sizes, use the list plus inspector. Around a laptop width, place the inspector below the list and keep the primary task near the top. At narrow widths, navigation becomes a short wrapping row or explicit drawer; Settings stays reachable. Forms become one column; source cards stack. Tables can use a labelled local horizontal scroller when two-dimensional comparison matters, while ordinary text, controls and dialogs reflow without page-level horizontal overflow.

The production target is WCAG 2.2 AA for the supported web UI. Relevant criteria include ordinary text contrast, keyboard operation, focus visibility, reflow, meaningful labels/statuses, and minimum pointer targets with the standard's exceptions. A criterion's numeric minimum is not a reason to make an important control difficult to use. Test complete workflows and actual assistive technology before making a conformance claim. See [WCAG 2.2](https://www.w3.org/TR/WCAG22/).

Keyboard order follows the visual task. Tab reaches controls; Enter/Space operate the native control. A row name opens detail and a checkbox selects for work. Avoid capturing global single-letter keys by default. Any command palette is an optional enhancement, never the only way to perform a task. Include a skip link and meaningful page headings.

Dialogs receive appropriate initial focus, contain keyboard focus while modal, close by a visible action/Escape where allowed, and restore focus to the invoker or logical successor. Large structured content should be navigable as structure, not one enormous description. These behaviours follow the [W3C modal-dialog pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/); a fallback must actually implement them before being described as modal.

Use polite live announcements for changed selection, a completed search, state transitions and user action results. Do not announce every progress byte or repaint the entire log. Attach inline errors to their fields and provide a focusable error summary when submission fails. Repeated updates must not steal focus. Selection, warning and failure include text or symbols, not colour alone. Test 200% zoom, 320 CSS-pixel reflow, text spacing overrides, high-contrast/forced-colour modes and reduced motion.

## 14. What comparable software teaches us

These are specific workflow references from official documentation, inspected on 6 December 2026. They are not proof that these products are universally best, not a head-to-head usability study, and not a licence to copy their visual assets. The Archivist concept is original.

| Official reference | Useful lesson | Boundary for Archivist |
| --- | --- | --- |
| [Kopia getting started](https://kopia.io/docs/getting-started/) and [installation](https://kopia.io/docs/installation/) | Repository, policy, snapshot selection and restore form a coherent path; GUI and CLI belong to one tool | Do not import automatic scheduling as the default or imply snapshot semantics for an ordinary scan |
| [Proxmox Backup GUI](https://pbs.proxmox.com/docs/gui.html) | Stable navigation, object content and task history can coexist; tape media/drives have distinct views | Avoid unnecessary enterprise/server-administration chrome in a single-operator project |
| [YoYotta Project Browser](https://yoyotta.com/help/projectBrowser.html) | Offline catalogue browsing links selected files to the media needed for recovery | Preserve exact identity and evidence; no opaque automatic media choice |
| [FreeFileSync quickstart](https://freefilesync.org/manual.php?topic=freefilesync) | Select inputs, inspect a concrete preview, then run an explicit operation | An archival copy must not inherit mirror/delete semantics merely because two locations are displayed |
| [W3C modal guidance](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) | Focus entry, containment and return are part of the interaction contract | A polished-looking dialog is insufficient without tested keyboard behaviour |

## 15. Implementation sequence and acceptance gates

Link this work to the master backlog's **300-28, 300-29, 300-30 and 300-40**. Backend intent, identity/effects, format and job contracts are dependencies; UI code must not reconstruct or override them.

### Final Archivist 2 release: bounded polish

For 2.4.3, review the actual current candidate before making changes: tighten row action hierarchy, reduce repeated history detail, align forms and unit labels, fix genuine overflow/focus defects, keep operation details consistent and refresh release screenshots/docs against the candidate. Retain current successful behaviour and the transparency contract. Do not mix a new archive schema or navigation rewrite into this final maintenance release just to make its version sound complete.

### Archivist 3 implementation order

1. Freeze product nouns and state contracts with the core model. Build fixtures for missing media, failed checks, partial acquisition and changed identities, not only a green happy path.
2. Introduce reusable token/control/list/inspector/review primitives, stable row identity and typed API views. Decide on frontend tooling from maintenance needs and measured complexity, not visual fashion.
3. Implement source/role onboarding and the source observation browser. Validate those workflows before the package planner depends on them.
4. Implement archive draft/package selection, revisioned editing and current review. Connect exact intent/command parity before adding more buttons.
5. Implement durable Jobs, attachment requests and recovery from disconnection/interruption. The application should remain understandable during failure.
6. Implement sealed archive browsing, copies/checks, cross-archive finding and selected restore. Verify a recovery without the original project.
7. Complete settings, diagnostics, performance/accessibility qualification and tutorial capture from the same candidate.

| Acceptance ID | Demonstration required | Failure condition |
| --- | --- | --- |
| UX-01 | First-time user creates a project and identifies read/write roles | User cannot distinguish source from staging or has to configure irrelevant adapters |
| UX-02 | Scan from chosen source, inspect coverage, rescan same registration | Duplicate source registration or partial scan presented as complete coverage |
| UX-03 | Offline observation remains browsable | Offline source disappears or its catalogue is shown as current contents |
| UX-04 | Select filtered/paginated packages and inspect exact membership | Displayed selection differs from executed closure |
| UX-05 | Revise grouping and compare old/new plans | Existing archive or queued intent changes retroactively |
| UX-06 | Compare logical, bounded and actual sizes | Estimate displayed as a guaranteed measurement |
| UX-07 | Review source/output/scratch and exact command | GUI details/CLI intent disagree or passive details perform a job |
| UX-08 | Change a material target after review | Stale authority remains usable or changed effects are hidden |
| UX-09 | Navigate/poll while keyboard focus, filters and selection are active | Focus is detached, selection lost, draft reset or scroll jumps |
| UX-10 | Show long-file hash progress and unknown enumeration totals | Fabricated completion percentage or false stalled/completed state |
| UX-11 | Disconnect UI, pause/cancel where supported, reconnect | Duplicate work, false cancellation success, hidden partial output |
| UX-12 | Wait for a named medium, attach wrong then correct medium | Wrong identity accepted without valid resolution or fake progress while waiting |
| UX-13 | Find selected historical files across offline media | Version ambiguity hidden or catalogue presence treated as proof of readability |
| UX-14 | Restore colliding names and unsupported metadata under explicit policy | Silent overwrite, name loss or metadata discard |
| UX-15 | Recover with sealed artifacts after project loss | Original database or trusted execution of an archive helper is required |
| UX-16 | Compare two copy receipts on same/different/unknown backing | False physical independence or unqualified tape claims |
| UX-17 | Save/cancel/reset settings and handle concurrent edits | Partial updates, lost false/zero/empty values, or unexplained origin |
| UX-18 | Keyboard-only and screen-reader scan→plan→review→restore flow | Unreachable primary action, focus trap, wrong name/role, or unreadable status |
| UX-19 | Light/dark, zoom, reflow, text-spacing and forced-colour fixtures | Hidden material facts, obscured focus, clipped controls or page-wide overflow |
| UX-20 | Bounded large data and log fixtures | Unbounded DOM growth, frozen input, full-history refresh or misleading totals |
| UX-21 | Deliberate failed network/server response and stale async result | Empty result substituted for failure or new selection overwritten |
| UX-22 | Actual tutorial run from the tagged candidate | Screenshot data/commands/steps diverge from shipped behaviour |

Usability acceptance requires observed tasks, not screenshot count. Use a first-time operator and a technically experienced operator if available. Record completion, wrong actions, recovery, terminology questions and points where the operator needed help. Small formative sessions find problems; they do not establish a population-wide usability percentage. Do not invent timing targets without a representative baseline.

## 16. Prototype coverage and verification limits

The HTML concept has working local navigation among Archive, Find & restore, Sources, Media and Jobs; package selection and detail; filtered file search; restore selection and required-media summary; scoped review with an optional technical layer; consent-gated simulated queue creation; a waiting/running/paused/cancelled job example; selectable command text; theme, density and reset controls. Buttons for not-yet-prototyped editors and diagnostics open a clearly labelled design explanation. They do not masquerade as implemented configuration or disk actions.

The SVG/PNG is a concise original design drawing of the main archive workspace. It was rendered with PyMuPDF and visually inspected for clipping and overlap. It is not evidence that the HTML layout has been tested in a browser. The interactive concept's scripts were syntax-checked with Node, and a structural audit found 103 unique element IDs with no missing referenced IDs, no external assets, and no network/storage APIs. Named palette pairs were calculated separately.

**Not performed:** live browser layout/interaction, actual screen-reader testing, touch-device testing, backend integration, physical-media operations or performance qualification. The available `/usr/bin/chromium` was a wrapper whose required executable was absent; the bounded Playwright browser download was blocked with HTTP 403. Do not describe this concept as browser-tested, production-ready or WCAG-conformant. The production acceptance gates above remain necessary.

The deliberate choices made without additional owner input are five primary task areas plus supporting Sources navigation, a single-project default, neutral/green workbench styling, task-based review, and table-plus-inspector composition. They are concrete proposals for review, supported by the observed workflow, rather than newly imposed product requirements. The archive/command/data contracts must be reconciled with the other 3.0 specifications before implementation.
