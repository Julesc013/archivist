# Production foundation and Beta 1 design checks

[Start work](Implementation.md) · [Release sequence](../../../ROADMAP.md) · [Evidence gates](Delivery.md)

## Treat the prototype as an executable design reference

The accepted [workbench](../../../review/workbench/Workbench.html) combines screen rendering, mutable example state, simplified grouping, timer-driven jobs and input handling. The HTML rebuilds panels from demonstration data. [shared.js](../../../review/workbench/shared.js) contains illustrative command quoting and drive rules. Those are useful for rehearsing interactions. Promoting them wholesale would create a second planner, device policy and source of operation truth.

| Carry forward | Extract only after a focused test | Keep out of the product |
| --- | --- | --- |
| Sidebar, one primary action, spacing, visual hierarchy, contextual tabs, one-button system-aware theme, progress behaviour and operator language | CSS tokens, icons, accessible table and inspector patterns, segmented-bar geometry and keyboard actions. Port the user journeys to real packaged-client tests. | Global demo object, inline scripts and handlers, redraw of the whole application, seeded volumes, calculated example costs, fake progress, command construction, drive eligibility and mock approvals |
| Questions posed by the simulated controls and negative scenarios | Typed format profiles after independent reader, device and cost tests. Translate fixtures into independent expected results. | Treating a successful mock action, browser screenshot or tool trial as an operational pass |

A copied function earns its place by having one owner, a narrow interface, tests with real data and no implicit dependency on demo state. Never import from `review/` into `source/`. Keep the simulator independently runnable until the working application can reproduce the journeys. Retire the duplicate example at parity and preserve its last Git revision.

## Production boundaries

Use the current portable Python package, local HTTP transport, SQLite and browser platform. Begin with plain JS modules and CSS, system fonts and existing launchers. Keep a single explicit asset allowlist, correct MIME types and the current content policy. Test both source and packaged paths when adding modules. Avoid a new dependency or build step unless a real requirement demonstrates its value.

