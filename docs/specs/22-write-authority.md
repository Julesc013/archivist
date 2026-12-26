# 22. Explicit storage write authority

Implemented for the 2.4.1 application and newly generated independent readers.
This contract supplements [safety rules](04-safety-rules.md),
[storage capabilities](11-storage-capabilities.md),
[workspace evolution](13-workspace-evolution.md) and
[durable jobs](14-durable-jobs.md). Existing sealed helpers retain their original
interfaces and bytes. This document defines requirements and implementation
boundaries; [qualification](../validation/README.md) establishes observed results.

## 1. Purpose and assurance boundary

Every application workflow MUST begin without authority to write media outside
an explicitly approved control workspace. Merely discovering a path, recognizing
a filesystem, assigning a label, registering a medium in historical evidence,
or loading a saved job MUST NOT grant new write authority. Source and archive
input roles MUST remain read-only to the operation.

Authority is application-scoped, not an operating-system sandbox or a hardware
write blocker. The guard does not remount volumes, change device flags, enforce
permissions on unrelated processes, or prove arbitrary privileged/native code
incapable of writes. Host access-time/journal updates can occur when reading a
writable mount. A source that must remain physically unchanged requires suitable
OS/device read-only enforcement or an independent write blocker; tape cartridge
write protection remains a separate physical control.

The implementation MUST NOT report unknown protection facts as protected, infer
universal platform support from ordinary path access, or describe a modeled tape
test as hardware qualification. A successful approved write exercise establishes
observed API behavior, not power-loss durability or long-term media reliability.

## 2. Control workspace permission

The workspace is writable control storage: inventories, plans, preferences,
locks, job journals, migration state and application scratch belong there.
Scanning/planning therefore need control permission while source reads retain
their read-only role. Workspaces MUST be separate from selected source roots;
choosing a writable folder on a source disk is not whole-disk write protection.

`Application.review_workspace(path)` performs a read-only review. It identifies
the canonical path, current existing ancestor/object, containing storage, role
and proposed scope. It returns `READ_ONLY_UNTIL_APPROVED`,
`media_write_authority: false`, `os_read_only_changed: false` and the approval
binding. Review MUST NOT create the root, database, lock or job journal.

`Application(path, workspace_approval=approval)` rechecks the current review
before any control write. Missing or changed consent fails with
`WORKSPACE_APPROVAL_REQUIRED`. The first creation pins the resulting workspace
identity without widening the approved subtree. Permission is retained only in
that process for the chosen control location; it is not a persisted disk unlock.
A replacement workspace at the same pathname does not inherit it.

The GUI starts in a pending state without an `Application` or coordinator open.
The operator chooses **Review workspace permission**, then **Approve control
workspace**. Editing the path invalidates the displayed review. The HTTP layer
requires the current workspace generation and approval, in addition to its
existing session/origin checks. Opening another workspace requires a new review.

The CLI requires `YES` for interactive control permission. Explicit `--yes`
approves the chosen invocation's current workspace and operation reviews for
unattended use; it does not disable other refusals. An unattended call without
required consent fails before opening the workspace for writes. A shell command
that starts a new CLI dispatch must supply its required approval as well.
`doctor`, `inspect-storage`, media profiles and unapproved GUI startup do not
create a workspace.

Direct `Store` clients also need approved control authority. A caller creating
a store outside an already approved application process passes the current
`workspace_approval`; it must not initialize an application as an accidental
side effect of testing whether a workspace can be opened.

### Explicit source-media assignments in 2.4.2

`ArchivistSourceMediaPolicy/1` adds a bounded, revisioned list of explicitly
designated source roots and their observed volume/backing identities. Workspace
review can receive `protected_sources` before the first control write. Every
write-access review and active nested scope MUST retain this policy and refuse
observed overlap or required unknown separation, including workspace, scratch,
exports, native output descriptors and snapshot metadata mutations.

The additional policy is explicit. An older workspace with no policy keeps its
recorded-source path protection; it MUST NOT be relabeled as whole-media
protected. `source_media_update` replaces the complete designation list only
with current revision and operation approval. Repeated workspace-opening flags
must match existing assignments rather than replace them. Clearing designations
is also explicit and leaves recorded-source folder exclusions intact.

