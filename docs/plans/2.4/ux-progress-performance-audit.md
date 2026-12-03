# Archivist 2.4.0 planning audit: experience, progress, parity and efficiency

## Scope and provenance

PLAN ONLY. Inspected released 2.3.0 commit `2c7fd9f6da818dc551ee831ee35a212347f99de8` in `/workspace/scratch/archivist-24-review` on 2026-12-03 UTC. No production source edits, releases, remote mutations, source deletion, hardware/media access or dependency installation. Reproducers create only owned temporary fixtures and remove them. `git status --short` was empty after the audit.

The execution host for Python reproductions was Linux 6.18.64 x86-64, CPython 3.12.16, SQLite 3.53.1. The lock reproducer intentionally selected the application's supported DELETE-journal compatibility policy using a mocked runtime-version classification; it did not claim to execute an old SQLite library. Node v24.22.3 executed the repository's minimal DOM harness. A native browser launch was attempted but unavailable: Playwright browser payloads were absent, and the system Chromium wrapper pointed to a missing binary. Consequently, the focus result is **DOM structural evidence**, not a real-browser or assistive-technology result.

Evidence classifications:

- **CONFIRMED:** narrowly reproduced with actual released Python operations or process CLI.
- **DOM CONFIRMED:** shipped JavaScript executed with the existing minimal-DOM harness; only resulting DOM structure is established.
- **CODE OBSERVED:** directly established by the source; associated user impact or timing beyond the reproduction is an inference.
- **PROPOSAL:** intended 2.4 behavior or acceptance target, not implemented behavior or measured capability.
- **UNMEASURED:** needs a named benchmark or native/hardware test before a performance/support assertion.

Read `AGENTS.md`, README, canonical TODO/ROADMAP, operation/settings/durable-jobs/workspace specs, migration and durable-job guides, 2.3 audits/implementation history, current application/jobs/progress/scanner/GUI/CLI source, browser qualification and scaling harnesses. Historical reports were treated as history, not evidence for this checkout.

## Executive assessment

The release already contains substantial shared operations, explicit approvals, immutable observations, bounded output pages, settings revisions, durable stop inboxes, retained partials, independent recovery and native browser workflow gates. A rewrite justified by file size is unwarranted. The highest-value 2.4 work is to repair measurable seams between those existing mechanisms: action metadata drift, foreground exit statuses, database-dependent control latency, truthful in-file progress, consistent follower liveness and stable live GUI controls.

No data corruption was reproduced in this audit. The findings establish workflow and observability defects, not a claim of unsafe archive payloads. Suggested P1 classifications below mean dependable-operation/release usability gates; the root plan should consolidate priorities with its safety audit.

## Confirmed findings and specific proposals

### UX24-01 — Durable CLI submissions omit transport approval preparation

**CONFIRMED; P1.** `source/jobs.py:38`, `APPROVED`, lists build/copy/restore and related operations but omits `transport_write`, `transport_read`, `tape_write` and `tape_capture`. `source/cli.py:836`, `execute_jobs()`, obtains a fresh approval only for that set. Ordinary synchronous CLI execution explicitly preflights all four transport actions, and GUI `source/static/app.js:580`, `reviewAndRun()`, also does so. The implementations require an `approval` argument, e.g. `source/tape_transport.py:626`, `write()`, and `:790`, `read()`; native counterparts are `source/native_transport.py:127`, `write()`, and `:340` onward, capture.

Subprocess reproduction with an owned empty input argument document `{ "bundles": [], "media": [] }`:

`jobs submit transport_write --arguments ... --yes --run --quiet --json`

accepted a job and returned JSON `state: FAILED`, `error.code: TypeError`, `write() missing 1 required positional argument: 'approval'`. It did not reach payload or media I/O. Valid input would still lack the required argument unless the operator manually supplied a token. The same missing metadata also means `Journal.reconcile()` (`source/jobs.py:809`) skips fresh approval matching for transport-image jobs; native tape generic replay remains independently refused by its action-prefix guard.

**Proposal:** define one explicit, reviewed operation descriptor for required approval, preparation action, argument schema, queueability and retry class. Both CLI submission paths, HTTP/GUI and reconciliation consume it. This is justified by demonstrated duplication drift, not a broad application refactor. Keep native uncertain-position retries prohibited.

**Acceptance:** every approval-requiring operation has parity tests for ordinary CLI, durable CLI and GUI/API preparation; missing approval fails at a deliberate typed boundary before acceptance/execution rather than Python signature binding; valid image operations complete; changed image/output evidence invalidates retry; tape operations preserve their stricter refusal without touching hardware during model tests.

