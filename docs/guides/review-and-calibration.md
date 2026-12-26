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

## Check one archive before deciding whether to read files

Select a payload package and choose **Estimate size**. Archivist prices
that package from the recorded data. The source may be offline. The
three figures answer different questions.

| Display | Use |
| --- | --- |
| Grouping size | How much of the plan's group limit this package uses, including base framing allowances. |
| Projected size | How large the encoded archive may be with the selected setting. |
| Archive budget | What to allow for the archive without counting compression savings. TAR wrappers include extra room for possible expansion. Staging has separate costs. |

For ordinary ZIP Store and 7z Copy groups the service calculates the layout
from the recorded paths and file lengths. This includes ZIP64 fields, 7z
integer widths, empty streams and the namespace. It reads inventory rows
in archive order and opens no originals. A complete trial or verified
build is listed separately. The result does not include the manifest,
recovery kit, parity or storage allocation.

Use the exact package ID in the chosen plan to check the same archive
from a terminal.

```sh
python archivist.py --workspace ./evidence estimates PLAN_ID --package P000001
```

A verified build of the same observation and setting is the strongest
evidence. Otherwise the forecast can use an earlier reviewed measurement,
similar verified builds, or a file mix and header estimate. The panel
identifies the basis. For a complete plan in memory, expand **Size, time
and tape estimates** in its results or run `forecast --ram-project ID`
in the same shell. For a reviewed measurement choose **Edit on Plan**,
select a package and open **Estimate size… → Review sample**. Confirm
the proposed read only with the original source connected. Save a new
copy to include the result. A project imported into a disk workspace
requires a new source binding before measurement.

## Estimate plain TAR with the source disconnected

Open **Size, time and tape estimates** beside the saved plan totals.
The baseline forecast includes the separate PAX archive of directory
metadata. For plain PAX and USTAR, Archivist uses stored lengths, file
padding, headers, end records and 10 KiB rounding. It accounts for
additional PAX path blocks using the existing plan allowance. Names
near a block boundary and extra numeric records can change the result.
GNU long-name headers require a walk of the saved paths. None of
these calculations read original contents. Space checks still use
the larger safety allowance.

## When every byte already fits

For a fully covered small group, Archivist reuses the approved bytes. A
`complete_tar` result assembles the names, actual header dialect, times,
modes, empty members and block padding in build order. Each setting gets
one stream trial. A `complete_container` trial restarts at file boundaries
and uses the actual ZIP or 7z names. The uncompressed reference still shows
raw sample bytes. The projected archive includes framing. No additional
source data is opened by this choice.

The planned setting and common comparisons both try the whole package.
All settings reuse one read of the reviewed bytes. A complete trial
requires coverage of every payload byte and representable headers.
Empty files contribute headers even though they consume no payload reads.
The review checks available working memory and the read allowance.
If the complete trial would exceed either, review the smaller selection.
An explicit whole-package request stops instead. Review shows the memory
estimate separately from the original bytes to read.

The estimate includes one 10 KiB TAR record, two end blocks, five 512-byte
blocks per entry, twice the UTF-8 name bytes and the selected file data.
Allow eight times that total for transient objects, framing, encoding and
readback. The same estimate covers a complete container trial. This is a
working allowance. Codec-specific allocations and actual peak RAM vary.
The trial shares the memory reservation with project image operations
and releases its claim on exit, including cancellation.

The reader checks the approved file ranges, measurement settings and
temporary project again before opening any file. A change to those inputs
requires another review. A change in free memory alone can leave the same
read valid.

These estimates are advisory.
They describe the payload object. Receipts, directories, parity, file marks,
filesystem allocation and tape-drive hardware compression are separate.

### Estimate tape usage without granting extra capacity

Open **Plan → Size, time and tape estimates → Tape** or run
`python archivist.py --workspace ./evidence forecast --plan PLAN_ID`.
Archive projection covers the software output. Staging and media checks
keep their independent allowances. Drive compression could change the
physical size after the archive reaches the drive.

