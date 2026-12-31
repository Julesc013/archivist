# Archivist

**Local archive planning, verification and independent recovery.**

Archivist helps you organize collections of files from one or more source disks,
plan packages that fit finite storage, and create recoverable, checksummed archives.
It runs locally through a command-line interface (CLI) or a browser-based GUI;
both use the same application operations. No cloud account is required.

[Try 3.0 Beta 1](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1) ·
[Latest stable](https://github.com/Julesc013/archivist/releases/latest) ·
[System requirements](docs/guides/system-requirements.md) ·
[Documentation](docs/README.md) · [Release history](CHANGELOG.md) ·
[Roadmap](ROADMAP.md) · [TODO](TODO.md)

## What it does

- **Inventory:** scan mounted file trees, review exclusions and compare immutable
  observations. [Choose scan options and estimate costs](docs/guides/scan-options.md).
  Start with **Scan a source**. Scans are saved by default.
  Keep a temporary plan in memory if needed, then continue on disk
  without rescanning. **Save project** creates a portable [AP2/12](docs/plans/3.0/AP2.md)
  copy. [Keep older projects](docs/guides/migration.md) for older readers.
  [Recover a saved project](docs/guides/scan-options.md#recover-a-ram-project)
  and rebuild later grouping changes offline.
- **Plan:** group related directories, choose compression and package sizes,
  review revisions, and allocate complete package groups to available media.
  [Estimate one archive offline](docs/guides/review-and-calibration.md#check-one-archive-before-deciding-whether-to-read-files)
  before deciding whether to measure the planned setting.
- **Archive:** stage ordinary TAR or ZIP packages, verify them and copy sealed
  sets to registered destinations. [Archive encodings](docs/guides/quickstart.md#choose-tar-headers-independently-of-compression)
  support PAX, GNU and USTAR payloads, plain or with Zstandard, gzip, bzip2
  or XZ. A plan may also include ZIP Store or Deflate and non-solid 7z Copy
  or LZMA2. [Regroup and re-encode a verified set with originals offline](docs/guides/quickstart.md#re-encode-a-verified-set).
- **Manage:** inspect durable jobs, resume reviewed work, catalogue offline sets,
  duplicate or migrate archives, and verify replicas separately.
- **Recover:** search an offline catalogue or use the included standalone reader
  to verify and restore without the original disks, workspace or application.
- **Extend:** opt in to supported native metadata, POSIX user attributes, PAR2,
  Btrfs snapshots or experimental Linux tape workflows where appropriate.

For a FAT32/exFAT/NTFS → ext4/Btrfs → tape rehearsal, use the
[workshop first-archive procedure](docs/guides/workshop-first-archive.md).

See [supported filesystems and storage roles](docs/guides/filesystem-support.md)
and [platform compatibility](docs/guides/compatibility.md) before choosing a host.

## Get started

- For Beta 1, download `archivist-3.0.0-beta.1.zip` or its portable TAR.GZ
  from the [numbered release](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1).
  Check the supplied `SHA256SUMS` and extract the entire kit.
  Keep `archivist.py`, `source/` and `launchers/` together.
  For Archivist 3.0, use a separate workspace. Read the [project upgrade
  guide](docs/guides/migration.md#trying-30-development-builds) before opening
  older data. A [private installation rollback](docs/guides/installation.md)
  changes the program and leaves the workspace schema in place.
- Use Python **3.8+** (prefer a maintained interpreter) with its linked SQLite
  **3.31.0+**. No third-party Python package is required at runtime.
  The 3.0 default uses **Zstandard level 3**. Install the `zstd`
  executable on both the writing and recovery hosts or select a different
  encoding. Run `python3 archivist.py doctor` to check the local host.
- For the GUI, open [GUI.cmd](launchers/GUI.cmd) on Windows,
  [GUI.command](launchers/GUI.command) on macOS, or
  [GUI.desktop](launchers/GUI.desktop) on a Linux desktop that supports
  it. [GUI.sh](launchers/GUI.sh) is the Linux fallback. No Python command
  is needed to open the GUI. Keep the local service running while using it.
- For an optional terminal check, open the application directory and run
  the following commands. On Windows substitute `py -3` for `python3`.

```sh
python3 archivist.py doctor
python3 archivist.py --help
```

### Test without your own files

From the extracted directory, run `python3 -ISB scripts/installed_recovery.py`
or `py -3 -ISB scripts\installed_recovery.py` on Windows. The [disposable
trial](docs/guides/quickstart.md#run-a-disposable-rehearsal) generates
inputs, takes the source offline for planning, verifies two copies and
restores a selection and the full set from the final copy. Check for
`RESTORED_VERIFIED`, two readbacks and removal of the temporary directory.

### First archive in the GUI

The [Beta 1 prerelease](docs/plans/3.0/Beta1.md) is for disposable tests.
The dev branch is [consolidating the same workflow for Beta 2](docs/plans/3.0/Beta2.md). Its
version number alone does not identify a release. Check the [exact source and
package](docs/guides/installation.md#identify-a-development-build) before
comparing results. Use the guide supplied with each published download.

1. **Prepare a disposable demo.** Create `demo/source`, add sample files, and
   create separate `demo/staging` and `demo/replica` directories. Launch the
   GUI. The launcher can open a verified private default on POSIX.
   Explicit/custom locations and unverified hosts still require workspace review.
   For valuable media first read the [storage safety rules](#storage-safety).
2. **Source.** Choose **Scan a source**, select the source folder and review the
   saved scan. A fresh workspace reads metadata. Leave the extra hash pass
   off for this demo. Inspect warnings and errors before planning.
3. **Plan.** Choose **Create plan**, review size goals and confirm. Inspect the
   storage bar or select a row. Use **Encoding…** for one archive or
   **Edit groups → Compression…** for selected archives or the whole plan.
   [Level zero](docs/guides/quickstart.md#change-compression-without-rescanning)
   switches compression off. Moving files and folders retains their original paths.
   [Test compression](docs/guides/quickstart.md#compare-compression-on-a-small-source-sample)
   to compare projected sizes before saving a revision. For a temporary
   scan choose **Edit on Plan** to use those same controls, then
   **Save or continue…** to open a workspace for staging.
4. **Stage.** Choose **Next: stage archives**, then **Choose staging folder**. Enter a new folder inside
   `demo/staging` and confirm after checking the exact paths.
5. **Copy.** Choose **Next: copy archives**, then **Choose destination**. Register `demo/replica`,
   then review and confirm the copy. Keep the stage through readback.
6. **Recover.** Restore from the stored copy into a new directory and
   compare files and empty directories with your demo.

Use [the complete quickstart](docs/guides/quickstart.md) or the screenshot tutorial
included in each applicable [release](https://github.com/Julesc013/archivist/releases).
The top bar identifies the disk workspace and any open
[RAM project](docs/guides/scan-options.md#try-a-plan-in-ram). Open **Activity**
to check a running copy or review its outcome. Closing the browser tab leaves
the service running. Save or discard unsaved RAM changes before **File → Quit service**.

### The same workflow using the CLI

From a fresh disposable `demo` folder layout with existing `source/` and
`staging/` subdirectories, run these commands from the application directory.
Use a different empty demo if you already ran the GUI walkthrough. Replace
`SNAPSHOT_ID` and `PLAN_ID` with the actual IDs returned by the preceding commands.
Review each requested approval; the commands do not automatically approve writes.

```sh
python3 archivist.py --workspace ./demo/control scan ./demo/source --backend filesystem
python3 archivist.py --workspace ./demo/control plan SNAPSHOT_ID --codec none
python3 archivist.py --workspace ./demo/control packages PLAN_ID
python3 archivist.py --workspace ./demo/control build PLAN_ID --output ./demo/staging/archive-set
python3 archivist.py --workspace ./demo/control verify ./demo/staging/archive-set
```

See the [CLI walkthrough](docs/guides/quickstart.md#cli-walkthrough) for register,
copy, search and restore, and [operation details](docs/guides/operation-details.md)
for reviewing or copying supported commands without executing them. For a portable
plan, local operation files and receiving-host reconciliation, see the
[portable handoff and runbook](docs/guides/portable-handoff.md).

## Storage safety

See [automatic resource use](docs/guides/resources.md) for working memory,
package sizing, temporary space and the choices that require review.

- **Writes start denied.** The desktop may initialize its validated,
  private default control workspace automatically; other locations need approval. Staging,
  registration, copying, restore and other writable roles need current,
  operation-specific review. Registration is not permanent disk permission.
- Sources are protected paths. For whole-media exclusion, explicitly assign
  [protected source media](docs/guides/operator.md#preserve-source-media-explicitly)
  before approving the workspace. All writable roles must then be on separately
  observed backing storage; unknown required separation refuses.
- This is an application safeguard, not a hardware write blocker or an OS-wide
  lock. Arrange read-only mounts or independent hardware protection where needed.
- Never use the only copy of valuable data for an experiment. Keep independent
  verified copies, retain staging by default, and test real recovery before
  trusting an archive. No implicit erase, format, overwrite or retention reclaim.

## Recover independently

- A sealed set contains payloads, member manifests and receipts,
  `ARCHIVE.json`, offline `ARCHIVE.html`, `SHA256SUMS`, `README.txt` and
  `RESTORE.py`.
- Use the **original sealed reader** and its `--help`. Current readers require
  explicit, existing scratch outside the set and any new restore output; they do
  not need Archivist installed. Older readers retain their own interfaces.
- Verification checks consistency with the supplied seals, not publisher
  authenticity or future readability. Preserve trusted digests separately.
- Current readers accept `--member` for a single file or directory tree.
  The reader still decodes and checks the selected packages, which can
  require reading the entire set. An offline search result only locates
  data. Older kits may support whole packages only.

Follow [independent recovery](docs/guides/quickstart.md#independent-recovery),
[multi-set collection recovery](docs/guides/collection-recovery.md) and
[the preservation contract](docs/specs/02-preservation.md).

## Documentation and development

- [Operator guide](docs/guides/operator.md), [jobs and interruption](docs/guides/durable-jobs.md),
  [archive fleet](docs/guides/archive-fleet.md), and [disk-to-tape workflow](docs/guides/multi-disk-to-tape.md).
- [All guides](docs/README.md), [architecture](docs/architecture/README.md),
  [public contracts](docs/specs/README.md), and [qualification records](docs/validation/README.md).
- [Contributing](CONTRIBUTING.md) · [Security and integrity](SECURITY.md) ·
  [Acceptance backlog](TODO.md) · [Roadmap](ROADMAP.md) · [License](LICENSE).
- [3.0 development plan](docs/plans/3.0/README.md) and [production foundation](docs/plans/3.0/Foundation.md).
- Code: [shared application](source/application.py), [CLI](source/cli.py),
  [HTTP service](source/web.py), [browser assets](source/static/),
  [standalone recovery](source/recovery.py), [tests](tests/) and [CI](.github/workflows/test.yml).

Archivist preserves logical files and explicitly selected metadata, not a complete
filesystem image. Mounted LTFS and native Linux tape are experimental; software
qualification does not qualify a physical drive, cartridge or controller.
Encryption, native Windows/macOS tape and robotic libraries remain unimplemented.
Use the [release receipt and evidence](docs/validation/README.md) to establish
which exact version, host, role and preservation profile have been qualified.
