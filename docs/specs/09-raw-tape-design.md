# 09 — Raw tape, spanning and library control: design contract

Status: **2.3 transport implemented; experimental Linux adapter; physical
device qualification remains separate**. The on-media
`ArchivistTransport*/1` records below describe ordinary TAR tape files. A
file-backed writer and image model exercise this format without implying
physical drive qualification. Mounted LTFS in spec 08 remains a separate implemented path.

## Goals and first implementation boundary

Preserve the existing independently recoverable payloads and receipts while
transporting them across explicitly selected sequential cartridges. A recovery
operator must be able to inventory a cartridge and retrieve complete archive
sets without the original application database. Keep compression, package
planning, source reading and tape control separable.

The first implementation writes already built, content-verified disk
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

The review binds drive inquiry identity, device node's current mapping,
loaded volume identity, write-protect state, block/density configuration, archive
selection, staged hashes and the requested new-volume mode. The displayed
barcode is corroborating inventory data, not a sufficient on-media identity.
Revalidate after every load, reset, error or operator intervention.

Only an explicit new-volume operation may claim an empty designated test or
production cartridge. A nonempty/unrecognized volume requires a separate
operator decision outside the initial adapter; never issue erase/format to make
preflight pass. The version-1 adapter has no append operation. A future append
extension must read a valid terminal record and establish the exact append
position; a local stale position counter alone is insufficient. The drive needs
exclusive ownership for the operation; conflicting
host access or changed reservations halt the session.

## Tape layout

Use ordinary PAX TAR as the outer transport wherever possible. The encoded TAR
payloads inside it retain their original bytes and SHA-256 identities. Wrapping
an encoded file does not recompress it or make compression estimates dependable.

| Tape file | Contents | Recovery purpose |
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
`VOLUME.json` first, followed by hash-listed `README.txt`, `READ_NATIVE_TAPE.py`
and `READ_TAPE.py`; each
group contains `GROUP.json` first, followed by sorted
`archive/<object>` files; terminal contains exactly `TERMINAL.json`. Only regular
files are permitted in the outer TAR. Package paths retain source anchor names,
including spaces and Unicode, and PAR2 volume names contain `+`. Original payload
member paths remain inside their encoded package. Outer paths must be relative
UTF-8, at most 32768 encoded bytes and 255 encoded bytes per component. Empty,
dot and dot-dot components, absolute paths, backslashes, control characters,
Windows reserved characters/device names and trailing dots/spaces are refused.
Names are retained exactly rather than Unicode-normalized. These format bounds
do not promise that every destination filesystem accepts every bounded name.

Only local PAX `path` and `size` fields are accepted, for Unicode/long outer names
and large artifacts respectively. Record lengths count bytes, including the
trailing newline; a local header body is at most 33792 bytes. Duplicate fields,
invalid UTF-8, consecutive or dangling local headers, global headers, other PAX
extensions, links, devices, sparse representations and unexpected headers are
rejected. The effective PAX path receives the same relative-path checks before
extraction. Two zero end blocks and zero-only remainder padding are required;
concatenated hidden TARs are rejected. Each emitted tape file is padded to a
10240-byte TAR record boundary. Capacity accounting includes the complete
emitted local header, its padding and the ordinary member header; native capture
uses the same tape-file length boundary. Ordinary PAX TAR readers can extract
the group without this reader.

