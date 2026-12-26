# GUI connection and job recovery

## Check what is happening

- **Service running** means the current local service has answered. **Records stale** means some durable records could not be refreshed.
- **Activity** opens Jobs. During a copy, the step bar follows the current object. A separate count tracks completed packages where available. Neither a full step bar nor a successful write establishes readback. Check the recorded outcome.
- **Activity unknown** means the page cannot confirm what is running. RAM shortcuts are unavailable until the service answers. Wait for reconnection. Check the job ID and its state before doing anything that could repeat work.
- **Refresh evidence** reads an updated set of attempts and events. The detail heading follows live changes while the previous evidence stays in place for reading.
- **Service stopped** appears after this tab receives confirmation of a requested shutdown. A different tab may only know that contact was lost. Closing a tab leaves the local service running.

A [RAM project](scan-options.md#try-a-plan-in-ram) is shared by tabs of the
same local service. Save it before quitting. The control directory and the
RAM project have independent lifetimes. Reopening a tab can recover a live
project, but restarting the service requires a saved copy.

## Retry a disk copy

1. Open **Jobs** and select **Review recovery…** on the stopped copy.
2. Check the job ID and destination. A matched byte count shows how much of
   the interrupted file is reusable. The comparison reads staging and the
   copy. A long comparison can take time.
3. Select **Retry this job** to start a second attempt. Archivist checks the
   bytes again, continues the copy and reads back the whole replica.
4. Open **Details and events** and check both attempts. A copy already
   published when the service stopped can be checked and recorded without
   writing it again.

If an earlier temporary file cannot be identified, preserve it for inspection.
Choose a new reviewed destination. Do not rename the fragment into the archive.
See [how disk retries account for space](durable-jobs.md#disk-copy-checkpoints).

## How recovery works

The Jobs page follows durable job IDs independently of its bounded history page.
Polling updates existing controls; keyboard focus, open details and scroll are
retained while their records remain visible. Older completed history can be
paged without changing the identity of an active or awaited operation.

A read response has a five-second deadline covering response headers and JSON
body. A missed deadline marks the view stale. Abort is requested when the browser
supports it; an underlying read that does not stop remains counted, and another
read of the same URL does not accumulate behind it. At most 16 underlying read
requests are outstanding. Reloading or restarting the local service is an
operator recovery action; stale status does not imply a worker stopped.

Mutation responses have a 15-second deadline. If acknowledgement is lost, the
operation may already have been accepted. The interface reports the outcome as
unconfirmed and never automatically repeats the write. Inspect the durable job
record and current workspace before making a new request. Cancelling a browser
request does not cancel a backend job.

Coordinator responses, worker checkpoints and actual byte/entry updates describe
different evidence. Unknown paths or idle counters do not establish no I/O, a
dead drive or a particular wait cause. Activity provides compact status; Details
and events retrieves bounded recorded evidence when requested.

These are browser/service response bounds, not deadlines for a blocked kernel,
storage controller or tape drive to stop.

Jobs distinguishes the service response, worker checkpoint and counter age. A
responding service can still have stale durable records. The card identifies
current worker memory versus a recorded progress checkpoint; checkpoint and
counter ages describe that snapshot and do not prove storage I/O. A terminal
cached status with incomplete details leaves an awaiting workflow pending until
a fresh durable detail read supplies the actual outcome.

## Lost submission acknowledgement

Before submitting, the browser records an opaque idempotency key, action,
workspace and timestamp in session storage when available. It does not store
arguments, approval tokens or the session authentication token. WebCrypto, when
available, adds a SHA-256 fingerprint of canonical arguments for matching after
reload; it is optional and does not replace backend validation or authorization.
Without it, matching protection is limited to exact arguments in the open tab.

If acknowledgement is lost, the browser looks up the key without a POST. A
matching accepted job is followed by durable ID. An absent lookup remains
inconclusive: the original request could still commit. Jobs lists unconfirmed
receipts with a Check acceptance action. Browser-storage failure is reported
as a limitation; keep the tab open to retain its in-memory receipt.

A known matching new submission is stopped until acceptance is resolved or the
operator explicitly allows one separate request after reviewing the duplicate-
work consequence. This allowance does not submit anything, cancel the original
or discard its receipt. It is consumed by one later matching submission, whose
normal preflight/approval still applies. Unrelated arguments remain usable.
The allowance expires on reload. Each new receipt uses its own storage
entry. An earlier receipt list remains readable. There is no fixed number
of pending receipts. If the browser runs out of storage, the affected
receipt stays in memory. Keep that tab open and check acceptance in Jobs.
An unrelated request does not evict unresolved evidence. Jobs shows one
page at a time. When a matching request is blocked, open Jobs to see the
page containing the earlier attempt. If several attempts have an unknown
outcome, check each before permitting another submission.

## Collection recovery capacity

Collection review separates package coverage from space for current work. The
space figure includes current expanded-file allocation, manifest caching,
session/journal and directory allowances, and reserve after verified reuse.
Open **Expanded restore space and reuse** for the breakdown. Missing manifests
leave future space unknown; an available current-work budget does not establish
that the complete collection fits. Continue the same owned session as media
become available. Final publication still requires complete selected coverage.

## Correct an empty LTFS registration

On **Archives**, a bound disk registration has **Registration maintenance →
Correct empty LTFS registration**. Use it for an already mounted LTFS directory
that was previously registered using the disk adapter. Acknowledge the
experimental adapter, request the current review and confirm it separately.
The backend requires only the original ownership marker in the directory and
no recorded archive or staging references. Correction updates workspace
registration and attachment evidence; marker bytes and formatting do not
change. It is not a general media conversion operation or physical-tape
qualification.

## Prepare support diagnostics

Open **Settings → Support diagnostics → Prepare support report**, or use
**Prepare redacted support report** in one job's details. Preview the bounded
runtime, typed-settings and durable-job projection before exporting to a new JSON
file. A recent-history report also includes a bounded set of older active jobs.
Select explicit durable IDs to narrow the report.

Paths and filenames are omitted by default. **Include recorded filesystem paths
and filenames** is a separate, unchecked choice; it can expose account names and
the names of archived files. Arguments, approvals, idempotency/session tokens,
free-text errors/events and free-text setting values are always excluded. Each
report describes its omissions, input/output bounds and evidence origin.

The export uses the same service as the CLI:

```sh
python3 archivist.py --workspace /local/evidence diagnostics --json
python3 archivist.py --workspace /local/evidence diagnostics --output /reports/support.json
python3 archivist.py --workspace /local/evidence diagnostics --job task-0123456789abcdef --include-paths --output /reports/scoped.json
```

The parent directory must already exist. Existing files, source roots (including
currently offline recorded paths), archive sets and the workspace are protected.
The receipt records the exported byte count and SHA-256. This is support evidence,
not a workspace backup or hardware qualification; inspect it before sharing.

## Large build scopes

**Build scope → All sources** and **Only the source observations I choose** ask
the shared backend to freeze exact package membership and required directory
metadata. The browser sends the compact plan fingerprint, criteria, counts and
digests into review and execution. It does not fetch every package page or
silently truncate a large source selection. Selection itself is a durable job
with progress, so a large plan can be cancelled or inspected through Jobs.

The staging-pool form also offers **Choose source observations for this pool
build → Load plan sources**. Check the observations currently selected for that
build and leave the package-ID field empty. No checked observations and an empty
ID field explicitly selects the whole plan. Source locations are recorded facts;
the normal preflight still checks current availability and identity.

Reviews show exact frozen counts and the selection digest when individual IDs
would be too numerous. Changed choices invalidate an in-flight selection result.
Small manual package-ID lists remain supported; they cannot be combined with a
frozen receipt. A receipt is scope evidence and does not replace current write
approval or source/destination validation.

## Rebuilding from an earlier set

In **Stage**, select **Re-encode from archive (optional)** for a revised
plan. Use **Add input location** for partial sets of the same saved scan.
Groups from different plans must cover distinct files. Check each source plan
when the review shows more than one.
Check the package count and catalogue digest at each location, the read budget,
the number of simultaneous readers and the output location. Keep every input
connected. The first matching location supplies each package. Splitting an archive can require many reads of that archive.
See [how to regroup without opening original files](quickstart.md#re-encode-a-verified-set-on-dev).

## Checking ordinary TAR, ZIP and 7z files

In **Archive Library → Open TAR, ZIP or 7z…**, choose the file and select
**List entries**. No files are extracted. For 7z, use independent Copy or LZMA2
file streams. A solid or encrypted archive is outside the [supported profile](../specs/03-bundle-format.md#non-solid-7z-on-dev). Select individual file rows or
leave the selection empty for the full archive. Selections follow **Next
entries**. Returning to the first page, reading again or changing the input
clears them. Inspect the scope above **Check contents** before proceeding.
Use **Compare with a previous check** for a selection digest. Changing the
selection clears the displayed result. Open Jobs to follow or cancel a check.

Choose **Restore files…** and a new folder to recover the displayed scope.
Review the selected paths and metadata loss before **Confirm data-only
restore**. Closing the review leaves the destination untouched.

Use `archive open` first to list exact member names. Run `archive verify` to
read file data. The following commands need no workspace.

```sh
python archivist.py archive open old.tar
python archivist.py archive verify old.tar --member="photos/summer.jpg"
python archivist.py archive verify old.tar --member="photos/summer.jpg" --expect-sha256 PREVIOUS_SELECTION_DIGEST
```

Omit `--member` to read all regular files. Repeat it for a specific selection.
The receipt covers the decoded listing and metadata in archive order and
the SHA-256 hashes of selected files. The reference is the **selection**
digest from an earlier receipt for that scope. It is distinct from a raw
archive hash or a single file hash. The receipt displays at most 100 hashes
within 64 KiB and counts omitted hashes. Every selected file contributes to
the digest. Unselected payloads can change without detection. ZIP also checks
CRC on read. TAR header checks do not establish payload integrity. Without an
independent trusted reference, a successful read establishes readability only.

## Restoring ordinary files

Choose the format explicitly. Supply an existing control workspace or
approve a new one. The output must be a new directory under an existing
parent. The original standalone reader also works without a project.

```sh
python archivist.py --workspace CONTROL archive restore old.tar --format tar --member="photos/summer.jpg" --to recovered --data-only
```

Omitting `--member` requests the complete supported tree, including explicit
empty directories. Selecting files also recovers their parent directories.
Review the archive, chosen files, expanded bytes and target before confirmation.
The operation reads selected data during review and again during restoration,
then reads the new files back before publishing. A failed write can leave a
partial directory. If the failure names a published directory, inspect it
before retrying. Existing targets are never replaced.

Data-only recovery preserves supported paths and regular file contents.
Original permissions, timestamps, ACLs and extended attributes are lost.
Keep the archive for any future recovery requiring that metadata.
