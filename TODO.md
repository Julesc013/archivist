# Archivist development queue

**Next delivery · 3.0 Beta 1** · [Roadmap](ROADMAP.md) · [Start here](docs/plans/3.0/Implementation.md) · [Proof required](docs/plans/3.0/Delivery.md)

The baseline still identifies as 2.5.0-rc.1. No checklist item below constitutes qualification. Work on dev in small tested commits. Update the affected contract, operator instructions and actual results with each change.

[20 December performance and recovery review](docs/validation/3.0-beta.1-scale-review.md) · [Proposed implementation order](docs/plans/3.0/ScaleReview.md). Resolve the Windows foreign-reader identity and stale-review failures and macOS first-use timeout from run 50505451514. The 65,000-level scan still blocks and leaves the final leaf unobserved.

**Open release blocker.** A [20,000,001-row case](docs/validation/3.0-beta.1-catalogue.md) made one READY package beyond the reader limit. Share the reader budget with planning, all edits and preflight. Prove a split or explicit refusal. In parallel resolve native regressions. Follow the [scale architecture and implementation order](docs/plans/3.0/ScaleArchitecture.md) for the catalogue and revisions. The measured alternatives remain experiments.

1. **Start the real desktop.** [Initial Linux launch slice and evidence](docs/validation/3.0-beta.1-development.md): extracted default opens without stdin; other paths remain pending. Chromium reached Sources and cancelled a reviewed scan without submitting it. Saved scans now share a live review across CLI, GUI and jobs. Native macOS extracted-launch tests are now wired into CI; verify the results and retain explicit Windows review until native ACL authority is qualified. Complete remaining G1 parity work.
2. **Share the operation path.** Bind CLI, desktop and jobs to one resolver. Account for [every existing operation](docs/plans/3.0/operation-surfaces.csv), including the 24 write actions outside the current shared approval table. Compare the exact pasted command with the GUI's reviewed request and outcome.
3. **Prove complete acquisition.** Reproduced the overlong-component failure; Linux metadata and hashed scans and bounded file opening now pass. Overlong PAX build and standalone verification now pass; complete independent filesystem restore, and reproduce the terabyte crash separately. Record gaps, bounded stop, workspace growth and time to last source access. Profile repeated planning in isolation. The actual million-empty-file fixture now passed on ext4; retain its timed and allocated-footprint record.
4. **Prove independent recovery.** The [ordinary foreign reader checkpoint](docs/validation/3.0-beta.1-development.md#20-december--ordinary-foreign-reader-and-data-only-restore) proves plain TAR/ZIP inspection and explicitly approved data-only selected/full restore. Complete name/metadata fidelity, wrappers and provider qualifications; integrate the reader through shared operations before enabling format writers. Build one mixed revision, interrupt and reconcile transfer, then restore on another host with the project, source and stage inaccessible. Retain the 88 MB residual and exact-cost regressions.
5. **Finish the former stable scope.** Complete format providers, archive conversion, multi-location operations, compare and restore, accessibility, packaging, recovery kit and user guidance. Require the [future-feature checks](docs/plans/3.0/Foundation.md) before finalising data contracts.
6. **Qualify the actual Beta 1 build.** Run the full host matrix, Windows Everything comparison, real large filesystems and physical media rehearsals. Validate the emitted prerelease name, channel, release receipt, portable and wheel versions and independent readback. Record missing evidence explicitly. Never publish from dev.
7. **Collect feedback by beta.** Give each issue a reproducer, owner, affected contract, planned beta, next check and result. Reopen earlier gates affected by changes. Follow the [cumulative sequence](ROADMAP.md#one-cumulative-beta-campaign).

## Traceability

- [35 field cases](docs/plans/3.0/field-cases.csv) and [workshop evidence sheet](docs/plans/3.0/workshop-record.csv)
- [69 work packages](docs/plans/3.0/scope.psv) and [312 earlier requirements](docs/plans/3.0/historical-routing.csv)
- [Current measurements and limits](docs/validation/workshop-development.md) and [2.4 acceptance map](docs/validation/2.4-acceptance.md)
- [Complete historical acceptance IDs and prior backlog](https://github.com/Julesc013/archivist/blob/631933f2593560d9dd2d6a22f6d059d360c9b2eb/TODO.md)
