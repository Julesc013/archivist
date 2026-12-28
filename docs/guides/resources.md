# Automatic resource use

See [system requirements and working space](system-requirements.md) for
the measured trials and recommended starting budgets.

In Archivist 3.0, leave size fields empty to use automatic
sizing. Run `python archivist.py --json doctor` to see this process's current
estimates under `resources`. An allowance is permission to grow on demand.
It does not reserve memory or guarantee that a job will finish.

A process budget does not include the operating system and every other
process. The [small Linux guest trials](../validation/3.0-beta.1-small-hosts.md)
include failures before the application could start. Check the installed
kit on disposable inputs with your usual services running.

## Opening the default workspace

On a supported private local path, the desktop estimates what it needs to
create the control workspace. It measures the empty SQLite schema in memory,
closes it, rounds up to the volume allocation unit and includes missing
directories, locks, the ownership record and journal headroom. Reopening
an existing validated workspace needs only the headroom estimate. A large
existing database does not need room for a second copy to open.

If the estimate exceeds available space, startup reports both numbers and
offers workspace review. Other processes can still consume the remaining
space. Each later operation checks its own requirements. Windows continues
to require explicit review of the control path.

## Keeping space free during a scan or plan

The workspace setting `resources.workspace_reserve` accepts a whole number
of bytes up to the AP2 aggregate range. Large values travel through the
desktop as decimal text. The shell also accepts a unit with
`--workspace-reserve`, for example `--workspace-reserve 25GB`. A per-job
override of zero removes the extra margin for that job only. If observed
free space reaches the reserve, the operation stops. This setting does
not reserve blocks against other processes.

Planning thresholds also accept exact aggregate byte counts. The CLI
provides `--keep-whole`, `--merge-below` and `--text-minimum`.
For instance, setting a whole-folder preference above the capacity of the
chosen archive still allows a split when the reader or medium requires it.
The desktop plan editor accepts decimal GB with nine places for one-byte
precision. Workspace settings use whole bytes.

## What to choose

| Work | Default behaviour | When to override |
| --- | --- | --- |
| Count a tree or check a few folders | A live summary keeps one rollup, a path queue and directory identities. It creates no editable inventory. | `--queue-bytes` changes how wide a tree can be held. Smaller display depth still requires observing every included file. |
| Plan a small backup | A saved scan can spill its directory queue to approved scratch. A private plan keeps the observation in memory. | Use `--ram-budget` for a private database and `--queue-bytes` for paths. Changing the storage lifetime requires a choice. |
| Edit while the originals are offline | Reuse the immutable observation. Revisions can share unchanged membership. | A checked AP2 save creates a new recovery base. Save after substantial edits to shorten future replay. |
| Build a large collection | Resolve grouping from recorded cost and file count. Allocate against actual media capacities, reserves, occupied bytes and file limits. | Set a smaller maximum for independent recovery or to accommodate a particular target. An individual oversized file needs a compatible destination. |
| Restore a few packages | Review selected entries, required directory metadata, paths and space. | Use package IDs to limit decoding, then exact paths to limit output. Every selected package is verified in full. |
| Restore across many sets | Count logical and native output separately. The collection review accounts for verified existing output, allocation units and session data. | Keep the recovery session to resume interrupted work. Check the actual space and capabilities of each attached destination. |

## What changes while Archivist runs

