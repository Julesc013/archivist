# Durable jobs from CLI or browser

Use the Jobs page to inspect queued work and past attempts after reconnecting to
the same workspace. The browser's task ID is the durable job ID. The service owns
one workspace worker; opening another service for the same workspace is refused.
You can inspect and control its jobs from a separate terminal.

If the browser disconnects, **Activity unknown** means the last counters
are stale. Work may still be running. The browser disables the stop controls
and keeps keyboard focus on the affected job or activity bar. After a fresh
status update it returns to the same available control if the job and its
control revision still match. Moving focus elsewhere cancels that return.
Compare the IDs before requesting a retry. Reconnecting alone submits no work.

## Queue, run and follow a scan

Save operation arguments as `scan.json`:

```json
{"root":"/path/to/source","backend":"filesystem","hash_files":false}
```

```sh
python archivist.py --workspace /path/to/workspace jobs submit scan --arguments scan.json --idempotency-key source-a-scan-1 --json
python archivist.py --workspace /path/to/workspace jobs list --json
python archivist.py --workspace /path/to/workspace jobs run
```

The returned ID starts with `task-`. Use it in the following commands:

```sh
python archivist.py --workspace /path/to/workspace jobs show JOB_ID --json
python archivist.py --workspace /path/to/workspace jobs follow JOB_ID --progress-jsonl --json
python archivist.py --workspace /path/to/workspace jobs events JOB_ID --after 0 --limit 100 --json
```

To follow several known IDs in one read, use
`jobs list --job-id FIRST --job-id SECOND --json`. Matching summaries appear
in the order requested. Use distinct IDs, up to the page limit, without
`--offset`. For an omitted ID, check the workspace and use `jobs show`
before deciding what happened. Never infer success from a missing row.

If the browser service is already running for this workspace, it discovers the
new queue entry automatically; do not also start `jobs run`. Without a browser,
`jobs run --watch` keeps a terminal coordinator available. `jobs submit ... --run`
queues and drains available work in the foreground. With plain `jobs run`, the
coordinator exits once no runnable work remains; waiting/paused jobs stay recorded.

The CLI checks the size of the ordinary JSON arguments file before
reading it. The queue checks the size again after applying settings,
freezing paths and encoding the effective arguments as canonical JSON.
Each check uses the current [queue allowance](resources.md). Whitespace
counts in the file and Unicode escapes count in the stored version.
`REQUEST_SIZE` at submission means the request did not fit. If delivery was
interrupted, check the job before submitting it again.

A worker checks memory again before reading stored arguments. If they no
longer fit, the job waits with `JOB_MEMORY` before the operation starts.
Details can show `arguments_omitted` while memory is scarce. The original
arguments remain intact. Free memory, inspect the job and explicitly
resume it. Cancellation still works without loading the arguments.

A job can finish even if its result later exceeds the available display
budget. In that case `jobs show` retains the job state, reports
`result_omitted` and gives the encoded size in `result_bytes`. The result
stays in the workspace. Free memory and reopen the same job in Jobs or
use `jobs show JOB_ID --json`. A completed job needs no retry.

The optional idempotency key prevents repeating the same request from creating
another job. Reusing the key with different effective arguments is an error.
Saved defaults are resolved when the job is accepted, and its settings revision
is recorded. Later settings edits affect new submissions.

`python archivist.py operations --json` lists the shared approval, queue and retry
contracts; append an application operation name such as `transport_write` to
inspect one. These descriptors document routing policy, not a substitute for an
operation's preflight or typed settings schema. Transport-image write/read uses
the same current-review handoff through direct and queued CLI commands. Missing
approval is rejected before queue acceptance with `APPROVAL_REQUIRED`.

A browser recovering an uncertain submission can read `job_lookup` with its
original idempotency key. A found record identifies committed acceptance. A null
record cannot prove that an outstanding request will not still commit and does
not authorize automatic replay.

Host filesystem paths are made absolute when the job is accepted, including
collection input lists and transport destinations. Running the queue or retry
from another working directory cannot reinterpret those reviewed paths. IDs,
relative subdirectories inside a staging pool and foreign EFU inventory-root
names keep their original meanings. Path freezing does not replace identity,
link, source-overlap or free-space checks at execution.

When the archive is present, queued `verify`, `calibrate`, `catalogue_adopt`
and `register_artifacts` record the directory identity and file identities of
`ARCHIVE.json` and `SHA256SUMS`. The worker compares this metadata with
the attachment before and after inspection. Verification checks it again
after reading the requested payloads. Calibration checks it before committing
the measurements. A mismatch or cancellation at that boundary rolls back the
new measurements. Payload checks still apply to the selected contents.

