# Archivist 3.0 Beta 1 implementation handoff

**27 December 2026 · Numbered candidate in software qualification**

Save [schema 12](../../specs/13-workspace-evolution.md) projects as
[AP2/12](AP2.md) (`.ap2`). Keep automatic cache and scratch choices
independent of the operator's persistence choice. Use the
[measured cost and version boundaries](AP2.md#cost-of-an-edit-and-a-save)
for the next access or storage change.
Check [archive size suggestions](../../guides/scan-options.md#size-a-plan-for-a-cartridge),
the [read limits](../../guides/review-and-calibration.md) and earlier
plan replay before making further changes. The [development queue](../../../TODO.md)
distinguishes implemented software from remaining qualification.

Start with [schema 9 and the conversion baseline](../../validation/3.0-beta.1-conversion.md). Partial sets from several locations and compatible frozen plans now support [streaming splits, moves and merges](../../guides/quickstart.md#re-encode-a-verified-set-on-dev). See the [desktop and recovery rehearsal](../../validation/3.0-beta.1-location-merge.md). Review the [group editing and measurement trials](../../validation/3.0-alpha-group-editing.md) before extending this to different metadata profiles or generations. Use reviewed temporary space to bring wider merges within the four-decoder ceiling. Exercise cancellation and restart with partial cached input. Preserve the rejection of missing inputs and the independent readback of every new package.

Resume with [the integrated scale programme](ScaleQualification.md) and [open work](../../../TODO.md). The launch and acquisition cases below are retained controls. Keep the working sidebar, shared revisions and reader limits in [the measured baseline](../../validation/3.0-beta.1-implementation.md). Do not restart completed work.

Start here. The [roadmap](../../../ROADMAP.md) sets cumulative scope. Read the [foundation decisions](Foundation.md) before implementing a production view. The [reference workbench](../../../review/workbench/README.md) sets the layout. [Interface](Interface.md) defines behaviour, [Contracts](Contracts.md) defines invariants and [Delivery](Delivery.md) defines release evidence. Keep those responsibilities separate. The comparison application at [f18ba7a](https://github.com/Julesc013/archivist/tree/f18ba7a4c25a022efbaee782ef2437c591461b72) is the comparison point. No implementation or release is claimed by this handoff.

## One workflow on dev

Start new work at **Scan a source**. Persistence is an optional scan
setting. A summary is a report on a selected scan or a deliberate
live count. Reuse the archive controls, estimator and approval checks.
[See the decision and boundaries](WorkingData.md#one-workflow-and-versioned-files)
and [the regression controls](../../validation/3.0-alpha-scan-workflow.md).
Keep the direct copy and the checked compressed file paths equivalent at
the new workspace boundary.

## What the operator settled

- **One sidebar.** Retain the dark rail, light reference body, spacing, tables, inspectors, contextual tabs, live storage bars and transient progress. Use one route list with stable screen IDs. The same rail can collapse into a drawer and the inspector can stack. Keep title, selection, keyboard order and active job intact when resizing. No second navigation layout, density picker, accent selector or separate mobile client in Beta 1. “Longhorn” meant the development reset. It has no visual or runtime role.
- **One theme button.** Follow the system on open and while no override exists. Fall back to light. Each press immediately selects the opposite light/dark appearance, including by keyboard. Label the button with the action. Keep the choice in the current session and return to system at next launch. Change semantic CSS variables only. No dialog, settings write, form reconstruction or change to an active job. Keep colour, spacing and breakpoint values separate so later changes need no business logic.
- **Portable first.** Extract once, open the platform GUI launcher, land on Sources. No terminal input, shell, project wizard or default workspace confirmation. Existing work is reachable from the project control and Jobs. Recover and external inspection are always reachable. A CLI user can run an individual command, a shell or the optional `ui` alias. Each client enters the same application independently. Preserve the existing portable runtime checks and actionable dependency errors. An installer, self-contained runtime and machine-wide configuration are separate decisions.
- **Compatibility begins at 3.0 stable.** Break pre-3.0 interfaces where it simplifies the product. Preserve published artifacts and old readers separately. The 3.x series must honour every published stable 3.x contract.

## Desktop state

Use [the desktop continuity checks](../../validation/3.0-alpha-desktop.md)
when changing retained projects, job reporting or shutdown. Keep the ordinary
workspace on disk by default, retain the last in-memory proposal until the
user closes it, and treat saved copies as explicit exports. Keep controls
reachable during long operations. A connection failure cannot establish a
terminal job state. Keep the evidence snapshot stable during live updates.
[Disk retry checks](../../validation/3.0-alpha-copy-recovery.md) cover a
forced service stop during a copy and on both sides of publication. Keep
recovery as a decision dialog with job identity, destination, matched bytes
and details on demand. [Staging and RAM restart checks](../../validation/3.0-alpha-checkpoints.md)
now cover a fresh build review after target changes, reuse of published
packages, a file limit during save and reconstruction after service loss.
A failed SQLite completion now breaks the recovery chain until a new save.
Repeat [the Linux storage exhaustion check](../../../review/scale/control_exhaustion.py)
when changing job completion or workspace import. Exercise delayed
acknowledgements across multiple windows, native accessibility and interrupted
builds across native hosts.

## Working data review

[Inventory detail and flexible package sizes](RetentionAndFit.md) now include
streaming summaries, retained offline RAM planning, late save and checked
project import. Keep the shared group editor and explicitly reviewed sampler
available through the Plan screen and interactive shell. Confirm the plan
reference survives measurement while an earlier save or discard does not.
Read the [paired results](../../validation/3.0-alpha-working-data.md)
before changing the default storage policy. Use the [candidate checks](Beta1.md)
for pressure and interruption during save, branch overrides and portable handoffs.
[Inventory and forecasting decisions](WorkingData.md) describe the design
and provider options. Compare [the full source and artifact digests](../../guides/installation.md#identify-a-development-build)
when running more than one numbered rehearsal.

## Current engineering priorities

The [compression and scaling results](../../validation/3.0-beta.1-projections.md) supersede the earlier largest-file trial and conservative-only display. Preserve file mix summaries, the sensitivity scenario, measured ZIP sizes and checked capacity as separate evidence. Include the [private installer](../../guides/installation.md) in cross-platform delivery exercises. Later beta work can ship early. Revisit storage layout and failure recovery as capabilities are added, through the RC 1 contract freeze.

Keep the [shared membership interface](../../../source/membership.py) and compare schema 9 with the [depth and owner controls](../../validation/3.0-beta.1-owner-pages.md). Retain the sparse and dense retrieval controls. Test independently decodable observation blocks next. Verify reverse lookup, cancellation and shared revisions before changing storage. Treat layout depth, preferred grouping and observed coverage separately.

Keep [the three independent choices](../../guides/scan-options.md) additive. Metadata-only scans must keep enough evidence for offline planning, source revalidation, direct staging and recovery. Cache changes must never change membership. Use the [index trials](../../validation/3.0-beta.1-index-options.md) for comparison. Repeat cost measurements for long names, directories, ordinary readers and different storage providers. Keep estimates separate from admission checks, user constants separate from observations and incomplete evidence visible. Next reduce the repeated name and per-file row costs, preserving an independently readable recovery set and testing errors at each write boundary.

## Original launch regression

Write a failing portable-launch test with isolated user directories, disposable volumes and a closed stdin. Start from an unrelated working directory. Expect the visible Sources screen with the default path discoverable and no approval. Confirm that opening the GUI issued no scan, source probe, import, media registration, resume or target write. Then select a folder, inspect the request and cancel the first saved scan. Expect zero new observations. Exercise the same review through the CLI. Capture this failure before changing startup.

The [active queue](../../../TODO.md#outstanding-operation-decisions) tracks the remaining checks for direct operations. Keep their authority and effects in the shared registry. Keep stop controls responsive. Test resolution, refusal and results through all clients. Preserve the [CLI predecessor map](commands.psv) while replacing old commands.

**Extension test.** Use the [TAR and ZIP profiles](../../validation/3.0-beta.1-compression.md) as controls. Keep legal methods, limits, cost, streaming, verification and provider availability in the same decision path for both clients. Retain the bounded 7z reader and external controls before extending the writer. A mounted target and tape image must share sealed object identities while retaining separate finalisation rules. Never infer recovery support from a writer. Keep archive method, stream wrapper, drive compression and host pacing independent. Reject combinations the reader cannot reproduce. Keep future choices out of the ordinary screens until implemented.

## Compatibility contract for 3.x

Before 3.0 stable, keep only useful behaviour and explicit test controls. No promise to import 2.x workspaces, emulate 2.x CLI syntax or perpetuate a beta schema. Never mutate unknown or previous stores automatically. Keep published releases retrievable. Mark pre-stable outputs with their exact profile and reader requirement, retain a matching recovery kit, and describe any reset between betas. Start collecting compatibility fixtures at Beta 1 so that an accidental break is detectable before stable.

At 3.0.0 freeze the public surface and the golden corpus. Every later 3.x build must consume all supported earlier stable 3.x inputs. Add fixtures for each new minor. A 3.0 reader can refuse an explicitly newer required feature before writing. Backward compatibility does not imply an older program understands future features.

| Contract | Freeze and enforce in CI |
| --- | --- |
| Commands, API and automation | Stable operation IDs, argument meanings, defaults, units, effects, structured fields, exit statuses, events and receipt meanings. Replay earlier command transcripts. Allow additive optional fields. Keep old behaviour for omitted fields. Document deprecations through 3.x. |
| Projects and jobs | Version storage separately. Test earlier projects and settings with backup, interrupted migration, rollback and explicit newer-version refusal. Earlier outstanding jobs must remain inspectable and require reconciliation where replay is unsafe. No imported authority. |
| Portable plans and handoff | Test round trips and cross-host rebinding. Retain member identity, selection, effective recipe and loss policy. Re-establish local path and device checks. No approval crosses hosts. |
| Archives and media | Retain immutable profile IDs, namespace, digests, required features and decoder instructions. Test old stable payloads on fresh readers, selective restore, kit-only recovery and missing-provider diagnostics. No change of stored meaning behind a profile ID. |
| Internal implementation | File names, private classes, rendering and caches may change freely behind these tests. Keep published host support explicit. Reserve an unavoidable public break for 4.0 with a documented recovery or transition path. |

## Implementation order and stopping points

1. **Boot and authority.** Start with the failing launch test above. Cover the default, custom and denied cases in [test_workspace_bootstrap.py](../../../tests/test_workspace_bootstrap.py), [test_source_media_policy.py](../../../tests/test_source_media_policy.py) and new extracted-launch tests. Keep standalone reads independent. Wire the real shell to status and the picker.
2. **One real scan.** Implement the shared request, disclosure, cancellation and receipt through Sources and CLI. Reproduce the 4,405-byte missed leaf, wide timestamps and low-space stop. Verify coverage through open and recovery. Compare repeat-plan time in isolation. Use [test_workshop_io.py](../../../tests/test_workshop_io.py), [test_scan_frontier_v24.py](../../../tests/test_scan_frontier_v24.py) and [test_automatic_packing.py](../../../tests/test_automatic_packing.py) as controls.
3. **One recoverable set.** Establish foreign PAX and ZIP reader fixtures, then implement the mixed revision, stage, interrupted copy and clean-host restore in [Delivery](Delivery.md#first-development-sequence). Keep hashes, metadata outcomes and physical location receipts distinct.
4. **Finish parity by task.** Transfer remaining screens and commands in reviewed increments, then delete obsolete branches and tests of obsolete appearances. Keep behavioural cases. Verify the actual package, including all static resources, at each boundary. Commit tests, implementation and operator guidance together for each outcome.
5. **Qualify.** Run the [candidate matrix](Delivery.md#qualification-matrix), including all nine native handoff cells. Record actual results and remaining unsupported profiles. Native controls, physical storage and real workload claims require corresponding evidence. Only an explicitly authorised, qualified candidate can be published.

Start with the tests and the smallest working path. No whole-tree rename, universal plugin framework, installer, top-tab variant, new distributed service or second planning cycle is required.
