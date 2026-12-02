# 06 — Shared operations

CLI and HTTP call `Application.call(action, arguments, progress)`. Write actions
hold the workspace writer lock and record outcomes. UI/CLI MUST not implement
different capacity, packing or recovery semantics.

| Operation | Arguments | Result / semantics |
|---|---|---|
| package | plan_id, package_id | Full row independent of visible page |
| packages | plan_id | Paged packages and filtered total; optional query, kind, snapshot_id, exclude_package_id |
| plan_diff | plan_id, target_plan_id | Bounded changed-node membership/encoding rows; no rescan |
| revert | plan_id, target_plan_id | New immutable child with target decisions and provenance |
| allocate | plan_id, media, optional bundle | Placements, unallocated IDs, footprints, measurement basis and per-medium metadata dependencies |
| replicas | optional build_id/destination_id | Paged records; not proof of media currently online |
| recovery_find | bundle, query | Bounded manifest matches and whole-package selection; payload_verified=false |
| preflight_build/copy/restore | Operation paths/IDs | Read-only review and bound approval digest |
| build/copy/restore | Same plus approval | Validated execution or structured failure and retained partial |
| plan_review | plan_id; optional media, bundle, preservation, limit, offset | Bounded decisions, advisory estimates, media cost and exact displayed selection; payload_verified=false |
| export_review | Same plus new output, format=json/html | No-replace export; source/workspace/bundle separation; owned partial retained on failure |
| estimates | plan_id; optional preservation, limit, offset | Matching measurement basis, advisory range and conservative fallback |
| duplicates | plan_id; optional bundle, limit, offset, member_limit | Recorded-hash groups and missing-hash coverage; no membership mutation |
| calibrate | bundle | Re-verify archive contents and record deduplicated measurements |
| preflight_replica_verify / replica_verify | replica_id; optional path, kind, note; approval for execution | Bind marker/receipt/catalogue and record a separate verification event |
| replica_history | replica_id, optional limit/offset | Paged operation evidence; original copy receipt unchanged |
| drive_health | device; optional tool, tape, device_type, timeout | Explicit bounded observation; absent/unsupported/error states and raw evidence |
| preflight_snapshot_create / snapshot_create | source, new output; approval for execution | Owned read-only Btrfs snapshot with identity/provenance |
| filesystem_snapshots | optional limit/offset | Recorded snapshot states; current availability not assumed |
| preflight_snapshot_remove / snapshot_remove | snapshot_id; approval for execution | Delete only the validated owned snapshot/container |
| doctor | optional workspace | Runtime and optional-tool capabilities without creating or opening a workspace |
| storage_inspect | path, optional role=source/staging/destination/restore/workspace | Read-only volume/driver/capacity/known-limit facts; no implicit device discovery or writes |
| media_profiles | none | Nominal native LTO capacities; no hardware qualification or compressed-capacity assumption |
| build_resume | build_id | Checked marker/plan/available catalogue and exact recorded build options; payload_verified=false |
| preflight_rebind_build / rebind_build | build_id, path; approval for execution | Explicit reconnect of an owned sealed staging set; full readback before recoverable marker/catalogue rebinding |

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
`--json` writes escaped JSON to stdout; structured errors use stderr. Success
exits 0, operational errors exit 2, keyboard interruption exits 130. Help/version
and `doctor` must not create a workspace. A remembered offline workspace is
reported as a diagnostic condition, not a reason to suppress runtime diagnostics.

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
[job protocol 1](13-durable-jobs.md). Never-started queued intents can run after a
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
