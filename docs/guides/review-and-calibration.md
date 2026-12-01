# Plan review, estimates and duplicate reports

These tools use the same operations in the CLI and local browser. Their output
is review evidence. Build, copy and restore still obtain a current preflight.

## Export a review

Replace `PLAN_ID` with a saved revision. The optional media file uses the same
schema as `allocate`; `--bundle` uses measured stored-object lengths from a built
set when available.

```sh
python archivist.py --workspace ./evidence review PLAN_ID --media ./media.json --bundle ./archive-set --output ./review.json
python archivist.py --workspace ./evidence review PLAN_ID --output ./review.html --format html
```

Choose a new output file outside recorded source roots, the workspace and the
archive set. Publication refuses an existing file, including a competing file
that appears after review starts. The HTML document works offline and contains
no JavaScript or external resources. Labels, filenames and command arguments
are escaped as text.

The default page contains at most 100 packages. `--limit` permits 1–1,000 and
`--offset` selects subsequent rows. Every exported collection states its total
and omitted count. Media selections that exceed the page are visibly incomplete
and do not receive an executable recovery command. The page-level command selects
the displayed packages plus their available directory metadata; it does not
implicitly select other plan pages. Commands are argument lists with explicit
archive/output placeholders, not shell scripts.

Review reads observations, sealed metadata and object lengths, not source files
or archive payloads. It does not establish that disks remain online or payloads
remain intact. The JSON digest identifies the review document's contents; it is
not a signature or an execution approval.

## Compression history

Successful builds record their freshly verified package lengths automatically.
An explicit calibration rereads and decodes an existing set before recording its
measurements:

```sh
python archivist.py --workspace ./evidence calibrate ./archive-set
python archivist.py --workspace ./evidence estimates PLAN_ID
```

The original source disks need not be online. Measurements retain encoded and
decoded TAR lengths, logical lengths, artifact digest, codec, compression level,
preservation profile, data-class basis and verification provenance. Rechecking
the same encoded artifact does not turn one sample into several samples.

Future forecasts match the codec, level, profile and extension-based data class.
A class is dominant when it accounts for at least 80% of logical bytes; otherwise
the package is mixed. Target logical size must also be within a factor of 16 of
the sample. These are disclosed applicability rules, not statistical proof that
two datasets compress alike. History inspection retains the latest 4,096
measurements and reports when older samples were omitted.

| Basis | Meaning |
|---|---|
| `HEURISTIC` | No matching measured history; use the conservative TAR estimate |
| `CALIBRATED` | Project a weighted encoded/TAR ratio from matching measured builds |

Calibrated results disclose sample counts, sample byte totals and observed ratio
ranges. Those ranges are not confidence intervals and do not bound future
content. A forecast includes the estimated TAR framing cost but is not a full
media footprint: manifests, receipts, recovery kit, parity and media reserve
still consume space. The allocation operation shows the forecast separately and
continues to authorize placements using actual bytes or conservative bounds.
No hardware-compression credit is added.

Use `--preservation posix-user-xattrs-v1` when reviewing a future extended-profile
build. Baseline and extended-profile measurements are not pooled. Historical
measurements do not mutate saved grouping, codec or revision decisions.

## Non-destructive duplicate review

```sh
python archivist.py --workspace ./evidence duplicates PLAN_ID
python archivist.py --workspace ./evidence duplicates PLAN_ID --bundle ./archive-set --member-limit 10
```

Without a bundle, the report uses content hashes requested during inventory
with `scan --hash-files`. A bundle supplies hashes from sealed member manifests
when the scan did not hash files. The report compares SHA-256 and logical length,
shows how many files lack hash evidence, and pages groups and their example
members. It uses a temporary disk-backed index that is removed on completion or
failure.

This is a report about recorded observations. It does not reread current source
contents or archive payloads, delete anything, change package membership or
introduce dependencies between independently recoverable packages. Reported
redundant logical bytes are not guaranteed compressed-media savings. Use an
ordinary verification operation to check the current archive bytes.

## Filter recovery search

```sh
python archivist.py --workspace ./evidence find ./archive-set Photos --kind file --min-bytes 1MB
python archivist.py --workspace ./evidence find ./archive-set Photos --package P000001
```

`--kind`, `--min-bytes`, `--max-bytes` and repeated `--package` options narrow
matches. An empty query is allowed when an explicit filter is present. Subtree
mode still matches complete path components, so `Photos` does not match
`Photos-old`.

Search reports matched members and bytes separately from whole-package members
and bytes. Restoring its selection can extract files outside the filter match.
Available directory-metadata dependencies are included in the proposed selection;
missing dependencies and missing decoder tools remain visible. An explicit
restore package list continues to mean exactly the supplied package IDs.

## Typed boundary and scaling checks

`source/contracts.py` contains the runtime-checked page and compression-evidence
models. Its development gate is deliberately narrow:

```sh
python -m mypy --strict --python-version 3.8 --follow-imports=skip source/contracts.py
```

The million-entry experiment imports synthetic EFU metadata, plans exactly one
million file entries, checks independent count/membership/query invariants and
records RSS, query timings, directory-cache occupancy and workspace size:

```sh
python scripts/benchmark_v2.py --million-only --temporary-parent /path/to/test-storage --max-seconds 1200 --output ./scaling.json
```

It creates its own temporary directory, freezes the Python inputs with their
digests, uses one workload worker at a time, and removes its fixtures afterward.
Choose an existing storage directory with at least 2 GiB available. The report
identifies the actual filesystem; the default system temporary directory may be
RAM-backed. This is metadata scaling evidence, not one million physical-file
reads, source payload throughput, tape throughput or a whole-system RAM limit.
Timeouts and setup failures produce failed evidence rather than a passing claim.

## Extended-profile estimate allowance

`--preservation posix-user-xattrs-v1` does not read source attributes during a
review. Each package therefore adds a pessimistic 128 KiB PAX allowance per
file/directory to its stored baseline TAR estimate. A separate 256 KiB/member
allowance covers a valid bounded manifest line plus gzip framing/expansion for
staging/media. Reports expose the TAR, manifest and combined allowance fields
and their profile-limit basis; these are not measured attribute sizes. Actual
build preflight reads current metadata and can produce a tighter review.

Historical compression ratios are applied to the explicitly adjusted TAR input,
not a baseline-only number presented as an extended bound. Large empty-attribute
trees can consequently have loose worst-case forecasts. The conservative
fallback and no-source-read boundary take precedence over an attractive estimate.

For a review of an extended-profile build, select the matching `--preservation`
value. An explicitly incompatible profile and `--bundle` fail rather than
borrowing misleading measured sizes. Unbuilt PAR2 sizes are excluded because
parity is a build option, not plan membership; build preflight budgets the chosen
percentage, and a completed bundle supplies measured sidecar lengths for allocation.
