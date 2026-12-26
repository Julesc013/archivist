# Directory-aware plans and compact observations

21 December 2026 AEDT · Beta 1 implementation sequence · Proposed internal representation

[Measured ownership trials](../../validation/3.0-beta.1-owner-pages.md) · [Schema 7 measurements](../../validation/3.0-beta.1-compact-runtime.md) · [Earlier SQLite ledger](../../validation/3.0-beta.1-index-bytes.md) · [Scale architecture](ScaleArchitecture.md) · [Qualification](ScaleQualification.md) · [Delivery](Delivery.md)

## Decision

Keep the exact observation and the single streaming writer. Use directory summaries to avoid repeated planning visits, store a selection as a few spans when possible and expand it lazily from frozen observations. Begin with compact SQLite keys. Trial bounded compressed leaf blocks separately. No release depends on inventing a new archive format.

A directory shorthand is a promise about **which previously observed entries** to include. Passing a live folder to a recursive external archiver would silently admit new files, miss removed ones, walk links or mount boundaries differently, bypass exclusions and skip observed identity checks. Never do that for an approved Archivist plan. A future live capture would need a different coverage contract. It is outside Beta 1.

## Three independent controls

| Control | Meaning | Proposed operator behaviour |
|---|---|---|
| Outer directory depth | Maximum original anchor components outside the archive on a hierarchical destination | Keep `--outer-depth` and default 4. Zero is flat below the mandatory namespace. Use the same inventory bound as grouping and check actual destination paths. Show the actual resulting path. |
| Grouping | Which intact observed branches to prefer | Keep automatic largest-fitting subtree by default. In advanced options, optionally set **Prefer grouping at depth**. A value is a preferred boundary, independent of outer depth and the existing byte threshold `--keep-whole`. |
| Scan and archive fidelity | What was observed, excluded, read and sealed | Always visit all required entries or consume an independently proven complete index. Keep original components inside the archive. Never use either depth control as a scan cutoff. |

A depth is a count of source directory components below the selected root. The root is depth 0. Example with `A/B/C/D/E/f` and grouping depth 4. Offer the subtree rooted at `D` as a unit. Files directly in `A`, `B` or `C` still need assignments. At outer depth 2, a package anchored at `D` has the original prefix `A/B` outside it. At outer depth 16, that anchor contributes only four components. The restored relative path stays `A/B/C/D/E/f`. A mixed package uses its common safe anchor. Surface when pooling shortens that prefix. A raw sequential stream has no destination directories, so only its catalogue projects that view.

A group that exceeds member, header, allocation, format, volume or per-object limits must split further or report an indivisible oversize file. Pool small compatible units locally, then allow a fitting host elsewhere in the same approved scope. Keep the existing 88 MB residual case. An under-minimum remainder needs a visible reason. Keep empty directories and directory metadata independently recoverable. Fragmentation, package limits and hard boundaries outrank preferences.

Before extending depth beyond 32, change policy, settings, CLI, GUI and serialized request validation together. Preflight the actual encoded paths including prefix, namespace, package ID, temporary and reader suffixes, target rules, collision handling and restore support. Offer an explicit shallower layout if necessary. Preserve the recorded choices. Never silently truncate a component or flatten a selection. Cover 0, 1, 4, 16, 32, 33, 256 and the provider boundaries.

## Current costs to remove

1. `store.py` already keeps a parent key and a single component per node. The name also participates in a uniqueness key and a child-browsing key. Retain uniqueness, seekable ordering and collision checks when consolidating them.
2. `inventory.py` already aggregates bytes, counts, cost, text totals and ordered metadata digests. Extend these records instead of adding another walk of the source.
3. `planning.py` selects whole subtrees but `add_subtree` expands them into member rows. `packing.consolidate` adjusts membership. `_measure_group` streams each row, reconstructs its path, tests namespace limits and feeds a flat digest. Dropping member rows alone leaves that final walk.
4. Schema 5 already shares unchanged package membership. `_detach` can copy an entire touched package. Replace that unit with affected immutable pages, with a durable reference from each revision. Retain the previous root for undo.
5. `artifacts.py` slices the anchor for physical layout and streams each file to staging. Preserve the checked source open, change checks, optional comparison with scan-time SHA-256, mandatory in-stream member hash, readback and independent reader.

