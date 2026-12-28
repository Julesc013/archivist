# Sequential transport and independent archive groups

In Stage or Copy, expand **Transport images and experimental tape operations**.
For ordinary directories, use **Choose destination** in Copy. A mounted LTFS
volume uses the separate experimental adapter in disk registration.

The 2.3 transport workflow takes content-verified staged archive sets and forms
independent groups. Each group contains a payload package, its required directory
metadata, receipts, manifests, sidecars and its own ordinary recovery kit. The
encoded payload bytes and sealed original recovery helper are preserved.

The file-backed adapter is executable on supported hosts. It models separate
TAR tape files and synchronous filemark boundaries. It is useful for a complete
recovery rehearsal, capacity review and fault testing; it is not a physical
tape drive. Native recording is a distinct operation and qualification boundary.

## Prepare explicit image destinations

Build and verify ordinary archive sets first. `media.json` is an explicit list
of NEW image directories, native byte budgets and reserves:

```json
[
  {"id": "A", "path": "/staging/transport-A", "capacity": 6000000000000, "reserve": 100000000000},
  {"id": "B", "path": "/other-staging/transport-B", "capacity": 2500000000000, "reserve": 50000000000}
]
```

These are examples of operator-chosen budgets, not claims about available space
or LTFS overhead. The parent directories must exist. Their actual identity,
read-only state, known file-size limits and aggregate observed free space are
checked. Paths cannot overlap sources, staged inputs or the workspace.

```sh
python3 archivist.py --workspace /work/catalogue transport-plan \
  --bundle /staging/build-A --bundle /staging/build-B --media media.json
python3 archivist.py --workspace /work/catalogue transport-write \
  --bundle /staging/build-A --bundle /staging/build-B --media media.json --yes
```

Plan performs full staged-content verification. Write repeats the fresh review,
binds its approval, creates new images exclusively, streams each object while
checking its recorded length/hash, closes the volume with a terminal inventory,
then performs a separate sequential readback pass. Staging is retained.

Capacity uses exact emitted TAR framing, a recovery kit for every actual group,
bootstrap instructions/reader and terminal records. Packing is first-fit
decreasing; it does not promise a mathematical optimum. A group never crosses
a volume. A group that cannot fit requires a larger compatible volume or smaller
logical packages built from available sources. No software or drive compression
prediction increases the native byte allowance.

Source anchor names containing spaces or Unicode and PAR2 volume names containing
`+` are preserved in the transport groups. Unicode and long outer paths use
bounded PAX headers, whose bytes are included in the review. Paths that violate
the portable relative-path rules are refused before image creation. Images that
need the extended names declare `portable-object-paths-v1` and carry the matching
standalone reader; earlier experimental readers that do not support the feature
refuse their bootstrap. Use the reader supplied with the reviewed image or a
compatible trusted copy. A destination's own name and path limits can still
prevent extraction, leaving the original image intact.

## Inspect and recover

```sh
python3 archivist.py --workspace /work/catalogue transport-inspect /staging/transport-A
python3 archivist.py --workspace /work/catalogue transport-read /staging/transport-A \
  --output /recovery/transport-A-groups --yes
```

`transport-read` extracts complete groups into a new directory and verifies
ordinary archive contents through the trusted application reader. Each recovered
group is then a normal archive set for the existing Recover workflow.

For a clean-room check without Archivist or its database:

```sh
python3 /staging/transport-A/READ_TAPE.py /staging/transport-A \
  --output /recovery/transport-A-groups --yes
python3 /recovery/transport-A-groups/GROUP_ID/RESTORE.py \
  /recovery/transport-A-groups/GROUP_ID --scratch /local/recovery-scratch --yes
python3 /recovery/transport-A-groups/GROUP_ID/RESTORE.py \
  /recovery/transport-A-groups/GROUP_ID --to /recovery/new-files \
  --scratch /local/recovery-scratch --yes
```

