# 06 — Shared operations

CLI and HTTP call `Application.call(action, arguments, progress)`. Ordinary writes
hold the workspace writer lock and record outcomes. Job controls use a separate
durable inbox and journal so cancellation remains reachable during payload work.
Clients share capacity, packing and recovery semantics.

The write registry is the union of reviewed actions and explicitly scoped
direct actions. `operations` and passive explanations expose the same
`admission` basis and detail. A review binds current inputs and authority.
Direct operations carry no external write target. They still require an
approved control workspace, validate their state and record the effect.
No descriptor authorizes execution.

| Direct basis | Operations | Current boundary |
| --- | --- | --- |
| Job | Submit, pause, cancel, reconcile, resume | Job identity, local authority, active attempt or generation and underlying review where required. No nested queueing. |
| Record | Cancel batch, migrate, save pool, release reservations, freeze allocation | Local records only. Validate imported seals, member paths, expected pool revisions or exact inactive claims as applicable. |
| Preference | Set preferences | Validate the complete update and commit atomically. |
| Readback | Adopt catalogue, register artifacts, verify, calibrate | Read selected data and record results. Requires scratch. No restoration or change to selected archive contents. |
| Observation | Drive health, replica detached | Observe the named device or finalized mount and record evidence. No physical reload claim. |
| Session | Discard RAM project | Match the current project image. Existing disk copies survive. |

A queued legacy migration binds the selected inventory and plan folders,
descriptors, databases and seals by file identity. For each supported item
verify the descriptor and database seals on both initial import and retry.
New import records retain both hashes. Match every available hash on older
records without rewriting their provenance. The recorded source stays
unbound. Migration never looks it up. Commit each inventory or plan with
its restart reference, so a later failure leaves earlier items reusable.
Report a changed selection and require a fresh submission.

