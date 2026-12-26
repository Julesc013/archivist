# 24 — Portable planning and local operation files

The compatible 2.5 contract does not change the AP20 or workspace schema versions,
sealed-reader interface, or runtime floors.

## Local operation file

`invoke --intent-file FILE` accepts the same complete `ArchivistOperationIntent/1`
as inline JSON/base64, not a review report or executable shell text. The adapter
reads an ordinary UTF-8 file before workspace approval. In 3.0 it checks
the file size against the current queue budget, including the terminating
newline on export. It reads the observed length plus one change-detection
byte. The reader
rejects links, changed file identity, duplicate/unknown fields, incomplete input,
foreign platform/version, malformed digests and copied authority. The existing
typed parser, settings, current write review, and shared dispatcher remain
authoritative. Operation-file export is a separately reviewed new file with
exclusive partial creation, readback and no-replace publication. The file
contains local paths; a redacted explanation remains non-executable. Export
is not operation submission.

## Portable plan stream

`ArchivistPortableHandoff/1` is an independent control format. A canonical
UTF-8 JSON Lines stream (ASCII escape representation permitted/required by
the canonical encoder) contains:

- A header with producer platform/version, finalized plan identity/fingerprint,
  complete policy, source observations/namespaces/counts, historical explicit
  source-media designations, selected build options and package closure digest.
- Ordered package records containing the exact saved settings, logical identity
  and selection flag; each is followed by all its member records, including
  directory/root metadata and available recorded file hashes.
- Excluded nodes and issue evidence, followed by one terminal count and SHA-256
  record covering every preceding canonical line.

Limits: 16 GiB stream, 1 MiB per record, 20 million records, one million package
records, 256 observations and the existing 64 source-media designation limit.
Each line has a closed field contract; unknown features/versions, mismatched
counts/digests, incomplete selected directory-metadata closure and inconsistent
original fingerprints refuse. Package membership and coverage are read from
the immutable revision under the workspace writer lock during export, not
from displayed pages. The receiving plan uses unique SQLite membership and
coverage checks independently of the stream's assertions. The stream is not
a signature or publisher authentication.

No original payload, job, workspace database, reusable grant or destination
registration is exported. A partial selected build retains the full original
plan in the control stream; selected package flags identify the intended work.

## Receiving host

`ArchivistHandoffBindings/1` is an explicit mapping containing `sources`
(`snapshot_id`, current absolute `root`) and `protection`
(`original_root`, current absolute `root`). No foreign path is interpreted
as a receiving-host storage target. Every recorded observation and protection
designation must be explicitly mapped. When the exporting policy designates
media, protection is conservatively extended to every mapped source. Existing
current protection is never removed. All required native separations are
checked before a previously absent workspace, staging output or operation
file can be written. The source-media presence marker and policy now precede
the first database initialization.

The CLI's specialized bind path validates the stream and mapping before
workspace creation. The GUI reconciles into an already reviewed workspace;
use the CLI path to establish a new protected receiving workspace. Binding
scans and hashes current sources, compares each recorded path and membership,
size, recorded content hash, exclusion/issue disposition and ordinary metadata.
No historical hash is treated as proof when it was not recorded. Explicit
acceptance is required for such files and matching recorded timestamp evidence;
timestamp or mode differences require a separate acceptance. Changed data,
missing/new entries, changed exclusions, unsupported required capture profile
or unavailable source refuse publication of a reconciled plan. The observed
scans remain as evidence for deliberate creation of a revised plan.

A reconciled plan has new local observation and plan IDs, retains namespace
and package grouping choices and records origin and difference evidence.
The local immutable selection is newly frozen; no old approval is accepted.
Current build prerequisites and capacity are reviewed before a local build
intent can be saved. Later phases cannot be frozen against unknown artifact
sizes or device identities. This RC's portable bind supports the
`logical-files-v1` profile; extended cross-driver metadata transfer and
portable reconciliation with offline sources or revised changed membership
remain explicitly unsupported, not silently downgraded.

## Complete sealed copy inventory

`sealed-copy-manifest BUNDLE --output FILE` exports ordinary GNU SHA-256
checksum lines for every required root control, receipt, payload, compressed
manifest, native stream and parity object. It validates the kit and hashes
the actual stored bytes before publishing the file. The manual recipe applies
to ordinary filesystems, not exclusive-copy/LTFS publications or a device.
It proves object digests, not decoded recovery or authentic authorship.
A separate independent reader run and, where appropriate, a new local replica
registration/readback are required. Historical sealed helpers remain unchanged.

See the [operator procedure](../guides/portable-handoff.md) and exact-source
[qualification](../validation/README.md). Model tests of source-volume separation
do not certify independent physical media.

## Native software qualification

The candidate release workflow produces one exact-source control stream on
each Linux, Windows and macOS runner and reconciles each one on every receiver
host. All nine ordered cells require the original stream bytes, clean same-run
provenance, complete package membership, explicit changed-content and
changed-membership refusals, unavailable-root refusal before bootstrap, fresh
local build/copy intent files and independent comparison with original
source/control/staging paths absent. A successful local rehearsal or sealed
archive cross-host restore alone does not establish portable-plan qualification.
The fixture is ordinary-file scoped; whole-media backing independence, the
owner's actual client and physical tape remain distinct evidence.
