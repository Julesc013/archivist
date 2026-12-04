# 2.4.1: explicit storage write authority

## Recovered baseline — 4 December 2026

Published 2.4.0 is immutable at `447bf876cb7a5c3cd46f41d300a65316d3a0ba9a`.
Its successful release run is `47283528092`. New changes therefore ship as
2.4.1; historical native and hardware evidence is not evidence for this patch.

The operator requires every source, staging location, destination and tape to
start without application write authority. A manually selected writable role
and explicit approval must precede writes to that resource. This includes
control workspaces, scratch files, destination markers and exports.

## Implementation checkpoints

1. Add a shared, default-deny operation write scope bound to canonical targets,
   existing ancestor and volume identity. Sources and archive inputs remain
   excluded. Scope expires when the operation finishes; discovery, registration
   history, saved jobs and media labels never grant future write access.
2. Require separately reviewed control-workspace authority before initialization,
   migration, locking, SQLite journalling or job control. Keep disposable work
   within explicitly approved scratch storage.
3. Add missing reviews for destination registration and external exports/imports.
   Perform source/workspace/target checks before mkdir or any other mutation.
4. Apply equivalent selection, review and approval through CLI, HTTP, queued
   jobs and GUI. Display the exact writable paths and roles, including owned
   partial/probe locations. Never clear an OS read-only setting automatically.
5. Require destination approval in the new independently sealed recovery reader.
   Existing valid on-media readers and archive formats remain unchanged.
6. Open Linux tape capture without write access where supported. Independently
   refuse payload/filemark writes from read/control sessions before syscalls.
7. Retain regression evidence for refusal without side effects, path replacement,
   links/reparse points, scoped writes, revoked authority, CLI/GUI cancellation,
   recovery, queue behavior and native platform tests.
8. Update guides, screenshot/tutorial fixtures, changelog and acceptance record;
   qualify the exact release source, merge dev to main and publish new assets.

## Assurance boundary

The application can enforce its own write permissions, check identity and open
read-only handles. Python guards are not an operating-system sandbox and cannot
prove an arbitrary privileged process incapable of device writes. Reading may
also cause OS access-time updates or driver behavior outside application control.
Absolute source-media protection requires OS/device read-only enforcement or a
hardware write blocker; physical tape write-protect and identified-stack pilot
qualification remain separate. The product must report these distinctions,
including unknown protection facts, without claiming universal hardware support.

## Recovery after an interrupted development session

Continue on `dev`. Inspect all branch/worktree commits before integrating. Keep
frequent focused commits, preserve failing evidence, and record exact passing
commands and commits. Never replace `v2.4.0`. Release marker `[release]` belongs
only on the intended stable main-branch publication commit after local gates.
