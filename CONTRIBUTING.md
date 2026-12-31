# Contributing to Archivist

Repository: https://github.com/Julesc013/archivist

Use an isolated checkout and synthetic data. The application supports Python
3.8 and later; a maintained Python release is the default development choice.
Do not use personal archive payloads, real cartridges or credentials as fixtures.
Local development needs no repository service or account.

## Current release direction

Work on [3.0 Beta 2](docs/plans/3.0/Beta2.md) against the [queue](TODO.md) and [delivery gates](docs/plans/3.0/Delivery.md). Keep the standalone recovery control and use the [foundation checks](docs/plans/3.0/Foundation.md) when adding a provider or a public format. The offline review is a visual and behavioural reference. The [roadmap](ROADMAP.md) assigns later beta work and sets the stable compatibility boundary.

## Boundaries

`application.py` exposes shared operations. CLI and HTTP parse and serialize
inputs; they do not implement alternative packing, capacity or verification
algorithms. Domain modules own scanning, planning, encoding, copying and evidence.
`recovery.py` remains independently executable with standard-library imports;
zstd is an optional external decoder. See [architecture](docs/architecture/README.md).

For V2 maintenance, keep code directly in `source/`. Setuptools maps that directory
to the unique `archivist` namespace. V3 may replace this layout under its reviewed
module and packaging plan. Avoid empty framework directories and module splits made
only to meet a line-count target. Prefer typed boundaries and explicit byte and
evidence fields where they reduce ambiguity. Estimates, measurements and verified
observations must remain distinct.

## Local checks

For a quick reproduction from the repository root, use Python's built-in
test discovery or match part of a browser handler check by name. Use
`python` where that is the local Python 3 command.

```sh
python3 -m unittest discover -s tests -p test_workspace_bootstrap.py -v
python3 -m unittest discover -s tests -p test_scan_index_v3.py -k observed_rows -v
node tests/gui_state.test.cjs --match reopening
node tests/gui_state.test.cjs --match "workspace switching"
```

The name filter ignores case, prints each match and fails if nothing matches.
It exercises the shipped handlers in a small DOM. Run `npm test` for the full
handler and bootstrap reports. Run `python3 scripts/check_gui.py --help`
for the real browser walkthrough, including layout, focus and first use.

Use `python3 scripts/run_tests.py --workers 4 --quiet` on a development machine
with spare CPU, memory and temporary space. Workers run whole modules in
separate interpreters. The combined result checks discovery against all case IDs.
Use the serial default to isolate timing issues. The optional projection and
member-page benchmarks are described in the [development results](docs/validation/3.0-beta.1-projections.md).

From the repository root:

```sh
python3 scripts/run_tests.py --json-out /path/to/local-test-results.json
npm ci --ignore-scripts --no-audit --no-fund
npm run check:syntax
npm test
ruff check source scripts tests archivist.py install.py
ruff format --check source scripts tests archivist.py install.py
python3 -m mypy --strict --python-version 3.8 --follow-imports=skip source/contracts.py
python3 -m compileall -q source scripts tests
```

The Python suite uses unittest. OS/tool-specific tests report explicit skips;
a skipped native test is not a passing platform qualification. Preserve tests
of independent outcomes: overwrite refusal, tampering, interrupted publication,
exact-capacity retry, metadata closure and external TAR readability. Negative
fixtures must pass baseline validation before the intended mutation. An earlier
checksum failure does not test a later path-traversal guard.

Development requirements are pinned in `requirements-dev.txt`, with interpreter
markers where tool support differs. Setuptools/wheel build Python distributions;
Ruff checks source; Playwright and its browser binaries exercise the actual UI.
These are development dependencies, not mandatory application dependencies.
The strict typing gate applies to the isolated page/measurement contract module,
not the entire historical tree.
Feature probes and JavaScript syntax checks do not replace real browser tests.

## Build and distribution checks

Use a new output directory for each invocation:

```sh
python3 scripts/build_release.py --output /path/to/new/portable-dist
python3 scripts/check_release.py /path/to/new/portable-dist/archivist-*.zip /path/to/new/portable-dist/archivist-*.tar.gz
python3 scripts/check_python_distribution.py --build --output /path/to/new/python-distribution-check
```

The portable packager has an explicit file allowlist, ordering, timestamps, owner
IDs and permissions. Repeated identical-input builds are checked with the same
toolchain. Cross-toolchain compressed-byte identity is not promised. Existing
output names are refused. The distribution's internal SHA256SUMS covers selected
source files; keep the separately published archive digest as well.

