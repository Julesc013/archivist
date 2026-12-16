# Archivist 2 contracts

The [3.0 Beta 1 plan](../plans/3.0/README.md) describes proposed 3.0 contracts. Use the documents below for installed 2.x behaviour.

These contracts define the **2.x implementation**, retaining valid earlier
archive/recovery contracts. Spec 09 separates implemented complete-group transport
from deferred spanning/robotics; spec 10 remains an unimplemented design. A requirement is not evidence of
passing qualification: consult [validation](../validation/README.md) and the
[root acceptance backlog](../../TODO.md) together.

These are the current V2 contracts. The [compatible 2.x delivery plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.4/compatible-2x-delivery-plan.md)
preserves them through stabilization and additive feature releases. New contracts
must be explicitly versioned and qualified; file input and portable handoff are separately versioned in spec 24;
qualification remains source-specific. The [3.0 design](../plans/3.0/README.md) is active on dev. The [implementation agreement](../plans/3.0/Implementation.md)
keeps the V2 reader and safety contracts as controls.
Preserve historical requirements, readers and release evidence.

| Contract | Contents |
|---|---|
| [01 Object model](01-object-model.md) | Identities, observations, revisions, artifacts and replicas |
| [02 Preservation](02-preservation.md) | Included bytes and metadata; explicit losses and limits |
| [03 Archive and evidence formats](03-bundle-format.md) | Seals, independent recovery, scope and compatibility |
| [04 Safety](04-safety-rules.md) | Preflight, publication, cancellation, paths and local HTTP |
| [05 Capacity and planning](05-capacity-and-planning.md) | Byte accounting, limits, dependency closure and determinism |
| [06 Public operations](06-operations.md) | Shared application/CLI/HTTP interface and evidence states |
| [07 Extension lifecycle](07-extension-lifecycle.md) | Snapshots, device observations, replica events and optional tools |
| [08 Publication and qualification](08-publication-and-qualification.md) | Mounted-LTFS commit protocol and release-evidence rules |
| [09 Sequential transport and future libraries](09-raw-tape-design.md) | Implemented whole-group format/experimental Linux adapter; deferred segmentation/robotics and qualification |
| [10 Encryption — design only](10-encryption-design.md) | Proposed external format, custody, exposure and independent recovery |
| [11 Storage capabilities](11-storage-capabilities.md) | Read-only observations, safe output, multi-disk continuation and measured media handoff |
| [12 Settings and acquisition](12-settings-and-acquisition.md) | Typed atomic defaults, revision checks, immutable job options and explicit indexed coverage policy |
| [13 Workspace evolution](13-workspace-evolution.md) | Verified schema migration, media attachments and imported authority revocation |
| [14 Durable local jobs](14-durable-jobs.md) | Persistent intent, attempts, ownership, event cursors, explicit restart reconciliation and CLI/HTTP parity |
| [15 Media capabilities](15-media-capabilities.md) | Distinct cartridge, recording, drive and transport capability; unknowns and native capacity |
| [16 Staging and artifact locations](16-staging-and-artifact-locations.md) | Shared capacity, immutable reservations, multi-set allocation and retention boundary |
| [17 Explicit staging retention](17-staging-retirement.md) | Owned quarantine/undo, stated replica policy, dependent-job refusal and interruption-safe reclaim |
| [18 Native metadata streams](18-native-metadata-streams.md) | Explicit Apple forks/Windows ADS capture and native/portable/discard independent recovery |
| [19 Package selections](19-package-selections.md) | Immutable bounded selections, identity/digest binding and consistent review/execution membership |
| [20 Archive fleet](20-archive-fleet.md) | External/offline catalogues, immutable replication batches, per-target readback and byte-preserving migration |
| [20 LTFS lifecycle](20-ltfs-lifecycle.md) | Explicit index finalization, observed detachment/remount and current retention evidence |
| [21 Progress-history maintenance](21-history-maintenance.md) | Bounded verified private export before transactional progress compaction |
| [22 Explicit write authority](22-write-authority.md) | Read-only startup, scoped workspace/media consent, exact target identity, explicit scratch and independent-reader/platform limits |
| [24 Portable handoff](24-portable-handoff.md) | Bounded local files, exact portable membership, fresh local bindings and independent copy inventory |
| [23 Operation explanations](23-operation-explanations.md) | Passive shared descriptions, full frozen intent, guarded copy, redaction, current-review separation and observed outcome limits |

MUST denotes an implementation requirement; SHOULD denotes a default with a
documented exception. Stable public contracts follow semantic-version rules;
format/schema versions remain independent of product branding. Unsupported or
corrupt inputs need not remain accepted merely because an older validator missed
them. No contract may turn an estimate into measured or verified evidence.

Operational recovery contracts also appear in the [collection guide](../guides/collection-recovery.md)
and [retention guide](../guides/staging-retirement.md). Every state-changing path
uses the shared application services; the guide is not a parallel implementation.
