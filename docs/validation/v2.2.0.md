# Archivist 2.2 qualification

For published **v2.2.0**, the authoritative records are the
[release receipt](https://github.com/Julesc013/archivist/releases/download/v2.2.0/release-receipt.json),
[qualification evidence](https://github.com/Julesc013/archivist/releases/download/v2.2.0/qualification-evidence.zip)
and published `SHA256SUMS`. The receipt identifies the exact source commit,
successful workflow and distribution digests. A configured gate or historical
candidate result does not prove the current build passed.

Historical records are preserved in [v2.1.0](v2.1.0.md) and [v2.0.0](v2.0.0.md).
They describe those releases, not qualification of changed 2.2 code.

## Candidate findings

Candidate `465c917518f3982c9a4b9d1e30828dc38a8a14c1` exposed a real Btrfs
inspection defect: a subvolume's anonymous `st_dev` can differ from the device
listed for its superblock in mountinfo. The correction matches the mount ID of
an opened directory, requires a containing mount path, and permits that device
difference only for Btrfs with the matching mount ID. Regression cases retain
refusal for unrelated device mismatches, wrong mounts and missing evidence.

The same candidate exposed macOS test fixtures that mocked platform dispatch
before resolving the host's legitimate `/var` system alias. The fixtures now
normalize the actual host path first; application symlink restrictions remain.
Windows also exposed an assertion that compared a legitimate 8.3 directory
spelling with its long name. Those identity assertions compare both canonical
paths; they do not relax the product's reparse-point or replacement checks.
These findings require fresh native qualification on the corrected commit.

Candidate `45e17f6b14984b89fd8285c5171af0607ffed841` passed the native
six-filesystem workflow, including the actual Btrfs device mismatch. That report
covered three-codec staging on each format, copy/retry and clean-room recovery
from read-only remounts onto the runner's ext4 disk. Qualification was then
extended to restore output on each of the six formats, observed metadata loss,
read-only restore refusal and the explicit staging-reconnect workflow. The
earlier candidate report does not establish these added checks.

Candidate `50e159b825cce50f58cde0790ad8e44226eea549` passed the expanded
filesystem and browser flows. Its Linux/Python 3.8 job exposed a timing-dependent
test that rewrote a 20-byte source only after its entire approved chunk had been
copied. That assertion depended on the filesystem exposing a changed timestamp;
the copied bytes still matched the approved digest. The CI log did not record
both timestamp pairs, and local repetitions did not reproduce the failure, so
same-tick timestamp equality remains an inference rather than a measured claim.
The corrected metadata-change fixture explicitly advances mtime by two seconds.
A separate multi-chunk regression changes unread bytes while restoring mtime
and requires the content digest to refuse publication. Production copy guards
are unchanged; the release commit must pass both checks on the oldest host.

## Required exact-source gates

| Gate | Required environment or result |
|---|---|
| Native application suite | Python 3.8 on Ubuntu 22.04; 3.9–3.14 on Ubuntu 24.04; 3.8–3.14 on Windows Server 2022; 3.8/3.12/3.14 on macOS 15 Intel; 3.12/3.14 on macOS 15 Apple silicon |
| Native browser tasks | Chromium, Firefox, WebKit and Chromium dialog fallback; actual service, xattrs/PAR2 and source/staging/copy/restore operations |
| New GUI handoffs | Two explicitly selected source disks, other source offline for each build, checked continuation and explicit verified reconnect of one staged set, measured allocation-to-copy with complete IDs/plan binding |
| Storage primitives | Actual no-replace/exclusive-create/refusal/flush/readback, changed-location and capacity regressions, standalone helper reuse; macOS C-header statfs ABI oracle |
| Native filesystem workflows | Six owned loop images: FAT32, exFAT, NTFS with its actual driver, ext4, XFS, Btrfs; per-format three-codec staging, copy/resume, restore output with observed metadata, readonly remount/refusal, independent restore |
| Existing native extensions | Live Everything; kernel Btrfs snapshot lifecycle; actual LTFS file-backend FUSE with pinned upstream permission fix; million-entry synthetic EFU benchmark |
| Distribution and code | Repeated identical portable builds, isolated portable/wheel/sdist launches and recovery, Python 3.8 build floor, Ruff, ES5/ES2017 parsing, narrow strict typing |

Skips retain their reasons. Windows Server is not evidence for every Windows
desktop version. Ordinary Linux loop mounts are actual filesystem driver tests,
but they are not physical HDD/SSD/controller qualification. Generic `fuseblk`
is not falsely relabelled as NTFS3 by application inspection; the fixture records
its own formatter and actual mount driver separately.

## Reproducing the new filesystem gate

On an expendable Linux development/CI host with the required native tools and
passwordless `sudo` available for the owned loop images:

```sh
python scripts/qualify_filesystems.py --parent /path/to/temporary-parent --output filesystem-evidence/filesystems.json
```

The runner must execute as an ordinary user. It creates its own regular-file
images and does not accept physical device arguments. It uses privileged commands
only for these owned images/mounts. It retains tool identities, actual driver,
source version/commit, per-format checks and cleanup results. A failure to mount
is a failed qualification, not a synthetic success. It never claims physical
tape qualification.

The release preparer requires all six per-format results, completed codec and
copy/recovery checks, read-only remount observations and complete cleanup. It
rejects missing/stale reports and any relabelling of image tests as physical
media qualification. Native tests also expose implementation problems: for
example, a filesystem unable to support exclusive publication must fail safely
before expensive output, not be treated as a passing write destination.

## Remaining qualification boundaries

Physical LTFS finalization/unload/reload, cartridge/drive/controller faults,
throughput, long-term retention, controlled power-loss behavior, broad assistive
technology testing and every historical host/driver combination remain separate
work. See the [physical worksheet](../guides/ltfs-qualification.md) and
[TODO](../../TODO.md). Current-byte readback, software transaction recovery and
physical durability are different claims.
