# 09 — Raw tape, spanning and library control: design contract

Status: **2.3 implementation in progress; standalone bounded transport reader
implemented, native device qualification remains separate**. The on-media
`ArchivistTransport*/1` records below describe ordinary TAR tape files. A
file-backed writer and image model exercise this format without implying
physical drive qualification. Mounted LTFS in spec 08 remains a separate implemented path.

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
only by later append-only records. The implemented version-1 record rules are
fixed below; unknown required features fail closed. Repeat essential recovery
material in every independent group on every cartridge;
no cartridge's only catalogue may live on a different missing cartridge.

The initial writer keeps each transport group within one cartridge. If an
artifact cannot fit conservatively, planning refuses it or the operator builds
smaller logical packages while the source is available. This is not arbitrary
file fragmentation. Directory-metadata copies count on every volume that needs
them. Charge each actual repeated recovery kit, group JSON, outer TAR headers,
512-byte object padding, 10240-byte TAR record rounding, bootstrap and terminal
files, adapter-specific filemark overhead and explicit reserve. The mounted
filesystem allocator's once-per-medium kit cost is not a raw-transport budget.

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
| Writing | Current group, acknowledged bytes and last completed filemark boundary | Finish group or enter uncertain state |
| Written | All planned group bytes acknowledged | Synchronize a filemark; not yet readback verified |
| Synchronized | Filemark and buffer-flush acknowledgement | Next group or terminal record during the sequential write pass |
| Needs medium | Confirmed complete boundary and expected next volume | Manual/library load followed by identity recheck |
| Uncertain | Short write, early/late EOM, reset, timeout, cancellation or lost position | Read-only diagnosis; no automatic append/rewind/rewrite |
| Volume closed | Terminal record and required synchronization completed | Separate sequential readback pass |
| Readback verified | Bootstrap, ordered groups, object bytes and terminal digests read back | Optional independent unload/reload verification |
| Unload/reload verified | A distinct observed medium reload and successful readback | Record the exact drive/media/host evidence |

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


## Version-1 transport record contract

`source/transport_reader.py` is independently executable as `READ_TAPE.py` on
Python 3.8 or later. It imports no Archivist code and never executes an on-media
helper. After extracting a complete group, use its ordinary sealed `RESTORE.py`
to verify encoded payloads and restore files. Hashes detect inconsistent bytes;
they do not authenticate the creator of an untrusted tape.

Every tape file is an uncompressed ordinary PAX TAR. Bootstrap contains
`VOLUME.json` first, followed by a hash-listed README.txt and READ_TAPE.py; each
group contains `GROUP.json` first, followed by sorted
`archive/<object>` files; terminal contains exactly `TERMINAL.json`. Only regular
files are permitted in the outer TAR. Application-owned member names are ASCII
and fit the USTAR name field; original filenames remain in encoded payloads.
Local PAX `size` supports large artifacts; other PAX extensions, links, devices,
sparse representations and unexpected headers are rejected. Two zero end
blocks and zero-only remainder padding are required; concatenated hidden TARs
are rejected. Ordinary TAR readers can extract the group without this reader.

Records are canonical ASCII JSON with sorted keys, compact separators, no
nonfinite/floating numbers and no duplicate keys. A record is at most 16 MiB;
a group has at most 4096 objects; a volume has fewer than 100000 groups; each
object is at most 256 TiB. Every record carries `required_features: []`; a
nonempty or absent feature list is unsupported by the version-1 reader.

| Record | Required binding |
|---|---|
| `ArchivistTransportVolume/1` | 32-character hexadecimal set and volume identities; positive volume sequence; ordered unique group IDs |
| `ArchivistTransportGroup/1` | Ordered unique object paths, exact lengths and SHA-256; `group_id` is SHA-256 of canonical record excluding `group_id` |
| `ArchivistTransportTerminal/1` | Volume/set/sequence; bootstrap tape-file SHA-256; ordered group IDs, tape-file positions, lengths and full TAR SHA-256; `state: COMPLETE` |

A group must include ARCHIVE.json, SHA256SUMS, RESTORE.py and README.txt, all
package receipts/manifests/payloads/sidecars and the selected directory metadata.
The transport reader checks every object's digest and complete outer framing.
The ordinary archive reader establishes decoded-member and preservation
semantics separately. No complete terminal means an incomplete volume even
when earlier fully verified groups remain independently recoverable.

### File-backed device model

A new image directory contains `DEVICE.json` (`ArchivistTapeImage/1`) and `tape/`.
Tape files are `000000.tar`, `000001.tar`, and so on. A synchronized modeled
filemark is an exclusive `NNNNNN.mark.json` with format
`ArchivistTapeFilemark/1`, volume ID, position, length and SHA-256. A TAR without
its complete filemark is an uncertain tail. Image directories never stand in
for native devices; no path is guessed to be a drive. The reader uses an
explicit expected volume ID when supplied and refuses replacement output.

Software readback, native virtual tape, physical cartridge readback and an
independent unload/reload remain separate evidence levels. An interrupted image
is inspected read-only; the version-1 model never appends or truncates an
existing image to recover capacity.
