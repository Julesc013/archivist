# Archivist v2.2.0: source audit and next-release acceptance plan

Review date: 2 December 2026, Australia/Melbourne.

Reviewed commit: **e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6** (released v2.2.0).

Scope: read-only inspection of scanner, SQLite store, planner, CLI, GUI, progress, benchmark and browser qualification code, plus one controlled preference-update reproduction in a newly created disposable workspace. No product files, repository history, release, existing configuration or user archive data were changed. The reproduction fixture was removed after the observation. The proposed settings schema, commands, behavior and tests below are **proposals**, not features present in v2.2.0.

The SQLite experiments used Python 3.12.16 and SQLite 3.53.1 against the exact committed schema in an empty in-memory database. They inspected EXPLAIN QUERY PLAN output. **They are not timing benchmarks, representative workload measurements, target-platform qualification or proof of a speedup.**

## 1. Recommended priorities

1. Make filesystem acquisition the built-in default on every OS. Everything remains available only through an explicit user choice.
2. Add one Settings surface backed by a shared typed service, with atomic updates, clear precedence and equivalent CLI commands.
3. Remove repeated whole-observation aggregation during GUI browsing and investigate demonstrated avoidable SQL sorting.
4. Improve progress and cancellation during long hashing, export-freezing and SQLite phases.
5. Add an explicit “Rescan this source” workflow and distinguish observation age, content-hash coverage, source availability and index completeness.
6. Measure remaining ingestion, finalization, revision and allocation costs before changing their data model or introducing parallel writers.

The current ownership checks, reviewed writes, workspace-generation controls, no-replace publication, immutable evidence and SQLite durability are requirements to preserve throughout this work.

## 2. Current shipped behavior