| Operation | Arguments | Result / semantics |
|---|---|---|
| operation_explain | action, arguments; optional previous_digest/draft | Passive versioned explanation without workspace initialization, live preflight, job creation or execution authority; see spec 23 |
| source_media | none | Recorded explicit source-media policy and revision; not an OS/hardware write-lock claim |
| preflight_source_media_update / source_media_update | Complete roots list and expected_revision; approval for execution | Current native separation review and revision-bound policy replacement; missing/unknown required identity refuses |
| preflight_scan / scan | Explicit root or owned snapshot ID, acquisition options, optional source ID and label; approval for scan | Review selected source and control identities and effective arguments without enumerating the tree. Save only after current approval; no source-write targets. |
| package | plan_id, package_id | Full row independent of visible page |
| packages | plan_id | Paged packages and filtered total; optional query, kind, snapshot_id, exclude_package_id |
| plan_diff | plan_id, target_plan_id | Bounded changed-node membership/encoding rows; no rescan |
| revert | plan_id, target_plan_id | New immutable child with target decisions and provenance |
| allocate | plan_id, media, optional bundle | Placements, unallocated IDs, footprints, measurement basis and per-medium metadata dependencies |
| replicas | optional build_id/destination_id | Paged records; not proof of media currently online |
| recovery_find | bundle, query | Bounded manifest matches and whole-package selection; payload_verified=false |
| preflight_compare_source / compare_source | build_id, optional nonempty packages, optional resume_from operation ID, fresh approval for execution | Development only. Compare original regular-file bytes with checked staged member digests. Save a separate timed result and cursor. No payload verification of the archive or search for new files. |
| preflight_build/copy/restore | Operation paths/IDs | Read-only review and bound approval digest |
| build/copy/restore | Same plus approval | Validated execution or structured failure and retained partial |
| plan_review | plan_id; optional media, bundle, preservation, limit, offset | Bounded decisions, advisory estimates, media cost and exact displayed selection; payload_verified=false |
| export_review | Same plus new output, format=json/html | No-replace export; source/workspace/bundle separation; owned partial retained on failure |
| estimates | plan_id with optional package_id, preservation, limit and offset | Price a page or an exact package within that plan using the same measurement basis and independent conservative fallback. Missing requested IDs fail. |
| forecast | counts, snapshot_id, plan_id, project or build_id | Use the latest retained proposal for project. Return the same offline plan totals as plan_id. A stale project fails. |
| survey | exactly one of root, snapshot_id or project plus report options | Live metadata or a recorded inventory with adjustable summary depth. No editable membership is created. |
| preflight_import / import | input or current project ID, output, approval on execution | Validate and publish a new unbound workspace. A direct project copy leaves the live session open. |
| preflight_sample / sample | plan_id, package_id, max_bytes, optional trial, planned or whole | Review read coverage before measurement. The CLI and desktop request planned by default. Explicit comparison omits both flags in the service request. |
| duplicates | plan_id; optional bundle, limit, offset, member_limit | Recorded-hash groups and missing-hash coverage; no membership mutation |
| calibrate | bundle | Re-verify archive contents and record deduplicated measurements |
| preflight_replica_verify / replica_verify | replica_id; optional path, kind, note; approval for execution | Bind marker/receipt/catalogue and record a separate verification event |
| replica_history | replica_id, optional limit/offset | Paged operation evidence; original copy receipt unchanged |
| drive_health | device; optional tool, tape, device_type, timeout | Explicit bounded observation; absent/unsupported/error states and raw evidence |
| preflight_snapshot_create / snapshot_create | source, new output; approval for execution | Owned read-only Btrfs snapshot with identity/provenance |
| filesystem_snapshots | optional limit/offset | Recorded snapshot states; current availability not assumed |
| preflight_snapshot_remove / snapshot_remove | snapshot_id; approval for execution | Delete only the validated owned snapshot/container |
| doctor | optional workspace | Runtime and optional-tool capabilities without creating or opening a workspace |
| diagnostics_report | Optional job_ids (up to 50), recent limit (1–50), include_paths=false | Bounded allowlisted runtime, typed settings origins and durable job counters; no intent, tokens or free-text evidence |
| export_diagnostics | Same plus new output JSON file | Shared diagnostic projection; no-replace publication outside workspace and every registered source/archive/destination root; readback hash and explicit path-disclosure receipt |
| storage_inspect | path, optional role=source/staging/destination/restore/workspace | Read-only volume/driver/capacity/known-limit facts; no implicit device discovery or writes |
| media_profiles | none | Nominal native LTO capacities; no hardware qualification or compressed-capacity assumption |
| build_resume | build_id | Checked marker/plan/available catalogue and exact recorded build options; payload_verified=false |
| preflight_rebind_build / rebind_build | build_id, path; approval for execution | Explicit reconnect of an owned sealed staging set; full readback before recoverable marker/catalogue rebinding |
| settings / settings_schema / settings_resolve | Optional operation arguments for resolution | Typed defaults, saved origins/revision and effective frozen options |
| settings_update / settings_reset / settings_check | Changes or reset keys/current revision; named capability for check | Atomic mutation or read-only readiness; Everything remains opt-in |
| scan_diff | source observation IDs, bounded page/filter options | Immutable observation comparison; no new scan or inferred freshness |
| jobs / job / job_events | Stable job ID and bounded cursor or page where applicable | Persisted intent, attempts, progress and result |
| job_submit / job_pause / job_cancel / job_reconcile / job_resume | Frozen action/arguments or exact job ID | Durable queue/control, explicit retry and no uncertain native replay; see spec 14 |
| volumes / volume_history | Optional paging; volume_id for history | Stable medium identity and separate observed attachment history |
| artifact_locations / register_artifacts | Optional plan/paging; bundle and selected packages for registration | Historical locations; registration requires full readback and may not reactivate retired staging |
| batch_plan | One or more copies, optional label and purpose=duplicate/migrate | Immutable bounded manifest binding source/object closure and target identities; no payload copy or write approval |
| preflight_batch_copy / batch_copy | Exact manifest or recorded batch_id; current approval for execution | Per-target readiness/shared capacity, durable sequential copy/readback, partial outcomes and reviewed reuse |
| batches / batch / batch_history | Page or exact batch_id | Bounded summaries, immutable intent and target attempt evidence; recorded RUNNING can require reconciliation |
| batch_cancel | batch_id | Abandon stopped remaining intent without deleting source/target files or completed evidence; use durable job control for an active worker |
| catalogue_adopt | bundle, optional label and index_members | Full declared-object readback before recording external package/object evidence; no fabricated local source plan |
| catalogue_members | catalogue_id, prefix, after, criteria, limit | Search recorded explicit paths offline and return the continuation and sealed package cost. |
| catalogues / catalogue / catalogue_packages | Page or catalogue_id | Cached external archive evidence; inspection does not establish present availability |
| history_review / preflight_history_compact | Optional job_ids (up to 50), keep_steps=100; output required for preflight | Exact bounded old-progress selection for COMPLETE/CANCELLED jobs, export/privacy/preserved-state review |
| history_compact | output, current approval; optional job_ids/keep_steps | Publish and independently verify private JSONL export before compacting obsolete PHASE events/ENDED steps; authoritative evidence remains retained |
| history_inspect | path | Bounded independent saved-export validation and digest; no execution authority |
| collection_allocate | plan_id, media, optional preservation | Measured complete copy groups across all available verified staging sets |
| staging_pools / staging_pool_save | Paging or definition/current revision | Explicit registered disk members and atomic pool configuration |
| staging_allocate / preflight_staging_build / staging_build | pool_id, plan_id, selection/recipe; approval for execution | Capacity-domain planning, retained reservations and checked build/reuse |
| staging_reservations / staging_release | Optional pool/paging or exact reservation IDs | Inspect/release claims without deleting archive files |
| preflight_staging_retire / staging_retire | build_id, action=retire/undo/reclaim; explicit replica_ids/minimum_copies except undo; approval for execution | Reviewed owned quarantine, conflict-checked undo or irreversible journalled reclaim after fresh independent-domain replica verification |
| preflight_collection_restore / collection_restore | Exact archive, session, selection, optional catalogue_ids and execution approval | Accumulate selected coverage across separately attached sets; WAITING is incomplete, final output is no-replace |
| media_compatibility | Explicit drive/cartridge/recording/transport choices | Read/write compatibility result with unknown/unsupported boundaries |
| preflight_transport_write / transport_write | Explicit staged groups, media and new image output; approval for execution | Whole-group sequential images, native-capacity/framing accounting and independent reader |
| transport_inspect / preflight_transport_read / transport_read | Image and explicit new output/selection | Bounded read-only inventory or checked independent extraction |
| tape_inspect / preflight_tape_write / tape_write / preflight_tape_capture / tape_capture | Explicit Linux device, media/profile arguments and per-operation experimental opt-in; approval for execution | Motion-free preflight; guarded native write/capture; no erase, append or generic automatic retry |

