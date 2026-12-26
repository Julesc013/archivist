# Changelog

Changes to Archivist are recorded here by product version. Archive format,
workspace schema and operation-contract versions are separate. Release evidence
and actual test environments are recorded in [docs/validation](docs/validation/README.md).

## [Unreleased]

Archivist 3.0 is in alpha. The next release target is Beta 1. Use disposable data for development builds.

### 3.0 development

- Estimate default workspace startup space from the current SQLite schema
  and filesystem. Reopening avoids a second schema probe.
- Check source and snapshot identity before recording a completed filesystem
  scan. Compare deep observations with two child cursors and identify
  incomplete coverage even on an empty page.
- Read generated ZIP64 and non-solid 7z packages without retaining a Python
  object for every entry. The packaged reader still checks each file.

- Report a missing optional decoder with the affected package ID during
  restore review. Keep unchecked copies out of readback totals and
  staging retirement.
- Review partial builds using the requested packages and their directory
  records. Stream plan keys during catalogue publication. Check cancellation
  during database validation and device detachment when importing AP2.

- Keep longer queues on disk. The live status window no longer limits the
  number of pending jobs. Read arguments when claiming work and cancel
  pending jobs across the entire queue on a clean shutdown.

- Check the displayed job generation on pause, cancel and retry. A delayed
  control cannot stop a later attempt. [CLI controls](docs/guides/durable-jobs.md#pause-cancel-restart-and-retry)
  accept the same checks.

- Choose complete compression trials by available memory, member names,
  headers and read allowance. Recheck the approved selection before opening
  files. Rank earlier measurements by bytes and member counts numerically.

- Keep unconfirmed desktop requests across reload and show them in pages.
  Pending receipts no longer block unrelated jobs at 64 entries. A repeat
  requires a decision for every matching unresolved request.

- Allow more than 32 outer directory levels in plans. Check the actual
  paths, including temporary names, against known stage and disk limits.
  Both depth settings use the inventory path bound.

- [Move a folder with exceptions](docs/guides/quickstart.md#move-files-and-folders-between-planned-archives).
  Review what will move and what stays in its original package while offline.
- Share long path prefixes in the optional offline index. Read existing
  revision 2 caches and update them on the next successful verification.
- Bind package locations to the archive that passed readback. Reject damaged
  parity when recording verified locations. Intact files remain recoverable.
  Recheck the archive before publishing a standalone restore and finish the
  report without reopening the medium.

- Recheck the approved catalogue and checksum list after the restore storage
  probe. Stop a changed set before accepting packages from its mount point.
- [Find archived files offline](docs/guides/archive-fleet.md#keep-an-external-archive-catalogue)
  by path, type, size, date and recorded digest. Review the last location and
  sealed package size, then carry a selection into collection recovery.
- Suggest the next missing package during [collection recovery](docs/guides/collection-recovery.md).
  Keep the same verified session across media in any order and distinguish
  a restored selection from the full collection.
- Store offline package records in indexed rows. Remove the 64 MiB combined
  catalogue evidence limit and preserve earlier adopted history. Back up
  [older workspaces](docs/guides/migration.md) before migration.
- Resolve partially specified package sizes against the offline inventory
  in the direct planner as well as in application and CLI reviews.

- [Restore individual files and subtrees](docs/guides/quickstart.md) from a
  single set or across media. Repeat `--member` or add paths from search.
  Approve the exact selection, retain it on resume and check complete packages.
- Size staging control files from the plan and medium. Checkpoint the recovery
  catalogue at increasing package counts, revalidate unsealed packages on
  resume and check the catalogue after the last progress notification.
- Share repeated directory dependencies by source in large
  [recovery catalogues](docs/specs/03-bundle-format.md#directory-metadata-for-large-plans).
  Keep missing package ranges compact when media are offline.

- Page [large recovery catalogues](docs/guides/resources.md#large-recovery-catalogues)
  automatically. Check every receipt and recheck the bytes of each page on
  reuse. Allocate paged controls per selected destination. Keep the earlier
  sealed generation recoverable if publication is interrupted.
- Count native metadata during restore path review and release the receipt
  for each completed manifest.

- [Automatic resource use](docs/guides/resources.md) sizes queues, caches,
  scans, measurements and AP2 saves. Reopened projects can grow beyond the
  old image limit. Long amendment chains replay one result at a time.
- Estimate [restore space](docs/guides/resources.md#restore-space) from the
  selected files and target volume. Include native metadata, directory
  entries and collection session costs. Recheck after the storage probe.
- Check large recovery kits without rebuilding the filename set for each
  checksum. Decode the same bytes that passed verification. Stream control
  copies and checksum lists during publication.
- Share pending AP2 RAM and storage claims among transfers within a process
  and, where supported, between Linux processes for the same user.
  Reclaim owned drafts after handled errors. Retain verified backups, old
  attempts and unrelated files. Schema 10 upgrades avoid a table rebuild.
- Keep directory totals, duplicate savings, destination capacities and
  reserves exact beyond signed 64-bit sums. Each reader still enforces
  its own object and metadata limits.
- Check the retained recovery reader during review before extending a
  partial set. Recognise an explicit command interface even when a reader
  advertises additional optional capabilities.
- New plans use inventory costs. Replace the old `plan --media` shortcut with
  optional minimum, target and maximum sizes. Existing plans retain their
  decisions. Allocation still accepts media descriptions.
- Restore totals can span multiple large objects. The current recovery
  helper can represent large partial plans. Older helpers remain sealed.
- Scale Zstandard workers with input size, CPU and available memory.
  Use the synchronous encoder for small streams or limited memory.
- Enter exact capacity in decimal GB for a fit calculation. The desktop
  no longer assumes a 6 TB cartridge or stops after 50 media. Large results
  appear in pages. Actual writes still check the selected destination.
- Save editable projects as [AP2](docs/plans/3.0/AP2.md) (`.ap2`) from
  schema 10. Write `AP2/12` and read `AP2/11`, `AP2/10`, `AP2Workspace/10` and earlier
  `.ap20` copies. Older alphas need a current reader for new saves.
  Suggest a new path beside the workspace. Existing archive and restore
  formats stay unchanged.
- Check the project and both compressed inventory reports before publishing.
  Show scratch needs for a disk workspace or retained RAM project.
  Include reusable pages in the disk estimate. Keep previous copies intact.
- Speed up [offline recovery](docs/plans/3.0/AP2.md#cost-of-an-edit-and-a-save)
  by reading ordered ownership directly after checking the base scan. Reuse
  exact path bytes within a bounded temporary cache. Keep the SQL fallback.
- Split new ZIP and 7z proposals before names or member counts exceed
  reader limits. Spread large partial samples over more regions without
  increasing the read budget. [See the accuracy and resource trade-offs](docs/validation/3.0-alpha-ap2.md).
- Stream Everything exports directly into the inventory. Retain the digest
  of the original listing and refuse completion if the file changes.
- Discard late catalogue lookups after another selection, navigation or Escape.
- Keep space reserved for interrupted packages when staging only part of
  the same plan. Show outstanding claims on the placement preview. Retry
  pinned sets with a single allowance for each output.
- Start CLI job controls without waiting for checkout version discovery or
  loading the planner. Keep the same workspace review, shared job arguments
  and durable stop request. Version output still identifies the build.
- Show how many partial files a collection restore retained and how much
  data they contain. Report incomplete counts and keep them separate from
  additional space needed for the recovery.
- Inspect, split, merge, move, lock and compare groups from **Edit on Plan**
  while the project stays in memory. Measure compression through the same
  reviewed controls as disk plans. Reopen checked measurements and edits
  from local job history with the source disconnected.
- Estimate ZIP Store and 7z Copy from recorded names and sizes. Account for
  repeated windows and matching PAX records in partial measurements.
  Keep the full space allowance even when the forecast is smaller.
- Review optional temporary decoded storage for archive conversion. The
  default uses none. Confirm the limit and location before allowing it.
- Reclaim owned unpublished workspace copies after handled failures. Keep
  uncertain contents untouched. Check local recovery before and after a
  job receipt commit on full storage.
- Classify job controls, preferences and local record changes alongside
  reviewed actions. Keep the full reconciliation report available and
  store a compact decision in the event log.

- Start in one scan form. Keep the workspace default, choose temporary
  memory when useful and request a folder summary from a recorded scan.
  Use the same archive controls and offline forecast with either store.
- Continue on disk from a temporary project without a rescan or separate
  export. The source stays unbound until reviewed. Portable project copies
  still use `.ap20` and the current workspace schema.
- Check a selected package offline with **Estimate size** or
  `estimates PLAN --package ID`. CLI `sample` now defaults to the planned
  setting like the desktop. It can read more files within the same cap.
  Use `--compare` for the previous multi-codec comparison.

- Share repeated scan diagnostics in RAM, disk and compressed projects.
  Upgrade to schema 10 with a checked backup and preserve every occurrence.
- Use smaller file identity fields and indexes in new projects. Clear
  discarded draft records in private RAM before compressing project copies.
- Forecast ordinary TAR file and directory archives separately, with end
  records, block rounding and long names. Keep space checks conservative.
- Preview both archive size preferences, offer native tape size presets and
  keep the absolute maximum separate from flexibility.
- Start desktop measurements with the planned recipe. Budget empty archive
  entries separately from source reads. Show drive compression examples
  without changing native capacity or staging allowances.

- Split a saved group at a file boundary, merge compatible groups and lock
  groups against bulk changes. Desktop and CLI reviews use the same revisions.
- Combine sealed partial builds from compatible plan revisions. Check ordered
  coverage before opening payloads and retain each input in the new receipts.
- Add an automatic measurement of the planned setting with an explicit read
  limit. Prefer complete evidence for that recipe, shrink the offline cache
  and compare trial decodes in bounded chunks. Hash project saves as they stream.
- Reproduce archive order for nearly complete compressed TAR samples. Show
  exact read counts, clear the prior result on confirmation and keep partial
  measurements separate from complete evidence.
- Fix a Linux enumeration gap on long paths when crossing mounts is allowed.
  [Editing, memory and standalone recovery trials](docs/validation/3.0-alpha-group-editing.md).

- Save a checked copy while keeping the plan open in RAM. Reopen that copy and reproduce up to 64 later changes from local jobs without the source drive. Keep a finished scan available when the first export fails.
- Resolve relative paths before reviewing exports and imports. A queued operation keeps the reviewed target when it starts from another folder.
- Protect unsaved work when leaving the interactive shell. When the job database fills, keep the RAM proposal open and show which saves have confirmed recovery records.
- Measure up to 768 entries including up to 512 nonempty files within the selected read limit and optionally compare one other setting. Keep the ordinary 48-file comparison as the CLI default. Show a suitable read limit, clear corrected errors and compare framed lengths on a narrow screen.
- Keep large Zstandard trials moving while checking for cancellation. A slow codec can now finish reading its input across several progress checks.
- Review interrupted staging with its original package selection when write evidence changes. Identify the changed folder, parent, storage or allocation pool when a reconnect stops.
- Resume a checked ordinary disk copy after a pause, cancellation or service loss. Show the job, destination and reusable byte count in the recovery dialog. Keep abandoned writes outside the final replica and count only verified bytes towards fit.

- Show the disk workspace, RAM save state and service connection across desktop views. Use one scan form for storage preferences and request folder summaries separately. Open a saved copy through a reviewed import.
- Protect unsaved RAM projects from normal desktop shutdown, including requests from another tab. Flag superseded previews and preserve newer drafts when earlier plans finish.
- Follow copy progress and live job state without replacing the evidence being read. Keep pause and cancellation within reach in narrow windows. Label lost contact separately from confirmed shutdown and suspend stale RAM actions until reconnection.

- Save a RAM project through approved scratch when the initial image allocation fails. Keep strict memory-only saves in RAM and let the operator retry a retained project after a refusal.
- Accept the actual depth, memory and checkbox values during desktop review of compressed summaries and RAM project saves. Keep retained-session actions in the current process when showing command details.

- Continue filling compatible small groups across nested folders when target flexibility is explicit. Keep a viable final group when another join would strand it.
- Keep an optional RAM project open in the desktop or shell. Replan offline, save all proposals or a compressed depth summary later and discard with a current proposal ID.
- Plan once in private SQLite memory with bounded database pages and an optional compressed project save. Check decoded workspace exports before publication and require source rebinding after import.
- Survey live folders without a workspace or reduce a saved scan offline. Choose totals, a listing depth or all names, optionally skip file mix counters and export checked gzip summaries.
- Allow grouping at a preferred depth with an optional target tolerance. Keep hard maxima in force, display oversize advice and make stored mix totals optional.

- Identify development builds by Git revision in the CLI, desktop, portable distributions, private installation and Python packages. Keep alpha builds out of publication. The existing archive and workspace formats are unchanged.

- Add schema 9 ownership bitmaps for fragmented drafts, preserve range-only plans and verify migration, checksum evidence and shared ownership on reopening.
- Write and independently restore non-solid 7z Copy and LZMA2 beside TAR and ZIP. Read the tested external 7-Zip directory and encoded-header variants with explicit bounds.
- Regroup or re-encode ordinary files with `build --from-archive` or the Stage form. Move subtrees, split a package or combine verified partial sets from the same plan. Reuse readers for sequential merges. Limit live decoders to four and account for the extra receipt bytes. Show repeated reads before approval. Record contributing receipt and payload digests and preserve independent recovery.
- Reuse fully covered samples in one framed trial per setting. Include actual TAR order and headers, plus real member names and empty entries for ZIP and non-solid 7z.
- Estimate recurring data from the same sampled bytes. Compare verified output with the projection before calibration and show signed differences in both clients.

- Forecast each recipe from the recorded file mix, reviewed sample or verified package evidence. Display the full plan projection, the separate budget and the cost of losing estimated savings on unread bytes.
- Sample up to 48 files across types and sizes. Use disjoint reads across methods, test PAX framing for small files and account for ZIP boundaries and distant gzip members. Keep settings changes explicit.
- Seek across ownership ranges to display late member pages, coalesce edited runs and share large-package population summaries across revisions.
- Add optional private installation, validation, runtime diagnosis, upgrades, rollback, matching-kit repair and uninstall. Exercise the manager from both portable distributions and the Python source distribution.
- Support parallel local module tests with per-case reconciliation and a single combined report.

- Default new plans to PAX TAR with Zstandard level 3. Set one archive, selected groups or every page to a chosen method or level. Keyboard sliders include zero for uncompressed output. Preserve existing plan decisions.
- Move individual files and complete recorded subtrees between archives in the same observation. Keep restore paths, empty directories and previous revisions.
- Add bzip2 and XZ, ordinary GNU TAR and USTAR output, header-specific validation and independent recovery. Read compressed TAR in Archive Library without an expanded spool.
- Review a bounded original sample offline. Compare an optional trial on the same bytes and open a measured setting for a separate revision. Account for TAR wrapper expansion in placement, retained staging and parity estimates.

- Store proven consecutive assignments in bounded ranges. Upgrade to schema 8 with a checked backup. Preserve existing membership and display estimated control space at three fragmentation levels.
- Review per-source reads and compare staged hashes with current regular files from the CLI or desktop. Save partial results and continue explicitly after an interruption.
- Build mixed PAX and ZIP Store or Deflate plans using ordinary file metadata. Validate the format, method, lengths, digests and metadata in the independent reader. Keep directory metadata in PAX. The optional ZIP feature requires the updated helper.

- Reduce inventory and plan storage with integer observation and ownership keys, binary scan hashes, a shared name index and an eligible-directory index. These schema 7 changes retain existing archive digests through the schema 8 upgrade.
- Use one ordered membership reader for measurement, staging and handoff. Choose an optional preferred grouping depth separately from outer folders. Inspect relative staging paths in Plan and `packages`. Recalibrate fresh-workspace forecasts for the compact layout.

- Default to caching suffixes while leaving early hashing and leaf fingerprint caching off. Itemise workspace estimates from measured component and suffix totals where available. Show source passes, evidence timing and extra hash cost in both interfaces.
- Reject missing promised or malformed supplied scan digests before streaming the affected file. Ignore invalid content evidence for equality claims. Record a matched million-file comparison and transfer trials with source-independent verification.

- Count folder name bytes as each inventory is built. Estimate workspace growth from both file and folder names and report the observed misses in the earlier scenarios.

- Show the changed defaults before writing workspace settings. Bind both saves and resets to the reviewed revision, workspace, values and scope. Declining leaves saved settings unchanged.

- Estimate ordinary TAR and ZIP checking and data-only recovery from [entry and payload trials](docs/validation/3.0-beta.1-index-options.md#ordinary-tar-and-zip). Include review and readback, apply reader ceilings and account for listing memory.

- Review a source relocation or Everything listing import before saving it. Reject stale source identities and changed listing metadata. Hash the frozen export during its one input pass.

- [Choose scan evidence](docs/guides/scan-options.md) independently. Skip duplicate metadata by default, estimate resource use without a preliminary walk and compare elapsed time and catalogue growth after running. Keep acquisition issues visible during slow or failed file-type reports.

- Inspect unwrapped TAR or ZIP in Archive library or with `archive open`. Review changes from the previous plan by cursor. Keep browser IDs and storage totals exact above the safe integer range.
- Use less space for new membership tables. Existing workspaces retain their physical layout. Set a free-space threshold for scans and new plans. Report sampled catalogue growth and preserve original failures during low-space cleanup.
- Bound path checks and store relative scan queue names. Recover ordinary single-set long paths on compatible Linux filesystems with retained output readback. See [the evidence and remaining limits](docs/validation/3.0-beta.1-boundaries.md).

- Open the live workflow from a dark sidebar or its narrow-window drawer. Switch theme without saving a workspace change. Inspect staged sets, copies and the offline catalogue in **Archive library**.
- Use the numeric loopback address on desktop launch. Check the reviewed content of ordinary TAR and ZIP selections again before restore publication. Compare Windows path and handle timestamps within their own APIs.
- Move control storage to [schema 5](docs/specs/13-workspace-evolution.md). Reuse immutable package membership on encoding changes and undo. Validate and copy only affected groups on a move or merge.
- Bound reconciliation sorts, preserve long discovered names and reject output beyond the reader's namespaced path limit. Account for reader entry counts during grouping, editing and build. Accumulate LTFS fit costs per medium.

- Scan, plan, stage, copy and recover from a task-oriented work area. Inspect measured and estimated sizes with labelled storage bars, review the command before saving a scan or plan and retry a failed scan without selecting stale data. A local folder dialog is available with Tk.
- Fast metadata scans report observed counts and logical bytes. Guard numeric ranges, report out-of-range dates, and use checked directory handles on eligible Linux scans. Status and stop commands avoid loading archive writers.
- New workspaces default to plain PAX TAR. Automatically group compatible small folders and root files towards the target, then place a fitting remainder under the maximum. Preserve original paths, historical revisions and separate directory metadata.
- Keep the AP20 reader and verified copy contract. The development interface and [local results](docs/validation/workshop-development.md) do not qualify a new release. Published package versions have not changed.

## [2.5.0-rc.1] — 2026-12-14

Compatible candidate for portable planning and a less interruptive archival workbench. Existing AP20 formats, workspace schemas and recovery readers are retained. This is a prerelease, not a replacement for the latest stable download.

### Added

- Reviewed local operation-file export and bounded `invoke --intent-file`; fresh authority is required on execution.
- Complete portable plan handoff with streamed member/metadata closure, recorded exclusions, protected-source designations and explicit receiving-host reconciliation; new local plan and optional ready build file.
- Persistent long-running task pages, in-tab suspended drafts, Back to edit with fresh review, an archive-revision coverage overview and Media view.
- Sealed object checksum export and independent ordinary-disk copy runbook.
- Nine ordered native Windows/Linux/macOS portable-plan qualification cells, retaining Windows-to-Linux and all previous gates; exact changed-content, changed-membership and offline-source refusals, plus a numbered release-candidate channel.

### Fixed

- Interactive CLI prompts and reviews no longer contaminate machine JSON stdout.
- Initial source-media policy is persisted before database initialization; redacted build-approval component digests help diagnose identity drift without weakening refusal.
- Newly generated script-free catalogue/review layouts wrap long paths, checksums and commands.
- Narrow task reviews retain reachable confirmation; failed preflight and stale approval keep the current choices visible, state the actual refusal and require fresh review.
- Tutorial captures show the live scrolled application viewport rather than obscured nested panels.
- Keep operation details beside retained task inputs; invalidate stale commands immediately on edit. Keep package encoding/sampling, snapshot/build evidence, calibration, transport and device observations, replica history, diagnostic and import outcomes with their owners. Activity opens durable Jobs without dropping a draft.
- Compact narrow task navigation while keeping confirmation reachable; qualify ten rendered viewports and the actual GUI-to-CLI handoff and independent recovery path.
- Correct brittle provisioning tests to exercise the production helper; require fast preflight before the expensive native matrix.
- Keep long selected plan identifiers inside narrow Plan and Archive controls on WebKit. Preserve keyboard access and local scrolling of dense evidence tables.
- Record bounded retries for a transient macOS fixture creation error only when the owned image is absent and unattached.
- Read back the published tag, channel and eight downloads in a separate job, verify the original manifest hash and repeat isolated installation and recovery.

### Qualification boundaries

- Portable receiving reconciliation currently supports unchanged logical-files membership and explicit metadata/evidence differences; changed membership, unavailable sources and cross-driver extended profiles require separate supported work.
- Whole-media protection, actual client hardware and physical tape qualification remain separate observations; no physical readiness claim is made.
- This version remains a candidate until same-run required qualification succeeds. See the [candidate ledger](docs/validation/2.5.0-rc.1-development.md).

## [2.4.4] — 2026-12-10

Fix unreadable dark-mode startup and make the scan → plan → staging → copy → recovery workflow navigable, with responsive controls, clearer approvals and readable job/progress evidence.

### Fixed

- Apply one coherent theme to the startup panel, forms, dialogs, active and disabled controls, placeholders, error messages and focus indicators; choose appearance before opening a workspace.
- Make workspace location, read-only review and explicit approval distinct actionable steps; display storage scope and explicitly protected originals, retain exact evidence, and never retry uncertain writes.
- Keep primary actions reachable in narrow and short windows: responsive navigation, non-overlapping activity/status areas, scrollable tables and independent dialog content with visible confirmation controls.
- Show useful empty-state actions and recorded source readiness, accessible archive build/copy/recovery entry points, visible staging verification results, readable field guidance and distinct unknown/error/partial states.
- Use concise interactive workspace reviews with an optional exact record, retain JSON/JSONL and current approval semantics, reuse the approved workspace when launching the GUI from the interactive CLI, and carry explicit launch-time source-media designations into the browser review.
- Print complete progress phases, measured versus unknown totals, and explicit active-step progress without implying that a job or media batch is complete.
- Generate concise summary-first GitHub release notes without repeated headings/download lists or fixed-width prose wrapping; upload assets with consistent display labels and unchanged filenames/checksums.

### Validation and limits

- Add measured text contrast and viewport/confirmation checks before workspace opening, and an actual dark-mode first-use scan/build/copy/restore with byte and empty-directory comparisons. Require the new evidence for all native/fallback Linux browser runs and native Windows/macOS Chromium smoke tests.
- Retain the existing exact-source qualification, archive format, standalone-reader and storage safety contracts. Actual workshop mounts, LTFS and raw tape hardware remain separate qualification requirements; no new cartridge generation is certified.
- See the [first-use usability plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.4/usability-2.4.4.md) and [workshop procedure](docs/guides/workshop-first-archive.md).

## [2.4.3] — 2026-12-07

Finite stabilization of the existing Archivist 2.x workflow. AP20, workspace
schema, standalone-reader interfaces and supported runtime floors are retained.
Exact published release evidence and physical pilot evidence are separate.

### Fixed

- Require an unchanged positive control and explicit intended assertion outcomes
  in the bounded qualification report; unrelated errors and assertions fail
  closed. Report format /2 and release admission share the same classification.
- Pin active jobs outside the current history page, retain focused controls,
  keep pagination accurate, and refresh durable job IDs without replaying work.
- Distinguish missing measurements from zero and display known/unknown active
  byte totals with exact counts in detail. Label uncompressed TAR explicitly.

### Validation and operations

- Add a complete multi-source selection/staging/copy/readback and isolated
  sealed-reader test, including an offline excluded original, modeled distinct
  staging capacity domains, byte digests, empty directories and Unicode names.
- Retain and rerun existing software qualification; see
  [the development ledger](docs/validation/2.4.3-development.md) for local
  observations and [the release evidence index](docs/validation/README.md)
  for the exact distribution gates. No physical tape or actual client is
  qualified by temporary files, software models or CI images.
- Add [the protected workshop procedure](docs/guides/workshop-first-archive.md)
  for FAT32/exFAT/NTFS sources, ext4/Btrfs staging, experimental mounted LTFS
  and experimental raw tape; no generic cartridge generation is certified.

### Documentation

- Add the [compatible 2.x delivery plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.4/compatible-2x-delivery-plan.md),
  24 open implementation packages and a disposition for all 69 earlier parent tasks.
  Continue V2 with finite 2.4.3 stabilization and focused compatible 2.5.0
  file-execution/portable-handoff features; further patches follow actual findings.
- Defer the breaking [3.0 design](docs/plans/3.0/README.md) while retaining its
  source/format/interface proposals, inventories and historical requirements.
  Supersede the earlier final-2.4.3/default-skip-2.5 sequence. Reassess the prior
  zero-retained-data premise after actual 2.x use and retain independent recovery.
- Reconcile instructions, roadmap, active backlog, decisions and document indexes.
  Mark proposed commands, implementation, qualification and physical pilot claims
  separately. The original scope decision changed no runtime; this patch implements the maintenance subset.
- Retain the earlier compatibility-guide WAL and architecture schema corrections;
  they describe existing behavior and do not change journaling or migrate data.
- Replace release-specific README and startup text with a concise permanent
  project landing page, task-oriented documentation index, tested CLI walkthrough
  and GUI quickstart, retaining historical release changes in this changelog.
- Reconcile the architecture/module map, workspace schema and native metadata
  feature negotiation, and distinguish completed release gates from open work.
- Record the published v2.4.2 receipt, downloadable asset checks and fresh local
  software checks in [the qualification record](docs/validation/v2.4.2.md).
  These documentation-only follow-ups do not change the published tag,
  distributions, application behavior or archive formats.

## [2.4.2] — 2026-12-05

Focus: shared operation explanations, complete copied intent, explicit source-media
protection and repaired native/browser qualification. The exact published receipt
identifies the qualified commit, environments, skips and artifact hashes (see
[the published qualification](docs/validation/v2.4.2.md)). This entry describes
implementation; it does not promote an earlier checkpoint to release evidence. Archive formats, workspace schema and existing sealed readers
retain their interfaces.

### Added

- **Operation details** for registered actions and lifecycle surfaces, served by
  the same passive backend for CLI and GUI. It explains full effective inputs,
  parameter origins, storage roles/relationships, effects, conditional procedure,
  native recipes, approval requirements and completion evidence without new
  operational I/O, preflight, job submission or authority.
- `explain` and guarded `invoke` CLI adapters. Copyable intents bind version,
  host, workspace, complete selection, effective settings and source-protection
  context. Supported paths are frozen lexically; explicit false/zero values
  survive. POSIX quoting and Windows PowerShell JSON transport preserve arguments.
  Incomplete/unsafe/unobserved scope disables executable copying, and invocation
  still obtains current ordinary approval.
- Exact local command copying plus separately redacted Markdown and JSON review
  copies, keyboard/focus handling, selectable clipboard fallback, stale-response
  rejection and narrow/zoom layout evidence. Commands omit approval values and
  automatic `--yes`; native recipe fragments remain non-runnable.
- Explicit source-media assignments before workspace creation or through reviewed
  revisioned policy updates. Every writable role retains observed volume/backing
  exclusions; required unknown separation refuses. A durable presence marker
  prevents interrupted/missing policy storage from silently dropping protection.
  Existing workspaces retain folder protection until additional assignments are
  explicitly made.
- Bounded observed execution milestones and native launches in job outcomes,
  with incomplete/omitted/error evidence retained. Private paths remain local;
  support diagnostics exclude native argument arrays and execution traces.
- Three native source-corpus producers and three independent restore consumers,
  with thirty policy/scenario cells and retained corpus hashes. A deterministic
  128-case input campaign and seven critical guard mutations are release gates,
  alongside the existing native, browser, filesystem, scaling and package checks.

### Corrected

- Generated recovery commands now share one capability-aware builder. Current
  readers receive explicit scratch arguments, historical trusted readers keep
  their original interfaces, and unknown/incomplete descriptions cannot claim a
  runnable command. Helper discovery never executes supplied archive code.
- macOS source-media inspection reads the actual `WholeDisk` plist field and
  validates physical-store identity. Release evidence accepts only verified
  standard macOS root aliases while retaining arbitrary-link refusals.
- Cross-host incompatibility qualification accepts the real reader's bounded
  write-review prelude followed by its precise refusal; unrelated failures,
  contradictory success output and partial publication remain failures.
- Copied explicit health-device paths retain their target across working-directory
  changes, including parent/trailing components; ambiguous device tokens stay
  visible but non-copyable. Windows device and UNC-root classification is
  consistent across supported Python versions, with incomplete and drive-relative
  namespace spellings remaining non-copyable. Nested transport outputs,
  protected roots and batch/staging references appear in storage relationships.
  Staging inspection, settings reads and Everything readiness timeouts now match
  their actual adapters.
- Reviewed GUI retry drains pending preference writes before starting a new
  attempt, retains accepted job identity across status polling, and keeps pause
  and cancellation independent. Lost/ambiguous retry responses defer autosave
  until confirmed workspace reconnect without automatically replaying work.
  Reconnect browser checks assert initial focus
  before deliberately opening lower evidence disclosures.
- Archive refresh retains unchanged replica controls so a pending native click
  still reaches its verification dialog. Changed records or action bindings are
  rebuilt, removed rows are discarded and workspace changes invalidate the cache.
- Qualification diagnostics use a managed sampling thread and synchronous
  all-thread stack dumps, replacing the native asynchronous timer implicated in
  diagnostic-child crashes. Sampling covers the whole active case, including
  result formatting, subtests and cleanup; the thread is joined between cases.
  Surfaced diagnostic errors remain errors alongside the original outcomes.
  Sampling requires interpreter progress; external timeouts still bound hangs.
  The test runner rejects intervals above the platform wait limit before running
  the suite. Previously, an oversized interval could mark a passing test as an error.

### Qualification and limits

Release preparation binds clean exact source, all required current reports,
original corpus bytes, the offline screenshot tutorial and checksummed assets.
Intel macOS gets scheduling headroom after a measured 58.63-minute core suite;
the 120-second stall-report interval and every assertion remain. The
[development ledger](docs/validation/2.4.2-development.md) retains the interrupted
candidate's failures and subsequent repairs.

The policy is an application guard, not an OS/hardware write blocker. Hidden or
unsupported storage topology remains unknown. Physical HBA/drive/cartridge,
independent-drive and Windows client-laptop qualification are NOT_PERFORMED;
Windows Server CI and file-backed LTFS cannot substitute for them. Native tape
remains experimental Linux support. No missing filesystem driver, autonomous
scheduler, encryption, robotic library or permanent media grant is added.

## [2.4.1] — 2026-12-04

Focus: explicit storage write authority, including control workspaces and
independent readers. This patch deliberately tightens permissive automation
paths: current workspace/operation approval and explicitly assigned scratch are
required where described below. Existing archive formats, original sealed
readers and the published 2.4.0 assets are retained. Qualification is tied to the
exact release receipt; the [patch ledger](docs/validation/2.4.1-development.md)
separates interim observations from required native and physical evidence.

### Changed

- GUI startup and workspace review create no control database or job journal.
  The operator reviews the chosen local path and storage identity before opening
  it. Editing the path invalidates the review. CLI/API construction likewise
  requires explicit control-workspace approval before initialization, migration,
  locking or journal creation.
- Every application operation runs with scoped write authority. Reviewed
  directory, file, probe and character-device targets retain their object and
  containing-storage identity. Source/archive inputs override write grants;
  missing/offline sources cannot be recreated by an export or import.
- Source separation also checks observable native object/ancestor identity, so
  existing case/name/mount aliases and a source moved inside an approved output
  tree cannot gain write authority from different path text. Nested scopes keep
  source protection, and current standalone output/scratch separation shares the
  check. Grants remain lexical; offline sources retain lexical protection and
  unobservable namespace races remain outside this application guarantee.
- Destination registration, evidence/report/inventory/diagnostic export and
  workspace import now require current operation approval. A registration marker,
  saved job, previous copy or media label is not future write permission.
  Missing roots become pinned after creation, and later operations need a fresh
  review against their now-existing identity.
- Python filesystem and SQLite mutation guards enforce the active scope,
  including both rename endpoints, descriptor-relative paths, metadata changes
  and output probes. File grants do not widen to their parent; owned sibling
  names and ancestral directory creation are bounded. Real subprocess pipes
  and the null sink do not confer disk write permission.
- Independently checked external SQLite evidence uses a quiescent immutable
  reader without creating WAL/shared-memory files. Observable live journals
  refuse inspection; the operator must stop the writer rather than treating
  uncheckpointed evidence as an immutable database. SQLite temporary indexes are
  confined to approved storage or memory.
- New `RESTORE.py` helpers require an explicitly selected existing `--scratch`
  directory for verification and restore, separate from the input archive and
  output. Output restoration requires its own current identity-bound approval.
  `--yes` accepts the selected locations for unattended use; interactive review
  requires `YES`. Existing sealed helpers retain their original interface.
  Generated README/HTML commands follow the included helper's descriptive
  `explicit-write-approval-v1` capability without introducing a required archive
  feature or changing preserved older helper bytes.
- New `READ_TAPE.py` extraction and `READ_NATIVE_TAPE.py` capture helpers require
  explicit approval of the new output. Native capture also reviews selected
  drive/media identity and requested motion. Application callers supply the
  independently validated output token only within the reviewed operation.
- Linux tape inspection and capture request `O_RDONLY`; capture never falls
  back to a writable open. Read/control sessions refuse payload and filemark
  writes before system calls. Only the reviewed native write operation obtains
  a writable descriptor.

### Qualification and operator guidance

- Added focused missing/stale approval, replaced target, wrong object kind,
  descriptor identity, protected source, SQLite journal and independent-reader
  regressions. Existing interruption, rollback and external-mutation tests keep
  their intended failure barriers with explicit disposable-fixture approval.
- Browser/tutorial gates require observed read-only startup/review, path-edit
  invalidation and explicit confirmation before workspace creation. All four
  browser paths now require 33 original hash-bound screenshots.
- Qualification scripts select disjoint standalone scratch, explicitly approve
  fresh subprocess workspaces and distinguish immutable LTFS copy ownership
  from a current application write grant.
- Documented the Linux tower and Windows scanning/planning workflow, actual
  platform boundaries and the difference between application permission and
  independently established OS/hardware write protection.

The software does not globally lock disks, change mount/device read-only flags,
prevent OS access-time/journal updates, or qualify every host/driver/HBA/drive
combination. Physical tape, power-loss durability and independent-drive recovery
remain separate **NOT_PERFORMED** qualifications unless a named hardware record
establishes them. No physical protection or universal compatibility is inferred
from these application safeguards.

## [2.4.0] — 2026-12-04

Focus: verified recovery, explicit native preservation and filesystem roles,
archive duplication/migration, responsive controls and bounded maintenance.
The release receipt binds the exact source, environments and completed gates;
software and image-backed tests do not qualify physical storage hardware.

### Corrected

- Ordinary and standalone restore reread destination bytes before final
  publication, preserving readable access until restrictive modes are applied.
- Shared approval contracts cover direct, queued and GUI execution, including
  transport. Foreground jobs return documented failure, cancellation and waiting
  exit statuses while preserving their structured result.
- Storage roles are checked before workspace, destination and control-file
  creation. A reviewed correction can repair a known empty wrong-kind LTFS
  registration without changing its marker or archive bytes.
- Collection restore separates current expanded-space readiness from missing
  package coverage. APFS containers and ZFS pools share capacity budgets;
  quota/reserve observations do not invent additional free space.
- Scan hashing reports chunk bytes and path. Status observation, durable stop
  requests and CLI liveness remain available during journal contention. Idle
  heartbeat work no longer blocks a workspace switch.
  Retirement hashing reports each file against its own phase and byte total.
  File and replica identity checks are renewed after progress callbacks before
  retirement can advance, including same-length mutations during hashing.
  A final streamed content check prevents restored timestamps from disguising
  changed bytes; this adds one sequential read per retention-hashed file.
- Jobs polling preserves controls/focus and separates live observation from
  durable completion. Cancelled queued jobs reconcile their actual durable state
  and bounded history reads retain older active and uncertain work. Response deadlines and opaque submission receipts expose
  uncertain acknowledgement without automatic mutation replay.
  Cancel/pause and worker observations are bound to the exact retry generation,
  including delayed GUI acknowledgements and SQL-busy fallback. Submission and
  resume return committed acceptance without racing a worker's database lock.
- LTFS retention requires explicit index finalization and full readback after
  an observed remount. Read-only remounted copies remain usable as retention
  evidence; ordinary fsync or operator notes cannot establish that lifecycle.
- FAT/exFAT collection publication retains strict owned anchors when a native
  rename changes directory file IDs. Recovery checks target name, Unicode,
  component and observed path limits before payload I/O, including temporary paths.
- Batch continuation refuses missing or corrupt declared parity instead of
  promoting a degraded target to complete. Unknown APFS/ZFS pool identities
  cannot create independent aggregate capacity or retention authority.
- History inspection and compaction bind decisions to the exact parsed stream,
  validate scope digests/lengths and refuse special files. Replaced export bytes
  cause transactional rollback even when the original path is restored later.
  Windows pathname/handle timestamp differences use normalized native identity
  without relaxing descriptor mutation checks.

- Fresh workspace schema, version headers and initial identity commit together
  with FULL synchronization. Failed or interrupted initialization cannot publish
  a recognized database lacking its required identity metadata; cleanup errors
  retain the primary failure. This also avoids separate schema-statement commits.
- Doctor and qualification reports use direct kernel/runtime observations without
  optional external platform probes. Unknown metadata remains explicit, and
  capability checks retain their ABI refusals. Diagnostic child timeouts preserve
  bounded output and stage evidence without extending their deadline.

### Added

- Versioned native fork/ADS stream format, independent verification, explicit
  Apple/Windows capture profiles and measured stream/PAR2 capacity accounting.
  Native/portable/discard restore policies are explicit across CLI, GUI,
  collection continuation and the independently sealed recovery reader.
- Native Apple case-capability inspection and owned APFS/HFS+/HFSX filesystem
  gates, plus native Windows NTFS/exFAT/FAT32 image workflows.
- Compact immutable package selections shared by CLI, jobs and GUI. Large
  source scopes no longer depend on client-side pagination of every package.
- Scoped settings reset with revision checks and explicit per-plan overrides.
- Bounded redacted diagnostics with explicit path opt-in, no-replace export,
  offline-source protection and shared CLI/GUI services.
- Verified schema-4 migration backups, external-archive adoption and an offline
  package/object catalogue without fabricated local source or plan records.
- Reviewed immutable replication batches with per-target readback, durable
  partial success, process-death reconciliation, target-only reuse verification,
  shared-capacity budgets and byte-preserving migration lineage. Originals and
  successfully copied objects remain retained after interruption or cancellation.
- Expanded real-browser workflow gates and tutorial capture points for live
  Jobs, lost acknowledgements, settings, diagnostics, archive migration and
  history maintenance. The offline tutorial includes 32 hash-bound screenshots.
- Additional owned Linux ext2/ext3/F2FS/JFS fixtures and read-only original-HFS
  logical-source ingestion. Each cell records PASS, FAIL or UNAVAILABLE;
  unavailable drivers are retained as qualification gaps.
- Bounded traversal with an owned disk spool and repeated real wide/deep/hashed
  scan qualification. The million-record metadata gate remains separate.
- Reviewed private JSONL export and compaction of old progress for completed or
  cancelled jobs. Independent readback precedes deletion; authoritative job and
  archive evidence remain. No automatic vacuum or unknown-temp cleanup occurs.

### Explicit boundaries

Physical tape/drive/HBA/media, native AIX/Solaris/BSD/Storage Scale/ReFS cells,
parallel-device scheduling, APFS/VSS snapshot creation and sequential LTFS
sealed-staging are not claimed by this release. Mounted LTFS source/archive reads
and the explicit experimental replica adapter remain distinct from mutable
workspace, scratch, ordinary staging and expanded restore-output roles.
Checksums and recorded GitHub workflow provenance provide the existing integrity
boundary; no publisher signature or independent attestation is asserted.

The [development ledger](docs/validation/2.4-development.md) and
[acceptance backlog](TODO.md) track remaining work and qualification boundaries.

## [2.3.0] — 2026-12-03

Focus: one or many source/staging disks, durable local execution, explicit media
selection and recovery across separately attached archive sets. The published
receipt identifies the exact qualified commit, platforms, skips and assets;
implemented code alone is not a physical-media qualification claim.

### Added

- Typed workspace settings shared by CLI and GUI, atomic batch updates, revision
  checks, explicit field origins and frozen effective options for queued work.
  The Settings page retains rejected drafts and supports Save/Cancel.
- Durable jobs with persisted intent, attempts, events and progress; CLI submit,
  list/show/follow, pause/cancel, reconcile and reviewed retry. Stop requests can
  interrupt a long SQLite operation without waiting for its writer transaction.
  A restarted coordinator never silently repeats uncertain native tape writes.
- Stable volume identities separated from mount attachments, bounded attachment
  history, same-path medium rotation and recovery after marker publication but
  before database registration. A live copied marker is refused.
- Multi-disk staging pools with revision checks, deterministic placement,
  capacity-domain accounting, retained reservations and full readback before
  reuse. Verified artifact locations and collection allocation include every
  available partial set and charge each repeated recovery kit/metadata group.
- Rescanning under the existing source identity and bounded immutable observation
  comparison. Everything remains explicit, with readiness and coverage policies
  that do not equate executable presence or live IPC with a fresh complete index.
- Collection restore sessions that accumulate exact package coverage across
  separately mounted sets, retain crash state and publish the final directory
  without replacement. Standalone recovery remains independent of the workspace.
- Media profiles separating cartridge, recording format, drive compatibility,
  capacity and transport. Whole-group sequential image writing and independent
  readers, plus experimental explicit Linux non-rewinding native write/capture.
  Native preflight is motion-free; execution checks blank logical media, known
  driver modes, identity, reservation, filemarks and a separate readback pass.
- Explicit staging retirement to owned quarantine, undo and separately reviewed
  reclaim. Retire/reclaim require an operator-selected minimum-copy policy and
  fresh exact-replica readback on distinct observed capacity domains. Reclaim
  deletes only journal-inventoried owned objects; source deletion and automatic
  eviction are absent.
- GUI controls for pools, jobs, mixed media, attachment history, external artifact
  registration, collection continuation, transport and retention. Native device
  controls remain disabled until explicitly selected for the reviewed operation.
- An offline HTML screenshot tutorial as an eighth release asset. Preparation
  requires all four browser paths, complete workflow results, 23 hash-bound PNGs
  per path and clean exact-source provenance before assembling release assets.

### Corrected and hardened

- Staging reuse checks the sealed compression/preservation/parity recipe; subset
  success/failure updates only the reservations selected by that operation.
  Different pools on the same filesystem cannot double-count reserved capacity.
- Workspace schema 3 retains accepted catalogue generations and package digest
  anchors independently of mutable build attempt details. A later failed build
  cannot erase the evidence that rejects an older partial staging copy. Replica
  verification history uses indexed relationships instead of JSON text searches.
- Verified schema-1/2 migration backups, atomic migration and interruption retry;
  imported evidence revokes live attachments, approvals and execution authority.
- Owned collection initialization and final publication survive recorded process
  exits; retries verify existing bytes, metadata and output identity. Windows
  durability flushes use valid writable handles and SQLite handles close before
  fixture cleanup; macOS fixtures retain the narrow protected-system-alias rules.
- Shared locks refuse links, special files, replaced parents and changed lock
  identities, distinguish contention from unsupported locking, and preserve the
  primary failure if cleanup also fails.
- Transport capacity includes all sidecars and repeated framing, common output
  filesystems share one budget, and native capture validates bounded framing and
  capacity. An uncertain device outcome requires reconciliation and new review.
- Equivalent indexed join ordering removes temporary sorts without additional
  indexes or weaker database durability. The reproducible metadata benchmark
  records exact queries, output equivalence, plans and its environment; it does
  not measure source scanning, compression or tape throughput.

### Compatibility and qualification boundaries

- Python 3.8 and SQLite 3.31 remain supported. Libraries outside the known fixed
  WAL versions use checked FULL rollback journaling. Product version, workspace
  schema and archive/transport formats remain independently versioned.
- **Windows acquisition default changes:** omitted-backend scans now use ordinary
  filesystem traversal, as on other hosts. Everything is disabled by default.
  Explicit backend flags and saved opt-ins retain their meanings; automation
  that requires Everything must select it. This is an intentional behavior
  change, not a claim that every default is identical to 2.2.
- Existing sealed archive helpers and valid archive formats remain readable.
  Whole-group transport does not split an encoded artifact across cartridges.
  Raw tape is Linux-only and experimental; native kernel-emulator and physical
  drive/HBA/cartridge qualification remain unperformed in the supplied environment.
- Automatic eviction, parallel-drive or multi-host scheduling, robotics,
  erase/format/append, encryption, additional native snapshot adapters and full
  filesystem metadata/image preservation remain separate future contracts.

## [2.2.0] — 2026-12-02

Focus: multiple heterogeneous source disks, one retained staging disk and an
explicit disk-to-mounted-LTFS handoff. New operations make this a minor release;
it includes correctness fixes to the 2.1 execution paths. This entry describes
implemented behavior. Exact successful native gates and artifact identities are
in the published release receipt, not inferred from this changelog.

### Added

- Read-only `inspect-storage` / shared `storage_inspect`, usable without creating
  a workspace. Reports actual containing mount/volume, filesystem driver,
  read-only state, capacity, known individual-file limits, unknowns and the
  distinction between an existing directory and a missing path's ancestor.
  Linux mountinfo, Windows volume APIs and the guarded macOS statfs ABI share
  primitives with standalone recovery; a filesystem name is not a hardware claim.
  Linux mount selection is bound to an opened directory's mount ID, including
  Btrfs subvolumes whose device number differs from the containing superblock.
- Known FAT-family file limits automatically constrain build/copy/restore.
  A manually configured maximum can tighten a native limit, never relax it.
  Compressed output estimates do not assume savings to authorize oversized files.
- A small owned write-capability exercise before expensive disk output, including
  exclusive creation/refusal, actual readback, file/directory flush where
  available, and no-replace directory publication/refusal. The standalone reader
  uses the same implementation. Read-only reviews remain read-only; mounted
  LTFS keeps its distinct commit protocol.
- GUI build selection by explicit source or exact package IDs, complete paged
  selection, and Continue build using checked recorded options. Visible source
  roots and storage inspection separate source, staging and replica roles.
- Explicit **Reconnect staging** / `build-rebind` for moved or remounted sealed
  builds, including partial sets. A read-only review binds the recorded build,
  plan, sealed contents and requested location. Approved execution fully verifies
  existing packages and parity before journalling marker/catalogue updates;
  earlier approvals are invalidated. Source disks need not be online, and sealed
  helpers and committed archive bytes are preserved.
- A measured allocation-to-copy handoff retains the complete package selection
  and binds it to the expected plan; estimated/missing payloads do not become a
  copy command. Fresh destination approval is still mandatory.
- `media-profiles` offers LTO-5 through LTO-9 native-capacity references, including
  LTO-7 at 6 TB decimal. No hardware-compression multiplier, format/mount command
  or device-support claim is implied.
- Explicit compression samples now report bounded header signatures, including
  renamed compressed data, alongside actual codec round trips. Unknown content
  stays unknown; no recursive unpacking or automatic plan change occurs.
- Native qualification runner for owned FAT32, exFAT, NTFS, ext4, XFS and Btrfs
  loop filesystems. Release preparation requires exact-source reports for mixed
  sources, three codecs, interrupted copies, no-replace behavior, read-only
  remount, restoration onto each writable filesystem with actual metadata-loss
  reporting, read-only restore refusal, and standalone restoration after
  source/workspace removal. File-backed
  execution does not qualify a physical disk, controller or cartridge.
- Separate deterministic post-read metadata-change and unread-payload mutation
  regressions for LTFS publication. The latter restores the original modification
  time and still requires the approved content digest to refuse the changed data.

### Fixed

- Bind build approval to the actual existing staging ancestor and filesystem
  identity, then recheck the created output and publication boundaries. Replacing
  a directory at the same pathname no longer preserves a prior write approval.
- Protect every registered source root from build output, including sources not
  selected by the plan and disconnected sources. Availability checks still apply
  only to the source disks needed by the explicit build selection.
- Preserve the original build/worker exception when interruption records,
  rollback or operation-journal persistence also fail; retain secondary errors.
- Reject known read-only output and accidental use of a mounted LTFS path through
  ordinary disk build/copy/restore before payload writing.
- Require the expected plan at the allocation-to-copy boundary, preventing a
  stale handoff from silently selecting another valid archive at the same path.
- Open long read-only GUI reviews at their heading and location details instead
  of scrolling directly to the bottom confirmation control; editable forms
  retain first-field focus and modal keyboard behavior.
- Restoration reads back applied modification times and, when requested, ordinary
  mode bits. Filesystem rounding or limited modes are reported as actual metadata
  loss with bounded examples, separately from explicitly discarded xattrs. Byte
  verification is not presented as proof that every metadata value was reproduced.

### Compatibility and boundaries

- Python 3.8/SQLite 3.31 application floor, ES5 bootstrap, ES2017 full interface,
  existing schema and valid AP20 archive formats remain unchanged. Old sealed
  standalone readers are preserved; upgrading the application does not rewrite
  existing archive helpers.
- FAT32 remains a usable source. Its individual-file limit makes the default
  large staging packages unsuitable; use another staging filesystem or explicitly
  smaller packages. Files are not silently split across packages or cartridges.
- Baseline metadata, POSIX user-xattrs, Btrfs snapshots, optional PAR2 and
  experimental Linux mounted LTFS retain their named limits. ACLs, ADS, EFS,
  other snapshot adapters, raw tape, robotics and encryption are not silently
  enabled. Physical LTO qualification still requires the actual setup.

## [2.1.0] — 2026-12-02

Consolidates the bounded capabilities previously scheduled across 2.1–2.6.
The exact published commit and completed native gates belong to the release
receipt; a feature description is not a physical-hardware qualification claim.

### Added

- Bounded plan/media review with JSON and escaped offline HTML export, explicit
  page/truncation fields, selected package IDs and recovery command arguments.
  Truncated media selections do not produce apparently complete copy commands.
- Recovery search filters for file/directory kind, minimum/maximum logical size
  and selected packages. Reviews distinguish matching rows from the complete
  packages that extraction will restore, including extra members, directory
  metadata dependencies and missing decoders.
- Recorded compression measurements from freshly content-verified builds,
  without another source read. Explicit `calibrate` re-verifies an existing set.
  Future forecast pages use matching codec, level, profile, size range and data
  class; sample coverage and advisory ranges remain visible. Conservative
  placement and actual copy preflight do not spend predicted compression savings.
- Content-duplicate reporting from recorded scan SHA-256 values or sealed build
  manifests, with explicit missing-hash coverage and bounded group/member pages.
  No source deletion, plan mutation or cross-package recovery dependency is added.
- Separate replica-verification events with mounted-path relocation, medium
  marker identity, verification kind and operator context. Events do not rewrite
  the original copy receipt or infer a physical unload/reload from a label.
- Optional explicit device observations through `smartctl` and `sg_logs` with
  bounded output, timeouts, version/capability checks and raw evidence. TapeAlert
  reads, device discovery, self-tests and configuration changes are excluded.
- Owned read-only Linux Btrfs subvolume snapshots, preflight approval, recorded
  filesystem/subvolume identities, acquisition provenance and guarded removal.
  The first lifecycle ABI is Linux x86-64 little-endian on kernel 5.7+.
  Nested subvolumes, foreign container contents and changed read-only state
  refuse the operation. Separate snapshots do not claim a common transaction time.
- Opt-in `posix-user-xattrs-v1` preservation of bounded binary `user.*` attributes
  in manifest records and standard PAX headers, with source-change checks and
  exact post-restore comparison. Other namespaces are reported as excluded;
  incompatible recovery hosts require explicit acceptance of attribute loss.
- Optional standard PAR2 index/recovery sidecars for each encoded payload and
  member manifest. Receipts bind sidecar sizes/hashes; allocation and copying
  account for them. Ordinary intact payload recovery can report degraded parity;
  copying a declared parity set requires its intact sidecars. Repair stays an
  explicit operation on a disposable copy followed by normal verification.
- `AP20Archive/2` and `AP20Package/2` feature negotiation for extension-bearing
  sets. Baseline sets remain format 1 and old valid helpers remain sealed.
- Mounted-LTFS `exclusive-copy-v1`: immutable ownership marker, exclusive object
  creation, checked append-only partial retry, and a final `COMMIT.json` binding
  catalogue, seal, copy marker and replica receipt. Independent readers reject
  incomplete publication. Unsupported disk rename semantics still fail closed.
- Typed page/measurement boundary records and an actual strict mypy gate for
  `source/contracts.py`; no claim of universal strict typing is made.
- Digest-pinned qualification tool acquisition, native Everything folder-index
  qualification, disposable native Btrfs qualification, upstream LTFS file-backend
  FUSE qualification and an exact million-entry EFU benchmark with frozen source,
  RSS/cache/query evidence and fixture cleanup. Current passing status requires
  the exact release commit's reports, not these scripts' existence.
- Transparent LTFS fixture dependency provenance: pinned upstream source plus
  the exact PR612 POSIX permission fix, verified header pre/post hashes and
  ordinary-user execution. This is not presented as an unmodified upstream
  release or physical media qualification.
- Read-only release-evidence rehearsal on qualifying branch/PR runs, using actual
  same-run artifacts before publication. Final release preparation requires the
  rehearsal and excludes its outputs from qualification input collection.
- Substantial raw-tape/library and encryption design contracts, including state,
  interruption, custody and independent-recovery acceptance criteria. These are
  design deliverables; their write/encrypt adapters are not implemented in 2.1.

### Fixed and hardened

- Failed/cancelled browser task records now reach their waiting operation and
  display the original error. A task result containing an `error` field is no
  longer mistaken for a transport failure that reconnects indefinitely. An
  unsupported snapshot preflight does not submit snapshot creation.
- Browser operations drain an in-flight preference save and suppress new
  background saves until the operation finishes. Candidate 4's captured trace
  established that a preference write could otherwise hold the workspace writer
  lock while a plan was submitted, producing `BUSY`. Server locking stays intact;
  operations are not silently retried. Deterministic and native delayed-response
  checks exercise this ordering.
- Workspace changes reserve the browser transition before waiting for settings,
  and pending actions cannot cross that transition. The internal HTTP transport
  also binds requests to a per-page workspace generation: switching rotates it,
  and stale tabs receive `WORKSPACE_CHANGED` with reload guidance instead of
  applying their old selections to the newly opened workspace. Application and
  CLI operation arguments are unchanged.
- Failed workspace-generation preparation preserves the original binding, and
  a disconnected stop acknowledgement cannot prevent an accepted shutdown.
- Snapshot checks bind native last-change generation as well as identity and
  read-only state; making a snapshot writable, editing it and refreezing it cannot
  masquerade as the unchanged snapshot.
- Snapshot cleanup reads the public read-only flag through its dedicated ioctl.
  Native candidate testing exposed the different root-item flag domain despite
  a passing C header-layout oracle; both semantic and ABI checks are retained.
- Extended-profile forecasts account for bounded PAX attribute and manifest
  growth without reading sources. Baseline TAR estimates are no longer labelled
  sufficient for extended metadata; review discloses the pessimistic allowance.
- Restore cancellation reaches the reader; offline registered source paths remain
  forbidden output locations; parent-directory identity is rechecked before
  final publication. Independent regressions cover each boundary.

- Auto-calibration accepts only package IDs freshly verified by the successful
  build. Retained older package references cannot acquire fresh verification
  status merely because another package finished. Measurement persistence
  failure is a visible warning after an otherwise completed verified build.
- Review and duplicate reports preserve bounded results, stale-source and
  unverified-payload distinctions, missing-hash coverage and cancellation.
  Exports reject source/workspace overlap and refuse replacement of an existing
  report; owned partial output remains available after a failure.
- External tool execution uses argument lists, bounded stdout/stderr, explicit
  timeouts and cancellation of owned children. Cleanup evidence does not erase
  the original failed operation.
- LTFS retry checks both object ownership and the exact existing prefix before
  appending; changed/unclaimed objects are not silently adopted or overwritten.
  Incomplete copies cannot appear readable through a missing or contradictory
  final commit record.
  Native file-backend qualification now explicitly interrupts/resumes a partial
  copy, retains its inode and verifies that only the missing suffix is appended.
- Release preparation binds native, browser, portable, Python-package and all
  four extension reports to the release commit/version. Missing, stale, failed,
  incomplete or contradictory evidence refuses assembly. Portable launcher
  reports identify the exact qualified bytes, and missing changelog entries
  fail before release assets are created.
- Optional-dialog fallback diagnostics retain live UI/task/trace evidence.
  Candidate 2's registration failure has no confirmed root cause; candidate 3
  completed all 29 checks in both native-dialog and forced-fallback Chromium
  runs. This later observation is not presented as proof of an inferred fix.

### Compatibility and qualification limits

- Python 3.8+, linked application SQLite 3.31+, ES5 compatibility bootstrap and
  ES2017 interactive application floors are retained. Optional extensions check
  their own OS, filesystem and executable capabilities; core operation needs no
  new mandatory Python package or cloud service.
- Existing format-1 archives remain readable. An older reader cannot consume
  required format-2 features; use the valid helper sealed with the extended set.
  No database schema bump is required for the additive recorded evidence.
- Native file-backed LTFS is a real FUSE/software integration exercise, not an
  LTO cartridge, drive firmware, SCSI streaming or physical-durability test.
  Mounted LTFS therefore remains explicitly experimental pending the hardware
  worksheet. Device health does not establish future media reliability.
- Snapshot scope is one Linux Btrfs subvolume; Windows VSS, APFS, LVM and ZFS
  adapters are absent. ACLs, ADS, EFS and full filesystem images are absent.
  Raw tape, library robotics and encryption remain design-only.
- The million-entry fixture represents synthetic inventory metadata, not one
  million physical files or multi-terabyte tape throughput. Its report records
  the actual filesystem, workload and source bytes.

## [2.0.0] — 2026-11-17

First stable Archivist release line, published from
[github.com/Julesc013/archivist](https://github.com/Julesc013/archivist).
This release incorporates the audited V2 development snapshot and the additional
compatibility, allocation and operator work below. A stable tag is gated on the
recorded software and packaging checks; it does not designate untested tape
hardware or historical browser versions as supported.

### Added

- Chosen Archivist identity, `archivist.py` portable entry point, `archivist`
  console command and flat `source/` package mapping.
- Python 3.8+ runtime negotiation with an independent SQLite 3.31+ minimum.
  Diagnostics work without first creating a workspace and report observed
  UPSERT, backup and connection-safety capabilities.
- Verification that `trusted_schema`, foreign keys, read-only import mode,
  workspace WAL and full synchronization were actually enabled. Unsupported
  capabilities produce explicit failures rather than weaker modes.
- Per-medium directory-metadata closure in allocation, including every physical
  copy in capacity accounting and disclosing repeated metadata copies.
- Separate overall package progress, current package and active-step progress.
  Unknown totals remain unknown; immediate copy readback is a distinct phase.
- ES5 browser bootstrap and readable compatibility guidance around an ES2017
  application. Native dialog, details and newer CSS support have fallbacks.
- Root `TODO.md` and `ROADMAP.md` as the single current backlog and release plan,
  with bounded minor-release goals and explicit qualification gates.
- Release gates configured for 19 native OS/Python combinations and three
  browser engines (Chromium, Firefox and WebKit), plus the optional-dialog
  fallback. Completed results belong to the recorded validation evidence.
- A Windows regression creates an actual directory junction in an owned fixture,
  checks that a junction scan root is refused and a descendant is excluded, and
  verifies that its external target remains untouched.

### Fixed

- Windows filesystem inventory now obtains device/inode/link-count fields from
  fresh `os.stat(..., follow_symlinks=False)` rather than zero-filled cached
  `DirEntry.stat()` identity fields. This prevents false mount exclusions and
  source-device changes.
- Windows inventory hashing compares `ctime` before and after reading through
  the same open descriptor, avoiding incompatible creation/change-time meanings
  in path-based `stat` and descriptor-based `fstat`. Device, inode, size and
  modification-time crosschecks remain; POSIX also retains the pre-open `ctime`
  crosscheck. See [compatibility](docs/guides/compatibility.md).
- Workspace/source containment compares both resolved paths, including Windows
  short-path aliases; workspace descendants remain forbidden scan roots.
- Verified macOS system aliases `/var`, `/tmp` and `/etc` are normalized to their
  root-owned `/private` targets. Arbitrary user and descendant symlinks remain
  refused in both application and standalone recovery.
- Avoidable newer-Python APIs and syntax no longer raise the application floor.
  Compatibility does not change no-replace publication semantics.
- Cancellation reaches receipt/manifest hashing and long allocation work.
  A cancellation monitor interrupts Archivist's own blocked zstd encoder and
  reaps it; no guarantee is made for uninterruptible kernel/device I/O.
- Progress-observer failures cannot turn a completed data operation into an
  ambiguous write outcome; observer failure is reported separately.
- Completed plan coverage reports the actual member count; bounded progress
  updates also make long coverage checks visible without per-member UI updates.
- Existing GUI selection, paging, revision, reconnect and readback state repairs
  remain shared with the CLI's underlying operations.

### Retained from the audited V2 foundation

- Validate the complete sealed recovery kit before verification, copy and resume;
  do not silently reseal a changed reader or documentation file.
- Keep archive-set scope separate from the selected verification scope. Reconcile
  receipt IDs, reference digests, planned counts and metadata.
- Reject contradictory TAR metadata, malformed endings and nonzero bytes after
  the first archive ending, including bytes buffered inside the TAR parser.
- Publish new packages, replicas and restored directories without replacement.
  Reconcile an already-published replica into SQLite exactly once on retry.
- Stage recovery-kit updates with hash-bound old/candidate bytes and a durable
  journal. Read-only preflight inspects pending recovery; an approved build
  replays it under the writer lock. Unknown changes remain errors.
- Use measured artifact/sidecar/kit lengths for allocation and copy where
  available. Credit validated completed partial-copy bytes without skipping
  final content verification or hiding orphaned space consumption.
- Restrict partial-build availability checks to needed observations while
  retaining source/output separation for every source in the plan.
- Preserve grouping reasons through encoding edits; support immutable diff and
  revert; bound both directory-path caches by entry and scalar-byte budgets.
- Generate an escaped, sealed offline HTML catalogue and provide manifest search
  with explicit complete/missing/unknown directory-metadata diagnostics.
- Build/check portable ZIP/TAR.GZ and Python wheel/sdist distributions, including
  isolated installed execution and source/DB-independent recovery checks.

### Compatibility and limits

- Product version is `2.0.0`; stored `AP20*/1` format identifiers, `.ap20` suffix,
  SQLite application ID and schema 1 are intentionally retained.
- The application has no mandatory third-party Python runtime dependencies.
  Plain TAR and gzip use the standard library; Zstandard uses external `zstd`.
- Python compatibility is distinct from upstream security support. Prefer a
  maintained interpreter; consult [Python's status table](https://devguide.python.org/versions/).
- Local disk workflows are the core. Linux mounted LTFS remains experimental;
  physical finalization/reload/readback, live Everything integration and specific
  native filesystem/browser combinations require their recorded qualification.
- No raw tape, robotics, encryption, snapshot consistency, extended metadata
  profile, cross-package deduplication dependency or rolling staging deletion.

## [2.0.0-alpha.1] — 2026-11-17

Unpublished Archive Planner V2 development snapshot derived from the verified
V20 evaluation archive. It established strict kit/recovery validation,
transactional publication, copy reconciliation, shared capacity accounting,
immutable revisions, bounded caches, HTML catalogues and operator-state fixes.
Its Python baseline was 3.12+, and its name was provisional.

The retained [alpha validation](docs/validation/alpha1/README.md) describes that
historical snapshot. Its test counts, timings and GUI limitations are not the
final Archivist 2.0.0 qualification record.

## Historical input: 20.0.0-eval.1

The supplied file was `ArchivePlanner_v20.0.0-eval.1.zip`, not an Archivist release.
See [provenance and compatibility](docs/architecture/v20-transition.md) for its
SHA-256 and baseline. Earlier prototype iteration numbers are not reconstructed
as invented Archivist semantic-version releases.
