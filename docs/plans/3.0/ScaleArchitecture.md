# Scaling the catalogue and revisions

20 December 2026 · Engineering recommendation for the 3.0 campaign.
[Trials](../../validation/3.0-beta.1-catalogue.md) · [Earlier review](ScaleReview.md) ·
[Invariants](Contracts.md) · [Release scope](../../../ROADMAP.md).

See [scale qualification](ScaleQualification.md) for accepted boundary profiles, proposed budgets and the implementation sequence. The 65,000 cases below remain regression controls.

## Decision

Keep the shared application, portable CLI and desktop paths, SQLite coordinator,
directory-first grouping rules, explicit write review, ordinary PAX stream to
retained staging, separate delivery and independent recovery. Replace the working
catalogue, revision representation and repeated reconciliation passes before
expanding writers. Preserve the old applications and published readers as comparison
fixtures. A new internal schema may start fresh. No old schema should constrain a
new portable reader. This proposal changes no shipping behaviour or release gate.

Rank outcomes in this order.

1. Exact observed scope, explicit gaps, safe publication and independently readable output.
2. Time until the last original-source handle closes and the number of source passes.
3. Peak allocated workspace, memory, temporary storage and ability to stop or continue.
4. Time to a usable plan, edit, page, staged output, delivery and selected restoration.
5. CPU seconds, bytes written and energy per successful operation on matched input.

The useful unit is a recorded directory entry plus its exact component bytes and
evidence. A billion files on a 10 TB source average 10,000 logical bytes each.
With 100 GB free and an illustrative 25 GB reserve, the whole operation has only
75 bytes per file for directories, evidence, working history and scratch combined.
A 500 MB/TB rule would allow five bytes per file. A 32-byte file digest alone
costs 32 GB for a billion files before indexing. No lossless encoding can guarantee
a ratio to payload for arbitrary names, sparse files, hard links and empty files.
Offer a hard control-space ceiling and verified continuation on a second approved
volume. Never drop evidence to hit a ratio.

## How to use external indexes