## Byte budget by field

The [measured header and body ledger](../../validation/3.0-beta.1-index-bytes.md) gives the existing column order and all eight option combinations. The following widths are **candidate marginal costs**, not a guaranteed minimum or a replacement for a real schema trial. Zero means shared, implied or exactly derivable. Prices below exclude shared structures, versioning, escape tags, checksums, validity maps, padding and indexes unless stated. An optional field needs a way to distinguish unavailable, omitted and present values.

Use unsigned base-128 variable integers where profitable. V(x) costs one byte at 0–127, two at 128–16,383, three through 2,097,151, up to ten for unsigned 64-bit values. Fixed-width columns can be cheaper to access. For k equally addressable states, a packed fixed-width code needs ceil(log2 k) bits. A single state can be implied. Delta streams need restart points and checked arithmetic. Never narrow a source value just to satisfy a target.

| # | Current field | Proposed storage in the exact index | Reason and boundary |
|---:|---|---|---|
| 1 | id | 0 B within a dense page | Derive from part, starting ordinal and slot. Keep a mapping if persistent external handles require it. |
| 2 | snapshot_id | 0 B per leaf | Bind part and revision to the full observation identity once. |
| 3 | parent | 0 B in a same-parent run, otherwise V(local ID) | Store explicit directory parent edges. Preserve the distinction between aliases and objects. |
| 4 | name | L exact bytes plus V(L) before compression | Try shared prefix length and suffix length plus unmatched bytes with restarts. Use a raw escape. Preserve spelling, encoding and exceptional code units. |
| 5 | kind | 0 B homogeneous, 2 bits for four kinds | Separate special records. Do not follow a link to simplify it. |
| 6 | size | 0 B constant block, otherwise V(size) or fixed 8 B within range | Use checked totals wider than individual sizes. Keep logical and allocated sizes distinct. |
| 7 | mtime_ns | 0 B common, delta or 8 B signed within range | Preserve precision, availability and out-of-range evidence separately. |
| 8 | ctime_ns | 0 B shared or equal under an explicit rule, else delta or 8 B | Retain provider semantics. A creation time cannot stand in for a change time. |
| 9 | mode | 0 B common, otherwise dictionary code or native integer | Needed for checks and requested fidelity. |
| 10 | device | 0 B common, else local reference | Preserve volume and mount changes. No global assumption of a single device. |
| 11 | inode | Delta, 8 B or 16 B native ID where applicable, or tagged provider bytes | Preserve full width and availability. Multiple names can share one object. |
| 12 | attributes | 0 B common or absent, otherwise packed flags or provider value | Special and offline attributes can change eligibility. |
| 13 | eligible | 0 B all eligible, 1 bit dense or sparse exceptions | Retain exclusion code, evidence and affected identity separately. |
| 14 | extension | 0 B derived, or dictionary code plus shared exact suffix table | Keep checked by default. Derivation must match current leading-dot, case and suffix rules. |
| 15 | class | 0 B derived with frozen classifier, or 2 bits for three current classes | Classification changes must never silently alter an approved recipe. |
| 16 | sha256 | 0 B off, 32 B raw per present digest | Independent content evidence. Render hex at boundaries. Keep mandatory staged hashes in recovery media. |
| 17 | inferred | 0 B homogeneous or 1 bit | Imported missing parents remain distinguishable from observed folders. |
| 18 | total_bytes | 0 B on leaves | Derive eligible leaf value. Persist checked directory sums. |
| 19 | total_files | 0 B on leaves | Derive from kind and eligibility. Persist directory counts. |
| 20 | total_cost | 0 B on leaves if reproducible | Derive from exact path and format rules. Cache versioned directory costs. |
| 21 | text_bytes | 0 B on leaves if reproducible | Derive from frozen classification and size. Cache directory sums. |
| 22 | digest | 0 B uncached leaf or 32 B cached leaf | Retain directory roots and verify derivation. Metadata digests have a different purpose from content hashes. |

**Worked example.** A 42-byte name plus one length byte, a two-byte size, two independent eight-byte times and an eight-byte object ID cost 69 B before shared overhead. Add 1 B for a cached suffix code if the block dictionary allows it, 32 B for a cached metadata digest and 32 B for a content digest. That example becomes 134 B with all three. It is neither a lower bound nor a forecast. With a billion such files and a 75 GB total budget, even 69 B leaves just 6 B per entry for directories, indexes, journals and scratch. The all-options example cannot fit that budget without further compression or additional approved storage.

