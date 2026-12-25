# Inventory detail and flexible package sizes

**22 December 2026 · Design for 3.0 Beta 1**

[Working data](WorkingData.md) gives measurements, portability limits and the provider matrix.
[Grouping](DirectoryPlans.md) describes the existing planner. [Queue](../../../TODO.md) records implementation status.

## Development status

The [operator guide](../../guides/scan-options.md) covers the live and offline
summary, disk project, disposable exact trial and optional checked full save.
The single-command trial closes on completion. The desktop and interactive shell can also retain one private project, replan offline and export later. Optional crash checkpoints and safe retirement of old durable projects remain open.
The driver [working_modes.py](../../../review/scale/working_modes.py) compares
five runs in fresh processes. Use a clean checkout and a disposable local parent.

## One walk, three uses

| Use | Minimum evidence | Consequence |
| --- | --- | --- |
| Estimate a source | Counts, logical bytes, exclusions, failures, largest file, per-file TAR costs and optional family totals | Can discard leaf records immediately. Never use this as a build list. |
| Edit or return later | Exact entries, parent links, identity, eligibility, change evidence, plan membership and policy | A temporary project may run in memory. A save needs the full observation closure. |
| Execute or resume | Durable accepted revision, original bindings, current authorisation, interruption state and readback | Refuse execution from a summary. Recheck all bindings and limits on reopen. |

Offer an explicit choice of volatile and durable storage. A pure estimate must not
require creating a database, jobs, logs, configuration or scratch. The OS may
still update access times, page memory, cache reads or recall remote metadata.
A desktop with an open project already has a control workspace. Explain that
boundary separately. Refuse an exceeded transient budget without unapproved spill.
Do not trade identity and exclusion checks for smaller executable records.

### What to omit

Keep counts and coverage even with no filename retention. In summaries offer
separate switches for classification and visible names. Never retain inode,
device, timestamps, owner, attributes, hashes, sample contents or issue paths in
a totals-only report. A summary cannot establish portable name uniqueness.
Mark errors, exclusions and skipped boundaries even in the smallest mode.
For full projects keep the optional extension, metadata fingerprint and
early SHA-256 choices. Make reusable package composition caching optional.
Keep per-record provenance and staging verification independent of these switches.

### Depth

Use root listing = 1. Zero means whole-source totals. A finite positive integer
keeps the files through that listing plus one aggregate per immediate boundary
folder. All keeps each name. A real traversal cutoff makes the unseen portion
unknown. Changing only a report depth never triggers a source read.
Prefer a full scan and an explicit summary export when the operator may need
to revisit individual names. Offer a matching group preference and outer layout
as a one-off convenience. Always allow independent changes. Grouping counts
folders below root. An outer depth can only show actual anchor components
and is limited to the supported layout range. Never truncate the restored tree.

### Target, tolerance and hard constraints

A target of 100 GB with 10% flexibility and a hard maximum of 150 GB permits
an intact 107 GB group and asks the planner to look inside a 114 GB directory.
At 20% both may fit. With maximum 100 GB neither can exceed 100 GB. The
calculation includes the planner's framing budget and uses integer bytes,
with any fractional byte rounded down. An explicit keep-whole threshold
can further lower the cohesion preference. The matching floor is the ceiling
of minimum payload multiplied by (100 − flexibility) / 100. An explicit
merge threshold takes precedence for pooling. Saved upper-only decisions
retain their original minimum. For new standard sizes use 10% on both sides.
Zero aims for target. The [guide](../../guides/scan-options.md#size-a-plan-for-a-cartridge)
explains how archive sizes follow the inventory and how to override them.

At each requested boundary descend into the oversized subtree, even if its
first four levels have a single 8 TB child. Split direct files locally and
reconsider compatible small residuals. A single file over the preference
can remain whole within the hard limit. A file over the hard limit must stay
visible and blocked. Show its required allowance and invite an explicit new
plan or a larger medium. Preserve the reader count ceiling, per-object limits,
capacity reserve and metadata closure. A manual merge cannot override them.
Never use guessed compression to lift an admission limit.

### Research and proof

- [SQLite memory databases](https://sqlite.org/inmemorydb.html) are private to
  one connection by default. Prefer a private connection and a bounded lifetime.
  [Page count](https://sqlite.org/pragma.html#pragma_max_page_count) constrains
  the main database, not process RSS, temporary sorting, caches or Python objects.
  [Temporary storage](https://sqlite.org/tempfiles.html) needs its own tests.
- [The backup API](https://sqlite.org/backup.html) supports a consistent copy.
  Exercise exact save, verification, interrupted close and a new unbound import
  before relying on automatic retirement. Do not delete an existing workspace.
- [Directory iteration](https://docs.python.org/3/library/os.html#os.scandir)
  can provide or cache metadata. Count uncached requests separately from
  content bytes, database writes, write amplification and physical device wear.
- Keep the existing estimator as the comparison. Measure identical populations
  and budgets. Reuse already available bytes and actual member order wherever
  possible. Reject improvements that merely hide misses in a weighted average.
  Keep all error claims scoped to the independent workload and codec.

Test flat and very deep trees, inaccessible entries, hard links, sparse files,
unusual names, cancellation, changing roots, budget exhaustion, parent/name
collisions, cross-mount policy, count limits, target rounding, handoff and
recovery. Keep replay fixtures for every public behaviour when changing a store.
