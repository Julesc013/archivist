# Native metadata streams

Status: 2.4 implementation contract. The presence of this specification does not
establish native qualification; tests and receipts must identify the executing
operating system and filesystem. Existing `logical-files-v1` and
`posix-user-xattrs-v1` archives and sealed recovery helpers retain their contracts.

## Explicit profiles

`apple-forks-v1` preserves the ordinary data fork, one resource fork when present,
`com.apple.FinderInfo`, `com.apple.metadata:*`, and `user.*` extended attributes.
The resource fork is streamed separately; it is never loaded into a JSON value.
Other attribute names are recorded in a bounded omission ledger. In particular,
`com.apple.decmpfs` is not blindly replayed over a restored logical data fork.
Ownership, ACLs, security labels, file flags, creation time, hard-link topology,
and physical allocation are outside this profile. An Apple host and the required
native APIs are mandatory for capture and native application.

`windows-ads-v1` preserves the ordinary unnamed data stream and every enumerated
named `$DATA` stream on selected files and directories. The unnamed `::$DATA`
stream is already the ordinary payload and is not copied twice. Reparse points
remain excluded by the ordinary-file contract. EFS-encrypted objects are refused
under this profile: logical decrypted bytes do not preserve EFS key custody.
Security descriptors, principals, ownership, creation time, compression/sparse
allocation, and non-data internal filesystem streams are outside this profile.
The native Windows stream API and a supporting filesystem are mandatory for
capture and native application; an unsupported enumeration is not an empty list.

Neither profile implies a filesystem image, a snapshot, or complete native
metadata fidelity. Capture compares owner identity and metadata and enumerates
selected streams/attributes again after copying. A live per-object check cannot
establish consistency across different source objects.

## Package closure and negotiation

Both profiles require their profile name and `native-streams-v1` in
`required_features` on AP20Package/2 and AP20Archive/2. A reader that does not
recognize those requirements must refuse rather than silently restore only the
data fork. Newly sealed helpers declare the capability. A previous archive set's
sealed helper is never silently replaced by an upgrade.

Each package has exactly one additional object, including packages whose selected
objects have no named streams:

```json
{
  "native_streams": {
    "path": "P000001/native-streams.bin",
    "bytes": 123,
    "sha256": "<64 lowercase hexadecimal characters>",
    "role": "native-streams"
  }
}
```

This object is raw concatenated stream bytes. Its directory is the package's
ordinary object directory. It participates in the shared `package_objects`
closure, checksum inventory, copies, staging registration, transport, recovery,
replica evidence, retention, capacity calculation, and PAR2 protection when
requested. It is distinct from optional PAR2 sidecars. Receipt size remains
bounded independently of the number of members. `logical_bytes` retains its
existing meaning of ordinary file bytes; native stream bytes are reported
separately.

Every manifest member under a native profile contains `native_metadata`:

```json
{
  "profile": "windows-ads-v1",
  "basis": "build-observed",
  "attributes": {},
  "excluded": [],
  "streams": [
    {
      "kind": "alternate-data",
      "name": "example",
      "offset": 0,
      "size": 123,
      "sha256": "<64 lowercase hexadecimal characters>"
    }
  ]
}
```

Apple resource-fork descriptors use kind `resource-fork` and name
`com.apple.ResourceFork`. Stream descriptors appear in deterministic name order;
member order is manifest order. Their intervals must be contiguous, without gaps
or overlap, starting at zero and ending exactly at the receipt's object length.
Zero-length streams remain explicit. Stream names are metadata, not relative
output paths. Exact duplicate names are refused. Windows-permitted control
characters 1–31 remain escaped metadata; NUL, stream separators and path
separators are refused. Python Unicode case folding is not substituted for a
native filesystem's stream-name comparison. Exclusive creation and a matching
complete destination inventory must independently succeed for native recovery.
No reference to another package or arbitrary file is permitted. Readers validate the complete declaration before publishing output and verify
both the complete object's digest and each referenced stream digest.

Per member there are at most 64 streams, 64 selected attributes, 64 KiB of decoded
selected attribute values, and 256 excluded attribute names. Values use canonical
base64. Native stream bodies use bounded chunk reads and writes and can be much
larger than the metadata limits. The existing 128 KiB manifest-record bound and
ordinary archive path/size limits still apply. Invalid names, foreign fields,
unknown stream kinds, overlapping references, unreferenced tail bytes, and
contradictory profile declarations are errors. Limits fail explicitly; they are
not silent truncation policies.

## Recovery policy

The shared backend and independent reader accept `native_metadata` with values
`native`, `portable`, and `discard`; its default is `native`.

