# Indexing, frozen membership and verification handoff

21 December 2026 AEDT · Implementation plan against afafeca · No product behaviour changes in this review

[Field order and all eight costs](../../validation/3.0-beta.1-index-bytes.md) · [Candidate field widths and grouping rules](DirectoryPlans.md) · [Node experiments](../../validation/3.0-beta.1-node-prices.md) · [Source-read repeat](../../validation/3.0-beta.1-source-repeat.md) · [Gates](Delivery.md)

[Current working data review](WorkingData.md) supersedes historical sample counts
and design assumptions below. The live sampler covers up to 48 nonempty files.
Schema 9 adds adaptive ownership to the earlier range representation.

## Implementation checkpoint

[Schema 7 results](../../validation/3.0-beta.1-compact-runtime.md) cover integrated steps 1–4, the preferred grouping boundary and layout preview from step 6, and a first recalibration. Keep `membership.ordered` and the set-based projections as the control. [Schema 8 results](../../validation/3.0-beta.1-range-workflow.md) add bounded ownership ranges over existing observation IDs, shared revisions and durable original comparison. Stable traversal ordinals, adaptive fragmented pages, compressed blocks and full execution and media qualification remain open. The sequence below records the original plan.

## First change

Introduce one ordered SQL cursor for the exact query currently duplicated by `planning._measure_group` and `artifacts.build_package`. Record passing controls first. The first patch must leave schema, data order, public IDs, plan hashes, archive bytes, output refusals and approval inputs unchanged. Use the current view on the same transaction. Compare ordered tuples, errors, cancellation and the exported manifest against independent expected results. Next migrate handoff. Keep independent recovery free of workspace imports.

### Consumer inventory

Resolve a logical (plan, package) to its immutable owner exactly once. Separate reads of logical membership from mutation of unpublished draft ownership. Never mix staging pools or selection tables with node ownership.

| Existing boundary under source/ | Required operation and invariant |
|---|---|
| store.py and schema.py | Preserve physical members, package_members, shared_packages and the per-connection plan_members projection. A reference is direct. Missing owners, loops or mixed local and shared membership fail validation. |
| planning.py | add_node, add_subtree, direct and split_by_count create assignments. _measure_group and finalize consume them. Preserve the current package and node ordering. _clone_plan, _detach, revise_plan and revert_plan must isolate mutations, verify scope and retain old revisions. |
| packing.py | consolidate needs grouped cost/count queries and transactional owner replacement on the new draft only. Check exact capacity and member limits after merging. |
| catalogue.py | diff_plans skips equal owners, seeks changed nodes in both directions and resumes by cursor. Compare with a full expanded diff after moves, revert and branching. |
| application.py, analytics.py | Provide page and count, class totals, duplicate evidence and coverage. Preserve global node order, page boundaries, null hashes and plan namespaces. Avoid materialising every row to answer a count. |
| sampling.py, preservation.py | Preserve top 16 positive-size nodes by descending size then ID for sampling. Preserve ordered IDs and kinds for metadata review. Charge source access separately. |
| artifacts.py, handoff.py | Stream build and portable export in the same observed node order. Reconciliation maps local IDs explicitly and writes a checked draft. Never substitute a live recursive traversal. |
| evidence.py | Validate physical ownership, scope and shared references independently. Include legacy import checks and reopened workspace integrity. Do not use a candidate decoder as its own oracle. |
| Recovery and transport | Consume the sealed generation. Keep manifests, package and replica checks independent of planning schema, installation and source availability. |

Keep specialised set-based operations for counts, grouping, paging, reverse lookup, selection and writes. A common interface must not turn indexed SQL into Python loops or one query per entry. Keep stable snapshot and revision scope in cursors. Close cursors on failure and preserve the first error. Search for direct SQL again after each merge.

## Ordered changes and stop conditions

