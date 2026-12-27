# Stage one archive plan across several disks

## From the desktop

1. Select a saved plan. In **Stage**, choose **Use several staging disks**.
   Add the mounted folders you want to use. Check each proposed path before
   approving its registration. A registration marker identifies that location.
2. Choose **Save and plan placement**. Inspect the proposed split. To override
   a group, pick a staging disk for that archive and preview placement again.
   Move particular files between archives in **Plan** before staging. A pinned
   group that cannot fit stays unresolved. Reconnect the expected disks or
   change the plan. Existing commitments and reservations take precedence.
3. Review the pool build. Confirm to read the sources, create the archives and
   verify the staged sets. Each set has its own catalogue and reader. A partial
   set does not prove coverage of the entire plan.
4. In **Copy**, choose **Use connected drives** to select or add registered
   destinations. Exclude the staging disks. Choose **Calculate fit** to read
   identity, current free space, pending claims, configured capacity, reserves
   and individual file limits. An allocation shared by two folders counts
   only once. Choose one location per observed space pool. For disconnected
   or future media, use **Enter media capacities** and review each mounted
   destination when it becomes available.
5. If multiple groups all fit on named destinations, choose **Review all copies**.
   Check the listed paths and any waiting or failed targets. Confirm to copy
   sequentially and read back each group. A stopped batch keeps per-target
   results. Use **Review and continue** on the saved batch after reconnecting.
   To copy fewer groups, use the individual group actions. Verify complete
   coverage and rehearse collection recovery before relying on a split set.

## From the terminal

Register each staging disk with the normal `dest` command, then use its returned
destination ID in a pool definition. Registration writes only Archivist's marker;
it does not format, erase or mount a disk. Use paths outside sources and the
workspace. LTFS is a later replica destination.

```json
{
  "label": "Archive staging",
  "members": [
    {"destination_id": "dest-ID-FOR-DISK-A", "subdir": "Archivist-staging", "reserve": 10000000000},
    {"destination_id": "dest-ID-FOR-DISK-B", "subdir": "Archivist-staging", "reserve": 10000000000}
  ]
}
```

The destination list is ordered by label and registration ID. For example,
`python archivist.py list destinations --offset 100 --limit 100` returns
the second page. The desktop shows the same registrations. Previous and
Next destinations move through them without changing the selected copy
target. When editing a pool, changes on other pages stay in the draft.
Saving includes every selected disk. Verify the ID and path if labels
repeat. If registrations change, reopen the editor and review them.

The IDs above are placeholders for your actual registration results. Save the
definition as `pool.json`, then use the printed pool and plan IDs:

```sh
python archivist.py staging save pool.json
python archivist.py staging list
python archivist.py staging allocate POOL_ID PLAN_ID
python archivist.py staging build POOL_ID PLAN_ID
```

`build` shows current preflight and asks for confirmation in a terminal. Scripts
may pass `--yes` after reviewing their exact paths. CLI and GUI call the same
operations. `--packages P000001 P000003` restricts work explicitly and includes
the corresponding directory metadata. Preservation and parity use the shared
workspace defaults unless explicitly overridden.

Repeat `--place P000001 DESTINATION_ID` on both `staging allocate` and
`staging build` for each required placement. Use the package and registered
disk IDs, never a drive letter or a label. Omit the option to let Archivist
place the remaining groups.

For copy planning, put an array such as
`[{"destination_id":"dest-ID-FOR-VAULT"}]` in `connected.json`. Preview with
`python archivist.py allocate-collection PLAN_ID --media connected.json`.
Add `--freeze-selections` to save the exact group selections in the workspace.
Neither command writes a copy.
Keep automatic destination records separate from manually entered capacity
fields. Copy review checks current identities and available space again.

For one review of every group in the requested selection, keep the complete
JSON output in a file outside the source and archive directories. Run these
commands in the same workspace.

```sh
python archivist.py --quiet --json allocate-collection PLAN_ID --media connected.json --freeze-selections > fit.json
python archivist.py --quiet --json batch plan --copies fit.json > batch.json
python archivist.py batch review --manifest batch.json
```

The desktop uses the same proposal. A missing group, a manual capacity
label or a changed attachment means you need to recalculate fit before a
combined review. Individual available groups can still be reviewed separately.
The proposal covers only the requested selection, which may be part of a
plan. To proceed after checking each path, run
`python archivist.py batch copy --manifest batch.json` and confirm.
Keep the batch ID to [resume from its recorded results](archive-fleet.md).

Queued pool edits and connected fit checks record the selected attachments
without reading the disks. If the workspace sees a replacement or a move
before work starts, even across a restart, the job stops with
`STAGING_CHANGED` or `DEST_CHANGED`. Review the current disks and submit
a fresh request. Both operations also check the actual disks before saving.
A marker identifies a registered medium. It cannot prove a physical serial
number or detect an unplug and return that leaves all identities unchanged.

The result lists independently recoverable sets on each disk. It also records
reservations so an interruption cannot silently move an unfinished package to a
different disk. Re-run a fresh review to continue. Completed sets are read back
before reuse; the original source disk is needed only for packages still to build.
Staging does not mean that a separate replica has been verified.

After staging, `allocate-collection PLAN_ID --media media.json` measures every
available partial set. Each target medium receives explicit copy groups with its
source set and complete package IDs. Copy each group through ordinary copy
preflight; keep all resulting recovery kits. Every group's metadata, parity and
kit bytes are included in the allocation. An offline staging disk contributes
no available package capacity until it is reconnected.

### When a smaller selection still does not fit

Preview the placement again with the desired package IDs. If another part
of this plan was interrupted, the preview shows how much space its active
claims still hold on the attached storage. That amount includes any headroom
assigned to those claims. A second folder on the same disk shares the
budget. Retry the original selection on its recorded disk to reuse those
claims. Reverification of a sealed package still reads its contents.

Connected fit, single-copy review and batch review use the smaller of the
filesystem and observed pool headroom. They deduct the destination reserve,
pending workspace writes reported by the coordinator and unfinished staging
claims in this workspace on that pool. A configured destination budget is a
separate ceiling. Verified bytes already reduce free space. Copy checks space
again at execution. Unrelated programs can still use space after a check.

Inspect space claims with `staging reservations --pool-id POOL_ID`. To abandon
placement claims, use `staging release RESERVATION_ID ...`. That command deletes
no files. Existing archive directories remain protected from overwrite.
An interrupted claim stays with its disk and capacity pool, even if another
disk appears at the same path. Reconnect the original disk or explicitly
release the affected claims before changing that placement.

A retry keeps the placement and issues a fresh ID for each renewed claim.
If you stop during renewal, the previous IDs remain valid until the new
selection is recorded. If saving verification results fails, retry to check
the whole affected set. Already verified sets on other disks remain recorded.
Refresh the list after retrying. If any selected ID is stale or still building,
the entire release request fails and the current claims stay in place.
