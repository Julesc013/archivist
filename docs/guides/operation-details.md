# Inspect an operation before running it

**Operation details** explains the current inputs, storage roles, possible
effects and procedure without submitting the operation. It is available beside
read, write and maintenance controls, in operation forms, and in grouped menus
for recorded views, reports and job controls. The same explanation contract
serves the browser and CLI; the browser does not run a shell underneath its
buttons.

Leaving an unfinished task in the sidebar keeps its inputs in this tab.
Numbered drafts have separate **Resume** and **Discard** controls.
Resuming returns to the inputs and requires a fresh review before a write.
A rejected approval can return as a draft while a different task stays open.
Discard unneeded drafts to release their controls. Refreshing, closing the tab
or switching workspaces clears them. A submitted job remains in **Jobs**.

Use this view before scanning an original disk, building into staging, copying
an archive to a destination, restoring files or changing retained evidence. A
description does not check that a disk is attached, that a filesystem supports
the requested behavior, or that a tape is ready.

## Description, current review and observed outcome

| View | What it establishes | What it does not establish |
|---|---|---|
| **Draft explanation** | Selected inputs, cached settings, intended roles, conditional procedure and equivalent Archivist invocation | Current storage identity, capacity, content validity or write permission |
| **Current operation review** | Explicit live preflight, named write targets and current evidence needed for a separate confirmation | Completion, a lasting disk unlock or physical write protection |
| **Observed operation outcome** in Jobs | Retained dispatch milestones, native launch observations and actual job/result evidence | A complete syscall transcript, unobserved branch execution or hardware qualification |

The distinction matters for reads as well as writes. A scan reads source files
but records its inventory in the approved control workspace. Confirm a saved scan separately from workspace approval. Its live review inspects the selected root and resolved scan options, without enumerating the tree or reading payload bytes. Editing the source or scan options requires another review. A queued scan preserves the effective options and rechecks the reviewed identity before reading; changed defaults do not rewrite an already frozen job. Verification can
use approved scratch for temporary indexes. Device observations can have
physical effects, including changed counters or tape position. The effects list
describes those consequences separately from payload writes.

### Saving a plan or changing a revision

Select inventories and review the resolved sizes, codec, workspace and
free-space margin before **Confirm plan**. Recorded inventories suffice even
if the original source disk has been disconnected. A plan review examines the
catalogue and creates no plan or job. Saving a plan writes to the workspace.

For an encoding change, merge or file move, review the change and choose
**Confirm revision**. To reuse a parent, choose **Compare changes** →
**Revert to previous revision…** → **Confirm revert**. Both actions create a
new child. Previous revisions and existing archive bytes stay unchanged.
The planner checks the resulting membership and limits when it saves the
revision. An approved change can still fail validation or produce a blocked plan.

The equivalent CLI actions are `plan`, `edit` and `revert`. A copied command
contains the resolved choices and requests fresh approval when run. Use
`--yes` only for a previously inspected workspace and operation. Direct and
queued clients must supply the matching `preflight_plan`, `preflight_revise`
or `preflight_revert` approval. The worker rechecks the reviewed evidence.

### Inspecting an operation

Opening or copying **Operation details** does not enqueue a job, run preflight,
inspect storage, launch a helper or grant approval. The already approved service
can continue polling, saving presentation preferences or running an existing job
while the explanation is open. The details window does not pause that work.

## Read the details window

The window starts with its draft/current status and material warnings. Storage
roles name selected paths and intended access. A compact effects list keeps the
procedure readable; deletion, device/tape effects and possible host read side
effects remain visible. **Complete effects, native steps and evidence** contains
full effect descriptions, role scope limits, conditional native recipes,
interruption guidance and explanation provenance.

The numbered **Procedure** is followed by the **Equivalent Archivist command**.
The command is generated from the complete effective inputs. It may be long;
the code area scrolls without shortening the copied text. Native helper fragments
are review-only recipes. Their executable identities, owned paths, descriptors
and conditional branches still need ordinary execution checks.

**Chosen values** shows the main changed values. Open **All resolved values and
choice explanations** for every parameter, its resolved value, origin, default
comparison and reason. Origins distinguish explicit inputs, cached workspace
defaults and version defaults. Paths or labels containing invisible directional
or control characters appear as visible escapes. Unsafe shell representations
cannot be copied as executable commands.

