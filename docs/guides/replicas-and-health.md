# Replica verification and device observations

A completed copy is an immediate content readback. Later checks are distinct
observations and retain the original replica receipt. They do not rewrite
history or automatically grant a new destination write permission.

## Register a visible medium identity

```sh
python3 archivist.py --workspace ./evidence dest /media/cold-disk --label "Offsite copy A" --media-id DISK-A
python3 archivist.py --workspace ./evidence copy ./staging/archive-set --destination DESTINATION_ID
python3 archivist.py --workspace ./evidence list replicas
```

`DESTINATION_ID` and `REPLICA_ID` below are returned IDs. A chosen media identifier
may be a disk label or cartridge barcode. It is recorded alongside the medium
marker's identity; a label alone does not authenticate a cartridge. A changed
marker, copy receipt or catalogue is an error, not a prompt to bless new bytes.

## If a copy does not fit

A copy review checks two different limits. Free space includes the effects of
the destination reserve, outstanding writes and staging claims in the same
pool. The optional destination budget tracks the registered archive area
and reserve. A large disk can still have a small configured budget. When
both are short, resolve both. The shortages overlap, so do not add them.

The CLI and desktop show the space still needed after crediting checked
partial objects. In the JSON error, compare `observed_shortfall_bytes`
and `configured_shortfall_bytes`. The latter includes any existing budget
overrun. `capacity_breakdown` separates remaining payload, reader and
catalogue costs, allowances and validated credits. Keep interrupted data
until the retry checks it. Refresh the review after changing media or
changing a selection.

A smaller selection can have its own recovery kit and dependencies.
Review the required directory metadata and keep a record of every
package still outstanding. A successful subset alone cannot establish
that the entire plan is recoverable.

## When two disks share one drive bay

If you register a different disk at the same path and later reconnect the
first one, register it again and review the proposed copy or staging build.
An approval from the previous attachment will be refused. Copy approval
also expires after changes to the configured capacity, reserve, effective
file limit or selected input directory. A fresh review
can reuse matching objects in a partial copy and recheck an existing
replica at the same target. A changed marker or different contents still
require investigation.

Use a separate, mounted disk with room for the selected set and its
recovery kit. The two transfers have separate reviews and readbacks.

1. Open **Copy → Stored copies**. Find the first disk's checked set and
   choose **Copy from here…**. If the mount changed, browse to the current
   directory containing `ARCHIVE.json`. Choose or register the intermediate
   disk. Check **From**, **To** and the additional space in the review.
2. Confirm the copy. Wait for successful readback and completion of the
   operation. Safely eject the first disk using the host procedure. If
   the target uses LTFS, follow its separate finalization procedure.
3. Insert the new disk and register it, even if the path is the same.
   On the **intermediate** row choose **Copy from here…** and choose the
   new destination. Confirm the new review. Keep the intermediate copy
   and the originals through independent verification and recovery.

To use the same operation in a terminal, use the actual paths and IDs from
`list replicas` and `list destinations`. Each input path belongs to the
corresponding replica ID. Run the second command after changing media.

```sh
python3 archivist.py --workspace ./evidence copy FIRST_SET --source-replica FIRST_REPLICA_ID --destination INTERMEDIATE_DEST_ID
python3 archivist.py --workspace ./evidence copy INTERMEDIATE_SET --source-replica INTERMEDIATE_REPLICA_ID --destination NEW_DEST_ID
```

The application checks the source marker, original receipt and sealed
catalogue each time. If a recent check failed, open **History** and
investigate before running **Verify copy…** again. A later success is
a new event. The original receipt stays unchanged. Check the physical
locations yourself. Distinct registrations can share a physical device.

A copy of a subset still contains only that subset. This procedure does
not automatically cycle smaller buffers or reclaim any storage. In a
single multi-target batch each previously accepted target must be
available for fresh readback on retry.

## Reverify after reconnecting

An earlier receipt may report readable contents with degraded PAR2 protection
or omit the protection result. Keep staging. **Verify copy** can establish a
new result without rewriting that receipt. Explicit **Recover** stays available
for salvage. New exclusive LTFS copies also keep the initial check in History
since their immutable pre-commit receipt omits this result.

```sh
python3 archivist.py --workspace ./evidence verify-replica REPLICA_ID --kind after_remount --note "Operator unmounted, disconnected and reconnected this disk"
python3 archivist.py --workspace ./evidence replica-history REPLICA_ID
```

If the mount path changed, supply `--path` pointing to the actual replica-set
directory inside the medium's Archivist data directory, not just its mount root.
The review compares the current marker, immutable receipt and catalogue with the
recorded copy and retains old/new root identities. It asks for current approval;
`--yes` accepts that reviewed readback in a noninteractive workflow.

`readback`, `after_remount` and `independent_readback` are event contexts. The
latter labels are operator-declared; neither a note nor a different filesystem
path proves a physical reload or different tape drive. Record the actual
mount/drive/cartridge commands separately when making a hardware claim. History
pages include failed/cancelled operation evidence rather than erasing it behind
the most recent successful event. Verification does not silently rebind future
write operations to a relocated destination.

## Explicit device observations

`doctor` checks optional tool availability without probing devices. A health
query is explicitly directed at one device:

```sh
python3 archivist.py --workspace ./evidence --json health /dev/sdX --tool smartctl
python3 archivist.py --workspace ./evidence --json health /dev/sgX --tool sg_logs --tape
```

Replace the placeholders with the device you intend to query. The tape option
selects tape device statistics, not a media write or TapeAlert read. Only the
current user's available permissions are used. An unavailable tool, denied
access, timeout, malformed response or unsupported version remains a visible
state. Commands can wake a device; no self-test or configuration change is
requested.

The adapter requires smartctl 7.3 or later and restricts command choices. Earlier
smartctl behavior could implicitly read/clear TapeAlert; broad `-a`/`-x` queries
and TapeAlert page 0x2e are deliberately absent. See the
[upstream manual](https://github.com/smartmontools/smartmontools/blob/master/smartmontools/smartctl.8.in)
and [release notes](https://github.com/smartmontools/smartmontools/blob/master/smartmontools/NEWS).

For a POSIX path under `/dev/`, a queued request records the device node
at submission. Archivist checks for changes before the observation and
again before accepting the result. A replacement or a change from a missing
path to a present node stops the query with `HEALTH_CHANGED`. Select the
drive again. This check cannot identify a cartridge, guarantee an open
handle across a swap, or resolve a tool-specific address or Windows
device name. Check the returned drive identity before relying on a report.

Returned evidence includes the exact command, tool version, bounded output,
process return code, any reported identity and interpretation basis. SMART uses
a return bitmask: a reported health warning is distinct from a failed command.
Tape statistics and raw SCSI log text do not become a fabricated overall health
score. A successful query cannot predict future media reliability, establish
physical preservation, or replace archive readback and independent copies.

## Current qualification boundary

Deterministic tool fixtures cover argument construction, status interpretation,
missing tools, malformed responses, timeout and cancellation. These qualify the
adapter logic. Actual drives/firmware/media need separately retained device
observations; the release does not claim every supported command works through
every USB bridge, HBA or operating system. The
[LTFS worksheet](ltfs-qualification.md) records physical tape exercises separately.
