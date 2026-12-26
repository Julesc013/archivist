# What a complete comparison costs

27 December 2026 · [Inputs, measured rows and tool versions](forecast-complete.jsonl) · [Earlier sampling study](forecast-trials.md)

## Paired verified builds

We reran [754a33c](https://github.com/Julesc013/archivist/tree/754a33cc329663cfbfff117c25f1e8f6fd6c7e8d)
and [2544ed3](https://github.com/Julesc013/archivist/tree/2544ed39971d43d05fdbc4e9a7263287b4ed4b48)
on the same [fixed source corpus](https://github.com/Julesc013/archivist/tree/f87b6a3fa26316c3085a82d684827e539891abe6)
and generated holdouts. All 66 pairs matched on input digest, codec, level,
file count, logical bytes, planning allowance and verified output size. The
32 MiB sample allowance was sufficient for every input in this run.

| Measured across 66 cases | Earlier | Complete when affordable |
| --- | ---: | ---: |
| Exact payload sizes | 49 | 66 |
| Within 10% including exact | 60 | 66 |
| Source bytes read for trials | 80,433,330 | 91,603,542 |
| Sampled files opened | 1,356 | 3,264 |
| Measurement calls | 472 | 440 |
| Serialized report bytes | 869,958 | 538,002 |

The six errors above 10% were overestimates on repeated objects (xz and
zstd) and many small members (gzip, xz, zstd and bzip2). The largest was
61.14%. Reading all the data avoided extrapolation on these inputs. The
extra reads and opens matter for a slow source. These totals exclude the
subsequent build and readback. Background work varied, so the recorded
times do not establish a throughput improvement.

## Where uncertainty remains

On the later checkout we also built five workloads from the application,
documentation, tests and two sealed portable distributions. The first run
allowed a different scan suffix per trial. Nineteen of 30 pairs produced
different encoded sizes at the same level, by up to 518 bytes. See the
`uncontrolled` values. The test driver now holds the namespace suffix
constant for this one-source comparison and checks output size equality.
Every pair then matched. Real scans keep their unique namespace.

| Source read allowance per case | Reads across 30 trials | Exact | Within 10% | Largest absolute error |
| --- | ---: | ---: | ---: | ---: |
| 2 MiB | 62,914,560 B | 0 | 20 | 33.79% |
| 32 MiB | 157,300,674 B | 30 | 30 | 0% |

The largest partial error was an overestimate for gzip on documentation.
All verified outputs fit their planning allowance. A partial sample cannot
guarantee a fit. Leave room for framing, other recovery files, parity,
the filesystem and interrupted writes. The two allowances are experiment
inputs. Ordinary use still depends on current resources and the selection.

## Reproduce

Use clean worktrees at the revisions above and distribution files built
from the later checkout. Run from the repository containing these drivers.
The original stream rerun used [d876f72](https://github.com/Julesc013/archivist/tree/d876f724452d75540e169343cadaa25602aad793).
The following commands use the shared suffix control.

```sh
python -I -B review/scale/stream_forecasts.py "$earlier" "$corpus" > "$scratch/earlier.jsonl"
python -I -B review/scale/stream_forecasts.py "$later" "$corpus" > "$scratch/later.jsonl"
python -I -B review/scale/real_forecasts.py "$later" "$distribution" --wide > "$scratch/application.jsonl"
```

The first record identifies the implementations and inputs. The next 66
records hold paired values. The remaining 60 hold individual builds.
Count a result within 10% when ten times the absolute difference is at
most the actual encoded size. Retain mismatched pairs separately.
