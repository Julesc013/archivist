# 08 — Mounted-LTFS publication and release qualification

Status: **implemented software contract in 2.1; physical LTFS remains
experimental**. The protocol accommodates a mounted sequential filesystem without
pretending it provides disk rename semantics. Source implementation:
[`ltfs_publication.py`](../../source/ltfs_publication.py),
[`destinations.py`](../../source/destinations.py) and the independent
[`recovery.py`](../../source/recovery.py).

## Exclusive copy protocol

**LTFS-01.** Only an explicitly registered Linux LTFS mount may select
`exclusive-copy-v1`. Registration records the mount/destination identity and an
optional operator media identifier. A directory named like a tape mount is not
sufficient. Preflight and execution check the actual mount, write state,
availability, capacity, reserve, file limits, selected package closure and helper
capability. Default disk publication retains its native no-replace requirement.

**LTFS-02.** Create a new owned replica directory exclusively. Its immutable
`COPY.json` (`AP20Copy/1`) binds the current copy approval and stays marked
`INCOMPLETE`; it is an ownership record, not a mutable progress indicator.
Create each object with exclusive file creation and persist a bounded ownership
claim before writing payload bytes. Descriptor-relative path checks reject links
and changed directory/object identity. No truncate, replacing rename, seek-back
rewrite or unverified adoption of an existing file is permitted.

**LTFS-03.** On retry, validate approval, marker, ledger, source object and current
object identity. Compare the existing bytes to the corresponding source prefix.
Append only the missing suffix, then verify the complete object. Credit only
checked owned bytes in capacity accounting. An interruption between exclusive
empty-file creation and durable claim publication deliberately leaves an
unclaimed object: require operator resolution instead of guessing ownership.
The original or unrelated destination content is never silently overwritten.

| Observed state | Allowed interpretation and next action |
|---|---|
| No owned directory | Current approved copy may create one exclusively |
| Valid marker, owned checked prefix, no commit | Same approval may resume missing suffixes |
| Complete owned objects, no commit | Internal bound candidate verification may finish publication |
| Valid final commit and matching bytes | Ordinary reader may verify/read; retry reconciles the same replica identity |
| Unclaimed, changed, conflicting or malformed object | Refuse reuse and retain evidence for operator resolution |
| Missing/mismatched commit from an external reader | Incomplete publication; refuse ordinary recovery/verification |

**LTFS-04.** The copied catalogue is `AP20Archive/2` with exact required feature
`exclusive-copy-v1`, copy approval and sealed helper capability. Copy readback
uses an internal pending-candidate identity bound to that exact root, approval,
catalogue and marker; this exception is not exposed as a reader CLI switch.
After successful verification, create `REPLICA.json` and write `COMMIT.json`
(`AP20Commit/1`) last. Commit fields bind approval and SHA-256 of ARCHIVE.json,
SHA256SUMS, COPY.json and REPLICA.json. A partial/truncated commit fails parsing.
An ordinary reader requires matching committed state before trusting the set.

**LTFS-05.** A sealed helper without the declared protocol capability cannot
safely read an incomplete-versus-complete copy under these rules. Refuse that
copy workflow; never replace/reseal an existing helper silently or drop the
required feature. Default format-1 package payloads can reside inside the
format-2 copy envelope without re-encoding their bytes.

**LTFS-06.** Budget every physical object, ownership claim and control record.
Expose `kind` and `protocol_metadata_bytes` in allocation/review, count sidecars,
and recheck actual destination limits. File lengths and completed fsync/readback
are logical observations, not guarantees about a vendor's final index or
power-loss behavior. Finalization and unmount/reload are separate observations.

## Qualification levels

| Level | What it establishes | What it cannot establish |
|---|---|---|
| Deterministic failure fixtures | Ownership, changed paths, partial prefixes, retries, commit validation and injected errors | Native LTFS/FUSE behavior or physical durability |
| Upstream LTFS file backend on Linux FUSE | Real LTFS mount, owned-prefix cancellation/resume, copy, index finalization, unmount/read-only remount and clean-room restore | Drive firmware, SCSI transport, media faults or cartridge streaming |
| Named physical drive/cartridge test | Actual finalization/reload/readback on the recorded setup | Every vendor, drive generation, firmware, cartridge or future retention interval |

