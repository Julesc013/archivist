# 16 — Staging pools and artifact locations

## Artifact locations and measured collection allocation

Each just-verified package may have many physical locations, independently of
logical membership. A location records plan/package/build/volume IDs, root,
encoded digest and byte length, receipt digest, complete package footprint,
verification time and preservation/parity choices. This is historical evidence;
listing a record does not establish that its disk is presently attached or that
its bytes were just read back. Import demotes locations to historical state.

The shared build service records locations and compression measurements after
durable publication and readback. Failure of derived catalogue bookkeeping cannot
undo verified archive bytes; return an explicit unavailable result and retain the
independent set. `register-artifacts` performs full encoded/decoded readback before
reconstructing location records from an existing set.

`allocate-collection` inspects every known available staging root for one immutable
plan. It does not choose only the most recent partial build. Offline/unsealed roots
are disclosed and their historical sizes receive no executable fit credit. A
present invalid kit fails validation instead of becoming a silent estimate.
The existing `allocate` operation remains available for forecasts and an explicitly
selected single set.

Measured placement uses complete payload-plus-directory-metadata groups. If one
destination receives packages from two independent source sets, it carries two
explicit copy groups. Each is charged its full recovery kit, package objects,
receipts/manifests, optional parity, copy allowance and applicable LTFS protocol
metadata. Shared metadata within one source-set copy is charged once; repeated
physical metadata across copies is charged repeatedly. No hardware compression
multiplier or predicted software gain authorizes fit.

Every copy group contains its exact source root, plan ID and complete selected
package IDs. It is a handoff to ordinary current copy preflight, not durable write
approval. A changed source, destination, selected plan, capacity or file-size
limit must still be checked at execution. The algorithm is deterministic
first-fit decreasing and does not claim global optimality.

## Retained staging pools

Pools contain 1–64 explicitly registered disk destinations and relative staging
subdirectories. Saving a pool validates every member before one catalogue
transaction; updates require the current revision. No directories are created by
allocation or preflight. Mounted LTFS is a replica destination, not staging.

Allocation groups each payload with its complete directory-metadata closure and
uses conservative uncompressed/PAX, manifest, codec-expansion and requested parity
bounds. Every used set that needs writes carries staging headroom. Native limits,
configured capacities and reserves constrain placement; two paths on the same
observed filesystem share one free-space budget. Outstanding reservations for
other pool/plan placements are deducted once per capacity domain. File-size
limits cannot be relaxed by user settings or assumed compression gains.

Within a pool and plan, debit each RESERVED, BUILDING and FAILED claim
against its recorded domain. Only a placement accepted on the same volume
for the same package can replace that claim. Charge a shared metadata
package separately on each volume where needed. Preserve claims when a
candidate is rejected, including attempts on another path to the same
filesystem. A full retry considers each pinned set together so its one
write allowance can be credited regardless of package order. VERIFIED
objects already occupy measured disk space. RELEASED rows hold no space.

The preview's `retained_plan_reservation_bytes` is the total of outstanding
claims for this pool and plan on available domains after the proposed
replacements. Counts on unavailable domains are excluded. The result is a
planning observation. A preview never updates the reservation ledger.
`remaining_by_capacity_domain` deducts the retained amounts and never reports
negative free space. Rechecking an existing set without writing new objects
remains possible under pressure.

Before work begins, commit all selected placement reservations. Interrupted
payloads stay pinned to their reviewed disk; an offline pinned member does not
cause silent relocation. Each build uses the same service as a direct build.
Each package is independently published and read back using the existing format.
After an interruption, fresh review may reuse sealed packages only with full
readback. Already completed sets can be reverified with the original source
disks offline. Unknown files or changed identities are not adopted.

Reuse MUST match the sealed set and every package's immutable plan, logical
package, codec, level, preservation profile and parity recipe. A fully reused
set cannot acquire a new preservation claim merely because no payload writes
are needed. Reverification requires declared sidecars to be intact; an absent
PAR2 generator does not prevent readback of existing sidecars. State changes on
success or failure apply only to reservation IDs selected by the current
operation, preserving unselected interrupted work unchanged.

The initial policy is retained staging: no automatic eviction or source deletion.
Releasing reservations removes space claims and placement pins only; it never
removes an archive or grants permission to overwrite its directory.

Explicit retention is a separate reviewed operation. Retire moves a whole owned
set to a bound sibling quarantine and updates the catalogue through a recoverable
journal; it frees no bytes. Undo restores only to the unoccupied original path.
Reclaim is irreversible: it requires a stated minimum-copy policy, freshly
verified exact replicas on distinct observed capacity domains outside staging,
no dependent active/interrupted jobs and an exact owned inventory. Each deletion
is journalled so an interrupted retry accepts only proven owned state. New,
changed, linked or foreign objects refuse. Build/reconnect/registration cannot
silently reactivate retired staging. See the [retention guide](../guides/staging-retirement.md).

## Evidence

### Recovery of an interrupted reconnect after another remount

Ordinary reconnect remains bound to its recorded path, root and storage identity.
If a pending transaction's attachment changes again, `preflight_rebase_rebind`
and `rebase_rebind` provide a separate, explicitly reviewed recovery operation.
They accept only the original journal's known marker/database transition states,
the current workspace generation anchor and the same sealed catalogue/objects.
Unknown marker, database, candidate or payload changes still refuse.

Approved recovery performs full package/member/parity readback at the newly
reviewed location. Before changing the pending intent it publishes an exclusive,
read-back, flushed workspace history object containing the complete old journal
and any bounded owned candidate bytes. It may then remove that exact single-link
candidate, atomically replace the pending journal and complete the existing
marker/database protocol. It never changes sealed archive bytes. A failure before
journal replacement leaves the previous transition recoverable; a failure after
replacement leaves an ordinary current reconnect transaction. Retries repeat
the durability fences and require current review. There is no automatic rebasing.

CLI: `build-rebind-recover BUILD_ID --path CURRENT_SET` (with `--yes` for a
deliberately approved noninteractive run). `superseded_transaction` identifies
the retained history path and SHA256. Those records are authoritative recovery
evidence and must not be discarded by routine history compaction.

`test_build_rebind_recovery_v24.py` exercises relocated pending transitions,
candidate preservation, foreign/stale input refusal, history-flush failure,
ordinary continuation after journal replacement, actual process death after
marker publication and the CLI handoff. These are protocol tests; they do not
establish physical power-loss durability.

`test_artifact_locations_v23.py` exercises two source disks built into separate
partial staging sets, aggregation into one destination, actual copy/readback of
both groups, unavailable staging, repeated recovery-kit costs and corrupted
payload refusal during external registration. `test_staging_v23.py` exercises
same-filesystem accounting, separate capacity-domain models with real build and
readback I/O, interrupted reservations and stable retry, changed revision refusal,
original-source removal and nondestructive reservation release. Domain models
do not claim physically separate drive qualification.
