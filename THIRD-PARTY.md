# Dependencies and attribution

Archivist vendors no third-party Python packages, fonts, icons or native
executables. Python and linked SQLite come from the operator's runtime. The
standalone reader uses the standard library, including sqlite3 for a temporary
path index, and an external zstd decoder only for zstd payloads.

## Optional native tools

| Tool/project | Role | Source or authoritative reference |
|---|---|---|
| Zstandard | Optional encoding/decoding | https://github.com/facebook/zstd |
| Everything and ES | Optional Windows inventory acquisition | https://www.voidtools.com/ ; https://www.voidtools.com/support/everything/command_line_interface/ |
| par2cmdline | Optional parity generation and operator-directed repair | https://github.com/Parchive/par2cmdline |
| Btrfs tools and Linux UAPI | Optional snapshot lifecycle and native qualification | https://btrfs.readthedocs.io/ ; https://github.com/torvalds/linux/blob/master/include/uapi/linux/btrfs.h |
| util-linux/findmnt | Explicit mount discovery | https://github.com/util-linux/util-linux |
| smartmontools | Explicit bounded device observations | https://github.com/smartmontools/smartmontools |
| sg3_utils/sg_logs | Explicit read-only SCSI statistics | https://sg.danny.cz/sg/sg3_utils.html |
| LTFS reference implementation | Native file-backend/FUSE qualification, not shipped code | https://github.com/LinearTapeFileSystem/ltfs |

Each tool retains its own license and distribution terms. The Archivist MIT
license does not relicense them. Runtime code does not download these tools or
require them for unrelated features. Operator installation and developer
qualification acquisition are separate activities.

The portable qualification-tool manifest pins exact download bytes and preserves
provenance distinctions, including the observed ES digest without an independently
supplied publisher checksum. Source/release packages contain the manifest and
downloader, not the executables. LTFS qualification pins an upstream source
commit and its submodules. The preparation script contains the exact one-line
upstream POSIX permission fix from
[LTFS PR 612](https://github.com/LinearTapeFileSystem/ltfs/pull/612), pinned to
commit `3a8fd2af8c68074eeecd08d9c38cea1f33b4fe94`. It applies only to the owned
qualification source and records both header hashes; this does not relicense
upstream LTFS or modify an installed driver. Package-manager build dependencies remain described
by workflow logs rather than being represented as digest-pinned vendored code.
See [qualification](docs/guides/qualification.md) for reproduction and boundaries.

## Development dependencies

Setuptools, wheel, Ruff, mypy, Node.js, Acorn, Playwright and test-browser binaries
are development/qualification tools. Pinned requirements and the browser lockfile
are recorded in the repository. None becomes a mandatory Python runtime
dependency. Strict mypy scope is the isolated page/measurement contract module.

The proposed age encryption design links an external format; no age
implementation, crypto code or key material is bundled, and encryption is not an
implemented feature of this release.

## Original work and fixtures

The project derives from the supplied Archive Planner V20 evaluation source and
retains its MIT license and copyright notice. See
[transition provenance](docs/architecture/v20-transition.md). Synthetic V13 and
native test fixtures contain generated test data, not the user's disks. External
specifications/documentation are listed in [docs/SOURCES.md](docs/SOURCES.md).
