# Catalogue and plan experiments

[Workspace exports, RAM, retained depth and compression accuracy](retention.md)

Compare [full coverage, additional reads and controlled partial errors](forecast-complete.md).
Compare [read limits and compression ties on application files](forecast-trials.md).

See the [binary and hybrid measurements, deep paths and planner limits](observations.md).

These scripts are development measurements. Keep them outside the runtime and recovery kit.
Use a private disposable scratch directory on Linux with Git, Python 3.12 and SQLite with
`dbstat`. Only use the controls made here. They contain local scratch paths and lack reader
validation for arbitrary input. The Zstandard comparisons use `compression.zstd` where available or
`backports.zstd` (tested with 1.9.0). These lab dependencies are separate from the restore kit.

### Check a portable kit one process at a time

On Linux with Python 3 and `sha256sum`, run the following from a checkout.
Choose the directory that contains the extracted `archivist.py`.

```sh
sh review/scale/direct_trial.sh "/path/to/extracted kit"
```

The script creates its own temporary inputs and workspace in `/tmp`. It
uses the regular CLI and approves only the test paths. It disconnects
folders by renaming them. After two readbacks it restores from the last
copy, checks three hashes and an empty directory, then removes the trial
directory. Look for `MANUAL_RESTORE_MATCH`. Read the script to see each
command. Keep `--yes` confined to the disposable rehearsal.

This comparison skips the doctor call and the selected restore. It runs
without a waiting Python parent and does not replace the installation test.

### Directory and ownership measurements

For the [directory and ownership comparison](../../docs/validation/3.0-beta.1-owner-pages.md), run the commands below from the checkout root with a writable system temporary directory and space beside the checkout. Both scripts create and remove their own generated inputs. The second builds a 100,000-file fixture and verifies all assignments after reopening each candidate database. It uses an in-memory test oracle. Do not use its dense ID or one-byte owner assumptions in the runtime.

```sh
python review/scale/depth_plan.py
python review/scale/owner_pages.py
```

Run from the checkout root. The example creates a new sibling scratch directory. Use a fresh
one for each series. The generated input trees are temporary. The control databases and JSON
measurements remain under that directory for comparison. Confirm adequate space and inodes
before scaling up. The large boundary trial is separate and opt-in.

```bash
set -eu
lab=review/scale
python "$lab/test_layout.py"
scratch=$(mktemp -d ../scale-XXXXXXXX)
git rev-parse HEAD HEAD:source
python "$lab/fixture.py" "$scratch/smoke" --count 1000 --fanout 100 --shape mixed --hash
python "$lab/layout.py" "$scratch/smoke" sql
python "$lab/layout.py" "$scratch/smoke" zlib
python "$lab/edits.py" "$scratch/smoke"
python "$lab/ownership.py"
python "$lab/boundaries.py" "$scratch"
```

For the full layout runs use the following fixture arguments. Each output directory must be new.

| Sample | Count | Fanout | Shape | Scan hash |
| --- | ---: | ---: | --- | --- |
| short | 100000 | 1000 | short | off |
| million | 1000000 | 1000 | short | off |
| wide | 100000 | 100000 | short | off |
| mixed | 100000 | 1000 | mixed | off |
| spread | 100000 | 1000 | spread | off |
| hashed | 100000 | 1000 | mixed | on |
| long | 100000 | 1000 | long | off |
| dirs | 100000 | 1 | short | off |
| sparse | 100000 | 1000 | sparse | off |

```bash
python "$lab/fixture.py" "$scratch/mixed" --count 100000 --fanout 1000 --shape mixed > "$scratch/mixed.jsonl"
for mode in sql zlib zstd binary hybrid
do
  python "$lab/layout.py" "$scratch/mixed" "$mode"
done
python "$lab/edits.py" "$scratch/mixed" --repeat 3
for n in 32 128 256 1024 4096
do
  python "$lab/layout.py" "$scratch/mixed" zstd --page-rows "$n"
done
```