### UX24-02 — `jobs submit --run` exits successfully when the submitted job fails

**CONFIRMED; P1.** `source/cli.py:662` only turns a followed `FAILED`/`INTERRUPTED` outcome into an operational error when the observed subcommand is `follow`. `execute_jobs()` at `:874` runs the coordinator, reads the final job and returns it for `submit --run`, without outcome mapping. `main()` at `:959` consequently exits 0.

Both the transport case above and an ordinary scan pointed at an owned missing source produced exit **0**, JSON **FAILED**, and empty stderr. The latter reported the expected `MISSING_PATH` inside the JSON record, proving this is not specific to transport argument validation. This is a material integration failure for scripts that check process status.

**Proposal:** distinguish enqueue acceptance, worker-service health and synchronous requested-work success. Preserve success for successful queue acceptance and read-only inspection of a failed historical job. Map terminal failures of the requested job in `submit --run` consistently with `follow`; define paused/waiting/cancelled outcomes explicitly without relabeling them COMPLETE. Do not silently change the meaning of a long-lived `jobs run --watch` service's exit status to that of an unrelated historical failure.

**Acceptance:** subprocess tests for successful, failed, interrupted, waiting, paused and cancelled requests, including separate stdout/stderr parsing; no failed requested job is signaled as successful completion; final result remains a single JSON document. Document the outcome/exit table and apply it across installed and portable launchers.

### UX24-03 — GUI polling can delay durable cancel acceptance behind SQLite

**CONFIRMED controlled-lock reproduction; P1.** `source/jobs.py:1044`, `Coordinator.list()`, holds `self.lock` while `Journal.show/list()` opens and reads SQLite, before overlaying the live progress object. The normal journal connection (`:195`) has a 10-second busy timeout. `Coordinator.control()` (`:1061`) needs the same lock before it can use the independent stop inbox. `source/web.py:111` onward routes `/api/tasks` and `/api/task/ID` through that method; `/api/job-control` and `/api/cancel` use the blocked control path.

A temporary real SQLite EXCLUSIVE interval in the application's DELETE compatibility mode produced:

| Observation | Measured single sample |
|---|---:|
| Coordinator task-list call | 1.031 s |
| Concurrent coordinator cancel call | 0.913 s |
| Direct stop-only application control accepted during the same DB lock | 0.063 s |

After 0.4 s, the GUI-method control was still unaccepted; the direct `Application.request_job_control()` accepted a durable inbox record before the DB lock was released. This is a controlled reproducer, not a measured maximum or claim about kernel blocking. A normal SQLite timeout permits substantially longer blocking than this deliberately short fixture.

**Proposal:** keep workspace/generation ownership capture short; never hold the shared coordinator lock across database waits. Expose the cached live task/control state independently of SQLite availability, with an explicit stale-durable-evidence flag. Route GUI stop acceptance through the same bounded inbox path after safely capturing the exact workspace/job binding. Retain requested-vs-stopped semantics and do not steal worker ownership.

**Acceptance:** with a 10-second controlled SQLite lock, the UI's cached liveness response and durable cancel acceptance each complete within a proposed **1 second** local control budget; no generation-crossing or stale-intent control; terminal persistence failure remains INTERRUPTED/unknown rather than success. Keep a separate documented boundary for blocked kernel/device I/O, which no cooperative design can universally bound.

### UX24-04 — Hashing a large file reports no in-file byte progress or active path

**CONFIRMED; P1.** `source/inventory.py:414`, `scan_filesystem()`, sets phase `Scan`, unknown total, units `entries` at `:428`. The 1 MiB hashing loop (`:516`) checks cancellation and updates SHA-256, but does not update phase, byte counters or path. The first entry update is at `:597`, after the entire file. `source/static/app.js:1787`, `renderProgress()`, substitutes “No source reads or writes in progress” when `p.path` is empty, even during this actual read.

A real 8 MiB file was scanned with SHA-256 enabled; an observational stream wrapper sampled progress after each of the eight real reads without adding delay or changing identity checks. All eight samples remained `phase=Scan`, `unit=entries`, `done=0`, `total=null`, `path=""`, while actual bytes read advanced from 1,048,576 to 8,388,608. The scan completed normally. The implication for a much larger or slower file is an inference: the GUI can appear idle for the whole file and its placeholder can assert no I/O while I/O occurs.

