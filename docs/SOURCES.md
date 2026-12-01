# Sources and evidence

External references were checked on 2026-11-17 where used in the V2 review.
Source inspection and retained test/benchmark JSON are the primary evidence for
claims about this implementation. External documentation does not establish
that this application satisfies a specification or has passed a hardware test.

| Topic | Primary reference |
|---|---|
| Semantic Versioning | https://semver.org/ |
| Python release/security status | https://devguide.python.org/versions/ |
| SQLite trusted-schema introduction | https://www.sqlite.org/releaselog/3_31_0.html |
| SQLite safety settings | https://www.sqlite.org/pragma.html |
| Windows DirEntry identity fields | https://docs.python.org/3.12/library/os.html#os.DirEntry.stat |
| Windows path/descriptor `ctime` mismatch, confirmed 2026-09-17 | https://github.com/python/cpython/issues/157671 |
| Python 3.12 Windows timestamp semantics and deprecation | https://docs.python.org/3.12/library/os.html#os.stat_result.st_ctime_ns |
| Package-to-directory mapping | https://setuptools.pypa.io/en/latest/references/keywords.html |
| TAR compression/multi-volume limit | https://www.gnu.org/software/tar/manual/html_node/gzip.html |
| fpart directory/file planning | https://www.fpart.org/fpart/ |
| DAR open format and features | https://dar.sourceforge.io/doc/Features.html ; https://dar.sourceforge.io/doc/Notes.html |
| Amanda architecture | https://github.com/zmanda/amanda |
| LTFS format 2.5 | https://www.snia.org/sites/default/files/2025-03/SNIA-LTFS-Format-v2.5-Technical-Position.pdf |
| Zstandard CLI | https://github.com/meta/zstd/blob/dev/programs/zstd.1.md |
| GitHub workflow actions | https://github.com/actions/checkout ; https://github.com/actions/setup-python ; https://github.com/actions/setup-node ; https://github.com/actions/upload-artifact |
| Ruff | https://pypi.org/project/ruff/0.17.5/ |

Competitor claims are deliberately limited: directory packing is not unique to
this project; DAR is not proprietary; backup suites differ in formats/recovery
dependencies; ordinary compressed GNU tar does not become a multi-volume stream
by adding `-M`; LTFS still has index overhead. The product's intended value is
an understandable local workflow and explicit recovery evidence, not a proven
claim that all alternatives fail.

The chosen identity is recorded in [NAMING.md](NAMING.md). Earlier naming sources
and negative-search limits remain in the linked historical research.

## 2.1 implementation and design references

Reviewed for the 2026-12-02 work. Project source/tests and exact-commit workflow
reports establish implementation outcomes; these upstream references define
external semantics only.

| Topic | Primary reference |
|---|---|
| Btrfs subvolumes, read-only state and nonrecursive snapshots | https://btrfs.readthedocs.io/en/latest/btrfs-subvolume.html |
| Btrfs ioctl interface | https://btrfs.readthedocs.io/en/latest/btrfs-ioctl.html |
| Native Btrfs UAPI layout | https://github.com/torvalds/linux/blob/master/include/uapi/linux/btrfs.h |
| Smartctl device/TapeAlert semantics | https://github.com/smartmontools/smartmontools/blob/master/smartmontools/smartctl.8.in |
| Smartmontools 7.3 change history | https://github.com/smartmontools/smartmontools/blob/master/smartmontools/NEWS |
| PAR2 implementation and release | https://github.com/Parchive/par2cmdline/releases/tag/v2.0.0 |
| LTFS POSIX file-permission fixture fix | https://github.com/LinearTapeFileSystem/ltfs/pull/612 ; https://github.com/LinearTapeFileSystem/ltfs/commit/3a8fd2af8c68074eeecd08d9c38cea1f33b4fe94 |
| Upstream LTFS file backend | https://github.com/LinearTapeFileSystem/ltfs/tree/ac2db528faad7109e03c6cee772f224fd99ea1f7 |
| Everything pinned download checksums | https://www.voidtools.com/Everything-1.5.0.1424b.sha256 |
| ES official interface | https://www.voidtools.com/support/everything/command_line_interface/ |
| Linux tape blocks, filemarks and device state | https://docs.kernel.org/scsi/st.html |
| External age format, design reference only | https://c2sp.org/age |

Exact binary URLs/digests and their provenance basis are centralized in
[`scripts/qualification-tools.json`](../scripts/qualification-tools.json).
SHA-256 pins are not represented as cryptographic publisher signatures.
