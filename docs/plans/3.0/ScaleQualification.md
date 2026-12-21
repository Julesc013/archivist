# Scale, fidelity and integration decisions

20 December 2026 · Accepted work for the beta campaign. Read alongside
[design](ScaleArchitecture.md), [service contracts](Contracts.md) and the
[release matrix](Delivery.md#qualification-matrix). This page reconciles the
long-term scale review and the architecture and integration review against
[dddee54f](https://github.com/Julesc013/archivist/tree/dddee54f4de7d8ef89486a520b262e78226b8270).
[Run 190](https://github.com/Julesc013/archivist/actions/runs/50600766584) passed
there. Retain this control and [the measured limitations](../../validation/3.0-beta.1-implementation.md).
Every changed candidate needs new evidence.

## Decide which claim is being tested

* **Representable** means an exact value can cross the stated boundary and be
  decoded, or a specified out-of-domain value is refused before any lossy conversion.
* **Operational** means the implemented path completes the specified workload with
  the declared host, resources and end-to-end checks.
* **Qualified** requires a preserved result on the identified build and stack with
  independent truth and recovery evidence. Describe the actual role and scope.

Record separate verdicts for execution, acquisition coverage and unknown subtrees,
content integrity and its reference, metadata fidelity, replicas, independent
restoration and remaining source dependencies. A finished attempt can still have
unreadable entries. No overall success for incomplete required preservation.
Representations, simulations, estimates, checkpoints and missing measurements
cannot stand in for physical results.

## Data and failure contracts

1. Identify a directory entry by source, observation and local ordinal. Store the
   original component with native encoding, parent, kind and evidence once. Track
   underlying object identity separately. Preserve links as separate names according
   to policy. Derive presentation paths, extensions, collision keys and summaries.
   Distinguish physical allocation, apparent size, transferred bytes and reservation.
2. Compare limits at source filesystem, access API, inventory, catalogue,
   writer, portable stream, independent reader, target and recovery filesystem.
   Report the failing layer and units. Measure absolute and relative paths, embedded
   namespace, components, separators, terminators, bytes, Unicode scalars and UTF-16
   units separately. An unrepresentable output must leave the observation available.
3. PAX with ordinary names remains the default. Prefer native or standard extended
   names where they preserve the requested semantics. A reversible profile would
   use opaque member IDs plus an authoritative, integrity-bound component tree in
   the kit. Require an explicit profile, portable decoder, collision review and
   round-trip tests before enabling it. Explain what a generic extractor sees.
   Until then refuse unsupported output. Never shorten, normalise, drop or replace
   a name silently.
4. Give every fact one disposition. Preserve exactly, preserve reversibly,
   transform with specific consent, record an incomplete/unsupported observation,
   or refuse safely. Exercise NFC/NFD, case pairs, non-BMP text, raw Unix bytes,
   controls, trailing dots and spaces, reserved names, ADS, Apple forks, ownership,
   ACLs, attributes, pre-epoch, post-2038 and out-of-range times, precision,
   sparse and shared extents, placeholders, links, junctions and mount crossings.
   Keep seconds, fractional precision, meaning and provider provenance independent.
5. Use checked 64-bit or wider IDs, counts, sizes and offsets. Keep aggregate
   arithmetic exact in Python. Check every bind, aggregate, multiplication and
   conversion at narrower SQLite, archive and OS boundaries. Carry exact large
   values as canonical decimal text across browser boundaries. Allow floating
   point only for labelled estimates and rendering. No rounded selection or approval.
6. Keep checkpoints only after durable evidence and matching frontier. Exercise
   loss of source, full workspace/scratch/stage, stale media, permissions, short
   reads/writes, slow I/O, kill, restart, cancellation, clock rollback, damaged
   data, catalogue ranges and missing indexes. Preserve the primary failure,
   reconcile uncertain publication first, refuse stale approvals, retain verified
   independent groups and avoid reopening a detached original for delivery.

## Boundary programme

Probe each relevant B at B−2 through B+2 with explicit invalid outcomes.
Include zero, one, historical components 8/12/14/31/32/63/64, 127/128/143/255/256,
Windows 248/260/32,767, powers of two from 512 B to 16 MiB, archive padding,
20 million members, spill points, checked integer widths 8/15/16/31/32/53/63/64,
and decimal orders through 10¹⁵. Include maxima as well as rollover values. Probe
native constraints on the exact API. These are test inputs, never inferred limits.

| Independent axis | Routine target | Extended target | Exceptional target |
| --- | ---: | ---: | ---: |
| Chain depth | 4,096 | 65,536 physical where possible | 1,048,576 synthetic |
| Relative path | 64 KiB | 1 MiB physical where possible | 16 MiB synthetic |
| Single component | 256 B | 4 KiB | 1 MiB |
| Siblings | 100,000 | 1 million | 10 million then 100 million |
| Physical entries | 100,000 | 1–10 million | 100 million |
| Catalogue entries | 1 million | 10–100 million | 1 billion then larger logical probes |
| Members | 100,000 | 20 million and neighbours | 100 million across packages |
| Sources / volumes | 16 / 16 | 256 / 1,024 | 65,536 / 65,536 |
| Revisions | 100 | 1,000 | 100,000 |
| Logical collection | 1 TiB | 1 PiB | 1 EiB and aggregate overflow |
| Individual payload | 4 GiB | 16 TiB | 100 TB and representation limits |

Retain the two 65,000 regressions. A chain of 65,536 one-byte components already
takes 131,071 bytes with separators. A million-level ancestry test can succeed even
where the rendered path must be refused. Use generated records and explicit budgets
when the host cannot create a tree. Record actual depth reached, operation,
provider and error. Exercise component-relative acquisition, source reopening,
packaging and standalone extraction independently.

Choose one axis at a time and then test specific interactions. Generate from a
recorded seed and independent expected population. Include wide, deep, balanced,
skewed, deep with files or siblings, many empty directories, accidental recursive
backups, same basenames across roots, high-entropy names, hard links, cycles,
changing inputs and unavailable sources. Cross selected shapes with empty and
single-byte files, TAR and filesystem allocation boundaries, heavy tails, one
giant file, sparse and dense bytes, compressible and incompressible content,
identical data under different names and same-size/time replacements.

## Measure bottlenecks and reserve resources

Use effective bytes per file including associated overhead when estimating
population from used capacity. Disk age or a single mean cannot determine depth,
width or count. For a 10 TB used collection, 100 MB, 100 kB and 10 kB effective
means imply 100,000, 100 million and one billion files respectively. These are
scenarios. Pair controlled runs, alternate order, retain raw times, ranges,
trials and host identity. Report local log ratios of time or bytes over count
only for positive, comparable samples. A slope alone cannot identify an algorithm.

| Decision | Required comparisons |
| --- | --- |
| Control storage | Compare existing SQLite, compact SQLite and immutable blocks on the same input from an empty workspace through reopen, lookup, edit, stage and independent restore. Include directories, jobs, all indexes, WAL, scratch and compaction. Keep SQLite for coordination. Avoid a second complete conversion copy. |
| Block trade-off | Cross 128/256/512 rows with decoded ceilings 16/64/256 KiB and 1/4 MiB on SSD, HDD and network. Bind version, source, ordinal range, lengths, count and digest. Test missing, overlapping, damaged, excessive and truncated ranges. Check sequential scans, random reads and rebuilds. |
| Proposed objectives | Settled basic inventory 160 B/entry, stretch 96. With SHA-256 208, stretch 144. Report name and directory mix. Report post-plan and peak separately. The 75 GB laptop example requires **75 B/file at peak** for a billion files. None of these inventory targets by itself meets it. |
| Admission | Share per-job budgets across phases and aliases of a backing pool. Charge control, scratch, rollback, stage and replica separately. Try 128/512 MiB working sets and optional 2–8 GiB. Track actual RSS, file handles, workers, queue depth, bytes written, WAL growth and external spills. Stop recoverably and require fresh approval for another volume. |
| Source exposure | Track first access, last metadata and payload reads, opens, passes, handle closure, required checks and first point where retained evidence suffices per source. Show dependencies until then. Report copy and final readback separately. A completed scan alone cannot release the source for a later build. |
| Work amplification | Count CPU and wall time, work per change, ancestor checks, indexed first/middle/last pages, write and read amplification, callback gaps, cancellation latency and independent recovery bytes. Refuse comparisons with different coverage. Use monotonic intervals. |

## Integration and ownership

Use a short-lived integration branch from a pinned dev commit. Reconcile
[ownership](ownership.csv) with active work before splitting topics. Keep a
single integrator for root files, plan, schemas, registry, entry points, CI and
version. Separate dated evidence by change. Check for new upstream commits before
each fast-forward, preserve commits, integrate concurrent work and retest the
combined tree. Never force-push shared history. Avoid bulk renames. Use ordinary
modules until a tested service boundary merits a subpackage. Capability data
describe tested implementations and cannot turn on code by themselves.

| Batch | Deliverable and review point |
| --- | --- |
| A • Contracts | Land this scope, identity, outcomes and measurement policy first. |
| B • Evidence | Independent truth, seeded generators, boundary definitions, resource traces and reproducible failure controls. |
| C • Acquisition | Iterative parent-relative traversal, checked identity, bounded handles and spill, cancellation, restart and fidelity. |
| D • Catalogue | Eliminate repeated count/offset work, use revision-bound cursors, postorder aggregation and shared membership. Compare full compact paths before adoption. |
| E • Recovery and archive | Independent reader and refusal cases before enabling each profile. Then mixed plans, sealed stage, conversion and clean-host recovery. |
| F • Clients | Shared effects and command parity, durable jobs, progress and coverage, private bootstrap, storage feedback and accessibility. |
| G • Qualification | Exercise actual mixed workflows, interruptions and native software and scale cases per beta. Run the physical matrix after all betas, before RC 1. |
| H • Distribution | Reconcile docs and versions. Test exact assets, rehearse publication, publish only through the release workflow, then verify downloads and restoration. |

Each batch may land in smaller tested changes. No fixed commit count. The
[roadmap](../../../ROADMAP.md) owns later capabilities. Keep the independent
kit readable offline without the coordinator, original application, source,
workspace, staging or a network service. Long-term readability requires periodic
fixture replay and migration rehearsals. No lifetime guarantee is implied.