**Proposal:** represent enumeration coverage separately from current file hashing. Publish current path before open, byte count/known file size during hashing, and return to enumeration without inventing a total-file count or rescan completeness. Preserve existing source-change comparisons, stream bounds and cancellation checks. Split reconcile, collision checking and aggregation into honest named phases where useful; counters must describe their actual units.

**Acceptance:** a throttled multi-block file updates visible bytes/path within a proposed **1-second** counter budget while overall enumeration stays indeterminate; pausing/cancelling at a block boundary is observable; an intentionally blocked read shows “last counter update”/current operation, never “no reads”; final timing freezes; no byte/entry/encoded-output totals are interchanged.

### UX24-05 — Separate CLI followers display stale elapsed and idle values

**CONFIRMED controlled wait; P1.** `source/cli.py:880`, `execute_jobs()` follow branch, repeatedly reads durable `job.progress`. Checkpoint writes only occur when the worker's `Progress` emits (`source/jobs.py:1012`, callback hookup, `:632`, checkpoint). The coordinator monitor (`:977`) does not persist a heartbeat during a period with no worker counter callback. GUI coordinator reads overlay fresh `Progress.state()`, but separate journal/CLI readers do not (`:1044`).

During a controlled 1.2-second running wait with no counter movement:

| View | Elapsed | Idle | Finished |
|---|---:|---:|---|
| Journal read used by external CLI follow | 0.00 s | 0.00 s | false |
| Coordinator read used by GUI | 1.21 s | 1.20 s | false |

Thus repeated CLI progress lines can show a fresh output timestamp but frozen elapsed/counter age. Durable checkpoint delay is a valid boundary; presenting it as current liveness is avoidable.

**Proposal:** include explicit progress-sample time, last-counter-change time, coordinator observation/heartbeat time and freshness status. Choose either a common live-status channel or truthful derivation from timestamps with stale/unknown owner status; timestamps alone must never authorize another worker. Preserve monotonic runtime timing in-process and terminal freezing.

**Acceptance:** CLI/GUI show the same phase/counters and distinguish live vs persisted samples during normal work, no-counter work, SQLite contention, coordinator death and restart. After 2 seconds without progress, neither shows idle=0 as current information. No artificial heartbeat is counted as throughput. Stale owner information remains non-authoritative.

### UX24-06 — Jobs polling replaces focused controls

**DOM CONFIRMED; P1 accessibility/usability.** `source/static/app.js:372`, `renderJobs()`, clears the entire `#jobs-list` and constructs new cards/buttons. `polling()` (`:1826`) calls it every successful task poll while Jobs is visible; scheduling is 750 ms with active/pending work and 2,500 ms while idle. Even unchanged completed jobs therefore get new button nodes.

The existing repository minimal-DOM harness executed actual app.js: a focused “Details and events” button was initially attached, then disconnected after one successful poll; its replacement was a different object. Native focus behavior and screen-reader consequences were **not** measured because no working browser binary was available. The inference is that keyboard action/focus continuity is broken in normal browsers; the DOM node destruction is established.

Existing real-browser qualification (`scripts/check_gui.py:350` onward, and its narrow-layout checks around `:1554`) tests modal tab cycling, dismissal and focus return. It clicks Jobs controls, but does not keep keyboard focus on a live card across polls. Minimal-DOM tests at `tests/gui_state.test.cjs:813` onward test state/control text, not node/focus stability.

**Proposal:** update cards by durable job ID, mutate only changed status/progress fields, preserve button identity and focus where the action still exists. If a terminal state removes the focused action, move focus deliberately to the same card's status/details control and announce only the meaningful transition. Do not repeatedly announce the entire 100-card list.

**Acceptance:** Chromium, Firefox and WebKit, native and dialog-fallback paths: focus stays on the intended job action across at least three idle and active polls; keyboard activation targets the same job; page scroll remains stable; state transition focus behavior is deterministic. Add assistive-technology task validation for an identified supported stack, without claiming broad compliance from screenshots alone.

## Additional code-observed gaps to include in the plan

### UX24-07 — A pending HTTP request has no application deadline

**CODE OBSERVED; P1.** `request()` at `source/static/app.js:35` waits on `fetch()` and JSON decoding without a deadline or abort mechanism. `polling()` sets `pollingBusy` until its finally block. A connection that stays open without responding can leave polling stopped indefinitely and the last “Connected” label visible. Connection-error tests exercise rejection, not a never-settling request.

