# Correct an empty destination registered with the wrong kind

Before 2.4, registering a mounted LTFS directory with the default disk kind could
write an ownership marker and then make the later copy advice impossible to
follow. New registration checks refuse that mismatch before writing the marker.

For a known empty registration from an older version, use the reviewed correction:

```sh
python3 archivist.py --workspace /path/to/evidence dest-repair --destination DESTINATION_ID --experimental
```

The review identifies the exact path and medium. Confirm only when that is the
intended mounted LTFS cartridge. `--yes` provides the same deliberate reviewed
execution for scripts; durable `jobs submit destination_repair` uses the same
preflight and approval contract.

Correction changes the local recording-kind/attachment records. It preserves the
existing marker bytes and identity, creates no payload, and formats or erases
nothing. It refuses any directory containing other objects or any medium with
recorded replica, artifact or staging references, including historical/offline
records. It is not a general relabel/import operation for populated archives.

If interrupted, inspect the destination's current kind and attachment history.
The catalogue transition commits atomically: either the old disk registration
remains, or the new LTFS registration is present. An already corrected medium
does not need another correction. A stale approval or newly arrived file refuses
and retains existing bytes. Do not edit or delete ownership markers manually.

The mounted-LTFS adapter remains experimental and Linux-only. These catalogue
recovery checks do not qualify a cartridge, drive, controller or physical index
durability.