These examples apply to readers shipped with 2.4.1. `READ_TAPE.py --output`
requires explicit approval of the new extraction location; inspection without
`--output` stays read-only. For `RESTORE.py`, select an
existing ordinary local scratch directory disjoint from both the group and new
restore output; verification also writes temporary indexes there. `--yes`
explicitly approves the selected scratch/output locations for that operation.
Omit it for interactive review. Older groups retain their sealed reader's
original interface: inspect its `--help` and never edit the helper to add flags.

Use the group IDs printed by the reader. Its bootstrap also carries READ_TAPE.py
and plain instructions inside an ordinary TAR tape file. Do not automatically
execute an unknown helper from untrusted media: checksums prove consistency with
the supplied inventory, not who supplied it.

## Interruption and uncertainty

A synchronized group and a completed volume are different observations. A short
write, EOM, failed filemark, cancellation or process death can leave an incomplete
tail. Inspection reports earlier complete groups and missing groups explicitly.
The image reader checks the volume header, expected group identity at each
position and support for its required features before extracting that group.
A missing or unexpected first group leaves the requested output path unused.
After a valid group, a mismatch stops recovery at that position. Keep earlier
verified groups. A failure while copying the current group can leave an
incomplete working directory. Use only the verified group IDs in the report.
An incomplete image is never silently truncated, overwritten or appended to.
Retain it as evidence and write missing groups to a newly designated destination.
The original staged archives remain the source of truth for retries.

A verified file-backed image establishes modeled readback only. Physical tape,
native device behavior, drive unload/reload and second-drive recovery each need
separate evidence identifying the actual stack. A cartridge's nominal capacity,
barcode or a successful device open does not provide that evidence.

## Experimental native Linux tape

The native adapter is implemented for Linux little-endian x86-64/AArch64 with
the st driver. Software models and the host's compiled ioctl ABI are tested;
physical drive qualification is not inferred from those tests. Mounted LTFS
continues to use the existing filesystem copy workflow. This raw-tape path
requires a single-partition tape and does not accept LTFS-formatted media.

Start with a content-verified transport image created above. The native writer
streams its exact TAR bytes, so keeping both the ordinary staged archive and
the transport image requires additional staging space. Image preflight measures
that space. This first writer does not silently delete either copy or avoid the
image allocation by streaming a changing source.

Inspect the explicitly selected non-rewinding device:

```sh
python3 archivist.py --workspace /work/catalogue tape-inspect /dev/nst0
```

Read the drive serial, cartridge serial, block limits, partition inventory,
position and blockers returned by inspection. Device access comes from the
host's normal tape permissions, and Linux st SG_IO observations additionally
require `CAP_SYS_RAWIO` under the host's existing security policy. A tape-device
group grant alone can be insufficient. The adapter does not alter permissions
or run privileged setup tools. Inspection queries do not write tape data, but the
driver status query consumes its recovered-error counter.

The drive must report known BOT, variable-block mode, records of at least 1 MiB,
one active partition zero, ordinary writable media and disabled hardware
encryption. The selected st mode must be defined and synchronous with BSD close
semantics; immediate rewind/filemarks and automatic write-time block, density
or compression changes are refused. A
missing capability is a reason to investigate the named host/drive stack, not
permission for Archivist to format, erase or change settings. Once the selected
cartridge is newly designated empty and the returned serials have been checked:

```sh
python3 archivist.py --workspace /work/catalogue tape-write /staging/transport-A \
  --device /dev/nst0 --expected-drive-serial DRIVE_SERIAL \
  --expected-medium-serial CARTRIDGE_SERIAL --blank-medium --experimental --yes
```

The placeholders are the actual reported serials, not a barcode guessed from
the label. `--blank-medium` declares intent; the adapter separately proves empty
media under its owned device session before writing: position at logical EOD,
require exact zero logical objects and filemarks, then verify rewind to BOT.
These movements occur only after approval. Existing objects and unknown position
are refused with no automatic rewind. A blank-read error does not authorize writing. `--experimental` acknowledges this adapter's qualification boundary;
it does not bypass any identity, capacity, blankness or content check.

