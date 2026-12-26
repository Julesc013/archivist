# Choose what to index

**Development build on dev · 3.0 Beta 1 in progress**

## Count first or keep an exact scan

Start with **Source → Scan a source**. Choose the folder and keep the
default **This workspace · saved on disk** to scan once, disconnect and
plan later. Use **Create plan** to combine recorded scans. For a temporary
project, change **Keep scan in** to **Memory · temporary** in the same form.

- For an existing scan, choose **Folder summary** there. The recorded
  inventory supplies the sizes even after you disconnect the source.
- If you only need totals, enter a path and choose **Folder sizes only**.
  This leaves a resumable scan draft in the tab. The summary does not
  create an editable scan. Resume the draft to run a full scan later.

Choose a report depth with the slider or enter
a number through 524288. **Keep every listing** includes all levels.

| Depth | Report contents |
| --- | --- |
| 0 | Totals only. Untick the file mix for the least detail. |
| 1 | Root files by name and a total for each direct subfolder. |
| 16 | Files in the first 16 listings and a summary of each remaining branch. |
| All | Every eligible name and file size. No recovery metadata. |

A live survey still visits every reachable directory. It skips payloads and
optional hashes. A missing or denied branch leaves incomplete coverage.
A mounted tree can change during enumeration. The totals count each eligible
name at its logical size, including sparse holes and repeated hard links.
The preview shows up to 100 entries and 128 KiB of record data. A checked
gzip report streams every selected record. Queued desktop work keeps job
inputs, progress and results in the open control workspace.

```sh
python archivist.py survey /mnt/source --depth 0 --no-mix
python archivist.py --workspace /control survey /mnt/source --depth 1 --output /reports/tree.jsonl.gz
python archivist.py --workspace /control survey --snapshot SCAN_ID --depth 16
python archivist.py --workspace /control export-inventory SCAN_ID /reports/tree16.jsonl.gz --depth 16
```

The first command requires no project. Use `--json` for machine-readable
totals. Use `--queue-bytes 64MiB` for a wider tree. Automatic sizing uses
current memory headroom. The queue covers encoded paths and imposes a
separate count allowance for identities. Exceeding it stops the survey without
spilling a path list to disk. The OS may cache metadata or page memory.
Summary exports require review and a new file outside the source and control
workspace. An interrupted output may leave a partial file. A summary has no
executable membership. To edit a plan later, retain an exact scan.

## What takes space

| Item | Location | What survives |
| --- | --- | --- |
| Survey | Working memory and any report you request | Totals and the selected detail. No editable membership. |
| Disk workspace | Expanded SQLite database and its journal | Scans, plan revisions, settings, measurements, job history and any recorded build or location evidence. |
| RAM project | A separate in-memory SQLite database | One exact scan and its proposals until discarded or the service ends. Desktop job records live separately in the control workspace. |
| Editable `.ap2` copy | ZIP with `FORMAT.json` and a checked snapshot named `workspace.sqlite` | All records in the selected database. A RAM save includes its proposals, independent of the disk workspace history. |

Inventory reports do not live inside either database. Lowering report depth
saves report bytes only. To reduce scan storage, use a survey when you only
need totals or turn off optional caches for an exact scan. Repeated warnings
share text while each occurrence stays independently reviewable. The project
can reveal names, paths, settings, sample evidence and previous locations.
It contains no source payloads, built archives or reusable approval.
RAM projects ask SQLite to clear newly discarded draft records so the
freed space compresses better on save. Free pages can still count against
the database limit. This does not sanitise existing projects. Keep saved
copies private.

## Try a plan in RAM

In **Scan a source**, choose **Memory · temporary**. **Scan and plan**
creates one exact filesystem observation and the first proposal with the
same size, grouping and compression controls as a saved plan. Use
**Archive settings** to change them before scanning, or **Adjust grouping**
later while the source is offline. Open **Size, time and tape estimates**
to price the current proposal without a source read.

Choose **Edit on Plan** to inspect a group, look through its files,
change compression, move files or folders, split, merge, lock or compare
revisions. These edits work with the source disconnected. Select an
archive and choose **Estimate size…** to see the recorded projection.
**Review sample** shows the source, file count and number of bytes the
proposed test needs. Connect the original drive before confirming it.
The result appears in the inspector. **Save or continue…** returns to
the temporary project, where you can save a copy or continue on disk.

