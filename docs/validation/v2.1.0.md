# Archivist 2.1 qualification

The authoritative evidence for published Archivist v2.1.0 is its
[release receipt](https://github.com/Julesc013/archivist/releases/download/v2.1.0/release-receipt.json)
and [qualification evidence](https://github.com/Julesc013/archivist/releases/download/v2.1.0/qualification-evidence.zip), with distribution
and evidence digests in `SHA256SUMS`. The receipt identifies the exact source
commit, workflow and completed native results. Preparation refuses incomplete or
stale evidence; a historical candidate pass cannot qualify subsequently changed
source. The candidate history below records development observations separately
from the published release's final qualification.

## Required release gates

| Environment | Configured native Python versions |
|---|---|
| Linux x64, Ubuntu 22.04 | 3.8 |
| Linux x64, Ubuntu 24.04 | 3.9, 3.10, 3.11, 3.12, 3.13, 3.14 |
| Windows x64, Server 2022 | 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 3.14 |
| macOS Intel, 15 | 3.8, 3.12, 3.14 |
| macOS Apple silicon, 15 | 3.12, 3.14 |

The two macOS 15 interpreters run sequentially on the same Apple silicon runner,
with actual interpreter setup and separate test reports/artifacts for each.
Both reports remain mandatory. GitHub's [runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
identifies `macos-15` as arm64 and `macos-15-intel` as Intel. Earlier queued
macOS 26 attempts produced no runner execution evidence, so 2.1 makes no native
macOS 26 qualification claim; the historical 2.0 record remains unchanged.

These 19 native combinations run the Python implementation suite and shipped
JavaScript handler/capability checks. Skips identify actual platform/capability
boundaries and are not passes. The Windows 3.12 identity regression is also
repeated 20 times. Browser gates run actual Chromium, Firefox and WebKit against
the local service, with Chromium's optional-dialog fallback separately exercised.
Reports retain exact versions, completed checks, errors and screenshots.

| Additional gate | Required evidence |
|---|---|
| Portable distributions | Complete source seals, isolated launcher behavior, two byte-identical same-toolchain builds and qualified artifact hashes |
| Wheel/sdist | Actual installed operation on Python 3.8 and 3.12, static assets, source-distribution rebuild and clean-room standalone restore |
| Code/tooling | Ruff syntax/format checks, ES5 bootstrap/ES2017 application parse checks and strict mypy for `source/contracts.py` only |
| Everything | Live isolated named instance plus ES folder-index export on native Windows; exact paths/counts and independent restore |
| Btrfs | Real Linux kernel snapshots on an owned loop filesystem, native-header ABI oracle, generation/ownership/cleanup checks and independent restore |
| LTFS | Explicitly patched upstream file backend on actual Linux FUSE, owned-prefix cancellation/resume, idempotent copy, unmount/read-only remount, replica event and independent restore |
| Scaling | Exactly one million synthetic EFU file entries, frozen source, invariant/query/RSS/cache evidence and complete owned-fixture cleanup |

All reports consumed by preparation identify the same commit and product version.
The helper rejects missing/stale/failed or incomplete native-extension evidence,
portable hash mismatch and missing current changelog before asset assembly.
Preparation requires exactly all 19 declared native artifact identities and
reconciles their completed test records, and requires the completed named browser
flows including PAR2 and user attributes. The workflow also requires each job to
succeed and downloads its same-run artifacts into a read-only rehearsal job.
That job runs the complete preparer on actual reports before publication and
uploads only its receipt/checksums. Its outputs never become qualification inputs.
A main-branch commit marked `[release]` intentionally requests
publication only after those gates succeed. Tags/assets are not overwritten;
there is no implicit PyPI upload or cryptographic signature.

## First 2.1 native candidate: 2026-12-02

[Workflow 46756867438](https://github.com/Julesc013/archivist/actions/runs/46756867438)
ran candidate `cde0f075e8e7d1d9a4b3a9b9629e3cd4b0b6d8f7`.
These observations are retained as development evidence; subsequent fixes require
a new run.

- **Everything passed:** Windows Server 2022 build 20348, CPython 3.12.10,
  Everything reporting 1.5.0.1424 and the pinned ES tool. Five actual checks
  covered the named folder index, exact Unicode/zero-length export, live
  scan/build, absent-instance refusal and restore after source/DB/index removal.
  No NTFS service or administrator indexing configuration was implied.
- **Btrfs passed the original ten checks:** Linux 7.0.0-1020-azure x64,
  CPython 3.12.16 and btrfs-progs 6.6.3 on an owned loopback filesystem. Cleanup
  completed and standalone restore reproduced the frozen bytes after original
  source, snapshot and workspace removal. Later generation and pinned-identity
  deletion/ABI changes need their own native rerun; this pass is not evidence
  for those subsequent changes.
- **Scaling passed:** the exact million-entry workload below ran on ext4 with
  frozen source matching the checkout, all recorded invariants true and no
  temporary fixture remaining.
- Core Linux/Windows and all three browser engines passed for that candidate.
  Native macOS Intel exposed a test expectation that compared a noncanonical
  `/var` spelling with the accepted `/private/var` result. The expectation was
  corrected to the shared canonical path guard without weakening the guard.
- The first LTFS build failed because the upstream source submodule was absent.
  Its build recipe was corrected to initialize pinned submodules. A build
  failure is retained as a failure, not counted as native LTFS qualification.

### Further candidate investigation

Subsequent native testing passed the Intel macOS jobs and exposed two additional
qualification issues: an optional-dialog fallback registration flow failed, and
LTFS reached native mount/finalization behavior after the source dependency fix.
Failure diagnostics were retained and the fallback harness now captures the live
UI/task/trace state before teardown. These failures are development observations,
not evidence that the corresponding final gate passed.

The LTFS investigation identified the upstream POSIX `arch_open` permission defect
covered by [PR 612](https://github.com/LinearTapeFileSystem/ltfs/pull/612). The native
fixture now pins its exact one-line fix and pre/post header hashes, records
`pristine_upstream: false`, and requires ordinary-user execution so root cannot
mask unreadable virtual records. The final native pass must identify this
qualified dependency build and complete real FUSE cleanup. Its scope remains
software/backend integration, not physical tape.

[Candidate 3 workflow 46762150046](https://github.com/Julesc013/archivist/actions/runs/46762150046)
ran source `71f15c98435ef73ba0d806d152fe1cd77b5e2593`. Chromium 159.0.8154.6
completed all 29 checks both with native dialogs and with forced fallback.
Candidate 2's fallback registration failure has no confirmed root cause; this
successful later observation does not establish an inferred cause or fix. Live
failure diagnostics remain in the harness. The same candidate's ordinary-user
LTFS job passed its clean-copy, unmount/read-only-remount, verification and
standalone-restore exercise against the explicitly patched upstream file backend.
The later owned-prefix cancellation/resume case is a separate required native
exercise and is not covered by that earlier pass.

Candidate 3's Btrfs C header oracle passed its then-17 constants/layout checks,
but the actual deletion worker failed closed: it confused root-item flags from
subvolume-info with public `BTRFS_SUBVOL_*` flags. The correction obtains read-only
state through `BTRFS_IOC_SUBVOL_GETFLAGS` on the same pinned snapshot descriptor,
retains UUID/subvolume-ID/generation checks and extends the native-header oracle
to 18 entries. A regression distinguishes the two flag domains. The corrected
native operation must pass on its own commit; a header-layout pass alone cannot
qualify kernel behavior.

[Candidate 4 workflow 46763744652](https://github.com/Julesc013/archivist/actions/runs/46763744652)
ran source `d78171bef5b2f2db04a010962cb125426c822489`. Its Btrfs report passed all
12 checks, including the 18-entry native-header oracle, actual pinned-descriptor
deletion/sync, changed-generation refusal, owned cleanup and independent restore.
Its ordinary-user LTFS report passed all ten checks, including the new partial
copy: 1,048,576 bytes were retained and verified, 6,144 missing bytes were
appended to the same inode, and the completed 1,054,720-byte artifact passed
readback before unmount/remount and independent recovery. The fixture cleaned
up fully and still reports physical tape qualification as `NOT_PERFORMED`.

Candidate 4's Chromium flow failed before release rehearsal. Its retained trace
established a concrete client ordering fault: a background preference write held
the workspace writer lock while the next plan task was submitted, so the server
correctly returned `BUSY`. The client correction drains an in-flight preference
save before submitting an operation and suppresses further saves through that
operation. It preserves server locking and does not retry operations. A
deterministic regression and a native browser check that deliberately holds the
real preference writer lock cover the ordering; their final native pass belongs
to the next source's receipt. The evidence does not prove that candidate 2's
earlier registration failure had the same cause.

### Observed million-entry result

Single sample on Linux 7.0.0-1018-aws x64, CPython 3.12.16, SQLite 3.45.1,
Intel Xeon 6975P-C with four visible CPUs and ext4. Host contention and cold-cache
state were not controlled. Values describe this workload, not performance limits.

| Measure | Observed value |
|---|---|
| Synthetic file / directory entries | 1,000,000 / 1,126 |
| Plan packages / exact-once members | 1,001 / 1,001,126 |
| Represented logical payload sizes | 49,903,240,500,000 bytes; payloads were not created or read |
| EFU acquisition | 91.871 seconds |
| Planning | 23.251 seconds |
| End-to-end harness | 120.082 seconds |
| Worker cumulative peak RSS | 48,656,384 bytes |
| Workspace regular-file logical lengths | 487,514,114 bytes |
| First / last package page | 0.00118 / 0.00067 seconds |
| First member page | 0.00335 seconds |
| 100-row review / estimate pages | 0.1535 / 0.1492 seconds |
| Recorded-hash coverage query | 1.4363 seconds; fixture had no source hashes |
| Cache retained scalar bytes / configured limit | 113,094 / 8,388,608 bytes |
| Cache entry limit | 8,192 |

The report distinguishes measurement-worker RSS from the separate cache probe,
records bounded query response counts and checks all fixture/plan invariants.
This establishes synthetic catalogue/planning behavior. It does not establish a
million-file filesystem scan, sustained multi-terabyte disk reads, zstd throughput
or tape streaming. Reproduction is in [qualification](../guides/qualification.md).

## Support boundaries that remain open

The real LTFS file backend is software/FUSE integration, not a tape drive. No
physical cartridge, HBA, firmware, cleaning/health, unload/reload, independent
drive or retention qualification is implied. Mounted LTFS stays experimental
until the [physical worksheet](../guides/ltfs-qualification.md) succeeds for a named
setup. Device-observation fixtures do not establish physical drive health.

The first snapshot adapter is Linux x86-64 little-endian, kernel 5.7+, one Btrfs
subvolume, no nested subvolumes or mounts. It does not establish application or
multi-source transaction consistency. The extended profile preserves only
bounded POSIX `user.*` xattrs; ACLs, ADS, EFS and filesystem images are outside it.
Raw tape/library control and encryption are design-only in 2.1.

Windows Server qualification does not certify every Windows 10/11 configuration.
Linux WebKit does not qualify every Safari release. Browser feature probes and
keyboard fixtures do not certify every historical browser or assistive technology.
Python 3.8 compatibility does not restore upstream security maintenance.

## Historical evidence

The [2.0.0 qualification record](v2.0.0.md) preserves its release/investigation
history. [alpha1/](alpha1/README.md) retains the earlier supplied development
snapshot and its checksums unchanged. Their counts, timings and environments
are historical evidence, not 2.1 qualification.