- `fixture.py` runs the real application scan and plan with the original path renamed before
  planning. Pooling is disabled with minimum zero to isolate grouping by whole directory.
  The generated one-level directories simplify the independent field check. Short names are
  16 bytes. Long names are 240 bytes. Mixed and spread have the same variable names and 1–256
  bytes of deterministic data. Spread varies mtime over 25 years. Sparse keeps the name and
  time recipe but uses logical sizes averaging 10,000 bytes for pairs, with no dense transfer.
- `test_layout.py` exercises row and compressed-block readback plus moves and recipe changes for
  all eight scan combinations. It also checks that a missing digest is rejected if the scan
  promised to store it. For an uncached leaf, recompute its logical value from the saved
  attributes and compare it with the independently reconstructed record from the test layout.
- `layout.py` repacks a closed fixture into fresh SQLite databases. It checks every column
  of the observed entries and every assignment after reopening, including rebuilt file
  classification, costs and digests. It separately checks the sparse information notices.
  The source stores for comparison are the nodes and members B-trees and their indexes,
  plus the issue trees for sparse. A measurement excludes package metadata, all other
  control tables, active workspace peaks, and the cost of offline conversion. The row
  alternative indexes the names. The block alternatives index the parent and first ID.
  They group consecutive same-parent rows with level-1 compression. The JSON controls
  checksum the decoded data. The `binary` and `hybrid` modes also cover the header
  including parent, ordinal, length and count. These checks detect corruption and
  provide no authentication. Hybrid retains indexed rows for singletons. The timing for name by known ID includes 250 warm
  random probes, with no decoded page cache. Sweep mixed and wide only. A directory with
  fewer rows than the page limit cuts the page short.
- `edits.py` uses independent copies of a fixture with at least two equal data groups of
  two or more members each. It saves one proposed delta, reopens it and compares against
  the production revision. The base is trusted for this experiment. A SQLite
  authorizer denies candidate reads of members and nodes during a codec edit. Moves
  recompute the two touched package identities. Both stream all package descriptors.
  The counter reports the logical members rehashed, excluding setup and the independent
  oracle. No chained edits, split, recovery or approval is tested. Use three repetitions
  for each edit. The candidate runs first. Timing excludes the baseline copy,
  setup and subsequent full comparisons. The gzip trial follows the declared default for a method change.
  `full_members` counts every logical member. With schema 9, `new_logical_members`
  counts the members in detached packages and `new_physical_members` reports the
  actual new assignment rows, including ranges and bitmaps.
  `full_s` and `full_growth` refer to the production implementation. The
  candidate's serialized delta is a separate research measurement.
- `ownership.py` checks interval splits, mistakes and rollbacks without enumerating the
  represented domain. It separately expands a million binary owner labels with different
  fragmentation. The raw tuple width, 17 bytes, is an illustration and differs from SQLite.
- `boundaries.py` uses real policy and planning code over synthetic records with placeholder
  digests and an independently constructed minimal receipt. Only PAX headers are encoded and
  parsed. The optional `--large` trial needs 15 GB free, keeps a 3 GiB space guard and
  loads 20,000,001 synthetic empty files directly under one root with minimum zero. Run
  separately from other large tests. The original trial also used a Linux virtual memory
  limit of 1,400,000 KiB. No billion-file or 100 TB transfer is performed.

The sample envelope must be remeasured after changes. Do not infer peak disk, device I/O,
whole-application memory or qualification from the representation study.

## How much of a mixed file is represented?

Run `python -I -B review/scale/sample_coverage.py` from a clean checkout.
This small arithmetic control compares the checkout's selector with equal
centred regions, always reading a nominal 32 MiB out of 48 MiB. It computes
the area of overlap with opaque data at 384 offsets. It reads no user files.
The control isolates placement error. It cannot predict codec overhead,
compression history or seek time.

