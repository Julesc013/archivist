# Archivist redesign decision register

**Recorded:** 6 December 2026. These entries distinguish owner instructions, engineering recommendations and experiments still required. A recorded recommendation is not a released format or an implementation-completion claim. The [master report](Archivist-3.0-Master-Report.md), [format contract](Archive-Contract.md), [interface design](Interface-Design.md) and [release plan](Release-Plans.md) provide the rationale and acceptance details.

| ID | Decision | State and basis | Validation or revision trigger |
|---|---|---|---|
| D01 | Continue compatible 2.x; 2.4.3 is not the final planned V2 release | Latest owner direction supersedes the earlier closure decision | Finite maintenance acceptance; further patches only for actual findings |
| D02 | Deliver usable 2.x before the deferred breaking overhaul | Latest owner direction | Do not create a mandatory 2.4.4/2.4.5 train; preserve every useful requirement through the disposition map |
| D03 | Recommend 2.4.3 stabilization followed by focused compatible 2.5.0 file execution/export/handoff | Engineering recommendation within owner authorization for 2.5; existing SemVer contract | New public functionality uses a minor release; 2.5 does not replace AP20 or raise runtime floors |
| D04 | Reassess 3.0 migration/retirement against archives actually produced by 2.x | Earlier zero-retained-data premise is historical and may cease to hold | Retain tested independent 2.x recovery; no automatic migration promise or silent deletion |
| D05 | Keep useful tested primitives; replace obstructive contracts and ownership | Owner direction and source-grounded recommendation | Working vertical slice must show lower duplication and complete desired behavior |
| D06 | Preserve released tags, artifacts and evidence | Integrity requirement | New evidence is appended; old qualification remains tied to its old source |
| D07 | Prefer standard payload containers and a minimal open profile | Recommendation | PAX/codec/envelope experiments and independent decoding; custom binary requires demonstrated unmet need |
| D08 | Compare a thin PAX profile with a BagIt delivery envelope; OCFL optional repository export | Proposal | Qualification of partial copies, required metadata closure, tape sequence, manifest scale and recovery cost |
| D09 | Each ordinary pack should carry sufficient ancestor/name/metadata context for its selected payload | Proposal | Mixed-source and multi-pack directory conflicts handled deterministically; no hidden metadata dependency for routine restore |
| D10 | Separate logical archive membership from physical copy coverage and verification observations | Recommendation | External import, subset copy, offline catalogue and changed media fixtures |
| D11 | One-time fresh V3 working schema with defined future upgrades/export; portable evidence never grants execution authority | Owner reset plus safety requirement | Import without fictional producer records; backup/interruption-safe future upgrades or export/rebuild; refusal of newer schemas without writes; current identity/capability review on execution |
| D12 | One typed operation model feeds CLI, local HTTP UI and durable jobs | Recommendation | Equivalent normalized intent and outcome; domain algorithms remain outside registry/renderer |
| D13 | Use concise cohesive namespaces and modules, not an arbitrary line-count rule | Recommendation | Dependency direction, packaging, independent-reader build and actual change locality |
| D14 | Modernize runtimes; investigate maintained Python 3.12+ as baseline | Proposal, not a changed current floor | Actual intended host/package/reader qualification; lifecycle reviewed at freeze |
| D15 | Task/table/detail UI with progressive disclosure and original visual system | Design proposal | Owner/operator tasks, difficult states, keyboard/zoom and production screenshots; prototype is insufficient |
| D16 | Make offline file search, selected restore and Windows→Linux pre-build handoff core | Inference from supplied workflows and gaps | Demonstrate each with no original source/workspace dependency where applicable |
| D17 | Use bounded spool/media turns for one-drive tape migration | Inference from real constrained workflow | Safe disposable fixtures plus actual named media evidence for supported physical claims |
| D18 | Keep actual hardware/client qualification separate from software modeling | Evidence requirement | Source/artifact/environment-bound receipts; unavailable cells remain unqualified |
| D19 | Future AP20 adapter placement remains a design choice; current 2.x writer/readers remain supported | Future recommendation scoped by latest owner compatibility requirement | Preserve immutable releases and a tested recovery route; revisit before retiring a real-data dependency |
| D20 | Design encryption, oversized-file and spanning boundaries before format freeze | Recommendation; implementation conditional | Key custody/privacy, independently readable representation, recovery from missing segments and explicit limits |
| D21 | No default global deduplication store or distributed control plane | Recommendation | Reopen only for a concrete workload demonstrating benefits exceed cross-archive recovery dependencies and complexity |
| D22 | Select pack sizes by measured retrieval/build/media tradeoffs | Recommendation | Compare current 10/100/200 GB defaults with smaller candidates, including late-member restore and interruption cost |
| D23 | Qualification must prove the intended behavior, not count any failing test as success | Confirmed evidence-quality improvement | Valid positive control, semantic oracle and inconclusive-error classification |
| D24 | Plan completion, implementation and release qualification remain separate states | Evidence requirement | Backlog and final report state exactly what ran and what was only designed |

