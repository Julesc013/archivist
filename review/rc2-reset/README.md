# RC2 field study

[Decision and execution order](../../docs/plans/2.5/rc2-reset.md) · [Measured RC1 behaviour](../../docs/validation/rc1-field-replay.md) · [Prior live RC1 gallery](../rc2-workshop/manifest.json)

**Design.** Download [concept.html](concept.html) and open it locally. Try *RC1 grouping*, then *Combine small groups*. Change sizes or move a group and undo. Try *First use*, *Scan problem* and *Protected USB offline*. The four-group calculator and simulated tasks are a design review, without a workspace, reader, backend or access to disks. They are excluded from application distributions.

![Proposed plan with two payloads and an explanation of the tiny groups](preview.png)

**Reproduction.** Run the two readouts from the checkout of the application you want to examine. Use an ordinary unprivileged Linux account on disposable independent storage. Set TMPDIR to an existing, trusted, local temporary directory. Do not point it at the original, removable media or tape. The optional transfer writes about 1.5 GB plus temporary and control files. The optional sparse case requires a sparse-capable filesystem and creates a logical 1 TB test file. Do not use it on storage that allocates, syncs, snapshots or backs up logical contents automatically. Neither tool accepts a source device.

To examine the original candidate, keep the scripts on dev and run from a separate clean checkout of 7a26163d. For example, from the repository root with an unused sibling filename and the above environment already prepared:

```sh
git worktree add --detach ../archivist-rc1-study 7a26163d50967ac00067fdb54a3f9df130be522d
study="$PWD/review/rc2-reset"
cd ../archivist-rc1-study
python3 "$study/field_probe.py" --transfer --sparse
python3 "$study/layout_probe.py"
```

The first script uses repository test helpers and generated files. It reports individual overflows, checks sample counts and byte totals before the optional transfer and compares output paths and hashes afterwards. It uses a manual revision for RC1. The second needs developer Playwright with Chromium installed, or an explicit CHROMIUM_PATH. It follows RC1 selectors and prints paired CSS geometry. Review outputs including errors. A zero command exit does not declare RC1 acceptable. Neither probe substitutes for release tests.