The [89b1f57e measurements](../../docs/validation/3.0-alpha-recovery-and-sampling.md)
show a real mixed archive miss. Two counterexamples repeat an opaque first
half and a zero second half 16 or 32 times across the same 48 MiB. On
24 December 2026 an independent interval calculation gave these absolute
errors in estimated opaque bytes, using that revision's selector.

| Input | Current median / worst | 16 centred median / worst | 32 centred median / worst |
| --- | ---: | ---: | ---: |
| Two unequal opaque runs | 5.50% / 15.99% | 2% / 4% | 1% / 2% |
| 16 cycles | 9.40% / 12.55% | 37.5% / 50% | 0% / 0% |
| 32 cycles | 4.64% / 6.20% | 18.75% / 25% | 37.5% / 50% |

Regular spacing can line up with a repeating structure and systematically
miss the same part of every cycle. Keep all three layouts in comparisons.
Test less regular offsets against a separate collection of verified archive
builds and the same read budget before changing the application.

## Combine separate partial sets

Use a trusted, locally built Archivist ZIP and a local Chromium executable.
This script loads the application from the ZIP, creates two input replicas,
runs the desktop in Chromium with its sandbox enabled and starts the final
reader with Python isolation. Use a disposable Linux environment with
Playwright, zstd and par2. See the [test conditions](../../docs/validation/3.0-beta.1-location-merge.md).

```sh
python review/scale/partial_sets.py "$portable_zip" "$chromium_executable"
```

## Check exact planning above 8 EiB

Run `python3 review/scale/wide_inventory.py` in the checkout. This creates
an EFU listing with 32,769 fictional files, each 1 MiB below the reader's
256 TiB object limit. It imports, plans, removes the listing, saves AP2,
imports a fresh copy and verifies every file and assignment. It reads
no payload. The script needs temporary space for the listing, project,
SQLite workspaces and journals. Keep it separate from physical throughput
or restore tests.

For a small real backup, run `python3 review/scale/constrained.py` on Linux.
The process limit applies separately to the application and the independent
reader. A successful run does not establish the minimum physical RAM for
an operating system, desktop browser or multiple simultaneous jobs.

## Check the 7z reader at the package boundary

Run on Linux with `PYTHONPATH="$PWD:$PWD/tests"` exported from the repository.
`seven_memory.py` writes a deterministic package and reopens every member
in reverse order. Compare the printed digest across revisions. A memory
failure is recorded with exit status 1. Its limit includes writing.

```sh
python3 review/scale/seven_memory.py
python3 review/scale/seven_memory.py --address-space 64000000
python3 review/scale/archive_limits.py count --reader-address-space 64000000
python3 review/scale/archive_limits.py depth --codec 7z-copy --reader-address-space 64000000
python3 review/scale/archive_limits.py unicode --codec none --codec zip-deflate --codec 7z-copy --codec 7z-lzma2 --reader-address-space 64000000
```

The last three runs need an external 7z or 7zz. They include the original scan,
plan, build, independent container test, isolated restore and a separate
comparison against generated contents. Only the standalone reader receives
the address-space limit. The Unicode case compares the longest actual
manifest line with the same record encoded using ASCII escapes across 150
directory levels. Both spellings of the member path must survive. The count case also plans one extra file for
each codec and requires a lossless split into two groups. It fixes file
timestamps and the two test scan IDs so the member namespace and ZIP
timestamps agree across revisions. Compare archive digests to confirm
identical bytes on the same filesystem and compressor. Omit the allowance to
repeat the unrestricted ZIP64 and both 7z controls. Use disposable storage with space for all original and restored files.

## Measure directory dependency keys

On Linux, with the repository on `PYTHONPATH`, run each case in a fresh
process. The control materialises the former list of package records.
The other calls use the production cursor. The driver creates a disposable
SQLite table of synthetic keys, checks every directory ID and the exact
payload range, and removes the database. Compare the header digests for
equal inputs. The process limit applies after Python startup.

```sh
PYTHONPATH="$PWD" python3 review/scale/dependency_keys.py 131072 --materialise
PYTHONPATH="$PWD" python3 review/scale/dependency_keys.py 131072
PYTHONPATH="$PWD" python3 review/scale/dependency_keys.py 1000001 --address-space 64000000
```

