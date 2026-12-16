# Archivist 3.0 workshop development

16 December 2026 AEDT · [Plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/3.0/Workshop-Implementation.md) · [Fixtures, exact revisions and reproduction](../../review/workshop/README.md) · [Open work](../../TODO.md)

**Keep 3.0 in development.** The first working route is Source → Plan → Stage → Copy → Recover. It retains the AP20 writer and independent reader as a control. The interface is marked 3.0 dev. The software and package identifiers still describe the 2.5.0-rc.1 base. No new release, migration or media-format change is implied.

## What went wrong

The [field replay](../../review/workshop/field.jsonl) distinguishes a size from a date. The original checkout recorded the 1 TB sparse size. A real modification time of 10,000,000,000,000,000,000 ns and three injected time cases raised an SQLite integer overflow. This reproduces a failure mode. It does not establish which object caused the reported laptop crash.

On changed code the signed endpoints survive. An out-of-range time produces a nullable time field and a recorded issue with its raw value. Errors remain visible and block a complete build. Do not erase all time evidence to work around the schema. A failed new scan clears the selected result. Editing the failed form or deliberately opening an older observation is required before proceeding.

## What the revised planner actually did

The test uses a 100 MB minimum, 200 MB target and 400 MB maximum. Decimal units throughout. The RC1 plan had four payloads. A manual merge previously gave the desired result. The revised operation achieves it without manual intervention on all three recorded candidate replays.

| Payload | Members | File bytes | Estimated TAR bytes |
| --- | ---: | ---: | ---: |
| Test Archive with root files and the tiny directory | 299 | 136,620,088 | 137,469,952 |
| Misc Archive | 73 | 342,700,000 | 342,897,664 |
| Directory metadata | 0 files | 0 | 20,480 |

The reproduced tiny directory contained **88 bytes**. [A separate regression](../../tests/test_automatic_packing.py) covers **88 MB** plus 2 MB absorbed into a 150 MB host, above the target and within the maximum. The units remain within one source and codec/level. Tiny units can still remain separate when no compatible host fits. The planner is deterministic for these fixtures. No proof of global optimality is claimed.

**The first implementation also had a scale defect.** For 10,000 sibling directories of 1 GB each, the initial million-file run made 1,000 payloads under a 10 / 100 / 200 GB policy. It stopped filling at the 10 GB minimum. A smaller 38-directory regression exposed the same issue, including a nested case where the locality moved up a level. The correction keeps newly combined sibling groups open up to target. Intact healthy projects stay separate.

The [paired test](../../review/workshop/directory-groups.jsonl) uses one file per directory to isolate the grouping behaviour while retaining 10,000 directories and 10 TB logical data. Payloads went from **1,000 to 101**. One hundred contain 99 files and one contains 100 after absorbing a remainder. Both plans repeated deterministically and covered the independently expected paths. The [500 GB recheck](../../review/workshop/target-recheck.jsonl) used 10,000 files in 100 folders and gave six payloads plus directory metadata. The corrected million-row case still needs a timed rerun.

## How much source work and workspace