1. Land the cursor and consumer tests above. Then add owner lookup, seek pages, aggregate and draft operations in separate commits. Retain the old expanded SQL oracle in tests. Require identical ready and blocked cases and the 20,000,001-entry split.
2. Use compact local integer observation IDs with an explicit unique external ID mapping. Test key widths at 1, 127/128, 32,767/32,768 and beyond 32 bits, concurrent observations and imported order. Separately trial compact plan/package IDs and account for both membership indexes. Preserve external signatures.
3. Convert valid leaf SHA-256 to raw 32-byte blobs internally. Decode to canonical lowercase hex **before** metadata fingerprinting, comparisons, presentation, JSON, handoff and manifest emission. Reject invalid types, lengths and malformed legacy hex. Preserve NULL separately. A stored 32-byte metadata fingerprint is a different field. Reopen all eight configurations.
4. Trial the unique parent/name key plus the partial eligible-directory index. The bare key regressed the directory query. Enforce parent observation identity, root uniqueness and no cross-root aliasing. Benchmark insert, directory closure, file paging, classification, duplicate detection and plan creation on both narrow and very wide trees. Compare control and candidate with identical observations. Keep the old index if an important workload regresses without a measured remedy.
5. Build checked directory summaries and stable ordinals. Trial half-open ownership ranges with explicit exceptions and bounded fragmented pages as specified in [DirectoryPlans](DirectoryPlans.md). Charge both directions, ordering bridges, validation and scratch. Existing insertion IDs need not be depth-first. Preserve output order independently of the lookup order. Compare current ID order with a secondary depth-first map versus assigning final ordinals during bounded ingestion. Measure the mapping before committing to either. Directory entries, including empty ones, require explicit ownership or a proven equivalent rule.
6. Add preferred grouping, external-depth previews and the affected-cost recalculation. One reviewed build streams the frozen selection. Permit a shortcut only with complete coverage, compatible policy, proven fit and reader limits. A user moving one file can split a span while leaving the observation intact. Run the residual 88 MB case, fragmented owners, mixed formats and interrupted resume.
7. If compact SQLite still misses the working budget, compare independently decodable immutable blocks against it. Trial shared prefixes with periodic restart points, lossless deltas, dictionaries and raw escapes. Measure bytes to seek, time to first page, corruption isolation, cache pressure and cold recovery. Preserve one production writer. Never infer that a small compressed export is a usable random-access database.

Admission is based on peak allocated storage per distinct volume. With one billion files, 75 GB total means 75 decimal B/file including everything sharing that budget. Under the current heuristic of 5 MB plus twice settled storage, even before reserve that would mean only 37.4975 B/file settled. A 42-byte average uncompressed name already exceeds this. With two independent 32-byte digests per file the digests alone would consume 64 GB before overhead. Offer larger approved workspace or explicit feature choices when a scenario cannot fit. Never silently remove evidence. Recalibrate peak space from actual measurements.

## Source evidence and read accounting

Keep one source reader, one streaming build path and one independent verification contract. Track payload bytes, auxiliary streams, metadata opens, last required source access and elapsed time per source. A pass through eligible bytes is an estimate for complete ordinary files. Exclusions, selections, retries and partial operations change the total.

| Function or operation | Evidence and source effect |
|---|---|
| settings.resolve_document, operation_explanation, Application scan dispatch | Freeze reviewed choices and provenance. Direct indexing without payload access cannot promise hashes. Require filesystem acquisition for early content evidence. Check resolved backend after reconciliation. |
| inventory.scan_filesystem, metadata_hash, node_digest | H off leaves content evidence absent. H on reads eligible payloads and stores checked digests. F caches a derivable leaf digest whose inputs include nullable H. E only caches suffixes. Directory fingerprints remain required. Listing checksums describe listings. |
| observation_diff._content, analytics.duplicates | Two valid digests permit a recorded hash comparison. With equal sizes and incomplete evidence show contents not compared. Count hashed versus selected. A checked bundle can supply manifest hashes for grouping. Reading those records alone does not check current payloads. |
| Planning, sampling.sample, preservation.estimate | Ordinary offline planning uses the observation. Explicit codec samples read source windows. Metadata review may reopen each source object before native capture. Include both in availability estimates. |
| handoff.review_bind and bind | Receiving reconciliation uses a fresh hashed filesystem walk even for an explicitly accepted unhashed export. Charge the receiving disk a pass before its build. Keep the original evidence state visible. |
| artifacts.build_package and HashReader | Require promised or supplied evidence to be valid before opening each member. Check identity, length and stability. Always hash streamed bytes. Compare available earlier evidence and fail on mismatch before sealing. Never fill historical NULL with a later hash. |
| recovery.validate_receipt, manifest_rows, verify_package, readback_restored_files | Verify the seal chain and actual decoded contents as appropriate to the operation. Validate output after restore. Destination, collection and transport readers use their own captured copy and recorded checks. Missing mandatory evidence remains an error. |
| Proposed Compare current source | Read only reviewed original members against a validated generation. Reuse checked source opens, before/after identity and size checks, progress and cancellation. Never run as an automatic retry for damaged evidence. |

The workflow must distinguish integrity against recorded evidence from attribution or proof that the source was correct. A walk is not an atomic snapshot. A matching current file does not establish its contents during an earlier unhashed scan.

### Comparison acceptance

Bind the reviewed generation, manifest identities, namespaces, source roots, selection and observation IDs. Persist counts and bytes for matched, changed, missing, inaccessible, unstable and unchecked members with a durable cursor. Results are time-stamped observations. Do not combine old and resumed checks into a claim about one instant. Recheck bindings before resuming. Listing additions requires an explicit tree enumeration. A failed comparison never mutates archived evidence or declares a copy lost by itself.

Test mixed hashed/unhashed roots, same-size changed content, unchanged recorded metadata, empty files, missing/invalid digests, tampered receipts, detached mounts, partial selection, cancelled comparison, retries, shared locations and removed originals. Instrument logical reads separately for each phase. Disable original access after verified staging and test destination copy, additional verification and standalone restore. For physical runs alternate order and report cold/warm conditions, source active minutes and last required open separately from wall duration.

