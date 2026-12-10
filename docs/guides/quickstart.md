# Quickstart: your first verified archive

Use this walkthrough with **disposable files** before archiving valuable data.
Try both application-led and independent recovery. The short
[README](../../README.md) introduces the project; the [operator guide](operator.md)
explains the complete safety and review model.

## Run Archivist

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
3. In the extracted directory run:

   ```sh
   python3 archivist.py doctor
   python3 archivist.py --help
   ```

   Windows users can substitute `py -3` (or their chosen Python executable).
   `doctor` reports capability without opening a writable workspace. Read the
   details rather than assuming a Python version proves SQLite capability.
4. Launch the GUI or CLI using the supplied launchers:

   | OS | GUI | CLI |
   |---|---|---|
   | Windows | [GUI.cmd](../../launchers/GUI.cmd) | [CLI.cmd](../../launchers/CLI.cmd) |
   | Linux | [GUI.sh](../../launchers/GUI.sh) | [CLI.sh](../../launchers/CLI.sh) |
   | macOS | [GUI.command](../../launchers/GUI.command) | [CLI.command](../../launchers/CLI.command) |

   Launchers locate the application independently of the working directory.
   Unix launchers accept `ARCHIVIST_PYTHON` to choose an interpreter. An installed
   wheel downloaded from the official release exposes the `archivist` command;
   the distribution name is `archivist-archive`, not an assertion about an
   unrelated package named `archivist` on a public registry. Installation is
   optional; see [Contributing](../../CONTRIBUTING.md#build-and-distribution-checks)
   for distribution checks.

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

```sh
python3 archivist.py --workspace ./demo/control gui
```

1. **Open control workspace.** Set Appearance (System, Light or Dark) if needed. Enter the local control directory, optionally designate protected source roots, choose **Review workspace permission**, read the target and protection facts, then choose **Approve control workspace**. Changing either path invalidates the review. The control workspace is the database and job evidence, not a staging disk selection.
2. **Sources.** Choose **Scan a source**, enter the mounted source directory, choose filesystem traversal and optionally record SHA-256. Review included files, exclusions and errors. Scan additional disks separately, then choose **Create plan**. A recorded scan does not establish that a disconnected disk is available.
3. **Plan.** Select the wanted observations, choose package size goals and encoding, create the plan and review membership. **Check fit on media** distinguishes estimates from measured staged bytes. Choose **Build this plan**.
4. **Archive.** Enter a new staging output directory and choose Build scope (all sources, selected observations or package IDs). Review the targets, capacity and preservation choices and confirm the exact operation. A partial build retains its packages; use **Continue build** with the remaining attached disks. Use **Reconnect staging** after an attachment change. Choose **Verify** on the built set to read it back; the result appears in Archive.
5. **Copy.** Choose **Copy…** on a built set, or Copy this medium from a measured allocation. Register a disk directory or mounted LTFS destination if needed; registration and copying have separate approvals. A completed copy has its own readback evidence. Use the LTFS lifecycle controls to finalize, observe detachment and verify after remount. Raw tape instead uses **Sequential transport → Prepare transport images**, then the separate experimental native Linux tape operations. See the [workshop guide](workshop-first-archive.md) before any physical tape use.
6. **Recover.** Choose **Recover** on the stored copy. Verify its contents and enter a new recovery output directory. Review and restore; compare actual files and empty directories against the originals. Keep the staging archive and the independent recovery files until you have verified real recovery.

The activity area shows recorded progress, and **Jobs → Details and events** gives durable attempts, outcomes, events and exact evidence. Dialog content scrolls separately from its title and actions in normal-height windows. Short windows scroll the entire dialog; tables may scroll horizontally without widening the document. Operation details exposes guarded CLI equivalents and redacted review copies.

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
python3 archivist.py --workspace ./demo/control scan ./demo/source --backend filesystem --hash-files
python3 archivist.py --workspace ./demo/control plan SNAPSHOT_ID --codec gzip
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
Search reports whole-package recovery scope, not a guarantee of individual-file
extraction. Open `demo/plan-review.html` for the offline plan report and
`demo/staging/archive-set/ARCHIVE.html` for the sealed catalogue.

`--quiet --json` produces machine-readable results; handled errors use stderr
and exit 2, while an interactive interruption exits 130. A noninteractive
mutation requires explicit current approval; deliberate use of `--yes` approves
those reviews and never bypasses identity, overlap or capability checks. Prefer
interactive review while learning. Use [operation details](operation-details.md)
for frozen copyable intent and separate redacted review summaries.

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
