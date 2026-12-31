# Reproducing the software qualification

The release workflow is the executable plan in
[`.github/workflows/test.yml`](../../.github/workflows/test.yml). A workflow
configuration is not a pass. Reports identify product version, exact commit,
interpreter/platform, checks, failures and capability skips. Final release
preparation requires current evidence from the same workflow, not an earlier
candidate's successful report.

## Core and distribution checks

From a disposable checkout, with optional development tools installed:

```sh
python scripts/run_tests.py --quiet --stall-seconds 120 --json-out native-validation.json
python -m ruff check source scripts tests archivist.py
python -m ruff format --check source scripts tests archivist.py
python -m mypy --strict --python-version 3.8 --follow-imports=skip source/contracts.py
npm ci --ignore-scripts --no-audit --no-fund
npm run check:syntax
npm test
python scripts/build_release.py --output dist
python scripts/build_release.py --output repeat-dist
python scripts/check_release.py dist/*.zip dist/*.tar.gz --json-out packaging-validation.json
python scripts/check_python_distribution.py --build --output python-distribution-check
```

The command-line test runner records the checkout commit and compares the
starting and ending source stamps. CI also checks them against the requested
revision. An embedded test suite cannot provide this evidence. A changed
checkout blocks qualification even if every test passes. These checks do
not observe transient changes reverted before the end of the run.

Use new output directories; no release build should replace an earlier artifact.
The workflow compares all portable output bytes from the two builds. Repeated
builds are conditional on identical inputs, epoch and toolchain; a check is not a
promise of identical output from different compression/build-library versions.
`mypy==1.14.1` checks only the isolated `source/contracts.py` boundary. Other
modules retain runtime invariants and tests; they are not claimed strictly typed.

`--stall-seconds 120` matches CI's diagnostic interval: it prints the active case
and repeats all-thread stack dumps while that case stalls. It does not terminate
the test. An owned Python thread waits for the interval and calls synchronous
`faulthandler.dump_traceback(all_threads=True)`. This avoids the native timer's
unsynchronized frame traversal while retaining sampling through result
formatting, subtests, teardown and cleanup. Cancellation sets the thread's event
and joins it before the next case or runner shutdown. A Python exception from
diagnostic emission makes the owning case an error and preserves earlier failure
details; low-level writes suppressed by the interpreter cannot be reported here.

The sampler needs Python thread scheduling: native code that indefinitely holds
the interpreter lock prevents it from taking a snapshot. Diagnostic output can
also block. Workflow and owned-child timeouts remain the independent enforcement
limits; a missing stack dump never establishes success. See the
[development ledger](../validation/2.4.2-development.md) for the observed crashes,
source review and the qualification boundary.

The browser harness uses actual Playwright engines against the local service,
not screenshots of a mock page. Its pinned requirement is in
[requirements-browser.txt](../../requirements-browser.txt). Run each named
engine with its installed test browser; the workflow also exercises Chromium's
optional native-dialog fallback. Console errors, completed steps and screenshots
are retained in the evidence artifact. Browser binaries are qualification tools,
not shipped runtime assets.

## Upgrading from a published kit

The distribution check above works offline and creates a different
installation with the same version. For a cross-version check, also use an
earlier published ZIP or TAR.GZ. Save the digest from that release's
`SHA256SUMS` separately. For example, from a shell in a Beta 2 checkout
with the Beta 1 ZIP and checksum list under `baseline`, run

```sh
kit=archivist-3.0.0-beta.1.zip
digest=$(awk -v file="$kit" '$2 == file {print $1}' baseline/SHA256SUMS)
python scripts/check_release.py dist/archivist-3.0.0-beta.2.zip \
  --previous "baseline/$kit" --previous-sha256 "$digest" \
  --json-out upgrade-from-beta-1.json
```

Use trusted releases. This test runs both installers in a temporary directory.
It checks the earlier download and its file list, creates two copies under the
older version and interrupts the upgrade before switching the active version.
It launches the active program and verifies that same archive after the stop,
retry, rollback and reactivation. After a second archive is created and the
application removed, each set's own reader must recover the selected file
and the whole tree. Inspect `previous_restore` and `standalone_restore` under
`installer_lifecycle` for the two independent results. Keep this evidence
separate from the same-version packaging report. This exercise makes no
changes to existing projects and does not test a workspace schema migration.

