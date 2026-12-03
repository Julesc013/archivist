# Jobs in the local interface

**Jobs** keeps accepted work visible after a browser tab is closed or the service
restarts. It lists the newest records first, with older pages available. Each
record shows its operation, settings revision, attempt count, recorded state,
active-step progress and any waiting reason. Progress with an unknown total is
indeterminate; it is not an invented percentage.

| Displayed state | Operator action |
|---|---|
| Queued | Wait, request Pause, or request Cancel |
| Running | Observe progress; Pause/Cancel request a safe stop |
| Running · pause/cancellation requested | Wait for the worker to acknowledge a safe checkpoint |
| Paused | Open **Review recovery** before another attempt |
| Waiting | Reconnect or resolve the stated resource condition, then review recovery |
| Interrupted | Inspect retained evidence and recovery guidance; there is no automatic replay |
| Failed or cancelled | Read the failure and partial-work evidence before considering retry |
| Complete | Inspect the result; completion is not physical tape qualification |

**Details and events** opens the stored arguments, effective settings, attempt
history and bounded event pages. These are evidence records; a retained path does
not prove a disk is connected now. A successful settings or indexing operation
does not verify archive payloads.

**Review recovery** first requests a reconciliation report. If its current
evidence permits retry, the dialog offers **Retry this job**. That separate action
creates a new attempt using the original frozen arguments and rechecks approval
and ownership. Changed source/destination identity or review evidence may require
a new operation. Existing completed packages remain subject to verification.

Pause and cancellation cannot physically reverse completed tape writes. They
request a checkpoint; the displayed state changes only after the worker records
what happened. A network failure after a control request leaves acceptance
uncertain. Refresh Jobs and inspect the record before sending it again. The page
does not automatically repeat a control or replay stopped work.

The four workflow pages remain **Sources → Plan → Archive → Recover**. Use Jobs
for the cross-cutting execution history and [Settings](settings.md) for defaults.
