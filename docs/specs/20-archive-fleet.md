# Archive catalogues and fleet operations

Archive identities remain independent from the workstation that originally
built them. A fresh workspace may inspect, fully verify and catalogue a sealed
archive set without inventing local source scans, immutable plans or build rows.
The original archive and its sealed standalone recovery reader remain unchanged.

## External catalogue adoption

`catalogue_adopt` takes `bundle`, an optional label and optional `index_members` (default true).
For reverification, `catalogue_id` must identify a recorded full catalogue
digest matching the currently attached set. Refuse a mismatched attachment
before decoding payloads or changing the state of either record. It first checks the sealed
catalogue, recovery kit, package receipts, manifests and complete declared object
closure. `recovery.package_objects` supplies artifacts, manifests, receipts,
optional PAR2 and native fork/ADS stream objects. It then performs full encoded
and decoded readback. A missing declared object or degraded parity cannot become
successful adoption. The root identity and catalogue digest must remain unchanged
through verification.

Only successful full verification records `CATALOGUE_VERIFIED`. Its stable local
catalogue ID derives from the exact catalogue digest; repeated adoption verifies
again and updates its observed location/time without duplicating its logical
identity. A failed refresh after source inspection marks existing catalogue
evidence historical while retaining the earlier successful verification report
and the new failed operation. A cancelled first attempt creates no catalogue.