* `native` requires the matching host and native API. The recovered native
  streams and selected attributes are independently read back. Ordinary data
  and file-native metadata are prepared in owned temporary files before their
  final publication. Directories use immutable intent/completion records bound
  to their identity and metadata digest: an interrupted stream prefix must match
  the archive before it can continue, and completed metadata is never silently
  rewritten. Requested restrictive ordinary modes are applied after content
  verification. Apple native output requires an APFS/HFS-family mounted driver;
  other Apple targets require portable export to avoid untracked AppleDouble
  emulation. Known Windows FAT/exFAT targets refuse native ADS before writing.
* `portable` writes streams to safe deterministic opaque sidecar names under the
  reserved `.archivist-native-metadata` root, with canonical mapping records that
  retain the original member, stream name/kind, hashes, and selected attributes.
  Original native names are never treated as paths. This preserves an exported
  representation; it does not claim that native metadata was applied to the
  destination filesystem. Recovery reports that distinction explicitly.
* `discard` requires an explicit selection and reports native metadata loss.
  Archive stream integrity is still verified; selecting discard does not bypass
  verification of damaged archive objects.

Portable mappings are ordinary independently readable JSON and binary files.
They are part of the owned restore tree and the resume-validation contract.
Unknown files and changed streams are refused on continuation. The reserved root
cannot collide with source-namespaced ordinary member paths. Collection restore
must retain enough sealed manifest evidence to verify native or portable output
when the source archive is offline.

Read-only preflight distinguishes a compatible policy from actual destination
write/readback capability. Approved native output first exercises file streams,
directory streams/selected attributes, flush, fresh-handle readback and no-replace
publication in the generic owned storage-probe directory. Failure precedes
archive payload copying and restore-session creation. The probe uses small
representative values, not every possible native name or a durability test.
Portable/discard output does not require the native write APIs. Capacity accounts
for expanded stream bytes, the selected representation, and state/metadata allowance. Execution rechecks space
and applies target per-file limits before writing; an unsupported target requires
a new explicit policy, never an automatic downgrade. Standalone helper recovery
must succeed with sources, workspace, and installed application unavailable.

## Integration interfaces

The following shared interfaces carry the contract:

* `recovery.package_objects(receipt, reference)` includes the native object with
  role `native-streams`; consumers must use this closure rather than assume the
  payload and manifest are the only non-PAR2 objects.
* `preservation.PROFILES` and `check_profile` include the two native profiles;
  `estimate(..., profile=...)` reports metadata and native-stream byte estimates
  separately and fingerprints the observed declarations.
* `capacity.package_footprint` accepts native stream bytes separately from PAR2
  bytes. Measured package and media totals include all closure objects, and
  maximum-file checks include the raw native-stream object.
* Ordinary `recovery.run`, `verify_package`, collection preflight/execution, and
  `Application.restore`/`restore_collection` propagate `native_metadata`. The CLI
  option is `--native-metadata {native,portable,discard}`. Settings and GUI choices
  use the same profile and policy identifiers. Approval binds the selected policy.

## Qualification requirements and API sources

Software regressions must cover empty and large streams, multiple streams,
Unicode names, directory streams, malformed references, source mutation,
short/failed writes, independent readback corruption, cancellation, private
continuation, restrictive modes, portable collisions, and unavailable native
APIs. Native fixtures on macOS and Windows must create actual resource forks and
ADS, build and recover through the public operations, then run the sealed helper
without the source/workspace. Mocked API tests are separately labelled.

Primary API references:

* Microsoft, [FindFirstStreamW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-findfirststreamw): files and directories, stream enumeration, and explicit unsupported-filesystem errors.
* Microsoft, [WIN32_FIND_STREAM_DATA](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/ns-fileapi-win32_find_stream_data): stream length and `:name:$DATA` representation.
* Microsoft, [Naming files and streams](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file): native name restrictions and the alternate-data-stream exception for control characters 1–31.
* Microsoft, [File streams](https://learn.microsoft.com/en-us/windows/win32/fileio/file-streams): data streams, stream-specific properties, sharing, and owner timestamp behavior.
* Apple, [QA1940](https://developer.apple.com/library/archive/qa/qa1940/_index.html): resource-fork and Finder information extended-attribute names.
* Apple, [copyfile manual source](https://github.com/apple-oss-distributions/copyfile/blob/main/copyfile.3): distinctions between logical file data, resource forks, extended attributes, and other metadata.

Native filesystem support and drive/tape qualification remain separate evidence.
A successful logical export does not establish controller durability, every
filesystem driver's behavior, ACL portability, or an application's interpretation
of recovered native metadata.