## Calculator and client decisions

Keep the [three independent choices](../../guides/scan-options.md). Defaults in settings.FIELDS are E on, F and H off. A manual forecast without a workspace uses product defaults. In the application use the validated workspace revision then explicit job overrides, including false. Preserve resolved choices, their origins and the reviewed request on retries. Never take a later preference as approval to start reading a source.

| Operator objective | Suggested choice | Explain before submitting |
|---|---|---|
| Minimum local space | All off | Still has exact components, observations, classifications and directory fingerprints. Types derive from names. |
| General archive or short source window | E | One ordinary payload pass through staging. The original must remain available for that pass. |
| Many alternative plans | E + F | Cache leaf fingerprints if repeated offline plans repay their storage. Measure the crossover on the same tree. |
| Acquisition-time comparison or pre-build duplicate report | E + H | Pay a full additional eligible read. F remains independent. |
| All optional indexing | E + F + H | Show extra storage and source reads. This does not select native preservation or include excluded files. |

Offer these as named combinations of existing controls. Keep manual changes and independent toggles. Drive type affects the proposed rate and uncertainty. It cannot establish a requirement for historical evidence. Do not infer file count from capacity alone. When unknown, offer editable low, expected and high scenarios using earlier observations with explicit provenance. No silent pilot scan. Include zero-length files, encoded component bytes rather than rendered characters, root and empty folders, suffixes including zero lengths, eligible fraction, package count, metadata streams, concurrency and free bytes per physical workspace. Use exact recorded totals where available. Record which numbers are guessed, observed or derived.

Use the [current formula](../../validation/3.0-beta.1-index-bytes.md#forecast-contract) for current stores. For the candidate estimate index trees separately by observed row width, key width, page size and measured occupancy. Charge partial indexes to their actual subset. Add owner runs, exceptions, reverse map, optional blocks, directories and revisions. Keep schema and estimator versions paired. Estimate peak from simultaneous live pages, WAL, spill, temp files, old generation retention and reserve per volume. Count concurrent users of shared staging once each. Include expected and high scenarios and show insufficient headroom before execution. Always retain runtime capacity checks.

For throughput use either effective end-to-end rates from matched runs or streaming bytes/rate plus a separate measured per-open cost. Avoid charging opens twice. Distinguish last source access, wait for successful stage readback, total job completion and physical power-on time. Do not advise removal while handles, pending retries, snapshots, other jobs or another role on that physical device still need it. Show coverage and outstanding dependencies beside the disconnect decision. Release from a workflow does not authorise erasure.

On Sources show three toggles, estimate differences, first content evidence and expected source passes. In Plan show proposed group, outer layout, actual output name and any split reason beside original path. In Jobs show active phase, checked versus expected bytes and available space. In Verify separate **Verify archive** from **Compare current source** and **Compare recorded observations**. In Recovery show the independent reader, required parts, evidence basis and missing coverage. Use the same request, integer byte counts, command preview and cancellation outcome in CLI, JSON, jobs and desktop. Keep large exact values out of lossy JavaScript numbers.

### Calibration before replacing defaults

1. Compare all eight choices on matched short, varied, long, incompressible-name, deep and wide populations. Measure actual scan, first and repeated plan, type report, changed ownership and rebuild. Record median and range, raw values, peak and settled allocation, CPU, memory, time to first page and cancellation. Keep unseen holdout trees.
2. Report signed byte error and percentage error by phase and shape. Show absolute error for zero actuals. Track underestimates separately. Averages cannot excuse running out of space. Cover 0 files, one folder, missing folder counts, mixed roots, sparse files, unsupported metadata, >2^53 integer round trips and a full control volume.
3. Check estimates against all eight resolved CLI, GUI, copied-command and job combinations before and after workspace changes. Exercise explicit false, stale approvals and settings reset. Re-run the [source comparison](../../validation/3.0-beta.1-source-repeat.md) with cold and warm physical workloads. Never infer a safe rate for a failing device.

## Integration and release

Use small topic commits from current dev. Keep one owner for schema, operation registry and shared roadmap changes. SQL adapter and index tests can proceed alongside independent reader fixtures and client acceptance tests. Merge the adapter before switching consumers. Integrate compact representations one at a time. Reconcile shared files against the latest dev, retest the merged tree and keep measured results under validation. Avoid coupling a storage migration to a format change.

The [active queue](../../../TODO.md), [delivery gates](Delivery.md) and [cumulative roadmap](../../../ROADMAP.md) remain authoritative. In parallel complete mixed-format reader and writer qualification, remaining reviewed writes, loss of space and interrupted operations, accessibility and packaging. Before Beta 1 repeat the native matrix and all nine portable handoffs. After the last beta, run the matched Windows Everything comparison, physical 1 TB and dense 10 TB workloads and named tape reload. Keep the billion-entry engineering goal distinct from demonstrated release limits. Require independent clean-host restoration and exact-asset qualification. RC 1 follows cumulative beta scope and stable-level checks. A planning commit never qualifies a release.
