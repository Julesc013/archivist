# 17 — Explicit staging retirement and reclamation

## Scope and operator decision

Retirement applies to one complete owned staging set. The set may cover a whole
plan or the completed selection in a `PARTIAL_PLAN` build. It does not delete
sources, trim individual packages from a sealed set, erase tapes or implement
automatic eviction. The caller holds the workspace writer lock throughout
execution. Separate jobs cannot reclaim space concurrently through this service.

The operator chooses the recorded replica IDs and an explicit minimum of 1–64
distinct observed filesystem capacity domains. There is no default copy
requirement. A count of capacity domains is not proof of independence of drives,
controllers, power, enclosures, sites or administrative control. The requested
minimum is a user policy decision; this service does not establish an enterprise
retention policy, regulatory compliance or WORM enforcement.

Three separately reviewed actions expose the boundary:

| Action | Result | Data and reversal |
|---|---|---|
| `retire` | `RETIRED` | Move the intact owned set into a sibling quarantine; no files are deleted and no payload space is freed. |
| `undo` | `RESTORED_STAGING` | Return the same directory to its original unoccupied path before reclamation begins. |
| `reclaim` | `RECLAIMED` | Permanently remove only recorded owned quarantine objects; the retained journal describes the operation. Undo is unavailable once reclamation begins. |

## Approval and replica evidence

Read-only preflight verifies the ownership kit and current identities, builds a
bounded physical object inventory and explains the action. It does not read back
every payload and reports `payload_verified: false`. An approval binds the action,
build, original and quarantine paths, root and parent identities, inventory
digest, current journal state including per-object deletion states, replica IDs,
copy requirement and each replica's current review. Changing these inputs
requires another review.

Execution repeats preflight, then performs fresh full encoded and decoded
readback of every selected replica, including required parity sidecars. Each
replica must be a completed recorded copy of this exact staged selection:
matching immutable plan, build, collection, source records, preservation profile,
parity recipe and complete package references. A partial selection cannot qualify
for deleting the larger staging set. The current registered medium and copy root
must match their observed identities. Historical verification alone receives no
credit, and an offline, corrupt or changed replica stops execution.

Replicas on the staging filesystem do not qualify. Multiple replica directories
on the same observed filesystem count as one domain. Unknown domain information
does not imply a second disk. Every provided replica must validate; the service
does not silently drop a failing one and lower the requested policy. A pending
journal cannot lower its recorded minimum. Raising the minimum becomes durable
before any further reclamation, including when the attempt is interrupted.

Before retirement and undo, the staged set itself receives complete readback and
every inventoried physical file is checked. Before each reclaim unlink, the
target receives a fresh streaming hash and identity/length check. Between deletion
steps, small repeated checks bind the initial full replica readback to the still
attached medium, copy root, copy receipt and catalogue. They do not assert that a
new hardware fault cannot occur after the readback.

## Pins and protected paths

All registered source roots, including offline roots, and the evidence workspace
remain disjoint from both the original set path and its quarantine. Ordinary
files must be single-link regular files; links, special files, foreign entries,
changed identities and nested Linux mounts are refused. A set is bounded to
25,000 physical files and directories; large payloads are streamed, not loaded
into memory. The bound concerns package objects, not the number of logical files
stored inside those packages.

Queued, running, paused, waiting and interrupted jobs that name the build, its
plan or an overlapping path pin the set. Only the executing retirement review or
execution job's exact bound job ID and build ID are exempt. Unfinished staging
reservations at the original path also pin it. Durable jobs with unresolved
relative path inputs also pin retirement because their execution working directory
is not frozen by older job records. These checks are deliberately conservative:
an unrelated package of the same immutable plan may require resolving its pending
job before retirement. Dependency guards repeat at the mutation boundaries.

Successful retirement releases only the exact verified reservations captured
before quarantine. Later reservations are not released merely because they use
the same pathname. Releasing a reservation by itself still never removes files.
Accepted generation history and replica evidence remain historical records.
Ordinary build, reconnect and artifact-registration services must call
`require_available` so that a pending journal or retired state cannot be adopted
as ordinary writable staging.

## Durable state machine

The owned sibling journal contains a bounded immutable `RETIREMENT.json`, a
versioned SQLite inventory and a lock. Initialization occurs in a unique sibling
directory; it is published without replacement only after the marker and
inventory are complete and flushed. Incomplete initialization directories remain
evidence and are not automatically adopted or deleted.

The directory move precedes the journal's `QUARANTINED` state and the workspace
catalogue update. Retry accepts either known location only when its recorded
identity and full inventory match. The final move guard repeats journal, parent,
root and mount identity checks after long readback. It repeats the parent flush
boundaries before recording completion. A new object at the old pathname is never overwritten.
After successful retirement, reclamation may proceed against the quarantine even
when another owner has reused the original pathname.

Reclamation first records `RECLAIMING`. For each file, and then each empty
directory from deepest to shallowest, it:

1. Rechecks the protected paths, current replica bindings and owned identity.
2. Commits `PENDING_DELETE` with SQLite `synchronous=FULL`.
3. Rechecks the owner, root, ancestor and object identities and mounts after the
   journal commit, reads the expected file hash, then repeats identity, replica
   and dependency checks immediately before deletion.
4. Unlinks that exact recorded file or removes that empty directory.
5. Flushes the containing directory and commits `DELETED`.

A missing object is accepted only with its own pending/completed deletion
record. A replaced, recreated, unknown or changed object is retained and stops
the operation. Removing the final quarantine root has its own pending/deleted
state, so a crash after the final `rmdir` can still be reconciled. The journal
remains after completion. There is no recursive arbitrary-tree deletion.

Every retry requires a new review and fresh qualifying replicas. A crash or
cooperative cancellation after some deletion therefore leaves an explicitly
partial irreversible operation, with sufficient owned state to continue; it
cannot promise reversal of already deleted bytes. Result fields report newly
unlinked file count and logical file lengths in that call. They do not claim
exact physical space returned to a filesystem with compression, snapshots,
reflinks or delayed allocation.

## Workspace projection and boundaries

Retirement sets the build row to `RETIRED` and its path to the quarantine. Reclaim
sets `RECLAIMED` and retains that now-absent path for evidence. Undo restores the
original `COMPLETE` or `PARTIAL_PLAN` state and path. Artifact locations become
retired; undo makes them historical pending normal fresh registration/readback.
The accepted build-generation history is not removed.

The filesystem and workspace database cannot commit atomically together. The
owned journal is the reconciliation authority for recognized interruption
states, and `require_available` prevents another normal workflow from bypassing
it. Failures outside those states retain evidence and refuse further deletion.
The protocol assumes a cooperative operator and exclusive application writer;
it is not a security boundary against hostile same-user filesystem mutation.
Storage-controller durability, filesystem flush implementation and power-loss
survival require qualification on the actual stack.

## Evidence

`test_retention_v23.py` uses real builds, complete copies and readback. Distinct
capacity domains are explicitly modelled in tests running on one temporary
filesystem; a separate unmocked check proves that same-filesystem copies do not
authorize retirement. Cases cover reversible retirement, irreversible reclaim,
stale approval, raised copy policy, an actual subprocess death immediately after
unlink, final-root removal before completion, offline/corrupt replicas, active
jobs, unfinished reservations, later unrelated claims, source-path protection,
unknown files, hard links, unresolved relative job paths, replacements at final
rename/delete boundaries and reuse of the original pathname. These are software
protocol tests, not physical disk or tape durability evidence.
