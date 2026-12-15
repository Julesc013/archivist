# One application from scan to independent recovery

[3.0 decision](Workshop-Decision.md) · 15 December 2026 · Design for the next implementation. The following screens, new comparison choices and durable unchecked state are proposals. The [published operation contract](../../specs/23-operation-explanations.md) and [V2 copy rules](../../specs/04-safety-rules.md) remain in force today.

## Replace the user interface in full

Use the [accepted offline study](https://github.com/Julesc013/archivist/blob/dev/review/rc2-reset/concept.html) for layout and [interaction requirements](../2.5/rc2-workflow.md) for behaviour. Adapt the visual proportions to real workloads. Keep a single thin header with the current project and jobs, compact task navigation, one local status area and **Show commands** next to the current action. Avoid a welcome dashboard. Start work in place. Maintain a stable content origin when jobs update. Avoid stretching buttons to the height of their containers. Use native control semantics, legible spacing and one size unit by default. Show exact bytes and both SI and IEC equivalents on request.

| Task | Persistent view and next action | Only when relevant |
| --- | --- | --- |
| Open | Workspace location and intended writes. Review, open or **Recover existing archive**. | Inspect a handoff, manage a workspace or resolve a permission problem. Never create a database on the protected source by default. |
| Source | Choose folder or volume, show method, scope, read cost and **Scan**. After success show count, coverage and **Review plan**. | Import an inventory, explicit index settings, hashing, snapshot, reconnect, browse or retry. For a suspect disk show lower-read alternatives before starting. |
| Plan | Default grouping immediately, package list and selected contents side by side. Show total, gaps and maximum. **Review staging**. | Edit limits and presets, format and compression, membership, sequence and media fit. Local errors show the rule and the affected items. |
| Stage | Name the source, stage, protected locations, estimated and free space, code path and required review. **Build archives**. | Progress by package, current file, bytes read and written, last durable completion, blockers and safe stop. Label it a retained first copy. |
| Copy | Pick a completed set and an eligible medium. Explain reload or finalization requirements. **Copy to [name]**. | Multiple media, stage verification, compatible subset rules, fresh identity review, resume, optional later readback. A second progress display begins at zero for the copy. |
| Recover | Open a staged set, replica or independent kit directly. Choose **Verify**, **Compare** or **Restore** in one shared view. | Show actual dependencies, missing members and media order. Restore needs new output, safe scratch and a separate review. |
| Jobs and tools | Task-local progress plus a global queue with last checkpoint and history. | Media capabilities, diagnostics, settings, import/export and reports open only on demand. Background drafts live under the relevant task. |

No mandatory configuration checkbox. Use a single explicit action for the current operation. Preserve safety reviews for each distinct change of authority. Use inline controls to edit and compare, short modal dialogs for a bounded decision, and a returnable page for large selections, long output or recovery. Keep a keyboard path for everything. At narrow widths the detail pane becomes a drill-in with selection and scroll restoration. Empty states occupy the space needed for the next action. Never leave six empty tables waiting for data.

**Plan editing.** Use [the exact packing cases](../2.5/rc2-packing.md). Combine compatible small root files and folders, then absorb a remainder into a fitting normal group. Respect boundaries, pinned groups, source separation, encoding, minimum, target, hard maximum and media overhead. Explain when a small group cannot move. Directory metadata is shown separately from payload. Minimum is a preference and does not authorize dropping an entry.

Offer presets with editable numeric values and synchronized accessible sliders where a useful finite range exists. Reject contradictory limits. Keep logical size, forecast encoded size, sealed size and usable device capacity distinct. Format choices are capability driven. Show PAX TAR with supported compression and costs. Never imply that an unavailable encoder will run. Offer Move, Split, Merge, Add, Remove, Replace, Change order and Undo with a preview of the affected paths and sizes. Add or replace from a new observation when necessary. Removing a group needs a redistribution or an explicit scope change. Create a new revision, never edit a built set or an approved operation in place. Distinguish display sort from written sequence. Reject silent loss, duplication and untracked dependencies.

**Failure handling.** On scan failure name the current source and failing field or path, how much was safely recorded, and the next safe step. A previous success stays in history. It cannot stand in for the failed attempt. Separate an unknown total from zero. A stale callback cannot change the visible project, status or selected plan. Persist job identity, attempt and checkpoint. On restart reconcile the actual stage or medium before offering a retry. A stopped worker, closed tab and cancelled operation are different observations.

## What will run?

A consistent disclosure at the point of action works in all views, including empty, unavailable and interrupted states. It also appears in the approval and job history. The CLI exposes the same explanation. Merely opening a disclosure cannot start a scan, enumerate a mounted volume, write a temporary file or change approval state.

1. **Summary.** Name exact inputs, outputs, current values and their origin, expected reads and writes, irreversible effects, dependencies, estimated scratch, approvals still required and known blockers. State which checks will need a live disk. Preview is passive. Explicit preflight is a separate operation.
2. **Run in a terminal.** Use the resolved installed launcher or portable interpreter and script. Render the same normalized operation for the chosen host. Offer Copy command and Save operation. Include working directory, workspace, target OS, current version, prerequisites and prompts. Show decoded values adjacent to any encoded argument. Never copy an approval, secret, private token or assumed confirmation. Explain clipboard sensitivity for names and paths.
3. **Implementation details.** Show actual tool and argument boundaries where resolved, stdin/stdout connections, working directory, temporary outputs and library operations. A native archive stream, SQLite transaction or file descriptor has no honest standalone shell line. Mark contingent values and give the complete Archivist invocation. Do not present a compression command as a substitute for recording membership, sealing or publication.
4. **After execution.** Retain description ID, normalized inputs, effective version and environment, actual sanitized helper arguments, exit status, byte counts, events, checks and output identities. Make differences from preview explicit. If an effective setting, selected object or authority changes, expire review. Never authorize a changed write with a copied description.

### Concrete starting point

Use [the existing serializer](../../../source/operation_explanation.py), [reviewed invocation](../../specs/24-portable-handoff.md) and the existing application boundary. POSIX uses `invoke --intent-json`. Windows PowerShell 5.1 and PowerShell 7 support the encoded intent transport `invoke --intent-base64`. Exact available launchers and shell support must come from the running installation. The current file route uses bounded UTF-8, at most 192 KiB. A real previously exported operation can be invoked from the portable directory in this form.

```sh
python3 archivist.py invoke --intent-file /safe/export/local-build.intent.json
```

This is an example path. A production copy button supplies the actual path and launcher. Export is itself a reviewed write. Invocation can still ask for workspace review, current identity and operation approval. A saved intent is a recipe for fresh execution. References to local scans and plans require that workspace. A move to another host requires checked handoff, rebinding and a newly described local command. Large selections require a stable, bounded reference bound to immutable membership. If the shell, file, host or feature cannot represent the request safely, disable only the affected copy option and explain the alternative. Never truncate.

**Parity test.** With a disposable project, change one control, describe the action from HTTP and CLI, compare normalized fields, then execute the copied command in a fresh process against an equivalent isolated fixture. Compare effects, refusals, receipt semantics and restored bytes. Exercise spaces, quotes, punctuation, Unicode, literal newlines where legal, long paths, missing tools, obsolete commands and shell length limits. Repeat on real POSIX and native Windows shells. Disable stale approval reuse. Do not issue a live write simply to preview a command.

### Operation inventory

[The map](operation-surfaces.csv) covers the **148** application names in this baseline, 93 classified read and 55 write, plus **eight** independent lifecycle descriptions. Thirty application entries are preflight partners for the 118 grouped operations. Pair each with its action's home and show the reason when unavailable. Registry classification is not a physical I/O cost or permission guarantee. Many rows describe internal services. They do not need their own button. On each replacement, reconcile the inventory with the live registry, review action and coverage tests. Record a replacement or explicit retirement for every name, including background and standalone paths.

## Compare and recover with the same engine

The initiating screen supplies a set, a location and a suggested task. Recover owns one chooser, comparison engine, progress component and result detail. Valid comparisons use a typed reference and observation. Store the actual direction of reads and which evidence was trusted. Never imply that matching copies prove authenticity if both derive from the same corrupt reference.

| Operator choice | I/O and reference | What a match establishes |
| --- | --- | --- |
| Inventory only | Names, types and metadata with explicit exceptions. Hashing before build is off by default. | Observed coverage at a time. No content guarantee. |
| Hash while building | Digest the original stream being archived plus encoded output as required by the format. | Evidence of the bytes accepted during construction. Does not independently re-read the original. |
| Verify stage | Reopen stage, validate manifests and kit, read and decode members against construction evidence. | Observed stage contents and closure. State unaudited metadata or exclusions. |
| Compare original and stage | Optional extra read of a positively identified original and decoded members, or use trusted saved source digests and state their age. | Logical path, scope, file or stream content, and selected metadata agree. Compare source bytes to decoded files, never the TAR container. |
| Read tape against stage | Reference immutable stage hashes or freshly read stage objects. Read the identified tape, ideally after remount. | Exact copied objects agree for the selected scope. Treat location-specific receipts separately. |
| Read stage against tape | Established tape manifest or a fresh tape read is the reference. Read stage and optionally both media. | The current stage matches the specified tape evidence. No automatic replacement if they disagree. |
| Verify replica alone | Load an independent trusted receipt if available. Inspect media and decode against its own manifests if external evidence is absent. | Identify self-consistency separately from comparison to prior trusted evidence. A sampled check covers only the sample. |
| Recover | Use the standalone kit with original, workspace and stage unavailable. Restore to a new empty target and compare to an independent expected inventory. | Selected files are usable on the tested host and destination with recorded limitations. Full-set claims require full coverage. |

Use the same checks for disk, LTFS and other eligible readers. Compare the correct representation, use bounded sequential streams, and include missing and unexpected objects, duplicate paths, empty dirs, links, streams, metadata fidelity, unreadable members, physical ordering and scope completeness. Treat missing evidence as unknown. On mismatch retain both sets, identify the first affected object, stop automatic cleanup and offer a separately reviewed recovery path. Do not infer which copy is good merely from the comparison direction.

### Optional checks without false completion

Keep existing V2 guarantees intact. V3 can offer **Verify now** (recommended), **Later** or **Leave unchecked** for additional destination reads. A person may stop indefinitely after writing. Distinguish this from a verified backup. Required validation of identities, bounds, write results, membership, durability, format obligations and no-replace publication always runs. The first slice retains fully verified staging. Optional prehash, a second source pass, full replica readback, remount verification and recovery trials are distinct choices. If the operator requires no digests whatsoever, a separately designed plain export would need different claims. Never call it a sealed AP20 archive.

Persist an append-only observation for set ID and revision, scope digest, location, media and attachment identity, attempt, timestamp, method, trusted reference, files and bytes examined, errors and outcome. Derive state from compatible observations rather than a single success flag.

- **Interrupted or finalization unknown** blocks reuse until the observed objects, publication and media state are reconciled. A writer exit alone does not prove durability.
- **Written · unchecked** requires confirmed write and required finalization. Queue no surprise reads. Keep Verify available after restart, even if Later was declined. Never issue a V2 verified receipt or permit stage retirement from this state.
- **Checked** names the actual extent, such as encoded bytes matched, contents decoded, remount readback passed or restore demonstrated. Checking one package cannot promote the whole set. Require the appropriate verified closure, independent replica and explicit existing retention review before reclamation.
- **Changed, incomplete or mismatch** dominates a previous success for current use. Keep past observations intact. Resolve identity and scope before attempting another check. Never repair or delete automatically.

A readback on the same mount can encounter cache. Finalization, safe detach, verified reload and independently restoring elsewhere are distinct claims. Show them separately. Do not display “Safe to unplug” based only on the progress bar. Retain the [LTFS lifecycle](../../specs/20-ltfs-lifecycle.md), [retirement rules](../../specs/17-staging-retirement.md) and [write protection](../../specs/22-write-authority.md).

## Storage by capability

Keep physical transport, drive model, cartridge identity, recording format, mounted filesystem and permissions as separate facts. An HBA is not a filesystem. Test the actual operation with the exact stack. Unknown means inspect or refuse until proved. Record read, seek, append, rewind, maximum object, capacity, safe create/no-replace, durability, media-change detection and scratch behaviour separately. Marketing capacity is never free space.

| Medium or path | Planned treatment and boundary |
| --- | --- |
| USB SATA, SAS disk, HDD, SSD, removable flash | Source if safely enumerable. Stage only with a durable, readable, seekable, independently identified filesystem and sufficient space. Test loss, replug, reused paths and shared controllers. |
| NTFS, exFAT, FAT32, ext4, XFS | Qualify each OS, driver, mount and role separately. Respect the [FAT32 file-size limit](https://learn.microsoft.com/en-us/windows/win32/fileio/filesystem-functionality-comparison) and reject oversize objects before writing. Never assume sparse, stream, case or timestamp fidelity. |
| SAN LUN, network share or virtual volume | Distinguish block attachment from a remote filesystem. Require proven identity, shared-backing separation, reconnect, durable create and publication semantics. Refuse uncertain writable paths. |
| LTO-7 LTFS over SAS or Fibre Channel | First two independent physical pilots, with a SAS staging disk. Test common HBA contention separately. Include end-of-medium, retained stage, finalization, reload and standalone restore. Never fall back to raw writes. |
| Other LTO generations | Current [profiles](../../../source/media_profiles.py) model generations 1–10, distinguish read from write and disallow LTFS for generations 1–4. Include M8 and WORM restrictions. The current two generation-10 capacity presets share the density label L10. [IBM documents LA as 30 TB and PA as 40 TB](https://www.ibm.com/docs/en/storage-deep-archive/1.3.0?topic=drives-lto-tape). Preserve both actual identifiers separately from capacity and drive generation. Check [drive/media compatibility](https://www.lto.org/lto-generation-compatibility/) and installed firmware, driver and recording mode. No eligibility from a barcode alone. |
| Raw LTO, DLT and Super DLT | Treat as distinct sequential adapters, each requiring an explicit format, block limits, filemarks, EOM handling, durable catalogues, rewind, interrupted writes and independent reader. [Current raw design](../../specs/09-raw-tape-design.md), Linux helpers and file-backed simulations are engineering controls. Unformatted media never triggers initialization. |
| Optical, floppy, small removable and write-once media | Read when supported. A mounted writable folder must still prove capacity and safe publication. Mastering/finalizing, multi-volume spanning, loss of one volume and write-once media require separate contracts and restore trials. Refuse an impossible fit. |

Sequential output normally consumes a retained stage. A tape, optical target or removable disk is not assumed to support random-access staging. A medium may be a source, staging candidate, replica or restore target only for independently proved operations. Do not route a fragile original directly into an unvalidated sequential writer.