Linux 6.18.64 x86-64, glibc 2.41, Python 3.12.16, SQLite 3.55.0. The following are shared-host ext4 trials at [7b827537](https://github.com/Julesc013/archivist/commit/7b8275372c418be9ea5d4f919be4737d7c792f6f), before the final target-size correction and live byte counters. [Raw data](../../review/workshop/acquisition.jsonl) include CPU and wall time. Each sparse run had 10,000 files, 101 directories, 1,000 sparse warnings and zero errors. Only apparent length varied. Three runs per row, no prehash, no cache eviction. The last column is arithmetic for a dense, uninterrupted content pass at a hypothetical 100 MB/s.

| Logical size | Metadata median | Observed range | First plan median | Assumed full read |
| --- | ---: | ---: | ---: | ---: |
| 0.5 TB | 1.426 s | 1.407–3.577 s | 0.922 s | 1 h 23 min |
| 1 TB | 1.475 s | 1.400–5.711 s | 0.449 s | 2 h 47 min |
| 2 TB | 3.761 s | 2.924–3.973 s | 0.650 s | 5 h 33 min |
| 5 TB | 1.736 s | 1.658–2.598 s | 0.388 s | 13 h 53 min |
| 10 TB | 2.073 s | 1.413–5.132 s | 0.675 s | 27 h 47 min |

All 15 runs used 4.878 MB after inventory and 6.173 MB with one plan. The largest sampled workspace was 11.043 MB. These seconds cannot predict a real 10 TB disk scan, drive-on time or bytes per second. The run did not read 10 TB. Keep an extra prehash off unless the operator needs it. Four outer directories affect the layout of staged paths only. Exact totals, cost and restoration still need descendant names, sizes and membership.

The separate generated **one-million-file EFU** contained 10 TB in 10,001 directories including root. The list was 64.18 MB. Linux import took 471.16 s and used 344.08 MB in the workspace, first plan 95.14 s and 474.20 MB cumulative, repeated plan 572.26 s and 603.67 MB cumulative. The fingerprint repeated. Peak sampled workspace was **734.74 MB**, process peak RSS 180.42 MB. Sampling at 50 ms can miss peaks and excludes external files. The [earlier control](acquisition-study.md) had substantially shorter times. With overlapping tests, different grouping and one repetition there is no basis to claim an overall speedup. The repeated plan spent about 509 s after entering coverage checking. Profile it separately on a quiet machine. This is Linux import of generated text. It excludes Everything's own index creation and query.

**100 GB free is conditional.** The [50,000-file control](acquisition-study.md#will-a-laptop-with-100-gb-free-be-enough) gives a screening scenario of 1,600 bytes per file including some plan and temporary growth. At 10 TB and 1 MB mean size, ten million files imply about 16 GB. At 100 kB, a hundred million imply 160 GB. Reserving 25 GB by choice leaves room for roughly 46.9 million entries at that rate. These estimates have no worst-case guarantee. Allow separately for provider data, retained histories, imports, exports, journals and scratch. The archives need independent capacity. A live admission and controlled-stop mechanism remains open.

## Deep paths and transfer

[1,050 nested directories](../../review/workshop/depth.jsonl) with a 2,153-byte absolute leaf path produced 558,490 Python `Path.lstat` calls in the control and 415 with checked Linux handle descent. Three control runs took 48.508–56.328 s, median 55.988 s. Three revised runs took 0.437–1.212 s, median 1.055 s. A later recheck took 4.189 s. All observed the leaf, refused a deliberately unreadable sibling and excluded a symlink. A 4,405-byte path still missed the leaf, reported an additional enumeration error and blocked planning. Do not generalise the short-component improvement to long paths, Windows, hashed acquisition, restoration or physical I/O counts.

[Three earlier transfers](../../review/workshop/transfer.jsonl) used 16 files and 134,217,728 content bytes each. Plain TAR, gzip and Zstandard retained 134.423, 67.628 and 67.310 MB respectively. Build times were 4.103, 5.697 and 3.040 seconds. Each had one trial on the same filesystem with partly compressible generated data. All three copied, read back and restored the expected hashes. No drive-compression or throughput recommendation follows. Plain TAR avoids a new compressor dependency and is the new initial setting.

For the 372-file test the standalone kit was launched in isolated Python from the replica after the original, workspace and stage paths were renamed. The test compared original and restored path sets, sizes, SHA-256 values and three directory names independently. **479,320,088 logical bytes matched.** This used temporary directories on one host. The original data remained present. Neither physical removal nor tape reload was tested.

## Representation choice

[Two generated inventories](../../review/workshop/storage.jsonl) each held 10,000 files. This table uses summed file lengths rather than allocated blocks. SQLite before and after values come from a separate compacted copy. Removing time values invalidates the copy for all other purposes.

| Name shape | Scan | With one plan | Compacted DB | With both node times cleared | Portable plan | Trial Zstd 1 / 19 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Short | 4,685,826 | 6,025,218 | 4,329,472 | 4,177,920 | 3,477,523 | 526,870 / 484,584 |
| Long | 11,292,674 | 12,648,450 | 9,355,264 | 9,355,264 | 5,077,523 | 532,562 / 502,869 |

Clearing both times saved 3.5% or zero in these two fixtures. Keep valid change evidence. The current inventory export is already gzip. All 24 trial encodings of the decoded inventories and portable plans round-tripped exactly. Zstandard 1 is worth testing for closed portable exports. Level 19 saved an additional 42,286 or 29,693 bytes per plan with much higher observed encoding time. Export and workspace formats have not changed. Check bounded import, interruption and readers before proposing a new contract.

## Verification boundaries

- The earlier clean [213a5431](https://github.com/Julesc013/archivist/commit/213a5431d6e1bd815ed64e187cf4b8b2860d2d9e) Linux suite ran 1,377 cases with 1,358 passes, 19 platform and backing skips, zero failures and zero errors. The skips include Windows paths, streams and PowerShell, macOS volume or metadata APIs, case-insensitive filesystems and native media separation. Later changes require their own checks.
- Playwright 1.62.0 with Chromium 158.0.8127.0 at [ec396a8a](https://github.com/Julesc013/archivist/commit/ec396a8a93a795eb3e4687eb9c39e370df7ef143) passed 63 recorded checks per run with normal and forced fallback dialogs. The first real browser runs caught missing map mounts, a layout problem and an ambiguous recovery locator. The later plain-TAR first-use run restored two files, Unicode names and an empty directory, preserved the stage and left source bytes unchanged.
- The [later laptop test](../../review/workshop/check.py) checked actual HTTP and POSIX shell execution, no write on declined invocation, matching scan fingerprints after explicit approval, a blocked overlapping path with a visible command, failed scan retry, a real progress checkpoint and widths 320, 390, 830 and 1,366 CSS pixels. The local picker has HTTP and failure tests. No interactive native Tk display was available.
- Two CLI wall-clock tests failed under shared load. After separating observer and stop imports, the focused run passed 187 of 188 with one skip and the original deadlines. A browser close exposed an attempted second response, now covered for disconnected headers and bodies. On [1b476fec](https://github.com/Julesc013/archivist/commit/1b476fec2fd6b55b872704c80a1812499df4a7fd) the twelve packing tests, 198 UI state checks, four bootstrap checks, ES5 and ES2017 syntax, repository Ruff checks and the scoped contract type check passed locally. [Workflow 165](https://github.com/Julesc013/archivist/actions/runs/49663907355) also passed its Windows Everything isolated-folder job. This is a functional check. The matched Windows/Linux performance comparison remains open.
- The main route is implemented progressively. Advanced settings, history and media operations still need a complete interaction and consent audit. Saved scans and plans have a write review. A copied command never carries approval. Known conflicts stay blocked. Current successful copies require readback. Deferred comparisons, an unchecked state, universal per-write coverage, real Tk dialogs, long-path recovery, cold drives, failing-media handling and physical tape are unqualified. See [remaining work](../../TODO.md).

## Additional checks on the corrected planner

[GitHub Actions run 165](https://github.com/Julesc013/archivist/actions/runs/49663907355) used commit `1b476fec2fd6b55b872704c80a1812499df4a7fd`, source tree `7bd8970c19c3b205eed4f74cf325443ce77f72bb`. These results are for individual completed jobs. They do not assert that all jobs or future commits passed.

- [Ubuntu 24.04, Python 3.11](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257418) ran 1,383 tests in 173.956 seconds with 18 skips and no failures or errors.
- [Live Everything](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257321) reported 1.5.0.1424 on Windows Server 2022 and passed Unicode, zero-length entries, exact paths and isolated restore after index shutdown. This used an explicitly indexed folder. It did not test NTFS service indexing or a whole-disk scan.
- The [Windows](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257206) and [Intel macOS](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257131) browser first-use jobs succeeded. [Chromium and fallback dialogs](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257228), [Firefox](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257255) and [WebKit](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257170) passed the larger workflows on Ubuntu.
- [Scaling](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257333) exercised a **different million-file fixture**. It used 1,126 directories with 1,000 intact projects totalling 49,903,240,500,000 logical bytes. The EFU took 155.418 s to import and 27.001 s to plan. The closed workspace occupied 487,788,546 bytes by file length. Exact-once membership passed for 1,001,126 entries. The 1,001 packages include 1,000 projects already over the minimum. This is consistent with keeping those projects separate. It answers a different question from pooling the ten thousand small siblings above.

[Ten recorded measurements](../../review/workshop/ci-scaling.jsonl) include three repetitions each of recently created wide, nested and hashed filesystem fixtures on the CI host. Median acquisition times were 6.297 s for 20,000 files in 20,001 directories, 0.147 s for 512 files in 517 directories, and 0.074 s for 16 hashed files totalling 64 MiB. These filesystem cases deliberately set the minimum to zero. Sizes are measured after closing the store. They exclude peak transaction growth, other filesystem allocations and any native provider database.

## Final residual-placement change

A later [small-set comparison](../../review/workshop/small-groups.jsonl) found four avoidable undersized results across 15,503 inputs on the hosted revision, even though no remaining pair fitted directly. For example, the 20, 30 and 40 MB groups would not fit a 345 or 350 MB host as a whole. Placing 40 MB with 345 left too little room for both remaining pieces. The [correction](https://github.com/Julesc013/archivist/commit/ed54d5da01433a4687a562171a3d652d20dfc174) uses the tightest compatible space only when a residual has to be reopened. The result is 350 + 40 and 345 + 30 + 20, both inside the 400 MB maximum with headers.

The application regression failed before this change and all 36 focused planning tests passed afterwards. Every one of the 15,503 size multisets was checked in two insertion orders on both implementations. The revised result had 1,611 cases with at least one small group, no missed direct fit and no case where the independent search could satisfy all minima by redistributing small groups. This is bounded evidence for the specified domain. It does not prove a general optimum. Earlier hosted results apply to the precise revision named above, before this final placement change.

A [scaled physical-byte rehearsal](../../review/workshop/split_restore.py) on this source tree used ordinary files on one Linux host, at one hundredth of the example sizes and limits. The two data budgets were 3,968,512 and 3,915,776 bytes, both within the 4,000,000-byte ceiling. A 25,600-byte directory package remained separate. Build and copy with readback completed. The independent reader recovered all five files and five directories after the original paths were moved. The names, sizes and SHA-256 values matched.
