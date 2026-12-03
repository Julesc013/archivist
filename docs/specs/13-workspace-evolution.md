# 13 — Workspace evolution and durable local evidence

Status: schema, migration and workflow consumers implemented for 2.3; exact-source
qualification is recorded separately. Archive payload identifiers remain
independent of workspace schemas.

## Schema 3

The local SQLite database uses `user_version=3`. Existing observations, plans,
package memberships, build receipts and collection identity retain their IDs.
New normalized records represent physical volumes, attachment history, artifact
locations, staging pools/reservations and durable jobs/attempts/events/steps.
A destination path is an attachment location, not a globally unique medium ID.
Schema 3 adds immutable accepted catalogue generations, one accepted-receipt row
per build/package and indexed replica-verification/operation relationships. It
does not copy the complete inventory into every generation. A failed later build
cannot overwrite these anchors by replacing its attempt detail.

The unpublished schema 2 used by earlier development checkpoints has its own
verified `workspace-v2.sqlite` backup and transactional 2 → 3 upgrade. Schema 1
upgrades directly to 3 through the existing verified backup protocol. Existing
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

Opening a schema-one or schema-two workspace through the shared Application boundary obtains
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
New schema-three exports declare `AP20Workspace/3` and `workspace_schema=3`; readers
check agreement between descriptor and database. The archive payload formats,
standalone recovery contract and `.ap20` extension do not change.
Existing `AP20Workspace/2` evidence remains readable and explicitly upgrades when
opened locally. The descriptor version must match its actual database schema.

Import creates a new binding context. Sources become unbound, destinations and
staging members are disabled, active volume attachments are detached, staging
reservations are released, artifact locations become historical, and pending
jobs/attempts become interrupted. Imported evidence never authorizes automatic
execution on the receiving machine. A later explicit submission requires fresh
local identity and operation review.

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
