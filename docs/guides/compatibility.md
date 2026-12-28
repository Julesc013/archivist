# Runtime and platform compatibility

Compatibility has three distinct checks: supported syntax/API floor, actual
runtime capability and qualification on a named environment. A passing feature
probe does not certify every OS/filesystem/browser combination. Current observed
results are in [validation](../validation/README.md).

Use the guide shipped with the build you run. The 3.0 portable core retains
the Python and SQLite floors below. New workspaces use [schema 12](migration.md#trying-30-development-builds).
Keep earlier workspaces and recovery kits separate. See the [qualification
matrix](../plans/3.0/Delivery.md#qualification-matrix) for remaining checks.

For CPU, available RAM and storage, see [system requirements](system-requirements.md).
The recommendations are planning estimates. Automatic sizing uses live measurements.

## Python and SQLite

Archivist uses Python **3.8 or later**. No mandatory third-party Python package
is required. Plain TAR and ZIP Store need no compression program. Gzip and
ZIP Deflate use zlib. Check that Python includes bz2 or lzma for bzip2 or XZ.
The 3.0 default is PAX TAR with Zstandard level 3. Keep the external
`zstd` program available for both writing and recovery or select an alternative
before building. Prefer a maintained interpreter. Supporting old Python
syntax does not renew upstream security maintenance; consult the
[Python version status](https://devguide.python.org/versions/).

The application requires its linked SQLite library to be **3.31.0 or later**.
SQLite 3.31 introduced `trusted_schema`; the application disables it and confirms
that setting, foreign-key enforcement and the expected query-only mode. Runtime
diagnostics also probe UPSERT, backup and read-only opening. Writable workspace
connections require verified journal settings and FULL synchronous mode. The
application selects WAL only for linked SQLite versions recognized as having the
upstream WAL-reset fix; other supported versions use checked DELETE rollback
journalling. See [SQLite runtime negotiation](../specs/13-workspace-evolution.md#sqlite-runtime-negotiation)
for the exact version rules. A missing or ineffective required capability fails
visibly. Version and capability checks precede new workspace creation.

Run `python3 archivist.py doctor` for these results even when a workspace cannot
be opened. A Python version string alone does not identify its linked SQLite.
See [SQLite's 3.31 release](https://www.sqlite.org/releaselog/3_31_0.html) and
[PRAGMA documentation](https://www.sqlite.org/pragma.html).

Standalone RESTORE.py also supports Python 3.8+. It uses standard-library sqlite3
for a temporary path index, but does not open the original application database
or require its schema/SQLite feature floor. Keep the sealed helper shipped with
an existing valid set; a newer application does not silently replace it.

## Filesystem behavior

Disk no-replace publication requires the platform's exclusive native rename
primitive and a supporting filesystem. Unsupported environments fail closed.
The explicitly experimental Linux mounted-LTFS adapter instead negotiates its
exclusive-creation/commit-last protocol; it does not use an unsafe overwriting
rename fallback. Old sealed helpers without that capability cannot participate
in this copy mode. Normal file
lengths and successful flushes are not universal physical-allocation or durability
proofs; network filesystems and unusual mounts require their own qualification.

Windows scanner identity uses explicit `os.stat(..., follow_symlinks=False)`:
[DirEntry.stat documents zero device/inode/link-count fields on Windows](https://docs.python.org/3.12/library/os.html#os.DirEntry.stat).
User links/reparse points remain outside the baseline preservation profile.
Windows filename and permission semantics differ from POSIX and remain explicit
in scan/restore diagnostics. Live Everything 1.5/ES operation is an additional
integration qualification beyond the filesystem backend.

On affected Windows/Python versions, path-based `os.stat()` can report creation
time in `st_ctime_ns` while `os.fstat()` reports change time for the same file.
CPython maintainers confirmed this mismatch on 2026-09-17 in
[issue #157671](https://github.com/python/cpython/issues/157671). The
[Python 3.12 timestamp documentation](https://docs.python.org/3.12/library/os.html#os.stat_result.st_ctime_ns)
also deprecates the Windows creation-time meaning of `st_ctime_ns` in favor of
`st_birthtime_ns`; the meaning must not be assumed interchangeable across APIs.

Inventory hashing compares `fstat()` observations before and after reading the
same open descriptor, including device, inode, size, modification time and
`ctime`. The path-to-descriptor check still compares device, inode, size and
modification time; POSIX also compares the pre-open `ctime`. This avoids false
Windows source-change reports while retaining detection of descriptor metadata
changes during hashing. These live checks do not provide snapshot consistency.

A platform-specific regression creates a real Windows directory junction and
checks root refusal, descendant exclusion and preservation of the external
target. It requires Windows and a fixture volume that reports reparse-point
support; a failed junction creation on a supporting volume is a test failure.

On macOS standard `/var`, `/tmp` and `/etc` aliases may normalize to their verified
root-owned `/private` targets. Link targets, ownership and relevant writable/sticky
properties are checked. This does not permit arbitrary user-created links or links
inside source/output trees. APFS normalization, metadata and mount behavior still
need named native evidence; a Linux path simulation is not that evidence.

## Browser behavior

The full GUI uses **ES2017** syntax plus Fetch, Promises, Map/Set and iterators,
Array.from/includes, Object.assign, Number checks and String.startsWith. An
**ES5** bootstrap checks required APIs before loading the app. If loading, parsing
or startup fails, or JavaScript is disabled, the page retains readable guidance
and the CLI remains available.

Native dialog support is optional. The fallback manages focus, Tab/Shift+Tab,
Escape and focus return. Disclosure and selected DOM convenience methods also
have fallbacks; CSS supplies baseline light colors, block layout and visible
keyboard focus when newer features are unavailable. Capability negotiation never
weakens server authentication or automatically retries a mutation.

A browser tab is also bound to the workspace it opened. If another tab changes
the server's workspace, the stale tab receives reload guidance; its old selection
is not silently applied to the new workspace. Reload before submitting more
work. CLI operations and standalone recovery do not depend on this browser
generation binding.

No precise historical browser version is promised from these checks alone.
Qualification uses actual browser engines, including fallback and no-JavaScript
cases; consult the recorded versions/results. The offline ARCHIVE.html catalogue
has no JavaScript dependency and is distinct from the interactive application.

The [release workflow](../../.github/workflows/test.yml) configures 19 native
OS/Python combinations and three browser-engine jobs: Chromium, Firefox and
WebKit. It also exercises the optional-dialog fallback in Chromium. This is the
configured gate coverage, not a statement that a particular run passed; completed
results and their exact environments are recorded in [validation](../validation/README.md).

## Media scope

Ordinary disk directories are the baseline destination. Windows supports mounted
source scanning, inventory, planning, ordinary archive workflows and portable
transport images. Native Windows qualification uses Windows Server 2022; that
evidence does not qualify desktop Windows 10/11 or every HBA/driver combination.
The filesystem backend remains the default. Live Everything is an explicit
Windows-only option and its index is not assumed current.

Linux provides the experimental mounted-LTFS replica adapter and the experimental
native sequential-tape adapter. Native tape requires a specifically selected
mode-0 non-rewinding `/dev/nstN` device, supported little-endian x86-64/AArch64
ABI, matching drive/cartridge identity and the observed driver/block/mode
requirements in [spec 09](../specs/09-raw-tape-design.md). A SAS or Fibre Channel
HBA does not establish those properties by itself. Windows/macOS native tape
writing and capture are unavailable; no unsupported-host fallback opens a drive.
File-backed transport creation and recovery are portable and do not require a
tape device.

From 2.4.1, native inspection and capture open the tape descriptor `O_RDONLY`,
including an explicitly requested rewind or reservation session. Only explicit
write sessions open `O_RDWR`. Capture never retries a denied read-only open with
write access. Independent guards reject payload writes and filemarks unless the
session has explicit write authority, a bound identity and current ownership.
Inspection alone cannot reserve or move the tape. Capture still moves the tape
while reading and may perform its explicitly requested rewind/door/session
controls; `MTIOCGET` consumes the driver's recovered-error counter.

This access-mode distinction follows Linux v6.18
[`st_open`, `st_write` and `st_int_ioctl`](https://github.com/torvalds/linux/blob/v6.18/drivers/scsi/st.c):
read-only opening enables the driver's write protection and filemark writes
refuse it, while positioning/door operations do not require writable access.
The same driver's SG_IO path requires `CAP_SYS_RAWIO`; the
[SCSI command permission check](https://github.com/torvalds/linux/blob/v6.18/drivers/scsi/scsi_ioctl.c)
permits its bounded reservation commands under that capability. This is not a
sandbox against arbitrary privileged SCSI passthrough code. Hardware cartridge
write protection supplies an additional independent protection for source tapes.

Physical tape support remains unqualified until the documented
mount/finalization/unload/reload/readback procedure succeeds for the specific
host, driver, HBA, firmware, drive and cartridge. Disk images, the LTFS file
backend, modeled tape calls and a native ordinary-file descriptor permission
test establish different software properties. None is a physical tape test.
Intra-artifact spanning, library robotics and encryption remain deferred.
The first managed snapshot adapter is Linux x86-64 little-endian, kernel 5.7+,
Btrfs with required native permissions; other snapshot APIs/architectures remain
unsupported. The optional extended profile needs actual POSIX user-xattr support.
PAR2 needs its external executable; neither extension is a baseline dependency.
See [extensions](extensions.md) and [native qualification](qualification.md).

## Planning on Windows and executing on Linux

Keep the Windows workspace on an explicitly chosen local working disk. Source
inventory and plans can be exported as checked evidence; imported history does
not transfer execution approval or make Windows drive letters valid Linux source
paths. Review current source locations and obtain fresh Linux observations/plans
before building from a differently mounted source. An existing plan is not a
portable path-remapping authorization.

Completed sealed archive sets can be transferred intact to the Linux staging
disk, independently verified and adopted into its workspace. Preserve every
declared object, original sealed reader, catalogue and receipt. The Linux host
then obtains a fresh review for its actual staging/destination/tape identity.
The [archive fleet guide](archive-fleet.md) describes external adoption and
byte-preserving migration; [sequential transport](sequential-transport.md)
describes the separate native-tape path. No Windows source directory gains write
authority merely because its inventory or archive is opened on the other host.
