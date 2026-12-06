# Archivist 3.0 — archive, catalogue and recovery contract

> **Current sequencing superseded, 6 December 2026:** the owner now prioritizes
> compatible Archivist 2 stabilization and useful feature delivery, with breaking
> 3.0 implementation deferred. The [current 2.x plan](../2.4/compatible-2x-delivery-plan.md)
> and [active backlog](../2.4/compatible-2x-backlog.csv) govern work now; the
> [69-parent map](../2.4/compatible-2x-trace.csv) retains this dossier's requirements.
> Final-2.4.3, default-skip-2.5 and zero-retained-artifact assumptions below record
> the earlier design checkpoint, not current release instructions. Reassess future
> retirement against the real archives created during 2.x use. Technical 3.0
> proposals and historical evidence remain available; no runtime change is implied.

**Decision proposal, 6 December 2026 (AEDT).** This document proposes the durable data design for the breaking 3.0 release. It is not a specification of the released product and does not claim that the proposed format exists or has passed interoperability tests. All new identifiers, field names and layouts below are candidates to freeze after the stated experiments.

**Baseline:** repository `Julesc013/archivist`, commit `ca57919a299b042419be5eff05f89d0bdeffba37`, whose application source is identical to released 2.4.2. Existing contract: [03-bundle-format.md](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/03-bundle-format.md). The owner states that no retained user archives or workspaces need conversion. Keep released history; remove active compatibility machinery when it has no continuing purpose.

## 1. Decision in one page

**Recommended architecture:** conventional PAX TAR payloads; a small, openly specified Archivist manifest describing original names, membership, preservation and dependencies; immutable packs and archive manifests; a separate physical-copy envelope with explicit present coverage; a rebuildable catalogue; and a compact independent reader.

The important correction is that **AP20 already contains standard PAX TAR**, optionally compressed with gzip or Zstandard. Replacing AP20 does not require inventing a better compression algorithm or replacing TAR solely because the surrounding names are old. The strongest case for change is the accumulated envelope: old product identifiers, application-schema transfers, mutable build markers, helper capabilities, multiple receipts, publication differences, path-bound identity and fragmented recovery concepts.

Adopt these decisions now:

1. Separate application version, archive format version, pack profile, catalogue schema, project database schema, operation-intent version, and media transport version.
2. Preserve ordinary file bytes in a format a widely available tool can decode. Preserve additional fidelity in explicit open records, never undocumented executable behaviour.
3. Make each ordinary pack a self-contained recovery unit, including ancestor directory metadata and its required native streams. Avoid mandatory references to another pack for routine file recovery.
4. Keep one archive manifest unchanged when copying it to a new disk or tape. Record which packs are present in a separate copy manifest. A path or workstation identifier does not define an archive.
5. Prefer a directory of immutable units to one enormous proprietary archive file. Add a conventional TAR/ZIP transport wrapper only where transport requires one.
6. Prototype a **BagIt delivery envelope** as the preferred standards-based envelope. Freeze it only after independent BagIt validation and measured metadata/streaming overhead. A small explicit Archivist delivery manifest is the fallback if BagIt adds a redundant operational layer without a practical interoperability benefit.
7. Keep the local catalogue in SQLite, while exporting enough open metadata to reconstruct it. The original database must never be necessary for data recovery.
8. Treat integrity, authenticity, encryption, metadata fidelity, physical durability and availability as separate properties with separate evidence.
9. Deliver a new reader before accepting a new writer. Verify ordinary extraction using at least two independent implementations in addition to Archivist's reader.
10. Remove V12/V13 conversion, AP20 workspace writers and historical database migrations from the 3.0 default runtime. An optional offline AP20 reader is acceptable only if it stays isolated and does not shape the new writer or model.

**Recommended release allocation:** 2.4.3 preserves existing valid data and contracts while fixing demonstrated defects and tightening qualification. Skip a stable 2.5 unless there is a concrete user benefit. Use the internally named 250-* transition milestone inside 3.0 prereleases for format experiments; it is not a required public version. The first stable 3.0 writes only the newly frozen contract.

## 2. What a format must accomplish

The operator's problem is recovering comprehensible files and their intended fidelity from finite, sometimes offline media. A format decision must therefore satisfy these invariants:

| Invariant | Required consequence |
|---|---|
| Byte identity | Every preserved regular stream has a checked logical length and digest; every stored object has an encoded length and digest. |
| Original names | Preserve the exact source name representation and source namespace; portable storage names and display strings are separate. |
| Declared fidelity | Preserve only what the selected profile claims, report exclusions, and distinguish native application from portable sidecar export. |
| Membership | Every selected logical entry has one owner in the archive selection. Repeated ancestor records are labelled scaffolding rather than double-counted user files. |
| Completeness | Whole archive, selected scope, present copy, verified scope and restored scope have separate statements. |
| Bounded recovery | A reader streams content and indexes only bounded data or uses explicit scratch; it does not need a machine-sized JSON object or original database. |
| Independent recovery | The medium carries sufficient specification, decoder prerequisites and known-good reader material; no network account or producer process is required. |
| Copy identity | Moving or copying a pack does not change its encoded bytes, content identity or archive membership. |
| Publication | A published copy's completion receipt binds exactly the objects and scope that were verified; partial writes remain distinguishable. |
| Degraded recovery | Missing unrelated media or optional aids do not prevent explicitly selected, independently verified complete packs from being recovered. |
| Longevity | Essential fields have stable types, units, encoding, bounds and unknown-feature behaviour; standard tools remain useful. |
| Source safety | Creating, indexing, verifying or restoring never silently writes to original media or existing user output. |

There is no single format that is simultaneously optimal for arbitrary metadata fidelity, random single-file restore, maximum compression, minimum metadata, maximum tape throughput, independent per-medium recovery and deduplication across all archives. The design should choose its priorities openly. For Archivist: **independence and recoverability first; efficient sequential transfer second; small-file interactive recovery and deduplication optimized within those constraints**.

## 3. Inventory of the existing data contracts

### 3.1 Existing layers and their actual meanings