**Proposal/gate:** separate read deadline/connection freshness from uncertain mutation outcomes. Proposed read watchdog: 5 seconds before clearly marking the UI unresponsive/stale and permitting bounded future polling; no overlapping unbounded requests. Mutation timeouts must retain the accepted/unknown state and use a persisted client idempotency key plus lookup; never blindly replay a write. Test hanging response headers, hanging body/JSON and service restart. Preserve browser capability fallback if adding AbortController.

### UX24-08 — Latest-100 history is incorrectly used as an active-job membership list

**CODE OBSERVED; P1 for bulk workflows.** `Journal.list()` (`source/jobs.py:447`) returns latest 100 jobs regardless of state. `Coordinator.list()` uses that default. GUI `polling()` (`source/static/app.js:1826`) searches only those rows for both active work and each awaited ID, rejecting a waiter after three absences as “no longer in this service session.” Persistent jobs do not cease to exist when they fall outside a history page. A running older job plus more than 100 newer paused/cancelled intents is a reachable state: active queue entries are capped at 16, but stopped history is not.

**Proposal/gate:** always return active jobs separately from bounded history, and fetch pending awaited IDs directly if absent from the current page. Reconnect by durable ID. A fixture with 150 historical records plus an older running/waiting job must keep that job controllable, avoid false “missing” errors, and retain history pagination.

### UX24-09 — Frequent polling resends historical event rings and rebuilds history

**CODE OBSERVED; UNMEASURED aggregate cost.** `Journal.decode(detail=False)` (`source/jobs.py:413`) strips arguments, settings origins and result but retains the complete `progress`, including `events`. `Progress.events` is bounded to 200 (`source/progress.py:28`), and list size is bounded to 100, so a poll can resend up to 20,000 event records plus progress/history fields. This is a calculable count ceiling, not a measured transfer size; event strings and actual filled rings determine bytes. The GUI reconstructs cards on every poll.

**Proposal/gate:** a compact active-status response with cursor/change token, immutable historical cards fetched on demand, events paged through the already existing cursor API. Benchmark current and proposed wire bytes, JSON parse time, DOM work and process RSS at 1/100/1,000+ retained jobs, including filled issue rings. Proposed main-thread budget: no >50 ms polling task on the named qualification fixture; choose byte ceilings from measured history fixtures and retain exact reports. Do not add event-history deletion merely to reduce polling.

### UX24-10 — All work shares one execution lane and the payload writer lock

**CODE OBSERVED; intentional 2.3 boundary.** Coordinator executor `source/jobs.py:927` uses one worker. Queueable settings updates, metadata reports, preflights and all payload jobs share it (`_queueable()` at `:180`, `Application.HEAVY_READ_ACTIONS` at `source/application.py:164`). `Application.call()` (`:385`) holds `.writer.lock` through a write operation's full body. GUI `saveSettings()` (`source/static/app.js:317`) disables the form while its settings job waits behind earlier work. This is documented serialization, not a new correctness defect, but it limits consumer responsiveness and independent-device throughput.

**Proposal:** first separate read/control responsiveness from payload execution. Then introduce explicitly bounded resource classes for independent data work only after an ownership/conflict matrix exists: workspace DB writer, source/root, capacity domain, staging reservation, destination medium, drive and CPU/codec budget. Protect shared-device and shared-capacity operations; avoid whole-device parallelism claims from disjoint directory paths. The cancellation path must not share a blocked worker lane.

**Acceptance:** long copy + inspect/settings/read-only preview remains responsive under a defined supported DB policy; incompatible same-medium jobs wait with reasons; independent qualified disks can overlap within declared caps; failures/restart retain one writer/owner per resource and exact reservation accounting. Benchmark simultaneous source hashing/copy/codec work to choose defaults; more threads alone is not an optimization.

### UX24-11 — Settings and scale parity need an explicit capability matrix

**CODE OBSERVED.** Settings schema rendering already exposes all declared fields with draft Save/Cancel, types, revision errors and origins (`source/static/app.js:281`, `renderSettings()`). Preserve that good foundation. Missing/mismatched examples:

- CLI `settings reset` maps to shared `settings_reset` (`source/cli.py:718`, `source/application.py:764`), but GUI has no reset-to-defaults action. Reload and Cancel discard local drafts; they do not reset saved overrides.
- Per-operation GUI planning exposes only a subset of the complete policy controls; remaining fields come from saved defaults (`source/static/app.js:742`). Advanced per-job overrides should not require changing all future jobs' defaults.
- GUI explicit package text selection defaults to 1,000 IDs (`source/static/app.js:57`, `packageIds()`); source-based build selection has an explicit 10,000-package cap (`:1006`) and loops over 100-row API pages (`sourcePackageSelection()`). These are honest documented refusals, not silent truncation, but “CLI/GUI parity” is bounded.

