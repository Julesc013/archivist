# Retire and reclaim a completed staging set

Use this workflow when an owned staging set has completed copying and you have
decided how many independently observed filesystem domains must retain exact
verified copies. It applies to one complete staged selection at a time. It never
deletes original sources and it does not erase or reclaim tape media.

Automatic eviction remains disabled. Releasing pool reservations does not delete
data or free payload space. Retirement moves the intact set to a nearby owned
quarantine; **reclaim is the separate irreversible deletion step** that can return
disk space.

## 1. Review your copies and pending work

**Readback unconfirmed** means Archivist cannot match a completed content
check to the recorded copy, build and destination. Keep the staged set.
History and recovery inspection remain available. Use the matching reader
to check the original receipt. A checked sibling cannot supply missing
evidence for this copy. A recorded readback still needs fresh verification
for retirement.

Finish the staged selection and copy the whole selection to the intended replica
destinations. Record the replica IDs returned by the copy operations. Attach all
replica destinations you intend to count. A directory containing a partial copy of
the set does not qualify to retire the whole set.

Choose the minimum number of distinct observed filesystem capacity domains you
require. The application supplies no default for this decision. Two directories
on one filesystem count as one domain; a replica on the staging filesystem does
not count. Different observed domains still do not establish independent
controllers, power supplies, enclosures or sites.

Complete, cancel or explicitly resolve dependent queued/interrupted work and
unfinished reservations. A pending build, copy, verify or restore that references
this set may pin it. Merely stopping a process does not remove that pin.

## 2. Retire the intact set

In the GUI, select the build's **Retention…** action, choose **Retire**, enter the
exact replica IDs and explicitly choose the minimum copy requirement. Review the
original path, quarantine path, action and copy policy. The review does not yet
establish fresh payload readback. Approved execution performs that readback and
refuses any corrupt, missing, changed or insufficient copy before moving staging.

The equivalent shared CLI operation is:

```sh
python3 archivist.py --workspace /path/to/evidence staging-retire BUILD_ID \
  --action retire --replica REPLICA_ID_A --replica REPLICA_ID_B --minimum-copies 2
```

Here `2` is an example operator policy, not a recommendation or automatic default.
The command follows the normal review/approval flow. Substitute `py -3` on
Windows. Replace the identifiers and paths with your recorded values.

After success the build is `RETIRED`, its contents are intact in the displayed
quarantine and ordinary build/copy/recovery actions are hidden for that retired
row. Disk payload space has not yet been freed. The journal and accepted
generation history remain available as evidence.

## 3. Undo before reclamation, if needed

Choose **Undo** in the same Retention dialog. This operation needs no replica
policy fields because it deletes no staged payload. It verifies the retained set
and returns the same owned directory to its original path:

```sh
python3 archivist.py --workspace /path/to/evidence staging-retire BUILD_ID --action undo
```

Undo refuses if another object occupies the original path, if the quarantine has
changed, or if reclamation has begun. It does not overwrite a newer staging set.
After successful undo, the original build state and path are restored; artifact
location records remain historical until normal fresh verification/registration.

## 4. Reclaim only after reviewing the irreversible action

Keep the qualifying replica destinations attached. Choose **Reclaim**, provide
the replica IDs and the explicit minimum again, and review the permanent deletion
confirmation:

```sh
python3 archivist.py --workspace /path/to/evidence staging-retire BUILD_ID \
  --action reclaim --replica REPLICA_ID_A --replica REPLICA_ID_B --minimum-copies 2
```

Execution fully reads back the selected replicas again. It then removes only the
unchanged objects in the bound quarantine inventory, with a durable record before
each deletion. The minimum cannot fall below the requirement already recorded
for this retirement. Once reclamation begins there is no undo, including after
a cancellation or crash.

The result `RECLAIMED` retains the small ownership/deletion journal and the
workspace evidence. Reported reclaimed file bytes are logical file lengths newly
unlinked in that invocation, not an exact measurement of physical free space.
Filesystem snapshots or delayed allocation can affect the observed free-space
change. A later owner of the original pathname is preserved.

## 5. Recover from an interruption

Leave the ownership marker and inventory journal untouched. Reattach the same
identified staging and replica media, open a fresh review for the same build and
action, and retry. The operation checks which known transition was interrupted;
it does not silently restart arbitrary deletion.

A retry after reclamation began needs qualifying replicas online and freshly
verified again. Missing objects require their own pending/completed deletion
records. A foreign file, changed identity, remount that changes a recorded
identity, missing copy or unresolved dependent job can make the operation refuse
and retain the evidence. Resolve the reported condition before another review.
Do not edit markers or the SQLite deletion journal to bypass a refusal.

The [retirement specification](../specs/17-staging-retirement.md) defines the
transaction boundaries, capacity-domain limitations and tested failure cases.
