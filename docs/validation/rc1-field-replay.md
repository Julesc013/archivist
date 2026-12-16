# RC1 field replay · 15 December 2026

**Decision.** Hold promotion of RC1. [RC2 work order](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.5/rc2-reset.md) is open. This is a diagnostic exercise, without a release qualification claim. Actual Windows operator feedback changes the acceptance decision even though the [previous release workflow](https://github.com/Julesc013/archivist/actions/runs/49184278983) passed.

## Provenance and limits

- Application replay from clean [RC1 source](https://github.com/Julesc013/archivist/commit/7a26163d50967ac00067fdb54a3f9df130be522d). Linux x86-64 6.18.64, Python 3.12.16, SQLite 3.55.0. Disposable ext4 temporary root for scan and transfer. Additional timestamp check on tmpfs. Headless Chromium 158.0.8127.0 via Playwright 1.62.0, dark appearance. Local HTTP server, real application operations.
- The two Windows photographs show a raw overflow and a separate planning view. The scanner backend, first offending field, filesystem, exact input lengths, settings, and whether both views concern the same drive are unknown. Synthetic data only. No personal paths, photos, serials or actual source files retained here.
- [Reproduction scripts and usage](https://github.com/Julesc013/archivist/tree/dev/review/field) run outside the runtime tree. No downloaded Windows binary, real 1 TB transfer, independent physical devices, tape, native Windows or macOS reproduction in this exercise. No claims about elapsed time on real media.

## Inventory

A real one-byte file was assigned a modification timestamp of 10,000,000,000,000,000,000 ns using os.utime. The value was read back from stat before scanning. No substitution was used for this case. It reproduced the photograph's exception on both ext4 and tmpfs. On RC1, [Application._write](../../source/application.py) called [scan_filesystem and InventoryBuilder.add](../../source/inventory.py) at lines 1194, 572 and 259 respectively. The INSERT raised `OverflowError: Python int too large to convert to SQLite INTEGER`. A failed observation remained in the workspace.

| Probe on RC1 | Observed outcome |
| --- | --- |
| 1,000,000,000,000 byte sparse file, metadata-only scan | REVIEW. Correct logical bytes, one warning, zero errors. No content throughput or large file-count claim. |
| One real file, modification timestamp 10¹⁹ ns | FAILED with the matching exception |
| Injected modification timestamps −2⁶³ and 2⁶³−1 | Both COMPLETE |
| Injected modification timestamps −2⁶³−1 and 2⁶³ | Both FAILED with the matching exception |
| Injected change timestamp −11,644,473,600,000,000,000 ns | FAILED with the matching exception |
| Injected inode 2¹²⁷ and device 2⁸⁰ separately | Both COMPLETE. These identifiers use text bindings. |
| Actual EFU input with Date Modified equal to 1 | REVIEW, one error. No raw overflow. |

These ten inputs yielded four raw failures, four complete scans and two reviews. One native failure and three injected failures establish a mechanism. They cannot identify the user's exact Windows value. The EFU converter already checks bounds, unlike several filesystem metadata bindings. See [SQLite integer storage](https://sqlite.org/floatingpoint.html), [Python stat timestamps](https://docs.python.org/3/library/os.html#os.stat_result.st_ctime_ns) and [Windows file time](https://learn.microsoft.com/en-us/windows/win32/sysinfo/file-times). The Windows epoch and Python's platform-dependent timestamps make an outlier plausible. Do not assume a particular Windows date or confuse a file timestamp with disk size.

**Real browser path.** Using a fresh reviewed temporary workspace, open Scan a source, choose the directory containing the real one-byte file, select filesystem, leave hashing off and submit. Chromium displayed the exact error and zero source rows while the application listed one FAILED observation. Choosing Refresh and waiting for the list displayed the failed observation. An initial automation run closed the page during refresh and caused a loopback broken pipe. Waiting for the actual row before teardown removed that harness error.

## Plan and transfer

The synthetic [packing example](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/docs/plans/2.5/rc2-packing.md) uses four groups and plaintext PAX TAR with 100 / 200 / 400 decimal MB. Each file has a deterministic SHA-256-derived prefix and a sparse zero-filled tail. The original plan was exactly covered and nevertheless inconvenient.

| RC1 row | Files | Logical bytes | Estimated bytes | State |
| --- | ---: | ---: | ---: | --- |
| P000001 · Root files | 12 | 1,420,000 | 1,466,368 | SMALL |
| P000002 · Misc Archive | 73 | 342,700,000 | 342,897,664 | READY |
| P000003 · System Volume Information | 2 | 88 | 16,384 | SMALL |
| P000004 · Test Archive | 285 | 135,200,000 | 136,007,680 | READY |
| P000005 · Directory metadata | 0 | 0 | 20,480 | METADATA |

[Planner.direct](../../source/planning.py) emits direct files outside the small-directory accumulator. Planner.source groups eligible small children locally by codec up to target and has no later absorption into an established host. Finalization marks small payloads using logical minimum. An exact-once plan can therefore include avoidable small packages. The fifth row represents four directories. Removing it to improve the UI would damage the recovery contract.

A real manual `revise` merge of P000004, P000001 and P000003 produced 299 files at 136,620,088 logical bytes, estimated 137,469,952 bytes. P000002 and directory metadata stayed separate. Both plans reported exact-once coverage. The automatic planner still needs changing.

The first test harness attempted a direct verification with no assigned scratch. The reader refused, as intended. Assigning the reviewed disposable workspace as verification scratch fixed the harness. The complete rerun built the revised plan, verified the stage, renamed the ordinary source folder away, copied to a different temporary folder and got COPY_READBACK and CONTENTS_VERIFIED. With the workspace and stage paths also renamed away, a new isolated Python process ran the replica's own RESTORE.py with explicit scratch and a fresh destination. All **372 relative file paths, sizes and SHA-256 digests, 479,320,088 logical bytes and three subdirectory paths** matched the pre-build inventory. The source files also matched. This was a same-filesystem exercise. It says nothing about unplugging a protected device or using a real second disk. No comparison of all native metadata is implied.

## Rendered navigation

Retain an unsubmitted Register destination draft, navigate to Plan, choose this plan, run Review plan, collapse its report and select P000005. Open the global Operation details chooser. The chooser is appended inside the workflow flex row by [app.js](../../source/static/app.js). [The row](../../source/static/app.css) stretches its children when the panel opens. The photo shows a similar symptom. The unseen part of the operator's screen is unknown.

| CSS viewport | Nav closed → open | Plan button closed → open | Main box height closed → open |
| --- | ---: | ---: | ---: |
| 1440 × 900 | 53 → 218 | 36 → 201 | 622 → 457 |
| 1280 × 720 | 53 → 218 | 36 → 201 | 442 → 277 |
| 1366 × 768 | 53 → 218 | 36 → 201 | 490 → 325 |
| 1024 × 768 | 53 → 254 | 36 → 36 | 490 → 289 |
| 960 × 540 | 53 → 254 | 36 → 36 | document flow |
| 1600 × 900 | 53 → 218 | 36 → 201 | 622 → 457 |
| 1920 × 1080 | 53 → 218 | 36 → 201 | 802 → 637 |
| 320 × 640 | 133 → 357 | 36 → 36 | document flow |

At 320 × 640 the main region began at y=703 with the chooser open. All eight widths still had a document width equal to the viewport. Horizontal overflow alone missed the loss of useful vertical space.

## Separate regression runs

On [dev baseline 316aa270](https://github.com/Julesc013/archivist/commit/316aa270b0e6900cb41e60ad2a222cac376d6b77), same Linux Python and SQLite above, Node 24.24.0. Both checkouts share source subtree `900429edf5e7629a8754c3e15263aed32d26d172`. These checks concern that baseline, separately from the RC1 replay and any later commit.

- 55 Python cases passed, zero failures or skips. Core InventoryTests and PlanningTests, planning v2, scan frontier and progress v24, workshop I/O.
- 66 workflow preflight cases passed, zero failures or skips. Configure apt, CI apt sources, control file identity v25, release handoff v25, release preparation, published downloads and native fixture safety.
- ES5 bootstrap and ES2017 application syntax passed. Node reported 198 GUI state checks and four browser capability checks passed.

These existing tests did not prevent the field failures. The [open matrix](../plans/3.0/field-cases.csv) adds the missing behaviours. Do not combine these results into a candidate qualification receipt.
