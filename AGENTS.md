# Working on Archivist

Read `README.md`, `docs/specs/`, `TODO.md` and `ROADMAP.md` before changing behavior.
For the current Archivist 2 implementation, keep code directly in `source/`;
the portable launcher and installed package use the same modules. CLI and HTTP
adapters call `Application` operations rather than implementing separate workflows.

## Release scopes and planning

The [current plan](docs/plans/3.0/README.md) makes 2.4.3 the final planned
Archivist 2 release. Skip a public 2.5 release by default; its transition work
belongs in 3.0 unless a documented exception provides an independently useful
release. Earlier 2.4.4/2.4.5 sequencing is superseded, not additional required work.

The owner authorizes deliberate breaking changes in 3.0 and reports no retained
data requiring migration. Evaluate formats, commands, schema, filenames, runtime
floors and source layout on their merits; V2 compatibility is not a permanent
requirement for V3. Record replacements and any optional legacy reader in
[decisions](docs/plans/3.0/Decisions.md). Planning does not change current behavior
or freeze every proposal: implement and qualify each accepted contract deliberately.
Keep published tags, artifacts, frozen fixture bytes and historical evidence intact.

The [release backlog](docs/plans/3.0/annexes/15-release-backlog.csv) owns the
69 current work packages, all initially OPEN. Update that ledger when a package's
acceptance is evidenced; do not duplicate it or mark a package implemented because
its plan or mockup exists. `TODO.md` remains the active-work entry point and
historical acceptance ledger.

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

The release workflow publishes only a stable version on a main-branch push whose
commit message contains `[release]`, after every required job succeeds. Use that
marker only for an intended release. Never overwrite a published tag or artifact.