Use the [physical worksheet](../guides/ltfs-qualification.md) for the third level.
The native fixture uses the pinned upstream base plus an exact one-line
permission fix from [upstream PR 612](https://github.com/LinearTapeFileSystem/ltfs/pull/612).
It is explicitly not an unmodified upstream release. Preserve the fixture-build
record with base/fix commits and header pre/post hashes. The native file-backend
report must identify `dummy_io: false` and
`physical_tape_qualification: "NOT_PERFORMED"`; using an in-memory placeholder
is not the native gate. Require ordinary-user uid/effective_uid, complete cleanup,
no retained fixture and matching dependency provenance. Root execution cannot
substitute for demonstrating normal virtual-record file permissions. No
implementation test here authorizes automatic format,
erase, partition or robotics commands against a device.

Native prefix-resume evidence must record a nonempty partial payload shorter
than its final length, matching before/after inode, valid prefix and approval
digests, and exact `resumed_bytes = artifact_bytes - prefix_bytes`. There must
have been no public commit before resume, and final state must be
`COPY_READBACK`. A successful clean copy cannot substitute for this exercise.

## Release evidence

**REL-01.** Qualification reports identify product version and exact source
commit. Stable preparation rejects a stale/missing/failed report even if an
older candidate passed. Required gates are the configured native matrix, three
browser engines plus fallback, portable ZIP/TAR.GZ, wheel/sdist on the normal and
Python 3.8 floor runtimes, live Everything, native Btrfs, native LTFS file backend
and the exact million-entry scaling fixture. The preparation helper requires all
19 declared native artifact identities, reconciles completed test records and
requires the named native browser flows, including PAR2/user attributes and the
dialog fallback, with actual engine/tool versions. The preference-ordering check
must hold a real preference writer lock, observe no task request or queue entry
before release, and exactly one completed plan submission afterward. The native
two-tab workspace check must observe generation rotation and initiating-tab
refresh, then reject the stale tab's destination write with HTTP 400
`WORKSPACE_CHANGED`, no queued task and no created destination. Workflow
dependency success and same-run artifact collection remain required in addition
to report checks.

The 2.3 gate also requires the Settings, durable Jobs, source-observation,
staging-pool, collection-restore, mixed-media, external-artifact, attachment,
transport-image, native-control refusal and retention-refusal workflows. Every
engine and the Chromium dialog fallback must report all 49 named completed
checks plus its correct dialog check, all required detailed workflow outcomes,
clean exact source provenance and 23 original hash-bound PNG screenshots.
Native-control tests establish default-off/refusal behavior, not tape hardware
qualification. Same-filesystem retention refusal does not simulate independent
physical replicas.

**REL-02.** The million-entry report represents one million synthetic EFU file
records and its recorded directory topology. Require matching member counts,
exact-once invariants, bounded query traces, RSS/cache evidence, frozen source
identity and owned-fixture cleanup. It is not a physical million-file scan,
compression benchmark or tape performance claim.

**REL-03.** Native Everything uses an actual named portable instance with an
explicit folder index and ES export. Native Btrfs uses an owned disposable
filesystem image, kernel snapshots and clean-room recovery. These fixtures do
not use the operator's original volumes or imply all indexing/snapshot variants.
Tool acquisition is version/digest pinned as described in the qualification guide.
Portable tool downloads and the LTFS source/fixture patch have explicit pins;
runner system-package dependencies retain observed versions and their acquisition
commands instead of an invented byte-reproducibility claim.

**REL-04.** Portable build/probe reports and Python package reports must match the
release commit/version. Probe hashes bind the exact portable bytes; release
preparation compares them with the build receipt and current artifacts. Changelog
presence and all evidence are checked before asset assembly. Retain receipt,
detailed reports/screenshots and SHA-256 checksums with the published downloads.
Build the eighth asset, `archivist-VERSION-tutorial.zip`, from that exact run's
Chromium screenshots and report before receipt/checksum generation. Retain its
hash, image count, source commit and input-report hash in the release receipt.
Refuse missing, altered, stale or unlisted tutorial screenshots; do not substitute
mockups or images from a previous candidate.
Checksums are not cryptographic author signatures. Published tags/assets are not
replaced; a correction uses a new product version and current evidence.

**REL-05.** A read-only rehearsal job runs the complete preparer against actual
same-run artifacts after every prerequisite succeeds, including on development
branches. It uploads only its receipt/checksums and cannot publish a release.
Both rehearsal and publication collect explicitly named input artifact families;
neither consumes rehearsal outputs or a copied/generated evidence archive as
input. Publication depends on rehearsal success, repeats preparation, and still
requires an intentional `main` push. Use the `[prerelease]` marker for a numbered
RC and `[release]` for stable. The matching version and a single channel are
mandatory. The read-only post-publication job must compare the actual tag and
release channel, verify the eight downloads against the manifest sealed before
upload, and repeat the isolated distribution probes. Its failure is distinct
from a pre-publication refusal and never authorizes an overwrite.

**REL-06.** The 2.4.2 browser gate additionally requires passive operation details,
complete copying/redaction, stale-context handling, responsive dialogs and the
current screenshot inventory. Reviewed job retry MUST demonstrate that the real
preferences writer is drained before the second attempt is submitted. A copied
procedure is not observed execution evidence. Every engine and fallback still
runs the full retained operator workflows.

**REL-07.** Three native producers (Linux, Windows and macOS) seal bounded source
corpora, and each of the three consumers independently restores all source-host
inputs with the trusted current standalone reader. Release preparation requires
all original corpus ZIP bytes, producer receipts, hashes, exact clean stable
source, ten unique policy/scenario cells per consumer, twenty-six verified
restores and four precise native incompatibility refusals. Byte/native metadata
oracles, deliberate portable/discard policies, ordinary metadata differences and
cleanup remain distinct. A refusal transcript includes the reader's actual
write-location review and exact error; unrelated failure is not a passing
compatibility refusal. These are selected software interoperability cells, not
universal filesystem or hardware qualification.

**REL-08.** The bounded adversarial report must contain the configured 128 seeded
typed-input outcomes, thirteen unchanged passing baseline oracles and all seven
named critical guard mutations detected by those oracles. Missing, surviving,
unresolved, relabeled or differently sourced results refuse assembly. From the
2.4.3 candidate, report schema /2 requires explicitly identified assertion
evidence for every named invariant, an unchanged positive control, and no
unrelated assertion, setup or execution errors. The producer and release
admission share the same classifier. Reports
retain corpus digest, seed, resource bounds, protected-original identity,
source remeasurement and checked owned-scratch removal. The campaign never
accepts arbitrary device targets and is not a claim of exhaustive testing.