| Area | v2.2.0 behavior | Exact source |
|---|---|---|
| Default scanner | Windows defaults to required Everything; other operating systems default to filesystem. Backend and GUI both encode this choice. | [Application._write scan branch](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L599), [newScan](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L412) |
| Everything discovery | Explicit ES path or PATH lookup for es.exe; instance defaults to 1.5a. Application acquisition does not first perform a version handshake. | [scan_everything](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L744) |
| Backend fallback | Required Everything fails visibly. Explicit auto mode permits a recorded filesystem fallback on Windows. Indexed acquisition rejects content hashing and cross-mount options. | [Application._write](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L634) |
| Incremental scanning | No incremental node/content evidence reuse path exists. Every acquisition creates another observation and inserts its entries. Reusing source_id reuses registration only. | [InventoryBuilder.__init__](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L128) |
| GUI rescans | The ordinary scan dialog does not send source_id, so another scan creates another source registration. | [newScan](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L430) |
| Persistent preferences | Appearance, view, selected_plan and selected_snapshot only. No unified operational Settings page or CLI settings command exists. | [Store.set_setting](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py#L200), [GUI navigation](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/index.html#L15), [CLI parser](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/cli.py) |
| Planning defaults | Backend Policy, CLI parser and GUI dialogs each carry defaults, including 10 GB minimum, 100 GB target, 200 GB maximum, auto codec and level 3. | [Policy](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L16), [CLI plan parser](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/cli.py#L62), [newPlan](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L461) |
| Compression worker policy | zstd is invoked with -T2. Missing requested zstd fails explicitly; it is not silently replaced by another codec. | [encoded_writer](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L76) |
| Progress interfaces | GUI phase/step progress and plain text CLI progress on stderr; final JSON output and quiet mode are available. No JSON progress-stream option exists. | [Progress and ConsoleProgress](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/progress.py), [CLI execute](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/cli.py#L431) |

The runtime diagnostic correctly reports that finding ES does not prove IPC availability. It cannot yet test a persisted configured ES location because that settings model does not exist. See [diagnose_runtime](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L129).

## 3. Settings and default-selection design

### 3.1 Required behavior

**Proposed built-in default:** filesystem acquisition on Windows, macOS and Linux, regardless of whether Everything or ES is installed.

A fresh workspace and an upgraded workspace without an explicit saved opt-in must not launch ES merely because the host is Windows. Explicit one-job selection of Everything must not silently persist a future default. A saved Everything default must require an explicit Settings action.

Use the selected acquisition backend as the source of truth. Avoid separate “enabled” and “default backend” booleans that can disagree. In this proposal, the filesystem backend means Everything is inactive for ordinary acquisition. An explicit connection test is a user-requested diagnostic and neither enables nor changes the acquisition default.

The existing explicit auto/fallback mode can remain available, but it must never become the built-in default. Required Everything must retain its visible failure behavior.

### 3.2 Compact proposed settings document

This is an illustrative service contract, not a currently accepted API payload. Integer byte fields use bytes, not ambiguous GB strings. The build defaults below retain the existing base preservation profile and no parity.

~~~json
{
  "format": "ArchivistSettings/1",
  "revision": 1,
  "defaults": {
    "scan": {
      "backend": "filesystem",
      "hash_files": false,
      "cross_mounts": false,
      "timeout_seconds": 1800
    },
    "plan": {
      "minimum_bytes": 10000000000,
      "target_bytes": 100000000000,
      "maximum_bytes": 200000000000,
      "codec": "auto",
      "level": 3,
      "outer_depth": 4,
      "keep_whole_bytes": 0,
      "merge_below_bytes": 0
    },
    "build": {
      "preservation": "logical-files-v1",
      "parity_percent": 0
    }
  },
  "tools": {
    "everything": {
      "es_path": null,
      "instance": "1.5a"
    }
  },
  "resources": {
    "zstd_threads": 2
  },
  "interface": {
    "appearance": "system"
  }
}
~~~

The first implementation can expose only resource options with an implemented and tested enforcement path. Do not display a “memory limit” that merely changes a cache size. Additional executable-path settings also require every relevant service to use the configured resolver, including diagnostics, execution and validation.

Current profile identifiers are defined by [preservation.PROFILES](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/preservation.py); existing base build options are visible in [preflight_build](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L259).

### 3.3 Precedence, resolution and persistence

Proposed precedence, lowest to highest:

1. Built-in versioned defaults.
2. Explicitly saved defaults in the active workspace.
3. Explicit options for the particular command or GUI operation.

Safety rules, source/destination identity, required preservation features and saved build options are constraints; they are not a fourth layer of overridable preferences.

At job creation, resolve options into one effective job specification and record the settings revision and origin of each defaulted value. Queued/running jobs must retain that specification if Settings later changes. Preflight approval must bind the effective operation, not unresolved preferences that can change between review and execution.

Existing plans retain their policy. Continue uses the owned build's stored preservation/parity/path bindings. Restore follows the archive's required features and reviewed loss choices. Defaults affect creation of new work only.

CLI parsing must preserve the distinction between “argument omitted” and “explicit false/zero.” Many current argparse defaults are filled in before Application receives the request. Simply adding workspace settings would let parser defaults overwrite saved settings. Use an absent-value representation, plus explicit negative boolean options where needed, and resolve through the shared service.

### 3.4 Shared service and surfaces

Proposed service operations:

- settings_schema: field types, units, enums, bounds, defaults and applicability.
- settings_get: saved values, effective values, origins and revision.
- settings_update: complete validated batch, expected revision, one commit.
- settings_reset: explicit selected keys or all defaults, expected revision.
- settings_check: explicit capability validation of configured optional tools; distinguish found, unavailable and verified usable.

Illustrative CLI:

~~~text
archivist settings show --json
archivist settings set defaults.scan.backend filesystem
archivist settings set tools.everything.es_path "C:\Tools\Everything\es.exe"
archivist settings reset defaults.plan
archivist settings check everything
~~~

The GUI should show the same effective values and validation messages. Use a draft with Save/Cancel, a visible workspace label, units and an explanation of where each value came from. Do not probe tools on every keystroke.

Suggested page sections: Acquisition; Optional tools; Planning defaults; Build defaults; Resources; Appearance and workspace information. Do not bury evidence registration or approval operations inside Settings.

### 3.5 Current atomicity defect to fix first

Application's set_preferences handler validates and writes one key at a time. Store.set_setting commits each key. A request with a valid first field followed by an invalid field can therefore partially persist before reporting failure. This follows directly from [set_preferences](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L829) and [Store.set_setting](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py#L203).

**Observed reproduction, 2 December 2026 at 09:30:07 UTC (20:30:07 AEDT):** the shipped Application was imported from the pinned checkout without monkeypatches or source modifications. It operated on a new temporary workspace outside that checkout. After setting valid baseline values, one ordered update supplied a valid appearance followed by an invalid view.

| Observation | Actual value |
|---|---|
| Before the failing request | appearance = light; view = sources |
| Requested fields, in insertion order | appearance = dark; then view = invalid-review-view |
| Returned error | code VIEW; message Unknown view; empty detail object |
| Immediately after the error | appearance = dark; view = sources |
| After reopening through a new Application instance | appearance = dark; view = sources |
| Latest recorded operation | kind set_preferences; state FAILED; error VIEW |
| Atomic-failure expectation | Both original values would remain unchanged |
| Fixture cleanup | The owned temporary directory no longer existed after cleanup |

This confirms a **durable partial save despite an overall failed operation**, rather than only a static inference or an in-memory display discrepancy. It does not establish a browser-specific fault or general database corruption. The exercise used Python 3.12.16 and SQLite 3.53.1; it was not a performance benchmark. Exact inputs, before/after values, error, operation record, commit and cleanup outcome are retained in [preferences-partial-save-reproduction.json](preferences-partial-save-reproduction.json).

Validate the entire update before writing, then commit it atomically. An invalid second field must leave the first unchanged. Add a settings revision conflict check for two open tabs.

Preserve the GUI's serialized preference saves and workspace/read-generation guards. See [savePreferences](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L229).

## 4. CLI/GUI parity acceptance matrix

Every row should exercise the shared service directly, the actual CLI argument path and the shipped GUI handler. Native browser tests then establish rendering, keyboard, focus and dialog behavior; a minimal DOM harness alone does not do that.

| Case | CLI path | GUI path | Required equivalent result |
|---|---|---|---|
| Fresh Windows workspace; ES present | Scan with backend omitted | Open Scan and submit unchanged | Filesystem backend; no ES process or IPC query |
| Upgrade from v2.2 preferences | Load existing workspace, inspect defaults | Open Settings and Scan | Existing appearance/selection retained; no inferred Everything opt-in |
| Explicit one-job Everything | Scan with backend everything | Choose Everything for this scan | Explicit provider invocation; saved default unchanged |
| Saved Everything default | Settings set, then scan with backend omitted | Save default, then open Scan | Same effective backend and provenance; failure remains visible if tool unavailable |
| Configured ES path outside PATH | Settings set path; explicit check | Save path; Test connection | Same executable/instance; found versus usable remains distinct |
| Required ES unavailable | Explicit Everything scan | Submit equivalent dialog | Same error classification; no unrequested fallback |
| Auto backend selected explicitly | Explicit auto scan | Choose auto/fallback mode | Same actual backend, recorded fallback reason and hash-option constraints |
| Omitted versus explicit false | Saved hashing true, then omit or explicitly disable | Default checked, then explicitly uncheck | Omission inherits; explicit false wins; no truthiness bug |
| Explicit zero | Override allowed parity/threshold field with zero | Enter zero | Zero retained where valid; no accidental default substitution |
| Invalid multi-field update | Batch contains one valid and one invalid field | Save equivalent draft | No partial persistence; same field errors |
| Cross-field size error | minimum greater than target | Enter same size combination | Same validation; values not saved |
| Unknown setting/version | Import or update unsupported field/version | Load/import equivalent document | Explicit rejection or documented migration; no silent discard |
| Concurrent save | Update using stale revision | Save stale second tab | Conflict; newer settings preserved |
| Workspace changes during draft | Address old workspace/generation | Switch workspace before Save | Old draft cannot write to new workspace |
| Queued or reviewed job | Change defaults after submission/review | Save Settings while work exists | Previously resolved arguments and approval remain unchanged |
| Continue existing build | Resume after changing build defaults | Continue after saving defaults | Recorded preservation/parity honored; no replacement with new defaults |
| Missing requested codec | zstd plan with unavailable tool | Same plan/build review | Explicit error; no automatic codec substitution |
| Reset a section | Reset plan defaults | Reset Planning section | Same values/origins; unrelated sections unchanged |
| Cancel draft | No update call | Edit and Cancel/close | No settings mutation; reopening shows saved state |
| Structured output | Settings show JSON / proposed progress JSONL | Render same schema/effective values | Correct units and origins; progress separate from final result |

Also test double-click submission, keyboard-only Save/Cancel, fallback dialogs, narrow viewports and stale asynchronous responses against actual handlers. Operational settings updates must not bypass the foreground-work and workspace-generation protections already present.

## 5. Everything evidence and incremental-scan limitations

### 5.1 What a successful export proves

Everything import provenance states that index completeness is unknown. The live path rejects an export with zero eligible files, but a nonempty export does not establish that every current file was indexed. Imported EFU rows do not contain source inode/device/content hashes. See [import_efu](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L608) and [scan_everything](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L744).

Builds verify recorded members and read/hash their actual contents. They can detect many changed or absent recorded files. **Inference:** a new or unindexed file omitted from the observation cannot be discovered by verifying only the already recorded members. See [source_check](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L169), [source_consistency](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L217) and [build_package](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L532).

The GUI should present observation time, method, coverage basis, hash coverage and current availability separately. A query success indicator must not be labelled complete/fresh coverage.

The native Everything qualification script uses a disposable explicit folder index, waits for a sentinel, checks four files and an empty directory, builds, checks an unavailable instance and restores after removing the source/workspace. This does not establish arbitrary production service-index freshness, USN continuity or million-file physical performance. See [qualify_everything.py](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/scripts/qualify_everything.py).

### 5.2 Bounded incremental development path

First add “Rescan this source,” reusing registration but creating a new immutable observation. Show added, removed and changed paths without modifying old plans.

Metadata equality alone is not proof of content equality: same-size content can change while mtime is restored. Any changed-only hashing cache needs a defined trust policy, explicit provenance and identity/change checks.

Complete enumeration remains necessary to detect additions/deletions unless a platform adapter supplies a validated continuous change history. Journal reset/wrap/overflow, offline gaps, source replacement/rebind and unreadable portions must invalidate reuse or require a complete scan. A successful query or old content hash must not hide those boundaries.

Acceptance should include creation, deletion, rename, same-size changed content, restored timestamps, changed source identity, inaccessible subtree, interrupted scan and stale index. Old observation/plan fingerprints must remain unchanged in every case.

## 6. Efficiency findings and measured-work proposals

### 6.1 Repeated whole-observation queries during navigation

Every GUI tree navigation calls typesAndIssues again. The types backend groups all files by extension/class and performs a separate distinct-extension count. This means a directory click can trigger an expensive snapshot-wide query even though the observation is immutable. See [tree and typesAndIssues](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L392) and [Application._read types](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L412).

Proposed first change: load immutable summaries only when the observation changes, preserving stale-read protection. Later consider materialized summary rows if measured workload warrants them.

Acceptance: twenty directory navigations within a completed observation must not execute twenty whole-snapshot type aggregations. Observation/workspace changes and explicit refresh must still display the correct data.

### 6.2 EXPLAIN-only experiment

Method: exact committed SCHEMA loaded into a new, empty, in-memory SQLite database; Python 3.12.16, SQLite 3.53.1. No repository/database file was changed. A candidate index existed only in the experiment's memory database.

| Query | Observed current plan | Observed candidate plan |
|---|---|---|
| Members joined to nodes, ordered by n.id | Existing package_members covering index plus temporary B-tree for ordering | Ordering by equivalent join key m.node_id removes the temporary sort |
| Snapshot nodes ordered by id | node_scan index plus temporary B-tree for ordering | Candidate index on (snapshot_id,id) removes the temporary sort |

**These are not timings or a demonstrated end-to-end speedup.** Index choice may vary by SQLite version, statistics and distribution. The new index has insertion/storage cost. Compare realistic populated workloads and supported runtime versions before adopting it.

Affected code: [members query](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/application.py#L495), [planning.finalize](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L296), [InventoryBuilder.finish](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L288), [schema](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py#L13).

### 6.3 Ingestion and finalization

Filesystem enumeration already uses os.scandir and avoids one Python list of every file. That is a useful design to preserve. Remaining work includes individual duplicate checks/inserts, path lookups, a full reconciliation pass, portable-name collision sorting and a reverse pass of aggregates/digests.

Eligible files can resolve their path more than once during finalization. The pending-directory list can grow with a wide tree; the excluded-directory set can grow with exclusions. Bounded directory-path caches do not bound total process memory. Sources: [scan_filesystem](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L414), [InventoryBuilder](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L128), [Store.path](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py#L171).

Measure query count, rows touched, path-cache hit/miss behavior, temporary bytes, peak RSS and cancellation latency. Batch SQL only where uniqueness/conflict handling and failure semantics remain explicit; do not replace these checks with indiscriminate INSERT OR IGNORE.

### 6.4 Revisions and media allocation

Every plan revision copies all membership rows, then finalization revisits members and verifies coverage. Build validation also revalidates the plan. This is integrity-preserving O(N) work/storage per revision, but many small edits can become costly.

First batch several draft edits into one explicit revision and show meaningful finalization progress. Structural sharing or incremental digest validation requires a separately specified evidence model, not an opportunistic optimization. Sources: [_clone_plan and revise_plan](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L445), [finalize](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L296).

The allocator keeps package maps and checks candidate media in a placement loop. LTFS placement repeatedly sums selected object counts. A maintained per-medium count is a candidate to benchmark, with explicit tests that metadata closure and measured-versus-estimated behavior remain identical. See [allocate](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/planning.py#L635).

## 7. Progress, cancellation and resource budgets

| Existing control | Actual scope; do not overstate |
|---|---|
| Each directory path cache: 8,192 entries / 8 MiB accounted keys and values | Container overhead is extra; multiple caches may coexist; not an RSS ceiling |
| SQLite cache_size -8192 | Approximately 8 MiB nominal cache per connection; not a process memory limit |
| SQLite temp_store FILE | Temporary query data goes to files; there is no application-wide temporary-space quota |
| WAL and synchronous FULL | Required, verified durability behavior; must not be disabled for a performance benchmark |
| One queued-work worker; at most 16 queued/running tasks | Does not serialize every lightweight HTTP read |
| Approximately 100 retained tasks; 200 progress events each | Bounded retained history, but repeated summary polling can still transfer considerable history |
| zstd -T2 | Compression thread choice; not a global CPU/memory budget |
| Commit after every 2,000 added entries | Does not make all subsequent finalization work short or cancellable |

Sources: [PathCache](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/path_cache.py), [Store initialization](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/store.py#L90), [Tasks](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/web.py#L26), [Progress](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/progress.py), [encoded_writer](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/artifacts.py#L76).

### Cancellation gaps

No SQLite set_progress_handler was found in source. Checks between returned rows cannot interrupt a long sort/recursive query before SQLite returns control.

EFU import freezes through shutil.copyfile and hashes the copy without receiving Progress. A live ES acquisition retains the original export and then makes the frozen copy. The total export and diagnostic temporary file are not byte-capped; reading only 8 KiB of diagnostics afterward does not limit bytes written by the child. See [import_efu](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L608) and [scan_everything](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/inventory.py#L744).

Proposed work:

- Chunked copy/hash progress and cancellation during frozen export preparation.
- SQLite progress callbacks for cancellation, with correct translation of interruption and retention of primary errors.
- Explicit bounded diagnostic capture and export/temp-space policy.
- Cancellation tests at each stage, recording latency and partial-state recovery.

### Progress clarity

During filesystem hashing, cancellation is checked inside the read loop, but visible scan-entry progress waits for the file to finish. Add a nested current-file byte counter while preserving the overall entries counter.

The GUI currently says “no new I/O progress” after ten seconds even when a phase is CPU/SQLite work. Use phase-aware wording or “no reported progress,” and distinguish service heartbeat from substantive progress. See [progressText](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/source/static/app.js#L1098).

An optional versioned JSONL progress stream on stderr would support automation without contaminating final JSON on stdout. Unknown totals/ETA should remain unknown, terminal timing must stay frozen and callback failures must not turn a safe operation into a corrupted result.

Consider on-demand event detail or a since-cursor for task history instead of transferring every retained event on each poll. Preserve session/workspace safeguards and never retry an ambiguous mutation automatically.

## 8. Performance acceptance and qualification scope

Use the existing provenance-aware benchmark harness before and after each targeted optimization. It contains a real-files fixture and synthetic EFU/broad/deep workloads. Its million-entry EFU case is metadata import, not a million-file physical enumeration, content-hashing benchmark, live production Everything workload or tape throughput result. See [benchmark_v2.py](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/scripts/benchmark_v2.py).

| Workload | Evidence to collect | Correctness gate |
|---|---|---|
| Repeated tree navigation on a large immutable observation | Aggregate query count, response latency, bytes transferred | Same rows/summaries; no stale-scan response rendered |
| Physical small-file tree and wide/deep directories | Enumeration/finalization time, CPU, RSS, query count, temporary and WAL growth | Same eligible/excluded counts, digests, collisions and issues |
| Large EFU preparation/import | Export/copy/hash/parse durations, temporary space, cancellation latency | Frozen evidence digest stable; no false complete state |
| Large plan finalization and small manual revision | Member reads, query plans, time, workspace growth | Same exact-once coverage and deterministic identities |
| Allocation across many packages/media | Candidate checks, object-count work, latency | Same capacity accounting and metadata closure |
| One large file hashed during scan | Current-file byte updates, heartbeat, cancellation latency | Complete hash only on success; no stale ETA or false freeze |
| Settings concurrent with queued/reviewed work | Effective settings and revision recorded in job/review | No retroactive job mutation or stale-workspace write |

Use fixed fixtures and repeated measurements, disclose warm/cold-cache conditions and source commit, and record unsupported native boundaries. Set quantitative regression thresholds only after establishing a repeatable baseline on declared hardware/runtime. No universal throughput or all-filesystem guarantee follows from these fixtures.

## 9. Frontend and screenshot tutorial gaps

The committed source contains 63 shipped-handler checks and four loader/capability checks. The browser harness exercises actual server/workflow behavior and captures plan light/dark/mobile and staging-reconnection-review screenshots. These are useful validation artifacts, but they are not a complete sequential operator tutorial. Sources: [gui_state.test.cjs](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/tests/gui_state.test.cjs), [browser_capabilities.test.cjs](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/tests/browser_capabilities.test.cjs), [check_gui.py](https://github.com/Julesc013/archivist/blob/e2bfb243bd53928c5bed6ad0da1f34eb9d2007a6/scripts/check_gui.py).

An operator walkthrough should use the actual released UI and a named disposable scenario:

1. Inspect a source path and understand the reported filesystem boundary.
2. Scan each source and read coverage/exclusions/errors.
3. Combine observations into a plan; inspect reasons and codec estimates.
4. Review and build packages for the currently connected source.
5. Recognize a partial staging set.
6. Explicitly reconnect a moved/remounted set, then Continue with another source.
7. Fit measured artifacts to media and carry the exact selection into copy review.
8. Verify the replica.
9. Restore selected content and understand metadata-loss reporting.

Each frame needs version, scenario, action, expected result and any limitation. A proposed Settings screen must not be presented as a shipped v2.2 screen. Browser images cannot establish physical tape, drive, mount or filesystem qualification beyond the actual exercised environment.

## 10. Suggested implementation order

1. Specify the shared settings contract, atomic update behavior, default resolver and upgrade behavior.
2. Implement filesystem default, explicit Everything opt-in and CLI/GUI parity tests.
3. Add Settings UI/commands and diagnostic discovery through the shared service, preserving existing async/workspace guards.
4. Remove repeated immutable-summary queries; benchmark the two SQL sort candidates.
5. Add progress/cancellation improvements and bounded export diagnostic/temp-space handling.
6. Add source-aware rescans and observation comparison; retain immutable prior evidence.
7. Profile larger revision/allocation/scanner workloads before considering data-model changes or OS-journal incremental adapters.
8. Update screenshots and walkthroughs from the implemented UI; run native/browser qualification on the exact candidate commit.

No product implementation or release is claimed by this report. The executed evidence consists of the declared in-memory query-plan experiments and the controlled preference-update reproduction; this audit did not execute a fresh full suite, native browser or physical-hardware qualification run.

