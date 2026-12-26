# Stage one archive plan across several disks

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

A queued pool edit records the current registration of each selected disk
without reading the disks. If a disk is detached or registered again before
the edit runs, even across a restart, the job stops with `STAGING_CHANGED`.
Review the current disks and submit a fresh edit. Saving also checks the
actual disks again before recording the pool.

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
