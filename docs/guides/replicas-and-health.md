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

## Reverify after reconnecting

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
