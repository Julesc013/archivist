# Archivist 3.0 · decision for the workshop

> **Design update · 16 December 2026.** For the proposed next implementation see the [RC1 design and scope](rc1/README.md). Keep this document as the earlier baseline and retain its applicable acceptance checks.

15 December 2026, Melbourne · Planning decision on dev, based on [061b9067](https://github.com/Julesc013/archivist/commit/061b9067f2e05b2b863dc7b24636064f308f4b56). Product code, on-media formats, published versions and approvals are unchanged.

**Target 3.0 for the redesigned application. Start with a working, compatible scan-to-recovery path. Hold 2.5 promotion and avoid two parallel product builds.** RC1 remains an immutable prerelease. Keep 2.4.4 as the stable release. A small 2.x correction or RC2 is justified only for an identified near-term need that can keep all its contracts. No retirement, release or migration is implicit.

The earlier [RC2 work order](../2.5/rc2-reset.md) remains the source of the first fixes, [grouping rules](../2.5/rc2-packing.md), [accepted interface starting point](https://github.com/Julesc013/archivist/tree/dev/review/rc2-reset), [interaction requirements](../2.5/rc2-workflow.md), [35 checks](../2.5/rc2-acceptance.csv) and [hardware rehearsal](../2.5/rc2-workshop.md). This decision replaces its release sequencing. It also takes precedence over the 6 December dossier where the baseline, interface or sequencing differs.

| Start here | Question answered |
| --- | --- |
| [Measurements and limits](../../validation/acquisition-study.md) | What did this application actually do on Linux? What might fit in 100 GB? |
| [Source access and performance](Source-Exposure.md) | How do we avoid unnecessary reads and handle deep, inaccessible or failing sources? |
| [Interface, commands and evidence](Commands-and-Evidence.md) | How do the UI, CLI, independent reader and optional checks work together? |
| [Operation inventory](operation-surfaces.csv) | Where do all current application operations and lifecycle explanations go? |
| [Implementation and qualification](Qualification-Programme.md) | What gets built first? What stops a release? |
| [Measurement sources](https://github.com/Julesc013/archivist/tree/dev/review/acquisition-study) | How can another developer reproduce these samples? |

## Why move the product boundary

| Choice | What it buys | Binding problem | Decision |
| --- | --- | --- | --- |
| Finish a compatible 2.5 first | Narrow fixes and earlier use of current artifacts | A successful copy currently promises immediate logical readback. A fully optional check and a persistent unchecked copy would change what existing scripts, receipts and retirement rules mean. | Keep as contingency for compatible repairs. |
| New product contract using existing working components | One new screen flow, command surface, local state model and clear meaning for an unchecked transfer. Retains an independent control for every replaced part. | Requires explicit versioning, side-by-side tests and a stop rule for scope. | **Preferred.** |
| Simultaneously rewrite engine, store, reader, transport and UI | Freedom to choose every interface | Removes the known-good recovery control and makes group, data, reader and UI regressions difficult to attribute. No measurement yet shows all those replacements are necessary. | Reject as the opening move. |

A new coat of paint would be compatible. The material change is separating creation, transport, validation and trust decisions across the lifetime of a copy. In V2 [EXEC-05](../../specs/04-safety-rules.md) and [LTFS lifecycle](../../specs/20-ltfs-lifecycle.md) give successful copy and retirement existing meanings. Preserve those. An optional physical read must be representable as **not performed** without losing the information needed to do it tomorrow. An unverified write must never silently become a verified backup. This is the reason to reserve a major product boundary. The release number can be reconsidered if the only changes ultimately shipped are compatible.

## Is AP20 real?

Yes. All nine measured ordinary transfers emitted AP20Archive/1. The writer emits AP20Package receipts and hashes the encoded archive, checks package contents and builds a standalone reader kit. See [artifacts.py](../../../source/artifacts.py), [recovery.py](../../../source/recovery.py) and [spec 03](../../specs/03-bundle-format.md). The payload is standard PAX TAR with optional gzip or Zstandard. AP20 describes the surrounding records, original paths, hashes and recovery obligations. Feature-bearing /2 records exist. The .ap20 evidence-transfer suffix, SQLite user_version 4, a saved operation, and a tape transport version serve different purposes.

**Initial decision.** Retain the existing AP20 writer for complete compatible verified artifacts and the existing independent reader as the reference. A new local draft/job model may have a different schema. Open a new project alongside old data, never mutate the sole old workspace during experiments. No promise that all internal V2 APIs survive. Preserve published kits and a tested extraction path. There is no requirement to build a general workspace migration before an operator demonstrates a need.

Test any new envelope independently against the [format dossier](Archive-Contract.md). A new envelope is justified if required fidelity, self-contained partial recovery, wide timestamps, portable names, media spanning or truthful unverified states demonstrably cannot be represented safely. Prototype one alternative behind the same reader tests. Compare loss of a directory record, missing controller database, unsupported feature refusal, offline recovery effort, corruption blast radius, byte cost and number of media loads. Keep original artifacts intact. Do not use an existing seal, format ID or success marker to assert a changed contract.

## Target architecture

Keep one local program and a standalone reader. Keep the useful native helpers optional. Avoid a plugin host, service mesh, distributed scheduler, new database engine or replacement compression format without a measured constraint. Each boundary below is a responsibility. It need not become its own process or class.

| Owner | Owns | Public outcome | Avoid |
| --- | --- | --- | --- |
| Operation description | Typed arguments, origins, defaults, authority class, planned effects, paths, review identity and command serialization | One immutable request shared by browser, CLI and saved file | A second planner or shell interpreter in JavaScript |
| Inventory | Filesystem, EFU and Everything observations, iterative traversal, checked fields, provenance, resumable checkpoints and exceptions | Accounted observation, scope and coverage report | Implicit retries, hidden payload reads, guessing an identity |
| Planning | Frozen observation inputs, deterministic grouping, cost and media fit, manual revisions and reasons | Package membership and complete dependency closure | Reopening originals on every edit |
| Execution and jobs | Current authority, cancellation, pacing, durable attempt identity, ordered writes and reconciliation | Honest state with last durable evidence and next safe action | Replaying a write on browser reload |
| Archive and transfer | Streamed input, encoding, receipts, no-replace staging, mounted publication or sequential transport | A set or copy with exact declared coverage | Treating every destination as a seekable file or every folder as separate media |
| Verification and recovery | Scope, comparison basis, required media, observed bytes, errors and restoration to a new target | Independent result for a named copy and observation | Claiming more than the exact observed scope |
| Presentation | Selected task, one active draft, return focus and bounded read models | One next action with reasons and optional detail | Making UI state authoritative for safety |

**Dependency direction.** The CLI and browser submit the same request to Application. Application resolves settings, validates the selected scope and acquires a current review, then hands work to an operation that owns its storage checks. Facts and events return to a common presentation model. The independent reader must not import the application, its database, web code or job system. Reuse the reader's verified decoding primitives from the application. Preserve an independent comparison oracle in tests to catch a shared writer/reader mistake.

**Data shape.** Stable identities distinguish source, observed attachment, observation, saved plan revision, sealed archive, payload group, physical copy, attempt, verification event and recovery result. Paths are locators. A logical group can have many copies, and each copy can have many observations. Store a scope digest and explicit gaps with each attempt. Use immutable content identities once known. A replug or new revision invalidates cached authority without deleting earlier evidence. Imported evidence can inform a decision but cannot grant local write permission.

**Scale.** Keep metadata and transaction history in an indexed local store. Avoid a second complete in-memory tree, per-file JSON events for the entire job, or a full second copy of every frozen draft by default. Measure whether membership deltas plus periodic checkpoints actually beat the existing materialized revision before adopting them. Bound scratch, queues and retention independently. Use explicit unknowns for facts that cannot be measured. Rebuild derived catalogues from retained manifests where possible.

## Reuse, replace, or prove first

- **Keep as controls.** Current archive generation, fresh review and revalidation, reader, content hashes, interruption boundaries, verified no-replace publication, historical fixtures, exact-source qualification, desktop distribution and portable handoff. Changes must beat these controls on a shared corpus.
- **Replace in full.** Application shell, navigation, empty and failure states, edit model, approval presentation, job feedback and operation inspector. Use the approved two-column plan and simplify to one task column at narrow widths. Rewrite route by route behind existing operations. Keep the ES5/ES2017, Python 3.8, SQLite capability and CSP contracts for the baseline. Raising a floor needs an identified blocker.
- **Change narrowly first.** Checked inventory values, root and directory failures, path walking, small-group absorption, command parity, job recovery after restart and copy evidence. Retain the existing algorithms and fixtures as comparison points.
- **Experiment before committing.** Source-first local spooling, batched indexing, deferred compression, a new schema, alternative envelope, offline catalogue, salvage scopes and sequential-media scheduling. Each needs a measured gain or a capability otherwise impossible. An optional recovery image is a separate acquisition decision with its own owner.
- **Keep separate.** New encryption, generic robotics, arbitrary append, cross-volume segmentation, automatic filesystem repair, vendor device management and a universal media claim. Do not let these delay a safer ordinary disk path. No formatting, wiping or media initialization is part of this plan.

## Engineering review used for this decision

Consulted at the pinned upstream revisions on 15 December. These are independent source references, not dependencies, bundled instructions or an assertion that all four projects endorse this design.

| Reference | Concrete application here |
| --- | --- |
| [Garry Tan · engineering review](https://github.com/garrytan/gstack/blob/e71251303c520fcb41e8b8ac2097e7cec06b831c/plan-eng-review/SKILL.md) and [product QA](https://github.com/garrytan/gstack/blob/e71251303c520fcb41e8b8ac2097e7cec06b831c/qa/SKILL.md) | Compare three scopes, trace the write and recovery path, exercise the actual consumer, reproduce the confusing state and define what blocks shipping. |
| [Poteto · PStack architecture](https://github.com/cursor/plugins/blob/f99500fad55ea7f3fd1e54fc392364c0762321bc/pstack/skills/architect/SKILL.md) and [benchmark review](https://github.com/cursor/plugins/blob/f99500fad55ea7f3fd1e54fc392364c0762321bc/pstack/skills/benchmark-checklist/SKILL.md) | Start at the caller. State the question, limiter, units, repetitions, confounders and correctness oracle. Keep imported-index timing separate from native collection. |
| [Multica · Karpathy-inspired guidelines](https://github.com/multica-ai/andrej-karpathy-skills/blob/2c606141936f1eeef17fa3043a72095b4765b9c2/CLAUDE.md) | Keep the working file format until a failing preservation test justifies change. Identify the smallest fix and the evidence for success. |
| [Matt Pocock · TDD](https://github.com/mattpocock/skills/blob/295a2de07ad67c3a37665d2784377a030dcffac4/skills/engineering/tdd/SKILL.md) and [architecture](https://github.com/mattpocock/skills/blob/295a2de07ad67c3a37665d2784377a030dcffac4/skills/engineering/improve-codebase-architecture/SKILL.md) | Exercise one real behaviour through the public operation at a time. Keep complex evidence rules behind a small interface. Prove a complete restore before expanding the feature set. |

**Review prompt for each change.** What would the operator expect? Which existing contract already owns it? Show the smallest failing input and the primary error. What paths and bytes will be touched, how often and with which authority? What survives interruption? Which earlier result becomes stale? How can a second implementation disprove our success claim? List what remains untested. Remove any new abstraction whose benefit cannot be demonstrated.