The bounded sidecar `source-media-policy.json` is preceded by
`source-media-policy.required`. A present marker with a missing, malformed or
changed policy refuses; interruption MUST NOT downgrade protection silently.
The complete policy must fit the current JSON queue allowance before reading
or publishing. Measure the file on disk and include the final newline when
pricing its canonical replacement. Read only the observed file length plus
one change-detection byte. If memory is insufficient, retain the policy and
refuse writes until every assignment can be checked. Never truncate the list.
Stored and observable current relationships both constrain output grants.
The workspace schema and archive format are unchanged.

Native observations use Linux selected block dependencies and supported Btrfs
identities, Windows volume extents and macOS disk/APFS physical stores. They are
OS-visible backing domains, not hardware failure-domain certification. Unknown
virtual/network/hidden topology MUST NOT receive a fabricated independent disk
identifier. A successful description of these roles performs no native query;
actual review and execution obtain the required observations.

## 3. Explicit target kinds and roles

An `ArchivistWriteAccess/1` review contains a bounded target list and an approval
digest. Each entry has an explicit path, role and kind; existing object identity;
the nearest existing directory anchor and its identity; containing filesystem
identity; observed read-only state; and any permitted owned sibling prefixes or
ancestral directory creation. Review every target, including the last one, before granting access.

| Kind | Allowed authority | Refusals and limits |
|---|---|---|
| `directory` | Selected directory and descendants | No unrelated sibling or containing-directory grant; created root must actually be a directory |
| `file` | The named ordinary file | Never widens to its parent or permits a directory at that name; multiply linked files refuse |
| `device` | The selected character device for role `tape-write` | No filesystem descendants, sibling permission, device-node replacement or metadata mutation |
| `probe` | Owned `.archivist-storage-check-*` children under the reviewed staging location | No arbitrary child, parent creation or mutation of the probe anchor itself |

Writable roles are `workspace`, `scratch`, `staging`, `destination`, `replica`,
`restore`, `export`, `import`, `snapshot`, `transport`, `tape-write`, `maintenance`,
`recovery-state` and `retention`. `source` and `archive_source` cannot be promoted
through this API. Known read-only mounts refuse; an unknown mount fact is
reported as unknown and cannot establish protection or successful write support.

Symlinks and Windows reparse points cannot acquire authority. Character devices
must retain their device/inode/type/`rdev` binding. Descriptor path resolution
must agree with the actual opened inode; a stale/replaced pathname cannot confer
permission on a previously opened object.

Owned partial/probe siblings MUST appear explicitly in the review. Prefixes are
bounded literal names tied to that target, not wildcard paths or general parent
permission. `create_parents` permits only necessary ancestral directory creation;
it does not authorize files, removal or metadata changes elsewhere in an ancestor.

## 4. Review, execution and changed identities

The public operation approval binds both the operation's existing preflight
digest and the current write-access review. `write_targets` exposes the proposed
targets, `default_media_access` is `READ_ONLY`, and
`write_authority_lifetime` is `THIS_OPERATION_ONLY`.

Before execution, the application recomputes the effective arguments, selection,
operation review and target identities. A mismatch refuses with `APPROVAL` or
`WRITE_ACCESS_REQUIRED` before the target mutation. There is no durable media
grant to recover from a database record or cached token. An approval digest binds
the reviewed values; it is not a secret authentication credential or independent
proof of human consent. Trusted adapters must obtain the explicit operator choice.

Creating a previously missing root changes the next review: its existing object
now has a specific identity. A later operation, retry or continuation MUST obtain
the current review rather than reuse the pre-creation approval. During a running
operation the first observed created root is pinned, including nested scopes.
Removal, wrong-type replacement or same-path substitution cannot inherit that
active authority. Source protection also survives nested service scopes.

Current targets are rechecked at scope entry and at guarded mutations. A target
cannot silently move to another volume. Both source and destination of rename or
replacement require the appropriate write scope. Controls are a separately
approved workspace/scratch scope, not authority to write other media roles.
Scopes belong to the executing thread; workers must enter their own checked scope.

Successful, failed and cancelled execution all leave the temporary operation
scope. Existing ownership receipts still govern partial output and resumption.
An uncertain job never gains automatic native tape replay or broader permission
from its stored approval. Immediate invocation of the same request is not a
substitute for resolving an uncertain acknowledgement and obtaining current review.

## 5. Public operations and source exclusion

All application operations enter a control scope. Operations without external
write targets receive no external grant. Mutating operations add only targets
selected by the shared policy in `source/write_policy.py`.

