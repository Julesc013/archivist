# What does Archivist need?

**3.0 Beta 1 · 29 December 2026.** Use the same software on a small laptop
and on a server. The recommendations below are starting estimates for a
trial. They describe what is available **after** the OS and other programs
have started. Archivist does not refuse a host for falling below them.

## Choose a starting budget

| Work | Logical CPUs available | Available RAM | Free local working space |
| --- | ---: | ---: | ---: |
| Small CLI scan, plain TAR and recovery, one operation at a time | 1 | 512 MiB | 1 GiB |
| Everyday desktop use, browser open, saved workspace | 2 | 4 GiB | 10 GiB |
| Large offline edits, compression or other busy services | Start with 2, prefer 4 or more | Start with 4 GiB, prefer 8 GiB or more | Start with 10 GiB and measure a representative portion first |

These estimates apply across Windows, macOS and Linux. There is no
measured universal minimum for one of these systems. The small CLI allowance
assumes Python is already installed, excludes a browser and suits the
generated trial. The desktop recommendation leaves room for temporary
copies, browser processes, codecs and system activity. It does not guarantee
that any particular file set fits. Extra cores primarily help work that
can run concurrently. No core count predicts source speed.

| System | Evidence from software tests | What to run |
| --- | --- | --- |
| Linux | One CPU, 108 MiB **total** and a 1 GB virtual disk passed the tiny CLI trial twice without swap. At 104 MiB both builds timed out. A separate 512 MiB guest completed it with only 26,156 KiB free on disk. | `launchers/GUI.sh` or `python3 archivist.py` |
| Windows | Windows Server 2022 hosted tests including the portable launcher. No constrained whole-system minimum established. | `launchers\GUI.cmd` or `py -3 archivist.py` |
| macOS | macOS 15 Intel portable launcher and Intel and Apple Silicon Python tests. No constrained whole-system minimum established. | `launchers/GUI.command` or `python3 archivist.py` |

See the [measured resource table for the published ZIP](../validation/3.0-beta.1-publication.md#host-measurements)
for all three systems. The [small Linux trials](../validation/3.0-beta.1-cold-recovery.md#minimum-size-trials-and-concurrent-io)
used only 2,118 bytes of file contents. Their smallest successful configurations change with
the workload, kernel and timeout. See also the [earlier measurements](../validation/3.0-beta.1-requirements.md).
Use the exact release's `release-receipt.json` for its hosts, observed
resource usage and capability skips. No specific older desktop OS is
certified by the presence of a Python interpreter.

## Required software

- Use Python 3.8 or later with SQLite 3.31.0 or later and the
  [required runtime capabilities](compatibility.md). A maintained
  64-bit Python is preferable. The core needs no third-party Python packages.
- The optional GUI needs a compatible browser and its local service.
  A folder chooser can use Tk. Paths can also be entered directly.
- Default PAX TAR with Zstandard level 3 needs `zstd` on the writing
  and reading hosts. Select **Plain TAR** for a first trial without it.
  Keep the archive's supplied reader, matching codec and complete manifests.

## Work out disk space by role

1. **Program and OS.** Allow for the download, its extracted directory,
   Python, the browser, codecs, temporary files and any retained installation.
   The portable ZIP does not bundle Python. Keep the OS's own spare space.
2. **Workspace.** Count files, directories, retained scans and revisions.
   A million-file saved scan and plan used roughly 122–199 MB in four Linux
   layouts. These are final logical file sizes, excluding journals and scratch.
   Names, indexes, metadata, edits and allocation units matter. Leave room for
   both the old and new project during save. Use a disk workspace under pressure.
3. **Staging and copies.** Add the planned packages, manifests, readers,
   any repair data and already occupied or reserved space per volume.
   Use measured sizes once available. A compression forecast cannot prove fit.
   Two folders on one filesystem share space and a failure domain.
4. **Recovery.** Allow for the selected **expanded** output, allocation
   rounding, metadata, existing files, recovery state and scratch. A small
   selection can require reading an entire package. Check the filesystem's
   file-size and name limits separately, especially for sparse files.

Add simultaneous needs on the same volume once per consumer. Keep program
storage separate from media capacity when the volumes differ. A 10 GiB
system allowance says nothing about whether 6 TB of staged data will fit.

## Check this machine

Open **File → Check tools** or run `python3 archivist.py --json doctor`.
Check the CPU count, estimated memory headroom and codec availability.
Unknown memory does not mean zero. On Windows substitute `py -3` for
`python3`. From a trusted extracted kit run

```sh
python3 -ISB scripts/installed_recovery.py
```

Expect `RESTORED_VERIFIED`, two copy readbacks and temporary directory
removal. Try a small representative sample with the other services you
normally run. Check the [resource policy](resources.md), [first archive
guide](quickstart.md) and [filesystem limits](filesystem-support.md)
before sizing a larger run.
