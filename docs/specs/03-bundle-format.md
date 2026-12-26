# 03 — Archive and evidence formats

## Stable format identifiers

The V2 product version does not rename stored formats: `AP20Archive/1`,
`AP20Package/1`, `AP20Workspace/1`, `AP20Replica/1`, and related format 1 identifiers
remain recognizable. The internal journal identifier
`ArchivePlannerKitTransaction/1` also remains unchanged. `.ap20` identifies earlier evidence transfers. SQLite retains application ID `0x41503230`. The published
2.5 candidate uses `user_version=4`. Development workspaces use
`user_version=12` and save editable projects as `AP2/12` (`.ap2`).
The [AP2 contract](../plans/3.0/AP2.md) defines the transition and legacy imports. See [spec 13](13-workspace-evolution.md)
for verified migration, package ownership and import.
Software versions, archive format identifiers and workspace schemas are distinct.
Compatibility means accepting valid supported data, not continuing to accept
contradictory or malformed data that an earlier validator missed.

Archivist reads and writes `AP20Archive/2` and `AP20Package/2` when required
features change the reader's obligations. `required_features` is a unique list
exactly matching the features the set uses. The following declarations cover
catalogue layout, preservation, parity and copy publication.

- `package-pages-v1` for a [paged recovery catalogue](#paged-recovery-catalogues)
  in the archive envelope only.
- `posix-user-xattrs-v1` for the bounded POSIX user-attribute profile.
- `apple-forks-v1` or `windows-ads-v1`, together with `native-streams-v1`, for
  the corresponding explicit [native metadata profile](18-native-metadata-streams.md).
- `par2-sidecars-v1` when parity is declared.
- `exclusive-copy-v1` for a mounted-LTFS archive publication (archive envelope
  only, with its required copy approval identity and sealed helper capability).

Unknown, omitted or contradictory requirements fail closed. Default sets without
these requirements keep format 1. Existing workspace,
replica and transfer identifiers do not change because an archive opts into an
extension. A package can remain format 1 inside a format-2 publication envelope.

## Archive set

**FMT-01.** A set includes ARCHIVE.json, README.txt, RESTORE.py, SHA256SUMS and
referenced package receipts, manifests and payloads. New V2 sets additionally
declare `human_manifest: "ARCHIVE.html"` and seal that file. Legacy sets without
the declaration remain readable. A declared human manifest MUST exist and match
its seal. New sets also declare directory-metadata dependencies and the full
metadata-package inventory, including directory-only sources. Subset copies
preserve absent dependency IDs so missing metadata is distinguishable from
complete recovery. Older sets without these optional fields remain readable;
metadata completeness can be unknown.

**FMT-02.** SHA256SUMS is UTF-8, one lowercase SHA-256 and relative pathname per
line. The kit validator rejects missing, duplicate, unexpected or malformed
entries. The catalogue, README, helper and every referenced receipt MUST match.
Receipts seal manifest and encoded payload bytes; manifest rows seal file contents.
Changing a helper MUST be reported before copying or resuming, not blessed by a
fresh checksum list. The helper is never executed by kit validation.

An extended receipt seals every required object, including declared PAR2
sidecars and native-stream objects. User-attribute manifests carry bounded
canonical records and their excluded-name ledger. Native-stream manifests use
the separate closure and descriptor contract in [spec 18](18-native-metadata-streams.md). The
format-2 reader validates the declared PAX interpretation, including exact raw
attribute bytes; ignoring an unknown PAX key cannot satisfy a required profile.

**FMT-03.** Catalogue package IDs and receipt paths are unique. Every reference
must identify the same package as its receipt. `planned_packages` is a positive
bounded integer and must be at least the number present. COMPLETE_PLAN means
present count equals planned count; PARTIAL_PLAN means it is smaller. Claims
contradicting those counts MUST fail.

**FMT-04.** The default payload is ordinary PAX TAR, optionally gzip or zstd encoded.
Its receipt records encoded/manifest/decoded lengths, hashes, logical byte and
member counts, codec and identities. The member manifest is gzip JSONL, with
bounded line/member sizes and explicit kind, path, length, mtime, mode and file
hash. Count the terminating newline in the record limit. A writer can
use direct UTF-8 for a JSON string whose ASCII escapes exceed this limit.
Keep control characters escaped and preserve the exact archive name and
source-relative path. Neither spelling may be shortened. Check the ordinary
fields in planning and recheck with any captured metadata before writing
the manifest. Unsupported codecs and object types are rejected.

**Development extension · ZIP payloads.** A plan using ZIP requires
`AP20Archive/2`, `zip_payloads: true` and `zip-payload-v1` in both
`required_features` and the sealed helper capabilities. This plan-level
declaration persists for partial sets. PAX receipts retain their existing
contracts. ZIP receipts use `AP20Package/2`, require `zip-payload-v1` and
omit `tar_bytes`. The method is `zip-store` or `zip-deflate` for every entry
in that payload. Only regular files under `logical-files-v1` are supported.
Directory metadata stays in separate PAX packages. PAR2 remains independent.

The writer emits a seekable ZIP, enables ZIP64 on demand and records the exact
timestamp in the manifest. DOS headers use UTC truncated to even seconds,
clamped to 1980 through 2107. Unix mode bits identify ordinary files. The
reader checks the manifest sequence, names, method, mode, declared lengths,
coarse timestamps and content SHA-256, with CRC validation by the ZIP decoder.
The count must be in 1–65,536. Planning allows 46 bytes, the UTF-8 path and
28 bytes for ZIP64 fields per central record, together at most 8 MiB. The
independent reader limits each metadata read to 8 MiB and aggregate central
directory parsing reads to 8 MiB plus 128 KiB. The reader retains the
central bytes and decodes two adjacent entries at a time. The first local
header starts at offset zero. Each compressed stream ends at the next
header or the central directory. Both end records must agree for ZIP64.
The Python ZIP library opens each local entry and checks its content CRC.
These rules cover generated packages. Ordinary ZIP imports still use the
general library index and may need more memory.

### Non-solid 7z on dev

A plan containing a 7z package declares `AP20Archive/2`, `seven_payloads: true`
and `7z-nonsolid-v1`, including on partial sets. Each 7z payload has an
`AP20Package/2` receipt, requires the same feature and omits `tar_bytes`.
The sealed reader must declare support. Absence of a needed decoder stops
verification. The baseline profile is `logical-files-v1`.

Use the [7-Zip format description](https://github.com/ip7z/7zip/blob/main/DOC/7zFormat.txt).
The writer emits a version 0.4 signature, plain local header, UTF-16LE names
and independent file streams. Nonempty members use one Copy or LZMA2 coder
with an unpacked CRC each. Empty files use explicit flags. A payload has
1–65,536 files, at most 8 MiB of header and at most a 64 MiB LZMA2 dictionary.
The writer selects a smaller dictionary for short streams. The reader
checks every name, stream extent and attribute before exposing entries.
It retains encoded names and fixed-width offsets. Decoded entry records
are constructed on access and can be discarded after use. The manifest binds
file order, sizes, names, SHA-256, mode and nanosecond timestamps. Directory
records stay in the separate PAX package. A generic extractor lacks the sealed
manifest's metadata and verification procedure.

Ordinary **data-only** input additionally accepts the tested local LZMA1
header envelope with its own CRC, 8 MiB encoded and decoded limits and an
8 MiB maximum dictionary. Complete inline timestamps and attributes are
reported. Directory flags must agree with attributes. Reject external
tables, coder chains, solid folders, encrypted data, ambiguous directory
records, reparse points and nonregular objects. Other valid 7z variants
may be unsupported. These import options do not expand the sealed profile.

### Conversion lineage on dev

`build --from-archive` binds a parent accepted by the current project to the
build review and local marker. It checks the latest catalogue, original
observation IDs, namespaces, logical IDs, member counts, byte totals and
verified receipt state. All contributors, including directory dependencies,
must be present. New parity protection must meet or exceed the parent
percentage. Both sides use the ordinary file profile.

For a split, move or merge, revalidate the previous plan against its sealed
fingerprint and bind each selected output to the contributing package IDs
in the approval. Maintain the same inventory and source namespaces. Preserve
directory packages. The default read budget counts two logical payload passes per
input and output pair. The parent identity stays constant on resume even
when the next selection differs. Up to four payload decoders may operate at
once. Each can hold a dictionary, archive index or decoder process. Schedule each contributing package from its first through last
parent ordinal. Reuse the earliest finishing reader only for a strictly later
start. This allows sequential merges with more than four inputs. Include peak
reader count in the preflight. Merge inventory positions in ascending order with a bounded heap.
Check every skipped payload and drain all streams before publishing a package.
Refuse missing coverage, overlapping input positions or unexpected members.

A positive `conversion_scratch` byte limit permits up to 64 simultaneous
manifest iterators while retaining four payload decoders. First cache the
cheapest remaining whole reader sequences required by each merge. Then consider
repeated inputs by descending saved archive bytes. The deterministic choice can
exceed the global minimum. Preflight binds the limit, selected inputs, workspace
identity, reserve, logical byte totals and read budgets. Check staging and
scratch together when both report the same device. This is an admission check,
not a reservation. Metadata, decoder buffers and filesystem overhead are separate.

Decode each chosen package at most once per build attempt. Check every member,
including unused bytes, against the accepted manifest on that pass. Write only
file contents into one private workspace file, storing offsets per package in RAM.
Acquire the writable stream at its approved path. On Unix remove the checked
name and require zero links before writing. On Windows request deletion on
last close. Never reopen by name or transfer the open stream to another process.
If detaching a Unix name fails, stop before decoding. A failed cleanup
can leave an empty file. This makes no secure erasure guarantee.
Recheck the receipt and manifest for each output. Bound reads to the corresponding
extent, check selected payload hashes in the writer and retain independent output
readback. Drain the final member and trailer before accepting input. Scratch
paths and bytes convey no recovery authority. Never reuse a scratch file from an
earlier operation, even after a crash. Preserve ordinary receipt and catalogue
formats. Cleanup errors prevent a successful build result.

Repeated inputs bind ordered, distinct roots for accepted builds of a single
parent plan and fingerprint. All must pass the same namespace and ordinary
profile checks. Parity must cover the maximum input percentage. Shared package
IDs must agree on logical identity and member-manifest digest with verified
receipts. The first such location supplies the payload. Recheck each location
on execution. A changed or absent contributor must stop the build. No fallback
to a second location or to originals is implicit.

For multiple locations, catalogue `converted_from` contains the common
`plan_id` and ordered `sets` of parent evidence. A direct package receipt
names the supplying parent. For a regrouped output each entry of `inputs`
also records the supplying `catalogue_sha256`. Only the local build marker
contains input location paths. Account for the canonical length added by the
receipt history in addition to the ordinary receipt reserve. Check the final
serialized receipt against the standalone JSON limit before publication.

For a single location, the new catalogue records `converted_from` with the parent plan ID, build ID,
catalogue digest and parity percentage. Receipts add parent receipt and payload
digests. Repartitioned receipts list these in `inputs` with each package ID
in ascending ID order. A direct encoding change retains the original flat
digest fields. This history creates no external dependency during recovery. Resume
checks the parent identity and lineage before reusing any verified package.
The original archive remains unchanged. Each output package still passes
the normal stored-length limit, independent decode and publication checks.

**FMT-05.** Decoded TAR has one supported interpretation: manifest and TAR member
order, names, types, lengths, ordinary modes and timestamps MUST agree. After
the end marker only zero padding is allowed, with a valid block-aligned length.
The validator must inspect parser-buffered bytes as well as the underlying
decoder. Concatenated nonzero TAR data is rejected even when another reader
could optionally continue beyond the first ending.

**FMT-06.** The standalone reader checks 16 MiB per ordinary JSON or kit
file, 64 MiB for an inline kit's SHA256SUMS, 128 KiB per manifest line,
20 million members per package and 256 TiB per recorded object. Each codec
can impose tighter bounds. The paged extension below changes how the
catalogue and its streaming companions are bounded. A planned count
above 100,000 requires `large-plan-count-v1` and fits a positive signed
64-bit integer. Count only the references actually present for coverage.
Never allocate space for the missing entries based on the count.

Optional helper capabilities are unique nonempty tokens of lowercase ASCII
letters, digits or hyphens. The enclosing document bounds their total size.
Earlier readers may reject a token longer than 80 characters. The writer
continues to emit the existing short identifiers. Extra promises do not
disable a positively declared `explicit-write-approval-v1` interface.
Withhold commands when the interface is uncertain or required features
do not agree with the supported archive profile. An optional promise
cannot satisfy a new mandatory feature. Check retained helper support before
extending a partial set and at publication. Preserve a usable sealed set if
the extension needs a newer helper.

### Paged recovery catalogues

**FMT-06a.** A producer counts the canonical ASCII JSON including the final
LF. At exactly 16 MiB it can still write the inline representation. Above
that size, or when the generated HTML exceeds the ordinary file allowance,
it requires `package-pages-v1` in the sealed helper capabilities. It records
that token in `required_features` and `catalogue_layout` of `AP20Archive/2`.
A paged copy retains the layout even for a smaller selection. There is no
change to package receipts, payloads or the AP2 workspace schema.

`ARCHIVE.json` remains one UTF-8 JSON object. Use LF line endings. In order
the file contains

1. The literal `{"catalogue_layout":"package-pages-v1",` and LF.
2. The remaining header fields as JSON object members without outer braces,
   excluding `catalogue_layout` and `packages`, followed by a comma and LF.
3. The literal `"packages":[` and LF.
4. One nonempty line per package reference. Each object is followed by
   a comma and LF except the last, which is followed by LF alone.
5. The literal `]}` and LF, with no further bytes.

The header line and each reference line independently fit 16 MiB including
their delimiters. Check duplicate fields, required features, declared count
and scope. Require strictly increasing package IDs in string order, with
each relative receipt path ending in `/<package_id>/receipt.json`. The
receipt's own ID must match. Check receipt entries in `SHA256SUMS` in that
same order. Each required control appears exactly once. Hash the exact file
bytes, including separators and LF. For `n` present references the seal list
allows at most `n + 4` lines of 128 KiB each. The HTML limit is the greater
of 16 MiB and `(n + 1) × 128 KiB`. A planned count never supplies this budget.

A reader may index byte ranges at local record boundaries. Revalidate the
bytes of a range before using it again. A sparse lookup cannot substitute
for initial validation of the kit and every receipt. The independent
[framing tests](../../tests/test_catalogue_pages.py) include a byte change
after indexing, reordered checksums and duplicates across pages.

### Directory metadata for large plans

When explicit dependencies would exceed the 16 MiB header budget, the writer
uses `AP20Archive/2` and requires `directory-groups-v1` in the helper and the
catalogue. Each entry of `directory_metadata_groups` binds a unique declared
`namespace` to its explicit `directories` package IDs and sorted inclusive
`payloads` ranges of positive numeric package ordinals. Every payload in a
group depends on every directory package in that group. Disjoint ranges permit
interleaving. The declarations cover the planned count, even on partial media.
Readers check identity, count, disjointness, roles and namespaces. Reject
mixed representations, unsupported required features, duplicate ownership
and malformed ranges. Report missing spans without enumerating absent objects.
The grouped header still needs to fit, including all source declarations.

### Interrupted builds

Each package has its own committed receipt. A new build seals its first package,
then doubles the count between checkpoints and seals the final selection.
An independent reader can use only the published generation. More verified
packages may exist beside it. Resume through a fresh build review so the writer
checks the existing generation, receipts and payloads before extending the set.
Keep the most recent usable generation during publication and rollback.

## Verification and recovery selection

**REC-01.** `archive_set_scope` describes the stored set. The distinct
`verification_selection_scope`, selected/available/planned counts and selected
IDs describe the current check. Verifying one package from a complete set MUST
not imply that unchecked payloads were verified. `scope` remains conservative
for callers using the older aggregate field.

**REC-01a.** After a complete disk copy readback, the returned operation
report includes per-package results. The new `AP20Replica/1` receipt retains
the catalogue SHA-256, verification state, counts, scope, parity and metadata
outcomes. Instead of duplicating the selected IDs and results, it includes
`package_results_jsonl_sha256`. Compute this over the ordered results, each
encoded as canonical ASCII JSON followed by LF. Require all available
packages, identical order and matching counts before summarising. Complete
coverage of a partial set still leaves the plan partial. Existing recorded
receipts remain immutable. Paged offline adoption uses the same summary and
stores the header separately from its checked package and object records.

**REC-01b.** An optional nonempty `member_paths` list narrows output within
the package selection. Match exact case-sensitive archive paths or descendants
at a slash boundary. Include explicit parent directories and their metadata.
Duplicate requests never duplicate output. Verify complete package streams
and receipt counts, including skipped members. Charge selected output and
report `PARTIAL_PLAN` with the requested names. Require a match for every
request before publishing. Preserve the selection across media turns.

**REC-02.** RESTORE.py is copied from the authoritative recovery module, imports
no application modules, opens no application database and needs only Python's
standard library on Python 3.8+, plus external zstd for zstd payloads. Standard-
library sqlite3 maintains a temporary path index; the application database and
its SQLite feature floor are not required. Recovery must be exercised
with the original source and working database absent. Keep a separate external
TAR extraction oracle for interoperability. A valid sealed helper in an existing
set MUST be preserved rather than silently replaced with a newer one.

**REC-03.** Recovery creates a new output directory and publishes it without
replacement after validation. On failure after partial creation, preserve the owned partial
directory and report it. The reader does not merge into existing trees.

## Mounted-LTFS publication envelope

**FMT-07.** A mounted-LTFS copy declares `publication: "exclusive-copy-v1"`, its
copy approval identity and a sealed helper advertising that capability. The
immutable `COPY.json` marker starts at `INCOMPLETE`. `COMMIT.json` is written last
and binds the exact catalogue, seal, copy-marker and replica-receipt digests.
Ordinary independent reads reject missing or inconsistent commit evidence. The
copy worker's internal pending verification is bound to its exact candidate and
is not a public option to bypass the commit requirement. See spec 08 for retries.

## Workspace transfer

**EVID-01.** A workspace bundle contains exactly FORMAT.json and workspace.sqlite,
with bounded lengths and SHA-256 validation. Import checks SQLite integrity,
references and allowed schema, requires a new destination and disables imported
write permissions/bindings. It is not source payload or a complete backup.

**EVID-02.** V12/V13 migration reads sealed data only; it must not import old
executable code. Unsupported historical plans remain evidence/reference records.
The old workspace remains unchanged. Cross-version writer coexistence is not a
supported sharing model; use an exported/imported copy for the V2 transition.