The timings include the key query and encoding. The memory figures are
process high-water marks before and after encoding. This exercise excludes
payloads, file inventories, per-package receipts and the desktop.

## Read paged catalogues under a process limit

On Linux, run these from the checkout with assertions enabled. Repeat with
each supported Python runtime. The receipt fixture creates two filesystem
entries per synthetic package plus the controls. Allow at least 1 GiB of
temporary space and 140,000 free inodes for 65,536 receipts on 4 KiB blocks.
Double both allowances for the 131,072-receipt check.

```sh
PYTHONPATH="$PWD:$PWD/tests" python3 -B review/scale/paged_catalogue.py
PYTHONPATH="$PWD:$PWD/tests" python3 -B review/scale/paged_catalogue.py --receipts 65536
PYTHONPATH="$PWD:$PWD/tests" python3 -B review/scale/paged_catalogue.py --receipts 131072
```

The first builds 17 files, adds 1 MiB of optional test metadata to each
reference and republishes through the control transaction. It compares
restored file bytes for the whole set and a one-package selection with
sources and workspace offline. A fresh workspace then copies the selected
payload with its directory metadata to a disk with a configured 3 MiB file
limit. Check whole-set refusal, one byte below the required capacity, exact
capacity, retry, actual control bytes and recovery after detaching staging.
The other commands check synthetic receipts and sealed controls only.
All three use the copied helper with site imports disabled,
a 64,000,000-byte child address-space limit and Linux process high-water
measurements. Fixture preparation is outside that limit.

## Read a large adopted catalogue offline

Use Linux with a disposable ext4 parent, enough free bytes and inodes for the
generated archive, project and transaction files, and a short scratch path.
The driver builds real 18,016-byte files under 16 long Unicode components.
Start small before exercising the previous 64 MiB combined metadata boundary.

```sh
export PYTHONPATH="$PWD:$PWD/tests"
TMPDIR="$scratch" python3 -B review/scale/offline_catalogue.py 9
TMPDIR="$scratch" python3 -B review/scale/offline_catalogue.py 2650
```

The driver takes the source and original workspace offline, adopts the whole
set in a new workspace, then detaches the archive. It compares the last
indexed receipt to the sealed reference. Check `above_previous_limit` before
claiming the larger boundary. This compares the canonical package records
with the former 64 MiB limit. Measure stored UTF-8 values separately from
the table pages that contain them. The process peak covers the whole exercise.
See [the before and after results](../../docs/validation/3.0-alpha-recovery-handoff.md).

## Measure build checkpoints and a small staging volume

Run on Linux from a clean checkout. Use a disposable local filesystem
for the generated packages. The second exercise also needs bubblewrap
with unprivileged user namespaces and an isolated tmpfs.

```sh
export PYTHONPATH="$PWD:$PWD/tests"
for files in 64 128 256 1024
do
    python3 -B review/scale/build_publication.py "$files"
done
python3 -B review/scale/staging_allocation.py
```

The first counts publications, submitted references and receipt reads during
build, then takes the sources and project offline. Independent child readers
restore one package and the complete set under a 64,000,000-byte address-space
limit. Compare counts before wall times, which depend on storage and competing
work. The second exercises refusal on a nearly full 8 MiB volume, retries
with space available and restores the result. Its allocation samples are taken
at publication boundaries. Transient peaks between samples may be higher.

## Check many receipts and restore to a small volume

Use a trusted Linux checkout with its matching test helpers. From the
checkout root, run the two exercises independently.

```sh
PYTHONPATH="$PWD" python3 -B review/scale/kit_validation.py 2048 8192 16384
PYTHONPATH="$PWD:$PWD/tests" python3 -B review/scale/restore_allocation.py
```

