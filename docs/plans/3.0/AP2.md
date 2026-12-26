# AP2 project files

**Decision of 25 December 2026 for Archivist 3.0, amended 26 December.** Name saved editable projects **AP2** from workspace schema 10 onwards. Suggest `.ap2` for new files. Preserve the precise filename reviewed by the operator, including an explicit path supplied by an older script. Detect the format by content. Never silently change an approved path or rewrite a previous save.

## Format boundary

| Object | Identity | Rule |
| --- | --- | --- |
| New project | `AP2/12`, `workspace_schema=12` | The numeric suffix tracks the supported SQLite schema. Later writers use AP2 and declare their actual version. |
| Previous alpha | `AP2/11` | Schema 11 with exact wide totals. Preserve existing adopted evidence on upgrade. |
| Earlier alpha | `AP2/10` and `AP2Workspace/10` | Accept only at schema 10. Record the original ID in `AP2Import/1`. A new copy uses `AP2/12`. |
| Earlier project | `AP20Workspace/1` through `AP20Workspace/10` | Import from a checked copy, including the previous schema 10 alpha. Keep the upper legacy limit fixed at 10. Only version 1 may omit the schema field. |
| Local RAM recovery | Local completed job receipt and the exact saved file | Accept AP2/12, AP2/11 and all three schema 10 spellings with an exact receipt match, plus the existing schema 9 control. Validate the receipt, descriptor and original database before any private upgrade. Imported receipts carry no local authority. |
| Live workspace | SQLite application ID `0x41503230` and integer user version | Preserve the existing database identity. No page rewrite or schema bump just to rename the portable envelope. |
| Independent recovery | Existing archive, manifest, package and destination records | The restore kit can read the data without opening a project. Keep its established signatures, locks and device markers. |

