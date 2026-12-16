# Archivist TODO and acceptance backlog

**Next decision · [3.0 RC1 review](docs/plans/3.0/rc1/README.md)**

1. Collect operator feedback on the [workbench, command reference, architecture and format laboratory](review/rc1-design/README.md). Record amendments and profile scope before implementation.
2. After approval, follow the [first development sequence](docs/plans/3.0/rc1/Delivery.md#first-development-sequence). Establish the long-path and repeated-plan controls, then prove a mixed PAX and ZIP recovery before changing the default writer.
3. Recheck the incomplete incoming macOS corpus job and full native handoff evidence. Keep every applicable acceptance case below. No release decision has been made.

[3.0 implementation agreement · 16 December 2026](docs/plans/3.0/Workshop-Implementation.md)

## Work next

**16 December 2026 · 3.0 development.** See the [first changes and field evidence](docs/validation/workshop-development.md),
[decision](docs/plans/3.0/Workshop-Decision.md) and [qualification programme](docs/plans/3.0/Qualification-Programme.md).
The ordinary Linux route now exercises scan, automatic packing, reviewed staging, copy with readback and independent recovery. This is an implementation checkpoint. Keep promotion on hold.

1. **P0 — Account for every accessible object.** Reproduce the reported crash from the actual log or a sanitised fixture. Distinguish a valid time outside the schema from a damaged record. Preserve wide timestamps without losing change detection. The 4,405-byte fixture still loses access to the final leaf. Prove bounded traversal, hashing, opening and restoration independently before calling this fixed. Exercise interrupted scans, low space and recovery of the control database.
2. **P0 — Qualify the actual platforms.** Capture matched Windows and Linux filesystem results on NTFS, exFAT and FAT32. Include a real deep Windows tree, reparse points and cold and warm Everything. Reproduce the macOS restart failure. Exercise native folder selection on each desktop, launch from extracted packages, and test clipboard and shell equivalence for each supported operation.
3. **P1 — Finish the interface replacement.** Move the remaining settings, jobs, expert media and recovery actions into the same review path. Audit every persistent operation against the [operation inventory](docs/plans/3.0/operation-surfaces.csv). Verify keyboard, touch, zoom, desktop screen readers and a first-time operator. Synchronise storage selection by identity across pages and measure render cost under large inventories.
4. **P1 — Bound the cost of repeated work.** Profile import, aggregation, consolidation, coverage hashing and repeat planning on one quiet host. Recheck one million entries and larger shapes after each change. Use actual growth and reserves for admission. Extend grouping oracles to published exception reasons, cancellation, undo and allocation invalidation. Measure last source I/O, sustained rate and recovery after a stalled reader on independent media.
5. **P1 — Design optional comparisons.** Record written, verified, partial and unknown independently before allowing deferred readback. Make comparison a shared operation from Recover. Prove restart, corruption and source-free recovery. Unverified media cannot authorize reclaim. Retain the checked reader as the reference throughout.
6. **P1 — Rehearse real media.** Qualify actual mounted and sequential paths independently, including reload, interruption and the intended tape/cartridge combination. Review the exact artifacts and evidence before considering any prerelease. There is no release instruction in this plan.

Keep [validation](docs/validation/README.md), [2.4.2 history](docs/validation/2.4.2-development.md)
and the [2.4 acceptance map](docs/validation/2.4-acceptance.md). Historical IDs keep their scope.
Implemented means code and a regression are present. Gates require exact-source evidence.
Open work carries no completion claim. P0 concerns correctness or release integrity,
P1 qualification and operator correctness, and P2 extensions.

## 2.5 candidate acceptance

The canonical [2.x backlog](docs/plans/2.4/compatible-2x-backlog.csv),
[portable control spec](docs/specs/24-portable-handoff.md) and
[candidate evidence ledger](docs/validation/2.5.0-rc.1-development.md) distinguish
implemented, locally exercised, awaiting native CI and physically unperformed
work. [RC1](https://github.com/Julesc013/archivist/releases/tag/v2.5.0-rc.1) was published from `7a26163d` after [run 144](https://github.com/Julesc013/archivist/actions/runs/49184278983). Keep 2.4.4 stable.

**Hold promotion.** Carry the [RC2 reset](docs/plans/2.5/rc2-reset.md)
and [35 open checks](docs/plans/2.5/rc2-acceptance.csv) into the new sequence.
Keep the [field replay](docs/validation/rc1-field-replay.md), [grouping cases](docs/plans/2.5/rc2-packing.md),
[workflow](docs/plans/2.5/rc2-workflow.md) and [physical rehearsal](docs/plans/2.5/rc2-workshop.md).
A compatible RC2 remains a contingency.

## Compatible 2.x scope and history

The [2.x delivery plan](docs/plans/2.4/compatible-2x-delivery-plan.md),
[24-package status ledger](docs/plans/2.4/compatible-2x-backlog.csv) and
[69-parent disposition](docs/plans/2.4/compatible-2x-trace.csv) keep separate
the compatible outcomes and the full redesign. No implementation status changes here.

| Packages | Delivery | Required outcome |
|---|---|---|
| 2X-01–2X-07, 2X-23 | 2.4.3 | Current compatibility, meaningful qualification oracle, complete recovery/copy flow, interruption correctness, usable UI/CLI, measured baseline and exact-source release |
| 2X-08, 2X-09 | Claim-gated pilots | Actual Windows client and physical tape evidence; unavailable remains NOT_PERFORMED |
| 2X-10–2X-17 | 2.5.0 | Bounded operation files, complete portable export, protection before workspace bootstrap, receiving-host reconciliation, runbook/manual-copy/tape steps and complete cross-host acceptance |
| 2X-18, 2X-24 | Continuing 2.x | Field findings, durable session handoff, retained independent recovery and revised 3.0 assumptions |
| 2X-19–2X-22 | Later compatible minor | Offline member catalogue/selected recovery, partial acquisition, loose-file export and one-drive spool/media-turn workflow |

The [full plan](docs/plans/2.4/compatible-2x-delivery-plan.md) defines acceptance,
command proposals, scope exclusions, evidence limits and commit order. Existing
AP20, workspaces, commands, runtime floors and supported features remain protected.
Maintain future 3.0 architecture/format decisions separately; do not close a parent
redesign task because its smaller 2.x outcome ships.

## 2.4.4 first-use usability

The [2.4.4 acceptance plan](docs/plans/2.4/usability-2.4.4.md) responds to the actual unreadable startup screen reported on Debian/Xfce/Firefox. The [development ledger](docs/validation/2.4.4-development.md) distinguishes observed local checks, release-gated native browser evidence and unperformed hardware pilots.

- UX244-01–03: theme consistency, bounded layouts, visible startup review and permission controls; actual rendered contrast, not palette-token assertions alone.
- UX244-04–05: actionable workflow, retained staged artifacts, visible readback/recovery outcomes, concise interactive reviews and progress.
- UX244-06–07: GitHub notes/assets presentation and exact-source release admission including new Linux native/fallback and Windows/macOS first-use evidence.

Implementation does not close the 2.5.0 operation-file/portable-handoff work or the actual workshop hardware/client pilots.

## 2.4.2 operation transparency and hardening

The [accepted implementation plan](docs/plans/2.4/operation-transparency-2.4.2.md)
and [development ledger](docs/validation/2.4.2-development.md) govern this patch.
Implementation and exact-source qualification are recorded separately.
Implemented rows have code and focused regressions; the required software
gates passed on the [published v2.4.2 source](docs/validation/v2.4.2.md). Their
acceptance criteria remain required for later releases. Conditional host/hardware
rows remain NOT_PERFORMED and block only their associated support claim.

| Requirement | Priority and state | Acceptance requirement |
|---|---|---|
| N242-001 Helper command correctness | P1 required — Implemented; exact-source gate | Trusted new and historical helper fixtures execute emitted verify/restore argv; scratch and profile flags match capabilities; unknown interfaces are not assumed |
| N242-002 Complete operation inventory | P1 required — Implemented; exact-source gate | Every registered action, GUI action and bootstrap/service/reader surface has an explanation or explicit internal mapping; CI fails when an unclassified action appears |
| N242-003 One resolved intent | P0 — Implemented; exact-source gate | Equivalent CLI/GUI/HTTP/job inputs yield equal canonical arguments, full selection closure, defaults and continuation recipe |
| N242-004 Explicit effects | P0 — Implemented; exact-source gate | All source/control/scratch/output/metadata/cleanup/device effects appear in the contract; unknown effects cannot default to safe/read-only |
| N242-005 Passive description | P0 — Implemented; exact-source gate | Describing/copying does not initialize workspaces, open devices, start tools/probes/jobs or grant authority; any control read is declared |
| N242-006 Correct native/internal representation | P0 — Implemented; exact-source gate | Actual subprocess seams are covered; internal work is labelled; native descriptor templates are not called standalone runnable commands |
| N242-007 Frozen copied meaning | P0 — Implemented; exact-source gate | Every material effective value is explicit or bound to a supported frozen receipt; later default/cwd changes cannot silently change the represented intent |
| N242-008 Shell correctness | P0 — Implemented; exact-source gate | Qualified shell echo fixtures receive the exact intended argv for accepted inputs; unsupported/deceptive forms are safely refused or JSON-only |
| N242-009 Approval unchanged | P0 — Implemented; exact-source gate | Copy/export/description creates no token or grant; no automatic `--yes`, privilege elevation, force remount or device guessing |
| N242-010 Staleness enforced | P0 — Implemented; exact-source gate | Input/settings/selection/workspace/device/tool changes invalidate material review; delayed UI responses cannot re-enable stale execution; backend rechecks remain |
| N242-011 Safe sharing | P0 — Implemented; exact-source gate | Bounded default-redacted output contains no credentials/tokens/source contents/unapproved paths; anonymous target relationships remain reviewable |
| N242-012 Accessible details | P1 required — Implemented; exact-source gate | Keyboard, Escape/focus return, copy failure, fallback modal, zoom/narrow and long-error fixtures work; Copy never submits |
| N242-013 Consistent UI hierarchy | P1 required — Implemented; exact-source gate | Primary/secondary/danger actions, form alignment, compact job/empty states and selected-item detail preserve all existing workflows |
| N242-014 Protection granularity | P0 — Implemented; exact-source gate | UI distinguishes path, volume and independent OS/device protection; no whole-medium claim without an implemented explicit policy and native evidence |
| N242-015 Strict source-media policy | P0 conditional claim — Implemented; exact-source gate | Known protected-volume/backing overlaps refuse; required unknown separation refuses; no implicit policy downgrade; historical-workspace transition is explicit |
| N242-016 Protected data invariants | P0 — Implemented; exact-source gate | Adversarial source/target/alias/descriptor tests leave protected and unselected fixtures unchanged and prevent unauthorized creation/publication |
| N242-017 Failure and restart correctness | P0 — Implemented; exact-source gate | Fault schedules and process-exit tests retain primary error, valid ownership and truthful incomplete state; no automatic uncertain replay |
| N242-018 Generated state/parser coverage | P1 required — Implemented; exact-source gate | Bounded seeded state/grammar campaigns run with recorded corpus/seeds/results and regression retention; no claim of exhaustive coverage |
| N242-019 Critical guard mutations | P1 required — Implemented; exact-source gate | Every selected high-risk mutant is detected or investigated with an explicit resolution; no hidden surviving approval/source/readback mutation |
| N242-020 Actual execution evidence | P1 required — Implemented; exact-source gate | Planned, conditional, executed, skipped and uncertain steps stay distinct; outcome evidence links to the reviewed intent with bounded storage |
| N242-021 Exact native matrix | P1 required — Passed for v2.4.2; repeat for new source | Final source passes existing native Python, browser, filesystem, extension, packaging and evidence gates; previous-version results do not qualify it |
| N242-022 Cross-host preservation | P1 required — Implemented; exact-source gate | Selected Linux/Windows/macOS golden-corpus paths preserve bytes and declared metadata or report explicit policy loss/refusal; old helpers unchanged |
| N242-023 Windows client workflow | P1 conditional claim — NOT_PERFORMED; conditional claim | Actual named client/laptop report covers ordinary-user scan/plan/details/export with its OS/shell/filesystem versions; Server CI is not substituted |
| N242-024 Physical tape workflow | P1 conditional claim — NOT_PERFORMED; conditional claim | Actual named HBA/drive/cartridge and reload/readback evidence; independent-drive recovery only where performed; otherwise NOT_PERFORMED |
| N242-025 Performance and boundedness | P1 required — Implemented; exact-source gate | Explanation work is bounded by selected metadata, not source tree size; no surprise hashing/probing; existing scan/queue/evidence limits preserved |
| N242-026 Safe qualification harness | P0 — Implemented; exact-source gate | Explicit owned scratch/images, caps, no arbitrary device arguments, cleanup identity checks and reported leftover resources |
| N242-027 Compatibility | P0 — Implemented; exact-source gate | Python 3.8/SQLite floor and ES5/ES2017 contracts preserved; no undocumented archive/workspace/reader changes; new descriptor version negotiated |
| N242-028 Release truth | P0 — Passed for v2.4.2; repeat for new source | Changelog/tutorial/support matrix match implemented coverage and exact receipt; artifacts hash correctly; prior tags/artifacts remain untouched |

## 2.4.1 write-authority acceptance

The [accepted patch plan](docs/plans/2.4/write-protection-2.4.1.md) and
[write-authority contract](docs/specs/22-write-authority.md) define this work.
Implemented safeguards are distinct from observed native qualification. The
patch ledger retains interim failures and passing checks without promoting them
to exact-source release evidence. The [published v2.4.1 receipt](https://github.com/Julesc013/archivist/releases/download/v2.4.1/release-receipt.json)
records that release's completed software gates.

| ID | Priority | Implementation state | Acceptance requirement |
|---|---|---|---|
| N241-001 | P0 | Implemented; final native/UI gates required | No control workspace, lock or job-journal writes before explicit workspace approval; path edits/identity replacement invalidate stale reviews; CLI, GUI and direct API agree. |
| N241-002 | P0 | Implemented; final native gates required | Every application operation has temporary exact-path/role/object/storage-bound write authority; source/archive roots override grants; wrong kinds, links, unapproved siblings and stale descriptors refuse before mutation. Newly created roots are pinned and later calls require current review. |
| N241-003 | P0 | Implemented; final independent-reader gates required | Registration and all external exports/imports are reviewed; scratch is explicitly selected; immutable SQLite inspection creates no source sidecars and rejects observable live journals; current standalone restore/transport/capture helpers require output consent. |
| N241-004 | P0 | Implemented software guards; physical hardware NOT_PERFORMED | Linux inspection/capture uses read-only descriptors with no writable fallback; payload/filemark writes require a write session. Named SAS/FC HBA, drive, driver and cartridge qualification remains separate. |
| N241-005 | P0 gate | Published; see exact receipt | Exact 2.4.1 native OS/Python matrix, four browser paths with workspace workflow and 33 images, extensions, filesystems, scaling, distributions and release-evidence rehearsal all pass. No earlier-version report closes this gate. |

The application cannot establish universal OS/hardware read-only protection.
Independent source mounts/write blockers and cartridge write protection remain
operator responsibilities when physical media must remain unchanged. Additional
native host/driver/hardware claims require their own evidence.

## 2.4 implementation and qualification

The [2.4 review and implementation plan](docs/plans/2.4/archivist-2.4-review-and-plan.md)
records the 3 December 2026 review of released 2.3.0. Its
[focused evidence](docs/plans/2.4/evidence/README.md) includes confirmed software
defects, deliberately modeled failure conditions and separately labeled code observations.
The [development ledger](docs/validation/2.4-development.md) records implemented
checkpoints and failed/pending native gates. An implemented item still requires
exact-source release qualification. Historical 2.3 results do not close new gates.

| ID | Priority | Implementation state | Acceptance requirement |
|---|---|---|---|
| N24-001 | P0 | Implemented; exact-source native gate required | Ordinary and standalone restore reread destination bytes before success/publication; mutation/truncation/identity/cancel controls pass. Read back before restrictive final modes or through retained readable handles; mode-000 files/directories remain restorable. |
| N24-002 | P1 | Implemented; tightened by N241-001/002 | Every approval-requiring direct/queued/GUI action uses the same current reviewed-approval contract; transport retry never gains uncertain native-write replay. Ordinary scans/settings use the separately approved control workspace and gain no source-media write authority. |
| N24-003 | P1 | Implemented | Foreground job failure/cancel/wait has explicit documented exit/result semantics; enqueue-only acceptance stays distinguishable. |
| N24-004 | P1 | Implemented | Workspace/scratch/staging/restore/replica roles checked before side effects; safe wrong-kind empty-registration repair. |
| N24-005 | P1 | Implemented; native pool evidence required | Collection readiness budgets expanded output and session state; APFS/ZFS/shared pool quotas/reservations cannot be double-counted. |
| N24-006 | P0 | Implemented; native lifecycle gate required | Named LTFS evidence levels; default/minimum reclaim eligibility requires confirmed index finalization, observed remount/reload and fresh full readback, alongside the explicit copy-count policy. |
| N24-007 | P1 | Implemented; native liveness gate required | Hash byte progress, distinct coordinator/worker/counter liveness, bounded status reads, request deadlines and independent durable stop acceptance. |
| N24-008 | P1 | Implemented; actual browser gate required | Keyed Jobs rendering, active/awaited jobs independent of history pagination, and real-browser keyboard/focus/zoom/reconnect/accessibility tests. |
| N24-009 | P1 | Implemented; versioned role and operation contracts | Versioned capability and operation descriptors with truthful unknowns, role-specific reasons and identical CLI/GUI option semantics. |
| N24-010 | P1 | Native fixtures implemented; release evidence determines qualified cells | Native APFS four variants and HFS+/HFSX cells; original HFS separately scoped; fixture availability is reported honestly. |
| N24-011 | P1 | Implemented; capture, native/portable/discard recovery and names | Target-aware names plus explicit Apple/Windows/Linux metadata profiles; streamed forks/ADS, loss mapping and standalone decoding tests. |
| N24-012 | P1 | Linux/Windows cells implemented; additional Linux availability explicit | Additional native FS/driver cells with exact host/version records; AIX/Solaris/Storage Scale/BSD remain separate specialist gates. |
| N24-013 | P1 | Implemented; exact-source batch and browser gates required | Immutable durable batch replication manifests, per-target readback, partial success and resume without duplicate logical work. |
| N24-014 | P1 | Implemented; external/offline catalogue and byte-preserving migration | Fresh-workspace external catalogue/adoption and migration lineage; byte-preserving copy distinguished from transformation. |
| N24-015 | P2 | Deferred optional extension; sequential execution delivered | Optional bounded local concurrency with per-medium/resource locks and shared capacity; sequential mode fully works first. |
| N24-016 | P1 | Implemented; bounded frontier and repeated physical-scan gates | Physical-scan and topology benchmarks; bounded traversal/query/event memory; no unsupported whole-system speed claims. |
| N24-017 | P1 | Implemented; settings, diagnostics, selections, fleet/history controls | Readable reviews/settings/error recovery and bounded redacted diagnostics; per-job overrides and large frozen selections; documented CLI/GUI operation parity. |
| N24-018 | P0 | Implemented regression/fault/parser corpus; exact-source suite required | Failure injection, parser fuzz/property tests, adversarial transitions and cross-interface contracts cover new and repaired paths. |
| N24-019 | P1 | Implemented gates/tutorial; unsigned provenance policy explicit | Reproducible release artifacts, clean-room readers, signed provenance decision, complete tutorial and operator acceptance evidence. |
| N24-020 | P1 gate | Hardware gate; NOT_PERFORMED | Named physical drive/media/controller tests where claimed; simulation and unavailable hardware stay separately labeled. |
| N24-021 | P1 | Implemented; native and browser reconnect gates required | Reviewed rollback/rebase protocol for pending staging reconnect after another changed-identity remount; preserve all prior evidence. |
| N24-022 | P2 | Offline catalogue and manual reverify implemented; scheduled scrub deferred | Offline archive/media catalogue and explicit scrub/reverify/repair-copy workflows with missing-media and stale-evidence reports. |
| N24-023 | P1 | Implemented; verified bounded progress export/compaction | Bounded event/history/temp growth and recoverable evidence export/compaction; never silently purge authoritative receipts or active state. |
| N24-024 | P2 | Deferred conditional snapshot-creation extension | Qualified APFS/VSS or other snapshot-source adapters with ownership, privilege, nested-volume and application-consistency limits. |
| N24-025 | P2 gate | Deferred conditional LTFS sealed-staging contract | Dedicated sequential LTFS sealed-staging contract: bounded disk spool, complete-group append, local mutable state, index finalization, uncertain-tail reconciliation, independent recovery and explicit unsupported-host results. |

Specialist host/media cells and P2 extensions require their own fixtures and
acceptance before any support claim. The plan defines core and conditional scope.

## 2.3 implementation and acceptance

These entries reconcile the accepted [development plan](docs/plans/2.3/archivist-2.3-development-plan.md)
with the current implementation. Native gates qualify their exact source commit;
physical and environmental boundaries below remain open.

| Area | State in 2.3 | Acceptance and boundary |
|---|---|---|
| Settings/acquisition | Implemented | Typed atomic defaults/revisions; filesystem default; explicit Everything readiness/coverage policy; rescan and immutable comparison |
| Workspace/identity | Implemented | Verified schema-1/2 backup and atomic schema-3 migration; stable medium and attachment history; import revokes execution authority |
| Durable execution | Implemented | Persist-before-accept jobs/attempts/progress; stop journal independent of long database transaction; restart reconciliation and explicit retry |
| Staging pools | Implemented | Frozen reservations; all partial sets; shared filesystem capacity; sealed recipe checks; scoped state updates; offline locations explicit |
| Generation/history | Implemented | Immutable accepted catalogue/receipt anchors survive later failed attempts; replica history uses indexed relationships |
| Collection recovery | Implemented | Owned initialization, separately attached inputs, exact selected coverage and no-replace final publication; real process-death regressions |
| Retention | Implemented, explicit only | Whole-set quarantine/undo/reclaim; operator-selected minimum-copy policy; fresh exact replicas on distinct observed domains; crash-journalled owned deletion |
| Media/transport | Implemented within bounds | Explicit media/recording/drive capability profiles; complete-group images and independent reader; experimental Linux native adapter; no physical qualification claim |
| CLI/GUI parity | Implemented; native browser gate | Shared services; Settings/Jobs/pools/restore/transport/retention controls; native controls default off; narrow layout and focus checks |
| Efficiency | Implemented; reproducible benchmark | Equivalent indexed join ordering removes temporary sorts without extra indexes; bounded evidence and exact output checks; no tape throughput claim |
| Release/tutorial | Mandatory gate | Exact-source native matrix, all browser workflows and 23 hash-bound screenshots per browser path; offline tutorial sealed into receipt/checksums |
| Parallel devices/automatic eviction | Open extension | Local coordinator serializes work; retention requires explicit review; no implicit scheduling or cleanup |
| Hardware, robotics, segmentation, encryption | Open extension | Named stack qualification, independent readers and additional contracts required; see scope below |

## Implemented foundation

| ID | Priority | Status | Acceptance represented in the tree |
|---|---|---|---|
| AP-001 | P0 | Implemented | Preserve the verified V20 input identity, licence and original bytes |
| AP-003 | P0 | Implemented | Changed helper/README/catalogue seal refuses verify/copy/resume without resealing |
| AP-004 | P0 | Implemented | Publication-before-catalogue interruption reconciles one verified replica identity on retry |
| AP-005 | P0 | Implemented | Preflight and execution distinguish set/selection scope and validate receipt IDs/counts |
| AP-006 | P0 | Implemented | Correctly resealed TAR trailer/metadata contradictions fail at their intended checks |
| AP-007 | P0 | Implemented | Measured allocation/copy agree on payloads, sidecars, kit/headroom and file limits |
| AP-008 | P0 | Implemented | Public allocation consumes checked actual build sizes; corrupt available evidence cannot become an estimate |
| AP-009 | P0 | Implemented | A-only build tolerates offline B while output stays disjoint from all plan-source paths |
| AP-010 | P1 | Implemented | Root direct-file grouping respects its whole-group ceiling and hard maximum |
| AP-011 | P0 | Implemented | Media allocation includes required directory metadata, charges replication, and leaves non-fitting payload groups unallocated |
| AP-012 | P1 | Implemented | Off-page package settings, move targets, paging and stale selection state are tested |
| AP-013 | P1 | Implemented | Revisions retain lineage; diff/revert use shared operations without mutating history |
| AP-015 | P1 | Implemented | Overall/package/step progress are distinct; completion freezes timing and unknown totals are not percentages |
| AP-016 | P0 | Implemented | Flat physical source layout installs only the unique `archivist` namespace |
| AP-023 | P1 | Implemented | Finite path caches; AP-049 adds exact million-entry synthetic qualification without a whole-process memory guarantee |
| AP-024 | P1 | Implemented boundary | Retained staging is budgeted; explicit whole-set retirement/reclaim exists; automatic rolling eviction remains absent |
| AP-026 | P1 | Implemented | Escaped offline `ARCHIVE.html` is sealed and regenerated for selected replicas |
| AP-029 | P2 | Implemented | Replica listing/reconciliation and AP-042 verification-event history; present availability is checked separately |
| AP-031 | P0 | Implemented | Journalled kit updates recover known generations after process termination; unknown changes remain errors |
| AP-032 | P0 | Implemented | Portable release checks reject empty/incomplete/duplicate seals before executing a launcher |
| AP-034 | P0 | Implemented | Python/SQLite capability checks fail before workspace creation; older APIs retain safety semantics |
| AP-035 | P0 | Implemented | Windows inventory uses complete stat identity; macOS root aliases are narrowly normalized without accepting user links |
| AP-036 | P1 | Implemented | Browser bootstrap gives useful fallback diagnostics; full app targets ES2017 and optional native dialog support |
| AP-037 | P0 | Implemented | Blocked zstd encoding, metadata hashing and allocation honor cancellation; child processes are reaped |
| AP-038 | P1 | Implemented | Progress observer failures are isolated and visible rather than corrupting operation state |

## 2.2 workflow and safety work

Implementation and qualification remain separate. The current release receipt
must contain passing exact-source evidence; the entries below do not close a
physical hardware boundary.

| ID | Priority | Deliverable | Acceptance |
|---|---|---|---|
| AP-050 | P0 | Build output identity and global source separation | Replaced staging ancestor invalidates approval; all recorded source roots including offline/non-plan sources remain protected |
| AP-051 | P1 | Shared read-only filesystem inspection | Native mount/volume evidence, explicit ancestor-only/unknown state, known FAT maximum, no implicit device discovery or workspace creation |
| AP-052 | P0 | Output limits and early write-capability checks | Reject readonly/wrong-LTFS/oversized objects before payload I/O; owned exclusive-create/no-replace/flush/readback with safe cleanup; standalone reader uses same code |
| AP-053 | P1 | Six native filesystem workflows | Required image-backed FAT32/exFAT/NTFS/ext4/XFS/Btrfs report, all codecs, copy interruption/resume, readonly remount and source/workspace-independent recovery |
| AP-054 | P1 | Multi-source staging GUI and measured copy handoff | Explicit complete source selection, exact stored resume options, offline unrelated sources, one completed staged set, full allocation IDs and expected plan |
| AP-055 | P1 | Native media presets and bounded content hints | LTO-7 uses 6 TB native; signature hints/unknowns are advisory and never authorize predicted capacity savings |
| AP-056 | P0 | Primary failure and audit continuity | Worker failure survives failed rollback/journal/interruption-state persistence with secondary failure retained |
| AP-057 | P0 | Explicit staging reconnect | Read-only identity review, full available-package/parity readback, guarded recoverable marker/catalogue update, unchanged committed archive bytes, old approval invalidation |
| AP-058 | P1 | Native restore destinations | Restore onto each of the six filesystems with exact bytes/directories, observed timestamp/mode differences, and read-only refusal without creating output |

## Historical scope after 2.3

The N24 table above and the 2.4 acceptance map supersede this historical list
where the new release implements reconnect, selected native metadata or other
bounded features. Unqualified hardware and conditional extensions remain open.

- **Interrupted reconnect across another remount:** a pending staging reconnect
  journal remains bound to the reviewed target identity. Another changed-identity
  remount refuses with evidence retained; an explicit journal-rebase/rollback
  protocol needs its own acceptance work. New accepted generations are retained
  independently; a legacy workspace with no historical anchor cannot invent one.
- **Physical Dell/LTO-7 qualification:** exact model/HBA/driver/firmware/media,
  first pilot copy, finalization, unload/reload and independent readback. Requires
  the actual connected hardware; software fixtures cover a different boundary.
- **Additional preservation profiles:** ACLs, EFS/key custody, ownership, hard
  links, sparse extents and additional xattr namespaces remain outside existing
  profiles. Selected Apple forks/Windows ADS are already implemented as
  [native metadata profiles](docs/specs/18-native-metadata-streams.md), not a
  filesystem image or complete metadata capture. Wider scope needs its own
  reader/restore contract.
- **Other snapshot adapters:** VSS/APFS/LVM/ZFS and multi-volume application
  consistency. Btrfs's existing single-subvolume adapter does not imply these.
- **Additional tape scope:** whole-group transport and an experimental native
  writer/capture reader are implemented. Native kernel-emulator and physical
  qualification, intra-artifact spanning, append, robotics and encryption remain
  separate gates. No automatic erase or format is implemented.
- **Additional environments:** native desktop Windows 10/11, other OS/filesystem
  driver versions, NAS/network reconnection/locking and specific RAID/USB bridges.
- **Durability and accessibility:** controlled power-loss/fault-injection on
  named storage, actual tape throughput/retention checks, and assistive-technology
  operator studies. A passing ordinary write check cannot substitute for them.

## Release and support gates

| ID | Priority | Gate | Required evidence |
|---|---|---|---|
| AP-002 | P0 | Contract review | Specs, public examples, actual responses and test expectations agree for the release commit |
| AP-014 | P1 | Tool diagnostics | Distinguish presence, usable runtime, live Everything IPC/index and deliberately unavailable features |
| AP-017 | P0 | Independent recovery | Source/workspace absent; none/gzip/zstd where provided; exact restored contents and independent TAR oracle |
| AP-018 | P0 | Distribution | Complete portable seals, isolated wheel/sdist launch, static assets, installed helper identity and repeatable portable builds |
| AP-019 | P1 | Supported browsers | Actual engine versions; navigation, rendering, keyboard/focus, dialog fallback, reconnect and CSP enforcement |
| AP-020 | P1 | Windows support statement | Native launchers/filesystem/reparse/name cases; live Everything remains a separate integration exercise |
| AP-021 | P1 | macOS support statement | Native launchers, standard aliases and APFS name/case/metadata cases |
| AP-022 | P0 | Production LTFS claim | Identified hardware/driver/media, finalization, unload/reload and independently recorded readback |
| AP-025 | P1 | Operator usability | Observe complete tasks, including mistaken selection, failed preflight, cancellation, resume and recovery |
| AP-027 | P0 | Release publication | Exact commit/version, passing declared gates, artifact digests, complete source, current evidence and release notes |

Native fixes and simulated regressions do not close a native gate on their own.
The current validation record records rerun outcomes. Physical LTFS qualification
is excluded from the current production-support claim rather than marked complete.
A workflow file, skipped test or future test plan is not evidence of a successful run.

## Consolidated 2.1 implementation and designs

The implementation column describes code and regressions in this release. The
qualification column remains a separate assertion. Current-commit native results
must satisfy the release gate even when an earlier candidate passed.

| ID | Priority | 2.1 deliverable | Status and remaining boundary |
|---|---|---|---|
| AP-039 | P1 | Bounded plan/media JSON and offline HTML review, selection/command scope, no-replace export | Implemented; payloads are not read and truncation is explicit |
| AP-040 | P1 | Recovery kind/size/package/subtree filters and matched-versus-extracted review | Implemented; extraction remains exact whole-package selection |
| AP-033 | P1 | Typed page/measurement boundary records with strict checking | Implemented; mypy covers `source/contracts.py`, not the whole historical tree |
| AP-028 | P2 | Verified compression history informs future advisory estimates | Implemented; codec/level/profile/data basis and uncertainty remain visible; capacity fallback conservative |
| AP-041 | P2 | Recorded-hash content duplicate report | Implemented; missing hash coverage explicit, membership untouched |
| AP-042 | P1 | Separate replica readback/remount/independent verification events | Implemented; marker identity and evidence retained; operator context is not hardware proof |
| AP-043 | P2 | Bounded optional device observations | Implemented; no TapeAlert reads, mode changes, self-tests or inferred reliability; physical devices unqualified |
| AP-044 | P2 | Owned Linux Btrfs read-only subvolume snapshots | Implemented; native snapshot/identity/cleanup gate required for every publication; no nested subvolumes or cross-root atomicity |
| AP-045 | P2 | Opt-in bounded POSIX `user.*` xattrs, source-change checks and independent restore | Implemented; native GNU TAR oracle is part of applicable platform tests; ACLs/ADS/other namespaces are outside this profile; selected ADS has its separate native profile |
| AP-046 | P2 | PAR2 sidecars, measured capacity and corrupt-copy repair exercises | Implemented; requires external `par2`; repair is explicit on a disposable copy |
| AP-030 | P2 | Extension feature negotiation, safety and failure contracts | Implemented in specs 02–08; required features fail closed |
| AP-047 | P2 | Raw-tape/spanning/library state and recovery design | Spec 09 now has whole-group transport/readers and an experimental Linux device adapter; intra-artifact spanning and robotics remain unimplemented |
| AP-048 | P2 | Encryption format/custody/recovery design | Design completed in spec 10; no encryption or key-management operation is implemented |
| AP-049 | P1 | Exact million-entry EFU benchmark with frozen source, RSS/cache/phase/query evidence | Implemented; exact published-commit scaling gate required for every publication; physical million-file and tape throughput unmeasured |

## Publication checklist enforced by CI

- Run the full required workflow on the final commit: native OS/Python matrix,
  three browser engines plus fallback, syntax/lint/narrow typing, portable and
  Python package checks, Everything/Btrfs/LTFS/scaling extension jobs, the bounded adversarial campaign,
  and all cross-host corpus producers/consumers.
- Inspect failures and capability skips. A native integration report must identify
  the exact commit/product version and complete its owned-fixture cleanup.
- Run the read-only release-evidence rehearsal against actual same-run artifacts
  before publication. Re-run `prepare_release.py` in the authorized release job.
  It rejects absent,
  stale or incomplete extension evidence, mismatched distribution bytes and a
  missing current changelog entry before assembling assets.
- Require every current browser workflow, including first-workspace approval,
  and the complete current clean-source screenshot inventory and
  hashes on Chromium, its dialog fallback, Firefox and WebKit. Build the offline
  tutorial from that run and bind its bytes and input report in the receipt.
- Review final release notes and support statements against those reports.
  Main-branch publication remains gated; development evidence cannot qualify
  subsequently changed source.

These checks repeat for each exact source commit; prior candidate results cannot
qualify changed source. The published receipt identifies the successful run for
its release. Physical LTFS qualification (AP-022), actual
drive-health observations, target-media throughput, broad assistive-technology
usability and untested historical hosts remain open support boundaries.

## Follow-up work after the consolidated release

These are additional scope or maintenance, not deferred versions of completed
2.1 deliverables. Each needs a concrete issue, compatibility decision and test
plan before an implementation claim.

- Reproduce and repair reported correctness, cancellation, platform or UI faults
  in 2.4.x; rerun the affected native and independent-recovery gates.
- Extend checked boundary types only where they clarify an actual interface.
- Qualify additional snapshot adapters (VSS/APFS/LVM/ZFS) separately, including
  privilege, ownership, nested storage and consistency semantics.
- Define additional preservation profiles for ACLs, ownership, EFS and other
  unsupported metadata using explicit required features; do not silently widen
  the baseline or claim full native fidelity from the selected ADS/fork profiles.
- Execute the physical LTFS worksheet on named drives, drivers and cartridges,
  then retain reload/independent-drive readback evidence before changing status.
- Extend the experimental native tape adapter only with named native/physical
  evidence. Add spanning, libraries and encryption under their own independent
  reader, hardware and key-custody gates.

## Definition of done

A correctness change needs a reproducer for the original failure, the shared
operation fix, a meaningful regression and an explicit boundary. Qualification
needs observed versions, commands, outcomes and retained evidence. Do not weaken
checks, erase meaningful skips, treat fixtures as physical devices, or label an
estimate as measured to close a ticket. Stable issue IDs survive rescheduling.
