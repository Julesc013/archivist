# Sequential transport and independent archive groups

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
  --output /recovery/transport-A-groups
python3 /recovery/transport-A-groups/GROUP_ID/RESTORE.py \
  /recovery/transport-A-groups/GROUP_ID
python3 /recovery/transport-A-groups/GROUP_ID/RESTORE.py \
  /recovery/transport-A-groups/GROUP_ID --to /recovery/new-files
```

Use the group IDs printed by the reader. Its bootstrap also carries READ_TAPE.py
and plain instructions inside an ordinary TAR tape file. Do not automatically
execute an unknown helper from untrusted media: checksums prove consistency with
the supplied inventory, not who supplied it.

## Interruption and uncertainty

A synchronized group and a completed volume are different observations. A short
write, EOM, failed filemark, cancellation or process death can leave an incomplete
tail. Inspection reports earlier complete groups and missing groups explicitly.
An incomplete image is never silently truncated, overwritten or appended to.
Retain it as evidence and write missing groups to a newly designated destination.
The original staged archives remain the source of truth for retries.

A verified file-backed image establishes modeled readback only. Physical tape,
native device behavior, drive unload/reload and second-drive recovery each need
separate evidence identifying the actual stack. A cartridge's nominal capacity,
barcode or a successful device open does not provide that evidence.
