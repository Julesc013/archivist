# How much of the inventory should survive?

**22 December 2026 · Linux development trials** · [Design and decisions](../../docs/plans/3.0/WorkingData.md)

A compressed project can retain exact membership at a fraction of the working
size. A small summary can retain the arithmetic for the current type model.
It cannot recreate the original file list. Even feeding a sample compressor
all the bytes can give the wrong answer for the final archive.

## Project size and memory

[First run](retention-first.json) · [Repeat and codec comparison](retention-repeat.json) ·
[Driver](retention.py) · [Application](https://github.com/Julesc013/archivist/tree/28ad2a045e8e5973e315ad83ac7fc763d8fa1fd5)

Virtual Linux 6.18.64 x86-64, ext4, Python 3.12.16, SQLite 3.55.0.
100,000 actual generated files, 199 directories including root. Nine branches
each go 22 subdirectories deep. Root has 1,000 loose files and each lower
directory has 500. Names have a deterministic varying hex component. The five
suffixes exercise the five small-file families. Contents are repeated bytes,
1–256 bytes per file and 12,842,320 bytes altogether. No media compression
claim follows from the names. The same 256 contents recur, so scan hashes
compress unusually well. All MB here are decimal.

| Measurement | Default | Early SHA-256 |
| --- | ---: | ---: |
| Scan time across the two runs | 6.24–8.88 s | 22.52–23.90 s |
| Settled control files after scan | 20.873 MB | 24.281 MB |
| After offline plan | 20.947 MB | 24.355 MB |
| Current compressed project | 7.548–7.566 MB | 10.356–10.372 MB |
| Fresh-process RSS increase after copying reopened SQLite to RAM, repeat only | 23.466 MB | 27.116 MB |
| Database only, Zstandard level 3, repeat only | 6.165 MB | 6.514 MB |

Each plan ran with the original tree renamed out of reach. The application
exported and imported its own project into a new unbound location. SQLite
integrity checks passed. Ordered rows of nodes, issues, plans, plan sources,
packages and membership matched across original, import and RAM copy. Imported
source bindings and local write permissions intentionally differ. No build or
recovery claim follows from this test.

In the repeat, the 20,946,944-byte backup database alone occupied 7,547,819
bytes under the current ZIP compressor. Zstandard CLI 1.5.7 in single-thread
mode produced 6,444,547 bytes at level 1, 6,165,340 at level 3 and 5,534,146
at level 9. Each decoded back to the same bytes. These are diagnostic frames,
without a project container or import support. Price decompression, indexes,
codec availability and save latency before changing the portable format.

RAM results use a fresh interpreter, measuring resident pages immediately
before the backup and after closing the input. The same-process changes in
the JSON can approach zero as existing memory is reused. Neither is a peak
planning or UI budget. The application did its scan on disk. It did not run
an in-memory scanner. Include journals, expanded scratch, live revisions,
OS paging, concurrent activity and reader buffers in future admission tests.
Timings are single-host observations with other work active.

## Retained detail

Each preview is a gzip level 3 stream of visible names, parent links, file
sizes and counts, bytes and TAR padding by family and size for each collapsed
branch. Both runs gave identical sizes. Reading back the previews reproduced
the full eligible byte totals, counts and per-band padding at every depth.

| Visible listing layers | Individual files | Collapsed folders | Preview bytes |
| ---: | ---: | ---: | ---: |
| 1 | 1,000 | 9 | 23,296 |
| 4 | 14,500 | 9 | 330,384 |
| 16 | 68,500 | 9 | 1,557,072 |
| All | 100,000 | 0 | 2,270,926 |

Even **All** here is a minimal report. It omits times, source identities,
jobs, hashes, ownership and other project evidence. Compare the preview rows
to each other for the depth saving. Comparing them to the full project
confounds depth, omitted fields and the encoding. The prototype walks an
existing catalogue and keeps a directory map. It does not save traversal cost
or prove a bounded live summary scanner.

## Compression accuracy

[Original trials](forecast-trials.md) · [32 MiB default](forecast-default.jsonl) ·
[Wider experiment](forecast-wide.jsonl) · [Calculations](forecast-limits.json) ·
[Driver](forecast_limits.py)

The same five overlapping file populations and six compressed defaults
produce 30 observations per row. Offline reuses the 96 KiB builds' predictions
before sampling. The 32 MiB row adds 30 verified builds. Two lab-only rows
add 60 more with the sampler's file ceiling raised from 48 to 256 within
the test process. No runtime setting changed. The application, portable
bytes and recipe set match [bf9f1b2](https://github.com/Julesc013/archivist/tree/bf9f1b2f01d386f5d8a44b76e6d1e3c6d87ef3ea).

| Sample ceiling | Source read | Weighted error | Median | 95th percentile | Worst | Below 10% | At most 5% |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Offline | 0% | 31.67% | 103.03% | 325.23% | 331.76% | 6/30 | 6/30 |
| 96 KiB, 48 files | 2.39% | 11.36% | 39.27% | 76.38% | 88.98% | 12/30 | 8/30 |
| 512 KiB, 48 files | 12.75% | 5.75% | 10.53% | 34.94% | 41.81% | 15/30 | 8/30 |
| 2 MiB, 48 files | 43.97% | 2.19% | 2.06% | 14.79% | 20.08% | 26/30 | 20/30 |
| 32 MiB, 48 files | 79.72% | 1.09% | 1.09% | 14.78% | 20.06% | 26/30 | 20/30 |
| 2 MiB, 256 files | 51.00% | 3.07% | 4.14% | 20.80% | 23.38% | 24/30 | 21/30 |
| 32 MiB, 256 files | 100% | 0.70% | 0.17% | 13.29% | 16.72% | 28/30 | 24/30 |

Weighted error is total absolute error divided by total actual payload bytes.
Individual error uses absolute error divided by that case's actual bytes.
The 95th percentile uses nearest rank. Source read divides total application
sample bytes by total logical bytes in these cases. It excludes the later
full build. Percentages are descriptive, with no independence assumption
or statistical guarantee. The very compressible small outputs can have large
relative errors even for modest absolute differences.

The largest workload is only 7,371,842 input bytes. The current default
read all of the portable workload and only 1,066,053 of the 2,376,321 test
bytes. Each of the four misses above 10% under that default was an
overestimate. Nine smaller errors were underestimates. With 256 slots and
32 MiB, even reading every input byte left a 16.72% error for gzip on tests
(590,356 predicted and 505,793 actual) and 13.28% for gzip on documentation.
The sample encodes separate bands and approximates framing. It does not
run the final writer in final member order. This experiment cannot attribute
each error to a particular component without a separate controlled comparison.

### Same metadata available to the ratio table

[First six builds](forecast-content-first.json) · [Repeat](forecast-limits.json)

Using the later 28ad2a0 application, put one 4 MiB file called `journal.txt`
in a fresh source per case. Use PAX with Zstandard 3 and the same modification
time. Change the payload only from the model's point of view. The 96 KiB
samples below are from the first run. Separate builds can change by a few
bytes. Both tests use generated printable data.

| Contents | Offline bytes | Sample prediction | Verified archive bytes |
| --- | ---: | ---: | ---: |
| Repeated line | 2,097,312 | 2,512 | 572 |
| Base64 of deterministic pseudo-random bytes | 2,097,312 | 3,147,979 | 3,146,832 |
| Half of each | 2,097,312 | 1,581,088 | 1,573,621 |

The planning allowance remained 4,314,711 bytes in all cases. The table
inputs are identical, but the intervals within 10% of each result do not
overlap. No lookup keyed only by those inputs can solve this for every file.
The extra trials with 2 MiB of sampling and the repeat are in the data.

## Repeat

Use clean trusted checkouts of the two revisions above, Python 3.12,
Zstandard CLI and an empty disposable scratch directory. Run from the tree
containing the drivers. `APP` points to 28ad2a0 and `CONTROL` to bf9f1b2.
The retained JSON uses the original system file metadata, times and versions.
Check corresponding fields and invariants on a rerun, allowing new timestamps,
identifiers, compression sizes and timings.

```sh
python -I -B review/scale/retention.py "$APP" "$SCRATCH" > "$SCRATCH/retention.json"
GITHUB_SHA="$(git -C "$CONTROL" rev-parse HEAD)" python "$CONTROL/scripts/build_release.py" --output "$SCRATCH/portable"
python -I -B review/scale/real_forecasts.py "$CONTROL" "$SCRATCH/portable" --default-budget > "$SCRATCH/forecast-default.jsonl"
python -I -B review/scale/real_forecasts.py "$CONTROL" "$SCRATCH/portable" --wide > "$SCRATCH/forecast-wide.jsonl"
python -I -B review/scale/forecast_limits.py "$APP" > "$SCRATCH/limits.json"
```

The last command checks the committed series alongside the script and runs
the matched-content trials. For a new series copy the two analysis scripts
and all three matching raw files, including `real-forecasts.jsonl`, into an
isolated directory and run the copied script. The historical first retention
run preceded the extra codec and fresh-process probes. The current script
repeats its original checks and adds those probes.