## 15 December 2026 · workshop revision

[Decision and basis](Workshop-Decision.md). Supersedes the earlier sequencing in D01–D03 and the default choice of interface. Keep all 2.x commitments on the 2.x path.

| ID | Decision | Evidence still required |
| --- | --- | --- |
| D25 | Target 3.0 for the new workflow and copy-evidence semantics. RC2 is conditional on a compatible need. | A complete functioning vertical slice, recorded alternatives and operator acceptance. |
| D26 | Replace the shell using the selected RC2 concept. Preserve the single application boundary and command disclosure. | All operation owners mapped, exact terminal round trips, usable real screens and recovery without the UI. |
| D27 | Minimise original-drive exposure before CPU throughput. | Matched native source, time, space, safety and coverage measurements. |
| D28 | Separate transport, optional checks and recovery proof. No retirement based on an unchecked write. | Restart, media swap, reload, absent reference and independent recovery tests. |
| D29 | Keep AP20 as the initial control. Reconsider the envelope independently from application version. | A counterexample and working comparative reader before any replacement. |

## 16 December 2026 · RC1 design proposal

[Decision and alternatives](rc1/README.md) · [Interactive reviews](../../../review/rc1-design/README.md) · [Delivery](rc1/Delivery.md)

| ID | Proposed decision | Required test |
| --- | --- | --- |
| D30 | Use a format-aware recipe per logical archive. Default to plain PAX TAR. | Independent readers and recovery behind each claimed writer and codec, including format-specific size boundaries. |
| D31 | Use ordinary payloads with a thin optional kit. Keep AP20 as the existing control. | Restore a selection and its dependencies from one generation after losing the project. Demonstrate the limitations of ordinary-only output. |
| D32 | Separate a draft, revision, sealed generation, storage placement and verification. | Edit, undo, repack and replicate without changing a prior recoverable generation. |
| D33 | Use the workbench, CLI registry and one scoped review per persistent action. | Exercise real clients, shell parity, no unreviewed persistence, keyboard, accessible detail panes and selected restore. |
| D34 | Separate cartridge, recording, drive, transport, host pacing and encoder. | Capability negotiation with refused combinations, physical finalisation and independent reload per advertised combination. |
| D35 | Rebuild the weakest components behind the existing application and independent reader boundaries. | Validate public behaviour before retiring a route. Use the exact candidate gates and current requirements map. |

## 16 December 2026 · Final planning amendments

The [implementation handoff](rc1/Implementation.md) governs conflicting earlier assumptions, particularly D03, D11, D15, D19, D26 and D33. Design acceptance is separate from release qualification.

| ID | Decision | Acceptance evidence |
| --- | --- | --- |
| D36 | Keep one sidebar, reference spacing and one system-aware light/dark button. | No display popup or lost form input. Reflow keeps task and selection. |
| D37 | Start the portable GUI directly. Use the same application as the CLI with independent entry points. | Open Sources with closed stdin in a clean, extracted package. |
| D38 | Auto-open only the validated private default. Keep custom locations and operation writes separately reviewed. | Test clean start, remembered path, environment override, unavailable or overlapping storage, newer schema, cancellations and reattachment. |
| D39 | Permit a clean pre-stable break. Maintain stable public behaviour throughout 3.x. | Begin fixtures at RC1. Replay all earlier stable 3.x fixtures on every subsequent release. |
| D40 | Spend complexity on authority, data coverage, sealed publication, restart and independent recovery. | Two independent clients and real format providers share one operation path. Remove displaced implementations at behavioural parity. |

## Decisions that require actual results before being frozen

The exact file names, schema version labels, public commands, pack target sizes, compression defaults, canonical serialization, metadata profile set, preservation of links/ACLs/sparse files, storage of raw names, encryption placement, browser build framework and minimum supported host matrix remain subject to experiments. The report deliberately supplies concrete candidates so these decisions can be reviewed; it does not pretend they are already proven optimal.

Changing one of these recommendations should update its decision entry, acceptance evidence and dependent work packages. Do not silently change a durable format or an advertised recovery guarantee while retaining the same contract identifier.
