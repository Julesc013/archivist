# 05 — Planning and capacity

**CAP-01.** Logical bytes, estimated TAR/metadata bytes, measured encoded bytes
and observed availability are separate integer quantities with evidence bases.
Decimal GB/TB differ from binary GiB/TiB.

**CAP-02.** A package footprint is payload + compressed manifest + receipt + any
declared PAR2 sidecars. Each
used destination additionally budgets the recovery kit and headroom. Measured
allocation uses validated actual object lengths. Available corrupt evidence fails
visibly; unavailable builds fall back to explicitly labelled estimates.

**CAP-03.** Reserve 4 MiB for copy metadata per used destination in addition to
the recovery controls. For inline sets charge the measured full source kit.
For [paged sets](03-bundle-format.md#paged-recovery-catalogues) charge the
generated controls for the actual selection, including repeated directory
packages. Count each reference, escaped HTML row and receipt checksum once
per physical placement. Include the scope, count digits, publication protocol,
instructions and retained reader. A rejected placement cannot consume those
bytes. Fall back to the source kit estimate when a placement includes
unbuilt packages. Copy preflight rechecks the selected controls. Every object
must fit the destination file limit and all generated metadata must fit the
reserved space before publication.

Credit completed owned objects only after checking their bytes and identity.
On ordinary disk, an interrupted object can receive a separate credit for
the exact prefix checked against staging under the current copy approval.
Charge the prefix once as occupied space and remove it once from the bytes
still required. It counts towards either the package or the recovery helper,
never both. Unclaimed files remain charged. Full replica readback is mandatory.
The [interruption tests](../validation/3.0-alpha-copy-recovery.md) define the
checked cases and remaining limits.

**CAP-04.** Reconcile observed free space, configured capacity/occupancy and
reserve. Do not subtract formatting overhead twice from mounted free space.
No predicted compression or additional hardware-compression credit authorizes
copy. File lengths do not predict physical allocation on every filesystem;
reserve remains an operator/media input.

**CAP-05.** Staging retains completed packages. Budget pending payloads,
manifests and receipts separately from [generation controls](../../source/staging_space.py).
For each medium estimate the reader, escaped paths, source declarations, directory
dependencies, lineage and local reference rows. Allow four control copies at peak
(public, rollback, staged and replacement), accounting for retained bytes once.
The structural allowances are 16 KiB for framing, 1 KiB per reference before
path charges and 64 KiB for the transaction. These are estimates. Recheck
storage during work and report allocation, flush and publication failures.
An interrupted build may reuse only packages checked against the original plan
and bytes. It never evicts sealed packages automatically.

Pool edits and manual releases commit with their operation record. A stop
before that commit or a failure to save its receipt leaves the prior pool
and claims intact. A resumed build keeps the placement but renews the claim
ID. [A stale release fails as a unit](../../tests/test_staging_v23.py).
Pool changes recheck attached media before committing. An interrupted claim
retains its storage path and capacity domain. Build intent commits as one
selection before payload work so restart can find the pins. A stop during
renewal preserves the previous claim IDs until that checkpoint. Complete or
fail the selected claims for each set together. Preserve earlier completed
sets if a later set fails. A failed receipt requires fresh verification.

**PACK-01.** Directory-first grouping and first-fit decreasing media placement
are deterministic under identical ordered inputs. Minimum/target are soft goals;
maximum is hard. Oversized files are blocked, not silently fragmented. No global
packing optimality is claimed.

**PACK-02.** Keep fitting child subtrees whole. Root direct files may stay together
up to the whole-group ceiling; this does not merge every separate top-level
project. Reasons/anchors/policy remain inspectable. Manual edits preserve
exact-once membership and lineage.

**Manual move.** Resolve `node_ids` on the frozen observation. The optional
`keep_node_ids` list consists of non-overlapping, proper descendants of
selected folders, each containing at least one eligible file. Subtract those
summaries from the review and encoding choice. Prune those branches for both
lock checks and execution. Preserve directory records, reject an empty result,
compare the count for each root with the reviewed count, and check exact
membership again before publishing a revision. No source access is needed.

**PACK-02b · 3.0 development.** `--group-depth` is a preference for
intact branches, counting folders below the recorded source root. Zero
or omission under factory settings uses automatic grouping. Positive
levels through 524,288 are accepted within the inventory path bound.
Direct files above the boundary still have owners. Oversized groups
descend or split. Compatible undersized groups may pool across the
preferred boundary. Empty directories remain in the directory catalogue.
The automatic policy omits the zero field from frozen records. A positive
preference participates in the plan fingerprint and portable handoff.

`--outer-depth` independently limits original anchor components outside
the package (0 to 524,288, factory default 4). A paged `packages` response gives
the exact relative staging directory in `layout` for each returned ID,
using the writer's path calculation. The namespace and package ID always
remain. Neither setting truncates the observation or restored path.
Build and disk copy check known component and path bounds for the
selected output, including private write names. A displayed path does
not imply that the target accepts it.

**PACK-02a · 3.0 development.** New automatic plans start with Zstandard level 3 over PAX TAR unless a workspace setting or the request selects another encoding. Use the explicit positive pooling threshold or the minimum. Zero for both disables automatic pooling. Pool compatible small root and sibling units from one observation and encoding, including level. Continue filling combined local groups towards the target, preserving intact projects. A remaining undersized pool can join a fitting established group even above target. If necessary reconsider its original parts separately. Recompute the TAR budget with one group allowance, then recheck complete logical membership. Keep directory records out of data groups. Changing defaults does not revise an existing plan. See [examples](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.5/rc2-packing.md).

**PACK-03.** Logical membership is exact once. Allocation places complete
payload groups: each payload plus every directory-metadata package for its
source observation. Metadata shared within a medium is charged once; another
medium that needs it receives and is charged for another physical copy. Atomic
fit checks include every payload, manifest, receipt and control-file limit. A
group whose closure cannot fit remains unallocated; uncovered metadata-only
packages may be placed independently.

The returned per-medium package list is the concrete complete copy selection.
Physical-replication fields explain metadata copy counts and additional bytes;
logical membership remains unchanged. Explicit copy/verify/restore selections
remain exact. Diagnostics describe required metadata as available, missing or
unknown without silently expanding a deliberately exact selection.

**PERF-01.** Report workload, interpreter, filesystem, scale and phase with every
benchmark. Small fixtures do not establish million-entry memory bounds or tape
streaming speed. A buffer absorbs temporary deficits, not a sustained source/
compressor throughput shortfall.

**PERF-02.** Each directory-path cache is limited to 8,192 entries and 8 MiB of
retained scalar key/value object sizes. Container overhead is additional but
bounded by entry count. An oversized entry is not cached. Eviction never deletes
SQLite evidence, changes identities or weakens cycle detection. These cache
limits are not a whole-process memory guarantee.

**PERF-03.** Member/node inner joins keep deterministic ascending node order.
Where `n.id=m.node_id` is the join predicate, order by the equal `m.node_id` key
so the existing `package_members` index can provide that order without a separate
sort. Preserve exact rows, page boundaries, plan fingerprints and encoded member
order. Query-plan and timing evidence is runtime/workload specific; additional
indexes require a separate ingestion/storage tradeoff measurement. See the
[2.3 query microbenchmark](../validation/2.3-query-performance.md).


**CAP-06.** A media entry's `kind` is `disk` by default or explicitly `ltfs`.
Mounted-LTFS placement includes `protocol_metadata_bytes` for its ownership
ledger and commit records, in addition to the recovery kit and package objects.
Do not export that protocol cost as free space or omit it from reviewed placement.
Actual copy preflight still checks the observed mount and every written object.

**EST-01.** Historical compression feedback is advisory. Match codec, level,
preservation profile, data class and a bounded comparable-size range. Report
sample count, observed byte basis, range and bounded-history truncation. An
observed range is not a statistical confidence interval or future capacity
promise. An unmatched package falls back to a labelled conservative estimate.
A forecast never rewrites immutable grouping or authorizes predicted copy savings.

**EST-02.** Only freshly content-verified build receipts or an explicitly
re-verified set can create compression measurements. Failure to persist optional
measurements after a completed build is a separate warning; it must not corrupt
the archive or manufacture an unsuccessful copy. Identical evidence is counted
once. Invalid available measurements fail visibly rather than silently becoming
credible historical data.

**REVIEW-01.** Reviews and duplicate reports state their limits, offsets, totals,
source availability and verification basis. Review reads catalogue/manifest
metadata, not source or archive payloads. Duplicate groups use recorded size and
SHA-256 evidence and disclose how many files lack usable hashes; they do not
change membership, delete bytes or create dependencies between packages.
Truncated media-package selections do not produce an executable whole-selection
command. Exported HTML escapes user-controlled text and requires no JavaScript.

**EST-03.** Extended-profile no-source-read estimates add a PAX allowance of
128 KiB per file/directory, covering the bounded raw values, names and framing.
Staging/media also add 256 KiB/member for the bounded compressed manifest.
Expose both components and their combined profile-limit allowance; do not label
baseline-only bytes sufficient for the extended profile. Measured completed
artifacts and current metadata-aware build preflight remain tighter evidence.

**CAP-07.** An unspecified allocation profile can use a compatible saved build's
measured profile. An explicit incompatible profile cannot borrow those artifact
lengths; an explicitly supplied contradictory bundle fails. Unbuilt PAR2 is
excluded from ordinary allocation because it is a build option, not a stored plan
property. Requested build preflight budgets it and completed-bundle allocation
counts measured sidecars. State this boundary before treating an estimated fit
as a media plan for a parity-enabled archive.

**PACK-04 · 3.0 development.** The matching standalone reader sets the hard
member ceiling for each payload and directory package. Check this ceiling
even when a whole subtree fits by bytes. A direct range split on count alone
balances the tail. Consolidation may not rejoin groups beyond the ceiling.
An illegal move or merge refuses the revision atomically. Stored and actual
counts are checked on build preflight. Portable handoff also counts its header,
all packages, all observations and issue rows before opening an export.
The terminal record is separate. A buildable local plan may exceed the
current single-stream portable handoff limits.

**PACK-05 · 3.0 development.** An explicit integer `--target-slack` from 0
to 100 sets a preference of min(maximum, floor(target × (100 + percent) / 100)).
Use this for automatic subtree descent, local direct-file grouping and the
upper edge of residual pooling. A nonzero `keep_whole` may lower the intact
branch threshold. A single member may exceed a preference. Recheck the final
format budget, reader bounds, maximum and independent allocation constraints.
An omitted value preserves prior grouping and plan identity. Automatic depth
accepts `--group-depth auto` as well as zero. The optional `--no-cache-mix`
suppresses new reusable mix records. Existing evidence remains available.
Neither setting changes a frozen observation.

When a percentage is explicit, keep filling compatible combined residuals
from different parents through the preferred allowance. Leave intact groups
separate at this step. Reserve a unit for the remaining same-recipe tail
when the whole tail including that unit can meet the minimum and fit both
byte and reader ceilings but would overflow the current combined group.
This is a local packing heuristic. Existing revisions and the automatic
policy with no explicit percentage retain their prior behaviour.
