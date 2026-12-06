# Archivist 3.0 design and implementation plan

**Owner direction recorded 6 December 2026:** 2.4.3 is the final planned Archivist
2 release. Consolidate unfinished 2.4.x work into that maintenance release or 3.0.
Skip 2.5 by default; a transition release is optional and requires a concrete
benefit. 3.0 may intentionally replace public commands, workspace schemas,
archive envelopes, code structure and UI. There are no owner-retained workspaces
or archives requiring migration. Historic releases and evidence remain immutable.

This directory records a planning baseline, not a software completion claim.
Technical choices remain proposals until their acceptance experiments pass.
The audited baseline is `ca57919a299b042419be5eff05f89d0bdeffba37`; its `source/`
tree equals published v2.4.2. No runtime source is changed by the planning package.

## Audited baseline inventories

- [Inventory counts and source identities](annexes/baseline.json).
- [Every source module and browser asset](annexes/01-source-migration.csv).
- [Application operation mapping](annexes/02-operation-map.csv) and
  [lifecycle mapping](annexes/03-lifecycle-map.csv).
- [Every CLI command path](annexes/04-cli-command-map.csv) and
  [parser argument](annexes/05-cli-argument-inventory.csv).
- [Database tables](annexes/06-db-table-map.csv), [columns](annexes/07-db-field-inventory.csv)
  and [indexes](annexes/08-db-index-inventory.csv).
- [Settings](annexes/09-settings-inventory.csv), [literal format IDs](annexes/10-format-identifiers.csv),
  and [marker/name candidates](annexes/11-marker-name-inventory.csv).
- [AP/N24/N241/N242 requirement trace](annexes/12-requirement-trace.csv).
- [Entire tracked tree](annexes/13-repository-file-inventory.csv),
  [literal record-key discovery](annexes/14-record-key-discovery.csv), and
  [every Python function/class definition](annexes/18-symbol-inventory.csv).

The inventories distinguish exact baseline facts from proposed dispositions.
Literal-key/marker discovery is deliberately overinclusive and is not a complete
public-schema specification. Counts are not completion percentages. Large
modules are reviewed by responsibility rather than rejected by line count.
