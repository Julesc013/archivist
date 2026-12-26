# Duplicate, migrate and catalogue existing archives

Use **Archive → Replication batches** to copy sealed archive sets to several
registered destinations and continue the same work after a target becomes
available. Each target receives a separate readback. A successful target stays
recorded when another target waits or fails.

The shared services are available from the CLI, durable jobs and the local GUI.
The [fleet contract](../specs/20-archive-fleet.md) defines the immutable manifest,
capacity and recovery boundaries. These are logical archive operations: their
qualification does not establish a particular cartridge, drive or controller.

## Choose the operation

| Choice | What it does | What stays separate |
|---|---|---|
| Duplicate | Copies the selected sealed package objects and verifies each target | Source archives stay retained; distinct directories do not prove independent devices |
| Migrate | Records byte-preserving replication and lineage to the new destinations | Does not change encoding, preservation profile or package layout; source deletion needs separate retention review |
| Verify and catalogue | Fully verifies an existing archive and retains its package/object records in this workspace | Does not invent original source observations, rebuildable plans or output approvals |
| Inspect recorded packages | Pages cached package/object evidence while the archive can be offline | Does not reread payloads or establish current availability |

A replica may have a new selected-set catalogue envelope and copy receipt while
its package artifacts, manifests, sealed receipts, native metadata streams and
parity objects retain their bytes. Replication is not a filesystem image or a
codec-conversion operation.

## Prepare destinations

In **Archive → Destinations**, register each intended target directory. Review
its label, medium identity, adapter, capacity and reserve. A registration does
not establish that a removable target is currently attached.

Use **Disk directory** for ordinary qualified mounted storage. Mounted LTFS
requires its explicit experimental registration and supported adapter. A batch
uses the existing destination checks; it never formats media, chooses a tape
device automatically or converts an ordinary disk registration into LTFS.

Two destination directories on the same allocation pool share available space.
The current batch review accounts for earlier selected items before authorizing
later items. Different registered IDs are not evidence of separate physical
failure domains.

## Create a batch in the GUI

1. Open **Archive → Create replication batch…**. Give it a useful label and
   choose **Duplicate archive copies** or **Migrate without changing package
   bytes**.
2. Choose an attached archive-set path, or a recorded catalogue ID. A recorded
   catalogue can describe its known package closure while offline; current
   source and target checks are still required before copying.
3. Choose a registered destination. If it is outside the loaded chooser, select
   **Enter another registered destination ID** and supply its exact ID.
4. Choose all packages or explicit package IDs. An attached archive-set path also
   accepts a complete frozen `ArchivistPackageSelection/1` receipt, which keeps
   large workspace selections compact and exact. A recorded catalogue uses its
   own cached package closure and does not accept a workspace-selection receipt.
   Required directory metadata remains part of the backend closure. An empty
   explicit package selection is refused.
5. Select **Add copy target** for each intended source/target pair. The draft
   lists every accepted pair and its selection. Remove an unwanted row before
   proceeding. Large drafts show one page at a time. Removing an item
   keeps the other pages. The CLI input and encoded manifest must each fit
   the current queue allowance. The saved database record must also fit
   SQLite. Long paths, explicit package lists and JSON formatting consume
   space. Reopening also budgets the stored results and errors. A retry
   reads prior results to recheck completed targets and skips old errors.
   If the details no longer fit, the summary still reports the batch state
   and whether work needs reconciliation. You can cancel pending items,
   then free memory and reopen the batch. Completed replicas and saved
   reports remain available.
6. Select **Plan and review batch**. Large reviews show separate pages for
   copy targets and write permissions. Confirmation covers **all pages**.
   Review the exact sources, package counts, additional bytes and each target's `READY`, `WAITING` or `FAILED` condition.
   The current review also explains whether a previous target will be reread.
7. Select **Confirm replication batch** only when the displayed scope is the
   intended work. The application persists the immutable batch and target
   intents before payload I/O.

In batch history, an attempt can show its state while omitting a large
report. The CLI marks that row with `details_omitted`. A smaller history page
can make room for the report. If the single report is too large, free memory
and refresh. The original evidence stays in the workspace.

A saved CLI batch plan can enter the same workflow through **Review saved
manifest…**. Paste the manifest or the complete `batch plan` result. Imported
JSON grants no write permission; the current source/target review supplies the
approval used by this execution.

Work is sequential. The activity dock reports the batch target separately from
inner package and byte progress. Finishing one file or package does not mean all
targets completed. Closing the browser leaves accepted work running; use Jobs
for cooperative pause or cancellation.

## Read the outcome and continue

Use **Inspect batch** to view every recorded target, its result or failure,
copy identity and paged attempt history. The exact immutable manifest is under
an evidence disclosure. A recorded `RUNNING` state can be stale after a crash;
use Jobs to inspect the current worker and reconcile uncertain work.

| Batch state | Meaning and next action |
|---|---|
| `COMPLETE` | Every requested target has a recorded successful readback. Apply any additional media-finalization policy separately. |
| `PARTIAL` | At least one target completed and other work remains. Inspect each incomplete target; keep successful copies. |
| `WAITING` | Required source, target, capacity or another resource is unavailable. Attach or free the named resource, then review again. |
| `FAILED` | The recorded work contains hard failures. Inspect exact errors and retained outputs before another review. |
| `INTERRUPTED` | Execution did not establish a complete terminal outcome. Use Jobs and the retained target evidence before retry. |
| `CANCELLED` | Remaining intent was cancelled. Existing copies and owned partials remain; future continuation requires a fresh review. |

