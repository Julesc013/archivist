# RC2 decision · rebuild the workflow around recoverable data

> **Updated after the workshop review.** Carry these fixes, the interactive concept and the complete acceptance matrix into the [3.0 plan](../3.0/Workshop-Decision.md). The compatible RC2 sequence below is now a contingency. Preserve RC1 and hold promotion.

15 December 2026 · Field follow-up under [2X-18 and 2X-24](../2.4/compatible-2x-backlog.csv). **Development plan for dev. Runtime fixes and operator acceptance are open.**

**Hold stable promotion. Preserve 2.4.4 and the published RC1. Build a compatible RC2.** Replace the interactive path from first scan through restore. Fix numeric handling at ingestion and introduce a second grouping pass. Keep the parts which can already prove a copy recoverable. No new format, automatic migration, new release or rewrite decision follows from these photographs.

This supersedes the order in the [workshop plan](rc2-workshop.md). Start with the failing scan and awkward plan on ordinary disposable storage. The workshop's hardware matrix, refusal rules, fault cases and [blank record](workshop-record.csv) still apply. Waiting for more screenshots or trying the only copy of a failing disk is unnecessary.

- [Reproduced failures, measurements and successful manual path](../../validation/rc1-field-replay.md)
- [Planner contract and exact examples](rc2-packing.md)
- [Interaction design and acceptance budgets](rc2-workflow.md)
- [Implementation and test matrix](rc2-acceptance.csv)
- [Interactive design study](https://github.com/Julesc013/archivist/tree/dev/review/rc2-reset) · download the HTML and open locally. It has no access to the application.

## What the evidence changes

| Observation | Decision |
| --- | --- |
| A Windows scan surfaced a raw SQLite overflow with no usable result. One real Linux file reproduced it. | A scan must be able to account for problematic entries. Make database boundaries explicit and preserve the first failure. Diagnose the Windows backend independently. |
| Four ordinary packages include 1.42 MB and 88 bytes despite room in a neighbouring package. | Make absorption of compatible small groups standard for new automatic plans. Honour deliberate edits. Do not ask the operator to tick the right three boxes. |
| Directory metadata appeared to be a fifth empty archive. | Account for the required directory object separately. Explain its footprint and subset behaviour, keep it in every required copy. |
| A global inspection panel stretched the whole navigation. Saved drafts, stale reports and idle status took space from the task. | Replace the shell, status model and page arrangement. CSS fixes alone leave the operator choosing among internal operations. |
| A manually revised equivalent produced a verified disk replica and a matching standalone restore. | Keep this as a reference path and compare automatic output to it. This single example does not qualify the engine generally. |

## What to keep and what to replace

| Boundary | RC2 decision | Constraint on implementation |
| --- | --- | --- |
| Inventory, platform adapters and bounded directory traversal | Keep the walk, change validation and issue reporting at every input boundary | One typed representation with units, origin and range checks before persistence. No crash on a representable per-entry problem. |
| SQLite observations, revisions, portable operation files | Keep schemas and existing readers. Put validation before storage and after import. | Identical reads of historic work. Never edit an observation, regenerate old plans on load or reinterpret an approved operation silently. |
| Plan creation | Keep directory cohesion, conservative costing, final coverage checks, media allocation and immutable revisions. Replace handling of leftovers. | Separate proposed grouping from persistence. No extra reads of source data to adjust sizes. |
| Application, CLI, HTTP and jobs | Keep one operation implementation. Add a small read-only task summary derived from recorded operations and current checks. | Decisions, warnings, argument meanings and refusal codes must agree. A read model cannot grant write permission. |
| Browser | Rebuild navigation, task flow, empty/error/progress states and editor in slices. Retain working adapters and fallback capabilities while migrating. | One owner for route, draft, selection, active job and review identity. No parallel permanent UI, second safety engine or unreviewed writes. |
| Stage, seal, copy, verify, recovery | Keep approval, readback, interruption handling, no-replace and independent reader. Improve visibility and test boundaries. | A successful build, a verified stage, a verified replica and a tested restore are distinct facts. |
| Deployment and release | Retain AP20, old kits, package identities and every mandatory gate | Python 3.8 and checked SQLite 3.31 capabilities, ES5 bootstrap, ES2017 app, fallback dialogs, unchanged CSP. Keep preview assets outside distribution inputs. |

**Why this scope.** A cosmetic patch could shrink the tabs tomorrow and leave people deciding which boxes are safe. A clean-sheet application would have to re-prove independent recovery, portability and physical write protection before answering the same two bug reports. A new UI and planning pass behind existing contracts let us demonstrate improvement on the same workload and roll back one slice at a time.

## First implementation change · stop losing the scan

Start with a regression against the unmodified production entry point. Retain the old behaviour as recorded evidence, never as the expected success condition of a release test.

1. **Identify the value.** For filesystem root and each entry, hash and no-hash paths, EFU, Everything, imports and reconciliation, inventory every numeric binding. Name the table, field, source unit, signed range, backend and operation phase. Validate before insert, update, SQL sums and derived cost persistence. Use checked integer accumulation for large totals. Keep opaque device and file IDs lossless as strings. A logical 1 TB size is in range. File count and metadata distributions are separate dimensions.
2. **Handle the bad entry.** Use a common normalizer before inserting parents or members. Retain valid signed endpoints. Keep the original integer as a bounded decimal representation in protected local issue evidence with relative identity, units and reason. Preserve the distinction between absent, unreadable and out of range. For an unrepresentable required value record a blocking issue and account for the entry. Continue safe enumeration of siblings where possible. Preserve a directory's relationship to its children only if representable without inventing a parent. Otherwise report the unenumerated scope. An unusable root, missing mount, identity change, cancellation, failing workspace, corrupt frontier or unknown database failure ends the operation with a specific reason.
3. **Never manufacture completeness.** Reconcile observed, accepted, excluded, unreadable and unresolved counts, including prior committed batches. A reviewable incomplete observation must never be silently eligible for a full build. Test stale earlier selections, failed jobs, retries and export/reimport. No blanket catch, zero dates, clipping to 1970, converting nanoseconds to float, dropping a bad row or treating a missing time as a match. Source checking currently compares exact modification time. The existing EFU path has different range behaviour. Bring the *diagnostics* together without weakening either source check.
4. **Provide a way forward.** Show affected count and the first relative path locally, a useful explanation, source condition, stage state and a safe next step. Offer a redacted diagnostic export with backend, build, OS, filesystem, Python, SQLite, phase, error code and counts. Do not export user paths or original raw values by default. A separate, explicitly reviewed new observation of a safe scope or verified clone may proceed. Never claim it covers the unresolved original. If exact preservation of valid wide timestamps would need a new schema/format, document that decision and block the affected scope pending a compatible solution. Do not repair the source in place.
5. **Confirm the actual environment.** Recover existing local job detail if available. The photograph cannot tell us which backend, field or value overflowed. Reproduce in native Windows portable builds from a cold workspace, including auto selection with and without Everything, then the same synthetic tree with forced filesystem and import. Capture actual value round trips and failed case identifiers. A filesystem that clamps a timestamp has not run that boundary. No additional reads of a suspect original just for diagnostics.

## Delivery order and stop conditions

| Order | Deliverable on dev | Required evidence before moving on |
| --- | --- | --- |
| A · P0 | New failing scan regressions, typed binding and reconciliation, actionable error in existing surface | Native and injected fixtures cover root, nested file, directory, metadata, bounds, disconnect and cancellation. Review survives restart. No incorrect ready plan. |
| B · P0 | New automatic plan, independent small-case oracle and grouped transfer test | Exact 372-file example, hard limits, repeated and permuted inputs, manual overrides and independent byte recovery from a replica. |
| C · P1 | Replacement frame, source selection, error recovery and plan editor | Complete the ordinary path with keyboard and pointer. Compare real old and new screens at the same sizes. No required selection boxes on the default path. |
| D · P0 | Stage, copy, independent restore, roles and interruption review integrated with new frame | Dry and live arguments match, stale approval refused. Retain good staged evidence and exercise replacement, outage and retry. |
| E · P1 | Migrate remaining entry points, help, CLI examples and packaging. Remove superseded views only after behavioural parity. | Every old operation mapped or explicitly deferred with retained access. Historic workspace and offline kit round trip. No preview dependency. |
| F · release | Run full exact-source qualification, physical route rehearsals and targeted operator acceptance | All required gates on one source. No unsupported hardware claim. Publish a numbered RC only by the existing intentional workflow. Stable requires a new operator decision. |

Within each slice commit a reproducer, the narrow change and its observed result together or in clearly linked commits. Parallel fixture preparation is fine. Do not make native access a prerequisite to writing the Linux regression. The [matrix](rc2-acceptance.csv) lists what would count as completion. Reopen any failed gate and requalify the changed source. Do not reclassify an unavailable environment.

## Workshop and future boundaries

Use an expendable working example before a single irreplaceable original. A failing medium can deteriorate on repeated reads. If behaviour suggests damage or repeated resets, stop routine scanning and arrange an appropriate independent acquisition. Work from the verified acquisition. Archivist is a file archiver. It cannot turn missing sectors into verified files. Optional hashing and compression sampling are extra reads. Disable speculative reads by default on suspect media.

For the USB to SAS to LTFS workflow, test a real disk replica first. A staged set verified on disk is valuable even if later tape preflight refuses. Test departure of an explicitly protected source separately from the ordinary folder-only case. Make offline-copy eligibility and unknown LTFS backing visible **before** the operator relies on disconnection. Retain refusal when independence cannot be established. No policy clearing, raw device commands, forced retries or unverified success. Record SAS and FC routes separately on compatible hardware. Test reload and independent restore with a fresh output, never the original.

Keep 2X-19 through 2X-22 (offline member catalogue/selection, partial acquisition, loose export and single-drive spool) separate. Keep the [3.0 dossier](../3.0/README.md). Reopen a breaking design decision only with a minimal counterexample that cannot meet preservation, safety or scale inside the 2.x contract, or a measured comparison showing the compatible design cannot meet its gates. Require a replacement prototype to read a real retained set independently, demonstrate failure and recovery parity, define coexistence and document a reversal path before replacing anything. Carry forward the corpus, decisions and operator language. Implementation reuse is conditional on fitness. See the [decision on optional readback](../3.0/Commands-and-Evidence.md) for the subsequent change in scope.
