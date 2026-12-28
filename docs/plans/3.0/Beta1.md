# Beta 1 candidate acceptance

28 December 2026 · Unpublished · Use disposable inputs only

[Delivery gates](Delivery.md) · [Qualification commands](../../guides/qualification.md) · [Development results](../../validation/README.md#current-development) · [Through RC 1](RC1.md)

Use the complete commit, workflow run and attempt, package digests and
per-host reports for each decision. The display version alone cannot
distinguish rehearsals. Keep the ZIP, TAR.GZ, wheel and source distribution
from one run together. Record failures and skips, including any host that
never started. A replacement commit needs its own evidence.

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

Keep the candidate on dev until the software evidence is complete and the
prerelease is approved. A main-branch release run must qualify its own
checkout. Check all eight downloads and the reader after publication.
[Physical qualification and the real backup pilot](RC1.md) come later.
Preserve originals and all earlier recovery paths.