**Proposal/gate:** enumerate operations, inputs, defaults, validation, approval, retry and scale limits for both adapters. Keep consumer defaults visible first and optional advanced controls organized by task; provide a searchable settings catalog and reviewed reset selected/group/all. For large selections, resolve source/filter predicates to a frozen server-side selection receipt rather than shipping thousands of IDs through the browser. Test off-page selections, stale revisions, explicit zero/false, settings reset, large exact selections and validation-message equivalence. Preserve immutable accepted job arguments.

## Indexing and analytical efficiency plan

### What current evidence actually covers

`source/path_cache.py` bounds each path cache to 8,192 entries and nominal 8 MiB scalar key/value storage; container overhead is additional. This is not a bound on the whole scanner. `scan_filesystem()` stores pending directories in an unbounded Python `queue` list (`source/inventory.py:440`, `:484`). It can retain a wide directory frontier. No memory blowup was reproduced; this is a specific **unmeasured** width-dependent allocation requiring a targeted benchmark.

`InventoryBuilder.add()` commits each 2,000 accepted additions (`source/inventory.py:272`). `finish()` (`:288`) performs reconciliation, a collision sort, per-node aggregation/digest work and its final commit. Callback cost, path reconstruction, SQLite contention and SQL sort phases should be measured separately before selecting an optimization. Frozen-source diff intentionally traverses the full pair for every bounded page (`source/observation_diff.py:95`, `compare()`); duplicate reports build a temporary hash index and regroup for each request (`source/analytics.py:349`, `duplicates()`). Output pagination is not constant-time computation.

`scripts/benchmark_v2.py:139` includes a recently created, cache-warm 10,000-file filesystem fixture: 2,000 directories with five 1 KiB files each, without content hashing. Its million-only mode (`:457`) imports exactly one million synthetic EFU file rows. Broad/deep EFU shapes do not exercise `os.scandir` or the live filesystem frontier. `docs/validation/2.3-query-performance.md` records an equivalent join-order improvement on a warm 100,000-member tmpfs query fixture and explicitly disclaims scanner/storage-throughput claims. These are useful, different measurements; neither establishes large-file hash progress or physical million-file speed.

### Proposed bounded optimization sequence

1. Instrument existing phases without adding per-row durable writes: enumerate/stat, optional hash, reconcile, collision query, aggregate/digest, transaction/flush, query/serialization and UI render. Record counters, source bytes, actual backend, elapsed/CPU, peak RSS, pending-directory high-water mark, DB/WAL/temp bytes and DB-busy delay. Record exact source hashes, interpreter/SQLite and filesystem/storage facts.
2. Add a physical fixture matrix with one very wide directory tree, deep paths, many small files, a few large hashed files, permission/read errors, excluded links/mounts and realistic Unicode/path lengths. Cover hash on/off, current supported OS/filesystem stack, and separately named local vs removable/network storage. Do not call warm freshly written files a cold disk test.
3. Optimize only measured dominant costs: if the pending frontier dominates memory, use a bounded traversal strategy without opening unbounded directory handles; if repeated path/stat or per-row SQL dominates, batch/cache with unchanged observation/source-change semantics; if repeated immutable report scans dominate navigation, persist a checked derived index keyed to immutable input fingerprints with cancellation/versioning and invalidation. Preserve exact counts, order, fingerprints and issue semantics.
4. For parallel hashing/index reconciliation, determine resource caps experimentally. Separate I/O concurrency from SQLite commit ownership. Accept performance improvements only with unchanged outputs, no weakened source checks and bounded RSS/temp storage on wide and deep fixtures.

**Suggested acceptance approach:** retain at least five measured repetitions for small repeatable query/metadata tests; report warm/cold limitations and ranges, not universal speedup. On the same exact fixture/environment, investigate >10% median regression or increased memory slope; do not make that threshold a hardware throughput promise. Keep the exact million-entry EFU gate and add the physical/hash/UI-response gates rather than replacing existing evidence.

## Bulk duplication, migration and preview

### Present behavior