In a persistent task, the explanation is a non-modal inspector alongside the actual draft (stacked below it on compact screens). **Back to form**, Escape or the close control dismiss the inspector and return focus to the opening control. The original controls remain present; submission stays disabled during inspection. Editing the inputs permanently marks that particular explanation stale until freshly described, even if the edit is undone. A standalone explanation and short final decisions retain a bounded modal with keyboard focus containment. Longer evidence scrolls within its available space; dense tables scroll locally.

## Copy for review or later invocation

| Control | Contents | Intended use |
|---|---|---|
| **Copy command** | Exact local paths, complete effective arguments, version/platform binding and source-protection context | Inspect or later invoke the operation through Archivist's normal approval flow |
| **Copy review summary** | Redacted Markdown describing effects, procedure and parameter choices | Share a readable review with another person or tool |
| **Copy structured details** | Redacted, non-executable JSON with role relationships and parameter provenance | Compare or inspect the explanation programmatically |

Copying places text on the clipboard; it does not send it to another app or
person. When clipboard access is unavailable or denied, a read-only text area
exposes the exact requested text for manual selection and copying. Redacted
representations replace private strings and dynamic keys with stable aliases;
equal values retain equal aliases. Counts, choices and the procedure can still
be informative, so inspect the representation you intend to share.

These redacted reviews and support diagnostics are separate from full workspace
evidence and progress-history exports. Those deliberately preserve private
operation evidence and are not redacted sharing formats. Enabling named paths
in support diagnostics still does not include native argv, working directories,
execution traces or full job results.

The executable command intentionally contains local paths and does not contain
`--yes`, an approval value, a session token or an authorization grant. Running
it later requires current workspace approval and, where applicable, the
operation's current preflight and confirmation. The existing CLI's explicit
unattended approval option is separate from copying a description.

## What the copied command freezes

The supported `invoke` command carries an `ArchivistOperationIntent/1` document.
The POSIX representation uses quoted inline JSON. Windows PowerShell uses a
base64 transport of that same JSON to avoid legacy native argument-binding
changes to quotes and empty values. Base64 is transport encoding, not encryption.
The GUI displays the representation selected for the service's current platform.

The intent includes the application version, host platform, absolute control
workspace, action, effective arguments, recorded settings revision and source
protection context. Its digest detects changed content; it is not a signature
and does not prove that someone approved it.

An invocation for another Archivist version or host platform refuses. The host
binding is the operating-system platform value, not a machine identity. Moving
from a Windows planning laptop to a Linux tape workstation therefore requires a
new description and current review on the Linux host. Paths, mounted filesystems,
installed tools and media identities must be valid there.

Effective configurable values are all included, so later saved defaults cannot
silently change a copied operation. The settings revision supplies provenance;
it is not a general requirement that every later workspace setting still have
that revision. Operations that update settings keep their own expected-revision
check. A copied source-media policy binding requires its revision and digest to
match the current policy. A policy change requires a fresh description and review.

Explicit health-device paths also retain their working-directory meaning without
probing the device. Parent and trailing components keep their original spelling.
Ambiguous tool-specific tokens remain visible but do not offer executable copying;
select an explicit supported absolute path when a copyable command is needed.

Descriptions use cached control information. The GUI discards a description
that returns after its inputs or workspace change and disables runnable copying
when its tracked inputs, selection, settings revision or workspace become stale.
Another process can change information not yet observed by this tab. Actual
invocation performs the applicable current checks; a visible draft never means
those checks already passed.

## Complete selections and unavailable commands

Details preserve the whole selected operation, including package IDs beyond the
currently displayed page. An explicit package list remains complete. A frozen
selection receipt stays a receipt and is revalidated by the real operation.
Whole-plan or whole-archive scope is shown as such rather than being replaced
with the current table page. An explicit empty package list is blocked from
runnable copying because existing service operations can interpret it as all
packages. Operations without a package-selection concept have no selection scope.

A draft source-based selection may still need the backend to resolve all
packages and required directory metadata. Opening details does not create that
selection or write a receipt. It reports the unresolved draft and disables
runnable command copying until a complete supported representation is available.
Missing inputs, unobserved configurable defaults, unsafe control characters or
an overlong command also prevent executable copying. The explanation never
silently truncates a selection to make it fit.