A temporary scan records metadata only. Use a saved scan for indexed
acquisition, managed snapshots, scan-time hashes, optional index caches or
multiple sources. Switch back to see your original choices. Under **Memory
and save options**, the default is **Keep in RAM**.

| Choice | What you can do afterwards |
| --- | --- |
| Keep in RAM | Return from any view with the RAM button. **Adjust grouping** adds a proposal offline. **Folder summary** reports to any depth. |
| Save to disk and keep in RAM | Check one new compressed file and keep editing offline. [Recover later changes](#recover-a-ram-project) on the same machine. |
| Save to disk and close | Choose a new file first. Review the write, then create the compressed project and close the in-memory database. |
| Preview once and discard | Look at the results once. Only the job record and its preview remain. To replan or make a project file you must scan again. |

**Workspace on disk** identifies the control directory that holds job history
and ordinary scans. A separate **RAM · Unsaved** button appears for the live
in-memory project. After **Save project** it reads **RAM · Copy saved**.
This records a checked save at that time. An edit or measurement changes
the button back to **Unsaved**. Earlier files stay unchanged. A new save
includes the scan, every proposal and the compact measurements. Closing a
report or a tab leaves that project in the service.

Choose **Continue on disk** to copy the scan and every proposal directly
to a new workspace. The source can stay disconnected. There is no second
scan or intermediate project file. Review the destination. Once the copy
succeeds, **Review imported workspace** offers to close the temporary
project before you approve the switch. Cancelling the switch leaves the
new workspace on disk.

Choose **Save project** for a portable compressed AP2 copy. Keep the suggested
`.ap2` filename beside the workspace or choose a new path outside it.
An explicit output path is preserved. The reader also accepts older `.ap20`
projects and checks their contents regardless of the filename.
**File → Open project copy** expands that file into a new workspace.
Both routes let you cancel during database checks and while clearing the
copy's device bindings. Wait for the job to stop before disconnecting storage.
The original project stays intact. If a hard stop leaves an unpublished
directory, keep it separate and retry into a new location. A partial name
alone cannot establish ownership or prove the copy finished.

In either case, reconnect and bind the source before staging.
Keep the original files until you have built and verified an independent copy.

There is one retained project per local service or interactive shell. A
scan without a first save is lost if the service stops or crashes. The desktop keeps
job history, including inputs and result previews. For a fully disposable run
use the standalone CLI command without a workspace. For automatic persistence
use a disk project. Continue on disk before building.

```sh
python archivist.py ram-plan /mnt/source --group-depth auto --codec none --no-cache-mix
python archivist.py --workspace /control ram-plan /mnt/source --output /exports/day.ap2 --ram-budget 512MiB --group-depth 4 --target 100GB --target-slack 10 --maximum 150GB
python archivist.py --workspace /control import /exports/day.ap2 --output /projects/day
```

The first command opens no disk workspace. The second creates a new compressed
project containing only this scan and plan. It leaves the control project and
its operation history intact. The third imports into a new directory. Bind
the recorded source to its current location before building. Keep the original
files. The project contains metadata and plans only.

### Keep a project open in the CLI

Open `python archivist.py --workspace /control shell`. Use the latest
project ID printed by `ram-current` in place of `ID`. Use its `ram:` plan
reference in place of `REF`. An edit replaces both identifiers. A measurement
changes the project ID and keeps the plan selected. For `PACKAGE`, use a
data package from `packages`. Run these commands in that same shell.

```text
ram-plan /mnt/source --retain --codec none --group-depth auto
ram-current
ram-replan ID --group-depth 4 --target-slack 10
ram-current
packages REF --kind data
members REF PACKAGE
estimates REF --package PACKAGE
sample REF PACKAGE --review-only --max-bytes 1MiB
sample REF PACKAGE --max-bytes 1MiB
ram-current
forecast --ram-project ID
survey --ram-project ID --depth 16 --output /exports/tree.jsonl.gz
export /exports/review.ap2 --ram-project ID
ram-discard ID
```

Skip the `sample` commands to keep original content reads off. To protect
a group use `edit REF --changes /path/changes.json` with a change such as
`{"lock":{"packages":["P000001"],"locked":true}}`. Review the change
and use `ram-current` again before the next operation.

To continue directly in a new workspace, use
`import --ram-project ID --output /projects/day` in that same shell.
Check the destination receipt before discarding a project. The new
workspace opens separately. The control workspace keeps its job log.

The shell resolves relative source and output paths against its working
directory for review. A queued job keeps those full paths even when a
different process runs it. Changing the target requires a fresh review.

At the interactive prompt, quitting or pressing Ctrl+C with unsaved work
keeps the shell open. Use `ram-current` to find the proposal ID, then save
or explicitly discard that proposal. Interrupting a command returns to the
prompt. Check Jobs and any partial output before retrying. If redirected
input ends, the shell warns and exits. Save before the end of a script.

Replanning, summarising and saving a retained project work offline. Options
omitted from a replan keep the previous values. Changing codec without a level
uses that codec's default level. Replanning stores an additional proposal, so
it can eventually reach the configured limit. A rejected replan leaves the
prior proposal available. All saved proposals use the same original observation.

Leave **RAM per database · MiB** blank for automatic sizing. The service checks
memory and process limits before starting. Each private SQLite database has
its own page allowance. Caches, journals, sorting, queues and interpreter
memory are additional. Use `--ram-budget` or `--queue-bytes` to override
the relevant estimate. A RAM scan will stop if it cannot fit. Creating a
persistent catalogue needs a separate choice.

Keep the desktop or shell that holds the project open. When saving,
Archivist checks whether SQLite can serialize it and whether two image
copies should fit in the available memory. Automatic saving can use approved
temporary disk space if necessary. Allow separate space for compressed
output and history. See [automatic resource use](resources.md) for the
calculations, cleanup behaviour and failure cases.

The writer releases the image and verifies the compressed file before
publication. A failed write or readback stops the operation. Handled failures
remove only a private draft that still belongs to this attempt. After a crash
or an uncertain rename, check for a completed file and partials before retrying.
Choose a new name and keep earlier copies until you have verified your save.

To prevent an uncompressed scratch database when saving a RAM project, tick
**Use extra RAM** or supply `--no-disk-scratch` with `ram-plan --output` or
`export --ram-project`. This requires SQLite serialization. Allow additional
process memory for copies of the full database. The database page limit
does not include those copies. If this mode is unavailable the save fails
without silently switching to disk scratch. The checked compressed output
and control history still use disk. The OS may page memory to disk. For a
retained project, keep the service open after a save refusal. Free memory
or uncheck **Use extra RAM**, then review the save again. You can return
to the current project using the RAM button in the same service.
The desktop refuses **Quit service** with unsaved work. A forced stop or
a crash can still lose it. **Discard RAM project** closes the current
in-memory project without removing saved copies or history.

### Recover a RAM project

Choose **Save to disk and keep in RAM** or use **Save project** on an
open proposal. After a successful first save, keep the checked `.ap2`
file in its original location and keep the same control workspace.
If the save fails after planning finishes, the retained project stays in
RAM. Review the error and any partial output. Use **Save project** with a
new path before closing. A cancelled or failed scan cannot be reopened.

1. Reopen the service on the original control workspace. Close any other
   RAM project after saving the changes you need.
2. Choose **File → Recover RAM project**. Select the saved copy or a
   later proposal, group edit or measurement. Listing reads local history
   only. The listed path can be offline, missing or changed.
3. Select **Recover in RAM**. The service checks the compressed file and
   its database against the save receipt, then reproduces the chosen changes
   in order. It checks membership, plan fingerprints and measurement reports
   before showing the result. You can leave the source drive disconnected.
4. Replayed changes show **Unsaved** until you save another copy. Import
   that new file into a fresh disk workspace and reconnect original files
   to build. The earlier copy stays as it was.

In `python archivist.py --workspace /control shell`, replace `ID` with
the latest RAM project ID and `JOB` with a listed recovery job ID.
Save and replan in the owning session. Foreground recovery records use
the workspace job lock and leave unrelated queued work alone.

```text
ram-plan /mnt/source --retain --output /exports/day.ap2 --codec none
ram-replan ID --group-depth 4 --target-slack 10
```

After restarting the shell with the same workspace, run

```text
ram-recoveries
ram-recover JOB --ram-budget 256MiB
ram-current
export /exports/revised.ap2 --ram-project ID
```

A **Deferred** job has a local record that could not fit in the current
memory allowance. Free memory and retry the same page. The list checks
the local job history without opening saved files or changing any records.
It can still show smaller entries. Each new lookup or recovery samples
memory again. The queue allowance is one eighth of the working allowance,
with a 1 KiB floor and a 2 MiB fallback when memory is unknown.

If you see **Local recovery is unconfirmed**, keep the project open.
Check Jobs and available space in the control workspace. A job that is
still finishing may become available when you reopen the project view.
If the record failed, free space and save to a new file to include all
proposals. A checked copy that was already written can still be imported.
Earlier confirmed saves stay available.

Recovery follows the completed local changes since the selected save.
A measurement adds a history entry without adding a proposal. Recovery
checks the chain and replays one recorded result at a time. A new checked
save shortens the next replay. A forced stop before completion can lose
the last change. An earlier complete entry can still be used.
Closing a project or choosing **Discard** leaves existing history and
checked copies on disk. Neither action is a privacy erasure.

Recovery needs SQLite deserialization and memory for both the saved image
and its database during loading. The page allowance excludes the extra
image and process overhead. On unsupported runtimes, or to work with a
moved file, choose **File → Open project copy**. A portable copy contains
the proposals present when it was saved. Imported history cannot grant
local recovery or write permissions. A new service never restarts a job
from the recovery record automatically.

## Exact scan options

By default only **Cache extensions for file type reports** is checked. It uses the names already read. Leave hashing off to avoid a full content pass. Clear all three boxes for the smallest current inventory. In **Sources**, select **Scan a source…** and review the directory and the control workspace before starting. Save the control workspace on separate, healthy storage. An observation can be incomplete. Always read reported exclusions and coverage before planning.

| Optional index data | When to tick it | Additional work or space |
|---|---|---|
| Read every file now and record SHA-256 | You need content evidence at observation time or want to compare later reads with that evidence | One extra content pass over eligible files. About 34 B per file in the mixed schema 7 fixture. |
| Cache metadata fingerprints for repeat planning | You will evaluate multiple plans from one inventory | About 34 B per file. Avoids recomputing leaf digests from saved metadata. This does not prove content equality. |
| Cache extensions for file type reports (default) | You repeatedly summarise file types | Stores a copy of each normalised suffix. Automatic grouping works with the box clear. |

All eight combinations support planning, staging, copying and independent recovery. A new observation has its own choices. To prefer an option across scans, change its workspace default in **Settings**. A one-off choice leaves those defaults alone. Review pending and retried jobs separately.

**Save** shows the workspace and old and new values. Use **Operation details** to inspect the command. **Cancel** keeps the draft. **Confirm settings** writes one revision. Reset shows just the overrides in the chosen scope and their replacements. If the revision changed, reload and compare again. In an interactive CLI session, `settings set` and `settings reset` show the proposed changes before asking for confirmation. Use global `--yes` only for an operation you have already reviewed.

### When can I disconnect the original?

Finish staging and check the completion, coverage and readback result first. A metadata scan leaves no file-content baseline from scan time. The normal build streams the original once and records SHA-256 for every archived file. You can check the staged set, a copied set or restored data against that evidence without opening the original. Keep reliable copies and the recovery kit. A completed archive can still omit explicitly excluded files.

Early SHA-256 adds a full content pass before staging. Choose it when you need to detect changes between the scan and the bytes archived. Even then, a walk of a changing directory is not a single point-in-time view. A new comparison of today's original to a saved copy necessarily reads today's files again. See the [read measurements](../validation/3.0-beta.1-index-bytes.md) for the effect of this extra pass on disposable fixtures.

Expand **Estimate space, memory and time** and **Where the space goes**. The pass estimate assumes a direct walk and a complete first build without retries, sampling, native streams or handoff rebinding. An extra pass marked included is already in scan time. Archive verification can read the entire archive while reading zero bytes from the original. A manual forecast uses built-in defaults. Save workspace preferences under `defaults.scan.cache_extensions`, `defaults.scan.cache_fingerprints` and `defaults.scan.hash_files`. Development defaults live in `source/settings.py`.

### Compare current originals on dev

Use **3 Stage → Compare current source…** on the accepted staging generation.
Leave the package field blank to check all staged file contents. You can also
enter a comma-separated list of data package IDs. **Review additional reads**
checks the staged evidence and registered root identities. It shows expected
files and bytes per source without opening the original file contents.
**Confirm source comparison** starts that additional pass.

```sh
python archivist.py --workspace /control list builds
python archivist.py --workspace /control compare-source BUILD_ID --package P000001 --review-only
python archivist.py --workspace /control compare-source BUILD_ID --package P000001
python archivist.py --workspace /control compare-source BUILD_ID --package P000001 --resume-from OPERATION_ID
```

The last command applies only to a stopped operation with a saved cursor.
Use the same selection, generation and source bindings. Work after the last
durable cursor may be repeated. A continuation reports only the remainder.
Check the earlier result separately, or start a fresh complete comparison.

Exit 0 means the requested review succeeded or the current comparison scope
matched. Check the result type and scope in automation. Exit 1 reports changed
or missing files, 3 reports an indeterminate comparison and 2 reports an
operation error. History retains counts and logical bytes by outcome, bytes
actually read and up to 20 example locations. A size difference can avoid a read.
This check excludes new files, metadata and native streams. It uses the sealed
member hashes and does not reverify archive payloads. Run `verify` for that.
A match cannot establish past contents at the time of an unhashed scan.

### What the minimum keeps

Archivist needs reconstructible names, parent links, entry type, sizes, identity and change evidence, eligibility and errors. It also records planning totals, directory fingerprints and source provenance. Metadata scans read directory entries and filesystem attributes. They do not pre-read every payload. Keeping the change evidence lets staging reject many stale observations. Changes that preserve observable metadata can still evade a metadata-only comparison. A live walk is never an atomic filesystem snapshot.

Choose **Advanced source and acquisition options** for mount traversal, managed snapshots or the Windows index. A listing alone cannot demonstrate completeness. Reconciliation walks the source. The direct-walk estimate omits index export and provider startup. No index-only forecast is offered in the scan dialog.

### When a disk moves or you already have a listing

For **Bind source location**, check the old and new directories. Binding only changes the registered location. It never proves the new disk contains the same data. The CLI equivalent is `python archivist.py --workspace /control bind SOURCE_ID /new/root`.

For **File → Import Everything export…**, select the listing and enter the original Windows root, even on a different host. The equivalent is `python archivist.py --workspace /control import-efu /path/files.efu --root "D:\Collection"`. Review binds the file identity, length, timestamps, label and root. It reads no listing content. Execution reads and hashes the listing in one pass. The importer checks the open file and its path again before completing the scan. It uses space for the inventory and makes no second copy of the listing. A live Everything query still needs space for the initial export. The original files are not hashed. Even a valid import cannot prove index coverage or freshness.

For both actions, cancel to leave the source registry unchanged. If an input changes, reopen review. Review of file attributes does not guarantee every possible same-attribute edit is detectable.

### Estimate before touching a disk

Expand **Estimate space, memory and time**. Give a file count or use **Rescan source…** with a previous observation. Include empty files. If known, add logical bytes, folders including the root, mean filename and folder component lengths in UTF-8 bytes and an effective transfer rate. Leaving data size blank keeps payload-dependent results unknown. Zero is a real measurement. Toggle options to compare before pressing any write action.

- **Local after planning** estimates the incremental settled catalogue. **Working allowance** adds temporary headroom. The free-space warning also accounts for the workspace reserve. Neither predicts an exact peak or grants approval.
- **Where the space goes** varies the number of consecutive assignments in each ownership row. One row can hold up to 8,192 consecutive file IDs. Interleaved owners can require a row per file. Only the latter scenario drives the space warning. See [measured ownership costs](../validation/3.0-beta.1-range-workflow.md).
- **Output** is additional logical space on the relevant medium. Stage and destination each need space when both sets are retained. Simultaneous use on one filesystem adds up. Restore needs separate free output space. Unknown control overhead is not zero.
- **Time** is a range for warm local fixtures. A rate is bytes per second for the full step. Slow seeks, failing media, compression, tape positioning and a different file mix can dominate. The RAM range is a process reference and excludes the browser.
- Open a complete plan before staging or a complete build before copying for remaining-step estimates. For a whole ordinary TAR or ZIP, review checking and recovery separately. The ordinary reader retains records in RAM. The estimate grows with entry count. Even empty files have a per-file flush cost and can use space on disk. Partial selections and unsupported workloads must be measured independently. See the [schema 7 storage measurements](../validation/3.0-beta.1-compact-runtime.md) and [earlier timing samples](../validation/3.0-beta.1-index-options.md).

### CLI equivalents

For ordinary archives, count only explicit directory entries and give the decoded file byte total. The reader can reject metadata or path limits within the entry ceiling. A name or count alone cannot prove readability.

The first three examples use no workspace and do not open a source. Combine switches freely. A corresponding `--no-…` switch overrides a saved choice. `--rate 100MB` means 100,000,000 bytes per second. Use global `--json` for integer counts and per-step values.

```sh
python archivist.py forecast --files 100000 --directories 101 --name-bytes 42 --directory-name-bytes 24 --logical-bytes 1TB
python archivist.py --json forecast --files 100000 --logical-bytes 1TB --rate 100MB --hash-files --cache-fingerprints --cache-extensions --extension-bytes 3
python archivist.py forecast --ordinary --files 2000 --logical-bytes 1GB
```

For an existing workspace, replace the example IDs and paths. The first three calls read stored summaries. The last two **write** to the workspace. Check the settings change before running it and review the scan before confirming it. The scan below explicitly uses the minimum even if workspace defaults differ.

```sh
python archivist.py --workspace /control forecast --snapshot SCAN_ID
python archivist.py --workspace /control forecast --plan PLAN_ID
python archivist.py --workspace /control forecast --plan PLAN_ID --archive-bytes 500GB
python archivist.py --workspace /control forecast --build BUILD_ID
python archivist.py --workspace /control settings set defaults.scan.cache_fingerprints true
python archivist.py --workspace /control scan /source --backend filesystem --no-hash-files --no-cache-fingerprints --no-cache-extensions
```

### Check the outcome

Review **File-type totals and scan issues** on demand. Archivist groups extensions in memory while the estimated cost of the names,
counters and sort keys fits the current cache allowance. Many different
extensions or a drop in available memory can move the totals into a temporary
index in the control workspace. Closing the report operation releases the
index. Both paths keep byte totals exact beyond 64 bits. An error with the suffix report leaves the issues visible. Reopen after correcting the problem. Inspect **Jobs** and the scan or plan result for elapsed time, workspace samples and the observed high-water mark. Samples can miss short peaks. Stop and investigate low space or unproven coverage before using a partial result.

Continue with [the first archive](quickstart.md). Stage directly from the selected source to the retained staging area. Review copy to the separate destination and its readback. Keep those checks even without a scan-time hash. Use additional verification when required and rehearse recovery on a clean host with the source, project and staging disk unavailable. An estimated duration or a successful copy alone does not prove recoverability.

## Save a project or a report

**File → Save workspace copy…** saves a compressed project with observations,
plans and history. **Open project copy…** expands a copy into a new local
workspace. Rebind sources and check targets before use. A workspace export
contains private paths. Keep your original or staged data and recovery kit
separately. The disk workspace stays open. If a separate temporary project
is open, use its **Save project…** action to include its proposals instead.

**Review save** shows the temporary space for a snapshot of the disk workspace.
The CLI review provides the same `save_space` figures. Include free database
pages in this estimate and allow separate room for the compressed output.
The review shows reusable pages separately when present. They can hold future
workspace changes but still count towards this copy. The
database may grow before the save starts. The expanded image must fit
its SQLite page layout, the receiving runtime and the chosen volume.
Older builds may refuse images larger than 16 GiB. Use a current reader.
Earlier compatible saves still open in this build.

**Export selected scan…** produces a compressed report. Use the workspace
export to resume editing or [export a complete portable plan](portable-handoff.md)
for handoff. The [working data design](../plans/3.0/WorkingData.md) describes
proposed depth controls and temporary sessions. Today's scan does not drop
entries when you change a grouping preference.

## Group an existing inventory

In **Plan**, open **Advanced grouping and compression**. Leave **Prefer
grouping at depth** at zero to keep the largest fitting branches. Set it
to 4 to prefer groups rooted at `D` in `A/B/C/D/E/file`. Set **Outer
directory depth** to 2 to show `A/B` outside an archive anchored at `D`.
Open **Staging path** on the package row to check the actual result after
pooling. Small groups can share an archive, large groups can split and
files higher up the tree remain included. Restore retains the entire path.
Changing either depth needs a new plan from the same observation. You can
leave the original drive offline during planning.

```sh
python archivist.py plan SNAPSHOT_ID --group-depth 4 --outer-depth 2
python archivist.py packages PLAN_ID
```

These commands use your selected workspace. Substitute the recorded IDs.
Review creation before confirming. Listing packages only reads the plan.

### Keep folders together near a target

In **Create plan**, use the slider or type a grouping depth. Zero selects
automatic descent. Under advanced options, match the outer folders to the
preferred depth or keep the two independent. Matching depth zero sets a flat
outer layout. The factory setting keeps up to four levels. Both depth
controls accept the full range of the inventory (0 to 524,288). The
recorded anchor determines how many levels can actually appear.
Restored paths stay intact.

Review the package paths on the intended stage and disk copy. Archivist
checks known component and path limits, including temporary write names.
When the destination cannot report a limit, a write can still fail. If
the outer folders make paths too long, try a shorter destination root or
review a new plan with fewer outer levels. Member names inside the
archive must still fit the recovery format and the restore filesystem.

### Size a plan for a cartridge

Leave **Minimum goal**, **Target** and **Maximum** blank to use the
selected scans. Archivist derives a preferred package size from the
recorded costs and eligible file count. Omitted preferences use 10%
flexibility by default. Review the resolved numbers before saving. The
plan keeps its decisions when opened elsewhere.

Enter any individual constraint to override the calculation. The upper
bound on one archive is separate from the usable capacity of a cartridge.
Allow for metadata, other files, reserves, individual filesystem limits
and the recovery kit. Review allocation against the actual destinations.
Drive compression cannot guarantee extra space.

```sh
python archivist.py plan SCAN_ID
python archivist.py plan SCAN_ID --flexibility 15 --maximum 125GB
```

Use `--flexibility auto` for 10% or a percentage from 0 through 100 for
both preferences. Use `--target-slack` for the upper side alone. Supplying
all three sizes without a tolerance preserves whole-folder grouping up
to the maximum. The former `plan --media` size shortcut has been removed.
Media files used for allocation and placement still work.

For an existing scan, this example prefers four levels, permits an intact
branch up to 110 GB and leaves a hard maximum of 150 GB.

```sh
python archivist.py plan SCAN_ID --group-depth 4 --outer-depth 4 --target 100GB --target-slack 10 --maximum 150GB --no-cache-mix
```

For new ZIP and 7z plans the planner also checks each complete stored name,
header space and the selected method's expansion allowance. A provisional
group may split again in saved file order so the restore tool can read it.
This extra pass uses inventory metadata only. The original paths stay
intact. The plan explains whether the split was for header space, member
count or archive size. One file that exceeds the hard byte ceiling still
blocks the plan. A manual merge has to pass the reader checks itself.

An empty flexibility field favours intact groups up to the maximum. Zero
aims for target. Entering a percentage also lets compatible small groups
from different parents keep filling after they reach the minimum. With
a 10 GB minimum, a 100 GB goal and 10% flexibility, two 8 GB groups can
accept more small groups until the next one would exceed 110 GB. The
planner also checks whether it can keep enough for a final group.
**Merge small packages below** controls which groups can be combined.
Zero uses the flexible minimum. A group exactly at that threshold is large
enough to stay separate. To combine groups of 10 GB each, try 11 GB here
or `--merge-below 11GB`. A higher value can combine separate projects.
Review the grouping before accepting it. [Measured examples](../validation/3.0-alpha-fit.md)
show how this differs from changing target flexibility.

A lower keep-whole threshold can request earlier descent.
Counts and header costs matter. An oversized single file stays visible.
Raising a hard limit requires a new plan and independent capacity review.
Turn off file mix caching to avoid new reusable composition rows. Forecasts
can reconstruct that information from the same inventory while offline.