| Current layer | Actual implementation | Proposed disposition |
|---|---|---|
| File payload | PAX TAR; plain, gzip, or Zstandard; encoded and decoded byte accounting | Retain the standard container/codec capability; narrow and publish a new interoperable profile. |
| Pack receipt | `AP20Package/1` or `/2`; package/plan identity, payload and manifest hashes, profile, byte/member counts | Replace with concise `pack.json`, with explicit object inventory and no required application plan identity. |
| Member list | gzip JSONL containing kind/name/size/mtime/mode/digest and selected metadata | Retain streaming records, redesign name and exact-number semantics; make metadata schema explicit and versioned. |
| Native streams | Concatenated `native-streams.bin` with per-entry offset/length/digest descriptors | Compare keeping the proven bounded stream representation with standard TAR members containing streams under safe opaque names. Prefer standard members if complexity and performance are acceptable. |
| Archive set | `ARCHIVE.json`, receipts, manifests, payloads, `SHA256SUMS`, helper, README and HTML | Separate immutable content definition, physical copy inventory, recovery aids and publication evidence. |
| Extension negotiation | `required_features`, format 1 vs 2, helper capability flags | Retain explicit required features, remove dependency on a particular helper's implementation flags. A reader declares format/profile support. |
| Disk/LTFS copy | Different envelopes; `COPY.json` incomplete marker, `COMMIT.json`, replica receipt and copy approval | One logical copy model; adapter-specific publication evidence. Approval remains local and ephemeral, not on-media authority. |
| Workspace transfer | `.ap20` ZIP containing `FORMAT.json` and a SQLite database; schema 1–4 readers | Replace with clearly named catalogue/project exports; no implication that a project snapshot is a data backup. |
| Historical data conversion | Sealed V12/V13 migration and `legacy_refs` | Remove from active 3.0, retain historic release and optionally an independent data-only converter. |
| Tape transport | Ordinary outer PAX TAR tape files plus bootstrap/group/terminal records and image emulation | Keep separate from common archive format. Preserve manual sequential-media recovery; require physical qualification for claims. |
| Restore session | Separate owned session state and final publication protocol | Keep durable resumable behaviour; one restore service for single pack, file selection and multi-medium collection. |
| Search index | Current external catalogue primarily retains package/object records | Add file-level searchable derived index based on sealed entry manifests. |

These statements are grounded in the current [format specification](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/03-bundle-format.md), [writer](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/artifacts.py), [recovery module](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/recovery.py), [native metadata contract](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/18-native-metadata-streams.md), [workspace transfer](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/evidence.py), and [raw tape design](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/docs/specs/09-raw-tape-design.md).

### 3.2 Naming decisions

The new on-media schema should use a small independent format name such as `archivist-pack` with `version: 1`, not `AP30`, `Archivist3`, or a value that needs changing with every software release. Exact labels remain proposed until contract freeze. Use file extensions that describe the actual bytes: `.tar`, `.tar.gz`, `.tar.zst`, `.json`, `.jsonl`, `.jsonl.gz`, `.sqlite`, `.par2`, `.age` and `.zip`. Do not camouflage an ordinary ZIP or JSON file behind a new product-specific suffix without a real OS-association benefit.

Suggested explicit export names: `project-export.zip`, `catalogue-export.zip`, `inventory.jsonl.gz`, `operation.json`, `verification.json`. Their names are human hints; embedded type/version and validated contents are authoritative. A file called `.tar` that fails its declared profile must not be treated as a valid pack.

The local working files can become `project.sqlite`, `project.json`, `jobs/`, `scratch/` and bounded logs. They should never be part of the mandatory recovery unit. Remove `.ap20-*`, `AP20-archives`, the old application ID and migration backups from newly created projects. Do not automatically rename files in an existing old workspace.

## 4. Standards and alternatives

### 4.1 Container decision matrix

The ratings below are engineering judgements for Archivist's workflows, not benchmark measurements or claims that competing formats are defective.

| Candidate | Strong fit | Cost or mismatch for Archivist | Decision |
|---|---|---|---|
| PAX TAR plus explicit manifest | Sequential writes, existing verified implementation, ordinary tools, logical directories, bounded decoding | Whole-stream compression makes selected restore scan up to the relevant data; native metadata interpretations differ between tools | Preferred payload; publish a narrow profile and independent-tool compatibility corpus. |
| ZIP64 plus explicit manifest | Familiar desktop tooling, per-member compression and index for direct access | Central directory and extra-field semantics need qualification; native metadata and filename fidelity still need a profile; many features are not uniformly supported | Prototype as an export/interchange or random-access profile; do not make two production writers unless a workflow warrants it. |
| 7z | Useful compression and existing external tools | Adds a different primary decoder dependency; solid compression can tie random recovery to larger units; no inherent answer for Archivist's evidence and media model | Import/export adapter only if requested; no default format selection now. |
| Plain files plus manifest | Direct browsing and very simple recovery; ideal for selected no-compression exchange | Millions of destination files, directory/name portability and per-file tape overhead; native metadata depends on target FS | Optional directory export/copy profile, not universal archival backend. |
| BagIt | Standard portable delivery packaging and file-level fixity; makes independent validation possible | Does not define native file preservation, job state, file selection, physical durability or cross-volume assembly | Preferred prototype for an outer delivery envelope. |
| OCFL | Versioned preservation repository, content identity and logical-path mappings | Repository layout/version model is more than a removable-media pack; ownership and medium rotation remain Archivist's problem | Consider optional repository export/import; avoid compulsory OCFL store in first 3.0. |
| Restic/Borg/Kopia repository | Excellent reference for immutable content, snapshots, deduplication and structured recovery | Changes product toward a repository-dependent backup system; arbitrary missing tapes can remove shared chunks; no ordinary TAR recovery | Useful architecture reference and possible adapter; do not silently substitute for independent packs. |
| Custom Archivist binary container | Could tailor indexes, framing, streams and partial recovery | New parser, permanent spec, tooling, conformance, multiple implementation and long-term recovery obligations | Reject by default. Reconsider only if measured standard-container prototypes fail a mandatory workflow. |
| WARC / filesystem image | Good for their respective web-capture or block-image domains | Different logical object and restoration model | Store as ordinary source content; not the primary pack container. |

GNU TAR documents the POSIX/PAX header model and libarchive provides independent TAR/PAX and ZIP reading/writing implementations [F1, F2]. PKWARE's APPNOTE specifies ZIP64 and format features; a deliberately selected interoperable subset would still require cross-tool tests [F3]. These facts support experiments; they do not establish universal native metadata fidelity.

### 4.2 What BagIt does and does not buy

BagIt defines a directory containing a payload directory, declaration and checksum manifests. Its payload files are opaque byte streams, and payload manifests do not themselves record directory objects [F4]. Archivist can therefore bag complete pack files while keeping original-directory and metadata semantics in its own entry manifest. It should not claim that BagIt alone preserves empty directories, native streams or application state.