Build/preflight additionally accept `preservation` and `parity_percent`; their
defaults preserve format-1 behavior. Restore/preflight accept `discard_xattrs`,
which is explicit acceptance of the extended profile's attribute loss. Source
scan accepts `filesystem_snapshot_id` for a validated owned snapshot.
Copy/preflight additionally accept `expected_plan_id` for a checked allocation
handoff. A different archive plan at the selected bundle path is refused.
Build/copy/restore reviews include `storage_inspection`; changing free space or
observation time does not change approval identity, but actual identity and
native constraints are rechecked. See spec 11 for output and scope contracts.

Default page 100, maximum 1,000. Recovery search also accepts `kind`, `min_bytes`,
`max_bytes` and `package_ids` as search filters. These are distinct from the
execution argument `packages`. Recovery search supports Unicode-casefold substring
or exact-case subtree matching; `Photos` does not match `Photos-old` in subtree
mode. It streams manifests to calculate total, retaining only a result page.
`matched_package_ids` identify hits; `package_ids` includes available required
directory metadata. Missing/unknown metadata must remain visible. Search is not
payload verification or individual-member extraction. `selection_summary`
distinguishes matching rows/bytes from full selected-package members/bytes and
reports the additional members that extraction will include, with decoder needs.

CLI names include `diff`, `revert`, `find`, `allocate`, `review`, `estimates`,
`duplicates`, `calibrate`, `verify-replica`, `replica-history`, `health`,
`snapshot-create`, `snapshot-list`, `snapshot-remove` and `list replicas`.
The storage workflow adds `inspect-storage`, `media-profiles`, `build-resume`
and `build-rebind`. Reconnect has its own read-only review and confirmation;
ordinary continuation never implicitly adopts a new staging identity.
`diagnostics` prints the default redacted projection; `diagnostics --output NEW.json`
exports it. `--job ID` can be repeated, and `--include-paths` explicitly discloses
bounded recorded paths. Arguments, approvals, session/idempotency tokens, free-text
errors/events and setting strings remain excluded even with paths enabled. Unknown
error codes are withheld unless included in the diagnostic machine-code allowlist.
The default scope is 20 recent jobs plus at most 16 active jobs. Reports are at most
1 MiB; per-job JSON inputs are read only up to 256 KiB, and invalid/oversized fields
are marked rather than copied. No source data, mounted device or executable is
probed. This support export is not a workspace backup, execution approval or current
device-health claim. It is queueable like `export_review`; interruption never
grants automatic replay, and an existing output remains protected.
The additional CLI entry points include `settings`, `jobs`, `staging`,
`staging-retire`, `scan-diff`, `volume-history`, `register-artifacts`,
`allocate-collection`, `collection-restore`, `transport-plan/write/inspect/read`
and `tape-inspect/write/capture`. Run each command's `--help` for its exact flags;
the slash notation here groups commands, not shell syntax.
`--json` writes escaped JSON to stdout; structured errors use stderr. Success
exits 0, operational errors exit 2, keyboard interruption exits 130. Help/version
and `doctor` must not create a workspace. A remembered offline workspace is
reported as a diagnostic condition, not a reason to suppress runtime diagnostics.

