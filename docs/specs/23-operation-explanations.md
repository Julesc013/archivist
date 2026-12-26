# 23. Passive operation explanations and observed outcomes

Introduced in the 2.4.2 implementation. This contract describes shared
explanations and copied intent. It does not change archive formats, approve
execution or qualify a host/filesystem/device combination. The
[operator guide](../guides/operation-details.md) describes the visible workflow.

## 1. One operation boundary

`source/operation_explanation.py` owns `ArchivistOperationExplanation/1` and
`ArchivistOperationIntent/1`. Its explicit operation inventory is checked against
the Application read/write registries. Adding an operation without an explanation
classification or public argument contract MUST fail registry validation. A
dispatcher category alone is insufficient to classify an operation as physically
read-only.

The browser calls `POST /api/describe` with `action`, `arguments`, optional
`previous_digest` and optional `draft`. The route retains ordinary local-session,
origin, request-size and workspace-generation checks. Before workspace approval
it calls `Application.describe_unopened`; afterward it calls
`Application.describe_operation`. It MUST NOT submit a task or call a preflight.
`Application.call('operation_explain', ...)` enters the same passive path before
the ordinary write/control scope.

The CLI's `explain ACTION --arguments-json JSON` uses the unopened path and
prints the result. It MUST NOT open the named workspace to obtain its defaults.
`invoke` is a separate execution adapter which validates a complete frozen intent
and then uses ordinary Application dispatch and current approvals. The GUI never
executes the command text displayed in an explanation.

## 2. Passive inputs and evidence limits

The explanation builder uses explicit arguments, loaded interpreter/module
identity, the working-directory string, built-in defaults and, when supplied,
cached settings/source-policy records. It performs no selected source, output,
device or workspace read/write, executable discovery, process launch, live
preflight, selection creation or job submission. Rendering JSON to the requesting
client is not a storage operation described by `privacy.passive_io: NONE`.

Known path arguments are normalized lexically against the current working
directory. This MUST NOT resolve symlinks, query mount identity, expand an
unobserved home directory or test existence. Real operations retain their native
identity, ownership, containment and no-link checks. Lexical equality or
containment in `relationships` is not evidence that different names reside on
different disks, nor that aliases cannot refer to the same object.

Inputs are deep-copied. Unknown public fields, internal underscore fields,
unsupported scalar types, nonfinite numbers and malformed structures refuse.
An ordinary supplied approval is removed from descriptions; secret-bearing
control fields cannot become copied authority. Configurable values are resolved
through the shared settings implementation. Missing required fields become
visible blockers where a useful incomplete draft can still be described.

The main description reports `mode: describe`, `DRAFT` or `STALE`, its material
digest and `scope.live_observations: false`. `STALE` compares an optional previous
digest with the new intent/draft digest; it does not observe media changes.
Cached settings can have changed in another process. An unopened configurable
operation reports `SETTINGS_UNOBSERVED` and withholds a runnable command.

## 3. Explanation fields

| Field | Meaning |
|---|---|
| `format`, `version`, `action`, `title`, `mode`, `status`, `digest` | Versioned explanation identity and draft freshness |
| `scope` | Workspace, settings revision/basis, selected operation scope and absence of live observations |
| `arguments` | Complete effective inputs with supported paths lexically frozen |
| `parameters` | Name, canonical value, ASCII JSON display value, default, origin, reason and changed flag |
| `roles`, `relationships` | Named access roles and disclosed lexical relationships; current native identity remains unobserved |
| `effects`, `warnings`, `blockers` | Distinct reads, control/scratch/output writes, metadata changes, cleanup/deletion, native launch and device/tape effects |
| `procedure` | Ordered operation-specific or conditional steps; description is not execution evidence |
| `command` | Canonical argv, host shell rendering, copy eligibility/reason, alternative shell forms and decoded frozen intent |
| `native_commands` | Internal-work descriptions and conditional native recipes, all non-copyable |
| `authority` | Required approval boundary and `grants_authority: false` |
| `interruption`, `outcome` | Stop/retry limits and evidence required to establish actual completion |
| `privacy`, `copy` | Full local representation plus exact command and separately redacted summary/structured text |

