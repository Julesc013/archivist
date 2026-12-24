# What to keep after a scan

**Design review · 22 December 2026 · 3.0.0 alpha toward Beta 1**

Keep an exact inventory for an editable project. Make a small estimate possible
without retaining every name. Let the operator save a compressed project and
retire its local working copy after verification. Never treat a summary as an
exact source list.

[Measurements and reproduction](https://github.com/Julesc013/archivist/blob/17b96f1ecb2a6b9850ea4dabbd3c45c1cb69f380/review/scale/retention.md) ·
[Current scan controls](../../guides/scan-options.md) ·
[Forecast evidence](../../guides/review-and-calibration.md) ·
[Remaining work](../../../TODO.md)

[Decisions for optional collection, memory and size flexibility](RetentionAndFit.md)

## What exists today

[Measured implementation](../../validation/3.0-alpha-working-data.md) adds live and recorded surveys, optional classification, retained RAM scans, offline replanning and checked exports. The following full inventory fields still apply.

The baseline is [28ad2a0](https://github.com/Julesc013/archivist/tree/28ad2a045e8e5973e315ad83ac7fc763d8fa1fd5).
The alpha identity change leaves this data path alone. Current full filesystem
scans already enumerate entries throughout the chosen scope and save one
observation per recorded entry. Exclusions, errors and incomplete coverage
matter. A live walk can span changes. Directory size from a stat call does
not supply the recursive sum of eligible descendants.

| Data | Where and why |
| --- | --- |
| Source and observation | [Store](../../../source/store.py) keeps the root and identity, observation ID, provider, options and provenance, times, coverage state, fingerprint and counts. Issues have paths, severity, codes and details. |
| Entry | [Schema 10 node fields](../../../source/node_schema.py) include the observation key, parent ID, name component, kind, logical size, available mtime and ctime, mode, device, inode, attributes, eligibility, inferred flag and extension class. Parent links reconstruct paths. Some providers lack identity fields. A recorded link or special file need not be archived. |
| Optional work | [Defaults](../../../source/settings.py) enable the lowercase suffix cache. The broad class survives with this cache off. Leaf metadata digests and early SHA-256 of contents default off. The former can be recomputed from saved fields. The latter requires reading eligible payloads and provides a scan-time baseline. A metadata-only observation cannot detect every same-metadata edit. Staging hashes the data it reads in either case. |
| Directory and plan | [Inventory](../../../source/inventory.py) folds eligible byte and file totals, cost, text bytes and ordered digests. Plans reference observations and store policy, namespaces, package recipes, anchors, counts, constraints and lineage. [Ownership](../../../source/owner_schema.py) uses ranges, individual entries or masks for fragmented assignments. Revisions can share membership. There is no second copy of every payload in a plan. |
| Estimates and actions | The workspace also records selected sample positions and signatures, measured ratios and verification outcomes, operation records, jobs, locations and settings. Sampled payload buffers are transient. The current evidence export contains private paths. A catalogue can grow with history even if file count is unchanged. |
| Payloads | The original holds the bytes until separately staged. Staged packages, receipts, manifests, parity, replicas and the independent reader have separate lifetimes and space budgets. A project backup alone cannot restore source files. |

The working project is a local `workspace.sqlite` with SQLite journal files
as appropriate. [Traversal](../../../source/traversal.py) allows 1 MiB for
the directory frontier before spill. The [path cache](../../../source/path_cache.py)
defaults to 8,192 entries and 8 MiB of accounted keys and values. The database
connection requests an 8 MiB page cache and memory for temporary tables.
These are separate budgets. Sorts, reader metadata, object overhead, concurrent
jobs, OS caches and the browser can cost more. The durable workflow works from disk throughout the session. Temporary projects use a private in-memory connection.

### Existing files and their limits

| Export | What can be done with it |
| --- | --- |
| [Workspace .ap20](../../../source/evidence.py) | A consistent SQLite backup plus format record, compressed using ZIP Deflate level 3. Import creates a new expanded workspace. Original roots need binding again. Target authority, active job authority and location eligibility do not travel. A disk workspace uses approved scratch. A private RAM project can require an in-memory image. |
| [Selected scan](../../../source/evidence.py) | Gzip JSON Lines with full node records, paths, digests and issues. Useful for inspection and interchange. There is no general command to reopen this report as an editable observation today. An Everything EFU import is a different path. |
| [Portable plan](../../guides/portable-handoff.md) | A sealed JSON Lines stream with exact selection, membership, recipes and source evidence. The receiver re-establishes and reconciles sources. A paged HTML or JSON plan review is only a report. |
| [Progress history](../../specs/21-history-maintenance.md) | Explicit export and verification before selected old progress details are compacted. Core job evidence survives. Freed SQLite pages may be reused without shrinking the file. Diagnostics and private logs have different disclosure rules. |

## One workflow and versioned files

Decision on 24 December 2026. Lead with **Scan a source**. Use the
current workspace by default so a service stop need not lose the scan.
Expose memory as a storage preference at that point, never as a required
launch choice. Both paths retain exact membership and use the same
planner, group editor, package inspector, forecast and reviewed sampler.
Only the operator can initiate a source measurement. A folder summary has a different
purpose. Offer it against recorded metadata first. A live totals request
can discard file detail, so building later needs another pass.

**Continue on disk** snapshots the in-memory catalogue straight to a
new workspace, then shares validation, unbinding and publication with
project import. It does not merge into an unrelated open database. This
keeps old proposals, avoids a second traversal and gives the operator a
chance to verify the result before closing the old session. No silent spill
to disk. The disk control log is separate from a temporary inventory.

Keep the user-facing name **project copy** and the suffix `.ap20` in this
alpha. [Archive Planner provenance](../../architecture/v20-transition.md)
explains the legacy name. The [format contracts](../../specs/03-bundle-format.md)
separate the SQLite application ID, workspace schema and independent reader.
2.0 used schema 1. The current work uses schema 10. The archive envelope
still has feature-specific versions 1 and 2. A blanket AP3 or AP30 rename
would obscure which reader is necessary. A future incompatible design
should identify the affected contract, include migration and independent
restore fixtures, and justify the storage, speed or recovery benefit
before replacing it. A product release alone does not change the bytes.

For estimates, show the recorded projection first. Only an explicit
measurement can open source data. Test the chosen recipe on the full
package if it fits, otherwise on bounded regions by family and size.
Keep method comparisons optional. Reuse read bytes, distinguish coverage
and retain conservative placement and native tape limits in every case.

## Controls and proposed extensions

The survey slider controls retained detail. A physical traversal cutoff and per-branch exceptions remain proposals.

Use the existing acquisition service. Keep **how far to look**, **what to keep**,
**how to group** and **what to export** independent.

1. **Coverage** defaults to the complete selected scope. An optional real traversal
   cutoff must mark everything unseen as unknown. No invented subtree size or
   zero entries. An estimate can display a provider total separately if its
   meaning and freshness are known.
2. **Keep detail through** is a slider with a numeric input and an **All** stop.
   Count the root listing as layer 1. At 1 keep loose root files and one
   summary per immediate child folder. At 16 keep the files in the sixteenth
   listing and an individual summary for each child folder at layer 17. State
   the boundary with a live example path. Permit **Keep all below this folder**
   as a branch override. Preview the resulting counts and losses before saving.
3. **View depth** merely collapses rows. An exact project can always expand them.
   At export, choose full fidelity or a named summary copy without changing the
   working inventory. A summary-only acquisition can discard leaves as it walks
   to reduce peak space. Increasing detail later requires the exact saved
   observation or a fresh observation. A rescan never silently restores history.
4. **Group depth** and **outer directory depth** retain the existing
   [planner meanings](DirectoryPlans.md). Neither controls enumeration. A group
   can cross a capacity or per-member limit and still need splitting.
5. **Estimate compression** can be off, offline, sampled with a read budget, or
   based on a verified stage. This is independent of whether the output uses
   compression. With estimates off, skip sampling and optional prediction
   caches. Keep counts, names, size, identity checks, format costs and coverage
   for exact planning. Choosing uncompressed output still incurs framing,
   manifests and possible parity.

### What a summary can retain

As each eligible file arrives, increment integer counts, logical bytes and
padding by file family and size band. Keep path and name length totals and
maxima, largest member, directory and empty counts, coverage, issue counts,
exclusions, namespace, policies, source evidence and model version. Keep
unreadable subtrees distinct from empty ones. Derive percentages at display
time. Store a direct contribution and child totals without counting both
toward one projection. Track allocated size separately where available. Follow
the archive's hard-link, sparse-file, stream, mount and symlink policies when
counting logical payloads.

A depth-first implementation can fold children as directories close. With a
fixed number of buckets, the active summary stack scales with depth. Retained
detail still scales with visible entries and boundary folders. A flat root
containing a million loose files gets almost no benefit at layer 1. Millions
of sibling folders can also overwhelm a naive summary. Offer a whole-source
totals view, bounded paging and explicit spill or stop. Exact per-suffix
counts can be unbounded. Keep a small fixed vocabulary for normal summaries
and request an exact suffix report explicitly.

For a fixed additive ratio model, the sum over individual files equals the
sum of the same coefficients times the bucket totals. Counts and per-item
padding must be accumulated before discarding a file. This preserves the
model's answer for the same groups. It cannot reconstruct member paths, order,
per-file hashes, arbitrary moves, exact split points, observed changes or new
buckets. A streaming TAR compressor can share history across adjacent members.
A summary alone cannot reproduce that stream.

A summary-only trial can keep a bounded candidate set per band during the
walk, including locators, sizes, change evidence and large contributors,
until an optional reviewed sample finishes. Without those locators or
retained detail, later sampling requires rediscovery. Never reopen original
files implicitly when the user moves a slider. A summary may support a draft
rule such as “keep this branch together”. Resolve it into exact members,
revalidate the source and review the new revision before writing.

## Proposed session and export lifecycle

| User choice | In RAM | On disk and on close |
| --- | --- | --- |
| **Quick estimate** | Stream counters, active folders, selected detail, optional candidates. No per-file Python dictionary for the whole tree. | No durable catalogue by default. Publish a compact report only on request. Explicit no-spill mode stops on a memory limit and discloses OS paging. Losing this session loses unsaved work. |
| **Temporary project** | Keep exact compact rows in a bounded store, tested against SQLite in memory. Cache current pages, selections, drafts and totals. | Use a private recoverable working area only under the chosen persistence policy. Allow explicit, budgeted spill or stop before exhaustion. Offer **Save project**, **Keep for recovery**, **Discard** or cancel at close. A RAM-only choice has no crash recovery before save. |
| **Saved project** | Bounded caches and active operation buffers. | Keep the indexed SQLite working copy for resumable operations. Save a portable compressed snapshot on demand. Offer to close and reclaim the owned working copy only after export readback, publication and explicit review. |

Retain today's durable default until the temporary workflow passes the same
interruption tests. A future **automatic** mode should estimate peak memory and
scratch from observed entry counts, names, chosen indexes, editors and current
resources. Show the forecast and a user limit, revise it as the walk grows,
and count other active projects. Do not promise that a 100 MB project fits a
given memory budget. Show **local now**, **peak while saving**, **kept after
close** and **staging and replica space** separately. A user can set a
retention limit. Nothing in this proposal authorises deleting an existing project.

A persistent job cannot depend on a private SQLite `:memory:` connection in
another process. Use a single owner for an ephemeral planning session. Before
queued execution, staging, transfer or durable resume, materialise and verify
the exact revision in approved storage. Record its identity, selection, source
bindings, job intent, progress boundaries and receipts. A small log alone cannot
recover a lost inventory. Crash recovery needs enough durable data to reconstruct
that inventory or an explicit rescan. Report unfinished jobs and reconcile
ambiguous writes before retrying.

[Local recovery](../../guides/scan-options.md#recover-a-ram-project) uses
one checked compressed image and the original control workspace. A completed
save records both byte digests. Each subsequent completed local change links
to the previous one. A replan carries its resolved policy. A group revision
carries the declarative edit. A measurement carries a digest of the completed
report. Reinstall only the compact projection for the same logical package.
A fresh owner checks the base before deserialization, rebuilds the selected
branch and checks each result before exposing it. Cap replay at 64 changes.
A new save starts a new branch. No source reads, approvals or interrupted
execution transfer through this path. Keep disk import available when SQLite
cannot load the image. [Restart costs](../../validation/3.0-alpha-checkpoints.md)
include the control history as well as the image.

Prefer **Save project** for selected exact scans and dependent plans together.
Offer **Save scan**, **Export portable plan**, **Export summary** and **Export
logs** separately. A stand-alone plan either includes its observation closure
or declares exact dependencies by digest. Missing dependencies permit inspection
only. Keep detailed paths and diagnostics opt-in for a shareable summary.

For large saves, compare a consistent [SQLite backup](https://sqlite.org/backup.html)
plus Deflate with independently compressed immutable sections. Try Zstandard 3
with codec identification, length and checksum per section, bounded decompression,
and a compatible offline reader. Retain a standard-library option. Do not
compress and rewrite the live database on every edit. Prototype indexed,
independently decodable cold blocks with a bounded decoded cache, reverse
name index, singleton rows and measured cold/warm lookup before any schema
change. [Previous block trials](https://github.com/Julesc013/archivist/blob/17b96f1ecb2a6b9850ea4dabbd3c45c1cb69f380/review/scale/observations.md) excluded
the reverse name index and sometimes increased storage.

Write into a fresh owned partial outside protected sources, verify decoded
content and dependency integrity, flush and publish without replacement.
Test restart at each boundary. Reopen in a new location and compare the
observation and plan before offering cleanup. Refuse cleanup while linked jobs,
unresolved writes or unique records depend on that workspace. Keep the previous
good save, never auto-run imported work, and never reclaim staged archives,
sources or unknown files as workspace cleanup.

## Forecasting an archive

### Current evidence

1. [Classification](../../../source/inventory.py) starts with text, compressed
   or unknown. [Composition](../../../source/composition.py) separates structured
   text (such as CSV and JSON) and archives (including ZIP-based Office files).
   Each family has three bands, below 64 KiB, 64 KiB to below 1 MiB, and at
   least 1 MiB. Each occupied band records file count, logical bytes and the
   sum of per-file 512-byte padding. Large memberships of 64 files or more can
   reuse the saved mix. Names are hints.
2. [The estimator](../../../source/analytics.py) prefers a verified size for the
   same observation, paths and recipe. Then it tries a matching experiment
   among the eight recent matching sample records, favouring complete coverage
   for the selected recipe. Next come comparable verified
   TAR history, then the offline assumptions. TAR history requires compatible
   method, level, headers, preservation profile, dominant class, size within
   a factor of 16 and at least half the byte shares in common. ZIP and 7z
   have separate size evidence. For ordinary ZIP Store and 7z Copy, price
   the recorded member names and lengths using the actual container layout.
   That calculation supersedes a partial sample. Measurements of one build do not guarantee
   byte-identical output on a rebuild.
3. Without observed evidence, compressed payload assumptions retain 50% of
   text, 35% of structured text and 100% of other bytes. For files below
   64 KiB add ten percentage points to the two text rates. Add framing.
   There is no unmeasured level bonus. For example, 4 GB of large CSV plus
   6 GB of JPEG gives 7.4 GB before framing. An archive with many tiny
   files can be dominated by per-member overhead.
4. [Sampling](../../../source/sampling.py) is optional and reviewed separately.
   The CLI permits 1 KiB–64 MiB per package. The desktop offers 1, 4, 16, 32
   and 64 MiB, initially 32. The selector covers nonempty bands, apportions
   by bytes, isolates large contributors where possible and draws the rest
   deterministically using node IDs. At most 48 files are selected. A partial
   read can use start, middle and end or the two edges and four interior
   windows. Each selected region is read once and reused across settings.
   OS read-ahead and seeks can cost more. An explicit whole-package trial
   can exceed the ordinary 48-file selection. Require 1–512 nonempty members,
   at most 768 in total, names within 256 KiB and data within the read
   budget. Try only the planned setting and at most one requested alternative.
   Omit per-file windows and hints from the stored result. Compare the
   [measured trade-off](../../validation/3.0-alpha-checkpoints.md#matched-forecasts)
   before changing defaults.
5. For complete coverage within the replay limits, assemble one TAR stream
   in build order or reproduce independently coded ZIP and 7z members.
   For partial coverage project each band's sampled ratio onto its full bytes. Cases include
   file boundaries for ZIP and non-solid 7z, small complete PAX members and
   a bounded repeated-data adjustment for Zstandard, XZ, LZMA2, Deflate and
   bzip2. Compare two lengths of the framed PAX stream only for uniform
   whole records with a shared edge. Keep straight extrapolation and unread
   exposure visible. See [diagnostic limits](../../guides/review-and-calibration.md).
   Trial settings will not silently change the plan. The suggestion picks the
   shortest measured encode plus decode time among settings within 2% of the
   smallest projection, including ties. This is a trial-time preference.
6. **Forecast**, **conservative allowance**, **verified object length** and
   **observed media consumption** are separate. A projection never grants
   space. Estimates of payloads exclude other set objects. Account separately
   for manifests, metadata, recovery kit, parity, filesystem allocation,
   staging, replication, transport and reserves as applicable.

### Proposed coefficient data

The [first controlled comparison](../../validation/3.0-alpha-fit.md) showed how quickly
accuracy changes when the same producer starts writing different content.
Keep learned coefficients as optional offline advice. Preserve the ability to
skip all sample reads. A stable extension alone cannot establish that the
previous producer or content pattern still applies.

Start with the requested family × algorithm × level table. Partition each
family by size band. Version the container, framing, provider, effective
options, dictionary or window, order policy and training corpus alongside
it. A ratio means **encoded bytes divided by input bytes**, including values
above 1. Do not apply a whole-TAR ratio to data and then add TAR framing a
second time. For uncompressed data use the actual framing rules.

Store a sparse, versioned data file. Each populated cell should keep the
aggregate input and encoded bytes, number of independent workloads, coverage,
error percentiles, date and evidence origin. Keep framing costs in an explicit
separate term when trained on payload only. Weight ratios by bytes and
maintain counts for per-file costs. A million zero-byte files have no payload
ratio but still incur framing. Use a documented broader fallback for a missing
cell. Do not invent a universal level curve. Starting coefficients, operator
overrides, local observations and staged sizes must be distinguishable.
A single mixed archive gives one total and cannot identify fifteen separate
ratios. Train on isolated groups or keep the observation at whole-package scope.

Measure residuals against independently verified builds before adding them to
history. Split training and evaluation by collection and time, avoiding the
same content in both. Cover source code, logs, scientific arrays, databases,
disk images, compressed media, tiny files, long names, already compressed or
opaque data and mixed archives. Keep order, package boundaries, codecs,
non-default settings, cold and warm providers and metadata profiles explicit.
Avoid claiming a 95% interval from a few correlated tests.

**Proposed target for evaluation.** On unseen collections, aim for under 10%
absolute relative error on at least 95% of individual payloads and at most
5% byte-weighted absolute error in each advertised workload family. Report
the median, upper tail, worst absolute shortfall in bytes, underprediction
frequency, total per-volume signed error and overhead separately. Include
absolute bytes for tiny outputs and undefined percentages for zero actual
bytes. These are proposed engineering targets. [The measured series](https://github.com/Julesc013/archivist/blob/17b96f1ecb2a6b9850ea4dabbd3c45c1cb69f380/review/scale/retention.md#compression-accuracy)
does not establish them. Add sample windows only when they change a decision,
using a pre-agreed ceiling on bytes, opens and time. Prefer real ordered
archive segments and a held-out comparison over simply raising the file count.
If a full pass is justified, stage and keep the verified result once. A future
count-only run of the same writer would cost another pass if the result is discarded.

### Tape decision

For plain output, compute record costs and measure the final sealed objects.
For software compression, measure the same objects after encoding. With drive
compression disabled, account for the host stream plus the actual medium's
framing, files, position, reserves and remaining capacity. With hardware
compression enabled the drive acts on the **stream actually sent**, possibly
already compressed. A nominal multiplier applied to the source or stacked
on top of a software forecast cannot reserve capacity. Retain optional
per-drive observations separately by model, firmware, medium and workload.
See [IBM's LTO capacity guidance](https://www.ibm.com/docs/en/7m1sde?topic=hhl6tdf-lto-features), [IBM's accounting example](https://www.ibm.com/support/pages/does-auditoccupancy-report-include-tape-drive-compression)
and the [media contract](../../specs/15-media-capabilities.md).

Use the conservative native allowance with reserve until placement has
measured input sizes. If the proposed contents only fit by assuming drive
compression, plan another cartridge or reduce the selection. Preserve
independently recoverable groups and handle early end of media. Reconcile
readback, finalisation, unload and reload separately on qualified hardware.

## Where a filesystem can save work

For a fresh arbitrary tree, count every eligible entry or obtain equivalent
trusted evidence. Reading attributes can be far cheaper than reading file
contents. A complete fresh walk is linear in entries plus the names and
metadata processed. A reduced report mainly saves writes and later storage.
For repeated work, cache a verified immutable observation or consume a
continuous change feed tied to the same scope. Check for renames, deletions,
hard links, permission changes, missed events, replaced devices, exclusions,
mount crossings and provider changes. Invalidate affected coverage and fall
back to enumeration whenever continuity is uncertain.

The rows below are design options to benchmark. The current production
paths are the direct filesystem walk, optional Windows Everything integration
and explicit EFU import. A provider capability does not qualify a host.

| Provider or family | What can help | What still needs evidence |
| --- | --- | --- |
| Windows NTFS | [Directory enumeration](https://learn.microsoft.com/en-us/windows/win32/api/minwinbase/ns-minwinbase-win32_find_dataw) includes sizes. A warm Everything index or [MFT enumeration](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_enum_usn_data) can accelerate discovery. [USN changes](https://learn.microsoft.com/en-us/windows/win32/fileio/change-journals) can narrow subsequent reconciliation. | [USN records](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ns-winioctl-usn_record_v2) alone lack logical size. Resolve names, multiple links, reparse points, identity, streams and scope. Measure initial index creation separately. An EFU export has no inherent freshness guarantee. |
| FAT variants, exFAT and other mounted Windows volumes | Use sizes returned by directory APIs where available. [exFAT stream entries](https://learn.microsoft.com/en-us/windows/win32/fileio/exfat-specification) describe their own streams. | Walk descendants. No inherited assumption of NTFS index or journal support. Test timestamp resolution, case handling, volume identity and actual driver limits. Probe ReFS capabilities separately. |
| Linux ext2/3/4, XFS, F2FS, JFS, UFS and ordinary POSIX mounts | Use batched enumeration and attributes. [ext4 entries](https://docs.kernel.org/filesystems/ext4/directory.html) expose names, inode numbers and often type. [Python DirEntry](https://docs.python.org/3/library/os.html#os.DirEntry.stat) caches attribute results. | On Unix the first stat still requires a system call. Reuse results safely. Verify final opens independently. Test cold rotational, warm cache and remote behaviour separately. |
| Btrfs and ZFS | A fixed snapshot can stabilise traversal. [Btrfs quotas](https://btrfs.readthedocs.io/en/latest/btrfs-qgroup.html) and [OpenZFS dataset properties](https://openzfs.github.io/openzfs-docs/man/master/7/zfsprops.7.html) can give useful scope-specific totals. | Extent ownership, sharing and dataset accounting differ from the logical file stream. They do not supply selected member names or type histograms. |
| APFS and HFS+ | [Apple enumeration](https://developer.apple.com/documentation/foundation/filemanager/enumerator%28at%3Aincludingpropertiesforkeys%3Aoptions%3Aerrorhandler%3A%29) can request properties together. [FSEvents](https://developer.apple.com/library/archive/documentation/Darwin/Conceptual/FSEvents_ProgGuide/UsingtheFSEventsFramework/UsingtheFSEventsFramework.html) can identify folders to revisit. | Check dropped events, clones, case and normalization, resource forks and selected metadata. Do not assume that a fast recursive total exists on every mount. |
| Network, removable and offline sources | [SMB directory information](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fscc/b38bf518-9057-4c88-9ddd-5e2d3976a64b) and [NFSv3 READDIRPLUS](https://www.rfc-editor.org/rfc/rfc1813.html#section-3.3.17) may avoid per-entry round trips. Prefer an authoritative server-side snapshot or catalogue where available. | Measure stale metadata, reconnect, throttling and partial access. Avoid triggering cloud recall during a metadata-only estimate. A remote total without membership is a hint. |
| LTFS and sequential tape | A current [LTFS index](https://www.ibm.com/docs/en/storage-archive-sde/2.4.7?topic=overview-data-access-using-storage-archive-index) or a sealed Archivist manifest can support offline planning. | Verify medium identity and index generation. Raw sequential media may need a sequential catalogue pass. Avoid random content sampling by default. Verify payloads separately. |

## Implementation order

1. Publish the cost and uncertainty breakdown in shared CLI and desktop review.
   Start with report depth over an existing exact project. Test layers 1, 4,
   16, All and branch overrides against an independent full traversal. Check
   empty, flat, very deep, very wide, inaccessible and interrupted cases.
2. Prototype streaming summaries and compact exact RAM storage behind the
   same logical reader. Compare CPU, last original read, settled and peak
   RAM, scratch and lookup times with the current database. Repeat with
   long high-entropy names, unique hashes, millions of entries and 16/32 GB
   memory scenarios. Test memory pressure and cancellation before defaulting.
3. Add explicit save and reopen for selected observations with their plan
   dependencies. Verify compression, exact membership, readback and unbound
   import before testing any owned cleanup. Inject crashes during spill,
   snapshot, compression, publication, import, binding and retirement.
4. Benchmark the versioned ratio model, order-aware sampling and measured
   stage against the current estimator. Report confidence only where supported.
   Keep the placement tests independent of forecast quality.
5. Continue the [existing Beta 1 backlog](../../../TODO.md#remaining-beta-1-software),
   especially cross-generation merges, recovery with unavailable locations,
   large/deep traversal, shared command review, accessibility, provider limits
   and native handoffs. The [roadmap](../../../ROADMAP.md) retains physical
   trials after the beta series and before RC 1. These experiments create no
   release authority or new mandatory date.