## Portable resource observations

After a successful rehearsal, the GitHub Actions summary compares the
three portable hosts. Use the source commit at the top of the table to
identify the build. From the development checkout, repeat the report
on an assembled Beta 1 or newer receipt without launching any archives.

```sh
python -m scripts.portable_resources release-receipt.json
```

Keep the ZIP digest with the full receipt. The small trial measures the
application separately from the browser. For a trial budget see
[system requirements](system-requirements.md).

With the development packages in `requirements-browser.txt`, full Chromium
installed by Playwright and a clean local build in `dist`, run

```sh
python scripts/gui_usability.py --native-zoom --portable-dist dist \
  --beta1-zip baseline/archivist-3.0.0-beta.1.zip \
  --output browser-usability/usability.json
```

The Windows, macOS and Linux jobs keep both the same-version control and
a separate upgrade from the published Beta 1 ZIP. The latter checks the
earlier file digest before extraction. The release checks its installed
inventory and recovery reader against Beta 1 and the new inventory and
restore result against a clean install. Inspect `portable_desktop.beta1_upgrade`
in each report. Omitting `--beta1-zip` is useful for an offline UI check but
leaves the cross-version result missing.

Each job checks the new ZIP against the build receipt, extracts it
and runs its own `scripts/installed_recovery.py`
in an isolated temporary directory. The observer uses psutil outside the
application. Production commands and the standalone reader require no psutil.

In `release-receipt.json` inspect each
`browser_usability_hosts[].portable_desktop.resource_trial` alongside the
ZIP digest. The parent report identifies the platform. Fields ending in
`_bytes` are bytes.

- `recovery.available_cpus` and `recovery.headroom_bytes` come from the
  extracted application's initial doctor call. Unknown headroom is null.
  Compare with the runner's logical CPU count and prior available-memory
  sample. Neither is an imposed limit.
- The observer waits 20 ms between passes. It records the largest individual
  RSS and largest concurrent RSS sum for the trial parent and descendants.
  Shared pages can count twice. Short spikes can escape observation.
- `max_trial_file_bytes` samples logical files under the private trial root,
  including the demo data, workspace, staging, both copies and recovery.
  Journals can appear and vanish between samples. Allocation units, file
  metadata and OS caches are outside this sum. `extracted_file_bytes`
  measures a separate clean application directory.
- `desktop_after_review_rss_bytes` samples the launched local service and
  its launcher after the scan review is cancelled. It excludes Chromium,
  Playwright and the measuring process. It is a snapshot, not a peak.
- Compare like workloads. This tiny uncompressed run establishes neither
  sustained throughput nor a universal minimum. Require successful readback
  of both copies, selected and full restore and scratch cleanup in all cases.

## Portable disk changes on Linux

