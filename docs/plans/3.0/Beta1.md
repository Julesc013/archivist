# Beta 1 software prerelease

28 December 2026 · 3.0.0-beta.1 · Use disposable inputs only

[Delivery gates](Delivery.md) · [Qualification commands](../../guides/qualification.md) · [Development results](../../validation/README.md#current-development) · [Through RC 1](RC1.md)

Use the complete commit, workflow run and attempt, package digests and
per-host reports for each decision. The display version alone cannot
distinguish rehearsals. Keep the ZIP, TAR.GZ, wheel and source distribution
from one run together. Record failures and skips, including any host that
never started. A replacement commit needs its own evidence.

## Scope for publication

This beta targets a disposable, mounted-folder backup and independent
restore. Use a fresh workspace and at least one separate copy of anything
important. A device catalogue, a mounted path or a simulation alone cannot
qualify a specific controller or medium. This decision narrows the scope
of earlier checklists. It changes no automated release gate.

| Decision | Evidence and limits |
| --- | --- |
| Require before upload | Exact main checkout, all native and browser jobs, packaging, negative cases, handoffs, resource observations, release assembly and independent recovery. See the [workflow](../../../.github/workflows/test.yml). |
| Require after upload | Download all eight assets, check channel and hashes, reinstall and recover. A tag alone is insufficient. |
| Keep explicit | The ordinary content profile does not guarantee native metadata across platforms. In the preceding run, seven Windows cases reported mode or time differences. Read the current receipt, including expected refusals, before choosing a policy. |
| Carry to Beta 2 | Additional low-space, delayed write and interruption cases on native filesystems, remaining placement exceptions, metadata diagnostics and operator ergonomics. Keep failures reproducible and fix any loss, wrong target or false completion immediately. |
| Observe when available | Real keyboard, speech and touchscreen sessions. Automated focus, emulation and speech traces remain separate evidence. User feedback is welcome and optional. |
| Before RC 1 | Physical controllers and media, power removal, realistic contention, clean-system recovery and actual human operator checks. Keep original media and earlier readers. |

## Candidate checklist

| Gate | Software evidence to check | Stop if |
| --- | --- | --- |
| G0 and G1 | [Default launch and operation coverage](Delivery.md#decision-gates), [operation registry](operation-surfaces.csv), native and browser reports | An action runs before review, a changed request reuses approval or a client changes the meaning of a command |
| G2 | [Independent recovery](../../guides/qualification.md#bounded-adversarial-and-cross-host-checks), external format fixtures and both selection sizes | A supported member needs the original application or workspace, an unsupported profile succeeds silently or restored contents differ |
| G3 | [Offline AP2 replay](../../guides/qualification.md#replay-a-saved-project-from-an-earlier-build), exact-fit and fragmented plans, mixed writer results | A source is silently reattached, an edit changes an unrelated group or an entry is lost or duplicated |
| G4 | [Extracted desktop](Delivery.md#portable-desktop-evidence), native launch, accessible names, browser layouts and the operator check below | A user cannot identify or complete an essential action, hear a state change or recover focus |
| G5 | 39 cross-host outcomes, nine portable plan and project handoffs, [interruption and volume orders](../../validation/3.0-alpha-reporting-and-restore.md), source-free field restore | A partial result looks complete, a retry duplicates an accepted write or an unapproved metadata difference remains |
| G6 | [Software scale cases](Delivery.md#software-scale-evidence), full-storage, low-headroom and simulated media tests | A count wraps, a decision uses a sampled estimate as a guarantee or a failed write loses accepted work |
| G7 | [Release rehearsal](../../guides/qualification.md#sealing-a-release), installation, interruption, rollback and independent reads of assembled packages | A job is missing, a checkout differs, a staged digest changes, or the consumer receives the wrong reader |

The 100 GB working-space target for a billion files remains an experiment.
Record actual costs and unsupported cases. Keep capacity arithmetic, empty
files, sparse allocation and sustained physical I/O separate.

## Operator check on a fresh extraction

Use the candidate ZIP on each intended desktop. Record its digest, the full
commit from `python archivist.py --json doctor`, OS, browser, input device,
screen reader and versions. Use a fresh profile and the same disposable tree
for every trial. Include Unicode names, empty directories and enough data
to observe progress. Follow the [quickstart](../../guides/quickstart.md).

1. With the reader running, launch from outside the extracted directory.
   Navigate with the keyboard. Read the workspace path, proposed writes
   and review buttons. Cancel the first scan. Check focus returns to the
   caller and the Jobs list has no submitted scan.
2. Approve two distinguishable scans. In [Jobs](../../guides/durable-jobs.md)
   identify their actions, identifiers and states. While one runs and the
   other waits, listen through several updates. Pause the active one where
   offered. Distinguish the request from its acknowledgement. Confirm focus
   stays on the selected control and polling does not repeat unchanged text.
3. Take only the browser tab offline with its developer tools. Restore
   connectivity, reconnect to the same workspace and compare both job IDs
   with the CLI. Leave focus on Pause once, then repeat and move focus to
   Details and events before reconnecting. Confirm the first control regains
   focus only in the first case. Resume or reconcile as offered. Confirm there
   is one final outcome per attempt, including after cancelling a queued job.
4. Repeat the review at 200% browser zoom and a narrow window. Reach all
   controls without losing text. Try a physical touchscreen where available.
   Record emulation separately. Navigate onto a later destination page,
   return and verify the original choice before writing.
5. Save the project, reopen it with sources disconnected and check the
   selected plan. Reconnect disposable inputs only for approved reads.
   Build, copy, verify and use the supplied reader to recover a selection
   and the full set to separate empty locations. Compare independently.
6. With one bay, use **Copy from here** to make a complete intermediate.
   Review its identity and space. Swap the original for a different
   disposable target and repeat from the intermediate. Confirm that
   pointing at the old path on the wrong volume stops the operation.
   Recover from the final copy alone and compare with the original list.

For each step retain the observed words, focus destination, expected and
actual state, any discrepancy and a reproducible case. Use **pass**, **fail**
or **unobserved**. A browser accessibility tree alone cannot demonstrate
actual speech. Record unsupported devices explicitly.

## Decision

Use the numbered [GitHub prerelease](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1)
and its receipt to identify the published bytes. A main-branch release
run must qualify its own checkout. Start Beta 2 on dev after readback.
Keep unchecked operator items marked unobserved until performed.
[Physical qualification and the real backup pilot](RC1.md) come later.
Preserve originals and all earlier recovery paths.
