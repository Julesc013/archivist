# 14 — Durable local jobs and progress

This contract describes job protocol 1 in Archivist 2.3. The workspace schema
version is independent of the job protocol and sealed archive formats. An old
sealed `RESTORE.py` is not changed by adding the execution service.

## Temporary projects on dev

The desktop and interactive shell share local recovery after an explicit
checked save. Only completed local receipts from the original workspace
can extend this history. The base binds the file and database digests.
A child links the preceding receipt and records one replan, declarative
revision or measurement. Sampling leaves proposal count and fingerprint
unchanged. Verify the report digest, then keep its compact projection for
the matching logical package. Reconstruct in a private database. Never
execute a saved command, reapply an approval or repeat a source read.

A branch has at most 64 changes after a save. Discovery reads at most
32 candidates and one lookahead per page, with a 2 MiB result limit per
job. If the terminal transaction fails, keep the latest confirmed job
available and show a gap on the unconfirmed project. A failure to publish
a status file after a successful SQLite commit can still leave a complete
receipt. Read the journal before deciding whether to repeat work. A fresh
checked save starts another branch. Closing a session leaves its saved
files and local history intact.

## Durable intent and ownership

**JOB-01.** CLI and HTTP MUST submit through the same application/job service.
Acceptance occurs after a committed `jobs` row and `QUEUED` event, before a worker
is scheduled. The row records the action, canonical effective arguments, settings
revision/origins when available, intent digest and optional idempotency key.
Explicit false and zero values remain explicit. Changing saved settings cannot
change accepted work. A repeated idempotency key identifies the same job only
when its action and effective arguments are unchanged; a conflict is refused.

**JOB-02.** One coordinator holds the workspace `.jobs.lock` OS lock throughout
its lifetime and worker shutdown. The initial implementation has one worker and
retains the existing payload `.writer.lock`. Expired timestamps or a missing
heartbeat MUST NOT authorize ownership transfer. Another coordinator fails with
`BUSY`; clients may still inspect jobs or request controls. This is one local
host/workspace, not a distributed scheduler or a physical device fencing system.
Native filesystem locking must work on the selected workspace.

**JOB-03.** The schema contains separate `jobs`, `job_attempts`, `job_steps` and
`job_events` tables. An attempt has a stable ID, ordinal, coordinator owner,
start/end timestamps, outcome and error. Steps record observed phases and counters.
`ENDED` means that a phase ended; it does not mean that content was verified.
Job/step flags MUST NOT replace sealed manifests, publication receipts, readback
or existing owned-partial reconciliation. A job can complete successfully when
its requested action was only a scan or review.

## State, controls and restart

| State | Meaning / next action |
|---|---|
| `QUEUED` | Durable intent, no currently running attempt; a coordinator may claim it |
| `RUNNING` | One claimed attempt; pending `control=PAUSE/CANCEL` does not prove it stopped |
| `WAITING` | Attempt stopped at a known resource/tool condition; `wait_reason` gives guidance |
| `PAUSED` | Cooperative stop or queue suspension; explicit Resume starts a new attempt |
| `CANCELLED` | Work stopped or was removed from the runnable queue; retained outputs remain |
| `INTERRUPTED` | Prior coordinator ended without a durable outcome; explicit reconciliation required |
| `FAILED` | Recorded operation failure; inspect the error before an explicit retry |
| `COMPLETE` | Requested operation returned and its outcome was committed |

**JOB-04.** Startup first obtains exclusive coordinator ownership. Prior
`RUNNING` jobs become `INTERRUPTED` with their attempt and active step histories;
they MUST NOT be automatically replayed. Never-started `QUEUED` intents may run.
Evidence import must revoke queued execution authority and live approvals, as
specified by the workspace import contract. Closing a browser tab does not cancel
a job. Graceful service shutdown stops the executor, waits for its worker,
then visits remaining queued jobs in pages to request cancellation. The
workspace lock stays held throughout. A blocked kernel call can delay
shutdown and lost control storage can prevent cancellation.

