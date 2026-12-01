# Mounted LTFS qualification worksheet

Physical status: **not performed for this release**. This is an operator-run qualification
procedure for the experimental Linux mounted-LTFS adapter, not an instruction to
format or erase media. Use an explicitly designated test cartridge with an
independent copy of any needed data.

## Software qualification and practical mounted copy

Archivist 2.1 has a distinct native FUSE/file-backend qualification harness using
pinned upstream LTFS plus the explicitly recorded PR612 permission fix and an
owned virtual cartridge. [Fixture reproduction](qualification.md) records the
base/fix commits, header hashes and ordinary-user requirement. This is not a
claim about an unmodified upstream release. Its current outcome is
recorded in [validation](../validation/README.md). That exercise can establish
actual LTFS mount/index/unmount/remount behavior without a drive; it cannot close
this physical worksheet or qualify SCSI/firmware/cartridge performance.

For an already mounted, explicitly selected Linux LTFS destination:

```sh
python3 archivist.py --workspace ./evidence dest /media/tape --kind ltfs --experimental --label "Archive copy A" --media-id BARCODE
python3 archivist.py --workspace ./evidence copy ./staging/archive-set --destination DESTINATION_ID
```

Registration does not format or erase a cartridge. Read the returned mount,
capacity/reserve and file-limit review. In planning media JSON, use `"kind":"ltfs"`
so ownership and commit protocol bytes are included. After building, allocate
against the actual archive bundle, including any measured PAR2 sidecars.

The adapter uses exclusive file creation, durable ownership claims and checked
append-only retries. `COMMIT.json` is written last and binds the copied catalogue,
seal, marker and replica receipt; an independent reader refuses an incomplete
copy. A failure between empty-object creation and its ownership claim deliberately
requires operator resolution. Do not delete markers, truncate objects or edit
seals to force a retry. The sealed helper must advertise protocol support;
Archivist does not silently replace an older helper.

After the vendor's finalization/unmount/reload procedure, `verify-replica` can
record a separate readback event with media identity and operator context.
Its `after_remount` label is not independent proof of a physical reload.

## Physical evidence to record

Record OS/kernel, filesystem/driver/vendor version, drive model/firmware/interface,
cartridge type and barcode/serial, library path if relevant, and mount options.
Record the nominal capacity separately from observed mounted free space and
explicit reserve. Never claim vendor “compressed capacity” for already encoded
payloads.

## Required exercises

- Verify mount detection distinguishes actual LTFS from a normal directory and
  records the mounted source identity.
- Register the mounted test destination with explicit experimental opt-in.
- Use small none/gzip/zstd sets, empty directories, non-ASCII representable names,
  mixed packages and files large enough to exercise actual streaming.
- Compare preflight occupancy, written file lengths, observed free space and the
  driver-reported end state; explain any reserve or allocation difference.
- Exercise interrupted copy, retry, conflicting partials and no-replace failure
  without damaging unrelated media content.
- Perform the vendor-supported index/finalization procedure, unmount and unload;
  remount/reload and verify the set and restored contents from the cartridge.
- Where an independent second compatible drive exists, repeat readability there
  and record it as a distinct observation.
- Record cancellation latency, stalls, errors and actual throughput with source,
  encoder and destination phases separated. Do not infer a universal write block
  size or index-reserve percentage from a single setup.

The application cannot certify that `sync` or a successful file read proves a
physically durable tape/index. Retain vendor commands/logs and actual readback
results. Until this procedure succeeds for the declared environment, keep the
adapter experimental. Raw tape filemarks, spanning and robotics are separate
contracts and are not exercised by an LTFS directory copy.

Primary format reference: https://www.snia.org/sites/default/files/2025-03/SNIA-LTFS-Format-v2.5-Technical-Position.pdf

