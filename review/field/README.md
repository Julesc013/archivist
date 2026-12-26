# Field regression probes

[Original field replay](../../docs/validation/rc1-field-replay.md) · [Active cases](../../docs/plans/3.0/field-cases.csv)

**Reproduction.** Run the two readouts from the checkout of the application you want to examine. Use an ordinary unprivileged Linux account on disposable independent storage. Set TMPDIR to an existing, trusted, local temporary directory. Do not point it at the original, removable media or tape. The optional transfer writes about 1.5 GB plus temporary and control files. The optional sparse case requires a sparse-capable filesystem and creates a logical 1 TB test file. Do not use it on storage that allocates, syncs, snapshots or backs up logical contents automatically. Neither tool accepts a source device.

To examine the original candidate, keep the scripts on dev and run from a separate clean checkout of 7a26163d. For example, from the repository root with an unused sibling filename and the above environment already prepared:

```sh
git worktree add --detach ../archivist-rc1-study 7a26163d50967ac00067fdb54a3f9df130be522d
study="$PWD/review/field"
cd ../archivist-rc1-study
python3 "$study/field_probe.py" --transfer --sparse
python3 "$study/layout_probe.py"
```

The first script uses repository test helpers and generated files. It reports individual overflows, checks sample counts and byte totals before the optional transfer and compares output paths and hashes afterwards. It uses a manual revision for RC1. The second needs developer Playwright with Chromium installed, or an explicit CHROMIUM_PATH. It follows RC1 selectors and prints paired CSS geometry. Review outputs including errors. A zero command exit does not declare RC1 acceptable. Neither probe substitutes for release tests.

## Current software qualification

On a clean development checkout with the same Linux scratch prerequisites, run

`python3 review/field/field_probe.py --sparse --transfer --evidence field.json`

Use a new output filename for each run. The driver follows that checkout's
review rules. Evidence requires the current scan review, the ten size,
time and identity cases, two automatically grouped data packages, a
directory package and a verified independent restore of all 372 files.
The terabyte case measures sparse metadata only. The transfer checks
479,320,088 logical bytes in a different generated tree. Failing to
reproduce a laptop crash here cannot explain a particular source disk.