These framing choices follow the documented
[PAX UTF-8 and extended-header representation](https://docs.oracle.com/cd/E23823_01/html/816-5165/pax-1.html)
and Python's [PAX writer](https://docs.python.org/3.12/library/tarfile.html).
Portable-name refusal includes the superscript-digit device aliases documented
by [Microsoft](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file).

Records are canonical ASCII JSON with sorted keys, compact separators, no
nonfinite/floating numbers and no duplicate keys. A record is at most 16 MiB;
a group has at most 4096 objects; a volume has fewer than 100000 groups; each
object and each framed tape file is at most 256 TiB. Total medium capacity
and reserve use the application's aggregate byte range. A complete image must also fit the position
limit including the bootstrap and terminal. The writer counts the exact
JSON bytes for both inventories, including feature changes, comma separators
and decimal position widths. When the next complete group would exceed
either record limit or the remaining medium capacity, try the next reviewed
medium. The group count applies per volume. Re-encode the final records and
compare their padded TAR sizes with the running total before approval.

Every record carries an explicit `required_features`
list. Legacy narrow-name groups use `[]`. A group with an outer path outside
`[A-Za-z0-9_./-]` or longer than 100 characters declares
`["portable-object-paths-v1"]`; its volume and terminal declare the union of
their groups' required features. The current reader supports that feature;
unknown, duplicate or missing features are refused. Earlier experimental
readers that supported only `[]` reject these volumes at their bootstrap,
before recovering groups. Every new image carries a compatible independent
reader. A new reader continues to accept existing narrow-name records.

| Record | Required binding |
|---|---|
| `ArchivistTransportVolume/1` | 32-character hexadecimal set and volume identities; positive volume sequence; `record_bytes: 1048576`; ordered unique group IDs |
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
The advisory capacity and reserve in the device marker use the original
integer fields for up to 20 digits. Larger values use `capacity_decimal`
or `reserve_decimal` instead, each a canonical string of decimal bytes.
Those fields are optional for recovery. Both representation choices leave
the transport's numeric parser, file lengths and group identities unchanged.
The desktop exchanges large byte values as decimal strings. Count the actual
encoded marker and all image files against the backing filesystem.
Tape files are `000000.tar`, `000001.tar`, and so on. A synchronized modeled
filemark is an exclusive `NNNNNN.mark.json` with format
`ArchivistTapeFilemark/1`, volume ID, position, length and SHA-256. A TAR without
its complete filemark is an uncertain tail. Image directories never stand in
for native devices; no path is guessed to be a drive. The reader uses an
explicit expected volume ID when supplied and refuses replacement output.
Before extracting any group object, check its identity against that exact
position in the volume bootstrap and require all its reader features there.
Create the output root only when the first group passes those checks and
the reviewed destination still matches. On a gap, report the remaining
ordered suffix as missing. Preserve earlier complete groups.

Software readback, native virtual tape, physical cartridge readback and an
independent unload/reload remain separate evidence levels. An interrupted image
is inspected read-only; the version-1 model never appends or truncates an
existing image to recover capacity.

### Experimental Linux adapter and standalone native capture

`source/linux_tape.py` is also distributed as `READ_NATIVE_TAPE.py`. It has no
Archivist imports. It can inspect an explicitly selected `/dev/nstN` or capture
its tape-file boundaries into a NEW file-backed image for `READ_TAPE.py`.
Application write/capture operations in `source/native_transport.py` expose the
same adapter through CLI and HTTP, with reviewed approvals and journal evidence.

The implemented host ABI is Linux little-endian x86-64 or AArch64. The node must
be the real mode-0 non-rewinding character device and agree with st sysfs. The
adapter compares the observed drive serial and MAM cartridge serial with the
operator's explicit selection. It requires a known position, no recorded reset
position loss, one observed partition, variable-block mode, and block limits
compatible with 1 MiB records and the final 512-byte-aligned short record.
These are observed capabilities; a nominal LTO generation does not bypass them.
The active partition must be zero. The selected mode must be defined, and sysfs
must expose known synchronous BSD options: asynchronous writes, SysV close
movement, immediate rewind and immediate filemarks are refused. Write-time
block-size and density defaults may not change the observed configuration;
automatic compression defaults must be disabled externally. These observations
are bound to the session and approval. The adapter never changes them itself.

Writing additionally requires ordinary rewritable media, no write protection,
hardware encryption observed disabled and explicit new-empty-medium intent.
The application requires a completed content-verification event for the selected
transport image. After a new review it opens the device, takes a non-preemptive
SCSI reservation and door lock, rechecks identity, and establishes logical EOD with `MTEOM`. A bounded SCSI
READ POSITION long-form response must report exact zero logical objects and
filemarks in partition zero at BOP. Only that empty proof permits a verified
`MTREW` back to BOT. The movement occurs after approval, never during read-only
preflight. A filemark itself counts as an object. A nonzero/unknown position,
failed movement, unknown attribute or changed selection stops the operation
without automatic rewind. Linux st can return EIO for a blank read at BOT, so
neither that error nor a zero-length read is accepted as proof of emptiness.
The adapter never changes partitions, density, encryption or drive modes to make
a check pass. It never erases, formats, appends, unloads or commands a robot.

Every native record is one `write()` call. A positive short result, error,
cancellation or failed filemark makes the tail uncertain; there is no write
retry or automatic rewind. Synchronous `MTWEOF` closes each tape file. Only a
fully closed volume is rewound for a separate sequential pass checking all TAR
lengths and SHA-256 digests, boundaries and final EOD against the staged image.
Successful readback proves that session's bytes; it does not qualify media
retention, capacity exhaustion, reload, power-loss recovery or another drive.

Linux st may flush buffers and write a filemark when a write descriptor closes,
including after an error. Cleanup cannot promise that physical close is inert;
an uncertain close never becomes a verified group or successful volume. SCSI
reservation and door lock reduce conflicting access but do not qualify arbitrary
multi-initiator hosts or library custody. Kernel device calls can outlast a
cancellation request; cancellation is checked between calls, not claimed to
abort an in-flight kernel operation. `MTIOCGET` consumes the recovered-error
counter; the observation records that effect. No TapeAlert or key-bearing page
is requested.

Native capture is a separate operation with explicit byte budget, expected
serials, optional expected recorded volume ID and optional requested rewind.
It reserves and reads the tape, preserving complete filemarks and incomplete
tails in a new image. It never writes tape payloads. From 2.4.1, capture opens
the device read-only, including reservation and explicitly requested movement
controls. Only an explicit write session opens a writable descriptor; inspection
alone cannot reserve or move the tape. Payload and filemark boundaries
independently require write intent, bound identity and owned active state. There
is no writable fallback after a denied read-only open. Linux st's `CAP_SYS_RAWIO`
requirement for SG_IO remains; this adapter's command allowlist is not an
operating-system sandbox for arbitrary privileged passthrough code.
A full transport check follows capture in the
application; decoded archive verification remains the subsequent
`transport-read`/`RESTORE.py` step. Standalone capture exits 2 for an incomplete
image, 1 for an error, 0 for a completed capture or successful inspection.

Primary implementation references reviewed 2026-12-03:

- [Linux st driver semantics](https://docs.kernel.org/scsi/st.html): block modes,
  filemarks, close behavior, early EOM, unknown position and reset handling.
- [IBM LTO SCSI Reference, GA32-0928-06, 30 April 2024](https://www.ibm.com/support/pages/system/files/inline-files/%5BAPPROVED%5D%20LTO%20SCSI%20Reference%20GA32-0928-06.pdf):
  INQUIRY, READ ATTRIBUTE, partition list, block limits and Data Encryption
  Status. SPIN protocol 20h/page 0020h uses byte 5 for encryption mode and byte 6
  for decryption mode; the neighboring key-control page has a different layout.
- [SG_IO interface documentation](https://sg.danny.cz/sg/sg_io.html): bounded
  command/data/sense ABI. Position changes use st ioctls rather than direct SCSI
  movement commands, keeping the kernel's position accounting involved.

Blank-medium and driver-mode corrections also use the pinned
[Linux v6.18 st source](https://github.com/torvalds/linux/blob/v6.18/drivers/scsi/st.c)
(`read_tape`, `st_read`, `st_write`, `st_int_ioctl`, `MTIOCGET` and sysfs options)
and [IBM LTO SCSI Reference GA32-0928-07, 3 June 2025](https://www.ibm.com/support/pages/system/files/inline-files/%5BAPPROVED%5D%20LTO%20SCSI%20Reference%20GA32-0928-07%20%28EXTERNAL%29.pdf)
section 5.2.22.3. EOP is the physical early-warning/end-of-partition region;
it is not the logical EOD proof. Linux st SG_IO commands require the host's
`CAP_SYS_RAWIO` permission. Archivist does not elevate privileges or change that
permission; a normal tape-device group grant alone may be insufficient.

For native writing, consult all completed transport verifications in the
workspace. An earlier exact match of volume ID, bootstrap and terminal
digests remains valid after unrelated work. Recheck the image itself.

The native capture budget covers the whole stream. Its upper bound is the
bootstrap inventory limit plus two control files, multiplied by the per-file
limit. Check every record against both the aggregate budget and the 256 TiB
file limit before appending. A known destination file limit must accommodate
the largest possible file within the review. Charge bounded filemark and
control sidecars in addition to the operator's maximum tape bytes. The bootstrap's maximum group count and
10240-byte TAR record floor bound file-count amplification. A short or
misaligned completed tape file is retained without a filemark claim. Standalone
capture applies the same budget before creating its output, and the application
binds the reviewed output filesystem identity in addition to its parent identity.
