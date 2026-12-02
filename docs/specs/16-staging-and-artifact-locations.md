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

## Evidence

`test_artifact_locations_v23.py` exercises two source disks built into separate
partial staging sets, aggregation into one destination, actual copy/readback of
both groups, unavailable staging, repeated recovery-kit costs and corrupted
payload refusal during external registration. Staging pool placement and
retention policy are specified below as those execution increments land.