Run the [disposable rehearsal](quickstart.md#run-a-disposable-rehearsal)
from the candidate kit first. Portable, wheel and source installation tests
exercise the same offline plan and two-copy route. They also remove the
installation under test before running the last copy's standalone reader.
The release receipt requires both readbacks and both recovery selections.

Use the matching development checkout for these additional tests. Set
`KIT` to the extracted directory containing `archivist.py`. Supply only a
trusted kit. The first driver needs Bubblewrap with working nested user
namespaces. The last command needs Playwright and `ARCHIVIST_TEST_CHROMIUM`.
Run each browser test in a new screenshot directory.

```sh
python3 -IB review/scale/portable_media.py "$KIT"
python3 -IB review/scale/ram_desktop.py NEW_SCREENSHOT_DIRECTORY --kit "$KIT"
```

The media driver accepts no device paths. It creates temporary filesystems
and exposes selected ones to each process. The one-bay trial changes the disk
behind the same path and tries the old location both absent and recreated.
Only the final copy and an empty recovery target are visible at readback.
The split trial edits two offline scans, pins archives to two staging roots,
withholds one, then stops the copy worker after its first publication.
Retry must preserve the first replica. Both standalone readers together
must recover the file list and the combined restore must match the full
relative tree, including empty directories.

The smaller-buffer trial uses three 4 MiB files, a 10 MiB temporary
filesystem and one path for alternating disks. Each cycle must refuse the
entire set, copy one package with directory metadata, check both transfers
and restore independently from the new disk. The test namespace releases
its own temporary buffer. A final pass with no project, source or buffer
checks the exact union of paths and requires every file once. The test
driver supplies the sequence. Automatic scheduling, resuming between
turns and retiring real intermediate files remain [Beta 3 work](../plans/3.0/Beta3.md). These
trials cannot establish controller, device or power-loss behaviour.

## Constrained encoder and reader on Linux

Use the extracted `KIT` above. Run the following in fresh processes on
an isolated host with Zstandard available. The driver takes a CPU count
and a per-process address-space ceiling in bytes. Pick limits this host
can apply. The small case deliberately leaves little space for additional
worker stacks on some Python builds.

```sh
python3 -IB review/scale/codec_pressure.py "$KIT" 1 64000000
python3 -IB review/scale/codec_pressure.py "$KIT" 1 64000000 --sample
python3 -IB review/scale/codec_pressure.py "$KIT" 1 64000000 --codec zstd --sample
python3 -IB review/scale/codec_pressure.py "$KIT" 1 64000000 --codec gzip --sample
python3 -IB review/scale/codec_pressure.py "$KIT" 1 64000000 --codec gzip --sample --peer-bytes 33554432
```

Check the reported codec. The first case does no extra measurement.
The other four read only the reviewed sample of a generated 12 MiB file.
Compare the last two with enough shared RAM free. The parent of the last
trial holds a 32 MiB reservation on a separate Linux ledger. The child
must see that reservation while retaining its own address-space budget.
This tests concurrent promises. It does not allocate another 32 MiB or
simulate the resident memory of a disk tester.
Compare `read`, `allowance`, `sampled`, `actual` and `budget`. The build
must stay within the planning allowance even when the estimate differs.
Require a checked copy, a matching independent restore and cleanup. The
driver renames the source, workspace and stage before invoking the copied
reader. It records CPU affinity, interpreter and peak resident set sizes.
Measure total concurrent usage separately. The operating system, a browser
and the external encoder need their own memory.

## Bounded adversarial and cross-host checks

The release campaign operates on owned temporary copies and a deterministic
typed-input corpus. Run it from a clean committed checkout:

```sh
python scripts/check_adversarial.py --output extension-validation/adversarial.json \
  --seed 2422026 --cases 128 --require-clean
```

All thirteen baseline oracles must pass unchanged, and all seven named guard
mutations must be detected. The report retains unresolved failures, exact source,
seed/corpus digest, resource bounds, protected fixture identity and cleanup.
Developer-only partial campaigns cannot qualify a release. Changing source
during the campaign fails its final provenance check.

Cross-host qualification creates native inputs on Linux, Windows and macOS from
the same clean source commit, then feeds all three retained producer artifacts to
each native consumer. Example commands on the relevant host are:

```sh
python scripts/qualify_cross_host.py create --output cross-host-corpus/cross-host-HOST.zip
python scripts/qualify_cross_host.py verify --inputs cross-host-inputs \
  --output extension-validation/cross-host.json
```

Replace `HOST` with `linux`, `win32` or `darwin` for that producer. A consumer's
input directory must contain the complete three producer artifacts from the same
commit; one locally generated corpus alone is insufficient. Preserve each ZIP
and adjacent producer receipt. The configured workflow downloads only its own
artifacts, and release preparation retains and hashes the original bytes.

The thirty policy/scenario cells distinguish verified restore, native metadata,
explicit portable/discard representations and exact unsupported-host refusal.
Recorded ordinary mode/time differences remain visible. `--allow-dirty` is for
development diagnosis only and cannot satisfy publication. No corpus operation
uses the operator's original media or qualifies a physical tape drive.

Nine additional mixed-format restores bring the archive matrix to 39 cells.
The portable plan matrix separately checks all nine ordered host pairs. Each
producer supplies the plan, a saved AP2 project and an expected CLI transcript.
Every receiver must reopen the project with both sources unbound, match the
original plan and examine package 101. It must then reconcile the portable
plan, build, copy and independently restore the generated collection.

### Replay a saved project from an earlier build

From the earlier release's verified `qualification-evidence.zip`, extract
`extension-handoff-linux`, `extension-handoff-windows` or
`extension-handoff-darwin`. Keep the producer report, `project.ap2`
and `project-commands.json` together. In the newer checkout use a fresh
output filename.

```sh
python scripts/qualify_handoff.py replay-project --inputs extension-handoff-linux --output replay-linux.json
```

The check imports a disposable copy. It runs fixed `list sources`, `list plans`
and `packages` requests. The saved transcript supplies only expected arguments
and results. The imported sources remain unbound. A fresh export must also
reproduce the original full selection, package boundaries, file hashes,
directories and ordering. The check substitutes only the original producer
host and version in the comparison header and streams the remaining records.
Compare `project_replay.membership_sha256` with `handoff_sha256` in the
producer report. This is an offline check of the recorded plan. It does
not read the original files or authorize a write to any storage device.

Repeat for the other producers. Keep the earlier and later source commits
with the result. The nine native handoffs still require the same release
revision at both ends. Document any intentional break and recovery path.

## Pinned native tool acquisition

[`qualification-tools.json`](../../scripts/qualification-tools.json) is the
single authoritative manifest for portable tool URLs, versions, platform
variants, SHA-256 digests, maximum download lengths and expected executable
members. The downloader verifies bytes before extracting one bounded regular
file and refuses existing outputs, archive links or ambiguous members.

| Tool | Version pinned in the manifest | Qualification use |
|---|---|---|
| Everything | 1.5.0.1424b, Windows x64 | Actual isolated named instance and explicit folder index |
| ES | 1.1.1.40, Windows x64 | Actual live EFU export and unavailable-instance behavior |
| par2cmdline | 2.0.0, Linux x64, macOS x64/arm64, Windows x64 | Native parity generation, corruption and repair fixtures |

Explicit examples, with a new owned download directory:

```sh
python scripts/fetch_qualification_tools.py --tool par2 --output .qualification-tools
python scripts/fetch_qualification_tools.py --tool everything --tool es --output .qualification-tools
```

The second example is Windows-specific. Add that directory to the current
qualification process's PATH when required, or pass the Everything tools path
explicitly. Keep the emitted `*-download.json` receipts. These downloads never
run on normal Archivist startup. Their pinned hashes establish repeatable bytes,
not a maintainer signature. The ES digest is recorded as an observed HTTPS
download; an independently supplied publisher checksum was unavailable. Do not
rewrite that distinction as publisher authentication.

Current Linux workflow package-manager installs provide system dependencies
such as zstd, Btrfs/FUSE build tools and par2 where configured. Those package
resolutions are not the same claim as the portable digest pins. Toolchain and
host details belong to the workflow logs; a source hash alone cannot freeze an
entire host OS. No downloaded binary is included in Archivist's source release.

## Live Everything

On native Windows, after the explicit tool download:

```sh
python scripts/qualify_everything.py --tools .qualification-tools --output extension-validation/everything.json
```

The harness creates an isolated named Everything instance and indexes only its
owned fixture folder. It checks exact exported paths/counts, Unicode, zero-length
files, live scan/build, explicit failure for an absent instance, and standalone
restore after the source, workspace and live index are removed. It stops its
owned instance. This qualifies that acquisition path; it does not establish all
NTFS service configurations, user-installed instances or Windows 10/11 hosts from
a Server 2022 runner.

## Native Btrfs

The workflow creates one disposable 512 MiB loopback filesystem image under the
runner's temporary directory. It formats/mounts only that image, runs
`scripts/qualify_extensions.py --btrfs-root OWNED_MOUNT --output
extension-validation/btrfs.json`, then unmounts and removes it. Follow the exact
owned-image setup in the workflow; do not substitute an existing source device.
The application itself never formats storage or elevates permissions.

The first snapshot lifecycle adapter is limited to Linux x86-64 little-endian
with kernel 5.7+ and required native permissions. A compiled native-header oracle
checks the ioctl constants/sizes/offsets used by identity-bound cleanup, including
the dedicated public subvolume-flags request. Read-only state is obtained through
`BTRFS_IOC_SUBVOL_GETFLAGS`, not inferred from the different root-item flag field
returned by `BTRFS_IOC_GET_SUBVOL_INFO`. Actual
kernel tests cover read-only creation, mutation isolation, provenance, reused
creation time, changed/refrozen generation, nested-subvolume rejection, foreign
container refusal, deletion and independent restore. Passing state also requires
owned-fixture cleanup. Other architectures and snapshot APIs remain unsupported.

## Native LTFS file backend

The workflow builds upstream LTFS tag `v2.4.9.1-10524` at exact commit
`ac2db528faad7109e03c6cee772f224fd99ea1f7`, including its pinned git submodule
contents, with SNMP disabled. The fixture additionally applies the exact
one-line POSIX file-permission fix from
[upstream PR 612](https://github.com/LinearTapeFileSystem/ltfs/pull/612), commit
`3a8fd2af8c68074eeecd08d9c38cea1f33b4fe94`.

[`prepare_ltfs_fixture.py`](../../scripts/prepare_ltfs_fixture.py) verifies the
base commit and exact header preimage before applying the change, then checks
the postimage. It refuses a fuzzy patch. The retained `ltfs-build.json` records
`pristine_upstream: false`, upstream and patch identities, the affected path and
both hashes. These are qualification-fixture changes, not edits to an operator's
installed LTFS driver or a claim that the released upstream tag already includes
the fix. Dependencies and build commands are recorded in the workflow.

| Patched file | SHA-256 |
|---|---|
| `src/libltfs/arch/ltfs_arch_ops.h` before | `5fe51db98d188aac1621b014c772a17d991011e976ac5383b53a57201a479bce` |
| Same header after | `11c9c8bda60ac06155d851460e32e2bb7d9b7e7fcdb79cd881e28f789847f910` |

The qualifier, after building that owned source tree, is:

```sh
python scripts/qualify_ltfs.py --prefix /path/to/owned-ltfs-install --temporary-parent /path/to/owned-scratch --build-evidence extension-validation/ltfs-build.json --output extension-validation/ltfs.json
```

It formats an owned virtual cartridge through upstream's file backend, mounts
real FUSE LTFS, interrupts a disk-built copy after an owned partial payload,
checks that prefix and resumes only the missing suffix without replacing its
inode. The report records prefix/full/resumed byte counts, prefix hash, unchanged
inode, copy approval and absence of a public commit before resume. It then
copies/verifies the completed set, retries idempotently,
unmounts, remounts read-only, verifies a separate event and restores without the
source/workspace. It refuses recursive cleanup while a mount remains active. Run it as an ordinary
user: root would mask the upstream write-only record permission defect. The
report retains uid/effective_uid, exact embedded fixture-build provenance,
formatted record modes, hashed daemon logs, cleanup errors and any retained path.
A passing release report requires nonzero user IDs, complete cleanup and no
retained fixture; it qualifies this explicitly patched dependency build.
Keep the binary's reported version as recorded: the pinned source tag above can
self-identify as `LTFS version 2.4.9.0 (Prelim)`. The tag/commit and binary report
are separate provenance fields, not interchangeable version strings.
The report states `dummy_io: false` and `physical_tape_qualification:
"NOT_PERFORMED"`. No `/dev` cartridge or library is formatted by this harness.
Physical evidence uses the [separate worksheet](ltfs-qualification.md).

## Exactly one million inventory entries

```sh
python scripts/benchmark_v2.py --million-only --temporary-parent /path/to/existing-scratch --max-seconds 1200 --output extension-validation/scaling.json
```

The fixture contains exactly 1,000,000 synthetic EFU file records and its
explicit directory topology. It does not create a million physical files or
read 49.9 TB of source payload. It freezes the implementation bytes, imports and
plans in a fresh process, checks exact-once membership/counts and bounded result
pages, measures acquisition/planning/query phases and records worker RSS, cache
budgets, SQLite/interpreter and filesystem. Cache traversal uses a separate
fresh worker. Allow at least 2 GiB free for its owned temporary fixture; all
owned temporary files are removed, with cleanup state retained.

Use an actual disk-backed temporary parent for the release run and inspect the
reported filesystem. No cold-cache flush or exclusive-host benchmark is claimed.
A timeout, setup/cleanup failure, changed source snapshot or failed invariant
produces a failed report and nonzero exit. Small fixtures, old-source reports
and a PASS label without the required evidence cannot substitute for this gate.

### One million filesystem entries

Run each layout separately with the preceding command, replacing
`--million-only` as shown below and choosing a new report path each time.
Keep the original synthetic and empty-file controls. Check the counts of
populated indexes in `indexed_files`, the acquisition issues, scratch
cleanup, worker peak memory and logical and allocated bytes separately.

| Option | File contents in each of 1,000 directories | Optional indexes |
| --- | --- | --- |
| `--filesystem-million` | 1,000 empty files | None |
| `--filesystem-million written` | 1,000 written files of 1,024 bytes each | SHA-256, extensions and metadata fingerprints |
| `--filesystem-million sparse` | 1,000 holes of 1 MiB each | None |
| `--filesystem-million mixed` | Rotate directories with empty files, 256-byte files, 4,096-byte files and 1 MiB holes | Extensions and metadata fingerprints |

Use disposable space with 1,020,000 free inodes where reported. Allow
5 GiB plus a million allocation units for written or mixed layouts and
more for unusual allocation policies. Sparse cases require the Linux
hole probe. Expect exactly 1,000,000 sparse expansion notices for sparse
and 250,000 for mixed, with no exclusions. These are scan and plan trials.
The written run hashes one gigabyte of repeated data. It does not measure
compression or sustained media throughput.

## Sealing a release

`prepare_release.py` consumes same-run downloaded artifacts. It requires exact
commit/version matches for the native tests, browsers, fallback, portable and
Python package checks, native Everything/Btrfs/LTFS/filesystem/scaling reports,
the bounded adversarial campaign and all cross-host producer/consumer evidence.
It verifies native check
coverage, Btrfs cleanup, LTFS scope, million-entry counts/query/RSS/cache/frozen
source evidence, actual distribution hashes and current changelog presence.
Missing/stale/failed evidence blocks asset assembly. The helper requires all 19 native artifact identities and complete named browser
flows, including actual PAR2/user-attribute behavior and the modal fallback. It
reconciles native test records and versions; the workflow additionally requires
every prerequisite job to succeed and supplies same-run artifacts.

The browser harness also pauses an actual preference write while its normal
workspace writer lock is held. It clicks Create plan, verifies no task/request
is submitted before release, then requires exactly one completed plan afterward.
The report retains the measured delay and before/after submission counts. This
controlled test-tool interposition exercises the real application write path;
it does not replace the API with a synthetic success response.

A separate actual two-tab flow switches workspaces through the shipped UI,
requires the initiating tab to refresh with the rotated generation, and submits
a destination action from the stale tab. It requires HTTP 400
`WORKSPACE_CHANGED`, no queued stale task, no new directory and no destination
catalogue entry. The report retains those outcomes separately from ordinary
navigation and successful foreground work.

The read-only `release-evidence-rehearsal` job assembles the eight assets
from this run's qualified inputs. It checks staged copies against the
qualified digests, then tests both portable launchers, the isolated wheel,
a rebuild from the source distribution and independent recovery. It retains
the receipt, checksums and consumer reports. It never publishes. The release
job uses the original inputs and repeats assembly.

Publication requires an intentional push to main with `[prerelease]` for a
numbered beta or RC, or `[release]` for an approved stable version. A
prerelease leaves the latest stable download unchanged. The eight downloads
are the portable ZIP and TAR.GZ, wheel, source archive, tutorial, qualification
evidence, receipt and checksum manifest. A separate job checks the tag,
channel and manifest against the pre-upload digest, verifies each downloaded
file and repeats the consumer checks. No PyPI upload or signature is implied.
See the [validation record](../validation/README.md) for observed outcomes.
