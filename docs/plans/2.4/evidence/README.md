# 2.4 review evidence and reproduction

This is **investigation evidence against released 2.3.0**, not a passing 2.4 test suite. The six harnesses completed successfully as observation programs and reproduced the reported defects. A harness exit code of zero does not mean the application behavior under investigation was correct. All N24 acceptance items remain open.

Reviewed source: [`2c7fd9f6da818dc551ee831ee35a212347f99de8`](https://github.com/Julesc013/archivist/tree/2c7fd9f6da818dc551ee831ee35a212347f99de8), runtime tree unchanged during the review. Main plan: [2.4 review and development plan](../archivist-2.4-review-and-plan.md).

## What is retained

- `baseline/` contains the auditors' original JSON outputs, copied byte-for-byte.
- `recheck/` contains the primary reviewer's rerun of the portable harness copies against the same released source. Its [execution record](recheck/execution-record.json) records interpreter/kernel/SQLite/Node versions, source commit, empty runtime diff, command completion and hashes. Temporary identifiers, generated archive receipts and controlled timing samples naturally differ between runs.
- [Adaptation provenance](adaptation-provenance.json) records hashes of the original audit documents, baseline reports and scripts. The three audit documents are unmodified. Script adaptations only resolve the checkout from their location or `ARCHIVIST_REVIEW_ROOT` and report the actual checkout commit where originals used a literal, with needed imports. No fixture, operation, fault condition or observation logic was changed.
- [SHA-256 inventory](manifest.json) covers every other file in this review directory at publication, including the plan, audits, scripts and evidence. The manifest excludes itself to avoid a self-referential hash. This is content integrity evidence, not a cryptographic publisher signature.
- [Source inventory](source-inventory.json) records the exact extensions, files, sizes, line counts and hashes behind the maintainability observation. Counts do not establish a performance defect.

## Reproductions

| Harness | Frozen output | What it establishes |
|---|---|---|
| [reproduce_storage_recovery.py](reproduce_storage_recovery.py) | [Storage/recovery baseline](baseline/reproduce_storage_recovery.json) | Injected destination mutation is missed by ordinary restore and caught by collection restore; modeled capacity/role/LTFS registration boundaries; synthetic shared-pool domains; actual fresh-workspace copy and copy-of-copy control. |
| [reproduce_cli.py](reproduce_cli.py) | [CLI baseline](baseline/cli-reproduction.json) | Actual foreground CLI subprocesses fail jobs but return exit 0; queued transport omits approval. Empty transport inputs cause no payload or device write. |
| [reproduce_scan_progress.py](reproduce_scan_progress.py) | [Hash progress baseline](baseline/hash-progress-reproduction.json) | Actual 8 MiB source read, sampled during eight 1 MiB chunks; no in-file bytes/path progress. It is not a throughput benchmark. |
| [reproduce_progress_lock.py](reproduce_progress_lock.py) | [Control lock baseline](baseline/progress-lock-reproduction.json) | A deliberately held SQLite transaction blocks the coordinator status/control path while the direct durable stop inbox accepts a request. Timings are controlled samples, not universal limits. |
| [reproduce_follower_liveness.py](reproduce_follower_liveness.py) | [Follower baseline](baseline/follower-liveness-reproduction.json) | A controlled 1.2-second no-counter interval leaves journal/CLI timing stale while the coordinator live view advances. |
| [reproduce_jobs_dom.cjs](reproduce_jobs_dom.cjs) | [Jobs DOM baseline](baseline/jobs-focus-reproduction.json) | The actual application script, executed through the repository's minimal-DOM harness, detaches a focused control after one poll. No native renderer or screen reader was exercised. |

## Run the portable copies

Use a disposable local checkout of the reviewed commit. Do not run these fault-injection harnesses against an operational workspace or substitute live media paths. Each harness creates its own small temporary workspace/source/output and removes it. The storage/recovery probe uses Linux `/proc/self/fd`, `os.pwrite` and `geteuid`; it is deliberately Linux-specific. The original/recheck environment was Linux 6.18.64 x86-64, ext4, Python 3.12.16 and SQLite 3.53.1. Node's exact version is in the execution record.

From the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python docs/plans/2.4/evidence/reproduce_storage_recovery.py
PYTHONDONTWRITEBYTECODE=1 python docs/plans/2.4/evidence/reproduce_cli.py
PYTHONDONTWRITEBYTECODE=1 python docs/plans/2.4/evidence/reproduce_scan_progress.py
PYTHONDONTWRITEBYTECODE=1 python docs/plans/2.4/evidence/reproduce_progress_lock.py
PYTHONDONTWRITEBYTECODE=1 python docs/plans/2.4/evidence/reproduce_follower_liveness.py
node docs/plans/2.4/evidence/reproduce_jobs_dom.cjs
```

The scripts can target another checkout with `ARCHIVIST_REVIEW_ROOT=/absolute/path`. Preserve new outputs separately. Once fixes land, the observed defect results should change and meaningful assertions should be incorporated into the normal regression suite; do not overwrite the frozen baseline with a passing result. These observation scripts are not themselves release gates and do not all assert each expected finding.

The recheck confirms: ordinary restore returned `RESTORED_VERIFIED` after the deliberate byte mutation; collection restore refused `RESTORE_MEMBER_CHANGED`; both CLI cases returned exit 0 with `FAILED`; all eight hash samples omitted current path/byte progress; the GUI-method stop request waited behind status; the CLI liveness view remained stale; and the original Jobs control was detached. It also confirms that ordinary archive copy from a fresh workspace and copy-of-copy preserve package receipts in the small fixture. The two destination directories share one filesystem, so this does not establish independent physical copies.

## Evidence boundaries

No native APFS, HFS, ReFS, ZFS, AIX/Solaris/Storage Scale, physical tape, drive, HBA, power-cut or controller test was performed in this review. LTFS labels, free capacity, shared-pool observations and destination corruption were deliberately modeled where the report says so. The ordinary fixture remained ext4. The full release matrix was not rerun. The original native-browser attempt could not run because browser payloads were unavailable; its failed setup script is not included as a passing test.

The unchanged audits retain original local paths, line references and timestamps as historical context. Use the portable harness paths above for a new checkout. Source lines refer to the immutable reviewed commit, not to future implementation locations. Vendor documentation in the filesystem appendix identifies constraints and candidate fixtures, not completed qualification.