Do not price a digest by hex character count after switching to raw storage. Do not charge enabled optional columns for excluded rows with no digest. Include missing-value maps and sparse exceptions. Keep the current estimator calibrated to the deployed layout until the replacement has measured errors. Surface unknowns and additional working space for journals, spill, stale readers and compaction.

## Data flow and costs

Use N entries, L total recorded component bytes, D directories, H maximum depth, R owner runs, P packages, K returned entries and B payload bytes. Costs below are design targets unless marked current. Include the length of any path actually rendered. Do not infer a worst-case bound from the repeated names in one benchmark.

| Operation | Target time | Additional space and remaining work |
|---|---|---|
| First complete filesystem observation | At least Ω(N + L) to consume explicit names | One exact entry per name in the general case. SQLite maintenance or sibling sorting can add comparisons. Use bounded batches, a bounded path stack and spill with approved limits. |
| Display saved totals | O(1) once a summary is loaded | Persist summary per directory. Lookup by key still has an index cost. |
| Locate owner of eligible entry | O(log R) for sorted spans plus bounded page decode | Check both the predecessor start and exclusive end. Absence may be a gap. |
| Page through a directory | O(log N + K) plus decoded bytes | Seek from last key. Avoid full-count and offset scans. Bound row count and decoded bytes separately. |
| Propose a whole subtree | O(1) after loading a valid summary and contiguous range | Store a reference plus overrides. Split if a required bound is unknown. Final validation may still visit all entries. |
| Change a recipe | Reuse membership, reconsider affected packages and placement | Current flat package list still costs O(P). Revoke affected approvals, preserve sealed copies. |
| Move a single file | Target O(log R) index navigation plus touched pages and ancestor updates | O(H) propagation can dominate. Current flat digests may require rehashing both complete groups. |
| Expand a package | O(log R + matching spans + K) for runs, plus decoded bytes | Dense pages may require reading unrelated neighbours. Record read amplification. |
| Build and independent readback | At least Ω(B + N) for ordinary full data | Stream buffers and bounded queues. Include path, header and padding work. Charge reads of each medium separately. |

Arbitrary, independent names alone require storage proportional to their information content. Even one independent binary choice per entry can require N bits. A repeated directory pattern can compress dramatically. A billion unrelated names cannot in general be represented by a logarithmic number of bytes. A trusted snapshot with a proven change journal may permit an incremental update over only changed entries and ancestors. Loss of continuity invalidates that shortcut.

### Observation and planning

1. Record one observation-local directory graph with validated acyclic parent references. Stream directory entries with original component bytes. Keep a short, bounded path cache. An ordered child index should cover exact lookup, next-page navigation and uniqueness. Prove ordering and sensitivity for each namespace before removing an index.
2. Freeze a canonical traversal of eligible entries. Give files and directories separate ordinal domains for their distinct packages. For each directory store direct and descendant ranges, counts, logical bytes, maximum encoded member length, costs by supported policy version, ordered digest, exception and coverage state. Each file descendant set is contiguous in depth-first order. **Existing insertion IDs are not guaranteed to be that order.** For imported and parallel input use a checked mapping or a final bounded merge. Price the mapping and scratch first. Never assume a directory is a range from its smallest to largest row ID.
3. Fold results on directory close. A parent summary is trustworthy only when expected children and exceptions reconcile. Keep unobserved, inaccessible, cancelled and genuinely empty distinct. Record unfinished frames and spill before exhaustion. If acquisition is breadth-first, use an indexed bottom-up fold without copying every full path.
4. Plan from summaries using prefix counts, conservative format costs, maximum member constraints and compatible policies. Derive a list of spans and explicit exceptions, including any pooled roots. File sizes and path lengths can cross PAX, ZIP, compression and media thresholds. A source total alone never proves fit. When policy differs from recorded summaries, recompute from frozen records. Do not reopen the source to decide layout.
5. Reference membership by observation, eligible domain, start and exclusive end. Bind owner codes to a checked immutable dictionary and keep the reverse package-to-span or package-to-page mapping. Choose spans for runs and consider local vectors for fragmented pages. Page metadata carries counts, bounds, format version, digest, observation and revision. Pick widths from actual cardinality and provide an escape for larger groups.
6. Validate scope and exact coverage by streaming ordered eligible keys against expanded assignments, detecting omissions, duplicates, excluded entries, unknown owners and foreign observations. Keep verification before first use of imported or repaired state and before sealing. A summary cannot vouch for itself.
7. Reuse the existing group digest and order initially. To skip the flat path-hashing pass later, define a separately versioned identity with unambiguous component encodings, child order, namespace, selection, exclusions, recipe, range bounds and counts. Test independently against expanded assignments. A concatenation of subtree hashes cannot reproduce the existing flat hash. Keep output identity tied to the exact stored member ordering.
8. Hand the checked manifest iterator to the existing writer. Revalidate each opened member against the recorded observation. Handle short reads, changes, remounts and cancellation visibly. A newly created file must never enter a frozen plan implicitly. Reporting all additions requires an explicit fresh enumeration. Preserve direct-to-stage streaming and source-independent readback.

