# When a compression sample cannot distinguish two settings

22 December 2026 · [Measured checkout](https://github.com/Julesc013/archivist/commit/bf9f1b2f01d386f5d8a44b76e6d1e3c6d87ef3ea) · [175 builds](real-forecasts.jsonl) · [Driver](real_forecasts.py) · [Calculation](forecast_summary.py)

The 96 KiB sample of the test files projected 603,850 bytes for both bzip2
level 1 and level 9. The actual archives occupied 448,616 and 356,711 bytes.
The same tie on the runtime files predicted 772,136 bytes for both levels.
The builds occupied 572,282 and 469,283 bytes. The sample did not distinguish
the two levels. A separate timing comparison cannot establish which full
archive will take less space.

## Effect of the original read limit

Each entry is 100 times the sum of absolute size errors divided by the sum of
actual archive bytes across six compressed defaults. The first column uses
the offline estimate from the 96 KiB series. Each later column uses an
independent build for each workload and setting. Trial output excludes the
manifest, recovery kit, parity, staging space and filesystem overhead.

| Workload | Offline | 96 KiB | 512 KiB | 2 MiB |
| --- | ---: | ---: | ---: | ---: |
| Application | 143.58% | 51.92% | 24.98% | 5.81% |
| Documentation and measurements | 118.12% | 59.69% | 23.59% | 6.50% |
| Tests | 221.06% | 46.10% | 11.85% | 4.88% |
| Portable distributions | 1.25% | 1.92% | 0.20% | 0.72% |
| Application and distributions | 17.06% | 5.35% | 5.49% | 2.25% |
| All five, weighted by output bytes | 31.67% | 11.36% | 5.75% | 2.19% |

The six methods were Zstandard 3, gzip 6, bzip2 9, XZ 6, ZIP Deflate 6
and non-solid 7z LZMA2 6. Actual sample reads covered 2.39%, 12.75% and
43.97% of the input bytes respectively. Larger samples sometimes produced
worse estimates. The mixed cases overlap the other inputs. None of these
small file populations establishes a general reserve or an optimal level.

The 96 KiB sweep also covered other levels and three storage methods, for
23 settings per workload. Overall, 28 of 175 sampled projections were low.
The largest shortfall occurred on ZIP Deflate 6 applied to the distributions.
It projected 4,627,129 bytes for 4,735,976 actual bytes. The independent
4,859,304-byte allowance held. All 175 builds fit their payload allowance.

## Repeat on a trusted checkout

Use Python 3.12 with the test dependencies and Zstandard installed. The
reference ran on virtual Linux x86-64, Python 3.12.16, SQLite 3.55.0 and
Zstandard CLI 1.5.7. Use a clean, separate checkout of the commit above to
repeat that workload. The driver lives in the later development tree. Run
from that tree with a new, empty scratch directory outside both checkouts.

```sh
GITHUB_SHA="$(git -C "$CHECKOUT" rev-parse HEAD)" python "$CHECKOUT/scripts/build_release.py" --output "$SCRATCH/portable"
python -I -B review/scale/real_forecasts.py "$CHECKOUT" "$SCRATCH/portable" > "$SCRATCH/results.jsonl"
python -I review/scale/forecast_summary.py "$SCRATCH/results.jsonl"
```

The driver preserves file bytes and extensions, replaces paths with short
ordinals and fixes modification times. Each run uses a fresh workspace,
checks the sealed receipt and compares the verified result with the next
forecast. Total times include setup and readback. These checks do not
measure physical throughput. Measurements on newer checkouts will differ.
