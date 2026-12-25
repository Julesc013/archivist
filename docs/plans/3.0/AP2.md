# AP2 project files

**Decision of 25 December 2026 for Archivist 3.0.** Name saved editable projects **AP2** from workspace schema 10 onwards. Suggest `.ap2` for new files. Preserve the precise filename reviewed by the operator, including an explicit path supplied by an older script. Detect the format by content. Never silently change an approved path or rewrite a previous save.

## Format boundary

| Object | Identity | Rule |
| --- | --- | --- |
| New project | `AP2/10`, `workspace_schema=10` | The numeric suffix tracks the supported SQLite schema. Later writers use AP2 and declare their actual version. |
| Previous alpha | `AP2Workspace/10` | Accept only at schema 10. Record the original ID in `AP2Import/1`. A new copy uses `AP2/10`. |
| Earlier project | `AP20Workspace/1` through `AP20Workspace/10` | Import from a checked copy, including the previous schema 10 alpha. Keep the upper legacy limit fixed at 10. Only version 1 may omit the schema field. |
| Local RAM recovery | Local completed job receipt and the exact saved file | Accept all three schema 10 spellings with an exact receipt match, plus the existing schema 9 control. Validate the receipt, descriptor and original database before any private upgrade. Imported receipts carry no local authority. |
| Live workspace | SQLite application ID `0x41503230` and integer user version | Preserve the existing database identity. No page rewrite or schema bump just to rename the portable envelope. |
| Independent recovery | Existing archive, manifest, package and destination records | The restore kit can read the data without opening a project. Keep its established signatures, locks and device markers. |

An older alpha may refuse a new file even though both use schema 10. Keep the previous copy and use a reader that recognises `AP2/10`. Renaming a file cannot change its descriptor.

A project is a ZIP with exactly two members. The writer streams a consistent `workspace.sqlite` snapshot, then `FORMAT.json` with the format, integer schema, length and SHA-256 of that image. The existing uncompressed limit is 16 GiB. Reject unknown combinations, wrong lengths, duplicated members and disagreement with the database. Check the complete compressed result before publishing a new name. The digest detects accidental damage. It does not identify a trusted author.

The project contains the records of the selected database. A retained RAM scan carries its proposals and recorded measurements. A disk workspace can include multiple scans, plans and historical operations. Original file contents, staged archives and authorisation to write to previous locations stay outside the transfer. The disk control log for replay is local. Save a fresh project after edits before travelling. Never promise an unsaved session can survive process loss.

Keep **Scan a source** and **Plan** common to both storage choices. A user can save a project file, keep editing, or continue directly in a fresh disk workspace. File import and direct continuation share validation and unbinding. A folder summary deliberately loses detail. Its depth cannot truncate the editable project.

## Readback and recovery

The current writer hashes database pages during compression and decodes the
saved database for comparison. The ZIP reader tracks the contiguous prefix
already covered by the compressed receipt. After random access it resumes
hashing from the first missing byte, including any legacy preamble or trailer.
An import checks the reviewed file and open handle through extraction and
receipt calculation before publishing a new workspace. Review alone never
expands an input file. Reopening a saved RAM session checks the complete
local digest before opening the ZIP.

See [Linux measurements and native checks](../../validation/3.0-alpha-ap2.md)
for memory and disk costs, known failure cases and replay results.

## Implementation order

1. Qualify the AP2 boundary with old and new saves, fresh processes, disconnected sources and a standalone restore. Fail before publication on mismatch or cancellation. Retain uncertain files for inspection.
2. Prioritise Linux. Profile replay of scattered movement before changing the representation. Require the same assignment, order and fingerprint after every replay. Measure peak memory, write traffic and cleanup on full storage. Rotate distinct filesystems while individual staging sets are unavailable.
3. Repeat the receiver and interruption checks on Windows. Track timestamp and permission losses separately from data recovery. Keep start, stop and retry usable while the database is busy.
4. Complete macOS checks last. Preserve approval changes as failures with comparison evidence. All required platforms remain part of the candidate gate.

The [SQLite header](https://www.sqlite.org/fileformat.html#the_user_version_number), [backup interface](https://www.sqlite.org/backup.html) and [serialization contract](https://www.sqlite.org/c3ref/serialize.html) explain why the file identifier, page schema and cost of making a snapshot are independent decisions. See [working data](WorkingData.md) and [delivery](Delivery.md).
