# 13 — Workspace evolution and durable local evidence

The development workspace is at schema twelve. Published workspace formats
and archive payload identifiers retain their distinct version contracts.

## Continue a temporary project on disk

On dev, `import` takes exactly one of a project file or the current
session proposal ID, plus a new output directory. A session review binds
the project, observation, plan fingerprint, proposal count, source root
and database length. A changed proposal invalidates it. A direct copy uses
the SQLite backup API while holding the proposal lock. It needs space
for an expanded database and local workspace changes. Use a private, fresh
backup target with its rollback journal in memory while it has no original
pages to preserve. Return it to DELETE mode before the binding reset.
Durable workspace transactions keep their existing journal policy.

A handled failure can remove the unpublished draft only if all its files
are still the singly linked regular files created for this attempt and the
private directory still has the same identity and exact contents. Unexpected
sidecars, replacements and unknown files prevent reclamation. A hard stop or
an uncertain rename can still leave a directory. Never sweep old drafts by
name. A failed copy cannot replace an existing workspace or silently close
the retained session.

Both inputs go through database checks and the same local binding reset
before publishing. Both SQLite connections poll for cancellation. Reset
source identities one at a time within the same transaction that disables
local device bindings. A stop rolls back the open transaction. The direct path records `ArchivistWorkspaceCopy/1` in
`IMPORT.json` with the pre-reset database digest and memory origin. A file
import records `AP2Import/1` and the original `project_format`. Neither receipt changes the SQLite schema
or the archive reader. A later workspace switch and source binding require
their own reviews.

## Exact byte counts

Schema 11 extends quantities in the existing tables. A schema 10 upgrade
checks the old representation and the references, then changes the version
in a transaction. Valid schema 10 rows need no rewrite. Disk upgrades keep
a verified backup. Replay upgrades only the private copy.

| Table | Fields that accept wide byte counts |
| --- | --- |
| `nodes`, directory rows only | `total_bytes`, `total_cost`, `text_bytes` |
| `destinations` | `capacity`, `max_file`, `reserve` |
| `staging_members` | `reserve` |

Let `M = 2^63 − 1`. Store 0 through M as SQLite INTEGER. Store M + 1
through M² as an unsigned 16-byte big-endian BLOB. The bound covers M
signed-size records. Preserve NULL only for optional capacity and file
limits. Reject negative values, floats, text, noncanonical lengths, small
BLOB-encoded values and values outside this domain. Schema 10 never
accepts a wide count.

Use [the quantity codec](../../source/quantities.py) at storage boundaries.
An ascending sort puts the compact integers first, followed by wide values
in byte order. Decode before arithmetic. Use `ap2_sum` on mixed values or
stream exact integers. Ordinary SQLite SUM can overflow or coerce a BLOB.
Keep identifiers, individual file lengths, package records and offsets in
their original domains. Desktop clients transmit large counts as decimal
strings to avoid rounding.

## Schema 12 on dev

The 3.0 development workspace uses `user_version=12` and exports
`AP2/12` (`.ap2`). New versions keep the AP2 name with their
actual schema number. The current reader accepts earlier `AP20Workspace/1`
through `/10` projects, `AP2/11`, `AP2/10` and the alpha spelling `AP2Workspace/10`. Detect the
format from the descriptor and check it against the SQLite snapshot. Save
to a new path. Readers limited to the earlier spellings cannot open new saves. Migration leaves archive
payloads intact. See [AP2 project files](../plans/3.0/AP2.md).
See [the separate archive contracts](03-bundle-format.md) for new builds. An explicitly approved upgrade
retains a verified backup of the prior schema under `migrations/`. Versions
1–5 convert both the inventory and ownership. Version 6 already has the
compact inventory and converts ownership. Version 7 retains its integer keys
and upgrades each member as a singleton while rebuilding the reverse index.
Version 8 adds a nullable mask in the migration transaction. Existing ranges
retain their ownership and get a null mask. A conversion needs room for
the old database, backup, replacement trees and transaction journal. Free
pages in a migrated database may be reused later. The measured sizes of
fresh workspaces do not predict immediate shrinkage after an upgrade.
Opening the automatic desktop default never performs migration.

Schema 12 creates `archive_catalogue_packages` with a primary key of
`(catalogue_id, position)` and unique `(catalogue_id, package_id)`. Each
row holds one ordered package record with its object list. The parent is
`archive_catalogues`. Earlier embedded lists remain readable until fresh
adoption. A schema 11 upgrade creates the table in the backed-up transaction
without re-encoding historical records. A private RAM recovery updates only
a checked disposable copy. Restore the original backup into a separate
workspace to use the previous program. Downgrading a version field would
hide the package records from the older reader.

The optional `archive_member_indexes` and associated lookup tables
are created during verified adoption. Their absence leaves the AP2/12
contract intact. Revision 2 stores full paths in `archive_member_names`.
Its names, kinds, timestamps, binary file hashes, package positions and sizes
remain readable. Reverification writes revision 3 to `archive_member_parts`
and drops the prior rows in the same transaction.

