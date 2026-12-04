# Snapshots, user attributes and parity

These are explicit 2.1 options. The default remains `logical-files-v1` with no
parity and an ordinary live source. Run `python3 archivist.py doctor` to inspect
the host's capabilities before choosing an extension. An unavailable extension
does not prevent ordinary filesystem scanning and none/gzip archives.

## A frozen Linux Btrfs source

The implemented snapshot adapter requires Linux x86-64 little-endian with kernel
5.7+, `btrfs`, `findmnt`, an existing
Btrfs filesystem and sufficient current-user permissions. Archivist does not
format storage or invoke `sudo`. The source must be one subvolume with no nested
subvolumes or nested mounts. Choose a new snapshot container outside source and
workspace on the same filesystem.

```sh
python3 archivist.py --workspace ./evidence snapshot-create /data/source-subvolume --output /data/archivist-snapshot
python3 archivist.py --workspace ./evidence snapshot-list
python3 archivist.py --workspace ./evidence scan --filesystem-snapshot FSNAP_ID --hash-files
python3 archivist.py --workspace ./evidence plan SCAN_ID --codec gzip
python3 archivist.py --workspace ./evidence build PLAN_ID --output ./staging/frozen-set
```

`FSNAP_ID`, `SCAN_ID` and `PLAN_ID` are returned identifiers, not literal commands
to reuse. Creation presents preflight and asks for confirmation; `--yes` accepts
the current reviewed operation for unattended use. The scan records the native
snapshot provenance and reads the exact owned snapshot path through the
filesystem backend. A successful lookup of an earlier record does not replace
current identity validation.

Keep the snapshot until its required packages have been built and verified.
The original source can change after snapshot creation, but a read-only snapshot
is not application-quiesced across separate roots. It shares the source's storage,
so it is not an independent backup. Btrfs does not recursively freeze nested
subvolumes; this adapter refuses them instead of silently omitting their data.
See [upstream snapshot behavior](https://btrfs.readthedocs.io/en/latest/btrfs-subvolume.html).

When no further source reads need this snapshot, review its explicit removal:

```sh
python3 archivist.py --workspace ./evidence snapshot-remove FSNAP_ID
```

Removal verifies ownership, filesystem/subvolume identity and recorded state.
It preserves the source subvolume and refuses foreign container contents or
changed/refrozen snapshot identity. It does not silently delete snapshots after
a build. Removing one makes future builds from that observation unavailable;
already verified archive artifacts remain independently recoverable.

Windows VSS, macOS APFS, LVM and ZFS adapters are not implemented in 2.1. An
operator-managed external snapshot can be scanned as an ordinary root, but that
does not acquire the owned-Btrfs lifecycle guarantee or provenance automatically.

## Preserving POSIX user attributes

Choose the extended build profile explicitly:

```sh
python3 archivist.py --workspace ./evidence build PLAN_ID --output ./staging/with-attributes --preservation posix-user-xattrs-v1
```

The profile preserves ordinary baseline data plus bounded `user.*` attributes on
included files/directories. Each member permits at most 64 attributes with 64 KiB
of decoded values. Manifest values are canonical base64; the PAX headers contain
the original binary attribute values. Attribute reads are build-time observations
from the opened source and are compared before/after packaging. They are not an
attribute snapshot taken during an earlier inventory.

ACLs, ownership, `security.*`, `trusted.*`, NTFS ADS/EFS, hard-link topology and
sparse allocation remain outside this profile. Non-user attribute names are
recorded as excluded. Unsupported APIs, excessive attributes, unreadable values
or a source metadata change fail the extended build; choosing the baseline is a
separate operator decision.

The supplied reader restores and checks recorded user attributes on a capable
host. If the recovery host cannot apply them, the operation fails without
publishing its final directory. To intentionally recover file bytes while
accepting attribute loss:

```sh
python3 RESTORE.py . --to /restore/new-output --discard-xattrs \
  --scratch /local/recovery-scratch --yes
```

For readers shipped with 2.4.1, scratch must be an existing local directory
separate from the archive and restored output. `--yes` approves those exact
locations for this operation; omit it for interactive review. Older sealed
readers retain their own command interface and should be used according to
their `--help` and recorded instructions, without replacing their bytes.

The result reports `metadata_loss: true`. This flag does not authorize unsafe
paths, overwrite or incomplete payload checks. `--permissions` remains a separate
choice for ordinary recorded mode bits. Qualified tests include an independent
GNU TAR attribute extraction oracle; this does not qualify every TAR program or
filesystem as an extended-profile restorer.

## PAR2 sidecars

Install a compatible external `par2` executable and choose a redundancy
percentage. This example requests 5%; it is not a recommendation for a universal
failure rate or retention interval.

```sh
python3 archivist.py --workspace ./evidence build PLAN_ID --output ./staging/with-parity --parity-percent 5
```

PAR2 protects each encoded payload and its gzip member manifest. Generation and
PAR2 verification occur before package publication; normal content verification
also remains required. Receipts bind the sidecar names, roles, byte lengths and
SHA-256 values. Index/block rounding means actual space exceeds a simple exact
percentage, particularly for small packages. Measured allocation includes those
bytes and destination per-file limits. Rebuild/preflight options must agree when
resuming a set; an unrelated option does not silently rewrite sealed packages.

An intact payload can be verified/restored when its parity sidecars are missing
or damaged; the result explicitly reports degraded parity. Copying a declared
parity set requires intact sidecars so the replica does not silently lose its
promised redundancy. Parity does not replace another physical copy or periodic
verification. Damage beyond available recovery blocks may be unrepairable.

### Repair an owned copy, then verify normally

Archivist does not modify a sealed archive automatically. First preserve the
original and make a separate disposable copy with enough free space. Within the
chosen package directory of that copy, the conventional commands are:

```sh
par2 verify -- recovery.par2
par2 repair -- recovery.par2
```

Then verify the entire repaired archive set against its original sealed evidence:

```sh
python3 /path/to/repair-copy/RESTORE.py /path/to/repair-copy \
  --scratch /local/recovery-scratch --yes
```

The same scratch/approval and older-reader rules above apply to this verification.

Do not edit the receipt or checksum files to make repaired bytes appear valid.
A PAR2 success alone does not replace the ordinary reader's encoded hashes,
manifest, PAX interpretation, content hashes and selection checks. Retain any
unrepairable copy and evidence instead of overwriting another replica.

## Format and capability expectations

Default sets remain format 1. Extended xattrs or parity require format 2 with
explicit required features, and a compatible sealed reader. New options cannot
be silently ignored by an older helper. Keep each set's original valid helper;
never upgrade it by hand and regenerate its seal. See [preservation](../specs/02-preservation.md)
and [formats](../specs/03-bundle-format.md) for the exact boundaries.
