# Indexing, frozen membership and verification handoff

21 December 2026 AEDT · Implementation plan against afafeca · No product behaviour changes in this review

[Field order and all eight costs](../../validation/3.0-beta.1-index-bytes.md) · [Candidate field widths and grouping rules](DirectoryPlans.md) · [Node experiments](../../validation/3.0-beta.1-node-prices.md) · [Source-read repeat](../../validation/3.0-beta.1-source-repeat.md) · [Gates](Delivery.md)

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
