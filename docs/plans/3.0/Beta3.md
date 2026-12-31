# Beta 3 · transfer and interchange

Build on the [Beta 2 consolidation checks](Beta2.md) and the published [Beta 1 kit](Beta1.md).
Preserve the existing two-copy route when a whole selection fits.

## 1. Guide a transfer through one drive bay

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

## 2. Separate a write from later verification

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

## 3. Extend formats and devices behind the same workflow

Add legacy readers, related codecs, BagIt interchange and sequential-media
profiles in independently testable increments. Require a known fixture,
a missing-provider case, clean recovery and explicit fidelity limits for
each advertised capability. Keep disabled hardware paths labelled.

Continue with the [cumulative roadmap](../../../ROADMAP.md) and [RC 1 acceptance sequence](RC1.md).
