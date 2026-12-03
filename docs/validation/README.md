# Archivist 2.3 qualification

For a published **v2.3.0**, the authoritative records are the
[release receipt](https://github.com/Julesc013/archivist/releases/download/v2.3.0/release-receipt.json),
[qualification evidence](https://github.com/Julesc013/archivist/releases/download/v2.3.0/qualification-evidence.zip),
[offline screenshot tutorial](https://github.com/Julesc013/archivist/releases/download/v2.3.0/archivist-2.3.0-tutorial.zip)
and `SHA256SUMS`. The receipt binds the exact source commit, successful workflow,
observed environments and distribution/tutorial digests. A configured gate,
passing local test group or earlier candidate cannot qualify changed source.

Historical qualification remains in [v2.2.0](v2.2.0.md), [v2.1.0](v2.1.0.md)
and [v2.0.0](v2.0.0.md). Those records describe their own releases. The
[2.3 implementation record](../development/2.3-progress.md) distinguishes recovered
remote code from the supplied conversation's unsaved development claims.

## Recovery and candidate findings

Development resumed from `4ae6f09fbe72713a0bb7d92072ed27f45f228c5d` on 3 December
2026. That recovered tree ran 579 local Linux cases: 570 passed and nine
platform/optional-tool skips. Native run
[46885955270](https://github.com/Julesc013/archivist/actions/runs/46885955270)
had failed: Windows exposed read-only-handle flushes and unclosed SQLite fixture
connections; macOS exposed native-device model and crash-injection fixtures using
the protected `/var` alias before canonicalization. The repairs use valid
descriptors and explicit lifetimes while retaining source/path identity guards.
The expanded Windows suite also needed a larger time budget; no checks were
removed to make it fit.

Run [47006250425](https://github.com/Julesc013/archivist/actions/runs/47006250425),
at `2149a08ce524683d8407dbdd11d30bfe80075abf`, exposed more precise fixture and
workflow failures. A macOS lock-replacement injector compared `/var` with
`/private/var` and never fired; the corrected fixture canonicalizes its target
and asserts one replacement. Windows intentionally denied reading a locked byte
through another handle, and its short temporary path differed textually from
the long spelling in a flush assertion. Tests now respect the lock lifetime and
compare the actual flushed directory identity. The real browser transport flow
also rejected legitimate source-derived names and PAR2 sidecar names; correcting
that requires bounded portable paths and matching extended-header byte accounting,
not a claim that the failed browser run passed.

Subsequent independent review produced concrete regressions and repairs:

- A reused staging set could claim a newly requested preservation recipe, and a
  subset retry could update an unselected reservation. Reuse now matches every
  sealed recipe and updates only the selected reservation IDs.
- A later build attempt could replace the only accepted catalogue anchor.
  Schema-3 generation/receipt history survives failed attempts, distinguishes
  exact accepted content from a strict newly published extension, and retains old
  valid helper bytes during an application upgrade.
- Collection initialization/publication needed explicit process-death recovery
  boundaries. Private session publication, final-parent flush retry, verified
  existing files and observed metadata now have focused crash regressions.
- Native blank-media detection needed to follow the tape driver's actual
  position/error contract. The adapter now checks exact empty logical position
  and known driver modes before writing; read-only review performs no movement.
- Image/capture planning needed all sidecars, repeated framing and shared output
  filesystem capacity. Native uncertain outcomes cannot use generic job replay.
- Lock acquisition/release needed ordinary-file, single-link and repeated
  descriptor/path/parent identity checks, with primary-error preservation.
- Retention review exposed queued relative-path dependencies and replacement
  windows around journal/rename/deletion boundaries. Regressions exercise these
  exact boundaries; the implementation refuses changed or foreign objects.

These findings are development history, not a substitute for the final complete
matrix. Capability skips keep their explicit reasons. The published receipt and
per-case reports establish the actual passing/skipped counts for each environment.

## Required exact-source gates

| Gate | Required evidence |
|---|---|
| Native application suite | Python 3.8 on Ubuntu 22.04; 3.9–3.14 on Ubuntu 24.04; 3.8–3.14 on Windows Server 2022; 3.8/3.12/3.14 on macOS 15 Intel; 3.12/3.14 on macOS 15 Apple silicon |
| Browser engines | Actual Chromium, Firefox, WebKit and Chromium dialog fallback, each with all 49 named completed checks plus the correct dialog check |
| New workflows | Typed Settings/Jobs/source comparison, multi-staging, collection continuation, mixed media, external registration, attachment history, image transport and safe native/retention refusal evidence |
| Screenshots/tutorial | All 23 original PNGs for every browser path, source commit/clean-tree provenance and exact hashes; Chromium HTML tutorial packaged and bound to its input report |
| Native filesystems | FAT32, exFAT, NTFS with actual driver, ext4, XFS and Btrfs on owned file-backed images; three codecs, source/staging/copy/restore, retry, read-only refusal/remount and independent recovery |
| Existing native extensions | Live Everything, kernel Btrfs snapshots, LTFS FUSE file backend with pinned upstream permission correction, exact million-entry EFU fixture |
| Distribution/code | Repeated identical portable builds, isolated ZIP/TAR.GZ and wheel/sdist launch/recovery, Python 3.8 build floor, Ruff, ES5/ES2017 syntax and narrowly scoped strict typing |
| Evidence rehearsal | Complete preparer against this run's actual named input artifacts before authorized main-branch publication; no stale candidate or rehearsal output substituted as input |

The screenshot tutorial can also be reproduced from an extracted successful
Chromium artifact:

```sh
python scripts/build_tutorial.py --input /path/to/browser-chromium/native \
  --output /path/to/new/archivist-2.3.0-tutorial.zip --source-commit EXACT_COMMIT
```

The output must be new. Missing/changed images, a dirty source, a different commit
or incomplete workflows fail before publication. These are actual captures of
the running application, not generated interface illustrations.

## Performance evidence

The [paired query experiment](2.3-query-performance.md) retains exact SQL, query
plans, typed output equality, database size, repetitions and environment in its
[JSON record](2.3-query-performance.json). It measures metadata query ordering
on its named development host. The exact-source million-entry CI report separately
measures import/planning, RSS, bounded cache/query behavior and cleanup. Neither
measures a physical million-file traversal, codec throughput or tape streaming.

## Physical and environmental boundaries

File-backed filesystem tests exercise actual drivers; they do not qualify a
controller, enclosure, cartridge or power-loss behavior. LTFS's FUSE file backend
does not qualify a physical tape. The native sequential adapter has software
device-model tests; **native kernel-emulator and physical device qualification
remain NOT_PERFORMED** in this development environment. Its experimental status
must remain visible in CLI, GUI, documentation and evidence.

The actual Dell drive/enclosure, HBA/cabling, host, firmware, driver/LTFS software
and cartridge need the [physical worksheet](../guides/ltfs-qualification.md),
including finalization, unload/reload and independent readback. Additional
Windows desktop versions, NAS locking/reconnection, other drivers/bridges,
controlled power loss, long-term retention and assistive-technology operator
studies require their own evidence. Distinct filesystem capacity domains do not
prove independent power, controllers, enclosures or sites.