**JOB-05.** Pause/cancel controls are durable and observable by another CLI or
browser client. Acceptance first atomically writes and flushes a bounded inbox
record beneath the guarded workspace. It binds the job ID, immutable intent
digest and control generation; resume increments the generation so an earlier
request cannot stop a later attempt. A client can supply
`expected_generation` and `expected_state` on pause, cancel, reconcile
or resume. The generation must match. The only allowed state transition
between display and acceptance is from queued to running. Reconciliation
returns the generation, which resume checks again inside its transaction.
Each inbox contains at most one pause and
one cancel request, with request IDs and timestamps, and is limited to 16 KiB.
A small published binding allows a stop request even while SQLite is exclusively
locked. That binding conveys no execution authority. The normal database remains
the source of execution state; a readable current row takes precedence over the
binding. Controls are subsequently imported idempotently into typed SQL control
receipts and lifecycle events. Importing evidence revokes local execution
authority for every historical job; a fresh local submission is required.

A queued control prevents claim. A running control is cooperative:
the job remains `RUNNING` until its worker actually returns. Cancellation takes
precedence over a later pause request. Existing committed packages and owned
partials are retained. Pausing does not promise continuation at an arbitrary
offset inside a compressed stream. Resume checks reusable completed packages.
An interrupted encoder starts over. Copying an already encoded object on disk
can continue from an owned, verified prefix under [CAP-03](05-capacity-and-planning.md).
Neither control deletes source files or permits overwrite of a foreign destination.

**JOB-06.** Reconcile observes current preflight evidence and records a report;
it does not infer content validity from a database flag, filename or remembered
approval. Resume always reconciles again. A reviewed operation's current approval
binding must match its frozen approval; changed evidence requires review and a
new immutable job. Every payload execution retains its ordinary current identity,
capacity and capability checks. A retry creates another attempt under the same
intent. Native tape write/capture never use generic automatic resume after an
uncertain attempt; they require device reconciliation and a new reviewed job.
Future robotics needs a separate position/custody reconciliation contract.

Reconciliation carries a fresh progress context bound to the exact persisted job
ID. A dependent-operation guard may exempt that job's own review, never another
intent with the same action or build. Explicit cancellation of `INTERRUPTED`
intent retains attempt/result/error evidence and makes a new reviewed submission
possible. Its control record is bound to the observed interrupted state; an old
running-attempt cancellation cannot acquire that meaning after process death.

Reconciliation can classify a retry as currently admissible without reading all
payload bytes. Its `payload_verified=false` field remains explicit; ordinary
build/copy/verify protocols perform any required verification during execution.
This does not establish that a removed cartridge is online or that an interrupted
device command had no physical effect.

## Progress and event bounds

**JOB-07.** Live and final progress share the existing phase, done/total/unit,
rate, ETA, elapsed/idle time, package and overall fields. Unknown totals remain
unknown. Final timing freezes. `pause_requested` and `cancel_requested` are control
observations, not proof of termination. Durable checkpoints are throttled; a busy
payload transaction may delay a checkpoint while live progress remains available.
Lifecycle transitions MUST NOT be silently dropped. Failure to durably record a
terminal outcome leaves an interruption to reconcile, never a fabricated success.

Filesystem hashing exposes `Hash source` byte progress and the active relative
path before opening/reading a file. `overall` retains enumeration entry counts,
with an unknown total until traversal ends. Every chunk checks cancellation.
Per-file phase and enumeration updates obey the ordinary observer throttle;
small files do not force a durable checkpoint per transition. Checkpoint history
observes bounded progress snapshots, not a complete per-file event ledger.