| Workflow | Selected authority |
|---|---|
| Destination registration | Chosen destination root and its ownership marker; separate approval from later copy |
| Build or staging-pool build | Chosen staging output(s), necessary creation and separately bounded storage probes |
| Copy or batch copy | Current selected replica root(s); archive inputs remain protected |
| Restore or collection continuation | New/owned restore output, explicitly named partial/probe siblings and owned recovery session |
| Export/report/diagnostics/history | Exact new output file and named partials; history deletion remains separately bounded by its own reviewed contract |
| Workspace import | Exact new workspace output and named working path; input evidence stays protected |
| Snapshot, staging reconnect or retention | Existing service's reviewed owned output/state paths; no automatic source cleanup |
| Transport extraction/capture | New explicitly selected recovery output |
| Native tape write | Exactly the selected and observed tape character device |

New approval actions include `preflight_destination`, `preflight_export`,
`preflight_export_inventory`, `preflight_export_review`,
`preflight_export_diagnostics` and `preflight_import`. Existing build/copy/restore,
snapshot, transport, retention and other reviewed workflows retain their service
preflights, with the additional write-access binding.

Recorded source roots, including offline roots, and current archive/transport/
import inputs override external grants. Export/import target checks precede every
directory creation, so a disconnected source cannot be recreated as an output
folder. Output reviews refuse overlap with the workspace and recorded archive/
destination locations as required by the corresponding service contract.

Source separation also compares observable native object identities: device,
inode and object type for existing paths and their ancestors. Preflight and
active mutation checks refuse an alternate case spelling, name or mount alias
when it identifies the same protected source object, including a source moved
inside an otherwise approved output tree. Nested scopes retain that source
protection. Current standalone restore output/scratch and transport-reader
source/output checks use the same separation rule.

Write grants themselves remain lexical; this check does not globally fold case
or grant access to alternate names. Missing/offline sources keep their lexical
protection, and native alias comparisons require an observable existing identity.
Distinct case-sensitive directories remain distinct. These checks do not create
an OS sandbox or guarantee protection against arbitrary concurrent mount or
namespace replacement.

Explicit removal of an Archivist-owned derived filesystem snapshot is a
separate lifecycle action. Its current ownership, container, native identity,
read-only state and original-source separation must pass the existing removal
review. Only that verified derived snapshot subtree can receive cleanup
authority, even if it was previously scanned. An alias exception is limited to
that exact derived snapshot subtree. The original source, ancestor source roots
and every unrelated source remain protected. There is no automatic source
deletion after a successful build or copy.

## 6. Mutation enforcement and SQLite

Inside an active application scope, Python audit events check writable opens,
SQLite connections, both rename endpoints, mkdir/remove/rmdir, ownership/mode/
timestamp changes, truncate, xattrs and writable file mappings. Link creation
is refused. Descriptor-relative operations must retain their directory binding.
Explicit `require_write` calls fail closed when no active authority exists.

Real subprocess pipes are byte channels, and the platform null sink is not a
disk grant. An arbitrary file descriptor cannot masquerade as either. Native
writers and subprocess tools still need their service-level checks, fixed
arguments, owned paths and applicable OS permissions. Python auditing does not
intercept every possible native syscall or close every time-of-check/time-of-use
race. Unrelated host/test code outside an application scope is not sandboxed.

Native metadata setters and reconnect descriptor writes recheck their actual
descriptor before mutation. Native child writers declare the output paths or
inherited descriptors that the active application scope validates immediately
before process creation, after any progress callback. A target refusal prevents
the child from starting; this does not sandbox the child or a tool supplied by
the host. Background job/control/heartbeat writes retain checked workspace
authority for their complete storage operation.

Control SQLite writes require the approved control path. Temporary SQLite work
uses selected scratch or `temp_store=MEMORY`, avoiding an implicit spill onto
unapproved system temporary storage. URI handling must be explicit: query text
inside a literal filename is not read-only authorization.

External SQLite evidence can be opened through the checked immutable reader,
with `mode=ro&immutable=1`, after verifying an ordinary file and refusing
observable nonempty WAL/rollback journals. The reader rechecks around opening
and creates no source WAL/shared-memory files. The input must remain quiescent
throughout inspection; stop its writer first. This is not an alternative method
for recovering active or uncheckpointed database state.

## 7. Explicit scratch and independent readers