After correcting the specific condition, choose **Review and continue…** on the
same batch. This preserves its immutable selection. Previously completed targets
are fully reread before reuse, including when their original source is offline.
A published target whose process stopped before recording completion can be
reconciled through its existing copy receipt. Changed or corrupt committed
contents are refused and retained; continuation does not overwrite them.

For an active batch, first use **Jobs → Pause / Cancel** and wait for its stopped
state. **Abandon remaining intent…** applies to a stopped batch: it cancels
unfinished logical work without deleting source archives, completed replicas or
owned partials. A new plan is required when source selection or destination
identity intentionally changes. Imported batch evidence cannot execute in its
new workspace; create a local batch using current registrations.

## Keep an external archive catalogue

Choose **Verify and catalogue an archive…** and enter the directory containing
`ARCHIVE.json`. The operation reads the catalogue, recovery kit, package contents
and every required declared object, including native streams and parity.
Successful verification records `CATALOGUE_VERIFIED`. Failed or cancelled
verification does not claim successful adoption.

Use **Inspect recorded packages** after disconnecting the source. This view is
cached evidence, with bounded pages and the last verification time. It shows
package identities, namespace, encoding, preservation profile, member/byte
counts and sealed object counts. **Reverify catalogue…** needs the archive again.
Use `catalogue adopt PATH --catalogue-id ID` to do the same from the CLI.
A moved copy must match the original sealed catalogue. An unrelated set at
the same path must be adopted separately.

**Keep an offline filename index** is on for a new catalogue. It stores the
explicit member paths, kinds, sizes, modification times and recorded file
hashes in the workspace and saved project. Treat those records as private.
Clear it when space is scarce or names should stay out of the index. A
successful verification with the option cleared removes this set’s previous
index. SQLite can reuse the space. Older copies and backups may retain it.

Use **Find recorded names** to browse, enter a case-insensitive fragment, or
seek a literal stored prefix including the source namespace. Size limits
include both endpoints. Dates use UTC, including the first day and excluding
the end day. SHA-256 requires all 64 hexadecimal digits. Pause a long search
and continue from the last checked path. A fast prefix lookup can avoid the
full walk required for a name fragment or recorded digest.

**Add to collection restore** copies the path and catalogue ID into a new
selection. Supply the currently mounted sets and review the destination.
The attached sets must match the recorded collection and immutable plan.
The CLI equivalent is `collection-restore` with one `--catalogue-id` per
recorded set and one `--member` per selected path. The last recorded root is
only a hint. Package bytes include all sealed objects in one package. Count a
shared package once and allow separately for other packages, metadata, the
recovery kit, destination allocations and scratch. A directory in a partial
set does not prove all descendants are present.

In AP2/12, each newly adopted package has a separate record. Loading a page
reads only those package records. Existing embedded catalogues are still
available. Run a fresh verification to replace one with the indexed layout.
A stopped replacement preserves the previous records as historical evidence.
Keep the archive and its reader together. The saved index contains no payloads.

**Create replication batch…** beside a catalogue starts a batch from that exact
catalogue ID. The catalogue remains independent of the workspace that built the
archive. Its original sealed recovery helper is retained.

For CLI searches use `catalogue members`. Repeat the same arguments with
`--after` and the exact `next_after` string until it is null. A sparse search
can return an empty page and a continuation. `--no-member-index` on
`catalogue adopt` keeps only package records.

## Equivalent CLI sequence

Replace the paths and uppercase IDs below with the actual values returned by
the commands. The JSON file is data; it grants no execution approval.

```sh
python archivist.py --workspace /work catalogue adopt /archives/original --label "Original media" --json
python archivist.py --workspace /work catalogue list --json
python archivist.py --workspace /work catalogue packages CATALOGUE_ID --limit 100 --offset 0 --json
python archivist.py --workspace /work catalogue members CATALOGUE_ID --query photos --kind file --since 2020-01-01 --min-bytes 1 --json
```

Save the intended copies as `copies.json`:

```json
[
  {"catalogue_id":"CATALOGUE_ID","destination":"DESTINATION_A"},
  {"catalogue_id":"CATALOGUE_ID","destination":"DESTINATION_B"}
]
```

```sh
python archivist.py --workspace /work batch plan --copies copies.json --label "Media migration" --purpose migrate --json > batch.json
python archivist.py --workspace /work batch review --manifest batch.json --json
python archivist.py --workspace /work batch copy --manifest batch.json --yes --json
python archivist.py --workspace /work batch show BATCH_ID --json
python archivist.py --workspace /work batch history BATCH_ID --limit 100 --offset 0 --json
python archivist.py --workspace /work batch copy --batch-id BATCH_ID --yes --json
```

`--yes` is explicit authorization for the newly reviewed operation. A foreground
copy waiting for resources prints its incomplete result and exits 3. Hard
failures return structured errors while retaining the per-target ledger. Queue
acceptance is distinct from requested-work completion; see
[durable jobs](durable-jobs.md) for exit status and retry semantics.

## LTFS completion and source retention

An immediate mounted-LTFS readback is not finalization or post-remount evidence.
Use the [LTFS lifecycle](../specs/20-ltfs-lifecycle.md): reviewed index sync,
observed detachment, remount and separate fresh full readback. Source staging
remains retained until the separately reviewed retention policy has the required
eligible copies. A batch's `COMPLETE` state cannot replace that policy or physical
hardware qualification.