## Session plans on dev

`ram_current` returns the current project identifier and a separate
`plan_ref` for a retained proposal. In the owning process, use `plan_ref`
as `plan_id` for `packages`, `package`, `members`, `estimates`, `sample`,
`revise`, `revert` and their reviews. For `plan_diff` use it as
`target_plan_id`. The comparison and revert target the previous revision.
Local plan row IDs confer no access to the private database. Operations
hold the session lock while resolving the reference and using SQLite.

Changing the proposal invalidates both identifiers. A measurement keeps
the same plan, rotates the project identifier and invalidates a previous
save, discard or sample request. Use the latest project identifier for
reporting, export and continuation. Task status includes `plan_ref` when
it differs from the original `ram:` reference for the project. Discard
and recovery retire the old references. Building requires a separate
durable workspace and a checked source binding.

## Internal browser transport

The localhost page receives its current workspace generation in the
`ap20-workspace` HTML meta element. Recognized read/task/preferences/workspace and
service-control API requests include `X-AP20-Workspace` with that generation,
alongside the existing session authentication. A missing or stale generation
returns HTTP 400 with `WORKSPACE_CHANGED` before the action is accepted; token,
Host and Origin failures retain HTTP 403. The browser displays
reload guidance and does not retry with a newly fetched generation.

The server checks generation and selects the target `Application` under one lock;
queued work retains that captured application. A successful `/api/workspace`
switch rotates the generation and returns `workspace_generation` for the tab that
requested it. Other tabs must reload. The active browser reserves a workspace
transition locally, drains an in-flight settings save and prevents pending
operations from being submitted across that transition. Preference saves remain
suppressed during foreground work, and genuine save failures stay visible.
An unconfirmed switch outcome requires reload before further submissions; the
client does not guess which workspace became active.

These headers are part of the internal browser/server binding. They do not add
an argument to `Application.call`, change CLI JSON operations, or change an
archive/workspace file format.

## Progress and cancellation

Progress reports carry the active phase and byte counts, with optional overall
package counts and an active package ID. Unknown totals stay unknown. A progress
observer is presentation code: an ordinary observer exception disables that
observer and records one bounded warning without changing a successful worker
result. Worker exceptions, `KeyboardInterrupt` and `SystemExit` are not swallowed.

Cancellation is cooperative between bounded I/O steps. A monitor terminates and
reaps an owned compression process when cancellation occurs during a blocked pipe
write. Partial outputs stay explicit; cancellation never marks them verified.
OS filesystem calls can still block in a kernel or driver; no universal bounded
shutdown time is promised. HTTP task IDs now identify durable jobs under
[job protocol 1](14-durable-jobs.md). Never-started queued intents can run after a
restart; previously running attempts become interrupted and require explicit
reconciliation/retry. New cancellation and pause outcomes are recorded as
`CANCELLED` and `PAUSED` in operation history as well as job history. Existing
historical outcomes are not rewritten.

## Compatibility

Responses may acquire additive fields. Consumers should not infer stable
schemas from SQLite column order. Future required format features need explicit
version/feature negotiation; do not silently change an existing field's meaning.
The persisted AP20 identifiers remain unchanged by the Archivist product rename.
Software SemVer, workspace schema versions and archive format versions are
separate contracts.

Collection-restore review separately exposes `coverage_complete`,
`capacity_ready` and a `capacity` breakdown. `can_complete` is true only when
coverage and current available-work capacity both pass. Missing future manifests
have unknown size; `WAITING_MEDIA` remains an incomplete outcome. New capacity
refusals use `RESTORE_SPACE` and include the same machine-readable breakdown.
Current free-space movement is rechecked without becoming approval identity.

Archive fleet GUI and CLI workflows are documented in [archive fleet](../guides/archive-fleet.md).
The Jobs maintenance form and CLI `history review/compact/inspect` share the
[progress-history export protocol](../guides/progress-history-maintenance.md);
a support diagnostic export is a different, redacted projection.