Workspace/service startup and shutdown, background activity and independent
recovery helpers have lifecycle explanations. These describe the interface's
procedure and do not provide a generic runnable invocation. Use their own
explicit controls and current reviews. Workspace details preserve the selected
candidate path and any explicit protected-source roots, but do not observe their
storage identity or create the workspace.

## CLI descriptions without opening a workspace

`explain` takes a shared Application action and inline JSON inputs. It does not
open the selected workspace, source, output or device. For example, on a POSIX
shell:

```sh
python3 archivist.py --workspace /control/evidence explain verify \
  --arguments-json '{"bundle":"/archives/checked-set"}' --json
```

These paths are examples. The command describes verification; it does not verify
the archive or approve the workspace. `--arguments-json` is JSON text, not a
filename or a shell command. `--previous-digest` can label materially changed
inputs as stale against a prior explanation.

A standalone `explain` call deliberately does not load saved workspace
settings. Configurable operations such as scan, plan, build and restore therefore
report built-in defaults as unobserved workspace settings and withhold runnable
copying. An approved open application can describe cached settings it has
already read. Current media readiness still requires separate live inspection.

## Review what actually happened

In **Jobs → Details and events**, the observed outcome separates executed,
waiting, failed, uncertain and unobserved evidence. **Observed native launches**
shows retained argument arrays, routing, launch state and observed return codes.
It contains no runnable native copy control. Incomplete argument prefixes,
omitted records and recording errors remain explicit. No retained native record
does not prove that no child process ran.

Use the actual result, publication and readback evidence to decide whether an
archive operation completed. A process returning zero alone does not establish
verified archive contents, tape durability, successful physical unload/reload or
controller compatibility.

Reviewed job retry waits for the browser's in-flight preference save. If its
response cannot be confirmed, the browser keeps settings autosave paused and
does not replay the retry. Inspect Jobs and explicitly reconnect the workspace;
only a confirmed binding clears that uncertainty hold. Pause and cancel remain
available. The [durable-jobs guide](durable-jobs.md) describes this recovery state.

## Large operations

A selection can be too large to paste into a shell even when it fits
in memory. Choose **Review file export**, then **Save execution file**. Run
`python3 archivist.py invoke --intent-file FILE`. Keep that file private
because it contains local paths. Inspect the new review before approving.
If the full description or file no longer fits the available memory,
free memory and retry with the same selection. Never assume a missing
item was implicitly included.

## Storage and platform limits

Descriptions explain application policy. They do not install filesystem
drivers, remount original media read-only, set cartridge write protection or
block writes by other programs. Reads on a writable filesystem can cause host
metadata changes. The supported filesystem view depends on the OS, installed
driver, mount options and preservation profile. Windows planning does not imply
that Windows can access every filesystem attached to the Linux workstation.

Protected source-media assignments and explicit output grants complement the
host's protection. Unknown storage separation refuses under the protected-media
policy. Native tape access remains the implemented experimental Linux adapter;
SAS/FC hardware, bridges, drivers, drive firmware and physical media require
their own evidence. No explanation or browser test establishes those properties.

See the [operator workflow](operator.md),
[filesystem support guide](filesystem-support.md),
[sequential transport guide](sequential-transport.md),
[write-authority contract](../specs/22-write-authority.md) and
[operation-explanation contract](../specs/23-operation-explanations.md).

## Compare saved revisions on dev

In Plan, choose a saved child revision and **Compare changes**. Pages show
the original name, change type and both archive recipes. **Continue checking**
advances through an unchanged range. **Count all changes** requests a full
count. Open Operation details to inspect the command for the displayed page.

Use `python3 archivist.py --workspace ./demo/control diff BEFORE AFTER --limit 100`
with two saved plan IDs in that order. The result compares membership and
encoding in recorded observations. No source disk is needed. Continue with the
same pair and `--cursor TOKEN` using the returned `next_cursor`. Stop only at
a null cursor. A sparse comparison can yield an empty page with work remaining.
A changed project, revision or order requires restarting the comparison.

The default returns a null total while the scan is incomplete. For a full count
use `--exact-total`, which can take longer. An explicit `--offset` scans past the
skipped changes. A cursor is a navigation aid and carries no write permission.
