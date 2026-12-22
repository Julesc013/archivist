# Manage a private Archivist installation

Portable launch still works. The optional manager in the development kit keeps a
private copy of the application and earlier versions. It needs a working Python
interpreter and its SQLite library. It makes no system-wide changes, downloads
nothing and leaves PATH, file associations and projects alone.

## Install

Use a trusted source checkout or a verified, extracted distribution containing
`install.py`. Check the download against the release receipt before running code.
The internal file checksums detect differences from the supplied list. They
cannot establish who produced the list. Keep your kit outside the installation.

Run these commands from the extracted folder. On Windows substitute `py -3`
for `python3`. The first command checks Python and SQLite and locates `zstd` and
`par2`. It also checks whether Python can load `bz2` and `lzma`. It can run
before you create a workspace. New projects default to Zstandard 3. Install
`zstd` on both hosts or explicitly choose a different recipe. XZ and 7z
LZMA2 need `lzma`. Some external 7z headers also need it, even with Copy
payloads. Check the actual recovery host before relying on any decoder.
Finding a command on PATH only establishes its location.

```sh
python3 -I install.py doctor
python3 -I install.py install --yes
python3 -I install.py validate
```

Use the default installation directory or pass the same `--prefix PATH` to
each command. Choose a **new directory** dedicated to the program. Keep it
separate from original files, staging, destinations and workspaces.

| System | Default directory | Command inside the directory |
| --- | --- | --- |
| Windows | `%LOCALAPPDATA%\Programs\Archivist` | `bin\archivist.cmd --desktop` |
| Linux and macOS | `~/.local/opt/archivist` | `bin/archivist --desktop` |

The manager prints the launcher path. Run it with `--help` for CLI operations or
`doctor` for the full tool and provider report. The launcher uses the Python
executable selected at install time. Zstandard is the default for new archives.
Install the external `zstd` program on the writing and recovery hosts or choose
another method. PAR2 is optional. The existing wheel remains available for a
separately managed Python environment.

## Upgrade and recover

Close Archivist before maintenance. Keep a separate backup of a workspace
before opening it in a newer release. **Rolling back program files does not
undo a workspace migration or change an archive.**

| Goal | Command from a trusted kit |
| --- | --- |
| Check runtime and installation | `python3 -I install.py doctor` |
| Check file hashes, launcher and version | `python3 -I install.py validate` |
| Install the extracted newer kit and select it | `python3 -I install.py upgrade --yes` |
| Switch to the preceding validated version | `python3 -I install.py rollback --yes` |
| Restore missing or changed program files from the identical active kit | `python3 -I install.py repair --yes` |
| Remove managed releases and launchers | `python3 -I install.py uninstall --yes` |

Add `--json` for structured output. A failed check returns a nonzero exit code.
An upgrade stages a separate copy on the same filesystem, checks the copied
files and launches a version check before changing the active pointer.
Repeating the same upgrade preserves the rollback target. Distinct development
builds can have the same displayed version. Their file digests distinguish them.
Retained versions take additional space until uninstall.

If activation stops, use `validate` to identify the selected release. A retry
from the same kit can reuse an already complete staged version. If an old version
or the installation record is damaged, keep the directory for inspection and
use a fresh prefix. Repair covers the active program and its launchers only.
Uninstall checks all registered versions and refuses unexpected program changes.
It leaves unrelated files in the installation root. It does not remove Python,
other providers, workspace databases, staging sets, replicas or original files.
