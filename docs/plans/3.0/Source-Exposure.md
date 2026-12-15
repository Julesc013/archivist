# Minimise time on the original disk

Design for the [3.0 workshop](Workshop-Decision.md) · 15 December 2026 · Proposed until verified. The [measurement note](../../validation/acquisition-study.md) separates timing of a warm filesystem, importing an existing inventory, archive construction and physical-device work.

## What to optimise

Finish the **last necessary operation on the original** as early as safely possible. Measure from attachment to last source I/O, intervals requiring the source, total source bytes and opens, idle time awaiting people, seeks or proxies, total elapsed time to a durable second copy and time to independent recovery. Report CPU, RAM, disk activity and spooling cost alongside them. An interval with no application reads does not establish spindle stop. Only a measured host/device signal can establish actual spin time. Archivist does not control spindle power in this design.

Use this priority order when results conflict.

1. Preserve the original, every readable byte and evidence of gaps. No overwrite or false completion.
2. Reduce repeated reads, unsafe restarts, lost progress and time with the original needed.
3. Meet the workspace, staging and memory budgets. Stop before the control store fills.
4. Improve elapsed throughput and operator effort without hiding work on another disk.

### Choose a route before touching the source

| Source assessment | Default proposed route | What must be visible |
| --- | --- | --- |
| Apparently healthy, stage available | One metadata walk, plan from records, one payload pass into the selected encoder with simultaneous file hashing | Optional scan hashes and compression samples off. Show when the original is still needed. |
| Expensive to keep attached but readable, ample independent scratch | Evaluate one forward acquisition to an immutable, checked local working copy. Plan, compress and retry from that copy. | Requires independent storage up to the selected original data plus stage and overhead. Preserve identity and gaps. Demonstrate a material benefit before implementing a new spool. |
| Suspected damage, repeated resets, unusual sounds or irreplaceable sole copy | Pause the routine workflow. Decide whether professional recovery or a separate recovery image is appropriate. Work from the verified clone or image. | A file walk can cause many seeks. Compression is not recovery. Never run benchmarks, write tests, repairs, repeated retries or a discretionary hashing pass against that original. |
| No current access, saved observation available | Offline browse, grouping, compression policy, estimate and command inspection | Mark stale or unknown freshness. Never imply live coverage or allow build without revalidation. |

A deliberately chosen filesystem walk is a metadata operation. It still causes device reads. Directory enumeration may touch large amounts of metadata, and ordinary operating-system mounts may update it. Keep control files, logs, database journals, compression temporary data and restore scratch on positively identified other storage. Preserve [whole-media protection](../../specs/22-write-authority.md). A missing protected source currently can block subsequent writes. A disconnected phase needs an independently validated transfer authority with recorded exclusions and proof of destination separation. Do not lift protection just because a sealed set exists.

## Shorten the critical path

| Step | Original required? | Optimization and stop condition |
| --- | --- | --- |
| Choose control location and review roles | Only for explicit identity checks | Validate independence and write capabilities before allocating a new workspace. Tell the operator before long work if later disconnection is unsupported. |
| Inventory | Yes for direct scan, provider dependent for an index | Stream entries, record provenance and exceptions in bounded batches, avoid contents and unnecessary drive wakeups. Start with one reader per known rotating device. Multiple partitions or paths may share one device. |
| Reconcile and plan | Aim for zero original reads | Finalize using the captured snapshot. Close enumeration handles. Keep the original mounted if required by the current protection contract. Offline eligibility needs explicit proof. Avoid repeated storage inspection while dragging, sorting, opening help or editing limits. |
| Build | Yes for direct source, no for an independent validated capture | Read each eligible file in bounded blocks. Hash the actual file stream as it enters the archive, check identity and changes, limit backpressure and publish checked groups. Flag which package must be reread following interruption. |
| Verify stage and copy | Stage only for payload | Use saved digests, close/reopen checks, fresh capacity and identity at the target. Gate physical removal separately. Do not reread original content as a default comparison. |
| Verify replica or recover | Selected replica and independent evidence only | Use sequential order where beneficial. Verify from a newly loaded copy or another reader when requested. Require no original, installed application or workspace for sealed recovery. |

**Observed hotspots to investigate first.** In [inventory.py](../../../source/inventory.py) every queued directory goes through [no_links](../../../source/util.py), which rechecks the ancestor chain. The current walk avoids recursive Python calls, yet repeated prefix checks can still dominate. The first performance experiment is a descent anchored to a verified directory handle on systems where the semantics are enforceable. Revalidate root and attachment, child identity, no-follow behaviour, filesystem boundaries and reparse policy at use. Bound open handles and disk-backed frontier. On reopening a closed ancestor, check every needed binding. Account for swaps, renamed parents, cross-mounts, a detached root and permission changes. A lexical path cache alone provides no safety. Keep the current checked path where an alternative cannot demonstrate equivalent refusal. No automatic OS registry edits.

Separate enumeration time from normalisation, SQLite insert/index cost, reconciliation, aggregate calculations and UI dispatch. Profile the hottest phase independently from timing. Evaluate one transaction-size change at a time against power loss, cancellation, memory and peak journal usage. Do not skip durable boundaries, switch off synchronous writes, cache mutable approval, disable source guards or mask a database error to improve a graph. Validate empty files, empty directories and missing values independently from zero bytes.

Treat integrated compression as one option. If downstream compression or tape pacing would hold up the original, compare a local straight-through spool with direct TAR and bounded Zstandard. Charge spooling for extra storage writes and readback. Benchmark uncompressed, gzip and Zstandard on text, mixed, already compressed and incompressible data. Do not pre-read the source merely to tune a compression ratio. A healthy staging SSD, slower HDD, loaded shared SAS controller and FC topology are separate cases. Choose concurrency from observed independent devices, never the count of mount points.