The schema stores external build and plan identifiers as external data, with no
foreign key pretending they are locally reproducible source observations. Cached
metadata in [AP2/12](13-workspace-evolution.md#schema-12-on-dev) uses a
catalogue header, readback digest and ordered rows. Each row records codec,
preservation, member and byte counts, source namespace, immutable object paths
and seals. Verify all available package contents before committing rows. Bind
the catalogue digest and checksum list again during measurement. Store paths
as UTF-8 JSON text with escapes for unpaired surrogate values. This changes
neither the object hash input nor the sealed archive. Replace the header and
package index atomically. The earlier 64 MiB per-set JSON limit is retired. SQLite,
storage, reader and individual record bounds still apply. Preserve embedded
history when opening earlier workspaces. Store no payload data in this index.

`catalogues`, `catalogue` and `catalogue_packages` expose this evidence. Package
pages use the [shared page allowance](../guides/resources.md#report-pages) and do not access the
source medium. Availability and freshness still require a new check; a recorded
verification timestamp is historical evidence. Reverification replaces package rows and
the optional member index in one transaction. The decoder checks the exact
compressed manifest bytes and member totals used to populate the cache.
Removing the first package row invalidates the corresponding derived names.

`catalogue_members` reads a single recorded set. A case-sensitive `prefix`
seeks directly into binary name order. Optional `criteria` combine a
case-insensitive `query` substring with `kind`, `min_bytes`, `max_bytes`,
inclusive `since` and exclusive `before` UTC calendar dates and file `sha256`.
Directories have no file digest. The result includes the build, plan,
catalogue seal, recorded root and time, historical state and sealed object
bytes per package. Modification nanoseconds use decimal text for JavaScript.
Return `next_after` as `after` with unchanged filters until it is null.
It marks the last examined name even when there are no matches in a slice.
The row limit, live memory allowance and a 250 ms cooperative yield keep
the UI responsive between reads. Slow I/O can exceed that interval.

An absent cache or revision 1 needs fresh adoption for name lookup. Package
records remain available. No cached result grants readback, restore or
write authority. Names and digests may be sensitive even without payloads.

```sh
python archivist.py --workspace /new/workspace catalogue adopt /archive/set --label 'Original media'
python archivist.py --workspace /new/workspace catalogue list --json
python archivist.py --workspace /new/workspace catalogue packages CATALOGUE_ID --limit 100 --json
```

Catalogue adoption writes only workspace evidence, so it follows the existing
registration policy without an additional output approval. Direct CLI, queued
jobs and GUI all call the same service; queued paths freeze at admission.
Export/import preserves catalogue evidence but marks it historical on the new
machine. It does not restore source-path bindings or write permission.

## Scope and lineage

A copy source recipe includes the exact catalogue hash, plan fingerprint, source
root identity, selected package closure and a digest of every declared package
object's path, role, byte count and hash. Selecting payload packages includes
required directory metadata from the same source observations. Older sets without
a dependency declaration can infer directory-only package ownership from checked
manifests; their evidence is labeled `legacy_inferred`, rather than silently
claiming a declaration exists.

Byte-preserving replication means package artifacts, manifests, receipts, parity
and native stream objects keep their bytes. A selected-set catalogue envelope and
copy receipt may be newly published; this is not a bit-for-bit disk image. Lineage
records distinguish `REPLICATION` from `TRANSFORMATION`. Copy evidence must never
claim that a new encoding, preservation profile or archive format preserves the
original encoded package identity.

## Reviewed replication batches

`batch_plan` accepts a label, purpose (`duplicate` or `migrate`) and 1–256
copies. Each copy identifies a registered disk or explicitly experimental
mounted-LTFS destination, plus an archive root or adopted catalogue ID. Optional
package IDs or a frozen package-selection receipt narrow its scope. A cached
external catalogue can plan a whole set or explicit package IDs while offline;
execution still requires the current source. A cached legacy subset without a
metadata-dependency declaration needs its source attached for inspection.

The resulting `ArchivistReplicationBatch/1` manifest is immutable. Its
canonical byte count must fit both the current queue allowance and SQLite's
value length limit. Row overhead and storage availability can further
constrain recording. A saved intent that no longer fits remains intact.
A reduced status response marks `details_omitted` and still permits
cancelling pending local work. The manifest binds each source catalogue, plan fingerprint, package/object
closure digest, target ID, target marker and medium kind. Paths are frozen as
absolute paths. Duplicate logical payload work on the same source/target is
refused; necessary directory metadata may accompany distinct payload subsets.
The manifest does not authorize a write. Imported manifests and saved review
reports also do not grant execution authority.

`preflight_batch_copy` accepts either `manifest` or an existing `batch_id` and
returns a current approval plus per-target `READY`, `WAITING` or `FAILED` state.
Current source and target attachment identities, the sealed object closure and
the reviewed item states bind that approval. Source, target or scope changes
invalidate it. Capacity uses the minimum observed free space for each shared
filesystem domain, then deducts earlier selected items. Two folders on one
filesystem cannot each consume the same free-space budget. The existing copy
service retains its own output protection, write probe, no-replace publication,
identity checks and readback.

`batch_copy` requires that approval through the same direct/CLI/queue/GUI
contract. It persists the exact manifest and all item intents before payload
I/O. Execution is sequential under the existing workspace writer ownership.
Each attempted target has a durable attempt number and an indexed child
operation record. The batch's progress supplies a separate target scope
(`id`, `target_index`, `total`, `completed`, `destination_id`) while the inner
copy continues to report its actual phase, file path and byte counters.

An ordinary per-target failure does not erase other successful targets. The
recorded batch becomes `COMPLETE`, `PARTIAL`, `WAITING` or `FAILED` according to
its item states. Any hard failure returns a typed `BATCH_FAILED` error after
preserving the per-target ledger. A missing source or disconnected destination
retains wait evidence. A direct CLI copy that stops waiting exits **3** after
printing its final JSON; a foreground queued copy uses the corresponding
`JOB_WAITING` exit. Successful enqueue remains distinct from requested work
completion.

Continuation always requires a new review. Previously accepted copies undergo
fresh target readback, even if their original source is now offline. An already
published copy whose process died before its batch ledger update is reconciled
through the same immutable copy receipt; retry does not mint a duplicate
physical replica. Changed or corrupt committed target contents are refused and
retained for diagnosis. There is no automatic replacement of a corrupt copy.
Continuation requires every declared recovery sidecar too. Ordinary replica
verification may report an intact payload with degraded PAR2; that result cannot
satisfy a batch's complete object-closure promise. A missing or altered sidecar
leaves the item failed and preserves its original replica identity and bytes,
including when its original archive is offline.

The direct copy path and both disk and LTFS reconciliation require the
same protection. Hash the exact destination catalogue derived from the
reviewed selection and publication protocol. Bind it to the current
approval. A newly read catalogue and any existing readback receipt must
match that digest before adoption. The on-media selection and partial
directory keys stay unchanged across new approvals.

Before reading a previously accepted batch target, match the result to
its original source catalogue, build, destination, replica and last
successful journal entry for this batch and ordinal. A later failed
attempt retains the accepted result. Neither a matching payload size
nor a sibling on the same registered destination can replace that entry.

When `copy` includes `source_replica_id`, the recorded marker, observed
root, original receipt and sealed catalogue of the input also participate
in approval. A later unsuccessful check requires review and a new
verification. The bound source and destination registrations must differ.
The operation never updates the input registration on a read-only remount.
Copy retries and batch item rechecks link to the checked replica before
readback. `readback_recorded` describes the original receipt, while
`last_check` reports the latest linked check. `check_outcome` applies the
latest check, falling back to the original readback only if there is no
later check. A missing protection result, interrupted or oversized report
requires review. An original degraded result still permits explicit
recovery and a fresh check. Mount, detach and index events are separate.

Cooperative pause/cancel and unexpected interruption retain published copies and
owned partials. A secondary ledger failure is attached to the original failure;
it cannot replace the primary cause. The explicit `batch_cancel` action abandons
a stopped batch's remaining intent without deleting source or target files.
For an actively running job, use its durable pause/cancel control first. A
cancelled batch can only run again through a fresh source/target review.

`batches` and `batch` expose bounded current summaries. Large inner verification
reports and package-ID arrays are projected to counts in routine reviews and
status. `batch_history` returns explicit pages of child attempt evidence. It
uses the child operation primary-key range, rather than searching arbitrary
JSON history. Its recorded `RUNNING` state means reconciliation is needed when
no worker is active; it is not evidence that a crashed process is still working.

```sh
python archivist.py --workspace /work batch plan --copies copies.json --purpose migrate --json > batch.json
python archivist.py --workspace /work batch review --manifest batch.json --json
python archivist.py --workspace /work batch copy --manifest batch.json --yes --json
python archivist.py --workspace /work batch show BATCH_ID --json
python archivist.py --workspace /work batch history BATCH_ID --limit 100 --json
python archivist.py --workspace /work batch copy --batch-id BATCH_ID --yes --json
```

Here `copies.json` is a list such as
`[{"catalogue_id":"CATALOGUE_ID","destination":"DESTINATION_ID"}]`.
The migration purpose records byte-preserving replication and lineage; it does
not request transcoding, preservation-profile conversion or source deletion.
Artifacts, native fork/ADS blobs, manifests, receipts and declared parity use
the shared complete object closure. Ordinary LTFS copy readback does not establish
post-finalization/remount eligibility for staging reclamation. That requires
the separate qualified replica lifecycle.

Evidence export retains batch manifests, item/attempt results and lineage.
Import marks execution authority historical and refuses continuation of an
imported batch; create a new local batch after reviewing current registrations.
Unfinished locally authorized batches pin their source staging build through
indexed dependencies until completed or explicitly cancelled. A successful
copy never silently deletes its original archive.