The first generates control files and synthetic receipts. The timer starts
after generation and stops after `validate_kit`. There is no payload.
To compare revisions, run the same driver by absolute path with the working
directory and `PYTHONPATH` set to each clean revision. Verify the commit
reported on each line. Report the range across repeats and other host load.

The second uses bubblewrap with user namespaces, a private 128 MiB work
mount and an 8 MiB destination. It performs a standalone restore, then a
collection restore while the first output still occupies space. Compare
the estimate with the observed drop in available bytes. These measurements
exclude workspace, source, archive and scratch, which live on a separate
mount. The script fails if its target is missing or has a different size.

## Compare sequential volume planning

```sh
PYTHONPATH=. python3 -B review/scale/transport_fit.py 256 1024 2048 100000
```

This checks synthetic group sizes, feature declarations, volume changes
and both encoded control records. The timer covers placement. Final independent
size comparisons run afterwards. No payload or device is accessed. To compare
with the older full-inventory calculation, run the same script from that
checkout with its own `PYTHONPATH` and omit 100000. The earlier calculation
repeats every preceding row and expects a single volume.

For the separate Linux image inventory test, allow room for 200,000
temporary directory entries.

```sh
PYTHONPATH=.:tests python3 -B review/scale/transport_inventory.py --positions 100000
```

The first three positions form a valid one-group test image. Empty files
model an unreadable tail. The driver starts two isolated readers. The second
has a 64,000,000-byte address-space limit. It records `MemoryError` as
a failed trial. Both must retain the same group, identify position three
and report the incomplete volume. This measures listing and partial
recovery with one real group. It does not verify 100,000 complete groups.

## Rotate three sets and interrupt the same restore six times

Run all six orders from a clean checkout on Windows, macOS or Linux.
Supply a new output filename. This uses the standard library TAR, ZIP
Deflate and 7z LZMA2 paths with no external compression provider.

```sh
python -B review/scale/qualify_recovery_orders.py --output recovery-orders.json
```

Each order starts in a new temporary directory. Check every source hash,
all three offline readers, 61 and 62 during the second and third attachments,
then 63 and 64 either side of publication. The last process must recognise
the finished tree and account for both retained pieces in the session.
One host contributes 18 independent restores and 36 interrupted processes.
The release check requires all three reports from the tested source tree.
They exercise local file-backed media on each host. Producer-to-consumer
transfers between hosts have their own corpus and receipt.

For a single order with Zstandard, use the original Linux driver below.

Use a trusted extracted kit with its tests, or set `kit` to the matching
checkout. Run on a disposable Linux filesystem with zstd, zlib and LZMA.
The driver creates three sources, takes them offline and changes the
codec of each data package. It saves both plan generations, imports them
in a fresh workspace and checks both fingerprints before rebinding.
The original files, staging and writer workspace disappear before recovery.

```sh
PYTHONPATH="$kit:$kit/tests" python review/scale/collection_turns.py
```

Only one set is presented at a time. The shipped `RESTORE.py` runs with
`-I -S -B` on each set and checks its selection independently. The driver
compares exact relative paths, SHA-256 and the empty directory against
the original source listing. A fresh child continues the same session
on every turn. Two processes stop inside different members, two after package
verification and two on either side of final directory publication. The
driver checks exact missing package IDs, previously restored file identities,
retained partial counts and sizes, empty directories, file hashes and unchanged
input kits. It simulates detachment by renaming directories on one device.
It cannot test a physical tape switch, power failure or delayed device error.

For the multi-location trial run from an empty disposable directory on a
third filesystem distinct from both `/tmp` and `/dev/shm`. Set `driver` to
the absolute path of this checkout's `review/scale/collection_turns.py`.
The driver refuses a shared device. It creates its own temporary directories
and never formats or mounts a device.

```sh
for order in 0 1 2 3 4 5
do
    PYTHONPATH="$kit:$kit/tests" python "$driver" --three-filesystems --order "$order" > "turn-$order.json" || exit 1
done
```

