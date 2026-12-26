# Operator workflow

For the running 3.0 development interface use the [GUI walkthrough](quickstart.md#gui-walkthrough).

The experimental ordinary TAR/ZIP reader is separate from sealed archive sets.
Listing reads metadata. Reviewing a data-only restore also reads and hashes
the selected regular files. Execution compares the bytes with the approved
selection and independently reads back the output. Allow for that extra read
on slow media. An interrupted or changed input can leave a partial output.
A selection hash records what you reviewed. It cannot authenticate the
original archive. Keep the original until independent verification.

For the proposed 3.0 workflow use the [separate interactive reviews](../../review/workbench/README.md). Their new commands are design examples.

Start with the [quickstart](quickstart.md) for installation and a complete small
CLI or GUI workflow. Keep the storage roles separate: source data, working evidence, build
staging, registered replica destination, recovery scratch and new restore output.
Do not place an output
inside any registered source, including an offline source omitted from a partial
build.

## Approve the control workspace before its first write

Choose a local workspace outside source and archive roots. The workspace is a
writable control location: inventories, plans, preferences, locks, job journals
and temporary verification indexes belong there. Scanning and planning need this
workspace permission even though they only read source files. It does not grant
permission to write to the scanned disks or to a future staging destination.

`doctor`, `inspect-storage` and an unapproved GUI start do not create a workspace.
Start the browser with an explicit candidate path:

```sh
python3 archivist.py --workspace /local/evidence gui
```

The first screen requires **Review workspace permission**, followed by **Approve
control workspace**. Review is read-only. Editing the path invalidates the review;
confirm the displayed path and current storage identity again. Only confirmation
opens or creates the chosen control workspace and its journal. A later process
requires another approval; no disk-wide permission is remembered.

The CLI displays the workspace review and requires `YES` at its interactive
prompt. For a deliberately unattended command, place `--workspace PATH --yes`
before the command. `--yes` approves that invocation's current workspace and
operation reviews, so check every requested path before using it. It does not
bypass changed identities, overlap checks, read-only mounts or other preflight
refusals. An unattended command without approval refuses before opening the
workspace for writes.

## Preserve source media explicitly

Recorded-source folder protection and whole-media assignments have different
scope. Folder protection prevents Archivist writes to known original paths and
observed aliases. A whole-media assignment additionally prevents every writable
Archivist role from sharing the source's observed volume or backing storage.
Choose control workspace, scratch, staging and recovery locations on separately
observed storage. Another directory or partition on the same observed disk is
insufficient.

For a new workspace, expand **Preserve source media before opening the workspace**
and enter existing original source directories, one per line. Review both these
assignments and the workspace before confirmation. The CLI equivalent is:

```sh
python3 archivist.py --workspace /control/evidence \
  --protect-source /media/original-a --protect-source /media/original-b gui
```

The paths are examples and need actual independent storage. Native inspection
uses the selected roots, not a device-wide discovery pass. Linux follows observed
block, partition, dependency and supported Btrfs identities; Windows observes
volume disk extents; macOS observes disk/APFS physical-store relationships.
Hidden controller topology, unsupported virtual/network storage or unavailable
identity cannot establish independence. Required unknown separation refuses with
an explanation; it does not silently fall back to folder-only protection.

An existing workspace without assignments keeps its prior folder protection.
Adding assignments is an explicit change through **Settings → Preserve source
media → Review protected source media…**, or through these CLI operations:

```sh
python3 archivist.py --workspace /control/evidence source-media show
python3 archivist.py --workspace /control/evidence source-media set \
  --revision CURRENT_REVISION --source /media/original-a --source /media/original-b
```

Replace `CURRENT_REVISION` with the integer returned by `show`. `set` replaces the
complete assignment list after current workspace and operation confirmation;
repeat `--source` for every retained root. Explicit `--clear` replaces the list
with an empty one and also requires the current revision and review. It does not
remove ordinary recorded-source folder protection. A workspace-opening
`--protect-source` flag cannot silently replace an existing policy.

The policy retains observed identities and a revision. Its presence marker makes
missing or interrupted policy storage an error, not permission to drop existing
protection. Changed/offline paths cannot authorize overlap. Native observations
remain OS-visible storage evidence rather than proof about hidden RAID members,
independent power or hardware write locks. Btrfs snapshot creation/removal changes
filesystem metadata and refuses when it would mutate designated source media.

## Workbench navigation and drafts

Use Sources, Plan, Archive and Recover for the main lifecycle. Media provides
registered destinations and contextual read-only observations, including image
inspection and explicit device health; Jobs holds the durable attempts and
Activity opens that view. The Archive revision overview shows recorded group
coverage, not current attachment or availability.

Long forms and current reviews are persistent tasks. Navigating to another
view or File command retains an unsubmitted draft in this tab (up to eight);
Resume restores it, Discard removes it. Back to edit from a write review
requires a new review. No draft, explanation, export or receipt grants write
authority; tab reload does not preserve drafts. Jobs and receipts are the
durable evidence for already accepted operations.

Encoding and sample controls stay with the selected package; snapshot and
build evidence stay by their records; transport inspections, calibration,
device observations and replica history retain their context and actual
results. Diagnostic and workspace-import receipts remain beside their
original requests. Imported workspaces never activate automatically.

## Inspect the operation before confirmation

Use **Operation details** to inspect full effective values, chosen paths, effects
and conditional steps. Opening the view does not perform the operation or its
live preflight. **Copy command** preserves supported complete intent without an
approval token; the two review-copy controls redact private strings. Incomplete
or unsafe executable representations remain unavailable. The
[details guide](operation-details.md) explains staleness, shell/platform binding,
clipboard fallback and the distinction between planned and observed work.

## Assign each write destination deliberately

Every application write starts with no authority outside the approved control
workspace. Choose the role and exact path for staging, destination registration,
copy, restore, export, import, snapshot or retention work. Review and approve the
operation before its temporary write scope exists. Registering a destination is
itself a write because it creates ownership evidence; registration does not
preapprove later copies. A reviewed source or archive input remains read-only.
Known source paths remain protected when their disks are offline.

The review binds permission to the operation, selected paths and observed storage
identities. A later change requires a new review. Execution restricts writes to
those targets and the operation's named working/probe files; it does not grant
the rest of the disk writable status. Inspecting a path, labeling it, or finding
free space never grants write permission. See the
[write-authority contract](../specs/22-write-authority.md) for the enforcement
boundary and refused operations.

This is an application permission boundary. Archivist does not change the OS
read-only flag, remount a source, or lock every attached disk against other
programs. Even a read can cause the host filesystem to update access-time or
journal metadata on a writable source mount. When original media must remain
physically unchanged, arrange the appropriate OS read-only mount or independent
hardware write protection before reading it. Keep cartridge write protection
enabled for tape read/capture work where the hardware supports it. The software
checks complement that protection; they do not establish it.

## Sources: establish what was observed

Run `python3 archivist.py doctor` before the first job. It reports runtime and
actual tool capability. Filesystem traversal is the default on every OS;
Everything requires an explicit `--backend everything` or saved opt-in.
A tool being present is not evidence of successful live Everything IPC. Set the
explicit ES path and `--instance` to the running instance when defaults do not
match; the shipped instance default is `1.5a`. See
[Windows acquisition](everything-windows.md) for setup and failure checks.
The [Settings guide](settings.md) explains shared defaults, atomic edits and
explicit overrides. Rescan with `--source-id SOURCE_ID` to retain source identity
while producing another immutable observation.
For an explicitly frozen source, [the Btrfs guide](extensions.md) describes owned
snapshot creation, scanning, consistency boundaries and guarded removal.

Scanning records an observation, not a storage snapshot. Review included,
excluded and error entries before planning. `--hash-files` adds recorded content
hashes and costs an additional source read. It improves later change detection
but cannot freeze a running application across multiple files. Keep source data
available until artifacts have been built and independently checked.

Use **Rescan source** to create a new observation for the same registered disk.
**Compare observations** chooses another completed observation of that source and
reports recorded differences without reopening the source. Load older scan pages
if the desired baseline is not visible. CLI equivalents are
`scan ROOT --source-id SOURCE_ID` and `scan-diff NEW_SCAN_ID BASELINE_SCAN_ID`.
Equal size and modification time are not proof of equal bytes; the comparison
distinguishes recorded hashes from metadata-only evidence. A report page is
bounded, but computing its totals still walks both inventories. When
coverage needs review, the report identifies the affected side and shows
issue, error and exclusion counts. Check the issues and rescan with filesystem
enumeration before interpreting a missing path as a deletion. A new scan
preserves the earlier plan and its original observations.

## Plan: review grouping and media fit

A plan keeps fitting subtrees together and records its decisions. Minimum and
target sizes are goals; maximum limits are enforced. Package identities and
membership drive selection, including packages outside the visible page.
Changes and reverts produce new immutable revisions; use `diff` to review them.

`allocate PLAN_ID --media media.json` reads a JSON list of media descriptions.
An illustrative entry is:

```json
[{"id":"disk-a","capacity":1000000000000,"reserve":50000000000,"occupied":0,"max_file":250000000000}]
```

These values are examples, not an LTO profile. Capacity, reserve, occupied and
max_file are bytes. Add `"kind":"ltfs"` for an LTFS placement so its ownership
and commit-control bytes are also budgeted. This plans bytes; it does not register
or qualify a tape mount. Add `--bundle PATH` to use checked actual build lengths.
Unbuilt plans use conservative estimates without predicted compression credit.
An estimated fit still requires real destination preflight. An unspecified
preservation option can use a saved build's measured profile; an explicit
incompatible profile cannot borrow its artifact sizes. `review` uses its selected
profile and discloses conservative extended-metadata allowances. Unbuilt PAR2
sidecars are not part of immutable plans and are excluded from ordinary allocation;
requested build preflight budgets them, and built-set allocation uses actual
sidecar lengths. Reallocate with the completed `--bundle` before final media copy.

Use `review PLAN_ID --output NEW_REPORT --format html` for an offline bounded
review, `estimates PLAN_ID` for advisory measured-history forecasts and
`duplicates PLAN_ID` for recorded-hash groups. Each report states its page,
coverage and evidence basis. See [review and calibration](review-and-calibration.md).

Each allocated medium includes a payload's directory-metadata dependencies.
Shared metadata is stored once within a medium and charged again on any other
medium that needs it. A group that cannot fit intact remains unallocated.
Use the returned `media.packages` as the concrete copy selection. Explicit copy
`--package` arguments remain exact and may deliberately omit dependencies; read
the resulting missing/unknown metadata diagnostics.

## Archive: build, verify, then copy

Build preflight binds approval to the plan, paths and selected identities. It
checks relevant sources and retained staging needs. Current staging retains the
whole completed set; a largest-package scratch estimate is insufficient.
The CLI prompts before execution; `--yes` approves the current preflight and
does not disable safety checks.

Progress reports the current step and package separately. A build package counts
complete only after content verification and recoverable kit publication. Copy
counts completed copies, then performs replica readback; an unknown verification
total stays unknown rather than being presented as a false percentage.

Cancel through the GUI or Ctrl+C. Hash and streaming boundaries observe
cancellation, and owned zstd children are terminated and reaped. Kernel/device
I/O can still delay return. Check reported paths and state before retrying.
Do not remove a journal or edit seals to force a resume. Exact-capacity retries
credit only checked, owned existing bytes; orphan fragments still consume space.

Register the chosen destination with `dest PATH --label LABEL`. A registration
review identifies the ownership marker and chosen destination before permission
to create them is granted. It is not a tape-format operation. Use mounted LTFS only with its explicit
experimental option and the [qualification worksheet](ltfs-qualification.md).
Copy verifies the sealed source kit, writes without replacement and reads the
replica back. A replica receipt permits idempotent catalogue reconciliation after
a publication/catalogue interruption. Mounted LTFS uses exclusive creation,
checked prefix retry and a final bound commit record; it needs a sealed helper
advertising that protocol. Neither protocol certifies cartridge unload/reload.
Use [replica verification](replicas-and-health.md) to record separate later events.

The [extension guide](extensions.md) describes optional `--preservation
posix-user-xattrs-v1` and `--parity-percent N` build options, their format and
capacity effects, and deliberate repair procedures.

## Recover: check scope before extraction

`find BUNDLE QUERY` searches checked manifests and proposes whole-package IDs.
It reports whether directory metadata is present, missing or unknown, and does
not verify payload bytes. A selected package may contain files beyond the match.
Review the proposed selection and required copies before restoring. `--mode
subtree`, `--kind`, `--min-bytes`, `--max-bytes` and repeatable `--package` restrict
search, while the resulting review shows how many additional whole-package
members extraction includes. Search filters do not become partial-file extraction.

`verify BUNDLE` checks the stored selection; `--package` narrows that selection.
The result distinguishes stored set scope from verification scope. A successful
check of one package does not verify other packages in a complete set.

Restore always requires a new output path. It does not merge into existing data.
Use `--permissions` only when restoring ordinary recorded mode bits is intended
and supported by the target platform. The baseline does not restore xattrs; the
optional user-attribute profile does, or requires explicit `--discard-xattrs`
acceptance with reported metadata loss. Neither of those profiles restores ACLs,
ADS, link relationships or filesystem images. Separate
[native metadata profiles](native-metadata.md) preserve selected Apple forks or
Windows ADS; their native, portable and discard restore policies remain explicit.

On another machine, keep the set together. Select an existing writable scratch
directory on ordinary local storage, separate from both the archive set and new
restore output. Neither location may be an ancestor or descendant of scratch.
Verification also needs permission to write temporary indexes there; it never
uses the source/archive directory or an implicitly discovered system temp path.
For current helpers that list `--scratch` in their own `--help`, review the
chosen locations interactively:

```sh
python3 RESTORE.py . --scratch /local/recovery-scratch
python3 RESTORE.py . --to /restore/new-output --scratch /local/recovery-scratch
```

Enter `YES` only after inspecting the current review. A deliberately unattended
invocation can use `--yes` to approve its exact selected locations. A restore
additionally binds approval to its new output, containing storage and owned partial files.
Scratch permission does not authorize writing the archive. Application-led
verification uses the already approved control workspace as scratch. Older
archive sets retain their original sealed helper and interface: inspect that
helper's `--help`, follow its recorded recovery instructions, and never replace
it merely to add newer flags.

Python 3.8+ can restore plain TAR and ZIP Store. Gzip and ZIP Deflate require
zlib, bzip2 requires bz2 and XZ requires lzma. Zstandard payloads need the
`zstd` executable. For GNU and USTAR payloads the independent reader restores
the full manifest timestamp where the destination supports it. Raw TAR
extraction gives whole seconds. The helper does not need the original application
workspace, source disks or installed Archivist package. Retain trusted digests
separately: coherent replacement of a set and all its hashes defeats a checksum's
authenticity, even though accidental corruption remains detectable.

## Select a platform for each role

Windows is suitable for ordinary mounted-file scanning, planning, disk archive
creation, verification and recovery. Everything is an optional Windows scanner;
filesystem scanning is the portable default. A Windows laptop's inventory can
inform a Linux host's plan, but Windows drive letters and old observations do not
authorize execution against newly attached Linux paths. Reobserve/rebind the
actual sources and review the Linux destinations. Complete sealed archive sets
can be moved intact and independently verified on the other host.

The experimental native tape path is Linux with a supported `st` character
device, and the mounted LTFS adapter also has an explicit Linux qualification
boundary. A SAS or Fibre Channel HBA alone does not prove the drive, cable,
firmware, kernel driver and media combination works. Use the
[compatibility guide](compatibility.md#media-scope),
[sequential tape workflow](sequential-transport.md#experimental-native-linux-tape)
and physical qualification worksheet for the actual tower. Native Windows tape
and macOS tape are not implemented. CI evidence and modeled tape tests do not
substitute for a sacrificial-cartridge test and independent recovery on that
hardware.

## Local browser lifecycle

The GUI is a loopback service opened with a session token. Its compatibility
loader leaves readable guidance when the browser lacks required features.
Use **File → Quit service** to shut it down. Closing the tab leaves a running job
and service alive. After a lost connection, inspect status before retrying a
mutation; the interface does not blindly resend it.
