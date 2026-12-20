# Reproduce the acquisition study

[Results and limits](../../docs/validation/acquisition-study.md) · 15 December 2026. Standalone development probes, excluded from production logic. All supplied records are from the unmodified 061b9067f2e05b2b863dc7b24636064f308f4b56 application. Preserve the raw records. Run from the repository root as an ordinary unprivileged Linux user on a private disposable local ext4 volume. The scripts create their own temporary subdirectory **in the parent directory of the checkout** and clean up their own fixtures. They accept no external source or destination. No synchronized folder, user disk, recovery subject, backup path, shared temp area or physical tape.

Use a clean checkout, a trusted private parent with at least 5 GB available, enough free inodes for 51,000 files, sparse file support and working Zstandard. The logical-size tests create sparse files with up to 10 TB aggregate apparent size. Do not copy them or let another service materialize them. Exact baseline reproduction requires placing these three probe scripts in an otherwise clean checkout at the recorded commit. Confirm git status and runtime tree first. A changed revision is a separate result. Save output separately, never append a candidate to these records.

## Current run versus historical data

The controls use the reviewed scan path for both metadata and SHA-256 scans.
Only the disposable fixtures created by these scripts are approved. The scan
timer includes the current preflight. The historical JSONL files remain
unchanged and refer to the original source, timing and approval contract.
See [development measurements](../../docs/validation/3.0-beta.1-implementation.md)
for the new scan and plan results. For a transfer use the same volume for the
private fixture only. The scripts check logical readback and retained-stage
recovery without asserting physical device isolation or tape behaviour.

## Original sequence

Each invocation prints a single JSON record. Use Bash with immediate error exit. Run each loop sequentially with no simultaneous trials. The names efu and efu-long read generated EFU text. The matched efu-small variants have the same name and size recipe as the small filesystem variants.

```bash
set -euo pipefail
probe=review/acquisition-study
git rev-parse HEAD HEAD:source
for gb in 500 1000 2000 5000 10000 10000 5000 2000 1000 500 2000 10000 500 5000 1000
do
  python "$probe/measure.py" sparse --gb "$gb"
done
for mode in small efu small-long efu-long
do
  python "$probe/measure.py" "$mode" --files 50000 --repeat-plan
done
for count in 100000 1000000
do
  python "$probe/measure.py" efu --files "$count" --repeat-plan
done
python "$probe/paths.py" 22 200
for depth in 32 64 128 256 512 1050
do
  python "$probe/paths.py" "$depth" 1
done
for codec in none zstd gzip gzip none zstd zstd gzip none
do
  python "$probe/transfer.py" "$codec"
done
for mode in efu-small efu-small-long small-long efu-small-long efu-small small small efu-small efu-small-long small-long
do
  python "$probe/measure.py" "$mode" --files 50000 --repeat-plan
done
```

[Inventory](runs.jsonl) uses elapsed and CPU seconds per Application call. Phases are offsets of the first progress event of that name. Workspace allocation sums reported file blocks × 512 bytes, including active journals within that directory. The 50 ms sampling interval can miss transients. Directory allocation, other filesystems, provider database, external temporary work and existing export are outside the sample. SQLite size is the file length. Peak RSS is the process high-water mark so far, including setup. The sample thread adds overhead. Sparse runs use 90 small, nine medium and one large remainder per hundred files. Replanning repeats the identical policy once. Real source reads depend on the selected mode.

[Paths](paths.jsonl) covers one unprivileged refusal and link exclusion per tree and measures Python calls, never device commands. [Transfers](transfer.jsonl) use ordinary directories, a disposable test approval helper, ordinary application preflights and an explicitly isolated restoration with no personal data. Directory renaming is not hot removal. The hash control runs after transfer. Earlier pilots outside these files do not enter the tables.

## Focused baseline test selection

Use the same Python, Node and test dependencies as the project. The separate job repetition used twenty instances of test_jobs.JobTests.test_queued_intent_survives_new_application_and_keeps_id in a single unittest suite.

```bash
PYTHONPATH="$PWD:$PWD/tests" python -m unittest -v test_core.InventoryTests test_core.PlanningTests test_planning_v2 test_scan_frontier_v24 test_scan_progress_v24 test_workshop_io test_operation_explanation_v242 test_operation_details_http_v242 test_intent_files_v25 test_operation_contract_v24 test_windows_paths test_linux_tape test_tape_transport test_ltfs_copy test_ltfs_lifecycle_v24 test_ltfs_publication test_transport_reader test_settings_v23 test_recovery_v2 test_jobs test_job_liveness_v24 test_job_exit_v24 test_job_status_v24 test_practical_workflow_v243
npm run check:syntax
npm test
```

Full qualification and physical pilots remain separate. Do not treat these controls as successful hardware runs.