Keep the older project for earlier readers. New saves require schema 12 support
even if the offline package index is empty. An upgraded workspace has a checked
backup. Use that backup in a separate directory to go back. Schema 12 stores
[offline catalogue entries](../../specs/20-archive-fleet.md) in a separate
ordered table so the reader can fetch one page after the archive is detached. Renaming the file cannot change its descriptor. The [storage contract](../../specs/13-workspace-evolution.md#exact-byte-counts) defines the fields that can grow beyond a signed integer.

A project is a ZIP with exactly two members. The writer streams a consistent `workspace.sqlite` snapshot, then `FORMAT.json` with the format, integer schema, length and SHA-256 of that image. Check the declared image size against the SQLite page layout, reader capabilities and available space. Reject unknown combinations, wrong lengths, duplicated members and disagreement with the database. Check the complete compressed result before publishing a new name. The digest detects accidental damage. It does not identify a trusted author.

An absent or empty `required_features` list denotes the current transfer.
A nonempty or malformed list, a payload claim or a reusable approval
claim stops both readers before the SQLite image is expanded. Old
descriptors can omit either claim. Only `false` is valid when present.
Use the reader that saved the project for an unsupported transfer.
Review alone still reads just the ZIP directory.

Store additional optional project information in independent, namespaced
`meta` rows inside the checked image. Import and resave retain such text
without interpreting it. A new envelope describes each new snapshot.
It cannot carry lasting metadata or grant local write access. Future
mandatory semantics require a new schema identity to stop older readers
that predate the feature check.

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

## What to automate

A person chooses **what to keep**. Archivist chooses how to cache it. Keep the
[existing workflow](../../guides/scan-options.md) across the CLI and desktop.
Use the same planning, editing, measurement and verification services.

| Operator intent | Current action | Where the authoritative data lives |
| --- | --- | --- |
| I only need totals | Folder sizes only, or Folder summary on an existing scan | A report can keep counts, costs and partial detail. A live survey does not create an editable observation. Prefer the recorded scan when available. |
| Keep this scan for later | Scan a source, default **This workspace · saved on disk** | The local SQLite workspace holds observations, proposals, action history and settings. Closing a window leaves completed work available on disk. |
| Try a plan without keeping an inventory on disk | **Memory · temporary** | One live metadata scan plus proposals in a private SQLite database. The service owns it. Disk control history is separate and can contain private details. Queue exhaustion stops the scan. |
| Edit offline | Plan → Edit, then inspect or compare revisions | The database holds the original observation and exact assignment. An edit makes another proposal. The previous file on disk stays unchanged. |
| Take an editable copy away | **Save project** for the RAM project, **File → Save workspace copy** for disk | A new, checked `.ap2` contains the selected database. Saving either project leaves the other untouched. Confirm the exact filename and scratch targets. |
| Keep working on disk | **Continue on disk**, or **Open project copy** for a saved file | A new checked workspace with local authority reset. Direct continuation needs no intermediate ZIP and no source walk. Confirm the copy before closing the original. |
| Share or restore | Export the relevant report or portable plan, or use the recovery set | A report is for inspection. A portable plan needs reconciled sources. Restore from the verified archive set and its independent reader. |

Keep **RAM · Unsaved** until there is a checked save of this revision.
**RAM · Copy saved** describes that instant. A new measurement can change
the project even if its plan ID is unchanged. Show unsaved again after
that change. A locally replayable revision and a portable copy are different
claims. Never start execution or retire the working area from a save receipt.
Use **AP2** in ordinary UI text. Show `AP2/12` in file details, errors,
machine output and support records. Keep `export` as the established operation
name. Leave existing receipt, report and recovery identifiers alone.

## Storage and resource decisions

For [the current native layout](WorkingData.md#what-exists-today), keep one
normalised SQLite schema in RAM and on disk. Store each name component once
in its node row, with parent and observation keys. The lookup indexes have a
real additional cost. Preserve provider identities without narrowing. Compute
leaf metadata digests on demand unless cached. Disk scans default to the
suffix cache on, leaf digest cache off and early content hashing off. The
temporary scan uses its smaller metadata profile. A staging hash proves the
bytes read at staging. Only a scan-time content digest supports comparison
with those earlier bytes.

Let `D` be page count times page size, `Z` the final compressed project and
`M` the configured private database limit. Both the RAM and disk writers
use ZIP Deflate level 3 with ZIP64 available. The reader permits descriptors up to
64 KiB. The [SQLite page layout](https://www.sqlite.org/fileformat.html) sets the representable image length. `D` includes reusable pages.
The disk review reports them separately. Their space is already counted.

| Operation | Automatic policy today | Budget beyond the current project |
| --- | --- | --- |
| Disk scan | Local SQLite plus bounded directory frontier and path caches | Include journals, temporary data, caches, logs and growth of the inventory and indexes. |
| RAM scan | [Live headroom](../../guides/resources.md) sizes each database and queue. No silent inventory spill. | Count each simultaneous database, work queues, sort buffers, interpreter, browser and OS paging separately. |
| Disk save | Always take a consistent scratch snapshot, even when small. | About `D` on approved scratch plus `Z` on the output volume. The live database may grow between review and backup. |
| RAM save, automatic | When serialization is available and two copies fit the working allowance, try RAM first. Otherwise, or on allocation failure, use approved scratch. | Budget up to roughly `2D` for simultaneous image copies on the memory path. Keep `D` scratch available for fallback and allow `Z` for output. |
| RAM save, Use extra RAM | Require serialization. Check known headroom for both copies. Keep the retained project on failure. | About `2D` additional image memory and `Z` on disk. The option excludes the uncompressed scratch database only. |
| Import or direct continuation | Check expanded length and growing headroom before copying. Recheck space during expansion. Validate and unbind before publication. | Include growth during upgrade, journals and any previous-schema migration backup. The initial check cannot reserve free space. |
| Reopen from local receipts | Verify the complete compressed file and the expanded image. Check the allowance and sample current headroom before allocating the image and its copy. | Allow for the byte buffer and SQLite copy to coexist, then replay state. On a runtime without deserialization, use disk import. |

The [SQLite page-cache request](https://www.sqlite.org/pragma.html#pragma_cache_size)
and per-database bounds do not cap process memory. At review time the current
image is known for a retained or disk project. A combined scan-and-save has
no image yet. Show the chosen limit and possible storage routes there.

The writer coordinates pending image copies within the process. Database
snapshots, compressed output, migration backups and project expansion
charge outstanding growth to the allocation pool. See [automatic resource
use](../../guides/resources.md) for the scope of these checks.

For the next forecast, sum live allocations **per physical storage pool and
phase**, then take each pool's maximum across phases. Combine scratch and
output when they share capacity, even through aliases. Include retained data,
in-flight reservations and headroom once. Keep logical payload, physical
allocation and writable free space distinct. Recheck before allocation and
publication and handle failed writes and flushes. A forecast never grants
permission to switch destinations or drop data.

## Cost of an edit and a save

Let `N` count observed entries, `S` their component-name bytes, `P` the
full path bytes expanded by a particular operation, `B` payload bytes
actually read, `R` stored ownership runs or masks, `K` returned rows and
`A` members of groups that must be revalidated. Include SQL seeks, sorting,
filesystem latency and codec work when measuring elapsed time.

| Operation | Bound or limiting work | How to keep it small |
| --- | --- | --- |
| Exact scan | `Ω(N + S)` plus indexing and path expansion. Content hashing adds `Ω(B)`. | Iterate, store parent IDs and local names, fold totals once. Account for index pages and paths repeated in issues. A deep chain can make `P` quadratic in depth. |
| Browse or look up ownership | One indexed key lookup targets `O(log N)`. Current ownership search also checks candidate runs in a bounded 8,192-ID window. | Reuse recorded totals. Resolve paths on demand. Member paging starts at the nearer end and can still traverse `O(R)` spans before `K` results. Use continuation keys for long sequential views. |
| Group and revise | Storage tracks physical assignments and inherited owners. Dense consecutive runs hold at most 8,192 IDs. Fragmented 512-ID pages can use masks. Worst-case `R` grows with membership. | Keep previous revisions intact. A recipe can share ownership. A move can detach a group, expand masks and visit `A` members plus their paths. One edit can still touch a whole plan. |
| Recover many edits | Initial validation plus the ordered work of each revision. Even warm replay processes affected members and digest inputs. | Reuse immutable facts. Read each revision's assignments afresh. A new checked save shortens the replay chain. |
| Save or open | The current format processes the full image. Expect `Ω(D + Z)` byte work including verification, even for one edit. | Save at an explicit checkpoint. Continue directly on disk when a portable file adds no value. Keep verification independent of the original source. |
| Build and restore | At least all selected entries, emitted path/header bytes and payload processed. | Stream exact frozen members, hash during staging, verify the new copy and test the independent reader. Never replace an approved subtree with a fresh recursive glob. |

[Replay](../../../source/ram_recovery.py) uses one verified base. It stores
one 64-bit row reference per subsequent change and reads the corresponding
result again when replaying that link. Every link must agree with the
checked branch. A replay with at least two non-measurement changes can
cache facts using at most one eighth of both the project allowance and
the current working allowance. Sparse IDs, insufficient room or incomplete
coverage leave the SQL reader in use. Recheck available room as records
arrive and before each package. A drop below the current footprint frees
the records and slots together. Finish an active ID stream before switching
to the inventory reader. Never rebuild a partial cache from a later
assignment. Release all remaining records on completion or failure.

Each cached file holds size, TAR cost, mtime and absence flag, a sharing
flag, two lengths, optional UTF-8 path, category and the original digest
input. Reuse embedded path bytes only after an exact match. Seal the cache
only after checking the base. The warm reader streams ordered IDs from the
current ranges and masks for that observation. Missing facts, unexpected
members or changed fingerprints fail recovery. Directory and ordinary
execution paths keep the existing reader. A cache never owns a selection.

## Reclamation and future versions

- Drop a disposable cache freely. Discard an unsaved project only on explicit
  choice. On failure, reclaim only proven, unpublished files owned by the
  attempt. Keep unknown, changed or linked files for inspection after a crash.
- [Progress compaction](../../specs/21-history-maintenance.md) publishes
  and checks selected details before removal. It preserves job results,
  approvals as historical evidence, recovery records and plan dependencies.
  Free pages can serve future writes. Do not promise physical erasure or
  automatic workspace shrinkage.
- Before adding revision retirement, compute reachability from kept plans,
  inherited owners, measurements, jobs, local replay bases, pending work,
  builds, replicas and recovery evidence. Preview losses and estimated
  reusable pages separately. Block unresolved writes and changed generations.
  Exercise restore and interruption on a new copy before retiring anything.
  That workflow remains proposed.
- Keep **AP2/12** for reader, caching and UI changes that preserve the
  contract. The separate package table changes persistent ownership of
  evidence, so AP2/11 readers cannot interpret new projects. A subsequent
  incompatible schema would use **AP2/13**. Require explicit migration and downgrade advice.
  Reserve **AP3/1** for a replacement contract, for example independently
  addressed sections that let a reader verify and open part of a huge
  project without materialising a single SQLite image. AP3 remains a proposal. A product major version or a faster private cache needs no new ID.
- Change this decision when a matched alternative reduces a demonstrated
  bottleneck **after** charging reverse indexes, peak memory, temporary
  writes, cold open and verification. Reproduce the same ordering, edits,
  membership, digests and independent recovery, including under failure.
  Compare long diverse names and fragmented assignments as well as easy
  contiguous trees. Keep a complete reference path until the replacement
  proves equivalent.


## Implementation order

1. Start with [AP2/11 checks](../../validation/3.0-alpha-ap2-11.md) and
   [AP2/10 measurements](../../validation/3.0-alpha-ap2-10.md).
   Keep the [earlier Linux and native controls](../../validation/3.0-alpha-ap2.md).
   Repeat the paired reader, memory-pressure and forced-exit comparisons
   whenever changing a cache, checkpoint or stored field.
2. On Linux, measure the transition just outside cache and image limits,
   per-volume peak use and failed flushes. Compare an offline compact copy
   with the ordinary backup before enabling any rebuild. Test hard stops
   and multiple removable staging sets with missing sources.
3. Repeat on Windows, then macOS. Separate content, timestamps, permissions
   and other metadata. Require the [candidate gates](Delivery.md) on the
   same revision, including independent recovery and the nine native handoffs.

The [SQLite header](https://www.sqlite.org/fileformat.html#the_user_version_number), [backup interface](https://www.sqlite.org/backup.html) and [serialization contract](https://www.sqlite.org/c3ref/serialize.html) explain why the file identifier, page schema and cost of making a snapshot are independent decisions. See [working data](WorkingData.md) and [delivery](Delivery.md).
