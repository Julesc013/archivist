# 12 — Settings and source acquisition

## Settings and precedence

**SET-01.** CLI and HTTP MUST use the typed `ArchivistSettings/1` service. A
workspace stores one operational document in its existing settings table.
The 3.0 development default caches normalised suffixes. Content hashing and
leaf fingerprint caching are opt-in. A saved false override still disables
the suffix cache. Previously resolved jobs and observations retain their choices.

Effective options are built-in defaults, then saved workspace overrides, then
explicit operation options. Explicit `false`, zero and empty strings MUST NOT be
mistaken for omitted options. The filesystem backend is the built-in default on
every operating system, including upgraded workspaces without saved opt-in.

Workspace reserves and the whole-subtree, merge and text thresholds accept
AP2 aggregate quantities. Review and execution decode decimal strings only
in declared byte fields. The desktop keeps the last byte when converting
between bytes and decimal GB. Minimum, target and maximum package sizes
remain subject to the independent reader's single-package bound.

**SET-02.** `settings_update` and `settings_reset` MUST validate the complete
candidate and cross-field policy before writing. They require the revision
reviewed by the caller. A stale revision fails without overwriting another
client's changes. Application writes hold the workspace writer lock; the
settings document, mirrored appearance preference and operation receipt commit
together. A stop before the receipt leaves the previous revision intact.
Required verification, source protection and publication rules are not settings.

**SET-03.** `settings_resolve` returns detached effective arguments, the settings
revision and per-setting origins. Queued work MUST persist that resolved result.
Later settings changes MUST NOT change a queued operation, immutable plan,
approved arguments or recorded build options. Fresh capability and approval
checks remain required before execution. `Application.resolve_arguments` is the
convenience interface that returns only the effective arguments.

**SET-04.** Presentation preferences retain their existing API shape. A complete
preference batch is validated before any value is committed. Operational settings
documents MUST NOT leak into the preferences response. Appearance is shared with
the typed service; changing it advances the settings revision.

| Operation | Input | Output |
|---|---|---|
| `settings` | None | Effective values, saved overrides, origins, revision, workspace |
| `settings_schema` | None | Typed fields, defaults, units, bounds and descriptions |
| `settings_update` | `changes`, `expected_revision` | Complete saved settings record |
| `settings_reset` | `expected_revision`, optional `keys` | Selected overrides removed; omitted keys resets all |
| `settings_resolve` | `action`, `arguments` | Detached effective arguments, revision and origins |
| `settings_check` | `tool=everything`, optional root/executable/instance | Bounded observed readiness; does not enable a provider |

## Everything policy and evidence

**ACQ-01.** Tool discovery and diagnostics MUST NOT enable Everything acquisition.
An explicit saved or per-operation backend selects it. Required mode never
silently performs a filesystem scan. Explicit `auto` mode may fall back and MUST
record the reason and actual backend.

**ACQ-02.** Readiness checks invoke explicit argument vectors through the bounded,
cancellable tool runner. They inspect the configured executable, ES and
Everything versions, named-instance IPC, and optionally source availability and
a bounded root query. Supported live acquisition requires Everything 1.5 or later.
The current ES adapter cannot establish the database-loaded state, all required
indexed-field flags, exclusion settings, complete root coverage or current
freshness. These remain `unknown`; `complete` remains false.

**ACQ-03.** `index_policy=report` permits explicitly requested indexed acquisition
and retains its unproven coverage in provenance. `require-complete` refuses
indexed acquisition because this adapter has no completeness certificate.
`reconcile` explicitly enumerates the filesystem, including files omitted from an
index, and records the requested provider, actual backend and reason. It does not
call a filesystem walk an indexed scan. Size/mtime equality is not content identity.

**ACQ-04.** Rescanning a registered source MUST use the same Source ID and create
a new immutable observation. Earlier observations and plan fingerprints remain
unchanged. Neither a rescan nor a successful index query establishes a consistent
point-in-time snapshot of a live filesystem.

A reviewed filesystem scan MUST check the approved root again after
enumeration and reconciliation, before committing a usable observation.
For an owned snapshot, compare the full provider record at execution and
again at that final check. Save its identity and consistency scope with the
observation. A change or failed check leaves no usable result. The final
check requires the same source attachment through reconciliation. Live
enumeration still cannot establish a point-in-time view.