The [resource policy](../../source/resources.py) samples available memory.
On Linux it checks readable cgroup v2 ancestors, mounted v1 controllers
and remaining address space where available. A v1 mount can expose only a
subtree. Archivist maps process membership to the visible mount and checks
the limits from the mount root down to that group. The kernel's
[v1 usage counter](https://docs.kernel.org/admin-guide/cgroup-v1/memory.html)
is approximate. Missing mount or controller data leaves the other probes
in effect. Windows uses the available physical, commit and
virtual figures. macOS uses free and inactive pages. These are observations
of changing conditions. Child processes, codecs, the browser, mapped files,
other jobs and filesystem caches can consume memory separately.

Let `H` be measured remaining bytes and `W = floor(H / 2)`. When the host
provides no usable reading, `W` falls back to 16 MiB and the automatic
writer avoids making a full in-memory image. Unknown and exhausted memory
have different meanings.

| Decision | Calculation or evidence | Lifetime and cost |
| --- | --- | --- |
| Private SQLite allowance | Half of `W`, at least 1 MiB by default, rounded down to whole pages and checked against SQLite | Per database, including temporary indexes. A smaller explicit limit can be too small for even the schema. |
| Private path queue | One eighth of `W`, at least 1 KiB by default | Sampled before traversal. A private queue cannot silently write names to disk. |
| Cache estimate `C` | Smaller of `W / 16` and `sqrt(W × 16384)`, in whole bytes | A per-cache hint. Each automatic path cache also bounds entry count and checks pressure every 1,024 inserts. Container overhead is additional. |
| Saved scan queue | `C` with a 1 KiB minimum, unless explicitly set | Spill only to the approved workspace. Pop truncates the spool. Closing traversal releases it. |
| Sequential reads | Begin with at most 64 KiB. Grow after fast full blocks and shrink after slow ones. | Some paths use live memory hints. Standalone decoders retain their own request bounds. Device record sizes and format boundaries stay intact. |
| Zstandard compression | Check visible CPUs, process affinity where available and readable Linux cgroup v1 and v2 CPU quotas. Choose workers for the incoming stream and available memory. | One choice per encoder invocation. Builds use the package estimate. Trials use actual input length. More workers require more buffers. |
| Measurement | Round `C` down to a power of two, with a 1 KiB minimum, or enter an override | Review exact regions before reading. A changed selection requires new approval. Charge data, headers and names against live memory shared with AP2 image claims. [Review the working estimate](review-and-calibration.md#when-every-byte-already-fits). Codec-specific working memory remains additional. |
| Save from RAM | Try serialization if supported and two copies fit `W` after outstanding AP2 claims | Use approved scratch if necessary. `--no-disk-scratch` forbids an uncompressed disk image. Output and history still use space. |
| Reopen and replay | Check both digests, load a new private database and check history links in both directions | Allow two simultaneous images plus working memory. The replay index uses eight bytes per change plus array overhead. File facts are disposable. |

A workspace connection or a disk-backed scratch index requests `C` in whole
KiB when it opens. SQLite accepts a signed cache hint, so the magnitude
ranges from 1 to 2,147,483,647 KiB. This is a per-connection request.
Pages load on demand. At workspace commits, a new hint takes effect if
it has at least doubled or fallen by half. A decrease clears derived paths
and asks idle SQLite to release unpinned pages. Scratch indexes retain
their opening hints. Actual resident memory can lag reclamation. This is
cooperative adjustment, without a background monitor or forced eviction.
Keep the scan evidence choices explicit. Extra RAM cannot eliminate the
source reads or prove that optional metadata will be free to collect.
The independent restore script can run
without the application's host probe and uses SQLite's own cache default.

File-type reports charge distinct extensions and counters against `C`.
Build estimates retain ordering keys for earlier measurements and decode
matching reports on demand. Both operations can move their working index
into a temporary database as memory contracts. A private project keeps
that database in RAM under its page allowance. A workspace uses its
approved scratch location and removes the index when the operation ends.
Neither path truncates the set of extensions or measurements to fit the cache.

Zstandard levels 1–19 request the smallest of available CPUs, one worker
per 16 MiB of input and one per `(128 + 16 × level) MiB` of `W`. Fewer than
two workers, unknown input length or levels 20–22 use `--single-thread`.
These are scheduling estimates. Even one encoder can exceed a process
limit. Existing codec and level choices remain binding. Output size and
compressed bytes can change with encoder settings. Keep the original
receipts and use the measured size for placement once a build exists.

On POSIX systems, the writer checks cancellation while waiting for codec
input space or process exit. Sample measurements also drain the two output
pipes on the calling thread. This avoids reserving separate worker stacks
when little address space remains. Where pipes require blocking workers,
failure to start one stops the operation and closes the child. The planned
codec stays unchanged. [Repeat the constrained encoder trial](qualification.md#constrained-encoder-and-reader-on-linux)
with and without a measurement.

For an explicit RAM-only save or reopen, a known shortfall stops the
operation before allocating the next full image. An unknown reading leaves
the explicit request in effect. `doctor` reports `pending_image_bytes`.
The automatic image allowance is `max(0, W − pending_image_bytes) // 2`
when headroom and serialization are available. A save or reopen charges
the copies it still needs and releases its claim on success, cancellation
or error. An automatic save releases a failed RAM claim before using
approved disk scratch.

Closing a private project releases the SQLite database and its caches. On
Linux, if the process allocator provides `malloc_trim`, Archivist then asks
it to return unused pages to the system. The hint covers the whole process
and can make later allocations fault pages back in. A live project keeps
its allocated pages. Other allocators may hold freed memory for reuse.
Resident memory can fall while the virtual address space stays reserved.
Neither figure is a guarantee that the next operation will fit.

AP2 transfers and migration backups check remaining bytes against free
space on their allocation pool. Writes to the same pool compete even
through different paths. Completed bytes become part of actual disk use.
The writer checks compressed output as it grows, including the final ZIP
directory. Staging reviews count pending AP2 writes as well as outstanding
staging reservations. When pool identity is unresolved, ordinary transfers
share a conservative fallback account.

### Concurrent jobs

`doctor` reports the coordination scope and last error under
`resources.claim_coordination`. Every process accounts for its own AP2
transfers. On Linux, processes under the same effective user can also share
pending counts when they see the same POSIX shared memory and allocation
pool. The shared object holds a version header, a digest of each pool key
and a byte count. It contains no project paths or archive contents.

Linux reports both the shared headroom (`shared_headroom_bytes`) and the
smaller effective allowance after applying the process address limit
(`headroom_bytes`). For an automatic measurement or in-memory save,
subtract this process's own promises (`local_pending_image_bytes`) from
half its effective room. Subtract all promises (`pending_image_bytes`) from
half the shared room. The smaller remainder governs the next request.
An explicit RAM-only save or reopen uses the full observations in both
calculations. A sibling's claim counts once against the shared budget.
It consumes none of this process's private address space.

For example, with 8 MiB left under a process limit, 128 MiB of shared
headroom and a 32 MiB claim in another process, an automatic operation can
use 4 MiB before local claims. A two-copy database image can hold 2 MiB.
At 64 MiB shared headroom the same peer consumes the entire automatic
allowance. See the [concurrent sample trial](qualification.md#constrained-encoder-and-reader-on-linux).

A process owns a slot by holding a kernel lock. Process exit releases
the lock even after a hard stop. The next job ignores abandoned counts.
Active jobs reuse slots and the last normal release removes the object.
If every participant dies abruptly, the small object may remain until a
later job releases it or the shared memory namespace disappears.

A busy coordinator can refuse a new claim after a quarter second. A host
without usable shared memory or the optional Python interface falls back to
process-local accounting. Counts from other users, isolated containers,
unrelated software and unobserved writes may still compete for space.
Keep the last good save until readback succeeds.

### Staging and interruption

The estimate includes the installed reader, escaped file names, source descriptions,
directory relationships, plan history and the packages assigned to this location.
Publication may temporarily keep four sets of control files for replacement and
rollback. [The staging calculation](../specs/05-capacity-and-planning.md) charges
for these separately from payloads and manifests. Allocated space can exceed a
byte estimate on a filesystem with large blocks, delayed writes or quotas.

Archivist saves each completed package. To avoid rewriting the entire catalogue
after every package, a new set publishes at 1, 2, 4, 8 and successive doublings,
and again at the end if needed. After an abrupt stop at seven packages,
the standalone reader can use the four in the last published catalogue.
Review and resume the same build to check and include the remaining receipts.
Keep the staging directory intact. A package directory alone is insufficient
evidence of a recoverable backup.

### Restore space

The desktop and `preflight_restore` show logical contents separately from
the destination estimate in `capacity.required_now_bytes`. Each nonempty
file rounds up individually to the reported filesystem fragment size.
When unavailable, the estimate uses 4,096 bytes and reports that choice.
The review also includes one unit per directory (including the new root),
the rounded total length of the entry names in UTF-8, a publication unit
and applicable native streams or portable metadata. The standalone reader
checks space again after probing the destination.

[Collection restore](collection-recovery.md) also charges for cached
manifests, session state and its rollback journal. It counts a file as
reusable only after verification. Both reviews estimate destination costs.
Actual directory layout, attributes, quotas, delayed allocation and changes
in free space can affect the result. Keep room for the path database in
approved scratch, including when scratch shares the destination volume.

### Cleanup

When reopening an offline project with several pending plan edits, the
[replay cache](../../source/ram_recovery.py) can retain checked file facts.
It uses at most one eighth of the smaller of the private database allowance
and current working memory. Index slots come out first. An entry larger than
its share of the remaining bytes is packed only if that makes it smaller.
Actual retained size decides whether the cache fits. Under pressure the
planner drops it and reads the checked inventory in order. Every revision
still checks current membership and its fingerprint. The cache lasts only
through replay. It adds no data to the saved project.

Private sessions drop derived paths and request SQLite cache release on
return to idle. Closing or discarding the session closes its database.
An allocator can retain freed pages in the process. Lower live use need
not immediately reduce the operating system's peak or resident figure.

A failed save removes its own identifiable draft when safe. When a save
needs disk scratch, allow space for the complete uncompressed snapshot
until compression finishes. On supported local POSIX filesystems Archivist
removes the private name once SQLite finishes copying. The open reader
keeps the bytes allocated until it closes or the process exits. Windows,
unknown filesystems and a refused early removal use a named copy until
the reader closes.

A hard stop during the SQLite copy, a named transfer or output creation
can leave a partial file. Never infer ownership from a filename. Keep older
verified saves, recovery sessions, reservations, history, damaged partials
and uncertain publications until reviewed. SQLite can reuse empty pages
inside a workspace. Shrinking the file can require another full copy and
a journal. There is no automatic purge of user data or history.

## What stays reproducible

The [planner](../../source/planning.py) reads the root totals of the chosen
observations without reading original contents. For estimated file archive
cost `B`, file count `N` and package framing `P = 10,240` bytes, it chooses
`G = max(1, floor(sqrt(min(N, floor(B / P)))))`. The preferred size is
`ceil(B / G) + P`, clamped to supplied bounds. Unless overridden, the
minimum goal is half of the target after subtracting framing, floored
at zero. The maximum defaults to the reader's per-object bound.

This heuristic balances grouping and the amount to reread. It does not
predict tape positioning, compression ratio or the fastest possible restore.
It can produce fewer or more than `G` groups. Each saved plan records actual
numbers. Speed, memory pressure and a different host do not rewrite the
plan or switch encoders. Explicit workspace and job values take precedence.

## What the destination needs

For **Check fit on media**, give the actual capacity or available space
in decimal GB. Enter up to nine decimal places for single-byte precision.
When you use free space, leave occupied space at zero to avoid deducting
it twice. A blank reserve adds no discretionary margin. Enter a percentage
when you want one. The server rounds that share to the nearest byte.
Every package, recovery kit and applicable publication allowance still
counts. Inventory size alone cannot reveal what an unattached disk holds.

Identical and mixed rows reach the same allocator. Results are paged by
100 media. Paging keeps the display small. The request and result still
grow with the submitted work. [Job submissions](durable-jobs.md) use
the queue allowance above. Within one desktop service, concurrent bodies
larger than 1 KiB share that allowance, including their JSON envelopes.
Each reservation ends when the request finishes, even on error. A small
stop request still gets through when the allowance is in use. These byte
checks do not measure the memory used by decoded Python objects. Prefer
a stored selection for long lists when supported.

The standalone transport format limits
file-backed image sequences to 100,000. A mounted directory, mounted LTFS
and a file-backed tape image have distinct capabilities. Planning a
capacity never establishes that a drive can write that format.

## Large recovery catalogues

Keep the complete recovery kit together. Use the same restore command for
small and large sets. For a new set, Archivist switches to
[paged JSON](../specs/03-bundle-format.md#paged-recovery-catalogues) when
the encoded catalogue or its HTML companion would exceed 16 MiB. The reader
checks every receipt, then uses a small table of file offsets and checksums
to revisit the pages it needs. This saves memory. Initial validation time
still grows with the number of packages, including for a one-package restore.

A plan with many directory packages can repeat the same long dependency list
for every data package. A new kit can instead describe the directory packages
once per source alongside ranges of data package numbers. An older reader
that lacks this capability cannot extend or interpret such a kit. Keep the
matching reader with every copy. The shared header must still fit in 16 MiB.

For paged kits, allocation and copy preflight count the controls the selected
packages need on each destination. A disk with a small maximum file size
can therefore hold one part of a set whose full catalogue would exceed it.
Inline kits retain the conservative whole-kit reservation. Keep the extra
copy metadata and any LTFS protocol space in your capacity calculation.
New disk copy receipts store a verification summary and a digest of the
ordered package results. Save the copy operation report if you need those
individual results. The complete catalogue and receipts stay with the copy.

Each header and individual reference must still fit the reader's 16 MiB
record budget. The dependency map and source list are in the header. A
single very large record, a filesystem object limit or insufficient scratch
can still prevent recovery. A new helper cannot be swapped into an existing
sealed kit. Keep that set intact and build additional packages in a fresh
stage when the original helper lacks the required capability.

## Where automatic sizing ends

- Forecasts and folder summaries can total quantities beyond a signed
  64-bit integer. The desktop transports large integers as decimal strings.
  [AP2/11](../specs/13-workspace-evolution.md#exact-byte-counts) also stores
  wide directory totals, registered media capacities, file limits and reserves.
  The CLI and desktop accept exact byte counts. Individual file records,
  padded member costs and package records still need signed 64-bit storage.
  An unknown capacity can be left unset for a current filesystem space check.
  The [SQLite file layout](https://www.sqlite.org/fileformat.html) also
  bounds each project by page size and page count. Available disk, runtime
  settings and free address space can impose smaller limits.
- A new helper advertises `large-plan-count-v1`. Larger partial plans can
  declare more than 100,000 packages without allocating missing rows. The
  current standalone reader also advertises `signed-object-length-v1`.
  Its per-object length is at most 9,223,372,036,854,775,807 bytes
  (2⁶³ − 1), matching catalogue storage. The earlier 256 TiB (2⁴⁸)
  ceiling still applies when extending a set with an older helper. Start a
  new stage to use wider lengths. These are representation limits, never
  suggested package sizes or memory allocations. A 500 TB file needs more
  than 500 TB for plain TAR framing, manifests, verification records and
  medium overhead. Plan with the actual native budget, file-size limit and
  codec. An indivisible group must fit one volume. Independent inspection
  of foreign archives retains its own 256 TiB expansion budget. Decoder,
  metadata and path checks still apply.
- A protected source, read-only mount, uncertain volume identity, unsupported
  preservation requirement or unavailable decoder can prevent an operation.
  Do not infer write permission from a drive label. A runtime without SQLite
  deserialization can still open a checked project as a new disk workspace.
- No test here certifies a particular controller, drive or operating system.
  See the [AP2/11 results](../validation/3.0-alpha-ap2-11.md) and
  [resource trials](../validation/3.0-alpha-resources.md) for
  process-limit measurements, simulations and remaining coverage.

## Report pages

Request a positive integer `limit` and a nonnegative integer `offset`.
The default page holds 100 rows. The `types` and `issues` commands now use
this default and accept `--offset`. Both reports have independent page
buttons in the desktop. Allocation includes the first page of estimates.
Use `estimates` for subsequent pages.

The former 1,000-row ceiling on shared report pages is gone. The current
`report_page_rows` value in the resource report divides the smaller of
the database working allowance and the addressable size by 8 KiB. The
working allowance has a 1 MiB floor. No page is preallocated. If a page
would exceed that estimate, `PAGE` reports `available_rows`. Request that
many or fewer at the same offset. When changing page size, advance by
the rows already returned. For live histories, use specific job IDs or
the event cursor to avoid changes in ordering between reads.

Operation, replica and batch histories share one byte allowance per
requested page. The reader checks stored lengths inside one database
snapshot and gives arguments priority. When a saved report is too large,
its row keeps its identity and state with `details_omitted` set. A later
small row can still fit. Reduce the page size or reopen the history
with more memory. Reading a page never trims the saved records.

The estimate includes room for temporary encoding. On Linux with Python
3.12, a generated list of 1,000 terminal jobs peaked at about 4.6 MB of
traced Python allocations including canonical JSON. At 3,000 jobs the
observed peak was 13.9 MB. These are observations on that fixture.
A single row with long names or nested details can cost more than the
estimate. The page check does not cap record length or catalogue size.
SQLite accepts positions through 9,223,372,036,854,775,807. Larger values,
fractions and booleans are rejected before the query.
