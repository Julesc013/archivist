# Working on Archivist

Read `README.md`, `docs/specs/`, `TODO.md` and `ROADMAP.md` before changing behavior.
For the current Archivist 2 implementation, keep code directly in `source/`;
the portable launcher and installed package use the same modules. CLI and HTTP
adapters call `Application` operations rather than implementing separate workflows.

## Release scopes and planning

For the next 3.0 design decision, consult the [RC1 review](docs/plans/3.0/rc1/README.md)
and [delivery gates](docs/plans/3.0/rc1/Delivery.md). The interactive files under
review/rc1-design are offline design studies. Preserve the distinction between
proposed interfaces and installed behaviour.

The [3.0 workshop decision](docs/plans/3.0/Workshop-Decision.md) and
[implementation agreement](docs/plans/3.0/Workshop-Implementation.md) govern dev.
Use one implementation and compare each replacement with the existing reader
and release fixtures. Keep the [2.x plan](docs/plans/2.4/compatible-2x-delivery-plan.md)
for compatible maintenance. Preserve published tags, artifacts and evidence.
Use TODO for active work. Never infer a passed gate from an earlier version.

## Compatibility and safety

- For Archivist 2, the core runtime floor is Python 3.8 with SQLite 3.31.0
  and checked capabilities.
  Keep annotations deferred and avoid APIs absent from the floor without guards.
- For Archivist 2, browser bootstrap syntax is ES5; the interactive application
  is ES2017.
  Detect capabilities and explain missing ones. Do not weaken CSP or path checks.
- V2 maintenance preserves its AP20 format IDs, reader interfaces and valid data.
  A V3 replacement needs its own explicit contract and independent recovery tests;
  historical AP20 support is optional, not an implicit constraint on that design.
  Product naming and software versions are separate from on-media format versions.
- Preserve immutable observations and revisions, exact-once logical membership,
  source-change detection, no-replace publication, cancellation and readback.
- Recovery must work without the application workspace or an installed Archivist
  package. In V2, `source/recovery.py` is also the generated standalone `RESTORE.py`.
- Preserve the primary failure when cleanup or a progress observer also fails.
  Never turn an incomplete operation into a successful one.

## Verification and releases

Run focused behavioral regressions for the change, then the relevant CI gates.
`python scripts/run_tests.py --quiet` runs the Python suite. `npm ci --ignore-scripts`
and `npm run check:syntax` check browser syntax; `npm test` tests UI state handling.
Development dependencies are optional and are not application dependencies.

Keep `README.md` an evergreen project landing page and succinct first-archive
entry point; use `docs/README.md` to navigate the maintained guides and contracts.
Keep release-specific changes in `CHANGELOG.md` and exact-source records in
`docs/validation/`. Keep current work packages in the linked release backlog,
historical acceptance IDs in `TODO.md`, and sequencing in `ROADMAP.md`.
Record the exact environment, commit, failures and skips for claimed
qualification. Historical evidence is never proof of a newer build. Real hardware
claims require hardware evidence.

The release workflow publishes a stable version only on a main-branch push
containing `[release]`, or an explicit numbered release candidate only with
`[prerelease]`, after every required job succeeds. A candidate never becomes
the latest stable release automatically. Use only the matching intentional
marker; never overwrite a published tag or artifact. The exact Windows-to-Linux portable handoff gate remains required within the
full nine-cell native Windows/Linux/macOS ordinary-file handoff matrix. All earlier release gates remain required. Fast preflight checks gate expensive native jobs; they do not replace them.