Lifecycle explanations cover workspace opening, local service start/stop,
background activity and independent recovery/capture interfaces. They provide
lifecycle-specific procedures and no generic executable command. Workspace
lifecycle inputs preserve the selected path and explicit protected-source roots,
including an explicitly empty list, as draft roles without probing their identity.

The effect classification MUST distinguish source reads from approved workspace
or scratch writes. It MUST disclose deletion, source-volume metadata changes,
device queries, tape motion and tape payload/filemark writes when applicable.
Read-only descriptors do not establish that a physical observation is inert.
The application does not claim to change OS-wide read-only flags or establish
a hardware write blocker.

## 4. Selection integrity and bounded representation

Explicit package IDs are preserved in full, including IDs outside the GUI page.
A supplied frozen receipt remains the complete receipt; execution revalidates
its identity/digest/membership. Omitted selection on a whole-plan/archive
operation remains whole scope, not the visible page. Non-selection operations
report `scope.selection: null`. An explicit empty package list blocks runnable
copying because existing service semantics can interpret it as all packages.

Unresolved source-based drafts are carried separately as `draft` with
`selection_scope` and `source_snapshot_ids`. They yield `SELECTION_UNRESOLVED`
and MUST NOT become executable subsets through passive description.

An explanation MUST either retain the complete selected intent or refuse/disable
runnable representation. It MUST NOT truncate IDs, silently save an intent file,
create a selection receipt, or read the source to resolve the draft.

In 3.0, a passive description uses the latest observed memory window.
When there is no observation, use the standard unknown-host allowance.
Opening details performs no source, device, workspace or memory probe.
The current queue budget applies to canonical inputs, each intent and
the complete response. The working budget also accounts for the input
objects as the validator walks them. Refuse an incomplete description.
Never silently trim selections, storage roles or overlapping path pairs.

Keep the input nesting guard at 16 levels for the recursive typed
validator. The 24,000-character command-copy guard keeps long shell
representations out of the clipboard workflow. A valid selection that
outgrows the copyable command can use an explicit operation file.
Recheck memory and current approval when using that file. The path
comparison uses lexical components only. Actual volume identity and
writability still require current review.

## 5. Frozen invocation and shell rendering

`ArchivistOperationIntent/1` has exactly `format`, `version`, `host`, `action`,
`workspace`, `arguments`, `settings_revision`, `protected_sources`,
`source_policy` and `digest`. The digest covers the other canonical fields. It
detects edits and is neither authentication nor evidence of human approval.

The parser validates size/structure, rejects duplicate JSON keys, requires the
installed application version and `sys.platform`, rejects missing/unknown
envelope fields and disallowed actions, and checks the digest before workspace
review. The workspace must be absolute. Internal hooks, approvals, secrets and
arbitrary Python/shell expressions are not executable intent fields.

For configurable actions, re-resolving effective arguments against built-in
defaults MUST add/change nothing. Later defaults therefore cannot change a
copied operation. The recorded settings revision is provenance; it does not
impose a universal current-revision equality check. The selected action still
enforces its own expected-revision semantics where applicable.

An intent containing a cached source-policy binding requires the current policy
revision and full-document digest to match. Conflicting explicit workspace or
protected-source arguments refuse. A copied document cannot remove existing
source protection or substitute old policy authority. Missing current
separation/identity still refuses under live storage policy.
Known stale policy is checked before workspace approval and again after
Application bootstrap to refuse a change observed during that transition.

The compatible operation file adapter and explicit file export are specified
in [spec 24](24-portable-handoff.md). Ordinary execution recomputes applicable preflight, obtains current operator
approval, and dispatches through Application. No approval is inherited from the
explanation. Copied commands MUST omit `--yes`; the separately explicit CLI
unattended option remains governed by the write-authority contract.

