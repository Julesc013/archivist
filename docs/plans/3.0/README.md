# Archivist 3.0 design and implementation plan

**Owner direction recorded 6 December 2026:** 2.4.3 is the final planned Archivist 2 release. Consolidate unfinished 2.4.x work into that maintenance release or 3.0. Skip 2.5 by default; a public transition release is optional and must have a concrete lasting benefit. 3.0 may replace public commands, workspace schemas, archive envelopes, code structure and UI. The owner reports no retained workspaces or archives requiring migration. Historic releases and evidence remain immutable.

**This is a committed planning and design baseline, not a software completion or release claim.** Technical recommendations remain proposals until their acceptance experiments pass. The audited source baseline is `ca57919a299b042419be5eff05f89d0bdeffba37`; its `source/` tree equals published v2.4.2. This package changes documentation, plans and design artifacts, not application runtime code.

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

[The canonical 69-work-package CSV](annexes/15-release-backlog.csv) owns proposed task scope, priority, dependencies and acceptance. The 12 final-V2, 12 transition and 45 V3 packages all start **OPEN — planned**. Transition work is folded into V3 prereleases by default, not a promise of a public 2.5. Plan delivery and the documentation corrections in this commit set do not close their larger software gates.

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

Current V2 operator guides and specifications remain the implemented contract until a deliberate code change replaces them. This directory describes the future design. Before implementing a work package, read its dependencies, relevant source map, historical requirement treatment and acceptance gate together; update the one canonical backlog with factual evidence when work completes.

## Evidence boundary

The audit uses the reachable repository, published release evidence/tutorial, supplied owner instructions and retrievable saved planning context. Separate authoritative 2.4.3/2.4.4/2.4.5 plans were not recovered. The latest owner direction supplies the new sequencing. No unavailable chat transcript, physical test, native client test, runtime benchmark or live prototype-browser test is invented to fill that gap.
