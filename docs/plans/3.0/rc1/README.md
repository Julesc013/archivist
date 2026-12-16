# Archivist 3.0 RC1 implementation plan

**16 December 2026 AEDT · Design direction accepted with amendments · Release remains on hold.**

**[Start implementation here](Implementation.md)** · [Offline design examples](../../../../review/rc1-design/README.md) · [Qualification gates](Delivery.md)

The operator accepted the sidebar, layout and task flow. The implementation handoff settles launch, workspace authority, appearance, ownership and the 3.x compatibility promise. Use the [f18ba7a checkout](https://github.com/Julesc013/archivist/commit/f18ba7a4c25a022efbaee782ef2437c591461b72) as the incoming baseline. Its application source is unchanged from [1d39483](https://github.com/Julesc013/archivist/commit/1d39483a8232201a8523f9ed154d914bbcd86697). The application still identifies as 2.5.0-rc.1. The offline documents illustrate intended behaviour. They do not change the product or qualify a release.

**Recommendation.** Treat the interface, working schema, operation model and ordinary archive contract as a 3.0 change. Replace the entire user experience in tested increments inside the existing repository. Keep the independent restore path and measured 2.x behaviour as controls. Start with the failing launch test, then prove recovery through the new contract. Freeze the contract only when the new consumer can independently recover the promised output. Keep the released 2.4.4 and 2.5.0-rc.1 artifacts intact. Do not spend a release cycle on RC2 without a new compatible maintenance need.

| Alternative | User outcome | Evidence and cost | Decision |
| --- | --- | --- | --- |
| Patch the present shell and keep the plan grammar | Familiar UI with extra switches | Least immediate code churn. It leaves per-group formats, generation identity, independent recovery and review semantics fighting the previous model. | Use only for a blocking 2.x defect. |
| Replace every subsystem at once | Maximum freedom at day one | Loses controlled comparisons in exactly the areas where failure can lose data. Rebuilds packaging, device research and portability tests before proving recovery. | Reject. |
| Break the public design once and replace each owner behind one operation boundary | New workbench, command help and data model. Old output remains recoverable. | Requires a short-lived comparison path and deletion conditions. Permits measured changes and rollback at each boundary. | Choose this route. |

## Reference documents

1. [Operator experience and CLI](Interface.md) gives screen states, interactions, presentation, write review, accessibility and desktop integration. [commands.psv](commands.psv) is the draft grammar. The CLI HTML also captures current help, including groups.
2. [Architecture, storage and formats](Contracts.md) states what is authoritative, what can be discarded, what must be preserved and how devices qualify. [profiles.json](profiles.json) captures the proposed format, method and media matrix and external sources. [format-trials.json](format-trials.json) records direct tool exercises.
3. [Development and release](Delivery.md) orders the changes and the evidence required to ship them. [ownership.csv](ownership.csv) assigns every current application source file to a proposed owner. Move a file only as its responsibility changes.
4. [scope.psv](scope.psv) amends all 69 previous work packages. [historical-routing.csv](historical-routing.csv) retains all 312 earlier requirement IDs and parent links. Resolve IDs against [the 69 records](../annexes/15-release-backlog.csv), [the first trace](../annexes/12-requirement-trace.csv) and [the prior trace](../annexes/17-prior-requirements.csv). The Architecture review joins this material. Recheck means the obligation survives with a fresh evidence requirement. A parent disposition never passes all its children.
5. [Existing operation surfaces](../operation-surfaces.csv) still own 93 read, 55 write and 8 lifecycle registrations. Command translation, exposed capability, UI completion and independent recovery are four separate checks. Counting entries in a map proves only coverage of the inventory.

For proposed 3.0 behaviour this packet revises the 6 December redesign, 15 December workshop, 16 December implementation agreement and later synthesis where they conflict. Current [2.x contracts](../../../specs/README.md) remain specific to that implementation. Use the [validation ledger](../../../validation/README.md) for results. Do not overwrite earlier evidence or infer current behaviour from a report.

## Resolution of the earlier decisions

| Decision family | Disposition |
| --- | --- |
| D01–D06, D25 | Earlier 2.4.3 and unpublished 2.5 assumptions have expired. Preserve published releases, fresh 3.0 projects and old reader access. No destructive upgrade. |
| D07–D10, D19, D29 | Standard payloads first. Use PAX TAR without software compression as the default, including inside a catalogued set. Keep the checked AP20 writer and reader as comparison fixtures. Accept a thin collection only after independent restore, partial-copy and cost comparisons. BagIt can be an optional interchange profile. OCFL is separate repository work. |
| D11–D14 | One application, local database, typed commands and replaceable providers. Preserve the existing runtime floor for the control. Evaluate a higher target for new packaged builds against actual hosts and old-reader requirements. No floor change in this review. |
| D15–D18, D26 | Use one sidebar, the approved spacing, responsive table and inspector, direct portable launch and one light/dark toggle. Keep offline search, Windows to Linux rebinding and selected restore. One-drive migration needs a bounded independent spool and a separate media-turn state machine. |
| D20–D24, D27–D28 | Reserve capability and dependency fields now. Use measured retrieval and exposure cost. Keep verification evidence distinct from transfer. Ship only outcomes exercised by real consumers. Defer general spanning, encryption and shared chunk ownership until their reader contracts work. |

### Acceptance checks for the working application

- Launch directly into Sources. Check **Sources → Plan → Stage → Copy** with **Recover** always available. The validated application default opens automatically. Require one review for each user-initiated persistent operation.
- Move a subtree and change one archive from PAX to ZIP without affecting other groups, losing selection or modifying a sealed copy.
- Adopt the catalogued set as the default output profile with ordinary PAX payloads. Offer ordinary archives alone explicitly, with a precise list of lost capabilities. Keep a conservative V7 reader. Use a qualified 7z provider when present.
- Keep checked copy as the first operational profile. Let the user run comparison again or skip any extra comparison. Introduce deferred readback only once independent receipts, restart and retention prevent an unchecked copy being treated as verified.
- The initial candidate targets mounted filesystems. Leave unqualified tape, metadata and provider combinations visibly unavailable. Do not claim tape readiness without the named physical tests.

## Why keep parts of the current implementation?

The [workshop records](../../../validation/workshop-development.md) already show a checked local recovery of 372 files, bounded evidence for 15,503 sibling-size sets and a fix for an out-of-range time representation. The recorded example contained an 88-byte object. The 88 MB problem is also covered by a separate test. Preserve both. A 4,405-byte path still missed a leaf. The earlier [acquisition study](../../../validation/acquisition-study.md) and later workshop runs use synthetic data. A sparse TB count, a prebuilt EFU import or a copy between directories does not establish real-device reliability.

The product currently uses `tarfile.PAX_FORMAT` in [source/artifacts.py](../../../../source/artifacts.py). AP20 is a real recovery and metadata contract around that payload. Adding a selector above that writer would leave cost calculations, naming, inspection, copying, cataloguing and independent decoding incorrect. Change each dependent consumer with a new profile. The [format lab](../../../../review/rc1-design/Formats-Media.html) is a template, rendered with the review builder.

## Development boundary

One project, one dispatch path and a separately usable recovery reader. Keep a new request model and UI independent of any old CLI parser defaults. Do not build a plugin marketplace, remote service, generic shell, home-grown TAR parser, universal tape writer or parallel archive engine. Small adapters can use well-tested libraries with independent fixtures. Remove a superseded interface and its duplicate state once both operator paths use the replacement and its tests cover the real contract.

Apply the [four earlier engineering reviews](../Workshop-Decision.md#engineering-review-used-for-this-decision) as working methods. Compare alternatives against one recovery task. Trace caller to outcome, make a behavioural test fail for its intended reason, define benchmark units and confounders, try real controls and remove the displaced path. Check the implemented workflow against the accepted design before freezing the stable contracts. No external skill, code generator or bundled prompts are runtime requirements.
