# Archivist 2.x delivery and historical 2.4 review

## Current compatible delivery plan

The owner's 6 December 2026 revision continues Archivist 2 now and defers the
breaking 3.0 implementation. Read:

- [Full stabilization and practical workflow plan](compatible-2x-delivery-plan.md).
- [Active 24-package implementation backlog](compatible-2x-backlog.csv).
- [Disposition of all 69 earlier parent tasks](compatible-2x-trace.csv).

Recommend finite **2.4.3** maintenance followed by focused compatible **2.5.0**
file execution/export/handoff features; further patches follow actual findings.
Retain AP20, current readers/workspaces/commands and supported runtimes.
The [3.0 design](../3.0/README.md) remains a future proposal. Earlier final-V2
sequencing is superseded; no implementation is claimed by this planning update.

## Original review checkpoint

Start with the [review and proposed development plan](archivist-2.4-review-and-plan.md).

The [backend/storage/recovery audit](backend-storage-recovery-audit.md),
[UX/progress/performance audit](ux-progress-performance-audit.md) and
[filesystem research](filesystem-research.md) retain the detailed findings.
[Evidence and portable reproducers](evidence/README.md) record the reviewed 2.3.0
baseline and the follow-up checks. [TODO](../../../TODO.md) owns N24 acceptance IDs.

That review checkpoint changed documentation and review evidence only. It was not
a 2.4 implementation, release, or new filesystem/hardware support claim.

## Subsequent accepted patches

- [2.4.1 write protection](write-protection-2.4.1.md).
- [2.4.2 operation transparency and hardening](operation-transparency-2.4.2.md).
- [Published qualification and development records](../../validation/README.md).

- [2.5.0 execution/handoff implementation](2.5.0-execution-handoff.md) — proposed compatible minor; acceptance and sequencing.
