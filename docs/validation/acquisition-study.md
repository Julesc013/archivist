# Scan, space and recovery measurements

15 December 2026 · [Planning decision](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/3.0/Workshop-Decision.md) · [Reproduction and raw records](../../review/acquisition-study/README.md)

**Scope.** These are measurements of the unmodified [061b9067 application](https://github.com/Julesc013/archivist/commit/061b9067f2e05b2b863dc7b24636064f308f4b56), source tree `900429edf5e7629a8754c3e15263aed32d26d172`. A development baseline only. One Linux 6.18.64 x86-64 virtual environment, glibc 2.41, ext4, Python 3.12.16, SQLite 3.55.0. Synthetic data, one filesystem, warm caches, no cache eviction or isolated hardware. Each experiment ran in a fresh process. The machine may have had unrelated load. Use decimal MB, GB and TB unless explicitly stated. No physical drive runtime, Windows comparison or new product qualification was measured.

## Size alone gives a poor scan estimate

31 inventory and first-plan runs accounted for 1,950,000 file observations including repetitions. Each asserted count, bytes, directories, zero scan errors and exact-once unblocked planning. All re-planned cases produced the same fingerprint. The 15 sparse runs use the same 10,000 files and 101 directories. Each produced 1,000 sparse-file issues, no errors. The logical data changes by 20× with essentially unchanged enumeration work. No content reads of the large files were requested. **Do not divide these capacities by the scan time to infer device speed.**

| Logical data | Linux metadata scan, median of 3 | Min–max | First plan, median | Workspace after scan / with plan | One full payload pass at assumed 100 MB/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.5 TB | 2.145 s | 2.087–2.214 s | 0.254 s | 4.89 / 6.20 MB | 1 h 23 min |
| 1 TB | 2.281 s | 2.114–2.502 s | 0.268 s | 4.89 / 6.18 MB | 2 h 47 min |
| 2 TB | 2.216 s | 2.091–2.482 s | 0.306 s | 4.89 / 6.18 MB | 5 h 33 min |
| 5 TB | 2.128 s | 2.091–2.330 s | 0.255 s | 4.89 / 6.18 MB | 13 h 53 min |
| 10 TB | 2.259 s | 2.154–2.469 s | 0.262 s | 4.89 / 6.18 MB | 27 h 47 min |

The last column is arithmetic for dense data. Divide bytes by **sustained effective** bytes per second. At 200 MB/s those times halve. Extra prehash or source comparison can add another full pass each. Seeks, resets, small files, stalls, compression and destination backpressure can dominate. Even time to first progress is separate. For metadata use observed entries per second on a similar tree and host, plus reconciliation and finalization. Do not predict a failing drive from a healthy test.

## Index cost on disk

Each matched trial below covers 50,000 files, 501 directories and 41,068,216 logical bytes. Short and long base names use 18 and 178 ASCII bytes. The filesystem and prepared EFU use the same name and size recipe. Export creation, native indexing, provider storage and query time are outside the EFU measurement. Timestamps, native metadata and provider paths differ. Each cell reports a median of three. Workspace sizes are cumulative allocated file blocks. The peak column is the median of individually sampled high-water marks through the second plan.

| Mode | Scan/import s (range) | First plan s | Scan MB | + one plan MB | + two plans MB | Sampled peak MB | External EFU MB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Filesystem, short | 11.174 (9.509–15.069) | 1.284 | 21.47 | 28.06 | 34.76 | 39.05 | — |
| Filesystem, long | 11.949 (10.500–13.432) | 1.348 | 53.25 | 59.86 | 66.59 | 77.97 | — |
| Existing EFU, short | 5.530 (5.226–7.140) | 1.207 | 17.41 | 23.68 | 30.06 | 30.24 | 3.19 |
| Existing EFU, long | 6.787 (6.315–7.095) | 1.509 | 47.69 | 53.96 | 60.33 | 82.83 | 11.19 |

The remaining four runs use generated 10 TB EFUs. These are single samples, not medians. They measure Linux import only.

| Files | Names | Import s | First plan s | Import MB | + one plan MB | + two plans MB | Sampled peak MB | EFU MB |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50,000 | Short | 5.535 | 1.281 | 17.50 | 23.90 | 30.38 | 37.08 | 3.21 |
| 50,000 | Long | 6.219 | 1.222 | 48.14 | 54.53 | 61.04 | 81.37 | 11.21 |
| 100,000 | Short | 10.263 | 2.387 | 34.77 | 47.77 | 60.87 | 74.22 | 6.42 |
| 1,000,000 | Short | 106.267 | 23.103 | 344.08 | 473.55 | 603.14 | 733.89 | 64.18 |

At one million files the observed process RSS high-water at import was 180.32 MB. A second identical plan added 129.59 MB of retained workspace. Avoid writing new revisions for transient UI changes. Repeated immutable plans, name length, deep paths and provider details can matter more than data volume. Measure before changing representation.

### Will a laptop with 100 GB free be enough?

**Sometimes.** The two direct 50,000-file cases give approximately 429–1,065 bytes per file at scan completion and 561–1,197 bytes including one plan. These are illustrative slopes from two shapes. They include that fixture's directories. They are neither confidence limits nor worst-case bounds.

| 10 TB, assumed mean size incl. empty files | Approx. file count | Scan GB | Scan and one plan GB | Screening budget at 1,600 B/file |
| --- | ---: | ---: | ---: | ---: |
| 10 MB | 1 million | 0.43–1.07 | 0.56–1.20 | 1.60 GB |
| 1 MB | 10 million | 4.29–10.65 | 5.61–11.97 | 16.00 GB |
| 100 kB | 100 million | 42.90–106.50 | 56.10–119.70 | 160.00 GB |
| 64 kB | 156.25 million | 67.03–166.41 | 87.66–187.03 | 250.00 GB |

**Estimate, not admission.** Multiply file count by 1,600 B as a rough screening scenario, rounded from the long-name direct median sampled high of 1,559 B per file with two plans. The EFU long-name case alone already illustrates that other cases can exceed that rate. If 25 GB of the 100 GB is reserved by choice, that leaves 75 GB, or about **46.9 million files** in the screening scenario. That implies about 213 kB mean file size at 10 TB. The simple average fails for a tree dominated by empty files or large directory counts. Prefer a known count and measured local growth.

No admission rule should assume this slope across 100 million files. Sample allocated space while working. Allow for fixed overhead, incomplete attempts, sparse warnings, wide names, streams, logs, journals, directory entries, snapshots, temporary files, exports, free space consumed by other programs and all retained histories. Stage, recovery image, spool, tape copy and extraction need separate real capacity. The [source plan](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/3.0/Source-Exposure.md) defines the early warning and pause behaviour.

## Deep directories and real refusal

Created each tree by directory handle, including one accessible root file, a link back to the root, an inaccessible sibling and one nested leaf. On every trial the link was excluded and the unreadable subtree was recorded. Every plan was **BLOCKED**, as it must be for this incomplete scope. A patched counter delegates to the real Path.lstat. It counts Python calls during scanning, not physical I/O. Instrumentation adds time.

| Levels | Absolute leaf path bytes | Path.lstat calls | Scan s | Leaf recorded | Scan errors |
| ---: | ---: | ---: | ---: | --- | ---: |
| 32 | 117 | 1,135 | 0.047 | Yes | 1 |
| 64 | 181 | 2,879 | 0.070 | Yes | 1 |
| 128 | 309 | 9,439 | 0.176 | Yes | 1 |
| 256 | 565 | 34,847 | 0.830 | Yes | 1 |
| 512 | 1,077 | 134,815 | 4.222 | Yes | 1 |
| 1,050 | 2,153 | 558,490 | 29.391 | Yes | 1 |
| 22 × 200-byte components | 4,475 | 745 | 0.070 | No | 2 |

One-character components produced roughly quadratic call growth, consistent with repeated ancestor checks. The long-component case had an additional ENTRY_ERROR and missed the leaf. The fixture does not establish the exact failing system call or Windows behaviour. Never optimize by just omitting the path checks.

## Two physical roles modelled by directories

Nine fresh 128 MiB transfers, three per codec. Each had 16 files with 4 MiB of deterministic high-entropy data and 4 MiB of repeated bytes apiece. Level 3 where relevant. Fixture creation, preflight and later hash-scan controls are separate. Medians in seconds except retained logical stage MB. Copy includes current readback. Additional verify uses the replica. Restore runs the generated kit in isolated Python.

| PAX TAR | Metadata scan | Build | Stage MB | Copy with readback | Additional verify | Restore | Separate hash scan |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plain | 0.022 | 1.424 | 134.423 | 1.092 | 0.384 | 1.330 | 0.202 |
| gzip | 0.042 | 4.251 | 67.627 | 0.837 | 0.356 | 1.336 | 0.167 |
| Zstandard | 0.030 | 1.921 | 67.310 | 0.983 | 0.619 | 1.404 | 0.193 |

All nine wrote `AP20Archive/1`, achieved `COPY_READBACK` with contents verified, and restored the expected 16 paths and hashes each. Each build's instrumented content stream returned 134,217,728 bytes. This does not count every OS read. The original folder was renamed before copy. The original workspace and stage paths were also renamed before running the replica's RESTORE.py. The final comparison checked source and restored files against an independent SHA-256 map. This tests the ordinary directory case on the same volume. The originals remained on disk. It proves neither device detachment nor tape independence. The mixed synthetic payload favours compression. Do not use its ratios or latency to select a universal default.

## Other checks and unresolved evidence

- The focused Linux baseline selection ran **304 tests in 92.894 s**, with 300 passes, zero failures or errors, four skips. Two native PowerShell cases, Windows junctions and external par2cmdline were unavailable. ES5 bootstrap and ES2017 application syntax passed. Node 24.24.0 ran 198 state checks and four bootstrap checks, all passed. This is simulated DOM evidence. The [RC1 field replay](rc1-field-replay.md) is a separate source and browser exercise.
- [Workflow on the baseline](https://github.com/Julesc013/archivist/actions/runs/49503304034) failed. The [macOS core job](https://github.com/Julesc013/archivist/actions/runs/49503304034/job/152399193976) recorded 1,357 tests, one failure, 80 skips in 1,519.198 s on its first interpreter. The queued-intent restart test observed RUNNING after its wait. No cause is established. Additional native evidence was missing. The [macOS filesystem job](https://github.com/Julesc013/archivist/actions/runs/49503304034/job/152399193522) was cancelled. Its cause is unverified. Twenty fresh repetitions of the named test on this Linux host passed in 7.371 s. The macOS issue remains open.
- The [Windows Everything job](https://github.com/Julesc013/archivist/actions/runs/49503304034/job/152399193458) exercised Everything 1.5.0.1424 and ES 1.1.1.40 with an isolated four-file fixture, including a missing-instance refusal. It does not measure a full NTFS or FAT disk, nor establish whether the provider beats a direct walk.
- Native Windows versus Linux, provider refresh costs, physical USB, shared SAS and Fibre Channel, LTFS readback after reload and the user's specific tree remain unmeasured. See the [qualification programme](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/3.0/Qualification-Programme.md) before making any performance or support claim.
