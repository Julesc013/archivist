# Beta 2 work order

Start from [Beta 1](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1).
Keep that kit, its receipt and each archive's own reader. A report from a
later build must include its commit. Accept user observations when available.
The following tests can run without them.

## 1. Keep recovery working across upgrades

Run the [two-version check](../../guides/qualification.md#upgrading-from-a-published-kit)
with the published ZIP as the earlier input on all three native desktop hosts.
Use the [offline replay](../../guides/qualification.md#replay-a-saved-project-from-an-earlier-build)
to compare the entire unbound project against the original handoff. Keep
the earlier projects and change only disposable imports. Interrupt a
save, exhaust the workspace and verify the last committed revision before
retrying. Record permission, timestamp and attribute differences separately
from recovered bytes. Revisit subtree and residual placement only with
exact coverage and previous-revision checks.

## 2. Guide a transfer through one drive bay

The [isolated test](../../../review/scale/portable_media.py) can already
transfer 12 MiB of data through 10 MiB of scratch using three pairs of
checked copies. The test controls the attachments and releases ephemeral
test mounts. The application still needs scheduling, durable progress and
a reviewed way to reclaim space. Use these steps in the existing Copy task.

1. Start from a checked replica. Bind each turn to its original source
   receipt, catalogue, selected package IDs and required directory metadata.
   Compute fit from measured objects, reader, seals, protocol costs and
   reservations in the existing copy review. Keep a large set pageable.
   If the next complete unit cannot fit, name the limiting object and gap.
2. Read the selected group into an intermediate. Reopen its sealed catalogue
   and complete readback before asking for the other disk. Persist which
   disk is needed next. Changing a path alone cannot identify a medium.
3. On the next attachment, review the final destination again. Check for
   an existing matching copy and reverify it on retry. Never count a
   second registration of the same disk as an independent copy.
4. Retain the intermediate through successful destination readback. Require
   independent recovery evidence before offering retirement. Leave unrelated
   files, uncertain partials and original media alone. Prove every payload
   exactly once in the final selection and account for replicated metadata.

Exercise removal before and after each publication, a stale mount with a
plausible path, an unavailable destination, a failed reader and a restart
with lost UI state. Compare CLI, HTTP and desktop results against one job
record. The next action should be specific, such as **Connect disk B** or
**Retry verification**. Keep command preview available before writes.

## 3. Separate a write from later verification

Continue to read copies back immediately by default. A later check needs
positive evidence for the original medium, immutable receipt, selected
catalogue and all dependencies. Design the stored state, interruption
rules and independent reader together before allowing a deferred write.

| Observed state | What the operator can rely on |
| --- | --- |
| Planned, waiting or interrupted | Only the recorded plan or restart point. No verified copy exists from this attempt. |
| Written, readback outstanding | A location to check. Exclude it from verified counts, source promotion and retirement. |
| Contents checked, protection degraded | Show which protection failed and preserve the evidence. Keep other copies. |
| Fresh readback on the intended medium | Record a new event. Retain the original receipt and apply separate retention, identity and durability requirements. |

Withhold a package or parity volume, replace a disk at the same mount,
change a receipt and force a delayed write failure. None may turn into a
success on refresh. For mounted tape, keep finalization and post-remount
checks distinct from ordinary file readback.

## 4. Extend formats and devices behind the same workflow

Add legacy readers, related codecs, BagIt interchange and sequential-media
profiles in independently testable increments. Require a known fixture,
a missing-provider case, clean recovery and explicit fidelity limits for
each advertised capability. Keep disabled hardware paths labelled.

## Dependencies through RC 1

- **Beta 3** uses the transfer journal for rolling staging, bounded parallel
  devices and shared space. Reconcile incremental scans against fresh scans,
  handle snapshot loss, and extend native metadata, image, optical, LTFS
  and repository workflows.
- **Beta 4** extends the same membership and dependency records to segments,
  multi-volume coverage and independent encrypted recovery. Require clean
  recovery and distinct outcomes for missing parts, keys and media order.
- **Before RC 1**, run the [physical rehearsal](RC1.md) with expendable
  media, including power interruption, reconnects, other disk activity on
  separate devices and restoration on a clean host. A real-data pilot keeps
  the originals. A stable release requires its own decision.

Use the [cumulative roadmap](../../../ROADMAP.md) for the full scope and
[active queue](../../../TODO.md) for unresolved work. Any data loss, wrong
target or incorrect verification result takes priority over added features.
