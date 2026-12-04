# Recover native metadata deliberately

Archivist 2.4 adds two explicit preservation profiles. They preserve selected
native information while keeping package copying and independent recovery usable
on other operating systems. They are not complete filesystem-image profiles.

| Profile | Captured | Required capture host |
|---|---|---|
| `apple-forks-v1` | Ordinary data, streamed resource forks, FinderInfo, `com.apple.metadata:*`, and `user.*` attributes | macOS native APIs |
| `windows-ads-v1` | Ordinary unnamed data and enumerated named `$DATA` streams on files and directories | Windows native APIs on a stream-capable source |

Ownership, ACLs, principals, creation time, link relationships, sparse/compressed
allocation and EFS key custody remain outside these profiles. The ADS profile
refuses EFS-encrypted objects. Apple compression/security attributes are not
replayed over restored logical data; unselected attribute names are recorded in
an omission ledger. Existing logical-file and POSIX user-xattr profiles retain
their existing behavior.

## Build and allocate

Choose the profile in **Settings → Build and preservation**, the build review, or
the shared CLI:

```sh
python archivist.py build PLAN_ID --output /staging/archive --preservation apple-forks-v1
python archivist.py build PLAN_ID --output /staging/archive --preservation windows-ads-v1
```

A metadata-only preflight measures current fork/ADS lengths and bounded selected
attributes. It does not read every native stream body at review time. Build holds
and rechecks the ordinary owner, streams its native bytes in bounded chunks, and
re-enumerates metadata after capture. These are live per-object checks, not a
snapshot across different files or disks. A native stream change that alters the
reviewed declaration invalidates the approval.

Every package contains a receipt-bound `native-streams.bin` object, even if its
length is zero. Keep it with the payload, manifest and receipt. The shared package
closure includes it in copies, archive registration, transport, replica evidence,
retention, capacity and optional PAR2 protection. Ordinary TAR extraction alone
recovers the data fork and is incomplete for these profiles.

Unbuilt media allocation reads current native metadata rather than assuming forks
occupy zero bytes. If the original source or its native API is unavailable, build
on the matching host or use measured, already verified package objects. Stream
bodies are counted separately from encoded TAR and parity bytes. The raw native
object and each destination stream/export file must fit applicable per-file limits.

## Choose the recovery representation

The application, CLI and sealed `RESTORE.py` all accept the same choices:

| Choice | Result | Use |
|---|---|---|
| `native` | Apply and independently read back native streams and selected attributes | Matching OS and supporting native filesystem |
| `portable` | Export native bytes and metadata as ordinary binary/JSON files | Another OS, FAT/exFAT, or a target without the required native APIs |
| `discard` | Restore ordinary bytes and explicitly report native metadata loss | A deliberate bytes-only recovery |

`native` is the initial default. The workspace setting
`defaults.restore.native_metadata` can supply another explicitly selected default;
CLI arguments override it. A continuing collection keeps its recorded policy.
Changing the policy requires a new review and, for an existing collection session,
a separate new recovery destination/session.

```sh
python archivist.py restore /archive --output /recovered --native-metadata portable
python archivist.py collection-restore /archive-one /archive-two --output /collection --native-metadata native
python RESTORE.py /archive --to /recovered --native-metadata portable \
  --scratch /local/recovery-scratch --yes
```

Application commands first require approval for the chosen control workspace
and then the selected restore operation. Readers shipped with 2.4.1 additionally
require an existing explicit scratch directory, separate from archive and output;
`--yes` approves its temporary writes and the reviewed output for that invocation.
Omit `--yes` for interactive confirmation. Older archives retain their sealed
reader's original interface: consult its `--help` and recorded instructions rather
than replacing the helper. See the [operator guide](operator.md#recover-check-scope-before-extraction).

Native Apple application requires APFS or an HFS-family mounted driver. Use portable
export on other mounts so automatic AppleDouble emulation does not introduce
untracked files. Windows FAT/exFAT targets are refused for native ADS application.
Unknown or unavailable native behavior fails explicitly; there is no silent
change to portable or discard. After approval and before expensive payload
copying, a small owned capability check exercises native file/directory values,
flush, independent readback and publication. Read-only reviews do not write this
probe. Selecting discard still verifies the archive's
native objects and refuses corruption.

## Understand a portable export

The recovered tree contains `.archivist-native-metadata`. Each member has a
SHA-256-derived directory containing `metadata.json` and numbered binary files
such as `stream-0000.bin`. The JSON records the ordinary member path/data digest,
original native names and kinds, stream lengths/hashes, selected attribute values
and omitted attribute names. Attributes use canonical base64.

Original ADS names never become directory or binary filenames. This retains names
such as `$DATA`, Unicode names and Windows-permitted control characters safely in
escaped JSON. Name uniqueness in this metadata is exact-string uniqueness;
Python Unicode case folding is not used as a substitute for a native filesystem's
name comparison. Native creation remains exclusive and destination readback must
match the complete declared native inventory.

A portable result reports `native_metadata_representation: PORTABLE_EXPORT` and
`native_metadata_applied: false`. Its stored representation is preserved, but an
application expecting a resource fork or ADS will not automatically read the
exported sidecars. Keep the JSON and binary files together. This release does not
silently import those sidecars into an arbitrary existing file tree.

## Interruption and independent recovery

Ordinary restore publishes its new directory only after independent output
readback. Collection restore keeps an owned session, checked cached manifests and
per-package state. Portable member exports are published as complete directories;
changed or foreign exports are refused on continuation, even when the original
archive is offline.

Native file metadata is applied to the owned temporary file before that file is
published. A native directory can already contain restored children, so it uses
a durable intent/completion record in the private session. An interrupted stream
may continue only after its existing prefix matches the archive bytes. A changed
prefix, owner identity or completed native value is retained and refused. Native
stream and selected-attribute readback precede final restrictive ordinary modes.

Capacity review includes native expanded output, portable maps, session metadata
and allowances. It distinguishes complete package coverage from sufficient space
for current work. Only fresh complete native readback receives verified reuse
credit; uncertain partial output is not promoted to a verified replica.

Run a representative pilot using the actual source and destination filesystems,
then invoke the sealed helper with original sources/workspace unavailable. The
[qualification record](../validation/2.4-native-metadata.md) separates software
models from actual macOS/Windows API and filesystem-image runs. Hardware durability
and physical tape qualification require their own evidence.
