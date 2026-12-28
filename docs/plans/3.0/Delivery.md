# Archivist 3.0 beta delivery and qualification

**28 December 2026 · Software qualification and release policy**

[Decision](README.md) · [Interface](Interface.md) · [Technical contract](Contracts.md) · [Work packages](scope.psv) · [Historical routing](historical-routing.csv)

Use the [candidate checklist](Beta1.md) for sign-off and operator observations. The target is `3.0.0-beta.1`. Start with the [implementation handoff](Implementation.md) and its portable-launch test. Keep a single maintained implementation on dev. Preserve published artifacts. The design decision conveys no release authority or qualification result.

## When to qualify

Apply the [Beta 1 publication scope](Beta1.md#scope-for-publication) to
the checklist below. Operator observations and named physical combinations
are separate from automated software results. Deferred cases stay in the
[development queue](../../../TODO.md) until reproduced and resolved.
The beta cycle continues independently of optional field feedback.

Use the [roadmap](../../../ROADMAP.md) to time the matrix. Complete the software portion of G1–G7 for each beta, including the native handoffs, failure cases and recovery from the actual packages. Publish the first complete beta before asking users to test it. Start the next beta during that testing period. **All physical qualification waits until after the final beta and before RC 1**, including actual disk and tape devices, cold measurements, matched physical filesystems, device removal, dense workloads and reload. Keep untested hardware clearly labelled. This decision supersedes earlier milestone assignments. Historical results retain their original scope.

## Incoming evidence

The [compression, paging and installation tests](../../validation/3.0-beta.1-projections.md) are development controls. Repeat them on the proposed release. Include an incorrectly optimistic sample in capacity tests and exercise upgrades across real prior kits. Verify that program rollback leaves workspaces and staged sets alone.

The [expanded archive matrix](../../validation/3.0-beta.1-range-workflow.md#cross-host-mixed-recovery) keeps the 30 original policy cases and requires nine additional mixed replica restores. Bind all 39 outcomes to the exact checkout and all three generated corpora. Keep the nine portable plan handoffs separate. Each now includes an [offline AP2 command replay](../../guides/qualification.md#replay-a-saved-project-from-an-earlier-build). An expected native refusal or recorded metadata degradation is never evidence of full metadata fidelity.

Use [the option comparison](../../validation/3.0-beta.1-index-options.md) to distinguish launch defaults, measured storage and unqualified forecasts. Test every combination through restore and retain the same-source integrity checks. Require measured forecast errors across hosts and distributions, including peak scratch and large output, before treating an estimate as a capacity bound.

Use [the updated workflow and count trials](../../validation/3.0-beta.1-workflow.md)
for the shared plan review, selected ordinary recovery, directory and hashing
costs, one million actual files and closed workspace budget. Repeat under
candidate conditions. The 100 GB laptop goal remains open. Keep native handoff,
representative dense hardware and tape evidence independent of this control.

[Run 190](https://github.com/Julesc013/archivist/actions/runs/50600766584) passed on dddee54f. Treat it as a development control. Apply [the updated scale programme](ScaleQualification.md) to subsequent changes. Require separate proof of deep traversal, path handling, output fit and independent restore. Record the host limit and smallest failing case when a physical probe is impossible. Keep the physical workload and tape gates below.

[Run 168](https://github.com/Julesc013/archivist/actions/runs/49730278893) completed successfully at [631933f](https://github.com/Julesc013/archivist/commit/631933f2593560d9dd2d6a22f6d059d360c9b2eb), after the incomplete macOS corpus runs 166 and 167. This is evidence for that baseline alone. Retain the earlier failure records and require fresh native handoff results on each beta.

Use the [workshop results](../../validation/workshop-development.md), [field replay](../../validation/rc1-field-replay.md), [acquisition study](../../validation/acquisition-study.md), [35 field cases](field-cases.csv) and [pre-stable contract checks](Foundation.md#prove-the-future-contracts-in-beta-1). Reproduce the relevant controls before replacing them.

## Decision gates

A gate identifies an outcome, not a branch or a serial waterfall. Prove one small complete path through G1–G5 early. Start native and scale baselines immediately. Each commit names the behaviour changed, what was removed, how to reproduce it, the observed outcome and remaining limitations. For each defect preserve the control that failed for the expected reason and a known-good sibling.

| Gate | First work | Required proof before closing |
| --- | --- | --- |
| G0 · Design | Sidebar, spacing, direct portable launch, default workspace boundary, simple theme and compatibility policy settled in the [handoff](Implementation.md). | Proceed to implementation. Test the real workflow later under G4. Scope and independent recovery obligations remain in force. |
| G1 · Model | Introduce shared desktop startup, typed operations, effects, versions, identities and request equality. | Same resolved request from CLI, GUI and jobs. Default bootstrap grants no operation consent. Drift invalidates approval. Refuse unknown or unsupported stores without mutation. |
| G2 · Reader | Start with foreign PAX and ZIP members, plus the old AP20 fixture. Create a small independent recovery manifest example. Validate raw name handling, per-format limits and selectable extraction before building the writer. | Read, list and selectively recover without an installed application, workspace or original. Prove metadata results, unavailable features and cancellation. Compare with independent tools. |
| G3 · Plan and writer | Introduce per-group recipe, exact membership, ancestor closure, deterministic residual consolidation, locks, bound estimates and fresh staged publication. Add each writer only when its reader passes. | Old planner oracles, all small-group cases, mixed formats, compressible and incompressible payloads, bounded memory, measured output limits and independent round trip. |
| G4 · Clients | Replace the shell, launcher, picker, review, editor, jobs, progress, media and recovery views. Build help and command copy from the registry. Delete displaced routes after acceptance. | All supported surfaces exercised through visible clients. Exact argument round trip and durable results agree. Keyboard, zoom, screen reader, focus, pointer, narrow window and native desktop launch reviewed. |
| G5 · Execution | Make acquisition, checked build, retained transfer, comparison, handoff, recovery and restart use durable boundaries. | Inject failures before and after each boundary. No false completion, overwrite, leaked authority, omitted entry or uncertain retry. Restore the chosen file and a full set on another host from the retained replica. |
| G6 · Limits and devices | Run bounded scan, space, equivalence and sustained transfer experiments on representative hosts. Qualify physical media separately. | The agreed baseline meets the matrix below. Exercise simulated device behaviour for betas. Require observed identity, model and reload evidence for hardware claims before RC 1. |
| G7 · Candidate | Clean source, package, operator guide, migration notices, dependencies, restore kit, full release and handoff workflow. | Exact commit and asset digests, all mandatory jobs and consumer checks, fresh release rehearsal, explicit publication decision. No promotion from a documentation push or another build. |

### Recovery limits belong in planning

Run the [catalogue and revision checks](ScaleArchitecture.md) alongside G1–G6.
The [20,000,001-member case](../../validation/3.0-beta.1-catalogue.md) must either
split into independently legal groups or explain the blocker before a source
payload is opened. Retain the individual record and decoder bounds. Use
[negotiated catalogue paging](../../specs/03-bundle-format.md#paged-recovery-catalogues)
for larger local reference sets. Repeat at,
below and above each count and byte boundary for all editing and import routes.
Repeat native handoffs on beta candidates. Each ordinary and mixed-codec
host pair also restores exact files and directory trees with the copied reader.
Compare every selected byte and the complete output tree to the source fixture.
A full restore alone cannot satisfy the partial recovery check. Run dense physical trials after the betas.

## First development sequence

1. Refresh dev, the workflow and branch rules. Pin exact source and tool versions. Reproduce the unresolved path failure and repeated-plan cost on disposable data. Keep controls for the wide-time case and exact group membership. A setup exception or missing program cannot satisfy a negative test.
2. Write the [portable-launch test](Implementation.md#original-launch-regression) first. Open the real Sources screen with the validated default and verify cancellation of a saved scan from GUI and CLI. Then use two sources, an empty directory, Unicode names, a file to move and a blocked path. Reject incomplete scope. Resolve the gap into a new observation. Persist only an approved revision. Require matching CLI, GUI and stored identity.
3. Test a foreign PAX fixture and separate ZIP fixture in the independent reader. Use current AP20 as a control. Compare full and selected restore without any project. Reject unsupported features, mismatched checksums, duplicated entries or path collisions with actionable diagnostics.
4. Add PAX plain and ZIP Store/Deflate through the new writer interface. Give the two groups different recipes and move one member. Build from the frozen revision, release original handles, copy from retained staging, interrupt once, reconcile, then verify. Rename the test-only source, workspace and staging paths out of reach. Restore using the replica on a clean second host. Compare the full path set, content, empty directories and all promised metadata independently.
5. Drive this same test from the portable CLI and the independently launched desktop. Compare the actual command pasted into a fresh shell. Check first use, review, cancellation, theme and focus during work, pause, retry and stale targets. Verify the permitted bootstrap footprint and zero additional operation writes before review.
6. Complete the format and interface matrix in vertical changes. Keep independent readers ahead of every new writer. Add wrappers, USTAR, GNU, V7 reads and ZIP64. Qualify 7z separately. Move remaining operations into their intended homes and remove replaced state owners and unreferenced code. Keep old recovery fixtures and named control readers available.
7. Reconcile the source map, operation ledger, docs and tests with the actual result. Run through G6 and G7. Publish a report with actual coverage, missing results and reasons. If any mandatory evidence is missing, stop at an unreleased development build with a reproducible next step.

## What belongs to each release

The [roadmap](../../../ROADMAP.md) owns the cumulative beta assignments. Beta 1 includes the entire former final scope. Finish the portable workflow, PAX, USTAR, GNU TAR, V7 input, ZIP64 and qualified 7z, multi-source and multi-location handling, conversion, cross-generation merge and split, recompression, independent recovery, accessibility and software scale and tape exercises. Keep the existing optional provider tests, including parity, native fidelity, snapshots and Everything. A physical result applies only to the tested combination.

The [CLI inventory](commands.psv) assigns 102 verbs to Beta 1, 15 to capability profiles, one to Beta 2 and one isolated legacy path. Count shared operations once and expose only usable capabilities. Later profiles follow the roadmap. Keep the reader ahead of each writer.

### Portable desktop evidence

On each Linux, Windows and macOS first-use host, download the qualified ZIP from
the same workflow run. Check its source, size, digest and extracted seal. Run the native launcher from outside
the program directory. Record the local ZIP digest, displayed source and
version. Require a pending workspace, explicit approval, touch navigation,
focus return, a named scan review in the accessibility tree, cancellation
without a submitted job and clean shutdown. Use a German browser locale,
320 CSS pixels, emulated 2× density and a 32 px default font. Follow
the real tab order through workspace review and approval, scan review and
cancellation. Check visible focus and record the steps on each host.
In a second workspace, keep a temporary scan, open a discard prompt in
another tab and measure a package. The plan must stay selected while
the stale prompt loses its action. Review and close the current project.
Check the three completed jobs in order, no retained source, scan or
plan in the workspace and unchanged input bytes. Compare the launch
receipt with the build receipt during release preparation.

On both Linux portable formats and the Windows and macOS ZIP, install
and validate the sealed kit. Use a separate same-version installation
with a different stylesheet as the prior control. Force exit 71 after
staging the sealed update and before committing the active version.
Verify the previous pointer and launch, resume, roll back, reactivate,
then uninstall with unrelated content present. Match both installation
digests across formats and hosts. This isolates the switch boundary.
Test actual prior-version migrations separately.

Use each activated CLI, the installed source distribution and the wheel
to scan, plan, build and verify the same three-file fixture. Remove the
source, workspace and installation. Run the copied reader under Python
with `-I -S` to restore one Unicode member and then the whole tree.
Compare paths, bytes, the empty directory and scratch cleanup. Match
the reader digest to this revision across all packages and native hosts.

Run first use with `--native-zoom`. A disposable Chromium test profile
uses the tab zoom API to change from 100% to 200% on the extracted
desktop. Require a halved layout width, doubled pixel ratio, unchanged
pinch scale and no horizontal overflow. Reach scan review and cancel
by keyboard, check the accessible names and return focus to the caller.
The receipt requires the actual transition on each host. Headless shell
checks without full Chromium cannot supply it. Human screen-reader and
physical touch observations remain separate.

In the live jobs test, name each card with its action, job identifier and
state. Check the accessible descriptions of its controls before pausing
and after the state changes. Keep the focused button and selection while
100 polls run with 150 history entries. Observe the atomic activity status
and history summary for redundant text updates. A reader test on the
target desktop must also check what the operator hears with multiple jobs,
a pause request, loss of connection, recovery and completion.

The [Linux field check](../../../review/field/README.md#current-software-qualification)
keeps the sparse terabyte observation independent of the wide timestamp
cases. A manual merge, missing observations, uncaught overflow or
incomplete disconnected restore invalidates the release receipt.

### Software scale evidence

The Linux scaling job runs the following cases in sequence to release scratch
between runs. Release preparation checks the revision and version of every
report, validates its contents and records the report digest.

| Input | Required result |
| --- | --- |
| One million imported EFU records | Complete counts, exact membership and query checks |
| One million empty regular files on the filesystem | 1,000 groups plus the root, all 1,000,000 files, 1,001,001 members and a ready plan |
| Five sparse trees at 0.5, 1, 2, 5 and 10 decimal TB | 1,000 files each, matching logical totals, observed allocation and the expected sparse expansion notice |
| Synthetic catalogue with 20,000,001 files | Reconcile each stored span against the generated IDs. Produce two legal data packages. Refuse the single over-limit receipt |
| One synthetic 100 TB file | Block at one byte below the required PAX allowance. Accept at the exact allowance and one byte above |

Use [the benchmark](../../../scripts/benchmark_v2.py) with one of
`--million-only`, `--filesystem-million` or `--sparse-sweep` per invocation.
[The catalogue trial](../../../review/scale/boundaries.py) uses `--large`
and `--evidence` on a clean checkout. Keep synthetic records, empty files
and sparse allocation separate from dense payload throughput and physical
readback. Time and scratch guards apply to the disposable jobs only.

## Qualification matrix

Use [the acquisition protocol](../../../review/acquisition-study/README.md) and [workshop fixtures](../../../review/workshop/README.md). Maintain a stable input manifest and independently generated truth list. Report host OS, driver and version, volume role and filesystem, storage type, controller, runtime and build, provider state, file and directory counts, name lengths, sparse versus allocated bytes, interruptions and exclusions. Record wall time, time to first progress, last source read and handle release, physical bytes where observable, process high-water memory, allocated database, WAL, journal, temp and export sizes, restarts, slowest query, UI stalls and recovery results. Preserve raw runs. Never substitute apparent TB divided by metadata time for throughput.

| Risk | Cases | Acceptance |
| --- | --- | --- |
| Limits and fidelity | Exercise the [boundary programme](ScaleQualification.md#boundary-programme), checked totals across SQLite, JSON and clients, an independent enumeration oracle, resource stops and compact catalogue comparisons. | Retain gaps, count every expected entry, refuse unrepresentable output before payload access, bound transient space and recover consistently. Record whether each result is representational, operational or qualified. |
| Workload | 0.5, 1, 2, 5 and 10 decimal TB. Separate fixed-count sparse sweeps, real mixed files, an actual million-file tree, a 10 million-entry catalogue and a large single file. | Beta 1 exercises actual million-file enumeration and 10 million-row stress. After all betas measure the representative 1 TB scan and plan and dense real 10 TB run. Label unrun cells explicitly. No crash, lost observations, duplicate members or silent gaps. |
| Providers | Windows and Linux on matched NTFS, exFAT and FAT32, native Linux filesystem, macOS native handoff. Compare direct Windows enumeration with cold index creation, warm Everything query and separate EFU import. | Same eligible membership and comparable evidence, or a reconciled difference by class. Measure setup and query separately. Record when a backend has weaker metadata. |
| Problem trees | Deep directory chain, long components and Windows path semantics, wide tree, zero lengths, empty parents, sparse files, hard links, reparse points, refused scope, dates outside supported ranges, removed or changed source. | A truth record for every entry or explicit gap. Compare scan, open, build, hash and restore separately. A complete plan cannot omit the final leaf. No uncontrolled recursion or retry. |
| Space | Short and long names, repeated revisions, interrupted transactions, compacted snapshots and exports. Fill the disposable control volume and simulate another writer consuming space. | Measure high-water bytes, fail or checkpoint before exhaustion, recheck free space and journal growth on restart, report retained scratch. Do not allocate from assumed compression. |
| Grouping | Exact-fit, oversize, full hosts, residuals, fixed recipes, locks, changed order, excluded empty subtrees and repeated edits. | Independent expected membership and decoded contents. Verify file and aggregate limits against actual sealed sizes and compare both revision histories. |
| Formats | Generate and consume fixtures in independent tools. Cover big and negative times, long and byte names, case, equivalent Unicode, global PAX records, GNU sparse/continued entries, ZIP boundaries, encrypted or unsupported input, interrupted streams and wrong extension. | Readable files match content and promised metadata. Unsupported semantics are diagnosed before publishing any unapproved result. Bound resources. Reader-first qualification applies per method. |
| Failure timing | Stop, restart or disconnect at enumeration, publish, receipt, finalisation and verification boundaries. Simulate slow I/O, a full target, scratch shortage, a short write, a stale selection and substituted media. | Compare pre/post filesystem state and recorded outcomes. No unowned cleanup or false success. Retain successful groups. Require explicit reconciliation when state is ambiguous. |
| Client | New operator, keyboard, touch, screen reader, 320 CSS px, 200% zoom, laptop viewport, high DPI, clipboard, Unicode and another locale. Use a newly extracted package. | All essential actions accessible and visible. Progress does not steal focus. Copy-pasted commands and GUI produce equivalent typed requests, results and stored evidence. Test a disconnected browser during a job. |
| Transfer | Separate source, stage and replica. Compare stream directly to stage versus short local spool then off-source encoding. Include highly compressible and already compressed data, measured sequential throughput and stalls. | Choose by time to last source I/O subject to fidelity, safety, memory and storage limits. Confirm no source reads during copy. Verify independent restoration after the source is disconnected. |
| Tape | Named model, firmware, host adapter, cartridge, capacity, compression setting, mounting or block mode, wrong media, short media, load and removal. Use disposable authorised data only. | Read back the intended volume, finalise, unload, reload, rediscover and validate independently. Test wrong-generation and changed-identity refusal. A successful directory copy or emulator is insufficient. |

Compare at least three repetitions on a healthy fixture where practical. Separate cold and warm caches. Keep the control and proposed build on the same physical setup. Report median and range, names of outliers and unobserved metrics. A solitary large run is one observation. The [prior million-entry import](../../validation/workshop-development.md) was slower in the later trial and the repeated plan took 572.26 s. Reproduce in isolation and profile coverage checks before claiming an improvement.

For the laptop, estimate from observed entries and name distribution. The earlier 1,600 bytes per file screening scenario gives 16 GB for 10 million entries and 160 GB for 100 million. With 100 GB free and a chosen 25 GB reserve, that scenario reaches about 46.9 million files. This is an illustration, no upper bound. Reserve space by observed local growth and handle unknown counts. Include database, journals, working revisions, provider data, export and import scratch. Exclude staged payloads from the control allowance and allocate them independently.

At Beta 1 begin the [3.x compatibility corpus](Implementation.md#compatibility-contract-for-3x). Freeze the public behaviour and artifacts at 3.0 stable. Do not require pre-3.0 parser syntax, schema support or import compatibility.

## Beta versioning and publication

Use `3.0.0-beta.1` for the public version, `v3.0.0-beta.1` for the eventual tag and `3.0.0b1` for the Python distribution. Increment the beta number for each published build. Use the [source and package digests](../../guides/installation.md#identify-a-development-build) for the numbered candidate. Rehearse with its own changelog section. Earlier alpha rehearsals used the Unreleased entry and have no publication channel. Beta and `3.0.0-rc.1` use the prerelease channel and never replace the latest stable download. RC 1 requires the full stable gate and is the candidate for final human usage/testing. The stable transition requires confirmation of the exact candidate; repeat affected gates for changes. See [SemVer](https://semver.org/) and [Python version rules](https://packaging.python.org/en/latest/specifications/version-specifiers/).

- Test distributable sources, wheel, launcher, local service, CLI, example commands and independent recovery kit in clean environments. Validate system tools before advertising a profile. Keep reader prerequisites and offline setup in the package.
- Update operator quickstart, migration and refusal notes, troubleshooting, capability matrix, command help, format and data specifications, dependency declarations, changelog and root navigation for the actual candidate. Remove unreachable active routes and release-only prototypes from packaged files. Keep prior documentation accessible as history.
- Keep the existing release checks, including all nine ordinary-file native handoff cells and Windows to Linux. Require every mandatory job on the exact proposed revision. Pin evidence to source tree, commit, environment, assets, hashes, scope and observed outcomes. Review warnings, skips and cancelled jobs independently.
- Before any authorised release, reconcile the code version, package metadata, display, tag and release scripts. Confirm no existing tag or artifact is replaced. Follow the repository's main-branch prerelease workflow after an explicit release decision. Keep stable selection unchanged. Download the actual release on a clean host, verify hashes and repeat an example restore. Do not call a prerelease stable or advertise untested media.
- If a gate fails, preserve the evidence and working reader. Resume with a focused fix or amend scope explicitly. Never bypass a required job because a previous version passed or a simulated control looked correct.