The [Everything developer's account](https://www.voidtools.com/forum/viewtopic.php?p=60222)
describes a compact name, parent reference, size and modification time design and
NTFS MFT discovery with journal updates. This describes the approach, without
assuming the internal layout of a particular 1.5 binary. The [vendor FAQ](https://www.voidtools.com/faq/)
illustrates 45 MB on disk and 100 MB RAM for a million files. The number depends
on the tree and indexed options. Everything keeps a working index in memory. A
backup tool must additionally prove which files were selected, read and recovered.

| Source | Efficient route to compare | Evidence required to reuse a result |
| --- | --- | --- |
| Windows NTFS | Existing ES / EFU import, live native enumeration and a separate OS metadata provider. Compare cold index build, warm query, export, decode, reconcile and peak combined footprint. | Volume and root identity, complete enumeration scope, exclusions, hard-link names, current journal identifier and retained USN interval. Check at both ends of acquisition. |
| Windows ReFS | Extended directory information and USN where present, with [separate provider rules](https://www.voidtools.com/forum/viewtopic.php?t=17861). | Preserve full native IDs. Verify journal bounds and coverage independently for the actual driver. |
| FAT family and exFAT | Native directory enumeration or [Everything 1.5 FAT volume index](https://www.voidtools.com/support/everything/indexes/). | Monitoring buffers can overflow. Disconnection, missed events or inability to prove continuity require affected-scope enumeration or a fresh baseline. |
| Linux, macOS, network and legacy mounts | Start with OS directory operations. Compare platform bulk enumeration, verified immutable snapshots and change streams on each implementation. | Token continuity, aliases, name representation, change semantics, read failures and restore limits per mounted role. Events alone cannot prove an inventory. |

Never enable a journal or change mount settings to accelerate a read. Keep cached
coverage labelled unknown where a provider cannot account for exclusions. Rechecking
only listed files misses omissions. Reconcile a gap against a trusted listing or
preserve the gap. [Journal discontinuities](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ns-winioctl-usn_journal_data_v2)
include reset, truncation and an unusable saved cursor. Track a file's identity
separately from its directory entries. A rename can move one entry even when many
descendant paths display differently. Avoid rewriting descendants for display.
If masking or archive names change, invalidate affected output independently.

## Catalogue layout to build and test

Keep one metadata coordinator and a small set of versioned, immutable observation
parts under it. Start with ordinary SQLite tables, an integer local key and an
explicit map back to the persistent source and snapshot IDs. Retain a directory
index and a single parent/name lookup where it earns its cost. Add compressed
file blocks only after the application can produce, query and validate them within
the same space budget. Separate the on-disk representation from the portable
contract and the plug-in boundary. An application-only compressed representation
must never become a prerequisite for the recovery kit.

| Record | Persist once | Calculate, omit or make optional |
| --- | --- | --- |
| Observation | Source identity with confidence, root, provider, policy, snapshot or live interval, coverage and checkpoint | Current mountpoint, friendly name and attachment are bindings. Keep stable IDs out of every leaf row. |
| Directory | Local parent ID, original component, native evidence, path byte count, direct counts, subtree aggregates and versioned fingerprint | Reconstruct rendered paths on demand. Hold only a byte-bounded active cache. |
| File or special entry | Source namespace through its part, parent, exact component bytes or code units and encoding, kind, size, eligibility, observed identity, relevant time fields and precision, mode and attributes | Derive extension, classification, PAX-specific costs, repeated size totals and per-leaf metadata digests from versioned inputs. Keep optional payload hashes distinct. |
| Coverage and fidelity | One descriptor per code, severity and common detail, associated IDs or ranges, exceptional details, raw components for unobserved paths | Render ordinary paths and explanatory text on demand. Never compress away a failed subtree or its unknown population. |
| Revision | Parent and observation roots, shared membership, effective recipes, mapping, local edits, policy version, invalidated costs and approvals | Rebuild summaries and optional search indexes from verified records. Sealed artifacts and verification events are immutable. |
| Output | Portable entry stream, names, member digests and required metadata, encoded object digests, recovery dependencies, immutable generation | Keep mutable placement, audit and host approvals separate. Export a small reference plan or a self-contained portable plan explicitly. |

**Blocks.** Compare 128, 256 and 512 rows subject to a separate decoded-byte ceiling.
Group same-parent files, reserve ordinary rows for tiny groups and unusual cases.
Use a sparse parent/block index with first and last keys for ordered browsing.
Use exact comparison after a lookup. Keep raw names distinct from normalised and
case-folded collision keys. Measure common-prefix and time deltas before introducing
another encoding. Store hashes as bytes. Benchmark zlib first and Zstandard where
available. Pick a representation by total cost including indexes and lookup time.
The experiment used column arrays in JSON and a checksum, useful for testing only.
A production block needs version, source binding, key range, row count, bounded
encoded and decoded lengths, digest over header and contents, and a verified
parent manifest. Reject duplicate or overlapping parts, truncated or trailing
input, excessive expansion and missing required features.

**Live writing.** Generate records from bounded batches as the drive is read.
Building the old store first and then converting it would preserve its peak.
An acknowledged checkpoint commits flushed parts plus the resume frontier and
coverage state. A lost partial cannot advance the cursor. Seal each directory
only after its listing ends. A mutable directory cannot be resumed by assuming
the next filename still exists. Reconcile the changed part and preserve prior
evidence. Retain the original raw order or source access hints separately where
they reduce seeks. Use short reader transactions, an explicit approved scratch
database for oversized queues and external sorted runs. No process-wide temporary
directory changes. Keep cancellation and progress responsive inside SQL.

**Capacity.** Before each batch, reserve its worst-case encoded bytes, new index
pages, checkpoint and transaction headroom, temporary runs and rollback room
against both the user ceiling and observed space on the backing pool. Count aliases
of one pool once. Charge optional exports and history compaction concurrently if
they overlap. A long-lived reader can pin the [write-ahead log](https://www.sqlite.org/wal.html).
A [SQLite file](https://www.sqlite.org/limits.html) has a page-size-dependent ceiling.
Read actual page count, maximum, compile-time settings and file limits. A SQLite
cache setting alone cannot bound RAM or disk. Rotate closed parts before a limit.
Use a bounded open-file pool. Store large closed parts on another approved control
volume if needed. Reserve against actual blocks and recheck on resume. Make
low-space and refusal states durable while there is still room. No silent switch
onto a source or unapproved stage. Never promise safe completion from a sample.

## Revision algorithm

Use the [field widths and implementation order](DirectoryPlans.md) and [measured fragmented ownership cases](../../validation/3.0-beta.1-owner-pages.md). The outer layout setting must never limit observation depth. The experiment uses a particularly regular ID population. A real subtree needs checked traversal order.

1. Freeze a canonical eligible ordinal order within each immutable observation.
   Record exclusions and coverage gaps independently. A dense ordinal never replaces
   the original source key. Validate the mapping to the exact eligible set.
2. Represent consecutive membership as disjoint half-open intervals, with a
   reverse index by group. When a bounded block is fragmented, compare the cost of
   a dense owner vector, dictionary-encoded if profitable. Store one representation
   and version its decoder. A hundred alternating owners must never create duplicate
   membership. Empty directories retain their own logical records.
3. Assign recipes separately from membership. For a codec change, reuse the member
   root, write the new recipe, update predicted output and dependencies, recheck
   size and placement, expire the affected review and preview the changed work.
   If it no longer fits, show the affected groups before repacking anything.
4. For a move, look up its exact previous owner, split the touched range, update
   the two reverse mappings, coalesce neighbours, and update counts, costs and
   identities in one transaction. Update both sides of a move between blocks.
   Refuse a stale base. Keep unaffected IDs stable. Undo selects an earlier
   immutable root as the basis for a new revision.
5. Start with flat hashes of each touched group and a streamed descriptor list.
   This costs all affected members plus all packages. If that is still excessive,
   use a persistent tree of bounded immutable pages with subtree counts, weights
   and versioned domain-separated digests. Change only the affected root paths.
   A flat SHA-256 cannot be incrementally edited in the middle. Version the new
   identity and compare the expanded membership independently. Support compaction
   under a peak-space budget and preserve every referenced old root. Avoid
   unbounded replay chains and copying the full observation on each save.
6. Before first use of imported, untrusted or repaired data and before sealing,
   verify full scope and exact-once coverage by ordered traversal against the
   observation, including edges, gaps, duplicates, owner scope and counters.
   Verify the full expansion against an independent oracle in tests. A cache hit,
   equal counts or a matching display path alone never establishes eligibility.
   Global policy changes and broad name remaps may legitimately touch everything.

**Output consequences.** An edit before building should require no source read.
After publication the old output stays intact. A new recipe or membership can
require rewriting an entire sequential compressed package, even for a one-file
edit. Reuse verified, compatible immutable packages at the generation boundary.
Never introduce hidden dependencies on other archives.

## Target costs and failure cases

Let N be observed entries, S original component bytes, L expanded path bytes
actually emitted, W maximum sibling count, D maximum depth, P packages, M media,
E dependency edges, A members of changed groups, R ownership runs, K requested
page rows, B bytes processed in each pass and J changed journal records. A bound
on live memory assumes byte, row, queue, worker and descriptor ceilings with
explicit external spill. Ordered lookups still pay for B-tree pages and I/O.

| Work | Replace or keep | Cost to aim for and exception |
| --- | --- | --- |
| Discovery and repair | Replace repeated root-to-leaf reconstruction with iterative frames, parent IDs, bounded handle checkpoints, checked relative opens and an explicit spill frontier. | O(N + S) ordinary discovery plus opens, I/O and retries. Directory ancestry or reopen work can still be superlinear. Never promise constant-time deep paths. Test 65,000 levels separately from 65,000 bytes. |
| Names and identity | Keep exact names. Per-directory bounded hash table with exact key comparison and external sorted runs on overflow. | Expected O(N + S) in memory, O(sum of sibling sort costs) on spill, up to O(N log W) key comparisons plus compared bytes. Count reads, seeks and maximum open handles. |
| Reconcile, aggregate, diff | Forward eligibility and reverse parent aggregation by ordinal, source-local change journal with continuity checks. | O(N + S) sequential passes where already ordered. Sparse refresh proportional to J, affected subtrees and ancestors. A lost cursor can require full enumeration. |
| Plan and allocation | Keep sibling-first pooling and stable tie breaks. Replace repeated full-member sorts, repeated metadata lists and prefix sums. Index spare capacity and share source-local dependency sets. | Membership scan O(N) plus order and indexed grouping, typically O(P log P) for fixed constraints. First fit can still try P × M media plus dependency work. Bound redistribution. No optimal-packing claim. |
| Review and edit | Keyset cursors tied to revision and order. Bound results, search and render work. | Indexed page O(log N + K) plus decoding. A substring search can scan S. Measured recipe edit O(P), move O(P + A) logical records plus indexed access. Target O(log P + log R) page paths for a single edit with fixed assumptions, plus every invalidated dependent. |
| Stage, hash, deliver, verify | Keep ordered streaming, inline member digest, separate stage readback, byte-preserving transfer and independent destination verification. | O(B + N + L) per pass plus codec work and I/O. RAM depends on buffers, codec and worker caps. Scratch for manifests, ZIP central records, temporary output and parity is charged separately. |
| Recovery | Locally complete manifests and a paged index. Range reads only where profile, seekability and integrity permit. | Indexed selection plus selected bytes on a seekable validated source. A solid stream or tape can require earlier bytes or an entire package. Full verification remains proportional to covered bytes. |
| Export, import, cleanup | Stream versioned bounded parts, external merge, reachability by retained roots. | Reference export proportional to changed descriptors. Self-contained export or full compaction proportional to live data. Budget old and new parts concurrently and refuse unsafe reclamation. |

A chain of D one-byte directories can require quadratic full-path bytes in a
path-based output even with linear discovery. Preserve ordinary siblings and
report unrepresentable output during review. Measure path bytes, peak fan-out,
source time, CPU, RSS and bytes written separately. Include receipts, catalogue
and sidecar limits in the same plan as container and volume fit.

## Make every plan readable before staging

A READY plan must fit the intersection of selected writer, independent reader,
portable export if requested, metadata profile, and each stage and target.
Check each unit's member count, name encoding, path and line lengths, largest
member, logical / expanded / bounded encoded bytes, headers and trailers,
streams, indexes, receipts, catalogues, parity, scratch, dependencies, available
capacity, object limits and decoder resource requirements. Keep transfer and
verification eligibility separate from logical grouping. If the location has
not been selected, display which checks remain open.

Carry a single versioned limits record from each provider into automatic packing,
sibling consolidation, residual absorption, manual move, merge, conversion,
import, rebind, finalisation, execution and independent tests. Test capacity
by subtracting validated costs from remaining budgets before adding a member.
An automatically formed group closes on the first hard constraint. Rebalance
the tail within the same constraints. A locked illegal group or indivisible
member becomes a visible blocker. Explain the exact limiting count or byte
value, suggest a feasible split, and never silently relax reader limits.
Test equality and one above every limit using a small injected policy as well
as a real large case. Fail before any payload open when the metadata proves
incompatibility. Repeat the test with a manually edited plan and a recovered job.

**100 TB has two meanings.** A logical collection should use independently
recoverable parts by default. Choose the group ceiling from measured restore
and retry costs, limits and target capacity. Measure the [inventory-based target](../../guides/resources.md)
against retry time and retrieval cost on real media. A single 100 TB standard
archive is a distinct opt-in profile needing an end-to-end test with real
storage and external readers. Keep a member that cannot fit one legal package
blocked until an approved independent segmentation profile exists. Media
spanning, splitting an individual file and distributing ordinary packages
are separate behaviours.

Maintain the current direct-to-stage pattern in `artifacts.build_package`.
A bounded pipeline reads the checked original into the member hash and archive
writer, passes through the selected encoder and writes the staged partial on
the intended final filesystem. Write the manifest beside it. Close, flush,
verify and publish without replacement. Any inline encoded digest is distinct
from a durable reread. A partial on the stage becomes the retained object via
the qualified publication primitive. No second entire payload on the laptop.
Release each source when its work is finished. Readback, delivery, retries and
offline planning must use retained evidence, without waking an original.

A slow destination can extend the source's active window. Separately measure
a reviewed, bounded rescue capture for failing media and make its space,
unreadable ranges and loss of ordinary fidelity explicit. A metadata-only scan
is the default. Hash on the first required data pass. Hashing the source before
building is an extra read and an explicit choice. Byte-preserving replication
has a separate route. For plain sequential PAX and streaming compression, a
broken stream may require restarting the current package. Persist completed
packages. Never imply byte-offset resumability without a verified decoder
checkpoint. At a sustained 200 MB/s, one 100 TB pass alone costs 5.79 days,
before seeks, device retries and additional verification.

## Small interfaces and explicit support

Use the existing operation service. Resolve a typed request once. Expose a
callable capability record per direction containing format ID, variant, method,
host and provider version, prerequisite tools, limit vector, fidelity, stream
and seek requirements, effective argv, evidence and refusal. Prefer plain
functions and data assembled at startup. No downloaded plug-ins, parallel policy
in clients or universal device inheritance tree. A new provider must demonstrate
its independent reader, loss report, bounded failure and ordinary round trip
where writable. A capability may be recognised, readable, writable or qualified
for a single host and role. Report those independently.

| Concern | Prioritise | Follow-on and refusal boundaries |
| --- | --- | --- |
| Containers | PAX with Zstandard 3 by default, explicit plain TAR available. GNU and USTAR ordinary profiles, V7 input, ZIP Store / Deflate with ZIP64 as required, qualified 7z Copy / LZMA2. | Trial V7 output only for exact representable selections with independent extraction. Evaluate cpio, ar, star / Sun extensions, CAB, RAR and historic disk containers on actual demand. Keep readers ahead of writers. Never run archived code. |
| Compression | Separate an outer TAR wrapper, per-member ZIP methods, 7z folder and solid policies, and optional hardware compression. | gzip and Zstandard first. Evaluate bzip2, xz, LZ4, LZO and historic compress, plus ZIP Zstandard, by decoder availability, working memory and retrieval cost. No assumed compression credit. |
| Integrity and protection | A SHA-256 baseline, explicit algorithm, representation, subject and evidence per check. Preserve checksums from the input. | Compare SHA-512, SHA-3, BLAKE2 and optional BLAKE3 under explicit profiles. CRC informs format integrity. Legacy MD5/SHA-1 comparison stays labelled weak. Separate file equality, sealed bytes, origin, parity and encryption. Include key loss and offline reader tests before protection. |
| Mounted filesystems | Qualify OS and driver per role. Cover FAT12/16/32, exFAT, NTFS, ReFS, HFS, HFS+, HFSX, APFS, HPFS, ext family, XFS, Btrfs, ZFS, UFS, JFS, F2FS, SMB, NFS and LTFS. | Require separate name, object size, metadata, seek, allocation, no-replace and durability evidence for control, source, stage, copy and recovery. Treat GPT, MBR, APM, optical and raw images as separate discovery and capture concerns. No automatic repartitioning. |
| Tape and other transport | Separate physical identity, attachment epoch, drive model, firmware, cartridge, density, recording layout and operation. Register LTO 1–10 including M8, WORM, 30/40 TB LTO-10, LA/LH/PA labels, cleaning and unknown states. | DLT, VS, SDLT and DLT-S4 require separate matrices. Consider DAT/DDS, AIT, enterprise and optical profiles only with readers and evidence. Never infer write, append or erase from read compatibility. Keep speed, block size and drive compression typed and observable. |
| UI, jobs and diagnostics | Single sidebar, system-first theme switch, live storage by backing pool, inspectable gaps and selected totals. Same revision cursor and operation request for CLI, HTTP and jobs. | Show source active time, last I/O, memory / control budget, rate, estimated versus measured capacity and evidence level. Explain any re-encoding or fresh source read. Limit event history. One review for the declared writes and exact arguments. Revalidate changed inputs, paths and devices before execution. |

References for verifying providers include [Python tarfile](https://docs.python.org/3/library/tarfile.html),
[zipfile](https://docs.python.org/3/library/zipfile.html), [libarchive formats](https://manpages.debian.org/bookworm/libarchive-dev/libarchive-formats.5.en.html),
[NIST hash guidance](https://csrc.nist.gov/projects/hash-functions),
[LTO compatibility](https://www.lto.org/faqs-about-lto/) and [generation 10](https://www.lto.org/lto-10/).
Consult the earlier [profile registry](profiles.json) and actual source declarations.
The lists above are proposed engineering coverage. A roadmap entry confers no
permission to use a device and no claim of delivered support.

## Sequence and stopping rules

Keep four cumulative betas. Move the architectural experiments and test cases
forward without making every unresolved provider a simultaneous implementation.
Use unnumbered development builds for quick feedback. Run independent native
tests early while algorithm work proceeds. Preserve the [full matrix](Delivery.md).

| Point | Change | Proof to obtain |
| --- | --- | --- |
| First correction | Enforce shared reader and handoff limits. Reproduce and fix Windows foreign archive identity and stale reviews, then macOS first launch. | Small injected ceilings and real boundary runs. Reject unrepresentable requests before source I/O. Tests pass on the affected native hosts. |
| Next small changes | Measure package-first aggregation, additive LTFS accounting, shared metadata dependencies and keyset pages against current results. | Equivalent costs, ties, membership and rollback. No unbounded temporary grouping. Validate the 88 MB residual and failed placement before changing allocation. |
| Catalogue | Single-pass capture with approved bounded external work, durable part roots, paged traversal, source release signal, compact facts and repeated notices. | Start from an empty workspace. Do not use a prebuilt full index. Measure peak allocated bytes, pending journals, RSS, CPU, device reads and callback gaps. Reopen after ENOSPC, loss of power and an interrupted deep listing. |
| Revisions | Share memberships and recipes. Implement codec-only first, then moves, locked groups, split, merge, undo and independent export. | A recipe edit reads no source or member rows. Changing one file touches the affected owners only, plus declared dependencies. Test 1,000 revisions, branching, corruption of a base, immutable history and stale approval. |
| Beta 1 | Complete the accepted client, provider, multi-source, stage, delivery, recovery, accessibility and device software scope. | Actual portable CLI and desktop, reader without the project, 1M enumeration and 10M catalogue and full handoff matrix. After all betas qualify physical devices, dense workloads, matched Everything and tape reload before RC 1. Treat billion-file and 100 TB claims separately until demonstrated. |
| Beta 2 | Consolidate existing behaviour and measure repeated work. | Compare the same offline pages, edits, recovery and pressure cases against Beta 1. |
| Beta 3 | Migration, media turns, later readback and interchange. | Withheld verification remains unchecked. Restore across one-drive swaps without losing lineage. |
| Beta 4 | Incremental providers, snapshots, rolling stage, large device concurrency, extra fidelity, optical and images. | Compare with fresh truth after journal gaps. Test shared capacity, slow targets and snapshot loss. |
| Beta 5 | Independently recoverable protection, optional member segmentation and spanning. | Recover on a clean host, test missing keys, incomplete sets and wrong sequence. No fallback that loses protection. |
| RC 1 and stable | Freeze contracts after all retained obligations and feedback. | Stable-level candidate, exact-asset checks and human rehearsal. Start compatibility at 3.0 stable. |

For each change record the exact source tree, host, filesystem, driver, device,
shape, observed coverage, CPU and wall seconds, held source time, read/write
bytes, settled and highest allocated space, maximum RSS, progress and stop
latency, cold/warm status, and comparison with the same truth set. Vary one
driver at a time, then combine the hard cases. Test counts and integer limits
separately. Alternate old and new runs and retain the ranges. An unexplained
mismatch, early deletion or unreadable accepted plan fails the change regardless
of its speed. Use sparse and synthetic tests for their stated questions only.
