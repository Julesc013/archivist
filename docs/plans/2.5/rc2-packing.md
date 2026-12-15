# Which files belong together?

Proposed RC2 behaviour for new automatic plans, 15 December 2026. See the [decision](rc2-reset.md), [baseline replay](../../validation/rc1-field-replay.md) and existing [capacity contract](../../specs/05-capacity-and-planning.md). The model below uses decimal MB for a small demonstration. Do not silently change workspace defaults to these values.

## The example to implement first

Set minimum 100 MB, target 200 MB, maximum 400 MB, ordinary uncompressed PAX TAR. Exact lengths below are synthetic reconstructions of rounded labels.

| Recorded group | Files | Logical bytes | RC1 | Proposed payload |
| --- | ---: | ---: | --- | --- |
| Misc Archive | 73 | 342,700,000 | Ready | Misc Archive |
| Test Archive | 285 | 135,200,000 | Ready | Test Archive + 2 groups |
| Root files | 12 | 1,420,000 | Small | Test Archive + 2 groups |
| System Volume Information | 2 | 88 | Small | Test Archive + 2 groups |
| Root and three directories | 0 | 0 | Metadata | Required directory package |

First combine the 12 root files and two tiny files. At 1,420,088 bytes they still miss the minimum. Test Archive can take them under target. Misc Archive could take them under the maximum but would move further above target. The revised result is **299 files at 136,620,088 bytes and 73 files at 342,700,000 bytes**. The manual RC1 equivalent budgets 137,469,952 and 342,897,664 bytes respectively, plus 20,480 for directory metadata. The two payloads remain separate. No source file moves on disk. The combined group carries each original relative path.

The figure is 88 **bytes** in the picture. Add a separate 88 **MB** case to guard against optimising for the photo. Do not special-case directory names, infer a system-folder exclusion or silently change scope based on accessibility.

## Inputs and invariants

- Minimum is a soft logical payload goal. Target is a preferred package size. Maximum is a hard package budget. Require ordered values, integer bytes, explicit units, the existing maximum range and no hidden rounding. A whole project may exceed target while fitting the hard ceiling. Minimum zero disables ordinary minimum-driven absorption.
- The current explicit `merge_below` threshold takes precedence for identifying pooling candidates if nonzero. Keep its meaning distinct from the minimum used for reporting. Show the effective value and its effect on small groups. Preserve `keep_whole` as a cohesion threshold. An explicit split, pinned boundary, manual group or exact selection is not undone by a later automatic step.
- Compute using actual per-member conservative cost and **one** package allowance per result. In the baseline fixture, merging two data budgets saves one 10,240 byte allowance. Recalculate from canonical members and preservation input before admitting a result. Never infer fit from compressed predictions, nominal tape capacity or rounded labels.
- Keep observed logical bytes, estimated archive cost, encoded size, actual destination footprint and remaining space separate. Compute media fit afterwards with manifests, receipts, optional parity, control files, directory closure, reserve, file limits and required replicas. A good logical grouping does not alone prove media fit.
- Keep one scan and namespace per payload. Require matching codec and level, compatible policy, preservation and destination restrictions and no explicit separation rule. Resolve automatic codec choice deterministically before pooling. Show a suggested reassessment for incompatible encoding. Never silently change an explicit codec. Never group metadata with data.

## Deterministic construction

