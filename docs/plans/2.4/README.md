# Archivist 2.4 review package

This directory preserves the historical 2.4 review and accepted patch plans.
For current sequencing, use the [project-wide overhaul plan](../3.0/README.md)
and [release plans](../3.0/Release-Plans.md): 2.4.3 is the final planned Archivist 2
release; transition work folds into 3.0 by default, with a public 2.5 only for a
documented independent purpose. Earlier 2.4.4/2.4.5 scheduling is superseded.
The original findings, acceptance requirements and qualification evidence remain
historical records, not claims that the new plan is implemented.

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
