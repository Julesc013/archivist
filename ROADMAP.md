# Archivist release roadmap

**1 January 2027 · 3.0 software betas and the path to RC 1**

Use the [Beta 2 work order](docs/plans/3.0/Beta2.md) for sequencing, [TODO](TODO.md) for the next tasks and [the 3.0 plan](docs/plans/3.0/README.md) for implementation. The stable download remains [2.4.4](https://github.com/Julesc013/archivist/releases/tag/v2.4.4). Keep [2.5.0-rc.1](https://github.com/Julesc013/archivist/releases/tag/v2.5.0-rc.1) and its independent reader available. No new 2.x train is scheduled.

Use [one resource policy](docs/guides/resources.md) across workloads.
Qualify low-memory recovery, large catalogues and mixed media separately.
A successful arithmetic test cannot qualify the corresponding hardware.

## One cumulative beta campaign

Use the [RC 1 acceptance plan](docs/plans/3.0/RC1.md) to connect each beta to
the disposable hardware rehearsal, a recoverable real-data pilot and the
separate stable decision.

Use the [Beta 1 prerelease](https://github.com/Julesc013/archivist/releases/tag/v3.0.0-beta.1) from main as the [software baseline](docs/plans/3.0/Beta1.md#scope-for-publication). Develop Beta 2 on dev independently of optional user trials. Apply this overlap throughout the campaign. Record feedback against the published build and carry fixes forward.

**Physical qualification follows the last beta and precedes RC 1.** This timing supersedes earlier plans. Each beta still exercises native hosts, disposable files, image devices, generated scale cases, failure injection, clean recovery and distribution packages. Mark hardware results pending. Neither early user testing nor a successful simulator run qualifies physical media.

**Beta 2 consolidates the existing workflow.** Fix reproducible faults,
remove redundant work and improve tests before adding capabilities.
The previous Beta 2, 3 and 4 feature sets move to Betas 3, 4 and 5.
Keep existing functionality and released readers available. Revisit a
public contract only with evidence and a clear recovery or migration path.

The [live queue](TODO.md) tracks unfinished work across releases. The [foundation examples](docs/plans/3.0/Foundation.md) exercise later needs before contracts freeze. Use the same implementation and evidence across the series.

| Milestone | Required additions | Exit demonstration |
| --- | --- | --- |
| **Beta 1** · former 3.0 | Portable launch, real sidebar and CLI, bounded acquisition, multiple sources and locations, exact edits, staged build, checked copy, evidence, search, selected and whole restore. PAX by default, GNU and USTAR, V7 input, ZIP64, qualified 7z, conversion and recompression. Complete preservation, accessibility, large-tree, handoff and tape implementation for the declared scope. | Use the software cases in the [acceptance matrix](docs/plans/3.0/Delivery.md#qualification-matrix), including interrupted writes, independent reads and the nine native handoffs. |
| **[Beta 2](docs/plans/3.0/Beta2.md)** · consolidation | Debug the published workflow, remove repeated work, improve diagnostics and simplify tests. | Reopen stale projects, amend offline, recover from interrupted writes, compare checked copies and restore independently across upgrades. |
| **[Beta 3](docs/plans/3.0/Beta3.md)** · former 3.1 | Later readback with explicit unchecked status, one-drive migration with less scratch than a selected set, building on Beta 1's [two checked transfers](docs/guides/replicas-and-health.md), broader sequential and tape family profiles, legacy archive readers, related compression methods and BagIt interchange. | Independent reader after each turn. Disconnect during spool, switch medium, withhold a reference and prove an unchecked copy cannot authorise retirement. Exercise each enabled format and simulated device profile separately. |
| **Beta 4** · former 3.2 | Feedback from Beta 3, incremental acquisition, additional VSS, APFS and LVM snapshot providers, native fidelity, bounded parallel devices, rolling staging, LTFS staging, image and optical workflows, repository interchange and measured performance improvements. | Compare a journal-based scan to a fresh truth list after overflow. Lose a snapshot or device, exhaust shared capacity and recover without silently changing coverage. |
| **Beta 5** · former 3.3 | Feedback from Beta 4, independently recoverable encryption, key custody and recovery, oversized members, segmentation and multi-volume sets. | Restore on a clean host, demonstrate missing-key, missing-part, wrong-sequence and damaged-part outcomes, and prove no silent fallback to weaker protection. |
| **Beta 6 onward** | Further planned 3.x work and findings from the previous beta. Add a wave if a design change still threatens a stable contract. | Re-run the earlier gates and demonstrate the new behaviour. Record a disposition for every finding. |
| **After all betas** | Run the matched filesystem and Everything comparisons, representative 1 TB and dense 10 TB workloads, physical depth and space trials, actual devices, tape unload/reload and independent recovery on named hardware. | Record model, firmware, media, timing and observed coverage. Repeat affected tests after fixes. Resolve every promised configuration before RC 1. |
| **RC 1, then 3.0 stable** | Freeze public contracts and exact release scope. Publish RC 1 only after all cumulative beta work and stable-level qualification; the RC is the exact candidate for final human usage/testing. | All campaign work accounted for and mandatory evidence complete. No feature quietly moved past stable. Explicit release approval and exact-version gates still apply; any changed candidate must repeat affected gates. |

Hardware breadth is a matrix of named combinations. Catalogue entries and simulated backends do not qualify a driver. If a promised profile cannot be verified, keep the milestone open or record an explicit scope decision. No untested fallback. Distinguish a completed feature gated on compatible hardware from a feature whose implementation is unfinished.

## Keep one workflow across media types

Use the saved scan, immutable plan, measured placement, reviewed operation
and independent recovery kit across milestones. Beta 1 uses these for
[guided placement and batch copy](docs/guides/multiple-staging-disks.md).
An archive that fits on one sufficiently large, capable medium can stay
whole. Splitting an individual object across media requires new recovery
semantics and remains in Beta 5. Keep Beta 3 media turns distinct from
the simultaneous mounted destinations supported by the batch worker.

Next, measure the time, source passes, peak memory and temporary bytes for
each step with and without other work. Address a measured bottleneck once
in the owning service. Preserve identical file coverage under memory
pressure. Do not infer an extra scan, hash pass, codec, raw-device write or
weaker readback from the current amount of free RAM.

## Scale work across the campaign

Development builds identify as [a version and Git revision](docs/guides/installation.md#identify-a-development-build).
Use the [working data review](docs/plans/3.0/WorkingData.md) to compare
temporary planning, compressed saves and forecast accuracy. Keep the
existing exact workspace as the control throughout these experiments.
[Restart and measurement results](docs/validation/3.0-alpha-checkpoints.md)
cover local save history, interrupted package publication and the optional
whole-package checks. [AP2 and mixed-project results](docs/validation/3.0-alpha-ap2.md)
extend these to Linux storage exhaustion, independent readback and a million
files. Next compare on native Windows and macOS, then repeat on exact
candidate kits before promotion.

Use the [scale qualification programme](docs/plans/3.0/ScaleQualification.md) alongside the gates above. Beta 1 covers checked counters and browser transport, bounded comparisons, per-pool admission and recoverable exhaustion, equivalent compact-catalogue trials, deep acquisition through recovery and a software reproduction attempt for the terabyte failure. Keep actual measured and extended stress workloads separate.

Beta 3 adds optional local aggregate profiling from existing observations, comparison and explicitly reviewed export without names or contents by default. Retain only measured capabilities, distributions and uncertainties. Keep drive age, data age and timestamps distinct. Advance revision sharing and multi-volume catalogue recovery with migration. Beta 4 exercises change continuity, external indexes and device-aware scheduling against fresh truth, plus repeatable 100-million-entry and billion-row generated trials. Keep 100-million physical tests distinct from simulations. Use native accelerators only after profiling. Preserve long-lived reader fixtures and evaluate format migration before stable.

## Preserve recovery across releases

Carry a small fixture from every later wave through the current design. [Foundation checks](docs/plans/3.0/Foundation.md) define what must work and what must fail clearly in each candidate. Establish versioned capabilities and refusal behaviour without shipping placeholders. If an experiment would require a different authority model or invalidate independent recovery, resolve it before freezing the related schema.

Record each beta's exact reader, project schema, archive versions, change notes, migration options and known limits. Use disposable validation data and keep a matching recovery kit. Pre-stable changes may break compatibility. Avoid stranding test archives by preserving readers and giving precise recovery instructions. From 3.0 stable, every 3.x release must preserve published stable contracts and consume earlier supported stable inputs.

**4.0 investigations** remain cross-archive chunk ownership, distributed writers, scheduling across hosts and library robotics. They change the ownership or independent-recovery model. The beta campaign covers the former 3.x work, without silently expanding it to these separate proposals.

[Earlier roadmap and decisions](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/ROADMAP.md) · [Release evidence](docs/validation/README.md)