### Operator contract

- Retain one existing `plan` operation and one `build` operation in both interfaces. No per-file shell command or recursive wildcard. Operation details display the actual shell-quoted command, immutable revision and summary counts. If a provider needs a list, use its qualified streaming interface or a reviewed bounded list with lossless delimiters. Never rely on unbounded argv expansion.
- The main screen shows the proposed outer path, expected package count, source passes, local headroom, unresolved coverage and exception count. Keep grouping preferences under Advanced. A storage-bar selection opens a paged inspector with explanations such as whole folder, pooled residual, capacity split or manual move. Show the original restored path next to its projected package location.
- Keep the scan independent of a later grouping choice. Changing outer depth invalidates affected physical layout reviews. Regrouping invalidates changed membership and output approvals. Neither requires rereading an unchanged observation. Never rewrite published output in place.
- An estimate-only directory summary may later be useful when supplied by a trusted system. It must be clearly labelled incomplete for exact planning, individual moves, historical comparison and audited recovery until the full approved membership is available. Do not add a second scanner for this in Beta 1.

## Next implementation order

| Order | Deliverable | Acceptance before advancing |
|---|---|---|
| 1 | Introduce a common streaming membership interface backed by current SQL. Inventory all consumers of `members`, `plan_members` and raw node order. | Same results, errors, cancellation and approvals across planning, packing, edits, history, comparison, exports, handoff, preview, build, resume, search and restore. Keep an independent expanded oracle. |
| 2 | Trial integer observation and package keys, raw digests and consolidated name indexes separately on fresh workspaces. | Reconcile every field, ordering, fingerprint, issue and ID after reopen. Compare scan time, bytes, peak memory and random lookup before retaining each change. Keep portable encodings stable. |
| 3 | Add checked directory summaries and an ordinal range backend under the same interface. Keep a test-only switch. | Demonstrate no second source walk, exact range expansion, safe history and bounded edits. Include out-of-order input and errors. Pay for mapping, reverse indexes and peak scratch. |
| 4 | Add fragmented-page fallback only if real edit results justify it. Benchmark 128/256/512 entries with decoded-byte limits. | Include random pages, every-other-file moves, more than 256 owners, single-owner and all-distinct pages, empty trees, tiny sibling pools and pooled exceptions. Compare cold and warm latency and repeated page decoding. |
| 5 | Add optional preferred grouping depth with path previews and explicit split reasons. | Keep automatic defaults. Validate directory and file selections across CLI, GUI and recovery. Exercise directory-only, one oversized file, 88 MB siblings, links, missing mounts and names that collide after transformation. |
| 6 | Integrate resource forecasts, stopped-work recovery, current-source comparison and complete end-to-end evidence. | Reboot and resume after interruption at each publication boundary. Verify a replica on another machine without the workspace, source or stage. Keep candidate qualification separate from these local probes. |

Reject a change that reduces storage by silently reducing coverage or dropping issue, time or identity evidence. Do not ship dual writers, unbounded replay chains or a second permanent catalogue. Remove the comparison backend from the product once the replacement earns its place. A blocked experiment leaves the validated path available. The remaining [active queue](../../../TODO.md) and [G1–G7 gates](Delivery.md) still apply.