`source/analytics.py:349`, `duplicates()`, reports equal recorded SHA-256/length groups and missing-hash coverage. It does not deduplicate payloads or delete originals. `source/destinations.py`, `copy()`, transfers reviewed complete archive selections to a registered destination. File-menu export/import (`source/static/app.js:1691`) and `source/evidence.py:99`, `export_workspace()`, `:166`, `import_workspace()`, move workspace evidence, not source payloads. `docs/guides/migration.md` requires a new workspace, each source binding and intended destination registration; imported authority is revoked. Retain those distinctions in UI language.

### Proposed 2.4 workflow

Provide a batch manifest and preview for existing supported operations: selected archive sets/package groups to selected registered destinations, selected source roots for scanning/rescanning, and checked workspace transfer with proposed path mappings. A batch owns stable child IDs, immutable effective settings, per-child approval/identity bindings, conflict/dependency checks, expected read/write scopes and aggregate capacity accounting. Preview displays complete selection totals and every omission/conflict before acceptance. Resume addresses only admissible incomplete children, preserving verified children and all prior outcomes.

Use one batch operation service for CLI JSON import/export and GUI selection/review. A parent batch can be PARTIAL/WAITING/FAILED with exact child results; it must never label the whole request successful because some children completed. Keep exact-once logical membership, no-replace publication and no implicit source deletion. Migration preview must not activate imported jobs, trust foreign mount paths, or relabel binding as content verification. Duplicate-report export remains evidentiary; a new raw-file-copy or deduplicating-storage mode would require a separate contract rather than quietly inheriting archive-copy guarantees.

**Acceptance:** a bounded batch with >100 history records and multiple sources/destinations; interrupted child, offline source, full destination, changed identity, stale approval and duplicate submission; partial progress/remaining bytes remain accurate, successful children remain unchanged, and CLI/GUI previews agree on exact selected IDs and capacity. Report actual child admission limits and paging rather than silently truncating. Prove import/export/rebind/recovery with source/workspace unavailable where the existing recovery contract requires it.

## Qualification plan for a dependable experience

Extend the existing exact-source native/browser gates with failure and usability scenarios that current screenshot completeness does not establish:

- Keyboard operation across live Jobs rerenders; 200%/400% zoom and narrow width; meaningful headings/labels/status announcements; the named screen-reader/browser/OS combination.
- Slow/hanging request, dropped response after job acceptance, duplicate click, service restart, stale tab generation and >100-history reconnect. Never silently retry an uncertain mutation.
- Big-file hash, collision/aggregation SQL, blocked DB reader, cancelled codec pipe, retained partial, missing device and outcome-journal failure, all with truthful requested/stopped/unknown status.
- CLI subprocess exit/result parity, capability inventory and all per-operation effective option bindings.
- Complete novice and experienced-operator tasks: select source, understand missing-hash/coverage limits, choose staging, inspect preview, cancel, reconnect, resume and independently recover. Observe time, mistakes, recovery and completion, rather than using line count or screenshot count as usability evidence.

Suggested release gate: all six reproduced findings receive focused regressions that fail on this exact baseline and pass on the final 2.4 candidate; remaining code-observed items have either an implemented qualified solution or an explicit bounded support statement. Hardware throughput, power loss and physical tape remain separately unqualified unless the named hardware evidence is actually produced.

## Reproducer inventory

All files are beneath `/workspace/scratch/archivist-24-ux-notes`.

| Script | Evidence report | Status |
|---|---|---|
| `reproduce_cli.py` | `cli-reproduction.json` | Two actual CLI subprocess failures observed with exit 0; transport approval omission confirmed |
| `reproduce_scan_progress.py` | `hash-progress-reproduction.json` | Actual 8 MiB SHA-256 scan; eight in-read state observations |
| `reproduce_progress_lock.py` | `progress-lock-reproduction.json` | Controlled DELETE-journal lock; coordinator vs direct stop acceptance timings |
| `reproduce_follower_liveness.py` | `follower-liveness-reproduction.json` | Actual journal versus live coordinator readings during a controlled no-counter wait |
| `reproduce_jobs_dom.cjs` | `jobs-focus-reproduction.json` | Shipped app.js / existing minimal DOM; focused control detachment after one poll |
| `reproduce_jobs_focus.py` | No passing native result | Prepared native Playwright test; execution blocked by absent browser payload/binary; no browser claim |

A separate `artifact-manifest.json` records SHA-256 and sizes for scripts, reports and this audit. Timing values are single controlled samples on this host, not confidence intervals or performance promises. The root reviewer should rerun the relevant reproducers before finalizing shared conclusions.