The writer exits as its second placement begins. With that location
absent, replaced by a plain folder and then by a different registered
medium, the driver checks refusal of the original approval. It finishes
the third set separately, returns the pinned location, checks that only
its packages need building, and verifies the original reservation IDs,
inodes and digests. Each copied set goes to a different filesystem from
its stage. The six runs vary arrival order and alternate the direction
of the copies. Each repeats all six restore interruptions above.

## Isolate the grouping cost

Run `python review/scale/grouping.py "$scratch/mixed"` with the short, million, dirs or wide
fixture substituted. The comparison isolates the input aggregation used by
`packing.consolidate` even though the fixture plans above have pooling disabled. It runs
three fresh-process pairs, reverses the middle pair, records query plans, wall time,
process CPU and high-water RSS, and requires the digest of the complete grouped sequence
to match. It compares SQLite's chosen loop order to a package-first traversal using
the same predicates. Neither query declares output ordering. Equality on these rows and
this SQLite version does not guarantee identical order on another host. Production code
must explicitly order any order-sensitive operation. The query strings are frozen here
so a later product change does not alter both sides of the comparison.

After the planner repair the large probe requires two balanced data packages
and an independent anti-join with no missing node. The minimal over-limit
receipt still has to fail. For the original pre-fix comparison use the
research sources at ebc427d against the recorded application tree.

## Separate deep access from full acquisition

Use a private scratch directory on a disposable Linux filesystem. The probe
limits its own virtual address space to at most 512 MiB. It creates one known
file via directory descriptors, compares the deepest directory identity and
reads the leaf through the application. Teardown uses relative operations.
Only `--scan` also runs a complete saved scan with hashing, checks every
ancestor against the intended tree and compares the leaf digest. Start small.
Full ancestry revalidation at every level can take quadratic work. Avoid killing
the process during teardown. Record leftovers separately after abnormal exit.

```bash
python review/scale/chain.py "$scratch" --depth 4096 --scan
python review/scale/chain.py "$scratch" --depth 65536
python review/scale/chain.py "$scratch" --depth 4112 --width 254 --leaf-bytes 16
```

The second command measures a single descent to 65,536 directories. The third
uses a relative name of exactly 1,048,576 bytes. Neither by itself demonstrates
full enumeration, representability in PAX, or restoration.

## Paired membership storage trial

Run from the checkout root on disposable storage. The same seeded filesystem
is used across three alternating pairs of fresh control workspaces.

```bash
python review/scale/compare_store.py "$scratch" --count 100000 --fanout 1000 --hash --repeat 3
```

The harness changes only the SQLite membership table's physical primary key
layout. Each attempt runs real acquisition and planning with the source renamed
offline before planning. After closing and reopening the workspace, check every
expected file name, parent, byte count, optional SHA-256 and package assignment,
plus empty directory coverage, SQLite consistency and foreign keys. Compare the
digest of the ordered membership stream between runs. RSS is a process high-water
mark across runs. Sampled control files exclude other scratch. Cache state is
uncontrolled. This is a storage comparison, with no delivery or restore claim.

## Numeric, path and ancestry boundaries

Run `python review/scale/axes.py "$scratch" --depth 1048576` for the extended
synthetic trial. It exercises signed SQLite binds and the desktop response
conversion, then exact path parsing or explicit refusal around byte boundaries
through 16 MiB. It inserts synthetic parent records in bounded transactions,
checks every link independently and tests the separate path-rendering outcome.
The reported process peak includes the earlier string probes. A million parents
do not imply the OS created a million nested directories. Use the chain probe
above for actual filesystem calls.

## Repeat count and shape controls

Use an existing private Linux scratch parent with enough free space and inodes.
The short smoke run is `python review/scale/series.py "$scratch" --maximum 10
--repetitions 1`. Run the wider experiment in a capped subshell.

```bash
(ulimit -v 1572864
 python review/scale/series.py "$scratch" --maximum 100000 --repetitions 3 --seed 20261220) > "$scratch/series.jsonl"
```