POSIX commands quote each argv element. PowerShell's copied form transports the
same JSON through `--intent-base64`, avoiding quote/empty-argument changes in the
legacy native binder. The host selects its representation. Alternative shell
text does not make a host-bound intent portable to another OS or configuration.
The parser's host field binds the platform value, not a unique computer or disk.
Invisible controls/directional characters disable executable rendering and
remain visible in parameter text.

Native recipes are shared with execution adapters where implemented. They state
conditions and routing and retain placeholders for unresolved executable
identities, owned paths and descriptors. They MUST stay non-runnable. The
supported copied command re-enters Archivist's guards rather than bypassing them
with a native utility fragment.

## 6. Copy privacy and GUI lifecycle

The exact command contains local paths. Redacted summary/structured forms omit
that command and execution authority. Redaction uses stable aliases for private
strings and dynamic object keys; equal values retain equal aliases. Structured
data preserves known lexical role relationships without claiming observed
backing-media relationships. Redaction does not make counts, chosen options or
the procedure meaningless or anonymous.

Copying MUST NOT send text to a remote service or submit an operation. Clipboard
failure exposes the exact representation in a selectable read-only text area.
No new approval flow is triggered by copying.

The GUI freezes the full synchronous form input and tracks its workspace,
generation, settings revision and selection/current predicate. A delayed result
with changed context is discarded. Known stale context disables executable
copy. Returning to the form restores the same DOM inputs and handler; the
informational dialog has no execution submit handler. It uses the common modal
focus trap, Escape/close behavior and focus restoration.

Material warnings and destructive/device/host-read effects stay visible. Detailed
role limits, full effects, all parameter reasons and native recipes remain
available through disclosures. Current approval reuses this renderer alongside
actual write targets and separate current evidence. That view retains explicit
confirmation; the shared description supplies no approval.

## 7. Actual outcome evidence

`source/execution_evidence.py` records bounded shared-dispatch milestones and
instrumented native launch seams as `ArchivistExecutionTrace/1`. It records
neither a syscall transcript nor environment values or process stream contents.
Recording failures MUST NOT replace the actual operation result or primary
failure.

Job details project retained evidence as `ArchivistOperationOutcome/1`, including
job/effective intent digests, observed steps, native launches, omission counts,
recording errors when present, and completion/result evidence. Native rows
distinguish requested, started, observed exit, failed launch, failed/uncertain and
unobserved completion. Argument completeness and routing are explicit. Current
trace bounds are 16 stages and 16 launches, with at most 4 KiB of retained
argument encoding per launch; omitted evidence is counted.

The GUI displays those observations separately from the planned procedure. It
MUST NOT infer skipped/executed steps from missing records, infer content
verification from an exit code, or offer runnable native fragments. `COMPLETE`
is a job outcome; the actual operation's result and required publication/readback
evidence establish its archival result. Hardware qualification remains
explicitly unestablished by these records.

## 8. Verification and compatibility boundary

Focused tests cover registry completeness, passive no-I/O behavior, unknown and
adversarial inputs, complete selections, frozen invocation parsing, shell argv,
redaction, form restoration, stale results and clipboard fallback. The optional
native browser fixture exercises the real server, layout, keyboard behavior,
copy handlers and screenshots with synthetic owned inputs. Minimal-DOM tests do
not establish browser rendering; viewport reflow does not itself establish native
browser zoom; controlled clipboard adapters do not establish host clipboard
permissions.

Release qualification MUST identify the tested commit, environment and failed or
unperformed cases. Linux native tape, Windows/Apple native metadata, indexed
acquisition and mounted filesystem support retain their existing capability and
hardware boundaries. A description, model, browser screenshot or earlier release
cannot establish current physical SAS/FC, tape or filesystem qualification.

Related contracts: [public operations](06-operations.md),
[durable jobs](14-durable-jobs.md), [package selections](19-package-selections.md)
and [explicit write authority](22-write-authority.md).