Application verification uses its already approved workspace as scratch.
`recovery.scratch_scope(path)` selects an existing local directory; missing,
known read-only or LTFS scratch refuses. Calling scratch-dependent recovery
without a scope fails instead of choosing a system temp directory implicitly.

New `RESTORE.py` CLI invocations require `--scratch EXISTING_DIRECTORY`, including
verification without output. Scratch must be disjoint from the archive and any
restore output: no equality, ancestor or descendant relationship is accepted.
The helper displays selected scratch/output identities and either requires `YES`
interactively or accepts explicit `--yes`. It checks the scratch identity again
before execution. A restore also requires the current new-output/parent/storage
review; existing output and overlap refuse. Direct `recovery.run` restoration
requires `write_approval` from `recovery.write_review` and explicit scratch scope.

New `READ_TAPE.py --output` extraction requires the current
`transport_reader.write_review` token; its read-only inspection does not. New
`READ_NATIVE_TAPE.py --output` capture requires current output, drive/media,
byte-bound and motion review before control acquisition or output writes. Their
`--yes` accepts that specific operation, and neither transport helper needs the
SQLite scratch index used by `RESTORE.py`. Lower-level extraction/capture helpers
cannot create output without their corresponding active approved context.

None of these readers need the original workspace or installed application.
They never silently execute a supplied archive helper. Existing sealed readers
are not edited, resealed or retrofitted with these new CLI arguments; use their
original recorded interface when recovering older sets.

New archive catalogues describe this reader interface with
`explicit-write-approval-v1` in `helper_capabilities`. It is descriptive metadata,
not a `required_features` entry and not a new archive format. Generated README
and HTML commands include scratch arguments only when that capability is
declared; copied/generated examples do not add automatic `--yes`. Continuing a
set with an older sealed helper preserves its prior
capability declarations and original command interface.

## 8. Linux tape and cross-host workflows

Linux inspection and capture open the explicitly chosen `st` device with
`O_RDONLY`; an unsuccessful read-only open has no writable fallback. Motion and
control authority is separate: capture may reserve the drive, lock/unlock its
door and rewind when explicitly reviewed. Reading advances tape position and
status queries can consume the driver's recovered-error count. These effects
must not be described as physically inert inspection.

Only the reviewed tape-write session requests a writable descriptor. Payload
writes, filemarks and write-only readiness checks require the writing state,
bound device/media identity and reservation before the corresponding syscall.
The [compatibility guide](../guides/compatibility.md#media-scope) cites the kernel
source for read-only behavior and its privileged-ioctl limitation. This is not
an arbitrary privileged SG_IO sandbox or physical-cartridge qualification.

The native adapter is experimental Linux support under spec 09's architecture,
driver and device conditions. SAS/FC HBA presence alone proves none of those
conditions. Windows can scan/plan ordinary mounted files and create/verify disk
sets; native Windows/macOS tape is unimplemented. A workspace transfer carries
evidence rather than source path mappings or execution consent. Reobserve/rebind
actual Linux sources and review current outputs, or transfer complete sealed
sets intact and verify them before Linux tape copy. Desktop Windows, specialist
drivers and physical hardware need separately named qualification.

## 9. Required evidence

| Boundary | Principal regression/evidence locations |
|---|---|
| Target, descriptor, role, source, sibling and SQLite refusals | `tests/test_write_access.py`; application/export/import regressions |
| Workspace approval and HTTP/CLI parity | `tests/test_write_approval_adapters.py`; workspace bootstrap/runtime regressions |
| Independent extraction and capture consent | `tests/test_independent_write_approvals.py`; standalone recovery/transport tests |
| Read-only tape descriptors and filemark/payload refusal | `tests/test_tape_read_only_v241.py`; Linux tape model and ABI checks |
| First-workspace operator workflow | `scripts/check_gui.py`: startup/review create no workspace, edited path revokes review, explicit confirmation creates only the chosen workspace |
| Release/tutorial enforcement | `scripts/release_support.py`, `scripts/prepare_release.py`, `scripts/build_tutorial.py` and their rejection tests |

Every required native OS/Python, filesystem, extension, browser and packaging
gate must identify the final clean source and version. Browser evidence includes
the structured workspace-permission and operation-details facts and the complete
current screenshot inventory required by `scripts/build_tutorial.py`.
The browser path-edit exercise is not a physical identity-replacement test.
No failed checkpoint, skipped capability, former release or software model
establishes a successful current native or hardware qualification.