Python-distribution qualification builds and installs without runtime network
resolution, launches the console command outside the checkout, checks packaged
static assets, runs a small archive workflow and tests independent recovery.
An sdist must retain the portable launcher and rebuild the same package inventory.

## CI and release

`.github/workflows/test.yml` defines native Python/OS tests, actual browser engines
and fallback modes, portable distribution checks, Python distribution checks and
native Everything/Btrfs/LTFS/scaling extensions. The browser gate exercises actual
PAR2 and binary user attributes. [Qualification instructions](docs/guides/qualification.md)
document optional digest-pinned downloads and exact native fixture boundaries.
The [validation record](docs/validation/README.md) records the environments and
outcomes that actually ran. Workflow definitions are not evidence of success.

The required gates also run the bounded seeded input/critical-mutation campaign and
three native corpus producers followed by all three cross-host consumers. Each
consumer validates the same-commit source corpora before invoking the trusted
standalone reader. Native metadata preservation, explicit portable/discard
policies and precise incompatible-host refusals stay distinct. The release
receipt retains original corpus bytes and their hashes. These checks do not
qualify physical storage hardware or every possible input.

After those jobs succeed, a read-only release-evidence rehearsal collects their
actual same-run artifacts and executes the complete preparer. It retains the
receipt, checksums and consumer reports without publishing. Explicit input patterns exclude rehearsal
outputs and generated evidence archives from later collection.

The release job requires a successful rehearsal and an explicit marker on
the head commit pushed to `main`. Use `[prerelease]` for a numbered beta or RC
and `[release]` only for an approved stable version. The workflow rejects a
mismatched version or both markers. Prereleases leave the latest stable
download unchanged. Publication is to GitHub Releases only. `scripts/prepare_release.py` assembles
release material and does not itself publish. It requires all 19 native report
identities, complete named browser flows, same-commit/version provenance and
passing extension reports before assembling assets. Do not bypass a failing gate or
remove an honest skip solely to obtain a green badge.

After assembly, compare all staged files with the expected manifest, using the
original qualified hashes for each distribution. Rehearse both launchers, a
wheel install, a source rebuild and standalone recovery from the staged files.
The same consumer checks run again against the published bytes. The rehearsal
cannot establish what a user downloads.

The separate read-only download job checks the tag, release channel and eight
downloaded assets. It compares the downloaded manifest with the hash captured
before upload and verifies every asset before running either package probe.
It checks both portable launchers, installs the wheel, rebuilds from the sdist
and tests the standalone recovery helper. A failed readback can occur after
publication. Inspect the tag, release and job logs before any follow-up.
Never retry publication to repair a post-publication failure.

A released tag and its assets are immutable. Post-release documentation and
maintenance commits do not authorize publication of the same version; record
future changes separately and use a new version for a subsequent release.

`source/__init__.py` owns the product version. Keep the matching bracketed
version heading in CHANGELOG.md. Archive formats, workspace schema and public
operation contracts have independent compatibility rules. Existing AP20 format
identifiers are data, not branding: preserve their meaning in V2 and in any
optional V3 reader; do not reuse them for an incompatible replacement. V3 need
not retain an AP20 writer or migration path. See [ROADMAP.md](ROADMAP.md).

A contribution is ready when its bounded behavior, failure cases and evidence
are reviewable together. Update the current release backlog, [TODO.md](TODO.md)
navigation and affected contracts; retain historical acceptance IDs. Keep observed
test counts in validation evidence rather than copying
them into every document. Physical adapters need tests on the named hardware.


## Candidate preflight

Before the full suite or a release-run request, exercise the real provisioning
helper on owned temporary directories and the evidence admission fixtures.
On POSIX shells, from the repository root:

```sh
bash -n .github/scripts/configure-apt.sh
python -m compileall -q source scripts tests .github/scripts archivist.py
PYTHONPATH=tests python -m unittest -v test_configure_apt test_ci_apt_sources test_control_file_identity_v25 test_release_handoff_gate_v25 test_release_preparation test_published_downloads test_native_fixture_safety
npm ci --ignore-scripts --no-audit --no-fund
npm run check:syntax
npm test
```

The fixtures do not run sudo or alter host package repositories; do not invoke
the runner provisioning entry point on a workstation. The fast CI job must
succeed before the expensive matrix. It is not a replacement for the complete
native/runtime/browser/filesystem/distribution and independent-recovery gates.
