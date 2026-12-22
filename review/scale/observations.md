# Compressed observation experiments and planner limits

22 December 2026 · [Reproduction instructions](README.md) · [Raw measurements](observation-samples.json)

Keep the current indexed store for active workspaces. The experimental blocks cut
bytes on grouped populations but slow point reads. One file per directory actually
costs more in separate frames. A hybrid that retains those singletons as rows
avoids almost all of that penalty. Test a bounded cache and reverse lookups before
using the design for offline inventory.

## Reopened SQLite databases

Linux x86-64, ext4, Python 3.12.16, SQLite 3.55.0, backports.zstd 1.9.0
with Zstandard 1.6.0. These are bytes for a compact projection of observed data,
directories, assignments and associated indexes, using a fresh database per trial.
The row control includes a name index. The block tables have no equivalent index
for looking up a file by its name. These totals exclude other workspace tables,
active journals, scratch and the cost of converting a live store.

| Fixture | Indexed rows | JSON 512 | Binary 512 | Binary 128 | Hybrid 512 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 100,000 mixed names | 16,457,728 | 4,141,056 | 3,731,456 | 4,124,672 | 3,739,648 |
| Same recipe with scan hashes | 19,791,872 | 7,950,336 | 7,413,760 | 7,430,144 | 7,421,952 |
| 100,000 short names | 10,690,560 | 864,256 | 864,256 | 983,040 | 872,448 |
| 10,000 short names in 10,000 folders | 2,654,208 | 2,994,176 | 3,088,384 | — | 2,662,400 |

The first three fixtures group 1,000 files per directory. The mixed recipe averages
42.29 filename bytes and uses 1–256 bytes of generated data per file. The short
recipe uses 16-byte names and empty files. Extension caching was on, fingerprint
caching off. Each block holds up to the indicated number of consecutive files from
one directory. Zstandard level 1 is the same for JSON, binary and hybrid layouts.

The binary codec packs name lengths, signed deltas, repeated values, optional values
and raw digests. It preserves string identities where conversion to integers would
lose information. The hybrid merges both representations in ordinal order and uses
a row for a run of one. That left two extra 4 KiB pages on the one-file control.
Separate short-name trials with 4,096 files and 2, 4, 8, 16 or 32 files per
directory all favoured blocks over rows for space. A different population could
move that crossover.

All 29 projections were closed and reopened. Checks compared the reconstructed
observations against the application database, decoded ownership independently and
compared every assignment. These disposable one-level fixtures cannot establish
a billion-file budget. In particular, **37.31 bytes per file** for mixed names is
the size of one partial projection with no scan digests.

## Point reads

Median microseconds for 250 seeded, warm name lookups by known ID on mixed names,
without caching decoded pages. Other jobs were active. Timings are indicative.

| Representation | Normal lookup | Decode only the requested name |
| --- | ---: | ---: |
| Indexed row | 6.69 | — |
| JSON 512 | 584.93 | — |
| Binary 512 | 1,888.71 | 64.48 |
| Binary 128 | 581.48 | 52.25 |

The direct name path still decompresses and checks the entire block. It skips
decoding the other columns. The 128-file cap reduced latency but added 393,216
bytes compared with 512. Reproduce this comparison with the mixed fixture and
`python review/scale/layout.py "$scratch/mixed" binary --page-rows 128`.
For the directory control use `--shape short --count 10000 --fanout 1`.

## Independent application boundary trials

- The real planner on 20,000,001 synthetic empty file records split the data
  into 10,000,000 and 10,000,001 files. The separate over-limit receipt was
  rejected by the standalone reader. The plan used 2,443 physical assignment
  rows including directory ownership. A coverage check found no holes.
  Loading took 68.30 seconds, planning 219.81 seconds and the closed database
  occupied 3,018,543,104 bytes. Use the opt-in `boundaries.py --large` experiment
  described in the instructions. No payloads were transferred.
- The 100 TB synthetic file had a 100,000,000,012,800-byte estimate. A 100 TB
  maximum blocked it. Adding 1 MiB allowed it. This checks arithmetic only.
- A complete hashed scan through 4,096 real nested directories read the expected
  24-byte leaf and checked all ancestors in 38.22 seconds. At 65,536 levels and
  separately at exactly 1,048,576 relative path bytes, only checked opens were
  exercised. These do not establish archive or restore support at those lengths.
- `axes.py --depth 524289` walked synthetic parents and returned `PATH_LENGTH`
  at 1,048,577 rendered bytes. Its lexical and numeric controls ran separately.

## Provenance

The application was [b3482b2](https://github.com/Julesc013/archivist/commit/b3482b2afbed07e33c1720a9a99f0802afbd14c7)
with source tree `6e2928c179f78e898ebfb2cc15f498c20910249a`. The raw baseline
field captures the checkout at fixture creation. Local lab commits `d4406aa`
and `fd21aa2` correspond to published trees at
[15202d9](https://github.com/Julesc013/archivist/commit/15202d96e4477889e3f94800abeda399602ae5e0)
and [2c3ad9d](https://github.com/Julesc013/archivist/commit/2c3ad9d2e5de330ba6f40f17ed2b8ff9e0c9a751).
The first fixtures used the binary experiment in development. The hybrid reruns
used the same inputs with the [additional reader and writer](https://github.com/Julesc013/archivist/commit/a28873c289846a733c848355d298ae6734285676).
The lab code is excluded from distribution.
