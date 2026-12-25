# Automatic resource use

In the 3.0 development build, leave size fields empty to use automatic
sizing. Run `python archivist.py --json doctor` to see this process's current
estimates under `resources`. An allowance is permission to grow on demand.
It does not reserve memory or guarantee that a job will finish.

## What to choose

| Work | Default behaviour | When to override |
| --- | --- | --- |
| Count a tree or check a few folders | A live summary keeps one rollup, a path queue and directory identities. It creates no editable inventory. | `--queue-bytes` changes how wide a tree can be held. Smaller display depth still requires observing every included file. |
| Plan a small backup | A saved scan can spill its directory queue to approved scratch. A private plan keeps the observation in memory. | Use `--ram-budget` for a private database and `--queue-bytes` for paths. Changing the storage lifetime requires a choice. |
| Edit while the originals are offline | Reuse the immutable observation. Revisions can share unchanged membership. | A checked AP2 save creates a new recovery base. Save after substantial edits to shorten future replay. |
| Build a large collection | Resolve grouping from recorded cost and file count. Allocate against actual media capacities, reserves, occupied bytes and file limits. | Set a smaller maximum for independent recovery or to accommodate a particular target. An individual oversized file needs a compatible destination. |
| Restore a few packages | Review selected entries, required directory metadata, paths and space. | Select by package or source. A catalogued whole package may still have to be read for verification. |
| Restore across many sets | Count logical and native output separately. The collection review accounts for verified existing output, allocation units and session data. | Keep the recovery session to resume interrupted work. Check the actual space and capabilities of each attached destination. |

## What changes while Archivist runs

The [resource policy](../../source/resources.py) samples available memory.
On Linux it also checks readable cgroup v2 ancestors and remaining address
space where available. Windows uses the available physical, commit and
virtual figures. macOS uses free and inactive pages. These are observations
of changing conditions. Child processes, codecs, the browser, mapped files,
other jobs and filesystem caches can consume memory separately.

Let `H` be measured remaining bytes and `W = floor(H / 2)`. When the host
provides no usable reading, `W` falls back to 16 MiB and the automatic
writer avoids making a full in-memory image. Unknown and exhausted memory
have different meanings.

| Decision | Calculation or evidence | Lifetime and cost |
| --- | --- | --- |
| Private SQLite allowance | Half of `W`, at least 1 MiB by default, rounded down to whole pages and checked against SQLite | Per database, including temporary indexes. A smaller explicit limit can be too small for even the schema. |
| Private path queue | One eighth of `W`, at least 1 KiB by default | Sampled before traversal. A private queue cannot silently write names to disk. |
| Cache estimate `C` | Smaller of `W / 16` and `sqrt(W × 16384)`, in whole bytes | A per-cache hint. Each automatic path cache also bounds entry count and checks pressure every 1,024 inserts. Container overhead is additional. |
| Saved scan queue | `C` with a 1 KiB minimum, unless explicitly set | Spill only to the approved workspace. Pop truncates the spool. Closing traversal releases it. |
| Sequential reads | Begin with at most 64 KiB. Grow after fast full blocks and shrink after slow ones. | Some paths use live memory hints. Standalone decoders retain their own request bounds. Device record sizes and format boundaries stay intact. |
| Measurement | Round `C` down to a power of two, with a 1 KiB minimum, or enter an override | Review exact regions before reading. A changed selection requires new approval. Check selected bytes against current memory before encoding. Codec working memory remains additional. |
| Save from RAM | Try serialization if the runtime supports it and two copies fit `W` | Use approved scratch if necessary. `--no-disk-scratch` forbids an uncompressed disk image. Output and history still use space. |
| Reopen and replay | Check both digests, load a new private database and check history links in both directions | Allow two simultaneous images plus working memory. The replay index uses eight bytes per change plus array overhead. File facts are disposable. |

Private sessions drop derived paths and request SQLite cache release on
return to idle. Closing or discarding the session closes its database.
An allocator can retain freed pages in the process. Lower live use need
not immediately reduce the operating system's peak or resident figure.

A failed save removes its own identifiable draft when safe. Keep older
verified saves, recovery sessions, reservations, history, damaged partials
and uncertain publications until reviewed. SQLite can reuse empty pages
inside a workspace. Shrinking the file can require another full copy and
a journal. There is no automatic purge of user data or history.

## What stays reproducible

The [planner](../../source/planning.py) reads the root totals of the chosen
observations without reading original contents. For estimated file archive
cost `B`, file count `N` and package framing `P = 10,240` bytes, it chooses
`G = max(1, floor(sqrt(min(N, floor(B / P)))))`. The preferred size is
`ceil(B / G) + P`, clamped to supplied bounds. Unless overridden, the
minimum goal is half of the target after subtracting framing, floored
at zero. The maximum defaults to the reader's per-object bound.

This heuristic balances grouping and the amount to reread. It does not
predict tape positioning, compression ratio or the fastest possible restore.
It can produce fewer or more than `G` groups. Each saved plan records actual
numbers. Speed, memory pressure and a different host do not rewrite the
plan or switch encoders. Explicit workspace and job values take precedence.

## Where automatic sizing ends

- Forecasts and folder summaries can total quantities beyond a signed
  64-bit integer. The desktop transports large integers as decimal strings.
  One AP2/10 observation still needs signed 64-bit logical and padded totals.
  The [SQLite file layout](https://www.sqlite.org/fileformat.html) also
  bounds each project by page size and page count. Available disk, runtime
  settings and free address space can impose smaller limits.
- A new helper advertises `large-plan-count-v1`. Larger partial plans can
  declare more than 100,000 packages without allocating missing rows. The
  local JSON catalogue must still fit 16 MiB. The standalone reader keeps
  the 256 TiB per-object check, decoder and path limits. Older helpers
  may need smaller independent sets. Preserve their matching recovery kits.
- A protected source, read-only mount, uncertain volume identity, unsupported
  preservation requirement or unavailable decoder can prevent an operation.
  Do not infer write permission from a drive label. A runtime without SQLite
  deserialization can still open a checked project as a new disk workspace.
- No test here certifies a particular controller, drive or operating system.
  See the [qualification record](../validation/3.0-alpha-resources.md) for
  process-limit measurements, simulations and remaining coverage.