Revision 3 chooses a character count from the SQLite page size and records
it in `part_chars`. Each complete part identifies one child under the
current parent. A shorter final part holds the member, including an empty
part at an exact boundary. This preserves binary ordering across prefixes
and lets long related paths share branches. Traversal is iterative and
the part width imposes no path length limit. Reverify to rebuild the cache. A cache cannot substitute for sealed
[archive evidence](20-archive-fleet.md#external-catalogue-adoption).

Schemas 1–9 also convert diagnostics inside that transaction. `issue_groups`
interns the observation, severity, code, exact detail and directory prefix.
`issue_records` retains one ordered ID, group and optional node per occurrence.
An absent literal is valid only with a matching node in that observation.
Unmatched names, import errors and paths without a node stay literal. The
application supplies the temporary `issues` view. Upgrade compares the old
and projected rows field by field and refuses any difference before dropping
the old table. A checked schema 9 RAM checkpoint upgrades its private copy
only. Recovering it can require more space than the original image.

Fresh databases index the observation key for all nodes and add a smaller
eligible-directory index. Signed 64-bit device and inode numbers can be
integers. Larger values and imported strings remain text. All public reads
still see text or null. Existing compact node tables keep their earlier
indexes and text storage through this upgrade. No rebuild of a full node
table is needed solely to adopt diagnostic sharing.

`observation_keys` interns public snapshot IDs. Each `nodes` row uses one
integer key, its parent ID and one name component. There is one root per
snapshot. A unique parent/name index supports exact lookup, and a partial
index supports eligible directory enumeration. Recorded file SHA-256 is
either absent or a 32-byte binary value. The connection-local `observed_nodes`
projection retains all 22 logical columns, including lowercase hex evidence
and a distinct optional binary metadata fingerprint. No later staging hash
is written back to a historical scan.

`plan_keys` and `owner_keys` bind public plan and package identifiers to
workspace-local integers. Each `members` row binds a starting node ID and
a length from 1 through 8,192 to one owner. A unique (plan key, package key,
starting ID) index streams each package in order. A null mask covers every
ID in its range. A non-null mask selects positions inside one aligned page
of 512 IDs, counted from node 1. Bit zero of the first byte selects the
starting ID. The low and high endpoints must both be selected. Append an
eight-byte BLAKE2s checksum of the little-endian plan key, owner key, starting
ID (each unsigned 64 bits), span (unsigned 16 bits) and mask body. This
detects damage to physical ownership. Logical fingerprints still cover the
decoded membership.

Enclosing intervals may overlap when their selected positions are disjoint.
No selected ID may be missing or assigned twice. The inclusive end uses
checked signed arithmetic. Only open drafts can be packed. The writer
considers at least eight short runs per owner and rejects sparse or
unprofitable masks. Consecutive ranges remain compact without bitmaps.
Retrieval can seek in either direction, count set bits to skip pages and
read selected IDs in batches of at most 512. Composite
foreign keys prevent a package key from another plan entering a group.
`owned_members` decodes physical keys. The ordered cursor in `membership.py`
streams logical membership in node-ID order for plan checks, staging and
handoff. Bulk grouping and plan differences use indexed physical queries.
No key is derived from a mutable path, package prefix or an implicit rowid.

A shared package may name the
physical owner of an identical immutable package through `shared_packages`.
Only direct references are legal. A connection-local `plan_members` view
resolves the logical membership of each plan. Imported databases contain
no executable view definition. Validate the owner, snapshot and member
identity before using inherited rows. Portable handoff exports the complete
logical membership and needs no ancestral project to resolve a package.

A new immutable revision copies the source and package descriptions. An
encoding change or revert stores references directly to the original physical
owners, even through many earlier revisions. Moving files or merging groups
validates the original digest of each affected group before materialising
its membership. Recompute affected digests and roll back the transaction on
a mismatch. An edit checks descriptors and totals. Execution rechecks all
groups against their actual observations and the reader budgets.

Inventory reconciliation and aggregation read a snapshot's ID interval in
opposite directions. Both retain the snapshot predicate. Name collision
detection sorts small sibling sets in memory and uses an approved, disposable
workspace index over 4,096 siblings. Temp storage exhaustion is an operation
failure. A filesystem inventory can retain a path longer than the current
archive format allows. Include the UTF-8 source namespace and separator in
the independent reader's 32,768-byte limit when planning. A refused plan
must leave the original inventory available for inspection.

## Schema 4 in published controls

The local SQLite database uses `user_version=4`. Existing observations, plans,
package memberships, build receipts and collection identity retain their IDs.
New normalized records represent physical volumes, attachment history, artifact
locations, staging pools/reservations and durable jobs/attempts/events/steps.
A destination path is an attachment location, not a globally unique medium ID.
Schema 3 adds immutable accepted catalogue generations, one accepted-receipt row
per build/package and indexed replica-verification/operation relationships. It
does not copy the complete inventory into every generation. A failed later build
cannot overwrite these anchors by replacing its attempt detail.

Schema 4 adds external archive catalogues, immutable replication manifests and
per-item outcomes, lineage, local replica lifecycle pointers and immutable frozen
selection memberships. External archive build/plan IDs are preserved as external
identifiers; they do not acquire fabricated local source observations or plan
rows. Batch source/state and destination/state indexes support dependency checks.
Lifecycle pointers refer to real replica/operation records. Frozen selection
members refer to the exact local plan/package pair and carry no write approval.

Schema 3 has its own verified `workspace-v3.sqlite` backup and transactional
3 → 4 upgrade. The unpublished schema 2 used by earlier development checkpoints
retains its verified `workspace-v2.sqlite` backup and upgrades directly to 4.
Schema 1 also upgrades directly to 4 through the existing verified backup protocol. Existing
recorded catalogue digests and replica verification operations are migrated as
historical evidence; migration never accesses a medium or claims new readback.

A bound ordinary continuation may reconcile a catalogue published just before a
process died if it is a strict extension of every accepted immutable receipt.
An equal-sized different catalogue or one missing any accepted package refuses.
Staging reconnect requires the exact latest accepted generation; it cannot use
an unrecorded extension to adopt another location. Reverification of an unchanged
catalogue does not add another generation.

Registration records an attachment only after validating the durable medium
marker and observed root/mount identity. Repeating an identical registration is
idempotent. Reusing an endpoint for another medium retires the former attachment,
not its medium identity or replica history. Reconnecting a former medium creates
another attachment record. Every write requires the current attachment and
marker to match. A marker still live at another independent path is a clone
conflict, not proof of a second physical copy. Markers are application identifiers;
they do not claim to be manufacturer hardware serial numbers.

If a crash occurs after marker publication but before the catalogue transaction,
the marker remains. A later registration validates and adopts that same ID into
the transaction. It neither replaces the marker nor invents a different medium.

Opening an older supported workspace through the shared Application boundary obtains
both initialization and writer locks. Before DDL, create a SQLite backup, perform
integrity/reference checks and compare a streamed logical digest to the original.
Publish the backup without replacement and record its byte hash, logical hash,
schema versions and restore instructions under `migrations/`. No inventory dump
is accumulated in memory. The upgrade changes all tables in one transaction and
sets `user_version` last. Failure rolls back DDL and preserves the backup.

A retry may reuse only a backup that still exactly represents the original
database and whose receipt matches its bytes. An interrupted unpublished backup
is retained with a `.partial` name; it never becomes authority for migration.
Unrecognized or damaged backups are not overwritten. Recovery copies a verified
backup into a **new** workspace while applications are stopped. Restore is an
explicit operator action; migration does not replace a populated workspace.

## Transfers

`AP20Workspace/1` continues to identify schema-one evidence and remains readable.
New schema-four exports declare `AP20Workspace/4` and `workspace_schema=4`; readers
check agreement between descriptor and database. The archive payload formats,
standalone recovery contract and `.ap20` extension do not change.
Existing `AP20Workspace/2` and `/3` evidence remains readable and upgrades when
opened locally. The descriptor version must match its actual database schema.

Import creates a new binding context. Sources become unbound, destinations and
staging members are disabled, active volume attachments are detached, staging
reservations are released, artifact locations become historical, and pending
jobs/attempts become interrupted. Imported evidence never authorizes automatic
execution on the receiving machine. A later explicit submission requires fresh
local identity and operation review.

Schema-four imports additionally mark external catalogues historical, revoke all
batch `local_authority`, interrupt pending/running batch items and clear
`replica_lifecycle` pointers. Full historical operations, lineage, manifests and
finished outcomes remain evidence. Immutable frozen memberships remain plan
records and cannot authorize a destination write. Import never converts a prior
LTFS finalization or readback pointer into current local reclaim qualification.

## SQLite runtime negotiation

The supported floor remains SQLite 3.31 with verified safety pragmas and FULL
synchronization. Concurrent WAL is selected only for an upstream version with the
documented WAL-reset fix: 3.51.3 or later, the 3.50 line at 3.50.7 or later, or the
3.44 line at 3.44.6 or later. A numerically later minor line does not inherit a
backport by inference. Other supported libraries use the verified DELETE rollback
journal; SQLite serializes conflicting accesses. Runtime diagnostics disclose the
selection. Unknown capabilities do not disable safety checks.

Primary reference, checked 2026-12-02: [SQLite WAL documentation](https://sqlite.org/wal.html).
The journal setting is read before any transition; every connection does not
attempt a redundant journal switch. The workspace belongs on a local filesystem
with working database locks. This contract does not assert power-loss safety for
hardware that dishonestly acknowledges flushes.

## Qualification

`tests/test_workspace_v23.py` uses the frozen actual 2.2 schema, checks successful
and interrupted upgrade, backup integrity/reuse/corruption refusal, import
authority revocation and exact runtime-version boundaries. Native platform
qualification must additionally run against the exact final release commit.
`tests/test_workspace_v24.py` adds the frozen schema-three upgrade, interruption,
backup reuse/corruption refusal, schema-three evidence import and schema-four
batch/lifecycle authority revocation while retaining historical evidence.