**ACQ-05.** `scan_diff(snapshot_id, target_snapshot_id, limit, offset)` compares
the target baseline with the selected observation, requiring the same Source ID
and completed states. It MUST NOT open source payloads or mutate either record.
It reports added/removed paths, changed observed fields and unchanged metadata;
recorded equal/different SHA-256 values are distinct from untested contents.
Equal size/mtime alone MUST NOT be reported as content identity. A path absent
from an observation is not proof that it is absent from the current source.

The result includes coverage for both observations, even on an empty page.
Errors mean incomplete coverage. Index-only input has unproven coverage.
Filesystem observations with exclusions or other issues need review.
Require reconciliation before inferring a deletion in any of those cases.
An enumerated live tree can still change during a scan.

The comparator merges children in binary name order and visits each directory
before the next sibling. It retains up to 1,000 requested changes, the active
ancestry and at most two child cursors. It resumes each parent by the last
directory name. Depth follows the inventory's relative UTF-8 byte boundary.
The walk checks cancellation and rejects malformed paths or unreachable rows.
Every page examines both complete observations to compute totals. The GUI
shows progress and offers only same-source baseline choices.

## Interface contract

CLI `settings show`, `settings schema`, `settings set KEY VALUE [KEY VALUE …]`,
`settings reset KEY [KEY …]` / `--all`, and `settings check everything` share the
same service. `--revision` allows a script to reject a stale edit explicitly;
otherwise the CLI reads the current revision immediately before its atomic
mutation. Boolean and numeric settings use JSON values (`true`, `false`, `0`).

The Settings page MUST maintain a local draft until Save. Cancel discards it.
Save submits one batch and the displayed revision, reports validation/stale
revision errors, and does not resubmit an uncertain operation automatically.
Workspace changes invalidate draft/read responses. Immutable observation type
summaries need not be queried on every directory navigation.

## Provider references

The implementation follows the documented ES `-version`,
`-get-everything-version`, `-instance`, `-timeout` and bounded query arguments:
[voidtools ES interface](https://www.voidtools.com/support/everything/command_line_interface/).
Waiting for database loading is distinct from proving coverage:
[Everything_IsDBLoaded](https://www.voidtools.com/support/everything/sdk/everything_isdbloaded/),
[Everything_IsFileInfoIndexed](https://www.voidtools.com/en-us/support/everything/sdk/everything_isfileinfoindexed/),
[index configuration](https://www.voidtools.com/support/everything/indexes/).
# Bounded filesystem traversal

Filesystem scanning retains at most a 1 MiB directory-frontier spool in memory
(plus one bounded encoded path and runtime buffers). Wide frontiers spill to an
owned disposable file in the checked workspace. The source tree never receives
the traversal spool. Scans retain the existing depth-first order, immutable
observations and hash checks. A stopped scan remains failed evidence; the spool
does not grant resume authority over a changing source tree.

Reconciliation uses the same bounded cache for parent-directory eligibility and
reads evicted values from SQLite. Excluded descendants cannot become eligible
because a cache entry was discarded. Queue peak entries/encoded bytes, configured
memory budget and whether it spilled are recorded with scan counts. These are
frontier measurements, not whole-process memory or physical-device throughput.

`test_scan_frontier_v24.py` checks a 20,000-entry spill with bounded Python
allocation, exact LIFO/Unicode paths, short/corrupt spool handling, cleanup error
precedence, real hashed scan equivalence and exclusion propagation after eviction.

## Optional summaries on dev

`survey` accepts exactly one live root or saved observation. Zero stores no
entry paths in the result. Finite N keeps files with fewer than N separators.
At directory depth N emit its name and eligible subtree totals, including
that directory. All retains every eligible name. The root contributes one
directory to overall counts. Logical bytes, largest file, TAR member budget,
padding and optional category-by-size counters remain additive except for the
maximum. A live walk checks directory binding and exclusions but omits
collision reconciliation. Recorded scope inherits the original coverage gaps.

A reviewed reduced `export_inventory` emits gzip UTF-8 JSON Lines with an
`ArchivistSummary/1` header, zero or more file, directory or subtree records
and exactly one totals trailer containing state, issue counts and scope.
Read the complete trailer and verify the stream before relying on any count.
The producer checks its decoded bytes before no-replace publication. No
summary is an observation, a recovery manifest or executable authority.
Full inventory export without a depth retains the established format.
