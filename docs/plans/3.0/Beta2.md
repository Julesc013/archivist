# Beta 2 work order

**Consolidate the published [Beta 1](Beta1.md) workflow.** Keep the reader,
formats, command names and existing recovery routes. Hold new capabilities
for [Beta 3](Beta3.md). Leave working Beta 1 installations available.

## Reproduce the failure first

Start with a fresh extraction and disposable files. Record the exact build,
host, original action and first incorrect result. Preserve the original
workspace and use a separate copy for each trial. Run the [smallest relevant
check](../../../CONTRIBUTING.md#local-checks), then the full workflow.

| Exercise | Required result |
| --- | --- |
| Reopen a workspace with an old or removed selection, or a failed scan. Switch away and back. | The shell opens. The remaining valid choice survives. An incomplete observation cannot become a plan by accident. |
| Close the source after scanning. Browse files, amend a plan, import a listing, close and reopen. | New revisions leave earlier membership intact. The first archive has a file preview. A new observation starts at its root. |
| Disconnect control storage or supply another collection at its path. Repeat with queued work. | Stop before accepting a different collection or creating an empty one. Restore the original, recheck progress and reconcile the original job. |
| Stage, interrupt publication, reconnect and retry. Change a target and exhaust working space. | Recheck identity, approval and free space. Keep existing bytes, original errors and the last committed receipt. |
| Copy, check, remove the source and restore with the independent reader. | Compare names, bytes and recorded metadata. State every omission. Test old and new kits separately. |

## Simplify where the evidence supports it

- Keep one owner for each decision in the application. The CLI and desktop
  submit the same operations. Keep the standalone reader independently usable.
- Prefer an existing query, validation rule or state transition to a parallel
  path. Measure requests, database statements, resource use or test time on
  the same fixture. Preserve cancellation, interrupted work and a clear error.
- Remove unreachable internals after checking callers and saved projects.
  Any public deprecation needs a replacement, a migration example and a
  recovery test against the old data. No public deprecation is scheduled.

## Verify the upgrade and the exact candidate

Run the [two-version check](../../guides/qualification.md#upgrading-from-a-published-kit)
with the published ZIP as the earlier input on all three native desktop hosts.
Use the [offline replay](../../guides/qualification.md#replay-a-saved-project-from-an-earlier-build)
to compare the entire unbound project against the original handoff. Keep
the earlier projects and change only disposable imports. Interrupt a
save, exhaust the workspace and verify the last committed revision before
retrying. Record permission, timestamp and attribute differences separately
from recovered bytes. Revisit subtree and residual placement only with
exact coverage and previous-revision checks.

Run the [delivery checks](Delivery.md) against the candidate on every
declared host. Keep the [open investigations](../../../TODO.md#first-work-on-dev)
visible. A wrong target, missing data, false verification or an unrecoverable
published set blocks promotion. Record skips and unsupported hardware separately.