**Preferred experiment:** one BagIt envelope per independently delivered archive selection on a medium. A selection can contain several complete packs. Independent tools validate the bag; Archivist validates the additional pack/entry contract. Avoid one tiny bag per individual source file and avoid a single bag spanning missing volumes.

Do not ship a manifest that looks like BagIt while violating its rules. Either prove conformance with independent validators and identify the supported profile, or call the envelope an Archivist manifest and offer a true BagIt export. Any fetching or network-backed thin-bag mechanism stays outside the default offline recovery contract.

### 4.3 What OCFL does and does not buy

OCFL describes application-independent versioned objects and a storage-root arrangement. Its inventory connects stored content and logical state using digests [F5]. This is valuable for an institutional repository but does not automatically supply per-cartridge completeness, an interrupted LTFS publication protocol or independent file restore from one removable pack. Borrow the distinction between content identity and logical paths; keep formal OCFL conformance optional unless a real repository consumer needs it.

### 4.4 Deduplication boundary

Restic's documented repository uses immutable stored objects and packs, while Borg describes a transactional repository with an object graph [F6, F7]. These are good references for identity and indexing. Archivist's default should retain **complete recovery units**: advisory duplicate detection and optional duplicate elimination within a pack are acceptable; mandatory references to a content chunk on an arbitrary other medium are not.

For 3.0, do not implement global cross-archive chunk deduplication. It multiplies placement, loss analysis, retention and media-recovery complexity. Preserve a possible future repository backend behind a separate declared contract. The UI should report identical content and potential space savings without treating identical hashes as proof that another required independent copy exists.

## 5. Proposed layers, identities and version ownership

| Contract | Authority and stable identity | Versioned independently |
|---|---|---|
| Entry record | Original observed name/type/data/metadata and preserved representation; entry ID within observation/pack | Entry schema and preservation profile |
| Pack descriptor | Immutable encoded object inventory, entry-manifest digest, lengths, profile and closure | Pack format version |
| Archive manifest | Exact immutable logical selection and committed pack descriptors | Archive format version |
| Copy manifest | Present pack/object inventory and medium/placement identity for this copy | Delivery/copy format version |
| Publication receipt | Actual completed write/readback scope, binding immutable copy objects | Publication protocol/adapter evidence version |
| Verification receipt | A particular observed validation with method, time, tested scope and reader | Verification result schema |
| Catalogue index/export | Searchable facts derived from immutable records, plus local location history | Catalogue exchange version and DB schema separately |
| Project state | Mutable plans, policy, observations, jobs, reservations, local source/target bindings | Project database version |
| Operation intent | Frozen effective requested action and references; never a permanent permission | Operation protocol version |
| Tape transport | Sequential grouping, media sequence and physical boundaries | Transport format and native adapter contract |

Use UUIDs for semantic identity where an object must be named before its bytes exist; use an algorithm-tagged digest plus exact length to identify immutable stored bytes. The digest of an entire manifest file is its byte identity, without trying to include that digest inside the same file. A user label is mutable catalogue presentation, not a substitute for identity.

Do not include source absolute paths, workstation usernames, original drive letters, device-node names, command history, local approval grants or recovery secrets in the public archive by default. Where historical location aids provenance, make it an explicit private or selected metadata field and show its disclosure at review. A stable source ID and chosen restore namespace are sufficient for normal decoding.

### Partial acquisition and immutable archive generations

Offline source A may be built while B is unavailable. Packs can be sealed and verified independently before a final archive manifest exists. The project retains expected plan scope. An immutable published manifest must state its actual selected entries and packs, excluded/failed entries and any unmet planned obligations.

Proposed identity rule: `archive_id` identifies one immutable sealed generation, while an optional separate `collection_id` groups related generations. Additional packs, changed selection, changed preserved names/metadata or changed encoded pack references create a new archive ID and manifest, with parent-generation lineage; they never edit the manifest already shipped on a cartridge. Copies, catalogue derivations and verification receipts bind both the generation ID and exact manifest digest. A catalogue display-label or current-location change does not alter archive identity. An ID may be allocated before sealing, but its definition becomes immutable when sealed. A human collection label can group those generations. The physical-copy manifest may contain only a selected subset of a final archive; that subset is complete for its own declared delivery scope while explicitly incomplete for the full archive. No single `COMPLETE` field may stand for all three meanings.

## 6. Proposed directory and file layout

All names and levels in this table are proposed. The prototype must compare the usability and overhead of the extra envelope directory with the simpler manifest alternative.

| Proposed path within an independently delivered selection | Contents and rule |
|---|---|
| `bag/bagit.txt` | BagIt version/encoding declaration. |
| `bag/manifest-sha256.txt` | Digest list covering the actual payload files in this delivery. |
| `bag/tagmanifest-sha256.txt` | Hashes of tag metadata required by the selected BagIt profile; no circular self-hash. |
| `bag/archive.json` | Immutable archive-generation definition; identical across copies of that generation. |
| `bag/copy.json` | Copy ID, referenced archive-manifest digest, actual present packs and intended scope. |
| `bag/README.txt` | Short human instructions, prerequisites, expected media and fidelity boundaries. |
| `bag/recovery/FORMAT.md` | Frozen compact contract text and links/names of standard decoders; useful offline. |
| `bag/recovery/recover.pyz` | Deterministic standalone recovery capsule candidate; no installed Archivist dependency. |
| `bag/data/packs/<pack-id>/pack.json` | Complete pack descriptor and data/metadata closure. |
| `bag/data/packs/<pack-id>/entries.jsonl` or `.jsonl.gz` | Streamed authoritative entry metadata; independently hashed. |
| `bag/data/packs/<pack-id>/payload.tar`, `.tar.gz` or `.tar.zst` | Ordinary file and directory representation. |
| `bag/data/packs/<pack-id>/streams.tar` or agreed stream object | Optional required native streams, safely named and separately hashed. |
| `bag/data/packs/<pack-id>/parity/*.par2` | Optional protection of the stored objects; optional for normal complete recovery unless a repair is requested. |
| `bag/catalogue.sqlite` | Optional derived offline index, separately identified as a cache; never required for restoration. |
| `commit.json` | Written last outside the immutable bag; binds copy inventory and completed readback. Not part of a hash cycle. |

The outer directory can have a human label plus shortened ID, but any truncation is presentation only. Generated internal identifiers use a conservative portable character alphabet and do not rely on filesystem case sensitivity. Ordinary filenames should remain familiar inside TAR for common portable names.

Keeping `commit.json` outside `bag/` separates storage publication from format validation: a generic BagIt validator validates the delivered bytes; Archivist determines whether its own copy operation completed. An interrupted copy can contain a valid independently recoverable pack without being a completed copy. Recovery can inspect that evidence and restore a fully validated selected scope while reporting incomplete publication. It must not silently promote the whole copy or relax target-write and content-validation rules.