**JOB-08.** Each event has a monotonic SQLite cursor. A page returns
a `next_cursor` and `has_more`. Job and event pages default to 100.
The [current page allowance](../guides/resources.md#report-pages)
applies to larger requests. Details include at most 100 recent attempts and 100 latest-
attempt steps (`attempt_count` and `steps_truncated` expose those bounds). The
progress event ring remains bounded. The event journal itself is retained; this
release has no automatic audit-history deletion or storage reclamation policy.

**JOB-09.** Progress observers cannot override payload results. SQL VM work uses
the same cooperative cancellation flags as file loops; cancellation handlers are
removed before cleanup and journaling. Pause/cancel terminates and reaps the owned
zstd process when a pipe would otherwise stay blocked. The worker polls its inbox
at most once per 100 ms from cooperative checkpoints, independently of SQLite;
SQL audit import uses short lock waits and retries after the payload transaction
unwinds. The CLI's stop-only application entry does not require a new SQLite
connection merely to accept the control. OS I/O can still delay observation; the
UI must retain “requested” until it observes a stopped worker. Current counters describe their named active phase and unit;
they are not interchangeable source, compressed and destination byte totals.

**JOB-12.** `operations` exposes versioned approval, queue and retry descriptors.
Direct CLI, queued CLI, execution admission and reconciliation use the same
approval policy, including transport image write/read and native tape
write/capture. An approval-requiring action without a nonempty approval is refused
with `APPROVAL_REQUIRED` before queue acceptance or execution. The descriptor
never supplies approval authority; execution retains its current evidence checks.
Scans, settings and ordinary registration do not acquire new confirmation prompts.

Native tape generic reconciliation refuses replay before invoking a device
preflight. A stopped image operation may reconcile only against its current
preflight binding. `job_lookup` resolves a committed idempotency key without
submitting anything. A null result while an original request is outstanding is
not proof that it cannot subsequently commit; clients retain that uncertainty.

## Shared operations and CLI

**JOB-13.** Coordinator ownership/generation capture uses a short lock; SQLite
reads, enqueue and reconciliation do not hold it while waiting. Mutating client
requests separately pin the workspace until their captured operation returns,
so workspace switching cannot redirect a pending submission. Status uses a short
database wait and falls back to a bounded cached durable row plus live worker
progress, explicitly marked `durable_status_stale`. An uncached unavailable row
returns `JOB_STATUS_BUSY`, not a fabricated absence or completed result. Detail
fallback is labeled `details_incomplete`.

Task lists supplement the newest 100 history rows with up to 16 active
jobs, prioritising running work and then the oldest waiting requests.
Page through history or read an ID to inspect any other job. The list
omits historical event rings (`events_omitted=true`). Details and cursor
events remain explicit reads. Cached completion is recorded only after durable outcome
journaling succeeds. Failed terminal journaling retains a running/interrupted
uncertainty with `terminal_outcome_recorded=false`, never a success claim.

`coordinator_responded_at` records a status-loop response. Progress liveness
separately reports age of the last cooperative worker checkpoint and actual
counter change. A responsive coordinator does not establish advancing device I/O.
Pause/cancel uses the independent durable inbox even when status, submissions or
SQLite are waiting; accepted controls remain requests until the worker stops.

**JOB-14.** A coordinator publishes one replaceable `ArchivistLiveJobs/1`
observation in its guarded workspace, at most every 500 ms during ordinary
monitoring and before entering an operation. The file is limited to 256 KiB and
16 active jobs. This bounds the observation, independently of how many
intents SQLite holds. The local executor admits one running operation and
one successor. It reads frozen arguments on claim and releases its detailed
record after durable completion. Arguments, results and event history are
excluded from the live file. Paths are
bounded to 2,048 characters with explicit truncation. Its owner and each job's
intent digest, control generation, attempt and active state identify the
observation. Only the durable journal establishes a terminal result, attempt
transition, retry authority or accepted control.

A separate CLI `jobs show/follow/events` reader does not reinitialize the
workspace. It uses short database waits; on contention, a matching active
observation plus guarded control binding can provide incomplete status, labeled
`durable_status_stale` and `details_incomplete`. Event cursors do not advance while
the database is unavailable. A missing observation yields `JOB_STATUS_BUSY`.
Existing older workspaces must first complete their ordinary backed-up upgrade;
an observer never upgrades a workspace while its runner is active.

The snapshot includes worker-checkpoint and counter-change ages from the same
monotonic progress source used by the GUI. Between observations only elapsed
ages advance, never byte/item counters. Extrapolation is bounded to a wall-clock
interval of zero to three seconds. Future or older timestamps mark liveness
unknown/stale and suppress ETA; they do not manufacture progress or a lease.
The coordinator heartbeat is reported separately from worker-checkpoint and
counter ages. Malformed or foreign observation files are retained; a failed
optional publisher cannot fail or complete an archival operation.

| Operation | Arguments | Result |
|---|---|---|
| `jobs` | `limit`, `offset` or `job_ids` | History or matching summaries in requested order |
| `job` | `job_id` | Intent, progress, result/error, attempts, recent steps |
| `job_lookup` | `idempotency_key` | Committed job or null; observation only, no submission/replay |
| `job_events` | `job_id`, `after`, `limit` | Cursor page |
| `job_submit` | `action`, `arguments`, optional `idempotency_key` | Committed job |
| `job_pause` / `job_cancel` | `job_id` | Durable control request; no deletion |
| `job_reconcile` | `job_id` | Read-only payload review plus journaled audit event |
| `job_resume` | `job_id` | Reconcile then explicitly requeue unchanged intent |

Reconciliation is a control request because it records a decision. The ordinary
GET query route rejects it. The caller receives the complete fresh review.
The `RECONCILED` event keeps the decision, basis, attempt, guidance and, when
a review was produced, the SHA-256 of its canonical JSON. Retrying still obtains
a fresh review. Earlier events may contain an embedded review.

The browser retains `/api/tasks`, `/api/task/ID`, `/api/task` and `/api/cancel`.
`POST /api/job-control` accepts `{id, action}` for pause/cancel/resume/reconcile.
Existing session token, Host/Origin validation and workspace-generation binding
apply to every endpoint. The `task_id` is the persistent job ID. Submission accepts
an optional idempotency key; reconnecting can inspect the same ID.

`archivist jobs` provides `submit`, `run`, `list`, `show`, `events`, `follow`,
`pause`, `cancel`, `reconcile`, `resume` and `retry` (Resume alias). A queued intent
needs a running GUI coordinator or `jobs run`; enqueue does not secretly start a
detached service. `run --watch` remains available for later submissions. Ordinary
historical commands remain synchronous; use `jobs submit` for durable queuing.

`--progress-jsonl` writes escaped JSONL progress/lifecycle records to **stderr**.
The final `--json` result remains one JSON document on **stdout**. Stopping a
`jobs follow` client does not cancel its job. Stopping the coordinator requests
cooperative cancellation. Job inspection succeeds even when it describes a failed
attempt. `follow` and `submit --run` both require the requested job to be COMPLETE
for exit 0; FAILED/INTERRUPTED exit 2, WAITING/PAUSED exit 3, CANCELLED exits 130,
and an unexpected still-active result exits 3. The final job result remains one
stdout JSON document; the error is emitted separately on stderr. Enqueue-only
acceptance, historical inspection and coordinator service health retain their
distinct semantics and do not inherit unrelated child failures.

## 2.4 browser status and durable identity

**JOB-10.** The browser MUST NOT infer that a job disappeared merely because it
is absent from a bounded history page. Awaited and previously active IDs are
looked up directly. The browser can group exact ID lookups into pages
using `jobs` with `job_ids` and `compact=true`. A batch contains distinct IDs
within the page limit. It omits absent IDs and never includes arguments,
attempt histories or results. An explicit missing-job lookup remains distinguishable from
a transport failure; neither condition resubmits work.

**JOB-11.** Polling updates existing Jobs cards and controls by durable ID. It
MUST preserve focus, open details, selection containers and scroll when the same
job remains visible. A focused card that falls outside a refreshed history page
remains until focus leaves it; this does not make it part of the active queue.
Unknown active paths are shown as awaiting a progress checkpoint, never as proof
that no source reads or writes are occurring.
