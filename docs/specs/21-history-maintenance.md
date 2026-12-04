# 21 — Reviewed progress-history maintenance

`history_review` reports bounded candidates for progress-detail compaction.
`preflight_history_compact` and `history_compact` share the usual reviewed approval
contract. The operator chooses a new export path outside the workspace, every
registered source, archive and destination. The default keeps the latest 100
phase events and ended steps for each selected completed or cancelled job.
Waiting, paused, interrupted, failed, queued and running jobs are excluded.

Only old `PHASE` events and `ENDED` steps are eligible. Job intent, attempts,
results, errors, controls, lifecycle events, archive receipts and recovery state
are retained. At most 50 jobs, 100,000 records and 64 MiB are processed in one
explicit batch; repeating maintenance can process another bounded prefix. No
automatic cleanup, vacuum or deletion of unknown temporary files is performed.

Before any row is removed, Archivist publishes and independently reads back a
new `ArchivistProgressHistory/1` JSONL export. Its header identifies the collection,
job generations and exact selection. Each record retains its original table,
primary key and values. A closing record seals the ordered header/record bytes.
This is detailed private history, potentially including paths; it is not the
redacted diagnostics report, a workspace backup, or reusable execution authority.

Compaction acquires a SQLite write transaction, rechecks the stopped job
generations and every selected row, and rechecks the export before deleting only
the matching progress records. `HISTORY_COMPACTED` lifecycle events and the
operation's result commit with those deletions. Any failure rolls back deletion;
the independently readable export remains. An interrupted publication is retained
as an owned partial. A fully published export can be reused only after its exact
bytes and original selection are verified. Already removed rows require matching
committed compaction evidence; absence alone does not prove successful compaction.

`history_inspect` validates a saved export with bounded reads and reports its
scope, counts and digest. It accepts only ordinary files and canonical JSONL,
checks the selected record digest/byte count as well as the closing seal, and
derives the file digest from the same stream it parsed. Every compaction read
must end with the exact reviewed file digest/length; a transient replacement
causes rollback even if the original pathname is restored before the final check.
Records can be inspected independently as ordinary JSONL.
They do not recreate a runnable job or overwrite authoritative workspace evidence.
Compaction frees SQLite pages for reuse. It does not promise an immediate reduction
in the database file's size; authoritative history grows with completed work.