### Recovery aids should not become data hostage dependencies

Hash the supplied README, format text and reader, and report changes clearly. The pack descriptor's core data requirements should not make original content undecodable merely because an optional HTML report or helper executable was lost. A trusted separately installed compatible reader can recover data once the immutable pack/member evidence passes. An untrusted on-media executable is never automatically run during inspection. Static HTML is a convenience view, not authority.

### Simpler fallback envelope

If the BagIt prototype fails its value gate, keep the same pack structure and use a small immutable delivery manifest with an enumerated object list and known digest algorithm. Provide a true BagIt export for interoperability. Do not permanently maintain both envelope variants as arbitrary user choices. Record the chosen reason, example corpus and independent validation in the archive ADR before 3.0 beta.

## 7. Pack and entry field dictionary

The tables below are a proposed data dictionary, not final JSON Schema. All final schemas must define bounds, required/optional fields, null semantics, enums, extension handling and error behaviour.

### 7.1 Pack descriptor

| Proposed field | Type/meaning | Decision |
|---|---|---|
| `format`, `version` | Stable kind string and integer major format version | Independent of software version. |
| `pack_id` | Opaque stable pack identity | Identity is not a filesystem path or display ordinal. |
| `entry_schema` | Entry-record schema identifier/version | Readers refuse unsupported required semantics. |
| `profiles` | Required preservation/encoding profiles | Exact list, distinct from optional hints. |
| `objects` | Role, safe relative path, encoded length, algorithm and digest per required stored object | One closure function for copy, verify, parity, capacity, export and restore. |
| `entries` | Reference to streamed entry manifest, record count and digest | No giant embedded per-file array. |
| `logical_bytes` | Ordinary file-stream bytes | Exact decimal string at JSON/JS boundary. |
| `metadata_stream_bytes` | Bytes of additional named/native streams | Never hidden in ordinary logical-byte count. |
| `decoded_bytes` | Actual TAR/object decode length | Decoder budget and framing evidence; not guessed from compression ratio. |
| `file_count`, `directory_count` | Declared logical members, with separate scaffolding count | Exact once; reproducible totals. |
| `source_refs` | Stable source/observation identity and chosen namespace | No mandatory absolute source root. |
| `consistency` | Live per-object, owned frozen snapshot, or other named observed basis | Does not imply simultaneous consistency across sources. |
| `producer` | Product version and optional source/build provenance | Descriptive, not reader-selection authority. |
| `created_at` | UTC RFC 3339 creation event | Distinguished from source timestamps and content identity. |
| `extension_records` | Explicit registered extension references | Unknown required extension blocks its affected operation. |

Do not include `verification: DECODE_VERIFIED` as a permanent self-certifying property. A descriptor can state it was produced under a particular contract; a separate immutable verification receipt records what was actually checked, when and by which reader. The data must pass validation again on recovery.

### 7.2 Entry record

| Proposed field | Type/meaning | Boundary |
|---|---|---|
| `entry_id`, `parent_id` | Stable identifiers within the recorded source/selection | Parent graph acyclic, bounded and source-consistent. |
| `kind` | File, directory, optional declared link type, or explicitly preserved metadata-only unsupported object | Required profiles define permitted kinds. |
| `source_id`, `namespace` | Origin identity and the sealed recovery namespace/path mapping | Immutable for this archive generation. Local catalogue display labels are separate and mutable; a different restore root is an explicit recorded target mapping, not a manifest edit. |
| `name_encoding`, `name` | Original source segment representation: Unicode or reversible raw-byte encoding | No silent Unicode normalization or replacement characters. |
| `display_name` | Optional non-authoritative human rendering | Never used to authorize or select a target path. |
| `payload_path` | Safe path used in TAR representation | Distinct from native source name; mapping declared. |
| `size_bytes`, `sha256` | Ordinary data-stream length/hash | File content only, not the container or metadata. |
| `times` | Actual observed timestamps, units and precision | Unsupported timestamp absent with reason; no fabricated zero. |
| `mode` / `metadata_ref` | Explicit profile fields and separate native metadata references | POSIX bits are not Windows ACL fidelity. |
| `streams` | Native stream kind/name, object reference, exact length and digest | Raw stream names never become arbitrary output paths. |
| `hardlink_group`, `link_target` | Only in independently qualified link profiles | Link topology is not inferred from equal hashes. |
| `sparse_map` | Optional qualified extent representation | Logical bytes verified; unsupported target receives explicit policy. |
| `captured`, `omitted`, `unsupported` | Bounded structured profile result/omission ledger | Empty must mean observed empty, not unobserved. |
| `ownership` | Logical member or repeated ancestor scaffolding | Repeated directory metadata cannot double-count logical membership. |

Small attributes may be base64 within bounded records. Large streams belong in streamed external objects. Avoid inline unbounded base64 payloads. Do not import arbitrary SQLite fields verbatim into a durable archive contract.

### 7.3 JSON, integer and hash conventions

Prefer ordinary UTF-8 JSON for small records and UTF-8 JSONL for entry streams. A lossless raw-name representation must be explicit where a source name is not representable as valid Unicode. Use unique keys and explicit bounded fields, no NaN/infinity, no surprise coercions. Large byte counts and high-resolution timestamps use precisely defined decimal strings where necessary for JavaScript and cross-language exactness.

Hash immutable files as their exact stored bytes. This avoids requiring semantic reserialization just to verify a delivered object. If operation/selection hashing needs canonical JSON, select an actual canonicalization profile and conformance tests. RFC 8785 JCS requires specific numeric handling and preserves strings rather than performing Unicode normalization; high-precision values can use strings [F8]. Merely sorting keys in a Python serializer is not a sufficient interoperability claim.

Use SHA-256 as the required interoperable fixity baseline. Permit additional hash algorithms only with explicit domain and algorithm tags, without making the basic decoder depend on a less widely available hash. A digest plus a manifest does not authenticate an unknown producer; optional signatures need a separately specified trust and key-management policy.

## 8. Names, metadata and self-contained closure

### 8.1 Preserve original identity; choose a realizable target representation

Source-name representation, safe archive object names, human display, and target filesystem names are four different concerns. Preserve exact original segments first. The payload mapping should retain readable names where portable and use a deterministic collision-free escaped or opaque representation for exceptions. Escape the escape mechanism itself; include mapping records; do not allow two distinct source names to map to the same payload name. Freeze the algorithm with cross-platform vectors before a writer exists.