The series uses fresh Python workers, shuffled trial order and temporary
workspaces. It varies file count by decade on mixed names and 1–256 byte
payloads. At the largest count compare short and long empty names, hashing
the mixed data and placing it in a single directory. Compare one directory per
file up to 10,000 files against the corresponding grouped trial. Planning
runs after moving the fixture offline. After the timed phases the controller
regenerates expected file names, parents, sizes and optional hashes and checks
membership in the reopened catalogue. A missing final complete record is an
incomplete series. Never substitute an incomplete prefix for a complete run.

The storage peak samples the catalogue files only. RSS is cumulative for the
worker. Cache state and other host activity are uncontrolled. The script runs
on a trusted checkout and controls only its generated fixture. This is neither
a cold media rate nor an independent parser or whole-volume qualification.

## Node storage and child query

See [the matched rebuilds and directory query](../../docs/validation/3.0-beta.1-node-prices.md).
Use `python review/scale/node_prices.py "$scratch"` with a private existing scratch directory.
Run `python review/scale/child_lookup.py` from a checkout with a private writable parent.
Both use disposable generated trees. The reduced projections measure specific indexes and
cannot be opened as Archivist workspaces. Allow at least 5 GB free and 210,000 free inodes.

## Exercise ZIP and 7z header limits

Run `PYTHONPATH="$PWD:$PWD/tests" python review/scale/container_headers.py`
on Linux with a disposable temporary directory and support for long paths.
The driver places 5,200 small files under eight long directory components.
It plans from disconnected inventory, compares each split with an independent
calculation at the real 8 MiB reader limit, reconnects the source to build,
then disconnects both source and workspace. The bundled `RESTORE.py` runs in
an isolated interpreter for each format. Every recovered path and file is checked.

## Compare partial archive forecasts

From the same checkout run each of the four suites. Use working Zstandard,
gzip, bzip2 and LZMA providers. The command writes one JSON record per
verified build. It generates data in disposable temporary directories.

```sh
for suite in pilot fresh holdout independent
do
    PYTHONPATH="$PWD:$PWD/tests" python review/scale/forecast_regions.py "$suite" > "$suite.jsonl" || exit 1
done
```

Each suite has nine spatial layouts and six codecs. Compare the built size
with both projections on the same bytes. The reference selects six regions.
The current implementation selects its own offsets. The hard placement
allowance must remain unchanged. The first three suites are regression
controls. The fourth was set aside before evaluating the unequal spacing.

## Conversion and workspace limits

From the repository root on Linux, run with assertions enabled. To check
an extracted kit, replace the first path in PYTHONPATH with its root and
keep the matching checkout's tests second. Check the reported commit.

```sh
export PYTHONPATH="$PWD:$PWD/tests${PYTHONPATH:+:$PYTHONPATH}"
python review/scale/conversion_limits.py
python review/scale/conversion_interruptions.py
python review/scale/control_exhaustion.py
```

The first test generates 4,225 files, checks 64 and 65 overlapping inputs,
counts open decoders and verifies an independent restore. The last two
require bubblewrap with user namespaces. They mount fresh 128 MiB and
48 MiB temporary filesystems inside a read-only view of the host. They
fill only the smaller temporary mount and run child processes that exit
without cleanup. Run them with no arguments. A missing mount or an
unavailable sandbox invalidates the test. The control test also starts an
independent writer after a RAM export has created its draft. It requires a
real `ENOSPC`, reclamation of just the new draft, preservation of a previous
partial and a verified offline retry after the mount has space again.

For an abrupt stop at each publication boundary, including the final
compressed file hash, run `python review/scale/project_interruptions.py "$PWD/tests"`
from the checkout root. The trial verifies the surviving save and performs a
standalone restore with the source, writer workspace and staging removed.

## Reopen large AP2 projects on Linux

Run from the checkout root with existing scratch directories on two local
filesystems. Use the same Python with SQLite serialization for all processes.

```sh
PYTHONPATH="$PWD:$PWD/tests" python -B review/scale/mixed_checkpoint.py "$source_scratch" "$control_scratch" --files 1000000
```