1. **Shell** owns the visible route, project identity and generation, nav list, focus recovery and job indicator. Keep one sidebar and a narrow drawer sharing the same route IDs. Changing its visual placement should change composition and layout alone. Provide renderable task content without assuming a particular aspect ratio.
2. **Task controller** owns a bounded query, selection IDs, unsaved edits and local view state. Subscribe to events by project generation and attempt. Reject stale responses, release subscriptions on navigation and preserve the focused row. Never rebuild the list on a progress tick.
3. **Presentation** accepts data and raises intent. Keep semantic colour, spacing, type, motion and breakpoint variables separate. System preference applies until one manual toggle. Preserve unsaved edits, scroll and keyboard focus. No accent, density or alternate-navigation settings. Use the same keyboard-accessible rows as alternate targets for small chart segments.
4. **Operation service** owns option resolution, affected paths, command rendering, policy, current capability checks, approval, submission and results. Use the [shared contract](Interface.md#preview-and-commit) for desktop and CLI. GUI and CLI are siblings. Invocation from either must be observable without a shell wrapper or duplicate validation code.
5. **Domain owners** own decisions. Planning and capacity consume recorded entries and bounds. Writers stream to new objects. Copy owns byte-preserving placements. Recovery consumes verified portable records and ordinary files without a live project. Keep all product decisions out of templates.

### Concrete first integration

Take one disposable source with a known inaccessible subtree. Ask the service for a scan preview from both clients. Compare canonical inputs, source identity, provider, coverage, allowed effects and command arguments. Change the workspace during review and require the old preview to expire. Repeat, cancel and compare the workspace with the allowed bootstrap footprint. Accept a fresh review and compare observed membership, gap reason, receipt and ability to reattach after losing the browser. A complete plan must refuse that gap. Use the same scenario from the packaged program on a clean host.

Use one diagnostic trail indexed by operation ID, revision, correlation ID, attempt, event sequence, phase and reason code. Preserve the original error with cleanup and notification failures as secondary observations. Make effect previews and bounded redacted diagnostic exports human-readable. A developer should be able to locate a failed transition without tracing UI state or opening a source disk again.

## Prove the future contracts in Beta 1

For each later wave add a small fixture and independent assertion now. These are format and behaviour experiments on disposable inputs. Shipping the later feature, an unused provider implementation or an empty menu is unnecessary. Store the smallest successful fixture and expected result with the version it exercises.

| Later change | Exercise before Beta 1 | What must remain true |
| --- | --- | --- |
| Beta 2 · consolidation | Reopen with stale selections and a disconnected source. Replace an open workspace with another collection. | Retain usable choices, stop on identity change and keep both databases intact. |
| Beta 3 · deferred readback | Load a written, unchecked placement alongside a verified sibling. Restart and compare. | No promotion to verified, no unsafe reclaim and no mutation of the generation. |
| Beta 3 · migration and new formats | Swap a source for a target with one drive and a bounded spool. Withhold an optional decoder. | Attachment changes invalidate approval. The affected unit reports its dependency. Other independent units remain recoverable. |
| Beta 4 · incremental and snapshots | Apply an entry delta with a missing sequence, then a snapshot with a different identity. | Mark incomplete coverage and require reconciliation. Existing revisions remain reproducible. |
| Beta 4 · parallel and rolling storage | Compete for the same backing pool via two mount aliases. Interrupt a lease owner. | One reservation ledger, bounded queues, no double allocation, no deletion before verified ownership. |
| Beta 4 · richer metadata and images | Try unknown optional fields, an unsupported required fidelity feature and a non-seekable input. | Preserve optional data. Explain unsupported requirements before a target write. Never claim random access where it is unavailable. |
| Beta 5 · protection and spanning | Reference a required protection profile and ordered parts. Remove a part, swap its identity or omit recovery material. | No secret stored in a manifest, no plaintext fallback, no false success, no overwrite. Record dependency closure and require a reader before enabling a writer. |
| Stable · additions and rollbacks | Replay every beta's golden projects, commands, results and kits. Include a future schema and an interrupted upgrade. | Recover supported inputs, or clearly refuse unsupported pre-stable data with a matching reader route. Once stable, prior stable 3.x support is mandatory. |

[One drive bay](../../../tests/test_volumes_v23.py) uses two directory
trees at a single path and a separate intermediate replica. Exercise its
exact configured budget and a one-byte deficit. Interrupt the second
copy before readback. Require a new review after registration changes
while keeping validated partial objects. Restore with the isolated
reader after disconnecting the input, project and intermediate set.
The [checked-copy route](../../../tests/test_replicas_v21.py) additionally
binds the input attachment and receipt to each review. A missing marker
or failed check prevents an automatic second leg. This uses a complete
intermediate on disposable paths. A smaller rotating spool, unattended
media turns and physical removal still need separate evidence.

[Observation comparison](../../../tests/test_observation_diff_v23.py)
exercises the skipped sequence and a changed snapshot. The
[shared ledger](../../../tests/test_claim_ledger.py) covers competing
processes and a killed owner. [Pool checks](../../../tests/test_pool_accounting_v24.py)
cover shared capacity across distinct paths. These are contract tests
for later incremental and rolling workflows.

The [unchecked sibling fixture](../../../tests/test_retention_v23.py)
models a written copy beside a real checked copy. Reopening twice must
leave both the staging catalogue and the unchecked receipt intact. It
exercises refusal and independent recovery. The deferred writer and
promotion after a later readback remain Beta 3 work.

Keep schema versions for portable entries, manifests, settings, jobs and receipts independent of the program version. Record required versus optional capabilities explicitly. Never reinterpret an existing identifier. If a fixture requires a breaking change, resolve that specific representation during beta and record the upgrade and reader path. Do not use indefinite compatibility speculation to postpone the first functioning workflow.

[Project import](../../../tests/test_ap2_projects.py) carries an opaque
optional field through an offline save. Future fidelity, part and
protection requirements stop both project readers before SQLite expansion.
[Sealed kit checks](../../../tests/test_recovery_commands_v242.py) put
each unsupported requirement in a disposable archive catalogue and then
in a package receipt. Even if the helper advertises the same promise,
the application and isolated RESTORE.py must identify the requirement
and leave no output or scratch files. These fixtures exercise refusal
before any future writer is enabled.

[Sequential recovery](../../../tests/test_transport_reader.py) checks
the bootstrap, ordered group identity and declared requirements before
extraction. Preserve verified earlier groups across an interrupted or
unreadable tail and report the exact missing groups. A simulated
filemark gives no evidence about a physical transport.

[Ordinary readers](../../../tests/test_foreign_archive_v3.py) check a
non-seekable input and a handle whose seek fails despite reporting
support. ZIP and 7z need random access. The compressed TAR adapter only
skips forward. A selective restore replays the original handle, so even
this workflow needs a seekable original or a verified local copy.

## Runtime and dependency decision

Keep **Python 3.8 syntax and standard-library compatibility** for the portable core and recovery reader where the current test matrix proves them. Keep SQLite 3.31 and capability checks as the starting floor. Prefer maintained Python for actual use and development. [CPython's support table](https://devguide.python.org/versions/) records 3.8 end of life on 7 October 2024. Compatibility does not provide upstream fixes. Test the oldest advertised interpreter and maintained hosts, with and without each optional provider. Keep developer-only tools and provider prerequisites separate. Never install dependencies during a restore. Require a named failure, alternatives and a compatibility decision before raising a public minimum.

## Definition of maintainable

A second format can be added without changing job states, navigation or the approval service. A second device can be registered without changing archive identity. A layout change requires no backend changes. A changed default has one definition and one test across both clients. A restart can be explained from persisted evidence alone. Require these outcomes in reviews instead of arbitrary file-size or abstraction targets.
