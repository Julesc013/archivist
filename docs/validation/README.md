# Archivist 2.4.2 qualification

The current patch adds passive operation details, frozen copied intent, explicit
source-media assignments and observed execution evidence. Its
[development ledger](2.4.2-development.md) preserves interim failed and passing
checks and identifies pending qualification; a version number is not evidence
of a successful release run.

For a published **v2.4.2**, the authoritative records are its
[release receipt](https://github.com/Julesc013/archivist/releases/download/v2.4.2/release-receipt.json),
[qualification evidence](https://github.com/Julesc013/archivist/releases/download/v2.4.2/qualification-evidence.zip),
[offline screenshot tutorial](https://github.com/Julesc013/archivist/releases/download/v2.4.2/archivist-2.4.2-tutorial.zip)
and `SHA256SUMS`. They bind the exact source commit, successful workflow,
observed environments and distribution/tutorial digests. A configured gate,
local test group or earlier candidate cannot qualify changed source.

The [operation-explanation contract](../specs/23-operation-explanations.md),
[write-authority contract](../specs/22-write-authority.md) and
[N242 acceptance items](../../TODO.md#242-operation-transparency-and-hardening) define the
patch. The [2.4 requirement-to-evidence map](2.4-acceptance.md) retains every N24
item and deferred scope. The historical [2.4 development ledger](2.4-development.md)
retains its original checkpoints; [published v2.4.1 evidence](https://github.com/Julesc013/archivist/releases/download/v2.4.1/release-receipt.json)
and [published v2.4.0 evidence](https://github.com/Julesc013/archivist/releases/download/v2.4.0/release-receipt.json)
qualifies its own source. Earlier published evidence is preserved separately in
[v2.3.0](v2.3.0.md), [v2.2.0](v2.2.0.md), [v2.1.0](v2.1.0.md) and
[v2.0.0](v2.0.0.md). Those reports qualify their own sources.

## Required exact-source gates

| Gate | Required evidence |
|---|---|
| Native application suite | Python 3.8 on Ubuntu 22.04; 3.9–3.14 on Ubuntu 24.04; 3.8–3.14 on Windows Server 2022; 3.8/3.12/3.14 on macOS 15 Intel; 3.12/3.14 on macOS 15 Apple silicon. Each report retains every case, failure and explicit skip. |
| Browser engines | Real Chromium, Firefox, WebKit and Chromium dialog fallback; every required named workflow check and its structured completion facts. |
| Operator workflows | Workspace startup/review without writes, path-edit invalidation and explicit confirmation; Settings/Jobs/source comparison, multi-staging, collection continuation, native metadata policies, mixed media, transport, retention refusal, reconnect, diagnostics, uncertain acknowledgements, stable active polling, external/offline catalogue, partial/resumed batch migration and verified history maintenance. |
| Screenshots/tutorial | The complete current PNG inventory for each browser path with clean source provenance and hashes, including operation details, narrow layout and review copying; the offline Chromium tutorial is sealed into its own artifact and bound to its input report. |
| Required Linux filesystems | FAT32, exFAT, NTFS through the actual driver, ext4, XFS and Btrfs on owned images; three codecs, source/staging/copy/restore, interruption/resume, read-only remount/refusal and independent recovery. |
| Native Apple/Windows filesystems | Actual APFS case/encryption variants and HFS+/HFSX case/journal variants on Apple silicon and Intel; separate shared-container/quota evidence; NTFS/exFAT/FAT32 on Windows Server 2022. Selected native stream/metadata behavior has independent native oracles. |
| Additional Linux cells | Separate ext2/ext3/F2FS/JFS and read-only original-HFS report with actual driver, clean source and cleanup binding. Available cells must pass; UNAVAILABLE remains an explicit gap, never a successful native result. |
| Native extensions | Live Everything, kernel Btrfs snapshots and LTFS FUSE file backend with index/remount/readback lifecycle. Physical cartridges and native raw-device hardware are separate. |
| Scaling | Exact million-record EFU import/planning and repeated real wide/deep/hashed scans. Bounded frontier, hashes, resource envelopes, source identity and cleanup are checked independently. |
| Adversarial campaign | 128 seeded typed-input outcomes, thirteen passing unchanged baseline oracles and all seven named critical mutations detected; unchanged exact source, resource limits, protected originals and owned cleanup. |
| Cross-host recovery | Three native producer corpora and all nine source/target pairs; thirty policy/scenario cells, twenty-six verified restores and four precise native-host refusals, retained original ZIP bytes/hashes and independent metadata/loss observations. |
| Distribution/code | Repeated identical portable builds, isolated ZIP/TAR.GZ and wheel/sdist launch/recovery, Python 3.8 build floor, Ruff, ES5/ES2017 syntax and narrowly scoped strict typing. |
| Evidence rehearsal | Complete release preparation against this workflow's actual named input artifacts before main publication; missing, changed, failed or stale required evidence refuses assembly. |

The machine-readable gate definitions live in `scripts/prepare_release.py` and
`.github/workflows/test.yml`. This table explains their scope; it does not replace
their recorded execution results. Native skips retain a reason and do not count
as executed passes. Modeled metadata/failure tests do not replace native API
observations.

## Reproduce the operator tutorial

From an extracted successful Chromium artifact:

```sh
python scripts/build_tutorial.py --input /path/to/browser-chromium/native \
  --output /path/to/new/archivist-2.4.2-tutorial.zip --source-commit EXACT_COMMIT
```

The output must be new. Missing or changed screenshots, dirty/different source
or incomplete workflow facts refuse publication. The captures show the actual
application; no generated UI illustrations stand in for executed workflows.
Automated browser observations include keyboard/focus, narrow geometry and
reduced-motion checks. No human operator or assistive-technology study is claimed.

## Performance evidence

The physical-scan gate repeats each wide, deep and hashed fixture three times in
fresh worker processes. It records all observations and medians, exact membership
and requested hashes, peak RSS, traversal spill and retained files. Fixtures may
remain in filesystem cache; they are not described as cold-cache tests.

The wide fixture contains 20,000 directories and 20,000 files; the deep fixture
has four branches of 128 levels; the hashed fixture reads 64 MiB of actual bytes.
The configured envelopes are 256 MiB peak worker RSS and 300 seconds per scan or
plan. These are fixed-fixture regression limits on the recorded host, not
predictions of arbitrary storage performance. The separate million-record EFU
fixture measures metadata import and planning rather than a million-file walk.

The historical [paired query experiment](2.3-query-performance.md) retains its
SQL, plans, output equality, database size and repeated measurements. No result
here establishes physical tape streaming, controller throughput, cold-cache
latency or long-term media retention.

## Physical and conditional boundaries

The [filesystem support guide](../guides/filesystem-support.md) separates actual
host/driver/role/profile cells. Image-backed tests exercise native drivers but do
not qualify a controller, enclosure, cartridge or power-loss behavior. The LTFS
FUSE file backend is a real software stack with file-backed media, not a physical
tape test. Native sequential tape has explicit software device-model tests;
physical drive/HBA/media qualification remains **NOT_PERFORMED**.

The actual Dell/LTO setup requires the
[physical qualification worksheet](../guides/ltfs-qualification.md), including
host/controller/firmware/driver/media identification, finalization,
unload/reload and independent readback. Native AIX/Solaris/BSD/Storage Scale/ReFS,
network reconnect/locking, Windows client editions, other filesystem/driver
versions and physical power cuts need separate evidence.

Parallel-drive scheduling, APFS/VSS snapshot creation, background scrub
scheduling and dedicated sequential LTFS sealed-staging remain deferred under
the accepted conditional scope. LTFS source/archive reads and experimental
replicas do not imply support for mutable SQLite, scratch, ordinary staging or
expanded restore outputs on tape. Distinct capacity domains do not prove
independent controllers, power, enclosures or sites.

## Distribution provenance and signing

Release preparation verifies clean exact-source reports and qualified artifact
hashes before publication. Public assets are checked against the retained
checksums and distribution evidence. Existing published versions are not replaced.

The 2.4 signing decision retains SHA-256 checksums and GitHub workflow/release
provenance. No publisher-key signature or independent attestation is asserted;
an unsigned checksum file is an integrity comparison, not independent publisher
authentication. The receipt records the source and executed workflow so that the
claim can be audited without treating prior passing versions as current evidence.
