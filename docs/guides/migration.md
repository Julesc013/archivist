# Migrate evidence safely

## Trying 3.0 development builds

Archivist 3.0 saves new projects as [AP2](../plans/3.0/AP2.md) (`.ap2`).
Open an earlier `.ap20` copy with **File → Open project copy** or `import`,
choose a fresh workspace and save to a new file. Keep the original if you
need to use the older software. Renaming a project does not convert it.

Use fresh control storage for testing. The development workspace is at
**schema 12**. Published older versions cannot open it. If a recognised
older default is offered for review, choose a separate folder to preserve
the original. Automatic desktop startup never upgrades it. An explicitly
approved upgrade retains a checked database backup under `migrations/`.
Do not share one control directory between development and published builds.
Keep an independent copy of the original before trying the upgrade.
Schema 10 and 11 upgrades need room for the checked backup, the new package
index and bookkeeping. Old adopted catalogues keep their embedded records.
A successful fresh adoption creates indexed rows. Preserve a separate original
if you need to reopen a project in a schema 11 reader. The supported rollback
is to open the prior backup in a new workspace with the corresponding reader.
The upgrade checks existing quantities before changing the version. Earlier upgrades
also need room for replacement tables. Allow at least the reported space
and keep room for journal growth. Conversion checks
older SHA-256 encodings and ownership keys where applicable. Schema 7
assignments become one-entry ranges, preserving each existing plan.
Schema 8 ranges remain unchanged under schema 9. New drafts may use
checksummed bitmaps when many small runs share a page. A new
plan can coalesce consecutive assignments without rescanning the original.
An upgrade alone will not deliver the measured savings for existing plans.
Schema 10 stores repeated diagnostic text once for matching entries in a
folder. Conversion compares every diagnostic in ID order before committing.
Allow room for both representations during conversion. Upgrades of schema 9
keep the original node table and archived data. To reopen an older RAM save
that no longer fits, import its checked file into a new disk workspace.

The writer verifies references before commit. Keep the backup on an interrupted attempt. A small new project can
use less space than an upgraded database with reusable free pages.
A plan revision can depend on other records in the same project. Use a full
workspace export or a supported portable plan handoff for transfer.

## Published V2 controls

1. Keep the original V20 distribution and evidence unchanged. Stop its writer
   before exporting. Preserve the exported `.ap20` bundle and its digest.
2. In V2, import into a **new** directory:
   `python3 archivist.py import old.ap20 --output /new/evidence`.
3. Open that directory explicitly with `--workspace /new/evidence` and inspect
   observations, plan counts, issues and preserved decisions.
4. Bind each imported source to its current root using `bind SOURCE_ID ROOT`.
   Binding is not content verification. Build still checks recorded identities,
   metadata and available content hashes.
5. Register intended destinations in the new context. Imported destinations are
   disabled; no prior path or approval grants permission to write.
6. Test recovery of a small synthetic set and the actual chosen platform before
   relying on the migrated workflow.

The bundle transfers evidence, not source data or built payloads. It contains
exactly FORMAT.json and a checked SQLite database. The importer refuses an
existing target, unknown members, bad lengths/digests and unsupported database
schema. V12/V13 use the explicit `migrate-v13` command with sealed legacy evidence;
unsupported old decisions remain references rather than silently changing codecs.

V2 environment variables are `ARCHIVIST_WORKSPACE`,
`ARCHIVIST_CONFIG_HOME`, and `ARCHIVIST_PYTHON` for Unix launchers.
Old AP20 environment settings do not implicitly open the old default workspace.
An explicit `--workspace` remains authoritative.

Do not run V20 and V2 writers against the same database as an upgrade strategy.
Shared schema recognition supports transfer/inspection, not arbitrary concurrent
writer compatibility. Restoring an older valid AP20Archive/1 set does not require
workspace migration; use its independent recovery files or the supported reader.

