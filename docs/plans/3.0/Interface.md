# Operator interface and command contract

**16 December 2026 · [Accepted amendments](Implementation.md) · [Decision](README.md) · [Rehearsal files](../../../review/workbench/README.md)**

The operator should immediately know what is selected, where an action reads, where it writes, what remains missing and what can safely happen next. A project tracks one collection through multiple observations, revisions and generations. Opening an existing archive and finding a lost file are first-class entry points even when no project exists.

## Desktop and interaction

- Open the portable GUI launcher on Windows, macOS or Linux. It enters the desktop directly. The optional `archivist ui` command calls the same startup service. Follow the [launch rules](Implementation.md#launch-rules). No shell, approval for the validated default, installer or project wizard is required. Test launch from an unrelated folder, missing dependencies, path variations, busy port, second launch and a closed tab.
- Retain a loopback browser with the existing local session and origin checks. Send typed data to the application boundary. Ask the local desktop to choose an existing directory or a new target's parent. Support paste, UNC and mounted paths, keyboard-only use and cancellation. Preserve the last valid entry on cancel. A browser upload cannot provide a host path. Never read file contents to populate a picker.
- Use a single sidebar with the project control, five task destinations, archive library, media, jobs and settings. Keep specialist actions in context. Reuse the same routes in a narrow drawer. Secondary inspector tabs are local to their task. No top-level tab alternative or navigation preference. Navigation has no persistent effect. Narrow-window support grants no network or remote-device access.
- Start with a 188 px rail, flexible central table and adjustable inspector around 330 px. Use 4/8 px spacing, system text, tabular numbers and concise headings. Keep a primary action in the first laptop viewport. Collapse the rail, then the inspector, before squeezing names and sizes. Long names wrap in the inspector. Truncated rows offer the full path via keyboard and touch. Keep row actions reachable when further columns scroll. Use virtual or paged views and stable selection IDs.
- Keep the approved spacing and dark sidebar. Start with system appearance, light if unknown. One accessible button immediately switches between light and dark for this session. Preserve focus, drafts, position and job activity. No popup, density choice, accent selector or persistent settings change. Theme variables, responsive layout and task state have separate owners. Honour reduced motion and forced colours.
- Easy actions need one direct control. Only expose choices when they change the outcome. Start with [a metadata-only scan](../../guides/scan-options.md). Offer three independent unchecked boxes for SHA-256, metadata fingerprints and suffix caching. Keep traversal controls separate. Forecast on demand from typed or saved counts without probing the source, warn about the reserve and distinguish unknown cost from zero. Every choice has a persistent label and a short cost explanation. Provide help on focus, touch and hover. Avoid hover-only controls, modal cascades and checkboxes whose unchecked effect is unclear.

## What belongs where

| Place | Persistent content and primary action | Inspector, expandable content or transient state |
| --- | --- | --- |
| Start / project | Open Sources in the checked default. Show the project, location, jobs and Change workspace. Recovery and archive inspection remain directly reachable. | Review a custom location or import. Resolve conflicts in the GUI. Never silently start a job, resume, scan or migrate a store. |
| Sources | Add locations, see identity, filesystem, availability, observation age and gaps. Choose folder, then review saved scan. | Mode, provider, source cost, snapshot, metadata policy, exceptions and retry of an explicit scope. Previewing unsaved metadata can be a direct read. Running observations remain separate from completed ones. |
| Plan | Sort and search by archive, path, bytes, format, method and state. Select rows, folders or files. Save a new revision when dirty, otherwise advance to Stage. | Properties, Contents and Grouping. Edit names and rules, inherit, move, merge, split, lock, exclude with reason, rebalance, undo, redo, inspect exceptions, revert into a new draft. Never delete source content. |
| Stage | Show exact revision, required sources and available staging roots. Review the build with size ceilings, scratch, reserve and possible omissions. | Filter by location or selected group, show all file limits and prior completed work. Sealed stage offers Copy. Show if the source is still needed. A new revision leaves the old stage addressable. |
| Copy | Choose sealed bytes and an independent registered destination. Show coverage and actual stored size. Review transfer. | Present selected drive, cartridge, transport, host and hardware options only when applicable. Separate media registration, publication, readback, finalisation, reload and qualification. Offer recovery and comparison after transfer. |
| Recover | Search file or directory names across projects and external archives. Show matching generation, path, needed media and expected sequential read. Select one, many, a subtree or the whole set and choose a new target. | Compare, export selection, restore name conflicts, media turns, scratch and remaining gaps. Show evidence and scope beside each result. Never hide a partial result behind a green checkmark. |
| Archives | Inspect ordinary archives or a collection, catalogue without extracting, distinguish standalone, staged, copied and missing. | Show contents and loss report, available locations, required readers and lineage. Repack or convert into new output. Preserve a recoverable parent. |
| Media | Locations, labels, devices, fit and roles with a searchable list of LTO media and recorded formats. | Separate live attributes from nominal hints. Inspect before registration. Show blocked combinations, typed settings and a reload checklist. No implicit formatting. |
| Jobs | Current and prior attempts, confirmed checkpoints, progress, original reads and errors. | Requests to pause, cancel, resume or retry require review. Distinguish requested from acknowledged. Show required manual reconciliation and expose a bounded diagnostic export. |
| Settings and tools | Project defaults, effective values, supported adapters, local preferences, diagnostics and advanced operations. | Editing controls is volatile. Persist only through an explicit review. Disclose provenance, units, overrides and invalidated estimates. Reset shows a diff. |

Keep search, detailed errors, files, history and job evidence in navigable views. Dialogs are for one short decision, a picker, a bounded input or write review. Focus the heading or Cancel. Support Escape and Back without side effects. Return focus to the initiating control. Avoid implied consent from Enter, background clicks, timeouts or navigation.

## Plan editor

1. Start at the active observation and current immutable revision. Search and capacity segments use the same result set. Show selected and filtered counts independently. Keep hidden selections visible as a count. Scope bulk edits explicitly to selected objects or all matches. Never silently apply a page-level checkbox to a whole catalogue.
2. A project default and explicit per-archive override determine a recipe. Show inheritance and mixed values. A bulk edit changes the fields named in its review. When format changes, offer only legal codecs and explicitly reset incompatible levels, solid mode, memory and thread settings. Changing defaults affects only inherited, unfrozen drafts. The frozen revision stores effective values. A blocked provider remains visible for imported plans.
3. Use exact IDs for members. Drag and drop can supplement an accessible Move command with keyboard destinations and validation. Moving a subtree takes every included descendant, preserving source identity. Estimate both sides. Preserve empty-directory obligations. Merging groups with incompatible recipes requires an explicit winner. Lock means no automatic membership changes. Exclusion needs a reason and is reversible. Split and move show a before/after delta.
4. All draft edits and undo are in memory. Save is one deliberate review of the delta and its inputs. Name collisions, lost entries or unsupported transformations block publication. The draft can be inspected until fixed. In the product, leaving the project warns before discarding it. The HTML deliberately resets on reload. An applied change to a sealed artifact requires an explicit child generation with a new destination and check.
5. A build reports payload, catalogue, optional metadata and parity separately. Expose any conversion between decimal GB and binary GiB explicitly. Four outer components are a layout rule only. Grouping never stops discovery or recovery at that depth.

## Progress, storage and accessibility

Render source, proposal, staging, destination and recovery with one segmented-bar control. Label the basis, scope, exact values and unknown parts. Use logical bytes for source, conservative bound for a draft, measured bytes for a seal and real usable capacity for a volume. Summarise a long tail into an accessible list. A segment and its row open the same identity. A zero-byte item remains accessible. Indicate filtered subsets, metadata, reservations, exclusions and unknown totals separately. The same selection survives sorting, pagination and progress events.

Render transient progress only while work is active. An unknown scan total shows counts, bytes discovered, rate, current item and last progress time. Never fabricate a completion percentage. For known work report per-unit and total bytes plus verified bytes. Do not confuse bytes read with durable completion. Coalesce progress for rendering, preserve terminal state, recover missed events by cursor and switch to an explicit stalled state. Keep Stop reachable while an operation runs. Retain a compact textual receipt afterwards. No permanent empty dashboard.

Target [WCAG 2.2 AA](https://www.w3.org/TR/WCAG22/) for the product. Test keyboard and switch access, meaningful control names, visible focus, focus return, status announcements without event floods, 200% zoom, 320 CSS px reflow, 1366×768, 1920×1080, high DPI, long translations, touch and reduced motion. Target 44 px touch controls where possible. Provide alternate list targets for narrow segments. Test NVDA and a native screen reader on each advertised desktop. The review demo is not accessibility certification.

## Preview and commit

The authoritative input is one typed request. Resolve it into immutable values and effects with the same service for HTTP, CLI, interactive shell and jobs. Never execute text copied out of a UI. Produce a token vector, shell-specific rendering, exact dependent files and a machine-readable proposed request from that resolved value.

| Situation | Operator contract |
| --- | --- |
| Read only | One click for a true read. Show the command. No project creation, database upgrades, persistent log, diagnostic file or registration as a hidden consequence. |
| Volatile | No dialog for selection, navigation, sorting, session theme or draft edits. Clearly label in-memory state. |
| Default bootstrap | Only the validated private 3.0 default can initialise or open automatically. Scope incidental writes to that control store. This grants no operation or media write permission. |
| Durable | Preflight identity, overlap, provider, source scope, file and volume limits, scratch, existing objects and capability without target writes. Show read and write paths, changed files or effects, expected bytes, irreversible effects, current evidence and one copyable command. One approval covers only the listed bounded effects, including internal journal writes. |
| Advisory result | Keep the request visible and explain what was inconclusive. Allow explicit continuation only for documented non-critical unknowns. A different host may re-run the checks. |
| Blocking result | Keep the complete proposed request and diagnostic visible. No confirmation for uncertain identity, overlap, missing scope, changed generation, required unsupported feature, unbounded output or failed mandatory checks. Offer rebind, change destination or retry. Do not generate an unsafe lower-level bypass. |
| Execution | Bind approval to operation version, resolved inputs, membership digest, destination identities and attachment epochs. Repeat volatile checks. Invalidate on drift, even at the same drive letter. Record one attempt and the true outcome. A repeat submission is idempotent only for the same attempt. |

If the provider runs a child process, disclose the actual absolute executable, version, argv, working directory, input/output bindings and preparation steps with sensitive fields removed. If it uses a library, identify it and expose the equivalent Archivist command. Never invent a shell equivalent for an in-process filesystem or tape call. Offer a self-contained request when names or length cannot be safely represented. Exporting that file is itself a reviewed write. Copying a command never copies approval. The real pasted command prompts on its host. Test literal arguments, Unicode, apostrophes, spaces, option-like names, long argument lists and equivalent help on POSIX shells and PowerShell. The mock paths are illustrative.

## Command agreement

Use [commands.psv](commands.psv) for the proposed synopsis. Each row records a release band, effect, arguments, summary and current leaf paths. A comma in a synopsis lists alternatives. Repeatable arguments use `...`. The root advertises common tasks and group help, then offers a complete searchable listing. Generate help and stable machine schemas from the same implemented operation specifications. Expose defaults with units, accepted values, availability, effects, examples, result shape and relevant failure codes. Pre-3.0 spellings are references. Stabilise the documented 3.0 surface at the first stable release and retain it throughout 3.x.

Proposed global options are `--project PATH`, repeated `--protect-source ROOT`, `--json`, `--progress-jsonl`, `--quiet` and help. The current separate `--yes` is absent from proposed previews. For unattended use, bind one approved effect manifest to a particular job attempt. Imported files cannot grant consent. Require an interactive review or an independently authorised local intent. Separate machine results on stdout, event JSONL on stderr, stable reason codes and operator messages. Proposed statuses are 0 complete in declared scope, 2 invalid input, 3 blocked, 4 partial, 5 mismatch, 6 I/O or worker failure, 7 unknown outcome requiring reconciliation and 130 acknowledged cancellation. Document progress and output versions independently.

The CLI review browses both grammars, including the actual current parser help. Its proposed pages and the Workbench are interactive specifications. They never start the product. No implementation claim follows from matching strings. The first client integration test compares normalised requests, approval scope, native argv when applicable, results, durable receipts and recovered outputs from an actual copy-paste invocation.

## Exact integers on the development desktop

The loopback response serialises integers outside ±9,007,199,254,740,991 as
decimal strings. Preserve those strings in exact evidence, storage labels and
node selections. The adapter decodes typed node IDs for browsing and moves,
including their operation descriptions. Names and paths remain strings. Use
decimal addition for large storage totals. Segment width is approximate.
The CLI, sealed JSON and approval fingerprints keep their original types.
Capacity inputs with no lossless conversion still refuse unsafe values.
