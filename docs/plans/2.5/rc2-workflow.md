# One archive task at a time

Interaction requirements for the [2.5 RC2 reset](rc2-reset.md) · 15 December 2026 · Proposed. The [offline study](https://github.com/Julesc013/archivist/blob/dev/review/rc2-reset/concept.html) illustrates the arrangement. Its examples, scenario selector and simulated confirmations are review aids only.

## The person at the machine

A first-time operator should answer four questions without opening a report. What am I reading? What am I about to write, where and how much? What is still unprotected? What should I do next? Make the common path work without editing policy or learning what a package ID means. Make the rare controls discoverable when needed. Never let production safety depend on understanding an ambiguous tick box.

The default path after a reviewed workspace is **Source → Plan → Stage → Copy**. **Recover** is an independent entry from startup and from any verified set. An archive is useful without a second copy, so pausing at a verified stage is a legitimate stopping point. Show precisely what remains unprotected.

| Context | Persistent information | Primary action | Secondary access |
| --- | --- | --- | --- |
| First launch | Workspace location, proposed writes, protected source relationship | Review this workspace | Open existing, inspect portable file, recover an existing set |
| Empty source | Mounted folder picker, scan scope and expected reads | Scan source | Import inventory, select another method, protection and advanced options |
| Scanning | Source, current path, files and bytes seen, phase, last update | See progress while running | Pause/cancel where supported, details and live errors |
| Scan has problems | Affected scope and reason, retained results, missing or unresolved count | Review problems | Save a redacted report, choose a verified replacement, retry only when justified |
| Scan complete | Named source, observation time, file and byte counts, exclusions | Review plan using current scan | Add another source, browse, compare, rebind moved source |
| Plan | Names, sizes, hard headroom, count, required metadata, exceptions, chosen source identities | Review staging | Change sizes and formats, edit membership, compare, undo, media fit |
| Stage review | Exact inputs, writable path, measured capacity vs budget, tool needs and protection | Build and verify this revision | Inspect procedure and side effects, change staging disk |
| Staging or copying | Current package, completed and outstanding groups, real read/write phases, last progress and retry state | Show current operation | Cooperative pause/cancel when safe. Never offer controls that cannot act. |
| Verified stage | Verified packages, missing replicas, retained location, source-disconnection eligibility | Review a second copy | Finish for now, export instructions, test recovery |
| Copy review | Sealed set, destination identity, medium, coverage, headroom, previous verified objects | Copy and read back | Register or inspect destination in place, reassign incomplete groups |
| Interrupted or refused | First cause, confirmed bytes or packages, partials, outstanding work and retained stage | Review safe retry or resolve the named problem | Technical details, save report, choose another destination |
| Copy read back | Exactly which copy was read, what passed and what still depends on that medium | Test recovery | Add another copy, save receipt, open kit |
| Recover | Kit/source, dependencies, intended destination and scratch volume, overwrite refusal | Restore and check | Verify only, subset options that exist, standalone instructions |

Do not open an empty directory browser and an empty recorded-source list on first use. Do not show codec availability before it affects a plan, or offer to bind a moved source when no observation exists. A cold-start storage approval must survive the redesign. Never bind, import, scan, sample, retry, publish, reclaim space or write simply because a view became visible.

## Decisions and controls

- **One current action.** Only the highest-priority available action gets visual emphasis. Priority is an active or interrupted write, blocking problem, unsaved review, then the next eligible task. A completed unrelated report may not replace the current task's message. Idle means no job, with no elapsed time, empty progress bar or success badge.
- **Defaults.** The selected current observation seeds the first draft. No silent addition of other scans. Show source names with Remove and Add source. Ordinary inventory defaults to metadata with its read cost stated. Explain optional hashing and sampling before extra reads. Archive content verification remains mandatory.
- **Checkboxes.** Use a checkbox only for an independent, reversible preference whose consequence is legible next to it. Use named choices for mutually exclusive strategies. Show a count and clear action in an explicitly entered multi-select mode. Keep mandatory safety steps visible and automatic, with deliberate action-specific approval for changes. Never pre-check consent, infer a signature, merge independent approvals or use a generic “I understand” as proof of identity.
- **Editing.** Select a row to inspect original names. Enter Move, Split or Merge explicitly. Show before/after counts, affected paths, estimated costs and a reason when a target is unavailable. Group or separate whole folders, move files, send items to a new package, change compression per group, restore the previous layout as a child revision. Offer whole-group selection over a paged list without accidentally selecting just the visible page. Use named controls and keyboard alternatives to dragging.
- **Insert, remove, replace and order.** Add a source or include a changed file only through a new observation and reviewed plan. Removing a package redistributes all its members or requires explicit new scope. A membership edit never deletes original files. No silent exclusion to make a fit. Replacing a source requires revalidation. Sorting the display alone must not change tape order. Explicit write-order constraints and persistent pins require an independently reviewed compatible representation before promising them. Do not silently invent these fields on old revisions.
- **Tuning.** Minimum, target and maximum with units in one expandable row. Numeric entry is canonical, with optional keyboard-adjustable sliders for convenient ranges. Distinguish recommended, inherited and overridden values. Show effective codec and level, availability, costs and why. A target is not a hard ceiling. Keep per-job changes out of workspace defaults unless explicitly saved. Recompute from the recorded inventory. Sampling is a separate, deliberate read. Preview differences before replacing a draft.
- **Success and failure.** Use “372 files included · 0 missing”, “2 archives verified on stage”, or “1 copy verified on disk” only with matching evidence. An error names the operation, what is still safe, and one useful action. Show actual known affected scope, never an invented percentage or assumed filename. Keep technical detail expandable, redact exported paths, preserve the original failure even if reporting also fails.

## Where everything else goes

| Current surface | Replacement |
| --- | --- |
| File, workspace identity, appearance and global refresh | Compact workspace menu. On-demand full paths and diagnostics. Refresh recorded evidence clearly distinguished from a new scan. |
| Global operation chooser and repeated procedure buttons | Contextual “Operation details” for the current step. Open beside content when it fits, otherwise as a separate view with return focus. No inline expansion in navigation. |
| Global drafts and stale notices | One local drafts entry with count, return to named task and explicit discard. Clarify session-only lifetime. Inline feedback belongs to its action. Errors needing attention remain reachable. |
| Jobs and permanent status dock | Only active work has a compact status line. Jobs history keeps detail, controls, retry decision and terminal outcomes. |
| Media, settings, catalogue, pools, batches, snapshots, retention and health | Keep a Tools entry with keyboard access. Link the relevant operation directly from its context. No mandatory detour to register an ordinary destination. Keep separate approval where required. |
| Reports, allocation, comparisons, compression tests, evidence and portable handoff | Secondary actions next to the revision or set they concern. Preserve CLI/operation-file inspection, current host reconciliation and offline access. |
| Package and member checkboxes, opaque IDs, metadata rows | Name first, logical size plus estimated headroom, inspector and explicit edit mode. IDs, exact byte values and technical membership live in details. Required metadata appears once in the summary with actual cost. |

## State and implementation

The server returns observation, revision, membership, artifact, job and storage facts with stable identities. Derive the next eligible action in a testable shared layer. Navigation and draft edits are local, with explicit invalidation of review when any effective input changes. Bind asynchronous reads to the workspace, observation, revision, task and request generation. Reject stale replies, stale approvals, replayed writes and double submission. After reload, reconcile actual jobs before presenting retry. Losing a browser tab cannot change a committed approval, cause an automatic write or make an incomplete stage appear finished.

Replace the shell and route owners in small slices. First extract task state transitions and an operation inventory from the present adapters. Run existing CLI and HTTP contract tests against unchanged application operations. Add views using the existing static packaging, bootstrap capabilities and accessible fallback. Preserve deep links and return focus. Retire an old route only after every action, error state, keyboard path and operation inspection can be reached from its replacement. Do not ship the study HTML or its inline scripts as application code.

## Measurable release requirements

1. After workspace review and source choice, an ordinary scan reaches staging review with at most three primary actions (scan, review plan, review staging), zero compulsory option checkboxes, no report-reading requirement and no detour through Tools. Count the separate destination, current write approvals and actual physical media actions honestly.
2. At 1280 × 720 and 1366 × 768, the primary action and first relevant rows or failure reason fit the first viewport. Desktop navigation is at most 72 CSS px at default text size. Opening details changes its height by at most 1 px. A background draft never adds a full-width bar. No hidden focus, obscured final action, viewport-wide scroll or screen-height blank panel. Do not force a fixed height if text enlargement requires flow.
3. Exercise 320, 375, 768, 1024, 1280, 1366, 1440, 1920 and 2560 widths, 540 and 639/640 height transition, 100/125/150/200% scaling and enlarged text. Preserve reading order. Stack inspection or open a returnable page when narrow. Confine inevitable table scrolling to named, focusable regions. Page large directories, include search, clear current selection and accurate total counts.
4. Exercise keyboard and pointer, visible focus, screen reader names and announcements, reduced motion, forced colours, high contrast and both themes. Inspect long paths, absent tools and unavailable sources. Check error text and actions in Chromium, Firefox, WebKit and forced fallback. Keep native Windows and macOS first-use evidence separate.
5. Capture equivalent states in the real application with geometry, hit testing and screenshots, including the precise sequence in the [field replay](../../validation/rc1-field-replay.md). Test empty, loaded, active, interrupted, invalid, offline and completed states. A single viewport snapshot, static mock or zero JavaScript exceptions cannot establish task success.
