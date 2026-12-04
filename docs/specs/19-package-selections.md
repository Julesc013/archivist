# Frozen package selections

A selection receipt records exact logical scope for one immutable saved plan.
It carries no write approval and does not establish that an archive set is
present, verified, complete or safe to reclaim.

## Receipt and read operation

`package_selection` accepts `plan_id` and a `criteria` object. An omitted or empty
criteria object explicitly selects the entire plan. Optional criteria intersect:

| Criterion | Meaning | Bound |
|---|---|---|
| `snapshot_ids` | Packages owned by these source observations | 1–256 unique IDs |
| `package_ids` | Explicit packages from this plan | 1–512 unique IDs |
| `query` | Case-insensitive literal substring in package ID or anchor | 4,096 characters |
| `kind` | `data` or `directories` | One value |
| `selection_id` | Exact immutable membership retained by an allocation | One opaque reference, exclusive of other criteria |

The literal search uses the same SQLite `LOWER`/`INSTR` semantics as the paginated
package view. `%` and `_` never expand as wildcards. Criteria and the complete
receipt are each bounded to 64 KiB. Explicit empty lists, unknown fields, foreign
IDs and a zero-match result are refused; none silently expands to all packages.

Every selected source observation contributes its required directory-metadata
packages. The ordered union is exact and contains each logical package once,
including when a metadata package also matches the original criteria. SQL joins
and cursor iteration produce the coverage digest without collecting all package
rows in Python or fetching client-side pages.

`ArchivistPackageSelection/1` contains:

- `plan_id` and the saved immutable `plan_fingerprint`.
- Normalized, sorted `criteria`.
- `matched_count`, `package_count` including closure, and `metadata_count`.
- Distinct `source_count`, `snapshot_count` and `namespace_count`.
- `package_digest`, binding ordered package IDs, logical membership identities,
  source observations, namespaces, codec/settings, sizes, counts and plan status.
- `selection_digest`, covering the complete deterministic receipt above.

The receipt has no creation timestamp, so identical current criteria and plan
state produce identical bytes. A plan revision produces a separate receipt.
Changes to metadata ownership, namespace, package recipe, membership or the saved
plan fingerprint invalidate an earlier receipt. Receipts are JSON evidence;
the digest is not a signature or an authorization token.

## Execution and review boundary

`resolve` rechecks the receipt against current saved rows before adapting its
exact package IDs to existing archival services. `build`, `staging_build`,
`staging_allocate`, `allocate`, `collection_allocate`, `freeze_allocation` and `copy`, including their
preflight operations, accept the complete receipt in `selection`. Supplying both
`selection` and a package-ID list is refused. The operation plan must equal the
receipt plan; copy additionally checks the source catalogue's plan ID and
fingerprint, then retains its ordinary sealed-reference and destination approval
binding. Selecting packages never creates permission to substitute another set.

Direct CLI, queued CLI and GUI all resolve through the same Application boundary.
A queued intent and the operation history keep the compact receipt, not an
expanded list derived by the client. Re-resolution occurs inside the executing
store and before archival execution. Existing approvals still bind exact selected
packages, paths, identities, recipes and preservation choices.

Preflight and execution projections with a receipt omit package-ID arrays longer
than 100 entries and mark `<field>_omitted=true` plus `<field>_count`. The complete
receipt, exact coverage counts/digests and approval remain visible. Internal
services receive the full checked closure. Ordinary allocation reports retain
concrete per-medium copy groups. The explicit `freeze_allocation` operation
described below replaces large client handoffs with checked stored membership;
a displayed preview never becomes execution input.

The receipt creation and verification scan is cursor-based. Existing build/allocation services still
materialize some selected package arrays; this service alone does not claim a
complete streaming rewrite of those workflows.

The CLI exposes the same read operation:

```sh
python archivist.py package-selection PLAN_ID --snapshot SNAPSHOT_ID --json
python archivist.py package-selection PLAN_ID --query 'literal%_' --json
python archivist.py package-selection PLAN_ID --json > selection.json
python archivist.py build PLAN_ID --selection selection.json --output /path/to/staging --yes
python archivist.py copy /path/to/staging --selection selection.json --destination DESTINATION_ID --yes
```

A cancelled computation does not save a partial receipt or execution authority.
Selection is a heavy read that can run through the durable job interface. The
plan's existing membership validation, write approvals, source-change checks,
capacity rules and archive catalogue bindings remain operation responsibilities.

## Stored allocation groups

`freeze_allocation` accepts the existing allocation inputs (`plan_id`, `media`,
optional `bundle` and `preservation`, and optional complete `selection`) plus
`collection: true` to discover the plan's available registered staging sets.
It performs the existing allocator, then retains each exact complete group in
`frozen_selections` and `frozen_selection_members`. This is an explicit workspace
write and queueable operation. It writes no archive or destination and grants no
execution approval. Ordinary `allocate` and `collection_allocate` remain read-only.

Membership rows are keyed by selection and package; a compact receipt references
them through the exclusive `criteria.selection_id`. There is no package-count
ceiling imposed by a client JSON body. Cursor checks bind every member's immutable
plan, namespace, recipe and coverage, and the saved header and receipt are checked
again on resolution. Identical checked memberships reuse the same reference.
Missing, changed, foreign or oversized saved evidence is refused. Incomplete
metadata closure is refused rather than adding packages after capacity planning.

`ArchivistFrozenAllocation/1` reports show at most 100 IDs per package-list field,
with exact `<field>_count` and numeric `<field>_omitted` counts. Each usable group
has its complete selection receipt and an `ArchivistAllocatedGroup/1` binding:
plan ID/fingerprint, selection digest, source bundle, planning medium label,
measured/estimated size basis, allocated bytes and binding digest. The explicit
`payload_verified: false` and `execution_approved: false` distinguish allocation
evidence from current source readback or permission to copy. Only a complete
measured group with a source bundle has `copy_ready: true`; estimates remain
planning evidence. A medium label does not identify a mounted cartridge.

All new group references and their operation result commit together. The short
membership publication transaction obtains write intent before its first read,
so concurrent progress journaling cannot invalidate a deferred read snapshot.
Cancellation or any later group failure rolls back every new reference. Existing
checked references remain immutable evidence. Imported references remain subject
to current local catalogue and destination checks, as other imported evidence is.

The GUI uses frozen group receipts for measured copy handoffs; it sends the exact
receipt, source path and expected plan into ordinary fresh copy review. CLI users
request the same workspace evidence explicitly:

```sh
python archivist.py allocate PLAN_ID --media media.json --bundle /path/to/staging --freeze-selections --json
python archivist.py allocate-collection PLAN_ID --media media.json --freeze-selections --json
```

The receipt inside a chosen group can be saved as `selection.json` for the
existing `copy --selection` command. Copy still validates current source contents,
the full closure, output identity and capacity and requires its current approval.