For illustration only, apply 1.5×, 2× or 2.5× to text-class payload bytes in
plain TAR, ZIP Store or 7z Copy. The remaining bytes, including unknown
formats and already compressed data, stay at 1×. A 100 GB projection with
40 GB of eligible text therefore shows 80 GB in the 2× case. No source reads
or drive commands are involved. File extensions can be misleading. A real
drive can compress the remaining data too, or achieve much smaller savings.
Treat the [LTO programme's compressed figures](https://www.lto.org/lto-10/)
as conditional on the data. Check actual drive counters and media overhead
before planning additional cartridges.

### When nearly every byte fits

For compressed TAR, a `sampled_tar` estimate requires every member name,
at least 90% of **each** nonempty file and the same framing limits. It
compresses the observed portions together in archive order, using the
sampled length for each header. It applies the measured rate to the
unread bytes, capped at their original size. It also shows a scenario
where the remainder does not compress. Neither number is a capacity limit.
Complete evidence always takes priority.

For a gap of at most 64 bytes and at most 1% of a file, the reader takes
a single prefix. Other samples covering at least 90% keep the beginning,
middle and end. They use three regions below 224 KiB of approved bytes
per file, or seven regions for larger reads so no individual gap holds
more than one sixth of the missed bytes, rounded up.

For coverage from 25% up to but excluding 90%, a file with at least 16 MiB
of approved reads uses 42 regions. The spacing grows gradually to reduce
the chance of hitting the same part of a repeating record. When coverage
falls below half, the first and last 4 KiB are included. Smaller budgets
and sparser partial reads use up to six regions. The extra seeks can cost
time on rotating disks. The approved byte count stays the same.
Unusual data in the gaps, repeated records and changes in
compression history can still produce large relative errors.

Other partial samples use the size and type populations. ZIP and non-solid
7z estimate independent file streams. All measurements remain optional.

### Measure the planned setting on a whole package

In development builds **Review sample** and `sample` use the planned
recipe by default. The explicit `--planned` spelling remains valid.
**Measurement options** uses available memory unless you enter a read
allowance. The preflight chooses a
whole measurement when the file count, byte limit, names and recorded times
allow it. Otherwise it shows a partial sample. Check the actual file and
byte counts before confirming. The planned setting skips unrequested
methods and prefix hints. You can compare one other setting on the same
bytes. Select **Compare common settings** or use `--compare` to try more.
The wider comparison can read more files than in earlier builds. Review
the proposed read before approving.

Choose **Measurement → Measure the whole package at the planned setting**
in the compression sample controls. Review the original folder, file count,
total bytes and selected methods. For a terminal, review the proposed read
without opening originals first.

```sh
python archivist.py --workspace ./evidence sample PLAN_ID PACKAGE_ID --whole --max-bytes 32MiB --review-only
python archivist.py --workspace ./evidence sample PLAN_ID PACKAGE_ID --whole --max-bytes 32MiB
```

The package must contain data and fit the reviewed read allowance.
Set `--max-bytes` or enter a precise MiB value to override automatic sizing.
The input allowance must represent at least 1 KiB. The reader checks the
selected bytes against current memory before opening originals. If the
reviewed regions change, review them again. For a smaller read choose a
sample. The whole trial reads every nonempty file
once and checks one encoding. Add `--try-codec gzip --try-level 4` to
compare a second setting on the same input. A single result carries
no recommendation. A two-setting comparison shows the archive lengths
including framing, the percentage of the original size retained and
the measured encode and decode times. Select **Review** to consider
changing the plan. The original scan never triggers this work.

A whole trial keeps population totals and measurements without copying
file lists into the result. Common comparisons include one example prefix
per file type and size band for complete trials. For new trials the offline
lookup looks for the same observations, order, names, format, method and
level. It prefers a complete measurement, then more sampled bytes, then more
files and then the latest timestamp. A larger sample can still be biased.
Experiments with other recipes no longer evict a complete result. Earlier
unranked records retain an eight-report lookup window. A verified output
for the observation takes precedence over both kinds of measurement.

A partial trial lists its windows and any prefix hints in the job report.
The forecast cache stores the coverage and values needed to reconstruct the
projection. It omits those paths, hints and detailed timings. This reduces
duplicate storage. A shared workspace or exported project can still contain
private paths in the inventory and job history. Changing a source, implementation
or recording profile can change the actual length. Keep conservative
placement allowances and measure hardware tape compression separately.

## Compression history

Successful builds record their freshly verified package lengths automatically.
An explicit calibration rereads and decodes an existing set before recording its
measurements:

```sh
python archivist.py --workspace ./evidence calibrate ./archive-set
python archivist.py --workspace ./evidence estimates PLAN_ID
```

The original disks can stay offline for plan estimates and calibration of a
built set. Rechecking one verified artifact does not give it extra weight.
Plan estimates pick the first applicable evidence for each archive.

| Priority | Output | Meaning |
| --- | --- | --- |
| 1 | `CALIBRATED` with `exact_observation` | Measured bytes from a verified build of the same recorded paths, membership, setting and profile. This includes ordinary ZIP and 7z. |
| 2 | `SAMPLED` | A reviewed trial matching the observation, membership, namespace, TAR policy, method and level. Prefer complete trials for the requested recipe. For older date-based IDs, continue through the matching membership until a complete match or the end of the records. |
| 3 | `CALIBRATED` from history | Weighted encoded to decoded TAR ratio for comparable builds. ZIP and 7z lengths never enter this ratio. |
| 4 | `HEURISTIC` | Assumed ratios and framing for ordinary files. Directory metadata and unmodelled profiles retain planning allowances. |

For historical matches the codec, level, TAR headers, preservation profile
and dominant class must agree. A class dominates at 80% of logical bytes.
Otherwise the archive is mixed. Sizes must be within a factor of 16 and
at least half of the byte shares must overlap in the same type and size
groups. The lookup covers the full set of verified TAR measurements,
including older exact matches. It retains keys and ordering in memory
while they fit. Larger lookups use a temporary index and read matching reports
individually. A build uses the selection captured before it recorded any
new measurements. Comparisons sum byte counts and retain the observed
minimum and maximum ratios. No planned settings change automatically.
Legacy measurements lacking group information cannot establish this match.
Historical ranges describe past builds. They are not prediction intervals.

### What a trial measures

1. Use `estimates PLAN_ID` and `forecast --plan PLAN_ID` while offline. The
   latter covers every page. Without measurements the model assumes 50%
   retained for text, 35% for structured text and ten percentage points
   more for either below 64 KiB. It assumes no payload savings on other
   types. These starting values do not distinguish levels. Names can be
   misleading, and disabled extension caching still permits classification.
2. If comparing settings is worth a source read, review
   `sample PLAN_ID PACKAGE_ID --max-bytes 4MiB --try-codec xz --try-level 4 --review-only`.
   Check the file count, byte count and methods. Omit `--review-only` and
   approve to run. This step is optional. The first scan never samples content
   automatically. No trial archive is written to the original disk.
3. Partial reads cover five extension families and three size bands split
   at 64 KiB and 1 MiB. Selection starts with one file per nonempty band.
   The read allowance provides one candidate per 4 KiB, subject to available
   memory for those prefixes and headers. Uniform records can use fewer
   candidates to read whole records. The service checks selected path lengths
   and divides the remaining allowance among the chosen files. Lower the
   byte allowance to reduce the number of opens on a slow disk. Check the
   exact count in the preview. Within a band, large contributors
   can appear separately as **(largest)**. With only one sample slot, a
   file holding a majority of the band's bytes takes priority. The estimator
   weighs each measured ratio by the full bytes in its group. Trials use
   the same disjoint bytes, compare the decoded result, model ZIP and 7z file
   boundaries and can reproduce actual PAX records for complete small files.
   The byte ceiling limits application reads. Device and OS read-ahead can
   increase physical traffic.
4. Compare projected size, elapsed trial times and the scenario where
   unread bytes give no further savings. Repetition, file order, rare
   high-entropy regions and long names can defeat the estimate. The trial
   cannot prove original contents at scan time. A trial is reusable after a
   level-only edit when that level was tested. Membership edits invalidate it.
5. Confirm a revision separately. The size suggestion is restricted to the
   methods tried and timing includes codec startup. The desktop lists all
   settings within 2% of the lowest projection. The CLI returns them in
   `recommendation.within_two_percent`. A tie means the sample gave the
   same projected size. For example, two bzip2 levels may produce identical
   sample lengths and very different archives. The suggestion uses the
   fastest combined encode and decode time among these contenders. The 2%
   window is a selection rule, never an error bound. Use the reviewed build
   and its measured, verified artifacts for close fits. Temporary space,
   manifests, receipts, recovery kit, parity, other writers and reserves
   remain separate. Allocation never spends speculative compression savings.

[Read the forecast trials and known limits](../validation/3.0-beta.1-projections.md).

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

### Reading the comparison after a build

On 3.0 development builds, open **Compression estimates** after a verified
build or run `estimates PLAN_ID`. Look under **Forecast accuracy**. The signed
difference is verified payload bytes minus projected payload bytes. A positive
value means the archive needed more space. A negative value means you saved
more space than the model predicted. Other workspace files and PAR2 are
accounted for separately.

The first ordinary build replays the estimator against the evidence available
before calibration adds any packages from this build. This measures the
model at calibration time. A projection displayed days earlier could have
used different settings or evidence. Older records, directory-only packages
and later manual calibration can lack a comparison. Re-verifying an exact
match does not turn that known size into a perfect forecast.

For Zstandard, XZ, 7z LZMA2, gzip, ZIP Deflate and bzip2 the sampler can
compress two halves separately and compare their combined cost with
compressing the sample once. If the halves behave similarly and startup
cost is substantial, the estimator discounts repeated startup. Deflate
requires the estimated common cost to be at least twice the remaining
growth term because removing gaps can create misleading nearby matches.
For bzip2 the model charges startup again at nominal block boundaries.
Actual block lengths can differ after run-length encoding.

For gzip, ZIP Deflate and bzip2, a pattern that fits *every* sampled window
at its original offset takes precedence over the half comparison. The
diagnostic compresses a short run of this pattern in memory to model
consecutive repetitions. Only lengths are saved. This can be badly wrong
if unread regions differ. The trial digest, covered byte count and read
allowance describe actual source bytes. Compare the estimate against the
straight ratio and the scenario where unread data gives no further savings.
Neither figure is a guaranteed limit.

At most one single-file group per recipe qualifies. Its partial sample must
span 32 KiB through 1 MiB and compress below 75% of the input length.

For a compressed TAR of equal-sized records in one class, the same budget
can cover fewer files in full. This applies above 4 KiB through 24 KiB per
record when at least four fit. Near-complete coverage keeps the ordered
stream calculation. If all selected records have the same first or last
quarter, the PAX trial measures two lengths of the framed stream. Growth
between them estimates the cost of adding more members. ZIP and non-solid
7z always start a new stream per member. Alternating templates, changed
headers and unrepresentative selections can make a short sample worse.

The extra diagnostic encodes at most 1 MiB per recipe, reports separate
timing and requires no further source reads. See the
[paired measurements](../validation/3.0-beta.1-conversion.md#compression-forecast-checks)
for how a switch to different content can still defeat a short sample.
