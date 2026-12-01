# 09 — Raw tape, spanning and library control: design contract

Status: **design delivered with 2.1; no raw-tape writer, spanning reader or
robotics adapter is implemented or supported**. This document defines reviewable
requirements and the implementation/qualification work still needed. Proposed
record names are not registered formats and MUST NOT be emitted as if stable.
Mounted LTFS in spec 08 is a separate implemented path.

## Goals and first implementation boundary

Preserve the existing independently recoverable payloads and receipts while
transporting them across explicitly selected sequential cartridges. A recovery
operator must be able to inventory a cartridge and retrieve complete archive
sets without the original application database. Keep compression, package
planning, source reading and tape control separable.

The first proposed implementation writes already built, content-verified disk
artifacts. It does not compress a changing source directly into a cartridge or
delete staging when a write finishes. This makes a failed write reproducible
from immutable bytes and allows exact encoded-size planning. Initial target:
Linux non-rewinding SCSI tape interface on one explicitly selected drive, manual
cartridge changes, no automatic formatting/erasing, no encryption and no promise
of generic Windows/macOS raw-device support.

The [Linux SCSI tape driver documentation](https://docs.kernel.org/scsi/st.html)
distinguishes fixed/variable block modes, rewind/non-rewind devices and filemark
synchronization. These are adapter inputs, not universal constants: read size,
write size and block mode must agree with the actual drive/driver. A successful
open does not establish writable media or a known position.

## Preflight and authority

The proposed review binds drive inquiry identity, device node's current mapping,
loaded volume identity, write-protect state, block/density configuration, archive
selection, staged hashes and the requested append/new-volume mode. The displayed
barcode is corroborating inventory data, not a sufficient on-media identity.
Revalidate after every load, reset, error or operator intervention.

Only an explicit new-volume operation may claim an empty designated test or
production cartridge. A nonempty/unrecognized volume requires a separate
operator decision outside the initial adapter; never issue erase/format to make
preflight pass. Append is allowed only after reading a valid terminal record and
establishing the exact append position. A local stale position counter alone is
insufficient. The drive needs exclusive ownership for the operation; conflicting
host access or changed reservations halt the session.

## Proposed tape layout

Use ordinary PAX TAR as the outer transport wherever possible. The encoded TAR
payloads inside it retain their original bytes and SHA-256 identities. Wrapping
an encoded file does not recompress it or make compression estimates dependable.

| Tape file | Proposed contents | Recovery purpose |
|---|---|---|
| Bootstrap | Bounded volume record, set/sequence identity, human README, format text and independent extraction instructions | Identify medium and prerequisites before scanning payloads |
| Package group | Ordinary archive-set directory with catalogue, seals, reader, selected payloads, receipts/manifests/sidecars and required directory metadata | Extract with a standard TAR reader, then verify/restore with the sealed ordinary helper |
| Following groups | Additional complete independently described groups | Retrieve later groups even if the working database is lost |
| Terminal record | Ordered group identities, tape-file positions, hashes, completion state and next-volume relationship where known | Distinguish completed volume from an interrupted tail |

Record tape-file positions as evidence, not random-access offsets. The bootstrap
need not predict the future terminal digest; a hash relationship can be completed
only by later append-only records. A future format proposal must fix canonical
encoding, length limits, record ordering, checksums and unknown-feature behavior
before a writer exists. Repeat essential recovery material on every cartridge;
no cartridge's only catalogue may live on a different missing cartridge.

The initial writer keeps each transport group within one cartridge. If an
artifact cannot fit conservatively, planning refuses it or the operator builds
smaller logical packages while the source is available. This is not arbitrary
file fragmentation. Directory-metadata copies count on every volume that needs
them, as in current media allocation.

## Spanning extension

Cross-volume artifact splitting is a second explicitly required feature. It must
have a standalone reassembler before a writer is accepted. Each segment record
binds set, volume and artifact identity; segment number; exact offset/length;
segment hash; total artifact length/hash; and predecessor relationship. Reassembly
requires exact coverage with no holes, overlap, duplicate ordinals or conflicting
segments. An interrupted last segment never establishes a complete artifact.

Do not feed truncated compressed segments directly to a TAR extractor and call
the result a partial restore. Reassemble and verify the original encoded object
into a new disk path, then run the ordinary reader. A stream-to-decoder variant
needs its own bounded-spool, authenticated-coverage and publication design.
Missing volumes must produce a precise list of unrecoverable artifacts and
retain independently recoverable complete groups; they cannot become a generic
success or silent omission.

## State and interruption model

| State | Required evidence | Allowed transition |
|---|---|---|
| Unbound | No trusted drive/medium pairing | Read-only discovery and explicit selection |
| Identified | Stable drive and on-media identity | Read position/configuration and preflight |
| Ready | Bound approval, exclusive drive, measured staged inputs | Begin one append-only group |
| Writing | Current group, acknowledged byte range and last verified boundary | Finish group or enter uncertain state |
| Group committed | Full group readback/hash and completed filemark boundary | Next group, planned media change or terminal record |
| Needs medium | Confirmed complete boundary and expected next volume | Manual/library load followed by identity recheck |
| Uncertain | Short write, early/late EOM, reset, timeout, cancellation or lost position | Read-only diagnosis; no automatic append/rewind/rewrite |
| Volume closed | Terminal record and required synchronization completed | Separate unload/reload verification event |

The write call's byte count, drive buffers, filemark result and readback are
separate observations. Define how each qualified driver reports early warning
and end-of-medium; never assume that a failed write wrote zero bytes. Preserve
the staged original and operation journal. After process death or cancellation,
re-read identity and the last proven boundary before any continuation. A buffer
can absorb temporary stalls, but cannot cure a sustained slower source.

## Library/robotics extension

The first library adapter follows the working manual-change protocol. It must
inventory explicit library slots and drives, bind barcodes to on-media volume
records and acquire drive/robot ownership. A move request binds source slot,
destination drive and expected barcode; completion requires fresh inventory and
loaded-medium identity. Never infer success merely from a process exit code.

Door opening, stale slot inventory, empty/occupied destinations, duplicate or
missing barcodes, a busy drive, operator intervention and a partial move all
invalidate the planned move. Do not automatically load a cleaning cartridge,
export a cartridge, change storage policies or retry an ambiguous robot command.
Keep cancelled/uncertain custody visible until a fresh inventory resolves it.
Command wrappers use explicit argument lists and the same timeout/output rules
as other optional tools. Library mechanisms remain unsupported until actual
hardware exercises cover these cases.

## Acceptance before implementation support

A deterministic device model must inject short reads/writes, write-protection,
EOM at every boundary, filemark errors, reset/lost position, wrong volumes,
duplicate segments, missing groups and cancellation. Independent fixtures must
check recovery without the source/workspace and refuse reordered or contradictory
records. Model passes qualify state logic only.

Native qualification then records OS/kernel, driver, HBA, drive model/firmware,
block modes, media generation/barcode, library inventory and exact tool versions.
Use designated disposable media. Exercise real capacity exhaustion, interruption,
finalization, unload/reload and, where available, a different compatible drive.
Retain actual command/sense evidence and restored hashes. Run the independent
reader on another installation with the catalogue database absent. Only then
may the implementation claim its named hardware scope; no such pass exists in
2.1's design deliverable.
