# Rehearse the 3.0 workshop changes

16 December 2026 · [Interpretation and limits](../../docs/validation/workshop-development.md) · [Control procedure](../acquisition-study/README.md)

These are development measurements with generated content. Use an unprivileged Linux account, normal Python assertions, a trusted private checkout on local ext4 with at least 5 GB free, 15,000 spare inodes, a separate private temporary area with 2.5 GB available, and a sparse-capable host. The probes create and remove disposable fixtures only. Never point the checkout parent, temporary area or a synchronization service at a suspect disk. Sparse files have up to 10 TB apparent size. Do not materialize or back them up. Run from the root of a clean checkout. Keep the output in a fresh location outside the repository. Use the matching application revision below for comparisons.

## Provenance

The original scripts wrote the checkout commit at run time. The GitHub commits have the same tracked trees as the corresponding local commits, with different commit metadata. These source-tree identifiers allow comparison via `git rev-parse HEAD:source`. Probe revisions and source revisions are independent. The links point to the GitHub commits.

| Use | Checkout prefix | GitHub commit | Git source tree |
| --- | --- | --- | --- |
| Original control | f5d63067 | [f5d63067](https://github.com/Julesc013/archivist/commit/f5d630679d4ac63edbd7ebcc6efdf02536c1abae) | `900429edf5e7629a8754c3e15263aed32d26d172` |
| Automatic packing | 410df2e1 | [eae88ca2](https://github.com/Julesc013/archivist/commit/eae88ca27b033c764701284075b8bf434c587f05) | `92cf6366866caa38b1ccc7079e307efc499d8f69` |
| Directory handle | e3eb5d6 | [5756f4b2](https://github.com/Julesc013/archivist/commit/5756f4b281a2b1961f1d643285ef15c3d0d23693) | `24a82fba8870311d9180f154e744b25f6c98a977` |
| Handle and path work, sizes, imports and transfers | feeb913b | [7b827537](https://github.com/Julesc013/archivist/commit/7b8275372c418be9ea5d4f919be4737d7c792f6f) | `b9c7d48ff5598596db18c9734b48b7a076a44b39` |
| Plain TAR, recovery and depth recheck | 0eb7e2eb | [ec8e4e33](https://github.com/Julesc013/archivist/commit/ec8e4e333d7659872220bbd5a67ae2232cd502e7) | `a7a1aeb9eade8e7db0b4e7aba50de10b09f81b92` |
| Export and SQLite size experiment | 5f46d832 | [d03aff0c](https://github.com/Julesc013/archivist/commit/d03aff0cf1175a68d87b37383d0dc70ebcee60eb) | `a7a1aeb9eade8e7db0b4e7aba50de10b09f81b92` |
| Laptop form recheck | 80e649b | [26dc2fd3](https://github.com/Julesc013/archivist/commit/26dc2fd364e228f1feadd28bb0d59d34fd4930a6) | `0bb9e480fca3da57ccf256cabd4c19afa1f7552b` |

## Collect independent observations

The field fixture supplies a real future file time where the filesystem allows it, boundary stat values, a sparse 1 TB file, and a 372-file group. [Field events](field.jsonl) contain the script's single-line events only. The standalone reader's temporary permission review is excluded. Each runtime row starts a new invocation. The control's manual merge is deliberately labelled. A successful revised run must get the two data groups **without** that event. [Depth rows](depth.jsonl) add only a variant label. Use the directory-handle-only run as an intermediate comparison. Repeat the 1,050-level case three times for the control and full initial optimisation. Run the long path case separately. The depth fixture always includes a refused directory and an excluded link.

```sh
python3 review/rc2-reset/field_probe.py --sparse
python3 review/rc2-reset/field_probe.py --sparse --transfer
for d in 128 256 512 1050 1050 1050
do
    python3 review/acquisition-study/paths.py "$d" 1
done
python3 review/acquisition-study/paths.py 256 16
```

For the [measurements](acquisition.jsonl) and [transfers](transfer.jsonl), use the earlier probe versions at 7b827537. The directory and file counts, amount of data and observed membership are tested by the probes. Sparse inventory never hashes contents. EFU imports a generated list with no native indexing or device timing. The transfer fixture compares the content stream, stage, copy, verification, isolated reader and file hashes. Each codec had one run in this series. Work ran on a shared host alongside other tests. For a more controlled comparison run one task at a time and record host load and cache state.

```sh
for round in 1 2 3
do
    for gb in 500 1000 2000 5000 10000
    do
        python3 review/acquisition-study/measure.py sparse --gb "$gb"
    done
done
for codec in none gzip zstd
do
    python3 review/acquisition-study/transfer.py "$codec"
done
python3 review/acquisition-study/measure.py efu --files 1000000 --repeat-plan
```

[Storage](storage.jsonl) measures the sum of file lengths in the workspace and a compacted, isolated SQLite copy. The size comparison deliberately destroys time evidence in that disposable copy. It must never be used as a real workspace. The probe exercises the actual exports, decodes inventory gzip before recompression, and asserts identical bytes for each of six encodings of each input. Hashes identify the original decoded bytes within that run. Generated IDs, names and times can change results. This experiment does not install a new export format.

```sh
python3 review/workshop/storage.py
```

## Desktop workflow

Use the pinned Playwright requirements and an installed sandbox-capable Chromium. Use a new private output directory for every run. Omit the executable flag for Playwright's own installed Chromium.

```sh
python3 review/workshop/check.py --out ../workshop-images
python3 scripts/gui_usability.py --output ../workshop-first-use.json
python3 scripts/check_gui.py --help
```

The focused check uses a temporary workspace and real HTTP service. It holds one scan event for a screenshot, then releases it and verifies the observations. It checks the hidden idle progress, the collapsed form, four viewport widths, a blocked destination, recovery after a failed scan and the actual copied POSIX command in a new shell. Its only automatic approval is an isolated comparison on the generated source. The GUI command never supplies that approval. The separate first-use test drives staging, registration, copying, readback and recovery. The larger GUI suite also exercises fallback dialogs. Browser runs cannot confirm a desktop Tk window, a physical tap target, a different operating system, native Everything or a tape drive.

## Target-size correction

[1b476fec](https://github.com/Julesc013/archivist/commit/1b476fec2fd6b55b872704c80a1812499df4a7fd) has local prefix 86c9f6a and source tree `7bd8970c19c3b205eed4f74cf325443ce77f72bb`. The final field event block is a new recovery run on this revision. [The paired run](directory-groups.jsonl) holds 10,000 sibling directories and 10 TB logical size fixed while using one file per directory. Run the same [probe](directories.py) by absolute script path with the current working directory first at 7b827537, then at 1b476fec. It verifies the resulting paths independently through SQL, preserves every folder payload, enforces the hard budget and compares a repeat fingerprint. It deliberately reduces membership overhead and cannot replace a repeat million-row performance test.

The [additional run](target-recheck.jsonl) uses the ordinary 100 files per folder, 100 folders and a 500 GB generated EFU with two plans on 1b476fec.

```sh
python3 review/workshop/directories.py
python3 review/acquisition-study/measure.py efu --files 10000 --gb 500 --repeat-plan
```

[Hosted scale measurements](ci-scaling.jsonl) project the case, state, file/directory counts, logical bytes, elapsed operation seconds, package count, closed workspace lengths and three invariants from the ten JSON log rows in [job 152970257333](https://github.com/Julesc013/archivist/actions/runs/49663907355/job/152970257333) at 1b476fec. Use [the benchmark](../../scripts/benchmark_v2.py) in that checkout with `--million-only` and separately `--filesystem-only --repetitions 3` on the same Linux runner class. The synthetic million-row tree has 1,000 intact projects. The three filesystem experiments deliberately set the minimum to zero.

## Exhaustive small sibling sets

Run `python3 review/workshop/small_groups.py` from a checkout with normal assertions. To compare revisions use the same script by absolute path from each checkout root. [These rows](small-groups.jsonl) tag the result with the before and after source tree. The two application revisions are [1b476fec](https://github.com/Julesc013/archivist/commit/1b476fec2fd6b55b872704c80a1812499df4a7fd) and [ed54d5da](https://github.com/Julesc013/archivist/commit/ed54d5da01433a4687a562171a3d652d20dfc174). The probe calls the actual grouping kernel with short single-file units in memory. It independently checks cost, ownership, direct fits, input reversal and feasibility under reassignment. It enumerates all multisets of one to five items from the 15 declared sizes. One source, one parent, one encoding, no manual edits. The search never combines two healthy whole projects. See the application-level tests for real inventory and plan integration.

Run `python3 review/workshop/split_restore.py` on a disposable Linux host for the five-folder recovery case at one hundredth of the example sizes and limits. It uses real content, reviewed staging and destination operations, readback, renamed source, stage and workspace, and a separate invocation of the replica reader. The independent path and hash comparison runs against both the output and the relocated original.
