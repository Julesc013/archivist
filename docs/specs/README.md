# Archivist 2 contracts

These contracts define the **2.2.0 implementation**, retaining the 2.0/2.1 baseline.
Specs 09 and 10 are unimplemented design contracts. A requirement is not evidence of
passing qualification: consult [validation](../validation/README.md) and the
[root acceptance backlog](../../TODO.md) together.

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
| [09 Raw tape and libraries — design only](09-raw-tape-design.md) | Proposed media state, spanning, robotics and qualification |
| [10 Encryption — design only](10-encryption-design.md) | Proposed external format, custody, exposure and independent recovery |
| [11 Storage capabilities](11-storage-capabilities.md) | Read-only observations, safe output, multi-disk continuation and measured media handoff |
| [12 Settings and acquisition](12-settings-and-acquisition.md) | Typed atomic defaults, revision checks, immutable job options and explicit indexed coverage policy |
| [13 Workspace evolution](13-workspace-evolution.md) | Verified schema migration, media attachments and imported authority revocation |
| [13 Durable local jobs](13-durable-jobs.md) | Persistent intent, attempts, ownership, event cursors, explicit restart reconciliation and CLI/HTTP parity |

MUST denotes an implementation requirement; SHOULD denotes a default with a
documented exception. Stable public contracts follow semantic-version rules;
format/schema versions remain independent of product branding. Unsupported or
corrupt inputs need not remain accepted merely because an older validator missed
them. No contract may turn an estimate into measured or verified evidence.
