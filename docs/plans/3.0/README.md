# Archivist 3.0

**[Beta 2 consolidation](Beta2.md)** · [Beta 3 transfer and interchange](Beta3.md) · [Beta 1 release scope](Beta1.md#scope-for-publication) · [Development queue](../../../TODO.md) · [Cumulative release plan](../../../ROADMAP.md)

Resume from [the current integration decisions](ScaleQualification.md) and the [development queue](../../../TODO.md). Retain the [portable launch test](Implementation.md#original-launch-regression). Keep the accepted interaction design. Build the real client against the application services. A beta allows changes to pre-stable contracts while retaining the full standard of proof for every claimed result.

| Question | Authoritative document |
| --- | --- |
| What gets saved, cached, replayed and reclaimed? | [AP2/12, the editable project and its resource limits](AP2.md) |
| How much detail should a project retain and how reliable is a tape estimate? | [Inventory, RAM, save and import, compression and filesystems](WorkingData.md) |
| Which catalogue and verification changes come next? | [Implementation order, source reads and calculator](IndexExecution.md) |
| How should scans, revisions and large archives scale? | [Catalogue design, algorithm choices and limits](ScaleArchitecture.md) |
| What did the scale trials change? | [Scale-first review and proposed development builds](ScaleReview.md) |
| What belongs to each beta? | [Roadmap](../../../ROADMAP.md) |
| What comes first, and what survives the reset? | [Implementation order and reuse](Implementation.md) |
| Which prototype decisions transfer to production? | [Foundation and compatibility experiments](Foundation.md) |
| What must users see and approve? | [Desktop, CLI and workflow](Interface.md) |
| How are identities, archives and device operations represented? | [Application and storage contracts](Contracts.md) |
| What has to pass? | [Delivery and release evidence](Delivery.md) |
| What has actually passed? | [Validation ledger](../../validation/README.md) |

## Working references

- [Design workbench](../../../review/workbench/README.md) and [offline test procedure](../../../review/workbench/README.md#reproduce-the-checks). The simulator runs without the product. Never use its fixtures or simulated receipts as runtime defaults.
- [Source ownership](ownership.csv), [existing operation surfaces](operation-surfaces.csv), [draft command grammar](commands.psv), [format and medium profiles](profiles.json), [provider trial observations](format-trials.json). Baseline inventories describe the comparison point. Re-audit when their inputs change.
- [Field cases](field-cases.csv), [physical worksheet](workshop-record.csv), [work packages](scope.psv), [historical mapping](historical-routing.csv). A gate indicates where to verify a requirement. No inherited status closes a beta gate.
- The three retained annexes are source records for [packages](annexes/15-release-backlog.csv), [requirement IDs](annexes/12-requirement-trace.csv) and [prior IDs](annexes/17-prior-requirements.csv). Resolve historical paths against their recorded revisions or the [pre-cleanup tree](https://github.com/Julesc013/archivist/tree/631933f2593560d9dd2d6a22f6d059d360c9b2eb). Dates and targets in those inputs belong to their original context.

## Historical material

The current plan supersedes earlier release sequencing. See the immutable [previous plans and decision register](https://github.com/Julesc013/archivist/tree/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans), [design studies and screenshot gallery](https://github.com/Julesc013/archivist/tree/631933f2593560d9dd2d6a22f6d059d360c9b2eb/review) and [earlier review methods](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/3.0/Workshop-Decision.md#engineering-review-used-for-this-decision). Preserve released readers, qualification records, golden inputs and regression tests. The existing [2.x contracts](../../specs/README.md) describe the control, with no requirement for 3.0 to reproduce its interface.