1. **Make units.** Walk recorded observations bottom up. Keep whole fitting subtrees and each fitting direct-file group cohesive, including at the root. Descend into overlarge subtrees and split direct files along existing deterministic boundaries when required. Block one file whose conservative cost exceeds maximum. Track the original unit identity and parents, including zero-length ordinary files. Empty directories follow the metadata path.
2. **Pool siblings.** Within each compatible partition visit small units by descending budget, then canonical source-relative path and stable membership identity. Include direct/root groups in the same pool as eligible children. Prefer an open small bin that reaches the minimum, then one staying under target, then lowest absolute distance to target, then stable identity. An above-target, within-maximum union is allowed. For 3.0, once a pool clears the threshold keep it open to further compatible small siblings up to the target. An existing whole project at or above the threshold stays separate. Keep the constituents of unresolved pools so a leftover can be reconsidered.
3. **Propagate unresolved units.** Move only unresolved pools up to the nearest ancestor. Repeat sibling pooling. Do not split a healthy project or collapse healthy siblings just to reduce count. At the source boundary consider compatible remaining small pools together before looking for larger hosts.
4. **Absorb the remainder.** Prefer the nearest eligible established host within the maximum. Within a locality prefer at/below target, then closest to target after adding, then canonical identity. Evaluate both earlier and later neighbours, including above-target candidates with spare hard capacity. Recompute after every placement. If a combined pool cannot fit anywhere, reopen its original cohesive units once. In this split case only, process the largest unit first and prefer the tightest local fit up to the maximum. This preserves larger gaps for the remaining combination. Preserve any unresolved remainder. Recombine compatible leftovers if they still fit. Never loop on the same unsatisfied assignment or claim global optimality.
5. **Explain exceptions.** Enumerate compatible hosts across the source before saying no direct fit. A small result needs a reason and an action. Possible reasons include entire source below minimum, effective user policy, pinned group, incompatible settings, different source or insufficient headroom. If a bounded search stops short, say the search is incomplete. Distinguish this from a proven impossibility. A blocked file is a failure, never a normal small result.
6. **Persist once.** Assign package IDs in canonical order after grouping. Store membership, reason, anchors and effective settings using existing compatible fields. Validate exact coverage with both counts and a set comparison against eligible node identities. Include all required directories exactly once logically. Reconcile exclusions, unresolved entries, lineage and fingerprints. Recheck cost in finalization. Publish one immutable revision, or roll back on cancellation, inconsistency or storage failure. Retain all prior records and stale any superseded allocation or approval.

Implement candidate lookup over indexed, disk-backed summaries of provisional groups. Index by compatibility, ancestor and remaining capacity. Avoid repeatedly walking file members, materialising entire trees in JavaScript or doing all pairs on a million-entry inventory. Instrument pool size, examined hosts, memory, scratch, transaction duration and cancellation latency. Keep the reference oracle independent from production helpers. Require identical grouping by normalized path across enumeration orders. Across fresh observations compare semantic grouping, since a new observation identity may change the fingerprint.

## 3.0 amendment after the million-file run

16 December 2026. Closing a pool at the minimum produced 1,000 payloads for 10,000 compatible 1 GB directories under the ordinary 10 / 100 / 200 GB policy. Treat the minimum as an eligibility threshold, not a preferred end size. Give a still-small sibling pool first chance, then continue filling a combined local group up to the target including overhead. Only unresolved remainders may go above target to avoid a stranded group. A genuinely intact project remains intact. Under the demonstration policy, 38 directories of 10 MB form two groups of 19. An additional intact 100 MB project stays separate. Revalidate independent coverage, directory costs and repeated plans. The initial measurement remains in the [workshop evidence](../../../review/workshop/acquisition.jsonl).

## Additional acceptance examples

Unless specified, use 100 / 200 / 400 MB. Numbers represent payloads with room for overhead except at explicit budget boundaries. Check identity sets, costs and reasons as well as counts.

| Input | Required result |
| --- | --- |
| 60 and 45 MB sibling folders plus a healthy 160 MB project | 105 MB combined siblings. Leave the healthy project intact. |
| 88 MB, 2 MB and a 150 MB host | 90 MB still small. Absorb to 240 MB even though above target. |
| Two smalls of 40 and 30 MB, hosts with only 45 and 35 MB budget free | Reopen the 70 MB group and fit each constituent separately if exact costs allow. |
| 20, 30 and 40 MB with 345 and 350 MB hosts | The 90 MB remainder cannot move whole. Put 40 with 350 and 20 + 30 with 345, allowing for TAR overhead. |
| 20 MB remainder, one compatible 390 MB host | Leave 20 MB with a capacity reason. Never exceed the limit. |
| 10, 15 and 25 MB, no host | One 50 MB package with whole-source explanation. |
| Two healthy projects of 120 and 130 MB | Keep separate even though one output is possible. |
| Uncompressed and gzip or two different explicit levels | Keep boundaries. Explain any undersized group. |
| Equal candidates, names with Unicode, same paths on different disks | Deterministic tie break. Never merge across observations. |
| Cost exactly equal to maximum, then one byte over | Accept equality. Refuse overage even if logical content appears to fit. |
| Empty directories, zero-length files, one oversized file, very long paths | Preserve directories and empty files. Include headers. Report oversized payload as blocked. |
| A manual split followed by a compression edit, undo and reopen | Keep the split until explicit regroup. Each saved edit and undo creates a child revision. Prior plans replay unchanged. |

For tiny generated cases exhaustively enumerate legal combinations and report avoidable small groups, missed direct fits and tie breaks. A single legal direct absorption left behind under the default rule is a defect. A better globally rearranged solution is a quality metric unless required by one of these cases. Establish caps from paired measurements before optimising.
