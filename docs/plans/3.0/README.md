# Archivist 3.0 design and delivery

**16 December 2026 · [3.0 RC1 implementation handoff](rc1/Implementation.md)** · [Plan](rc1/README.md)

[Try the four HTML reviews](../../../review/rc1-design/README.md) · [Scope and evidence gates](rc1/Delivery.md) · [Interaction contract](rc1/Interface.md) · [Archive and device contract](rc1/Contracts.md)

The implementation handoff records the accepted design and takes precedence over earlier planning assumptions. The documents below explain the development baseline. Qualification and release decisions remain separate.

## Earlier development agreements

[3.0 implementation agreement · 16 December 2026](Workshop-Implementation.md)

**15 December 2026 · [Workshop decision](Workshop-Decision.md).** Target a new application
contract and the full replacement UI. Prove the ordinary scan-to-recovery path
with current working components before changing a format. Preserve 2.4.4 and RC1.

- [Scan, workspace and transfer measurements](../../validation/acquisition-study.md)
- [Source exposure, deep trees and native provider comparisons](Source-Exposure.md)
- [Screens, exact commands, optional checks and media](Commands-and-Evidence.md)
- [Current operations mapped to the new screens](operation-surfaces.csv)
- [Next tasks, physical evidence and release criteria](Qualification-Programme.md)
- [Preferred interface starting point](https://github.com/Julesc013/archivist/tree/dev/review/rc2-reset) and [35 retained checks](../2.5/rc2-acceptance.csv)

## 6 December reference dossier

The [2.x plan](../2.4/compatible-2x-delivery-plan.md), [compatible backlog](../2.4/compatible-2x-backlog.csv)
and [69-parent map](../2.4/compatible-2x-trace.csv) preserve earlier scope.
Where the earlier release order or interaction design differs, see the updated [RC1 decision](rc1/README.md).

This dossier remains the substantial future architecture, format and interface
proposal. Its audit baseline is `ca57919a299b042419be5eff05f89d0bdeffba37`, whose
runtime equals published v2.4.2. It contains no implemented 3.0 runtime. Its older
zero-retained-artifact premise must be reassessed once actual 2.x archives exist;
retain a tested independent recovery route before any future retirement decision.

## Read the report and decisions

| Document | Purpose |
|---|---|
| [Master report](Archivist-3.0-Master-Report.md) | Whole-project assessment, actual operator journeys, legacy retirement, architecture, schema, formats, commands, interface, support, assurance and release scope |
| [Release plans](Release-Plans.md) | Final V2 work, optional transition decision, ordered 3.0 stages, commit discipline and objective completion gates |
| [Decision register](Decisions.md) | Owner instructions distinguished from engineering recommendations and experiments still needed |
| [Archive contract](Archive-Contract.md) | Alternatives, concrete candidate layout/fields, fidelity, independent recovery, tape/copy semantics and 23 format experiments |
| [Interface design](Interface-Design.md) | Current UI evidence, comparable workflow research, original interaction model, visual rules, states and usability acceptance |
| [Historical requirements](Prior-Requirements.md) | 36 synthesized requirements and the provenance/limits of recovered prior discussions |
| [Independent review](Review-Findings.md) | 33 challenges and findings, including confirmed documentation drift and qualification-evidence gaps; not 33 newly discovered software defects |
| [Validation and audit method](evidence/README.md) | What was measured, checked and not performed for this planning package |

## Review the original design

- [Interactive local concept](Interface-Concept.html): synthetic data and local UI state only; no disk or network operations.
- [Design board PNG](Interface-Workbench.png) and [editable SVG](Interface-Workbench.svg): original drawn concept, not a production screenshot.

![Original archive workbench concept with synthetic examples](Interface-Workbench.png)

The HTML is a review aid. Static script/reference validation and inspection of the design drawing do not establish browser behavior, accessibility conformance or a production implementation. The validation record preserves those limits.

## Work and evidence register

[The original 69-work-package CSV](annexes/15-release-backlog.csv) retains the earlier proposed scope and dependencies: 12 maintenance, 12 transition and 45 V3 parents, all initially OPEN. It is a future design baseline, not a second active 2.x ledger. Use the [disposition map](../2.4/compatible-2x-trace.csv) for revised treatment and the [2.x backlog](../2.4/compatible-2x-backlog.csv) for current acceptance/status. A narrow compatible adaptation does not complete its whole V3 parent. Original final-V2 and skip-2.5 scheduling does not govern current work.

Historical trace comprises **312 requirement/finding/gate records** across annexes 12 and 17, with original source lines and proposed task mappings. This is not a percentage of implementation completion or proof that every previous chat was recovered. Old defects remain attached to their historical baseline unless freshly confirmed.

## Complete baseline inventories

| Annex | Contents |
|---|---|
| [01 — Source migration](annexes/01-source-migration.csv) | All 74 Python modules and 4 browser assets, responsibilities and proposed owners |
| [02 — Operations](annexes/02-operation-map.csv) | 138 registered read/write-or-control application actions |
| [03 — Lifecycles](annexes/03-lifecycle-map.csv) | 8 additional lifecycle descriptions |
| [04 — CLI commands](annexes/04-cli-command-map.csv) | 112 parser command paths, including 74 top-level names |
| [05 — CLI arguments](annexes/05-cli-argument-inventory.csv) | 333 parser argument records |
| [06 — Tables](annexes/06-db-table-map.csv) | 37 SQLite tables and proposed responsibility changes |
| [07 — Columns](annexes/07-db-field-inventory.csv) | 281 columns with actual schema information and proposed treatment |
| [08 — Indexes](annexes/08-db-index-inventory.csv) | 65 indexes including automatic indexes |
| [09 — Settings](annexes/09-settings-inventory.csv) | 21 typed settings, human presentation and proposed ownership |
| [10 — Format IDs](annexes/10-format-identifiers.csv) | 67 literal versioned identifiers across archive, workspace, evidence and transport records |
| [11 — Marker names](annexes/11-marker-name-inventory.csv) | 34 discovered file/marker name candidates |
| [12 — Historical acceptance](annexes/12-requirement-trace.csv) | 116 AP/N24/N241/N242 records with proposed release-task mapping |
| [13 — Entire tracked tree](annexes/13-repository-file-inventory.csv) | All 415 baseline tracked files with proposed disposition |
| [14 — Literal record keys](annexes/14-record-key-discovery.csv) | 1,323 static dictionary-key discoveries, not 1,323 distinct public fields |
| [15 — Release backlog](annexes/15-release-backlog.csv) | 69 open packages with dependencies and acceptance |
| [16 — Format decisions](annexes/16-format-decisions.csv) | A proposed decision for every one of the 67 discovered identifiers |
| [17 — Additional historical requirements](annexes/17-prior-requirements.csv) | 196 N23, scoped gate, audit and numbered specification records with task mapping |
| [18 — Python definitions](annexes/18-symbol-inventory.csv) | 1,062 function/class definitions, including nested scopes, with signatures and proposed owning modules |
| [Baseline metadata](annexes/baseline.json) | Immutable inspected source identities and original inventory counts |

## Interpretation rules

Inventory counts are exact for the inspected baseline and the stated discovery method. A literal identifier does not necessarily identify a distinct public file format. Dictionary-key discovery is deliberately overinclusive and can miss dynamic keys. A function location and proposed owner do not prove every branch is correct or require every function to be renamed. Large modules are judged by responsibility and change coupling, not a mechanical line-count limit.

Current V2 operator guides and specifications remain the implemented contract until a deliberate code change replaces them. This directory describes the future design. Before implementing future work, read its dependencies, source map and historical requirements alongside the revised disposition. Current 2.x status belongs only in its active backlog; future parent completion requires the full parent acceptance.

## Evidence boundary

The audit uses the reachable repository, published release evidence/tutorial, supplied owner instructions and retrievable saved planning context. Separate authoritative 2.4.3/2.4.4/2.4.5 plans were not recovered. The latest owner direction supplies the new sequencing. No unavailable chat transcript, physical test, native client test, runtime benchmark or live prototype-browser test is invented to fill that gap.
