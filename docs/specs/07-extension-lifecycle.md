# 07 — Extension lifecycle

Status: **implemented in 2.1 within the named scopes**. Current qualification is
recorded separately. Optional extensions share `Application` orchestration,
preflight, progress and failure reporting; they do not create alternative CLI or
browser implementations of safety rules.

## Owned Btrfs snapshots

**SNAP-01.** The first adapter is Linux x86-64 little-endian, kernel 5.7+, Btrfs,
with the required native tools and
permissions already available. It creates a read-only snapshot of one explicit
subvolume in a new owned container on the same filesystem. It MUST NOT format a
filesystem, elevate privileges, infer permission to snapshot another root, or
silently fall back to a live scan. Nested subvolumes and nested mount boundaries
are refused. Btrfs snapshots are not recursive; refusing those boundaries avoids
presenting an incomplete subtree as a frozen complete source.

**SNAP-02.** The ownership record binds workspace collection, source identity,
filesystem UUID, container identity and native snapshot identity, including
read-only state and recorded generation. Creation, reuse, inspection and removal
recheck the relevant identities. A snapshot made writable, edited and refrozen
cannot regain trusted identity merely because its UUID is unchanged. Foreign
container files or changed ownership records block cleanup.

**SNAP-03.** Acquisition through `filesystem_snapshot_id` uses the filesystem
backend on the exact owned snapshot root and records its provenance in the
observation. Creation time is preserved on reuse. Removal is an explicitly
reviewed operation on the owned snapshot, with native evidence retained. It does
not delete the original subvolume. The destructive Linux path pins directory
and snapshot descriptors, rechecks native identities, deletes the exact recorded
subvolume ID through the qualified ioctl ABI and requests filesystem sync before
removing ownership metadata. It does not ask an external pathname command to
delete whichever object happens to occupy a raceable path. Unsupported ABI or
kernel capability refuses creation. Native-header and native-operation evidence
are separate requirements. Read-only state uses the dedicated
`BTRFS_IOC_SUBVOL_GETFLAGS` result; root-item flags in subvolume-info evidence
are a different flag domain and MUST NOT substitute for it. Archive artifacts remain recoverable after
the source, snapshot, workspace and application installation are absent.

**SNAP-04.** The consistency claim is one filesystem subvolume at its snapshot
point. It is not application consistency, a transaction spanning independent
roots, a recursive snapshot of nested subvolumes or an independent backup copy.
The snapshot shares underlying storage; the archive needs its own verified copy.
See the [Btrfs subvolume documentation](https://btrfs.readthedocs.io/en/latest/btrfs-subvolume.html).

## Device observations

**HEALTH-01.** `doctor` probes tool availability/version only. It MUST NOT discover
or query storage devices as a side effect. `drive_health` requires one explicit
device and accepts only the implemented `smartctl` or `sg_logs` operation. Tool
arguments are not arbitrary user-supplied shell fragments.

**HEALTH-02.** Require `smartctl` 7.3 or later. The disk query uses information and
health status; the tape query uses information and tape device statistics.
`sg_logs` uses read-only open and the specific supported page. TapeAlert page
0x2e, broad all-log queries, tests, resets, cache/configuration changes and media
writes are outside the adapter. A read command may still wake a device. The
[smartctl manual](https://github.com/smartmontools/smartmontools/blob/master/smartmontools/smartctl.8.in)
describes TapeAlert clearing behavior; absence of user-data writes alone is not
sufficient to call every possible query non-mutating.

**HEALTH-03.** Preserve bounded stdout/stderr, command, return code, tool version,
observed identity and interpretation basis. Interpret smartctl's return bitmask;
command failure is distinct from a reported health warning. Unsupported, absent,
permission-denied, timeout, malformed JSON and truncated output remain visible.
Raw tape-statistics text does not become an invented aggregate health score or
reliability prediction. Propagate pause and cancellation through both the
version probe and device query. A stopped job must retain its control state.

## Replica verification events

**REPLICA-01.** A new verification binds the recorded copy receipt and catalogue
hash to the medium marker at the explicitly selected current path. A relocated
mount may have different OS root identity; retain both observations. Changed
markers, receipts or catalogue bytes fail. A verification operation does not
rebind the destination's future write authority.

**REPLICA-02.** Record `readback`, `after_remount` or `independent_readback` as
separate events with operator context and content-verification result. The latter
two context labels are operator declarations unless additional hardware evidence
is supplied. Never infer cartridge unloading, independent hardware or future
readability from the label, root path or immediate filesystem readback.

## External tool lifecycle

**TOOL-01.** Optional runtime tools are installed by the operator. Archivist does
not download them, invoke a shell to construct their command, or add hidden
runtime package dependencies. Execute only owned subprocesses with bounded
output, operation-specific timeout and cooperative cancellation. Preserve the
original failure if termination or cleanup also reports an error.

**TOOL-02.** Developer qualification downloads are separate and explicit. Their
manifest records version, platform variant, URL, SHA-256, size limits and digest
basis. Verify download bytes before extracting the one expected executable;
refuse archive links, ambiguous entries and existing outputs. A pinned hash is
not proof of a publisher signature. Preserve acquisition receipts and do not
bundle third-party binaries in Archivist release artifacts.