## Deep and damaged trees

- Distinguish long components, long full paths, deep acyclic paths, hard links, symbolic links, junctions, reparse points and mount cycles. Repeated directory names alone are legal. Track ancestry by validated object identity with bounded memory. Default to no link traversal and no mount crossing. Report exclusions and unidentified boundaries.
- Exercise real depth at 32, 64, 128, 256, 512 and 1,050 levels with short names. Separately test paths spanning 259, 260, 261, 1,024, 4,095, 4,096 and longer bytes or native code units. Record which host API accepted creation and actual enumeration. Test the packaged Windows executable with and without long-path capability, UNC, Unicode, extended path forms and short-component limits. Retain the exact native name separately from any portable display or escaped representation. No automatic shortening, normalizing together or renaming the original.
- The Windows long-path configuration has application and operating-system requirements. A supported scan does not prove that restore, shell invocation, extraction tools or a different filesystem can materialize the same path. Require an explicit reversible export mapping or refuse the affected restoration before writing. Record the original and the reason. Exercise the reader with a destination root longer than the source root.
- Preserve the [RC1 timestamp investigation](../../validation/rc1-field-replay.md). Store valid source timestamps as checked values with source unit, precision and semantics. For a new schema evaluate signed seconds plus bounded fractional nanoseconds, with raw lossless representation for unsupported values. Keep full-width opaque IDs and unsafe-for-JavaScript integers out of floating-point fields. Reject impossible totals, malformed records and lossy conversions. A partial observation never silently becomes a complete backup.
- One unreadable file or subtree can leave a useful inventory. Continue safe siblings, record gaps and affected identities, show a distinct incomplete result. A disappearing volume, repeated transport resets, loss of authority or failing control store stops the affected operation. Default to no automated repeat of a damaging read. Only retry after positive reconciliation and review. An explicit salvage scope is a separate operation and never upgrades an incomplete original to complete.
- Preserve committed evidence at durable package boundaries. A partial TAR stream is not an independently recoverable checkpoint. Compare smaller packages against restart cost, more seeks and media overhead. Test cancellation while waiting on a child process or kernel I/O. Do not promise a hard interrupt deadline for an unresponsive device.

## Windows, Everything and Linux

A speed comparison must use equivalent scope. The [existing contract](../../specs/12-settings-and-acquisition.md) makes the filesystem the default. Keep it the default until measurements justify a change. Offer an explicit index when already available. Never start a second full scan after a partial indexed pass without disclosing the reason, expected cost and effective policy. Preserve required-mode refusal and auto-mode provenance. Use existing saved values intentionally.

| Mode | Separate clocks and checks |
| --- | --- |
| Windows direct | Native packaged GUI, CLI and application. Same drive, mount, policy, path depth, power state and file count as indexed cases. |
| Windows cold index | Provision or refresh an isolated supported index only on healthy fixtures. Include initial crawl, provider storage, update latency, query, export, import and reconciliation in the total. |
| Windows warm index | Record provider and ES versions, instance, volume identity, index age, exclusions and loaded state where available. Query/export time is separate from the earlier indexing work. |
| Existing EFU | Parse a checked immutable export. Count missing, stale, excluded and duplicate rows. Report snapshot age, raw export size, frozen temporary copy and SQLite growth. No live coverage claim. |
| Linux direct | Reuse the same physical test disk and record actual NTFS driver or FAT/exFAT mount, options and kernel. Include ext4/XFS controls separately. |
| Interrupted or stale index | Compare required, explicit report, reconciliation and automatic fallback. A changed item, omitted root or switched volume must never be certified from an index hit alone. |

Cross each relevant mode with NTFS, exFAT and FAT32. Include excluded paths, case collisions, missing timestamps, daylight-saving boundaries, alternate streams where supported and unexpectedly deep Windows subtrees. On FAT32 keep every generated file within the actual per-file limit. Test a target over that limit with an expected refusal. Do not generate a nominal 100 GB single-file fixture on FAT32. Everything's NTFS, FAT and folder indexing methods differ. Their supported availability is a property of the installed release and configuration. Never infer full freshness from a successful ES call.

For each comparison freeze a **separate** oracle of expected relative paths, types, sizes, time granularity, unresolved identities and declared exclusions. Compare set differences and byte totals, then run one checked build and independent recovery. A fast run missing one required file fails.

## Workspace admission

The workspace is separate from stage, replicas, extraction output, an optional spool, the Everything database and any recovery image. Show a range, its basis and current free space. Estimate from observed counts, directory and name lengths, profiles, issues and planned revision count. Use the [measured example](../../validation/acquisition-study.md) only as a starting point. No initial full walk just to calculate an ETA. Before counts exist, say unknown. A first bounded batch should start refining the projection. Separate fixed overhead from per-entry cost. Include raw exports, snapshot copies, the high-water mark of journals, temporary indexes, history, retry state and the user's reserve. Account for shared backing storage once.

Re-evaluate after each checkpoint and before expanding coverage or revising large plans. Allow a clean pause while there is room to record status. Keep space for the final checkpoint, detect free-space loss and ENOSPC, and degrade the displayed prediction rather than risking the only source. Never auto-prune observations, silently shorten logs required for recovery or spend the reserve to keep scanning. Verify stage admission against actual sizes, object limits and credible overhead. A software estimate of compression cannot authorize a write beyond available capacity.

## Primary references

[Windows path handling](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation) · [Everything indexing](https://www.voidtools.com/support/everything/indexes/) · [Folder indexing](https://www.voidtools.com/support/everything/folder_indexing/) · [ES interface](https://www.voidtools.com/support/everything/command_line_interface/) · [GNU recovery guidance](https://www.gnu.org/software/ddrescue/manual/ddrescue_manual.html).