Start at 10,000 files. The million-file case creates half a million written
small files and half a million sparse files. Budget at least 3 GB and
1.1 million free inodes on a 4 KiB sparse source, another 2 GiB for control,
and process memory in addition to any tmpfs allocation. The 8 TB figure
is logical. No archive payload is read or written. The driver takes the
source path offline, saves twice and reopens both local receipts in separate
processes. It checks every eligible file once, package order, fingerprints
and the restored database size. Peak RSS is cumulative within each process.
Linux write counts include journal activity. They cannot measure device wear.

## Compare offline replay and a fresh save

Use `--folder-exceptions` to keep alternating filenames in the original
package while moving 64 subtrees. The largest branch has 96 nested folders.
At 262,144 files it covers 133,120 payloads, well beyond a single 8,192-entry
membership span. Give the fixture space for all files, directories, both
project saves and local history. Run on disposable Linux storage.

```sh
PYTHONPATH="$PWD:$PWD/tests" python -B review/scale/replay_edits.py --folder-exceptions --files 262144
```

The filename suffix determines the expected final group independently of
the filesystem's enumeration order. Every resume compares all ordered IDs
and the initial project hash. A temporary directory holds the expected ID
lists. This oracle uses memory proportional to the number of files.

On Linux, use Python with SQLite deserialization. Start at 4,096 files
and repeat with 65,536 and 131,072 to measure the effect of the cache.

```sh
PYTHONPATH="$PWD:$PWD/tests" python -B review/scale/replay_edits.py --files 4096
```

The driver owns a new temporary directory. It writes a short file at every
path, saves a checked AP2 project and takes the source offline. Each of 64
edits moves another stripe of files into the second group. The writer exits
abruptly. Three fresh processes recover the final plan with automatic
caching, the same base with caching disabled, and a new save with zero edits.
Compare elapsed seconds and Linux peak RSS in KiB. The cache flag records
actual use. The program checks every ordered file ID against an expanded
assignment and verifies both group identities, the plan fingerprint and
the original project digest. Allow at least 1 GiB and 140,000 inodes for
the 131,072-file case on a 4 KiB filesystem. It can take many minutes.

## Repeat the detached and sparse workloads

Use Linux with assert checks enabled and the checkout and tests on
`PYTHONPATH`. Use an existing disposable ext4 directory for `scratch`.
The sparse scan needs 120,000 free inodes, at least 2 GiB of free space
and real sparse-file support. Each case checks the planner after moving
the source aside. The deep Unicode test needs SQLite dbstat and a
filesystem supporting the generated paths. Start with nine files.

```sh
export PYTHONPATH="$PWD:$PWD/tests"
python review/scale/offline_catalogue.py 9
python review/scale/offline_catalogue.py 2650
python review/scale/size_sweep.py "$scratch"
python review/scale/size_sweep.py --merge "$scratch"
```

The normal sweep varies level, slack and hard limit. The second varies
the merge threshold. Both now include the automatic proposal. Count
package record bytes separately from allocated SQLite table pages.
The deep test checks one digest and the complete path with the archive
offline. [Recorded revisions and earlier drivers](../../docs/validation/3.0-alpha-offline-catalogues.md)
also cover the mixed checkpoint, constrained process and large synthetic
boundary tests above.

## Measure a whole package beyond the earlier trial limits

On Linux, use a fresh process and a disposable filesystem. The driver
creates 1,800 files, including empty members, and checks the planned gzip
size against a real build. It moves the source and workspace aside, restores
both packages with the independent reader under a 64,000,000-byte address
limit and compares every byte and filename. The reported application peak
includes preparation. The child reader has its own measurement.

```sh
PYTHONPATH="$PWD:$PWD/tests" python3 review/scale/trial_members.py
```

A partial sample under memory pressure cannot pass this complete trial.
The [unit tests](../../tests/test_stream_forecasts_v3.py) cover that fallback,
the exact reservation boundary and cleanup after an interrupted read.
