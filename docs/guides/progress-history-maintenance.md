# Export and compact old progress history

**Jobs → Export and compact progress history…** preserves selected obsolete
progress records in an independently verified private JSONL file before making
their database pages reusable. It is an explicit maintenance operation with a
current review and approval.

The operation compacts old `PHASE` events and ended progress steps for completed
or cancelled jobs. It retains job intents, attempts, outcomes, errors, controls,
lifecycle events, archive receipts and recovery state. Active, paused, waiting,
failed and interrupted jobs are not silently compacted. This is not a replacement
for a complete workspace backup.

## GUI workflow

1. Open Jobs and select **Export and compact progress history…**.
2. Enter a private export filename under an existing directory outside the
   workspace and registered source, archive and destination roots.
3. Optionally supply up to 50 distinct completed/cancelled job IDs. Empty IDs
   select a bounded recent eligible group; the next review identifies its exact
   membership.
4. Choose how many recent phases and steps to retain per job. The default is
   100; accepted values are 1 through 10,000.
5. Select **Review history compaction**. Check the selected jobs, record counts,
   output path and any already-compacted or bounded-prefix notice.
6. Select **Confirm progress history compaction**. The export is published and
   read back before the selected database records are compacted. Retain the
   export and its SHA-256 receipt with the workspace records.
7. Use **Verify saved history export** to read back the saved file independently.

The export contains private recorded paths and progress text. It is different
from the allowlisted support diagnostic report: review this file before sharing.
An integrity digest does not authenticate an unknown publisher or grant write
permission.

## Space and interruption semantics

SQLite can reuse the freed pages; the database file need not shrink. The tool
does not silently run a whole-database rewrite. A bounded-prefix result means
more records remain outside this reviewed export. Re-run a new review when
appropriate; the unselected records are retained.

A matching previous export can support reviewed continuation after interruption.
It must match the selected scope and existing workspace evidence. An unrelated,
modified or unbound export cannot authorize removal of database records, and an
existing unrelated file is never replaced. If export publication completed but
compaction did not, keep that file and request a new review at the same path.

The export format is bounded to 100,000 records and 64 MiB, with a 2 MiB line
limit. These bounds limit one maintenance operation; they are not a guarantee
that all authoritative history or the entire workspace will fit within a fixed
size. Archives, outcomes and recovery evidence are retained by their own
contracts.

## Equivalent CLI operations

Review without writing any file:

```sh
python archivist.py --workspace /work history review --job JOB_ID --keep-steps 100 --json
```

Review the concrete export and compact only after accepting that scope:

```sh
python archivist.py --workspace /work history review --job JOB_ID --keep-steps 100 --output /exports/private-history.jsonl --json
python archivist.py --workspace /work history compact --job JOB_ID --keep-steps 100 --output /exports/private-history.jsonl --yes --json
python archivist.py --workspace /work history inspect /exports/private-history.jsonl --json
```

Repeat `--job` for the explicit selection. Omitting it selects a bounded recent
eligible group. `--yes` authorizes the current reviewed export and compaction;
it does not approve imported evidence or weaken source/output separation.

If an operation refuses, inspect its typed condition and retained state. A busy
workspace, changed job/scope, foreign export, changed parent identity, full output
volume and failed readback are different conditions. Resolve the reported cause
and obtain a fresh review; do not edit or delete authoritative records manually.