If `ARCHIVE_SELECTION_CHANGED` appears, check
the attachment and submit a fresh request for the intended copy. A path
that did not exist at enqueue has no observed binding. Such a request can
only identify what is present at execution. Attach the archive first to
bind the submission to that copy.

## Build and copy

The argument document uses the same keys as the shared operation. For example,
`build.json` contains `plan_id` and `output`; it can also contain an explicit
`packages` selection, preservation profile and parity percentage. Queue a build:

```sh
python archivist.py --workspace /path/to/workspace jobs submit build --arguments build.json --yes --json
```

The CLI runs a fresh preflight before accepting the reviewed job. `--yes` is the
explicit noninteractive approval of those paths and options. Execution performs
the existing checks again. The worker cannot reuse an old approval to write to a
substituted source, staging root or destination.

Completed build results still point to ordinary independently recoverable archive
sets. Job records add execution history; they do not replace `ARCHIVE.json`,
`SHA256SUMS`, member manifests, receipts or `RESTORE.py`. Copy and restore jobs
retain their existing checked/no-replace behavior.

## Longer queues

A workspace can hold more than 16 waiting jobs. Each submission consumes
control storage for its arguments, settings, status, binding and events.
One worker runs the queue and prepares one successor. Further jobs stay in
SQLite. The activity view prioritises the running job and the front of
the queue. Use **Older jobs** or `jobs show JOB_ID` to inspect the rest.

Closing the tab leaves the service running. An orderly service shutdown
requests cancellation, waits for its worker and checks the remaining
queue. If the control volume becomes unavailable, check Jobs after
reconnecting before assuming that waiting jobs were cancelled.

If an open session reports `WORKSPACE_MISSING` or `WORKSPACE_CHANGED`,
check the original control volume and directory before reopening. A newly
approved empty directory can start a new collection. Keep the existing
database and its sidecar files together. After reconnecting, review the
original job and its outputs before deciding whether to resume. A path
alone cannot identify the previous collection.

## Pause, cancel, restart and retry

```sh
python archivist.py --workspace /path/to/workspace jobs pause JOB_ID
python archivist.py --workspace /path/to/workspace jobs cancel JOB_ID
python archivist.py --workspace /path/to/workspace jobs reconcile JOB_ID --json
python archivist.py --workspace /path/to/workspace jobs resume JOB_ID --json
```

When another tab or process can also control this job, read its
`control_generation` and `state` with `jobs show JOB_ID --json`. The generation
changes at every requeue, even if a worker has never started. For example,
a paused job at generation 3 can be reviewed and retried with these commands.

```sh
python archivist.py --workspace /path/to/workspace jobs reconcile JOB_ID --expected-generation 3 --expected-state PAUSED --json
python archivist.py --workspace /path/to/workspace jobs resume JOB_ID --expected-generation 3 --expected-state PAUSED --json
```

These checks also apply to pause, cancel and retry. A queued job may start
before its stop arrives. Other state changes or a later queue generation
return `JOB_CHANGED`. Refresh Jobs and review the new state. Without these
optional arguments a CLI command targets the current job. The desktop
sends the displayed generation and state on both the Jobs page and activity
bar. Confirmation uses the generation shown in the recovery review.

Pause and cancellation first show a request while the worker reaches a safe
boundary. A blocked drive or kernel call can delay that boundary. Completed
packages and owned partials stay on disk. Resume starts a new attempt, verifies
reusable completed work through the ordinary operation, and restarts partial
compressed streams. Cancellation never means deleting the source or undoing bytes
that have already reached a tape.

After a crash, a previously running job is **Interrupted**, with its old attempt
preserved. It will not run again automatically. Inspect the error and current
source/media attachment, run Reconcile, then explicitly Resume. Resume performs
the current review again. If approval-bound identity or policy changed, submit a
new job after reviewing the changed evidence. A capacity wait instead asks you
to free space or choose a newly reviewed destination.

For an interrupted ordinary build, choose **Jobs → Review recovery**.
Creating a staging directory can change a reviewed write target. If the
old approval no longer matches and the current build can be reviewed,
**Review build again** requests a fresh check for the same plan, output,
selection, parity and preservation choices. Check the new evidence and
choose **Confirm build** only when ready. This creates a separate job.
The original attempt stays in history. Cancel the superseded interrupted
intent explicitly once you no longer need it. Until then it can block
staging cleanup. If a source or staging disk has moved, resolve the
reported identity change before attempting further writes.

The browser drains its pending preference autosave before a reviewed retry starts
another worker attempt. It keeps the accepted job identity until current status
arrives, while pause and cancel remain available independently. If the retry
response is lost or ambiguous, it does not send the retry again or treat a stale
paused row as proof that nothing happened. **Settings autosave paused · retry
unconfirmed** means preference changes remain deferred: inspect Jobs, then choose
**File → Open workspace…**, enter the current workspace path, select **Review
workspace**, and **Approve control workspace** to obtain a confirmed binding.
Ordinary Refresh or an automatic polling reconnection does not clear this hold.
A failed workspace reconnect leaves it in place. Resolve running work through the existing
pause/cancel/recovery controls before a workspace change that the server refuses.

