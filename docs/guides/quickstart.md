# Quickstart: your first verified archive

Use this walkthrough with **disposable files** before archiving valuable data.
Try both application-led and independent recovery. The short
[README](../../README.md) introduces the project; the [operator guide](operator.md)
explains the complete safety and review model.

## Run Archivist

For a managed local copy, see [installation, repair and rollback](installation.md).

1. Download the latest stable portable ZIP or TAR.GZ from
   [GitHub Releases](https://github.com/Julesc013/archivist/releases/latest),
   extract everything together, and check the release's `SHA256SUMS` against
   the downloaded archive. A checksum is not an independent publisher signature.
   A source checkout can also run directly.
2. Use Python 3.8 or later, preferably an actively maintained interpreter, with
   linked SQLite 3.31.0 or later and the required runtime capabilities. The
   application has no mandatory third-party Python packages. Plain TAR and gzip
   require only Python; Zstandard requires the `zstd` executable. Optional tools
   are described in [compatibility](compatibility.md) and [extensions](extensions.md).
3. To check the interpreter separately, run the following optional commands.

   ```sh
   python3 archivist.py doctor
   python3 archivist.py --help
   ```

   Windows users can substitute `py -3` (or their chosen Python executable).
   `doctor` reports capability without opening a writable workspace. Read the
   details rather than assuming a Python version proves SQLite capability.
4. Open a launcher directly in the extracted directory. The GUI starts the local service and opens a browser.

   | OS | GUI | CLI |
   |---|---|---|
   | Windows | [GUI.cmd](../../launchers/GUI.cmd) | [CLI.cmd](../../launchers/CLI.cmd) |
   | Linux | [GUI.desktop](../../launchers/GUI.desktop) or [GUI.sh](../../launchers/GUI.sh) | [CLI.sh](../../launchers/CLI.sh) |
   | macOS | [GUI.command](../../launchers/GUI.command) | [CLI.command](../../launchers/CLI.command) |

   Launchers locate the application independently of the working directory.
   Unix launchers accept `ARCHIVIST_PYTHON` to choose an interpreter. An installed
   wheel downloaded from the official release exposes the `archivist` command;
   the distribution name is `archivist-archive`, not an assertion about an
   unrelated package named `archivist` on a public registry. Installation is
   optional; see [Contributing](../../CONTRIBUTING.md#build-and-distribution-checks)
   for distribution checks.

## Run a disposable rehearsal on dev

From the extracted portable kit, run one command. On Windows replace
`python3` with `py -3` or your chosen interpreter.

```sh
python3 -ISB scripts/installed_recovery.py
```

The script accepts no paths. It creates a private temporary directory
and approves operations on its own sample files. It disconnects the
source path during planning, brings it back for staging and removes it
before copying. After readback it takes staging offline, copies from
the first replica and uses the second replica's reader for a selected
and a full restore. It checks paths, bytes, an empty folder and scratch
cleanup. Keep the JSON result with the ZIP digest.

Look for `RESTORED_VERIFIED`, two `copy_readbacks`, `scratch_empty` and
`temporary_directory_removed` both true. A failure exits nonzero. This
uses one temporary filesystem and plain TAR. Separate media, compression,
optional tools and the desktop need their own tests.

## Prepare the demo

From the application directory, create a new `demo` directory with these
subdirectories: `source`, `staging`, `replica`, and `scratch`. Put a few disposable
files and a subdirectory in `source`. Leave `demo/control`, `demo/staging/archive-set`
and `demo/restored` absent so Archivist can create them under review. Keep all
these roles outside the source tree. Do not reuse an existing valuable directory.
Choose either the GUI or CLI walkthrough for each fresh demo. To try both, use
separate demo directories and substitute their paths; completed outputs are
not intended to be overwritten.

This tiny demonstration can use separate folders on one disk. It does **not**
exercise whole-media exclusion or demonstrate independent failure domains. For
actual original disks that must remain unchanged, arrange an appropriate
read-only mount or hardware write blocker and explicitly assign
[protected source media](operator.md#preserve-source-media-explicitly), with the
control, scratch and all write roles on separately observed backing storage.
Inspect real source and staging paths using `inspect-storage PATH --role source`
or `--role staging`. The [filesystem matrix](filesystem-support.md) identifies
limits on mounted drivers, roles, metadata and tape.

## GUI walkthrough

These steps describe the **3.0 Beta 1 development build**. For a published build follow the guide inside
that download. Launch the GUI directly or use the following terminal shortcut.

```sh
python3 archivist.py --workspace ./demo/control gui
```

Use a fresh control directory for this walkthrough. Check the [schema 12
upgrade notice](migration.md#trying-30-development-builds) before using an
older workspace. On supported Linux and macOS configurations a validated
private default can open directly. Windows still requires workspace review.
The header button switches light and dark for the current session. A narrow
window has an **Open navigation** button for the same sidebar. Escape closes
the drawer. **Archive library** brings together recorded staged sets, stored
copies and the offline catalogue.

1. **Open control workspace.** Choose the local control directory. For the demo use the full path to `demo/control`. Review workspace permission and approve the workspace. Changing the path or protected roots invalidates the review. The workspace stores inventory, plans and operation evidence.
2. **Source.** Choose **Scan a source**. Enter `demo/source` or browse to it. Keep the saved workspace default. Leave the extra read for SHA-256 off. See [scan options](scan-options.md) for temporary work or folder totals. Choose **Scan** to review the observation that will be saved, then **Confirm scan**. Inspect counts, exclusions and errors. **Edit failed scan** reopens the failed inputs. A previous result must be selected explicitly after a failure.
3. **Plan.** Choose **Create plan**. The current scan is selected. When adding drives, check the number and size of the selected scans. **Use the latest listed scan of each source** selects one observation per source from the loaded list. Load older scans on Source first if a drive is missing. New development workspaces use PAX TAR with Zstandard 3 for files. Install `zstd` on the build and recovery hosts or choose **Plain PAX TAR** for uncompressed storage. Review the size goals and **Confirm plan**. The first archive opens automatically. Select another bar segment or row to inspect its files. On a narrow display use **View files** or **View folders** and **Back to archives**. Open **Edit groups** only for manual changes. The minimum guides merging, the target is a preference, and the maximum counts TAR overhead. A tiny source can legitimately stay below the minimum. The directory metadata package is separate. Outer depth defaults to four and affects only the layout outside archives.
4. **Stage.** Choose **Next: stage archives**, then **Choose staging folder** and enter the new output path `demo/staging/archive-set`. Choose **Review build**, check the paths and available capacity, then **Confirm build**. **Back to edit** changes the draft. A partial build retains its completed packages. Use **Continue build** with the remaining attached disks, or **Reconnect staging** after a move.
5. **Copy.** Choose **Next: copy archives**. For one complete set, select it and choose **Choose destination**. If needed register `demo/replica` as a disk destination. Registration and copy require separate approvals. Leave **Space reserve and size limits** closed for an ordinary disk with no extra budget. **Manage disks and destinations** lets you register a drive in advance. Choose **Review copy**, then **Confirm copy**. Inspect the separate readback result. Keep the stage. For mounted LTFS or experimental sequential transport, use the [workshop guide](workshop-first-archive.md) before any physical rehearsal.
6. **Recover.** Choose **Next: test recovery** for a single complete copy with recorded readback, or **Recover** on the intended stored copy. Verify its contents, choose separate scratch and enter a new restore path. Review and confirm the restore. Compare the files and empty directories against the originals and test the independent recovery kit.

After reopening the workspace, use **Recover → Choose a recorded copy or
staged set**. Check the location and whether it covers the whole plan.
Changing a drive letter or mount path keeps the required catalogue. On the
next search, verification or restore, a different catalogue stops the action.
**Choose another set** clears this requirement and the previous restore
choices. With no workspace, enter the archive folder directly. A successful
search or check remembers its catalogue for the current selection.

Choose **Restore specific files or folders** to limit the output. Leave the
list empty to restore all selected packages. If you accept metadata loss,
the summary under **Permissions and metadata** shows that choice even when
closed. For packages spread over several archive sets, open **Recover across
archive sets** and keep the session path to continue on the next disk.

To move an existing checked copy between two disks that share one bay,
use [two reviewed transfers through an intermediate disk](replicas-and-health.md#when-two-disks-share-one-drive-bay).
You can leave the original sources and staging offline for both transfers.

For removable sources, finish the scan and wait for the task to close before
disconnecting. Use **Adjust plan** to try different grouping from exactly the
original scans, even when the disks are offline. This creates an independent
plan. To preserve prior moves and locks as history, edit the existing plan
instead. Reconnect before staging. A changed mount, identity, path, size or
recorded hash can require a fresh review. A scan without hashes cannot establish
that equal-size, equal-timestamp files stayed identical. The stage computes
hashes while reading and verifies the resulting archives.

Each inventory has its own recovery folder. The name normally ends in the
last eight characters of its scan ID. If two names would match, even on a
case-insensitive disk, a new plan adds a number to distinguish them.
Reordering the same scans keeps the names stable. Existing plans retain
their recorded names.

For several staging or destination disks, see [automatic placement](multiple-staging-disks.md).
Use **Drives** beside a path to see OS-reported locations. The list can be
incomplete. It never mounts, initializes or formats a device. Use an explicit
path if needed. Read the proposed paths, command and changes under **Operation
details**. Choose one way to execute each action. If you use the terminal,
refresh the desktop afterwards to see the result.

Each archive must fit the independent reader's entry limit as well as
the configured byte maximum. Very large groups can split on count alone.
If planning reports `MEMBER_PATH_LIMIT`, the recorded source name plus
its archive namespace exceeds 32,768 UTF-8 bytes. The scan remains in your
workspace. Review the problem entry and select a narrower root when possible.
If `MANIFEST_LIMIT` appears, the encoded member record exceeded 128 KiB.
The record includes both path spellings, the ordinary metadata and any
attributes selected for preservation. A shorter source root can help.
Attributes known only when building are checked at capture. Do not treat
a retained observation as a recoverable archive.

The folder picker uses the local desktop where the service runs. It needs Tk and an accessible display. Type or paste a path if the picker is unavailable. To create a new output, pick an existing parent and check or edit the proposed child name. Opening a picker never approves a write.

While scanning, the counters describe the files observed so far. Type estimates use names. Unknown totals have no percentage. After completion the bar follows the displayed results. Read its label for scope and units. A page of files, a TAR budget, measured stage size and a readback total answer different questions. **Jobs → Details and events** retains attempts and outcomes.

Expand the command in the review or open **Operation details**. Copying a command grants no permission. Use the matching shell on the same host, check paths again and approve in the terminal. Run either the GUI action or its equivalent once. When checks fail, inspect the reported reason. A real overlap or changed identity must be resolved.

Where provided, the release's downloadable `-tutorial.zip` contains actual
screenshots from its qualified browser run. Use the tutorial corresponding to your artifact. For
missing browser capabilities, interrupted jobs or uncertain requests, see
[compatibility](compatibility.md#browser-behavior), [durable jobs](durable-jobs.md)
and [GUI recovery](gui-recovery.md). **File → Quit service** closes the local
service; closing its browser tab leaves the service and accepted work running.

## CLI walkthrough

Run the steps in order from the application directory. `SNAPSHOT_ID`, `PLAN_ID`
and `DESTINATION_ID` are literal placeholders: replace them with the actual
snapshot, plan and destination IDs printed by the relevant commands. Each
new CLI process reviews its workspace; the interactive shell reuses its approved control workspace (including when opening the GUI). Enter `DETAILS` at the human workspace prompt to display the exact review; `--json` retains structured output. State-changing output operations also review
their exact targets. Inspect the displayed paths and enter `YES` only for the
intended review. The examples omit automatic approval.

```sh
python3 archivist.py --workspace ./demo/control scan ./demo/source --backend filesystem
python3 archivist.py --workspace ./demo/control plan SNAPSHOT_ID --codec none
python3 archivist.py --workspace ./demo/control packages PLAN_ID
python3 archivist.py --workspace ./demo/control review PLAN_ID --output ./demo/plan-review.html --format html
python3 archivist.py --workspace ./demo/control build PLAN_ID --output ./demo/staging/archive-set
python3 archivist.py --workspace ./demo/control verify ./demo/staging/archive-set
python3 archivist.py --workspace ./demo/control dest ./demo/replica --label "Demo replica"
python3 archivist.py --workspace ./demo/control copy ./demo/staging/archive-set --destination DESTINATION_ID
python3 archivist.py --workspace ./demo/control find ./demo/staging/archive-set notes.txt
python3 archivist.py --workspace ./demo/control restore ./demo/staging/archive-set --output ./demo/restored
```

The example search assumes a `notes.txt` file; use your actual demo filename.
Search shows the packages containing each match. Use **Add to restore** for a
specific file or directory. In the shell copy the exact path including the
source namespace from a search result. For example, if the search returns
`photos/2024/notes.txt`, try the following command with a fresh destination.

```sh
python3 archivist.py --workspace ./demo/control restore ./demo/staging/archive-set --output ./demo/one-file --member 'photos/2024/notes.txt'
```

Repeat `--member` to include more files or trees. The copied `RESTORE.py`
in newly built sets accepts the same option with `--to`. Every selected
package must still decode and verify. Limiting output saves destination space
but may require reading the entire set. For a known subset, use `--package`
to choose the packages to read. Include every package that holds part of the
tree. An older kit may only support whole packages. Keep its reader intact.

Open `demo/plan-review.html` for the offline plan report and
`demo/staging/archive-set/ARCHIVE.html` for the sealed catalogue.

`--quiet --json` produces machine-readable results; handled errors use stderr
and exit 2, while an interactive interruption exits 130. A noninteractive
mutation requires explicit current approval; deliberate use of `--yes` approves
those reviews and never bypasses identity, overlap or capability checks. Prefer
interactive review while learning. Use [operation details](operation-details.md)
for frozen copyable intent and separate redacted review summaries.

### Mix PAX and ZIP on dev

Choose **ZIP Store** for uncompressed data or **ZIP Deflate** for compressed
data. Store and Deflate use ordinary files and paths. Choose PAX for extended
attributes, forks or alternate streams. Directory metadata, including empty
folders, remains in separate plain PAX packages. Always keep the whole recovery kit.

In **Plan**, select a payload package, choose **Encoding…**, change its format
and save the revision. Inspect the revised estimate and file list before building.
For example, a CLI plan starting with PAX can assign two selected groups to ZIP.
Replace the example IDs with payload IDs from `packages PLAN_ID`. Save this
as `recipes.json` in the demo directory.

```json
{
  "codec_changes": {
    "P000001": {"codec": "zip-store"},
    "P000002": {"codec": "zip-deflate", "level": 6}
  }
}
```

```sh
python3 archivist.py --workspace ./demo/control edit PLAN_ID --changes ./demo/recipes.json
python3 archivist.py --workspace ./demo/control packages REVISED_PLAN_ID
python3 archivist.py --workspace ./demo/control build REVISED_PLAN_ID --output ./demo/staging/mixed-set
python3 archivist.py --workspace ./demo/control verify ./demo/staging/mixed-set
```

Use `plan SNAPSHOT_ID --codec zip-deflate --level 6` to start with ZIP for
all data packages. Deflate levels are 1–9. Each ZIP is limited to 65,536
members and an 8 MiB central directory. Planning splits by count and refuses
an oversize central directory. Use smaller groups or PAX for those cases.
ZIP headers have coarse timestamps. The sealed manifest retains nanoseconds
and ordinary mode bits. Recover with the accompanying `RESTORE.py` for checked
metadata, paths and contents. An older reader can refuse this feature.
ZIP calibration retains the measured artifact length for that observation and setting. TAR history uses its own ratios.

[Compare current originals with the staged files](scan-options.md#compare-current-originals-on-dev)
only if another read of the original is needed.

### Mix non-solid 7z into a plan on dev

Choose **7z LZMA2** for separately compressed files or **7z Copy** to store
uncompressed bytes. The equivalent CLI setting is `--codec 7z-lzma2 --level 6`
or `--codec 7z-copy`. Use the same package selection and slider as for ZIP.
A 7z package supports up to 65,536 ordinary files and an 8 MiB header.
The planner can refuse a large group sooner to leave room for encoded names.
Keep each file's complete namespaced path. Directory records stay in PAX.
Use the supplied reader for timestamps and permissions. See the [format
limits](../specs/03-bundle-format.md#non-solid-7z-on-dev) before importing
external files.

### Re-encode a verified set on dev

With access to the original workspace, revise compression or move recorded files
and folders in a saved plan. In **Stage → Build saved plan**, choose a new output directory
and set **Re-encode from archive (optional)** to the earlier set directory.
Leave this field empty for live originals. A CLI example is

```sh
python3 archivist.py --workspace ./control build REVISED_PLAN_ID \
  --from-archive ./old-set --output ./new-set
```

For partial sets built from **the same saved scan**, add a directory with
**Add input location** for each additional set. Repeat the CLI option in the
order you want to use the copies.

```sh
python3 archivist.py --workspace ./control build REVISED_PLAN_ID \
  --from-archive ./first-part --from-archive ./second-part \
  --output ./combined --parity-percent 5
```

Use sealed sets accepted in this workspace. An identical replica works.
Keep all selected sets connected through readback, including during resume.
Within one plan the first matching location supplies each package. Across
plans, use disjoint input groups. For example, combine the Documents group from
one revision with the Media group from a later revision that split it in two.
Review checks the saved file identities, including empty files, before opening
the payloads. An overlap or missing member stops the build. Package numbers
can repeat across plans. The receipt records the plan and catalogue that
supplied each group. Common directory evidence is expected. If two copies disagree about the same package's members or hashes,
review stops. To change input order after starting a build, use a fresh output.
Use the same observations, source namespaces and directory evidence. A file
or folder may change packages while retaining its complete original path.
Both sets must use ordinary files. Supply all contributing packages.
If any inputs have PAR2, keep at least the highest percentage with `--parity-percent`.
A foreign archive or a new scan cannot replace this input.

Check how many input packages the review expects to open at once. For example,
twelve folders packaged in separate, consecutive runs can merge with one reader.
Interleaved files keep readers open between the first and last file in each
input. By default Archivist runs up to four decoders and leaves the decoded
cache off. You can merge smaller groups first or allow temporary storage.

For a wider merge or to read an input archive fewer times during a split,
set **Temporary space limit (MiB)** after choosing the input archive.
The CLI accepts a byte count or a size with units.

```sh
python3 archivist.py --workspace ./control build REVISED_PLAN_ID \
  --from-archive ./old-set --output ./new-set --conversion-scratch 8GiB
```

The example allows up to 8 GiB of **uncompressed file contents** in the control
workspace. Review the location, required bytes, temporary reads and estimated
archive reads avoided. Large savings on a slow archive drive can mean *more*
total I/O on the computer. Set zero to disable caching. The limit applies only
to this attempt. Reconfirm it on resume. Use a private workspace. On Unix
the name is removed before writing decoded content. On Windows the file
requests deletion when the last handle closes. Neither behaviour securely
erases the underlying storage. A snapshot or other open handle can retain
data. A retry never reads a previous temporary file. Keep previous archive
sets intact.

Review the catalogue digest, read estimate and output allowance. With no cache,
each output checks and decodes every contributing input in full. Moving one file from A
to B can cost four passes over A and two over B when both outputs are rebuilt.
Splitting A into ten outputs can cost twenty passes. The estimate includes
requested packages that might later pass reuse checks. It counts payloads
and excludes metadata, retries and device overhead. It is a logical estimate
of reads, independent of the space reservation.

The writer checks metadata and file hashes, including the unread remainder
of an input after the last selected member. Cached inputs receive a full check
on first decode. The writer rechecks each selected file against its manifest.
Original payload reads are zero. The new set receives independent readback.
Keep the parent available until completion. Continue a partial build with the
same parent and options. The new sealed set can then be restored independently.
Keep other verified copies until your recovery policy is satisfied.

### Control space during scans and initial plans on dev

Choose **Settings → Resources → Free space to keep for other work** in bytes,
or pass `--workspace-reserve 25GB` to `scan` or `plan` for one attempt.
25 GB is an example. Zero adds no margin. Scans and new plans freeze this
choice. Ensure that the control volume also has room for journals and scratch.

Archivist checks available space at admission, during cooperative progress
checks including long SQL operations, and before finalising the observation or
plan. These checks sample the host's free-space report. Other writers, a
transaction or a blocking external tool can consume space between checks.
A threshold cannot guarantee unused capacity. The JSON field `control_space`
reports sample count, minimum free bytes and sampled catalogue peaks
(database, WAL, SHM and rollback journal). Allocation is unknown where the host
cannot report it. These figures exclude separate scratch and other workspace
files. Do not use them as a complete bound.

If the threshold is reached, free space on the selected control volume, check
Jobs for the outcome and start a fresh reviewed attempt. Interrupted enumeration
does not resume from a path. Do not delete SQLite sidecars or trust a failed or
interrupted scan. Earlier complete observations and revisions remain available.

## Inspect an ordinary archive on dev

In the Archive library choose **Open TAR, ZIP or 7z…**. Pick a local file or
paste its path, then choose **List entries**. Inspect a member for its
recorded name and format-specific metadata. **Next entries** rereads and
checks the listing. Changing the path or format clears the old results.
The same operation is available from a terminal.

```sh
python3 archivist.py archive open ./samples/photos.zip
python3 archivist.py --json archive open ./samples/records.tar --format tar --limit 25
```

This read does not create a workspace or extract data. Automatic detection
checks the opened file. Choose `--format tar`, `--format zip` or `--format 7z` for an ambiguous
signature. Ordinary input supports [non-solid 7z](../specs/03-bundle-format.md#non-solid-7z-on-dev), ZIP Store/Deflate and TAR. TAR can be plain or
wrapped in gzip, Zstandard, bzip2 or XZ. Zstandard requires the `zstd` command.
Each page of a compressed TAR decodes the entire stream. Checking selected files
hashes them in that same pass. Restore review takes one pass. Execution validates
the listing again, then decodes once more in archive order to recover the selected
files and check the trailer. No expanded TAR scratch copy is created. For an
Archivist set use the matching recovery kit to retain metadata and compare
against its original digests.
PAX, USTAR, V7 and GNU ordinary records share the TAR reader. An exact dialect
may be indeterminate. Unsupported entries, links, encrypted archives and
ambiguous names can stop the whole listing.

Use `--cursor TOKEN` with the same input and format to continue. Each page
reopens the file and checks the full listing again. This avoids keeping files
open between requests and costs another metadata pass. The limit is 100,000
entries per archive, 128 components per path and 32 MiB each for listing data
and metadata reads. A page returns at most 100 entries and 512 KiB of encoded
entry records. Metadata probes can touch adjacent bytes. Matching listings
cannot establish content integrity. Keep the original archive for independent
verification and recovery.

## Independent recovery

Keep the entire sealed archive set, including its original `RESTORE.py`,
`README.txt`, catalogue, receipts, manifests and payloads. Move a checked copy
of that set to a second host when possible. Do not replace the sealed reader.

For a current helper which lists `--scratch` in its `--help`, change into the
archive-set directory and run (replace example paths with actual locations):

```sh
python3 RESTORE.py --help
python3 RESTORE.py . --scratch /path/to/existing-scratch
python3 RESTORE.py . --to /path/to/new-restore --scratch /path/to/existing-scratch
```

If you have the **previously recorded** SHA-256 of `ARCHIVE.json`, add
`--expect-catalogue-sha256 DIGEST` to either current reader command or to
Archivist's `find`, `verify` or `restore`. Use all 64 hexadecimal digits from
your saved record. The short value on screen identifies the selection.
**Operation details** shows the full argument. This distinguishes sets that
reuse a path. Identical copies of a set can share the same catalogue, so use
the replica history when you need evidence for one particular disk.

Choose existing local scratch that is neither inside nor an ancestor of the
archive set or new output. It holds temporary verification indexes. The restore
output must not already exist. Interactive confirmation approves only those
selected write locations; `--yes` is an explicit approval for deliberate
unattended invocations, not necessary for this walkthrough. Older sealed helpers
can have different arguments; follow their own `--help` and recorded instructions.

No installed Archivist package, original source, or original workspace is needed.
Use Python 3.8+ with its standard library (and `zstd` if needed for the payload).
Check the restored file bytes, empty directories and any requested metadata. A
baseline archive preserves ordinary bytes and recorded ordinary metadata; more
metadata requires an explicitly selected [preservation profile](native-metadata.md).
Checksums establish consistency with the supplied catalogue, not authenticity.

### Very deep restores on the development branch

The Linux single-set reader can restore ordinary logical files whose full paths
exceed a 4,096-byte pathname call. It uses relative directory handles only when
the host reports compatible byte limits and supports all required operations.
Review `destination_names.component_relative` for the selected restore. The
new output and private working directory themselves must fit. Existing limits
on member names, individual components and output capacity still apply. Other
software may be unable to open or remove such trees by full name.

Use the matching sealed reader. Native streams, extended-attribute profiles,
multi-set recovery and outside archives retain their own checks. Earlier
helpers can refuse these paths. Keep the original archive through independent
readback and check that the restored names are usable on the intended host.

## Next steps

- [Operator workflow](operator.md): source protection, approvals, capacity,
  interruption and finalization.
- [Multiple staging disks](multiple-staging-disks.md) and [archive fleet](archive-fleet.md)
  for real collections and copies; [collection recovery](collection-recovery.md)
  for sets spanning separately attached media.
- [Multi-disk to tape](multi-disk-to-tape.md) and [LTFS worksheet](ltfs-qualification.md)
  for explicitly experimental tape operations. Do not infer physical support
  from a passing software fixture.
- [Validation](../validation/README.md) for exact release evidence and limits.

### Choose TAR headers independently of compression

Use **Advanced grouping and compression → TAR file headers** or
`plan SNAPSHOT --tar-format gnu --codec gzip --level 6`. PAX is the default.
This plan-wide setting affects TAR file groups, including groups changed
from ZIP later. ZIP files use their own headers. Directory metadata stays PAX.
To change the TAR dialect, create another plan from the same recorded inventory.

| Header | Use | Limits |
| --- | --- | --- |
| PAX | Default, including supported extended metadata | Use the matching preservation profile at build time. |
| USTAR | Strict legacy consumers | Files below 8 GiB, nonnegative seconds below 2³³, name up to 100 encoded bytes and optional directory prefix up to 155 bytes. The namespace counts. |
| GNU | Long file names and large sizes | Ordinary files only. GNU-specific readers are needed for extensions. |

GNU and USTAR use whole seconds. Use the independent recovery kit to restore
the recorded nanoseconds where the destination allows it. Incompatible
headers stop the plan before any original payload is needed. The V7 reader
is for ordinary input only.

### Change compression without rescanning

A new workspace uses Zstandard at level 3. Gzip, ZIP Deflate, XZ and 7z LZMA2 start at 6.
The bzip2 default is 9.
Zstandard accepts levels 1–22. Levels 20–22 trade additional time and memory
for a possible reduction in size. Gzip, ZIP Deflate, 7z LZMA2, XZ and bzip2 accept 1–9. XZ and bzip2 need the Python `lzma` and `bz2` modules respectively on both hosts. High XZ levels can require substantial memory. Level zero
selects plain TAR, ZIP Store or 7z Copy in the same container. Automatic is an optional
planning rule based on recorded file classes. A missing encoder stops the
build. Replan or revise before proceeding. Keep the decoder available on the
recovery host.

For one package, open **Encoding…** in the inspector. To change several, choose
**Edit groups**, tick the packages, then open **Compression…**. Select all
pages or the checked set. Use the slider or the arrow keys. Home turns
compression off and End chooses the maximum. Check the affected package count
and resulting methods before confirming.

Use `edit PLAN_ID --changes recipes.json` with one of these objects.

| Intended change | Contents of recipes.json |
| --- | --- |
| All unlocked data packages, including every page | `{"compression":{"packages":"all","codec":"zstd","level":3}}` |
| Change method and retain each compatible level | `{"compression":{"packages":["P000001","P000003"],"codec":"gzip","keep_level":true}}` |
| Level only, retaining mixed methods | `{"compression":{"packages":"all","level":5}}` |
| Turn off compression across all three containers | `{"compression":{"packages":"all","level":0}}` |
| All gzip with one exception | `{"compression":{"packages":"all","codec":"gzip"},"codec_changes":{"P000003":{"codec":"zip-store"}}}` |

A method alone uses its own default. Keeping levels when a previously uncompressed
package gains a compressor uses that compressor's default. A positive level alone
leaves uncompressed packages alone. An incompatible level rejects the entire
edit. Directory metadata remains uncompressed. Check parent and child using
the revision comparison. Existing staged bytes are unaffected.

### Split, merge or lock groups

Open **Plan → Edit groups** and select a payload. **Split…** defaults to half
the files, rounded up. Enter the number to keep in the first group across all
pages. The order is the recorded member list and may differ from alphabetical order. Check the last file kept and the first moved. Both groups keep the
encoding and folder placement. A single file cannot be split this way.

To merge, tick groups from the same scan with matching encodings and choose
**Merge selected**. Review the file count and logical bytes. The final
allowance includes headers. A group over the hard maximum blocks the build.

**Lock group** protects membership and encoding in child revisions. A plan-wide
compression change skips protected groups. An explicit edit, folder move or
revert affecting a lock stops before the revision is saved. **Unlock group**
creates a separate revision. The original plan stays available. A lock does
not protect files on disk or prohibit making a separate plan from a scan.

Use `edit PLAN_ID --changes changes.json` with one of these files. The
comparison reports lock changes separately from moved or re-encoded files.

| Goal | Contents of changes.json |
| --- | --- |
| Keep the first 100 files in the original group | `{"split":{"package_id":"P000001","after":100}}` |
| Lock two groups | `{"lock":{"packages":["P000001","P000002"],"locked":true}}` |
| Unlock just the first | `{"lock":{"packages":["P000001"],"locked":false}}` |
| Merge two unlocked groups using gzip | `{"compression":{"packages":["P000001","P000003"],"codec":"gzip"},"merge":["P000001","P000003"]}` |

### Move files and folders between planned archives

In **Plan**, open **Edit groups**. Tick files in a payload package, or choose
**Move folder…** beside the first file for a folder. To select whole branches,
open a **Directory metadata** package and tick the folders. Check the file
count, original paths and destination encoding before confirming.

Use `members PLAN_ID PACKAGE_ID` to obtain file IDs or inspect a directory
metadata package for folder IDs. For example, save
`{"move":{"node_ids":[41,72],"target":"P000003"}}` as the changes file.
Use `"target":null` to create a new archive using the saved plan policy.
An existing destination keeps its own encoding. Its source observation must
match every selected entry.

A folder normally selects all eligible descendant files across the observation,
even when they have been split among multiple archives. To leave files in
their current packages, select the parent folder and **Choose exceptions…**.
Open nested folders to keep individual files or tick a whole subfolder.
Navigate back to check the selection. Clear a nested exception before
keeping its whole parent. Review the retained and moving byte counts separately.

For the CLI, find children in the recorded scan with
`browse SNAPSHOT_ID --node-id 41`. For example, if directory 41 contains
subfolder 52 and file 73, the following edit moves everything else under 41
into a new package. It does not remove anything from the backup.

```json
{"move":{"node_ids":[41],"keep_node_ids":[52,73],"target":null}}
```

Use distinct IDs from this plan. Leave at least one file selected to move.
Never select both a folder and one of its descendants. Empty folders and directory records stay in the
directory metadata package. The stored source path, including every parent
component, stays the same. Space and member limits are checked again. This
operation only changes a new plan revision.

### Compare compression on a small source sample

Choose **Estimate size** on a payload archive for an offline projection.
Use **Review sample** only when you want a measurement. The default checks
the planned setting with a read allowance based on available memory. **Measurement options** lets
you adjust this limit, choose a wider comparison or try one other setting.
The equivalent CLI preview for XZ level 4 is
`sample PLAN_ID PACKAGE_ID --max-bytes 4MiB --try-codec xz --try-level 4 --review-only`.
Use `--compare` to test common methods on the same sample.
**Review** beside a result opens the revision editor. Saving is a separate
decision and uses the existing plan. Review the source,
planned byte count and methods. Running without `--review-only` requires
approval and access to the original. Skip sampling to avoid that read.

When the whole group fits the [measurement limits](review-and-calibration.md#measure-the-planned-setting-on-a-whole-package), the planned setting and common comparisons test it in full.
Partial samples cover extension families and size bands within the reviewed read and memory budgets.
It reads disjoint windows once and reuses the bytes for each encoder. ZIP
compression restarts per file. Short, fully sampled files can also be tested
with their actual PAX headers. Every trial is decoded and compared.

The table separates measured sample output from projected archive size.
**If unread bytes do not compress** shows the effect of losing the assumed
savings on the remainder. Framing still varies. The suggestion favours the
fastest measured encode plus decode within 2% of the smallest projected
archive among the tested options. Untested levels are labelled in the editor.
Only saving a revision changes what gets built. See [evidence and limitations](review-and-calibration.md#compression-history).