The operation synchronizes each filemark, closes the volume, then rewinds for a
separate full sequential readback. It reports the exact observed outcome and
retains staging. After success, use the host's normal controlled unload/load
process to change cartridges manually, inspect the new cartridge, and issue a
new explicit command for the next image. No automatic library moves, erase,
format, append or retry are performed. Tape drives may take time to return from
kernel calls; a cancellation request takes effect at the next safe call boundary.

On EOM, a short write, reset, failed mark or cancellation, retain the staged
image and journal. The adapter does not automatically rewind an uncertain write.
The Jobs retry action refuses native tape operations; inspect the evidence and
device first, then submit a new explicit reviewed operation.
Linux st itself may flush or write a filemark on close; that does not turn the
failed operation into a verified volume. A later explicitly reviewed capture
can recover earlier complete groups without appending to that tail.

### Capture and independent recovery

To perform a fresh read after a deliberate unload/reload, select the observed
serials and explicitly request a rewind if needed:

```sh
python3 archivist.py --workspace /work/catalogue tape-capture /dev/nst0 \
  --expected-drive-serial DRIVE_SERIAL --expected-medium-serial CARTRIDGE_SERIAL \
  --output /recovery/new-tape-image --max-bytes 6000000000000 \
  --rewind --experimental --yes
python3 archivist.py --workspace /work/catalogue transport-read /recovery/new-tape-image \
  --output /recovery/new-tape-groups --yes
```

Choose the byte bound from the reviewed image size and available recovery disk
space; the example is not an estimate of the tape's compression yield. Capture
requires a new directory, keeps tape-file boundaries, checks recorded volume
identity when `--expected-volume` is supplied, and refuses unexpected tails as
complete success. The application then verifies transport framing and hashes.
`transport-read` verifies the decoded ordinary archive contents separately.

In 2.4.1 capture and inspection open the native tape descriptor read-only.
Explicit capture controls can reserve the selected drive, lock its door and
rewind when requested; they cannot issue payload writes or filemarks. Only an
approved write session requests a writable descriptor, and a failed read-only
open has no writable fallback. Reading still advances tape position, and status
queries consume the driver's recovered-error count. The
[platform compatibility guide](compatibility.md#media-scope) explains the Linux
permission and hardware-protection boundaries.

The bootstrap and image carry two independently executable Python 3.8+ helpers.
Without the application or its database:

```sh
python3 READ_NATIVE_TAPE.py /dev/nst0
python3 READ_NATIVE_TAPE.py /dev/nst0 \
  --expected-drive-serial DRIVE_SERIAL --expected-medium-serial CARTRIDGE_SERIAL \
  --output /recovery/new-tape-image --max-bytes 6000000000000 --rewind --yes
python3 READ_TAPE.py /recovery/new-tape-image --output /recovery/new-tape-groups --yes
```

Current helpers review the new output and containing storage before any output
writes. `--yes` explicitly accepts that operation's review; omit it for an
interactive confirmation. These two transport helpers do not need scratch
indexes. A captured group's `RESTORE.py` has its own scratch/output approval as
shown above. Follow older sealed helpers' original interfaces when recovering
historical images; do not replace them to make a newer example fit.

Continue with each group's sealed `RESTORE.py` as above. Keep known copies of
both helpers with the off-tape catalogue as well; if only the cartridge remains,
the bootstrap is an ordinary TAR tape file containing the helpers and human
instructions. An appropriate native tape reader must preserve tape-file and
record boundaries when retrieving it. Neither helper silently executes code
from an untrusted cartridge.

A successful session records native readback without claiming a broad hardware
qualification. Keep the actual drive, media, kernel, HBA, firmware and observed
reload evidence when qualifying your installation. See the bounded protocol
and source references in [spec 09](../specs/09-raw-tape-design.md).