Target preflight must evaluate the selected target's actual name rules, normalization behaviour, length limits, case comparison and reserved names. A strict restore either preserves the requested names or refuses the incompatible selection before publication. A portable restore uses the explicit recorded mapping and emits a mapping report. An operator-approved rename is a recovery transformation with provenance, not an unrecorded “fix”.

When source names cannot be reconstructed natively on the chosen target, ordinary TAR extraction still recovers content under the portable mapping. It must not claim native path fidelity. GUI search should show the original display path, the intended target path and any collision/loss before writing.

### 8.2 Replace routine cross-pack directory dependencies

Each pack should carry required ancestor directory metadata for its own entries. Mark that metadata as shared scaffolding with a stable original-directory identity. Single-pack restoration can create an intelligible tree without another pack's “directory metadata package”. Whole-archive restore combines matching ancestor records and refuses inconsistent definitions.

Empty directories remain explicit entries and can be present in a directory-only pack. If the same directory occurs in multiple packs, only its declared logical owner counts for archive totals; repeated scaffolding is overhead. Capacity accounting charges the repeated bytes on each delivery. This trades small measured duplication for much better independent recovery.

For hard links, the first portable profile may preserve full logical bytes and record the relationship as evidence while declaring that exact topology is not applied. A qualified topology profile should keep a group in one recovery unit where feasible. Avoid cross-volume hard-link references until dependency placement and missing-media recovery are proven.

### 8.3 Native metadata decision

Retain the bounded explicit intent of current Apple/Windows/POSIX profiles. Broaden only through named adapters and conformance corpora. Native attributes, resource forks and ADS should be preservable as ordinary bytes with clear mappings. Prefer testing a `streams.tar` container with safely generated member names, so independent tools can at least extract the raw streams. Compare it with the existing single binary stream object: TAR may have more header overhead for many tiny streams; the binary representation may be simpler/faster to seek but needs custom offset closure. Record measured tradeoffs before choosing one.

The selected profile must state whether it captures owner/ACL, creation time, flags, xattrs, forks/ADS, link topology, sparse allocation or encryption-specific state. “Full metadata” is not an acceptable unqualified value. Native application, portable representation and explicit loss are distinct restore modes. Restoring a Windows ADS into a sidecar on exFAT preserves exported stream bytes but does not restore NTFS semantics.

## 9. Compression, random access, parity and encryption

### 9.1 Compression policy

Keep plain TAR, gzip and Zstandard as explicitly selected qualified codecs. Zstandard consists of independently decodable frames under its published format [F9]; an arbitrary `.tar.zst` does not automatically have a random-access index. Start with ordinary complete streams. No external dictionary unless the dictionary is embedded or included in the pack's mandatory object closure and independently tested; simplest first release forbids external dictionaries.

Proposed task presets: **Portable** uses broadly supported TAR/gzip; **Fast archive** uses a qualified packaged Zstandard decoder/encoder at a measured moderate level; **Already compressed** uses plain TAR unless a bounded sample shows worthwhile savings. The exact default and level are a benchmark decision, not a qualitative promise that one codec wins every workload. Never silently substitute another codec when a decoder/tool is absent. Both producer and independent recovery prerequisites must be visible before build.

Pack target size is an operational choice. Benchmark representative 64 MiB, 1 GiB, 4 GiB, 16 GiB and 64 GiB targets, subject to actual target limits, without asserting any is globally optimal. Evaluate compression, time to selected-file recovery, memory, restart redo, metadata overhead and tape streaming. Avoid mixed independent compression inside one stream unless the profile and interoperability tests support it.

