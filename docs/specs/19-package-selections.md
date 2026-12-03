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
`staging_allocate`, `allocate`, `collection_allocate` and `copy`, including their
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
services receive the full checked closure. Allocation reports retain concrete
per-medium copy groups for their existing handoff; these reports are not replaced
with a truncated or silently broadened list.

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