Explicitly cancel a superseded interrupted intent when you abandon it.
Cancellation retains attempts, arguments, errors and partial output.
It cannot reverse a device operation. A stale cancellation
from before the crash is not silently treated as this new abandonment. Retention
reconciliation exempts only its own exact job ID; another queued or interrupted
consumer still pins the staged set. Native tape never gains automatic retry
permission from cancelling its former intent.

The progress percentage belongs to the current named phase; an enumeration with
unknown totals stays indeterminate. Overall package count, current package and
current phase are separate. Hash/readback progress does not describe tape write
speed. `ENDED` phase history is an observation, not a verified archive receipt.

The GUI and a separate terminal use the same progress timing. A coordinator
heartbeat says the local service is responding; the worker-checkpoint age says
when its cooperative code last ran; the counter-change age says when bytes or
items last advanced. During a database wait the terminal can show a bounded live
observation labeled as incomplete/stale durable status. The byte count remains
unchanged while only elapsed time advances. A stopped or clock-inconsistent
observation suppresses ETA and reports uncertain liveness. Completion still
requires the journal's recorded result. Follow-event cursors resume unchanged
after the database becomes available.

For machine integration, keep stdout/stderr separate:

```sh
python archivist.py --workspace /path/to/workspace jobs follow JOB_ID --json --progress-jsonl > result.json 2> progress.jsonl
```

`jobs follow` and `jobs submit --run` both request successful completion of the
named job. They emit its final JSON record on stdout before signaling an incomplete
outcome through the process exit status and a structured stderr error:

| Requested job outcome | Exit status | Meaning |
|---|---|---|
| `COMPLETE` | 0 | Requested operation completed |
| `FAILED` / `INTERRUPTED` | 2 | Operational failure or uncertain interrupted outcome |
| `WAITING` / `PAUSED` | 3 | Work retained but incomplete; explicit action is needed |
| `CANCELLED` | 130 | Requested work was cancelled; outputs/evidence remain |
| Unexpected still-active outcome | 3 | Foreground completion was not established |

An enqueue-only submission exits 0 when its intent is accepted, including an
idempotent lookup of the existing intent; this does not claim payload completion.
Read-only `jobs show/list` succeeds when it describes a failed historical job.
`jobs run` reports coordinator/service health, not the status of every historical
child. The stderr stream may contain progress records followed by the structured
outcome error. Exiting a follower does not stop the worker.

Native controller, drive, cartridge, filesystem and power-loss qualification
remain separate from these process-restart and file-backed tests. A stopped local
process alone cannot prove that an earlier physical command had no media effect.

## Old progress detail

Use [progress-history maintenance](progress-history-maintenance.md) for reviewed
export and compaction of obsolete phase/step records. The GUI entry is on Jobs.
Completed/cancelled jobs can be selected; authoritative intent, attempts, results,
errors and lifecycle records remain retained. The private export is distinct
from redacted support diagnostics and needs its own storage/sharing care.

For per-target replication recovery, use the [archive-fleet workflow](archive-fleet.md).
A batch's partial or waiting result retains completed copies, and continuing it
always obtains a new source/target review.

## Disk copy checkpoints

For ordinary disk copies, leave the staging set and interrupted destination
attached. Use [Review recovery](gui-recovery.md#retry-a-disk-copy) or the
reconcile command above before choosing to retry. No automatic retry occurs.

The application records one current multi-chunk object in the incoming
replica's `COPY.json`. Its temporary bytes live beside that directory.
On retry the copy must still own an ordinary single-link file with matching
identity. The service compares the entire prefix with the same staged
object. For example, a checked 6 MiB in a 16 MiB object leaves 10 MiB to
write for that object. Other packages, recovery metadata and reserve still
count. The full object must match its receipt and the replica must pass
readback. Repeated review reads the prefix again.

An object of at most 1 MiB is one unit inside the unpublished directory.
The worker can finish that unit before stopping. A forced exit during this
short write or before recording ownership can leave an unclaimed file
beside the incoming directory. It still consumes capacity. Archivist will
neither append to that file nor automatically delete it. Older unfinished
copies can contain temporary files inside the tree. If review reports that
conflict, preserve the evidence and choose a separate reviewed destination.

The [measured cases](../validation/3.0-alpha-copy-recovery.md) use an
ordinary disk directory. Mounted LTFS and native tape have separate
publication and recovery rules. No checkpoint here restores an unsaved
RAM project or resumes a compression engine halfway through its stream.