The current [planning policy](https://github.com/Julesc013/archivist/blob/ca57919a299b042419be5eff05f89d0bdeffba37/source/planning.py) defaults to a **10 GB minimum, 100 GB target and 200 GB maximum**, in decimal bytes. They are logical grouping thresholds, not measured encoded sizes. Those defaults deserve a direct challenge: retrieving one small file from a large compressed pack can require extensive sequential decoding and a substantial scratch/redo budget. Include the current 100 GB target as a comparison point. Measure both a small-file recovery near the start and near the end of the stream, cold and warm reads, and interrupted retry costs. A good tape transfer group can contain multiple smaller independent packs; one fast sequential transfer need not equal one huge compression/recovery unit.

### 9.2 File-level restore is required; constant-time restore is not implied

Add file/folder selection against the entry index. The reader verifies the full selected stream boundary and emits only selected members plus required metadata. With whole-pack compression, it may need to decode preceding or complete pack content. The UI must show estimated bytes/media that must be read, not promise that restoring a 1 KiB file reads only 1 KiB.

If random restore latency proves unacceptable, compare smaller independently compressed packs, a qualified ZIP64 profile and a seekable-Zstandard profile. Keep any seek index derived and rebuildable from the authoritative stream, and treat untrusted offsets as hints until checked against content framing. Do not add a bespoke indexed binary format solely for cosmetic speed.

### 9.3 PAR2 remains an optional standard repair aid

Use PAR2 through a maintained qualified implementation; the official project describes verification and repair of arbitrary file sets [F10]. Protect the actual immutable objects that will be stored, including required metadata. A chosen parity percentage is neither a universal probability-of-recovery promise nor a replacement for independent copies. Measure block sizes, generated footprint, compute time and memory. Repair only an owned new copy, then run ordinary complete verification. Missing parity does not prevent recovery of undamaged required payloads; the report must state reduced repair capability.

### 9.4 Encryption is a separate qualified profile

Use the published age format and a qualified implementation, following the project's existing encryption design direction [F11]. Encrypt a complete private recovery unit after compression. Keep original paths, content hashes, notes, native metadata and private catalogue fragments inside the encrypted boundary; the outside reveals only the explicitly documented minimum. Do not include keys or secret passphrases in invocation text, URLs, reports or archives.

An encrypted unit needs verified independent decryption and inner recovery before publication. Parity, if used, protects stored ciphertext and required public envelope. Recipient changes create new ciphertext and lineage; they do not revoke access to old copies. An actual recovery-key drill and declared plaintext scratch/staging policy are release gates. No custom encryption or home-designed key wrapping.

Encryption must not postpone the ordinary format freeze indefinitely. Design the extension boundary in 3.0; ship the encrypted profile only when the key-custody and recovery gates pass. If it is not ready at 3.0, mark it unsupported rather than silently ship an unfinished checkbox.

## 10. Physical media, LTFS and spanning

### 10.1 One logical archive, several physical placements

An archive manifest defines all selected pack identities. A copy manifest defines which complete packs are physically present and their local object names. A media catalogue records where copies were last observed, distinct from current presence and verified independence. Repeat the small archive manifest and pack-local recovery material on every independently usable medium. A missing tape must produce a precise missing-pack/file set.

The first 3.0 transport should allocate **complete packs** to media using actual encoded lengths plus metadata, filesystem/filemark costs and reserve. Source re-read and compression occur on explicit staging, not while an uncertain cartridge write is already underway. Unknown capacity or per-file limit remains unknown; it never becomes zero overhead or an optimistic fit.

### 10.2 LTFS is a filesystem transport, not the archive format

SNIA's LTFS specification defines a tape volume with data and index partitions [F12]. Archivist must still qualify its filesystem driver/host workflow. Keep local mutable control, working database, queue, temp files and random rewrite state off LTFS. The LTFS destination receives immutable complete objects in sequential order, then a bound final publication record. Finalization, index persistence, unmount/reload and fresh readback are separately recorded observations.

**Dedicated LTFS sealed staging** means a bounded local spool produces complete verified packs and appends them to the tape destination while working metadata stays on local disk. It must not mean running the existing mutable disk build directory directly on LTFS. A file-backed FUSE fixture proves application logic and selected driver paths, not cartridge/HBA reliability.

### 10.3 Raw tape remains an optional adapter

Retain standard outer TAR files wherever feasible for bootstrap and complete delivery groups. Drive block mode, filemark synchronization, tape-file location and end-of-media behaviour are native adapter concerns. No universal file offsets or cross-OS tape promises. A failed write can have an uncertain physical tail; pause and reconcile rather than replay based on a stale local counter. Physical support needs named HBA/drive/firmware/driver/media and independent reload/readback evidence.

Manual media changes are the first supported custody model. Robotics introduces a separate inventory/move/custody state machine and actual hardware gates. Keeping a layout diagram for that future adapter is sufficient; a speculative robot abstraction should not complicate every ordinary disk operation.

### 10.4 One-drive tape-to-tape migration

The workshop may have only one compatible tape drive. The product must support an explicit **source cartridge → local spool → destination cartridge** schedule, rather than assume simultaneous source and destination access. This is also useful when source and destination require different host adapters.

1. Read and record the source cartridge identity and catalogue using the source role; select complete required pack closures and freeze the migration plan.
2. Reserve a bounded local spool large enough for at least one independently copied group plus its metadata, verification state, temporary output and stated reserve. Report the minimum requirement if no complete group fits. Do not silently increase capacity, split an undeclared object or delete retained data.
3. Read one or more groups from source into owned spool paths and verify their exact encoded bytes and required metadata. Record source identity, manifest/pack digests, scope and spool ownership. A logical source directory that needs new compression is a separate archive-build task; an existing sealed archive should normally copy unchanged.
4. Ask for source removal and the exact selected destination cartridge. Reobserve drive and medium identity, write-protection, mount and capability state. The destination receives fresh operation-specific authority; an old source binding or matching device-node path conveys none.
5. Write and verify the staged groups, complete the destination publication protocol and record its actual finalization/reload evidence. A failed or uncertain tail leaves the spool intact and the job waiting for reviewed reconciliation.
6. Release or retain the owned spool only under the explicit chosen policy and verified copy requirement. If additional source groups remain, request the original source cartridge, verify its identity again and repeat. Minimize cartridge swaps by filling the allowed spool with complete groups, but never pretend a one-drive setup can perform simultaneous tape reads and writes.

The interface should show the current cartridge, expected next cartridge, groups safely staged, groups committed, spool free/reserved bytes, pending source coverage, and the precise reason it is safe or unsafe to reclaim space. Moving a cartridge is an operator action that must be confirmed by observed identity, not a button that instantly changes storage truth. The same drive used for both cartridges is a shared dependency; separate cartridge identities alone do not establish independent-controller/drive qualification.

For mismatched tape generations, explain the compatible source and destination drive requirements before starting. If one drive cannot read the source and write the destination generation, plan a host/drive handoff through the same verified spool; do not claim software can remove the hardware requirement.

### 10.5 Spanning is a feature with an unavoidable recovery cost

Prefer smaller whole packs first. If one source file exceeds a target's maximum file size or a cartridge, offer a clearly declared segmentation profile, a different target, or explicit refusal. Do not silently exclude it. The segmentation profile needs a standalone reassembler before the writer is accepted.

Each segment requires object identity, ordinal, exact offset/length, segment digest, full encoded object length/digest and required set/media information. Recovery checks exact coverage, no conflicting ranges and the final whole-object digest before decoding or publishing. A missing segment makes its dependent object unavailable while complete unrelated packs remain usable. Every segment carries enough bootstrap identity to identify what is missing.

Do not present split compressed fragments as independently extractable TAR archives. For a larger file that must be partly recoverable without every segment, a separately designed extent/chunk preservation profile is necessary and must disclose its fidelity. Whole-object spanning and independently recoverable file extents are different promises.

## 11. Verification and restoration evidence

Use explicit, composable checks rather than one “verified” boolean:

| Check | Establishes | Does not establish |
|---|---|---|
| Structure/metadata | Known profile, well-formed records, resolved references and consistent membership | Payload bytes are intact. |
| Stored-object hashes | Actual encoded objects match the supplied manifest | Authenticity of an unknown manifest or decoded semantics. |
| Decoded content | Logical streams, metadata and framing agree with declared entry records | Target file writes succeeded or persisted. |
| Restored-file readback | Newly written selected bytes/metadata match requested policy | Independent physical medium or future durability. |
| Reload readback | Named copy can be read after an observed disconnect/reload | Every future drive can read it or all device fault modes are covered. |
| Independent reader/host | Decoding does not rely on producer workspace; exact named implementation/host succeeded | All operating systems, metadata profiles or media are qualified. |
| Signature validation, if present | Signature verifies under an explicitly trusted key and policy | Source truth, current key custody or benign payload. |

Every receipt identifies the manifest/object digests, selected scope, validator version, actual host/adapter where applicable, observed time, outcomes and excluded checks. An operator-entered “after remount” label is not independent evidence of a device event. Historical successful verification is not current availability. New reports append evidence; they do not edit the immutable payload descriptor to claim perpetual validity.

### Independent recovery architecture

Build one small `recoverlib` package used by the main application and deterministically assembled into a standalone capsule. Keep data parsing, profile validation, codec handling and safe extraction in it; exclude the project database, UI, jobs and device discovery. A `.pyz` capsule is a packaging candidate, not a requirement that every recovery host have a specific full application install. Evaluate a readable source bundle and platform packaging as well.

The bootstrap must explain three levels: ordinary tool extraction for file content; full Archivist profile verification with the independent reader; and native metadata application on a supporting host. None automatically executes code from media. Preserve the reader source/spec and trusted digest outside the medium where the operator needs authenticity assurance. Define how future readers learn profile support without recognizing a particular historical helper's command-line flags.

The restore service always works in an explicitly selected, owned new target and scratch area. Single file, directory, pack and collection are selection scopes of one service. It preflights exact target names/capabilities, streams required media, records valid partial progress, verifies the selected output, applies restrictive metadata in the specified order, and publishes without replacing existing user paths. Cancellation preserves truthful owned partials and the primary error.

## 12. Catalogue, project and operation exports

### Catalogue

Build a local indexed SQLite catalogue from pack descriptors and entry manifests. Index source, original path/name, file kind, logical size, timestamp with observed precision, known digest, archive/pack identity, media references, preservation profile and verification history. Support offline results, missing-media lists and selected restore planning. Availability and current filesystem evidence must be refreshed explicitly; a search result never runs a device probe implicitly.

Ship an optional readonly catalogue snapshot for convenience, with its derivation manifest digests and schema version. Treat it as a cache. If it is unavailable, old, unsupported or damaged, rebuild from entry manifests without reading entire payloads. A catalogue export must describe whether it includes all entry records, package-only summaries or media locations. Do not call a package-only index a file catalogue.

### Project export

A project snapshot is valuable for resuming work and auditing plans, but is not an archive of source data. Give it a separate exchange type. Freeze a consistent SQLite backup through SQLite's supported backup machinery, validate it, seal the envelope and explicitly revoke imported authority, current attachments and pending automatic execution. SQLite documents its backup API for producing a consistent database copy [F13]. Never copy an arbitrary active DB file and assume consistency.

This is a one-time V2→V3 working-schema reset. Before stable 3.0, define future supported upgrade transitions or explicit export/rebuild paths, consistent backups, interruption recovery, unsupported-newer-version refusal without writes, and preservation of retained project evidence. A working-schema upgrade must never require rewriting immutable archive artifacts.

The first new writer starts a fresh project schema. Optional old-format conversion is a separate command/tool with a one-way typed export. It does not preserve obsolete tables or force the new schema to model an old “snapshot” observation as a filesystem snapshot. Keep imported external archive identity separate from locally acquired source/plan records.

### Operation intent and reports

An `operation.json` is a small typed frozen request: action/version, effective parameters and origins, exact immutable selection references, intended role targets, expected observations and relevant policy. It carries no reusable approval grant. The CLI can accept a file directly, reducing unreadable base64 or shell-escaped inline JSON. Reviewing or copying it is passive; execution repeats normal local identity checks and approval. Record observed results separately. Redacted exports hide private host paths and identifiers while preserving meaningful relationships.

## 13. Required experiments before format freeze

These are prospective acceptance experiments, not claims that they have run. All fixtures use owned disposable data or test media. Report the exact source, host, filesystem, driver, tool versions, corpus and result. An unavailable test stays unavailable; an unrelated harness error is inconclusive.

| ID | Experiment | Required observable result / decision |
|---|---|---|
| FMT-01 | Build common portable directory trees, empty directories and metadata-only roots | Ordinary TAR tools and independent reader recover exact logical bytes and expected directory names. |
| FMT-02 | Cross-tool PAX corpus with GNU TAR and libarchive/bsdtar plus Archivist | Actual supported fields agree; divergent metadata interpretations are excluded or documented in a named profile. |
| FMT-03 | Names corpus across Linux, Windows and macOS targets | Exact raw-name retention, deterministic portable mapping, collision reporting and strict refusal before final publish when unsupported. |
| FMT-04 | BagIt envelope vs thin delivery manifest | Independent validator agreement; streamable validation; measured envelope byte/file overhead; no circular seals or mandatory network fetch. Record adopt/reject decision. |
| FMT-05 | Entry-manifest bounds and million-entry catalogue | Bounded RSS and scratch, deterministic index rebuild and query pagination; not merely a synthetic count assertion. |
| FMT-06 | Codec and pack-size matrix on mixed text, media and tiny-file corpora | Actual bytes, wall time, RSS, recovery IO, seek time and redo cost; choose defaults using observed workload tradeoffs. |
| FMT-07 | File/folder selection within one compressed pack and across media | Correct selected bytes/metadata only, explicit required-media list and honest bytes-read accounting. |
| FMT-08 | Repeated ancestor closure | One pack restores its tree independently; whole-set merge rejects inconsistent ancestors and counts shared scaffolding correctly. |
| FMT-09 | Stream representation comparison | Existing concatenated stream layout vs TAR-member layout preserves exact Apple/Windows stream bytes and name mappings; measure overhead, seek and repair complexity. |
| FMT-10 | Copy the same manifest to two different attachment paths/media | Archive/pack bytes and identities unchanged; only physical-copy evidence differs; no inherited grant. |
| FMT-11 | Process interruption at defined build/publication boundaries | Owned partials remain distinguishable, last complete pack recoverable, no completed-copy claim without the bound receipt; deterministic reconciliation. |
| FMT-12 | Restore after removing source/workspace/application | Published independent reader and conventional decode paths succeed for their declared scope. |
| FMT-13 | Missing optional HTML/helper/index/parity, intact required payload evidence | Useful independently validated recovery remains possible; missing convenience/repair capability reported, not mistaken for missing data. |
| FMT-14 | Missing required pack/stream/metadata or inconsistent selection | Precise missing closure and loss report; no false complete recovery. |
| FMT-15 | LTFS file-backed driver lifecycle and named physical tape pilot | Native output/finalization/reload facts recorded separately; physical claims only for exercised stack. |
| FMT-16 | Standalone reassembly for optional spanning | Exact complete-object coverage and hash before decode; independent intact packs remain recoverable when another object lacks a segment. |
| FMT-17 | Optional PAR2 recovery on an owned damaged copy | Repaired stored objects pass normal verification; resource and overhead evidence retained. |
| FMT-18 | Optional age profile with an independently held recovery identity | Authenticated decrypt, exact inner recovery and no secret/private metadata leakage into public envelope or routine reports. |
| FMT-19 | Project/catalogue import with all paths stale | History remains usable; no execution resumes or external writes occur without new explicit binding/review. |
| FMT-20 | Two independent standard-container/codec readers plus external profile/output oracles | Ordinary payload extraction agrees through independently implemented readers; externally authored name/metadata fixtures and restored-output comparison validate the Archivist profile. The standalone capsule separately proves independence from the producer environment; sharing recoverlib is not a second parser implementation. |
| FMT-21 | Size and integer precision boundary corpus | Python/JS/JSON/SQLite round-trip exact bytes, timestamps, IDs and choices; no silent coercion. |
| FMT-22 | Partial build manifest generations and later completion | Existing shipped generation immutable; later manifest lineage and total selection closure accurate; no duplicate logical membership. |
| FMT-23 | One-drive source-to-spool-to-destination migration | Correct cartridge required at each stage; spool capacity is hard bounded; no released group before required destination evidence; interruption preserves useful staged work. |

## 14. Release decisions and exit criteria

### Final 2.4.3

Keep existing format bytes, readers and contracts intact. Address concrete validation/UI/qualification quality issues and document boundaries accurately. Strengthen readers and harnesses only with evidence and regression tests. Do not rename markers or replace schemas in a maintenance patch. Do not spend the final V2 release implementing an intermediate custom format.

### Transition experiments in 3.0 prereleases

An optional stable 2.5 is limited to separately approved lasting compatible value; incompatible experimental formats belong in 3.0 prereleases.

One owned disposable vertical slice: source observation → selected plan → new pack → manifest → two local delivery copies → offline file catalogue → selected standalone restore. Compare BagIt/thin envelope and native-stream alternatives; publish the data dictionary, corpus and decision log. Experimental data must be visibly labelled, and the application must not silently open an old workspace as a new one.

### Stable 3.0

Freeze after the common format, names, numeric semantics, self-contained closure, independent recovery, file selection and publication tests pass. Carry optional encrypted/spanning/raw-tape profiles only if their own gates pass. Ship only implemented writer profiles and explicit capability detection. Keep the project usable for ordinary mounted filesystems if a specialist adapter is unqualified; scope claims precisely.

The archive contract needs a maintenance policy before the first real production user: what is required to preserve readers, how obsolete codecs are detected, how manifests are exported, how a future repack retains lineage, how new feature versions are introduced, and how documentation/tests stay with immutable sample files. No claim of a “perfect custom format” can replace this continuing obligation.

## 15. Unresolved choices that need evidence, with recommended defaults

| Choice | Recommended provisional decision | What would justify changing it |
|---|---|---|
| Primary payload | PAX TAR with limited agreed profile | ZIP64 prototype materially improves an accepted recovery workflow without reducing independent fidelity. |
| Envelope | Prototype BagIt delivery units first | Thin manifest wins measured simplicity/interoperability tradeoff; retain optional BagIt export. |
| Manifest records | UTF-8 JSONL with explicit exact numbers/names | Alternative has substantially better bounds and independent tooling; no binary encoding merely for fashion. |
| Native streams | Prototype standard TAR members; compare existing binary closure | Proven tiny-stream overhead/seek/readback difference outweighs open-tool benefit. |
| Pack size / compression | Presets plus measured moderate defaults, all choices frozen in plan | Actual target/corpus performance and recovery latency results. |
| Common path mapping | Familiar portable names with explicit collision-free exceptional mapping | Uniform opaque paths are needed to guarantee a specified source domain; accept loss of human direct browsing only deliberately. |
| Global dedupe | Deferred; independent pack closure | Explicit repository use-case and dependency-aware retention/media design. |
| Optional AP20 reader | Separate minimal reader/tool, if low maintenance cost | No actual demand or it constrains new core: omit from default distribution and reference historic release. |
| Encryption/spanning | Separate qualified extension profiles | Accepted immediate workflow makes them mandatory before 3.0 and resources/evidence are available. |
| Physical raw tape/robots | Qualified adapters, manual first | Actual hardware evidence, ownership/custody tests and independent recovery. |

These decisions are intentionally few. The implementation should converge on one default model and one authoritative set of contracts rather than expose every architecture experiment as a permanent user setting.

## 16. Primary references and limits

Accessed 6 December 2026. Reference summaries are deliberately brief; all Archivist recommendations and proposed schemas are original engineering proposals. No external document establishes that the proposed implementation works.

- **F1 — GNU TAR format documentation:** [Basic TAR / PAX headers](https://www.gnu.org/software/tar/manual/html_node/Standard.html). Supports standard-container discussion; not a promise of all OS metadata equivalence.
- **F2 — libarchive:** [Official project and supported formats](https://www.libarchive.org/). Independent TAR/PAX/ZIP implementation for cross-tool checks.
- **F3 — ZIP APPNOTE 6.3.10:** [PKWARE specification](https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT). Refer to the published document; no copied specification text is included here.
- **F4 — BagIt:** [RFC 8493](https://www.rfc-editor.org/rfc/rfc8493.html). Outer packaging and fixity, not filesystem preservation or job state.
- **F5 — OCFL:** [Version 1.1 specification](https://ocfl.io/1.1.0/spec/). Object/version layout and inventory; a separate repository choice.
- **F6 — restic:** [Official design reference](https://restic.readthedocs.io/en/stable/100_references.html). Immutable blob/pack repository reference.
- **F7 — Borg:** [Official data structures](https://borgbackup.readthedocs.io/en/stable/internals/data-structures.html). Transactional repository reference.
- **F8 — Canonical JSON:** [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html). Exact canonicalization and numeric/string constraints.
- **F9 — Zstandard:** [RFC 8878](https://www.rfc-editor.org/rfc/rfc8878.html). Published compression format; informative RFC, not an Internet Standards Track specification.
- **F10 — PAR2 implementation:** [Official par2cmdline project](https://github.com/Parchive/par2cmdline). File verification/repair reference; not a generic durability guarantee.
- **F11 — age:** [Published age format](https://c2sp.org/age), resolved during research to versioned document `age@v1.1.0`. Use a pinned compatible implementation and its official test corpus before claiming support.
- **F12 — LTFS:** [SNIA LTFS Format v2.5 technical position](https://www.snia.org/sites/default/files/2025-03/SNIA-LTFS-Format-v2.5-Technical-Position.pdf). Data/index partitions and interoperability context, not physical qualification of this project.
- **F13 — SQLite:** [Online Backup API](https://sqlite.org/backup.html). Consistent working-database snapshot/export; not an archive data-format requirement.

No format prototype, decoder implementation, physical-media exercise or performance benchmark was executed for this proposal. The current source/contracts were read; current official format and implementation references were consulted. Exact helper, record, marker and database inventories are in the neighbouring annexes. Final decisions about defaults, bounds and optional profiles remain contingent on the enumerated acceptance experiments.
