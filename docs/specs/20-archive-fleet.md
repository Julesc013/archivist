# Archive catalogues and fleet operations

Archive identities remain independent from the workstation that originally
built them. A fresh workspace may inspect, fully verify and catalogue a sealed
archive set without inventing local source scans, immutable plans or build rows.
The original archive and its sealed standalone recovery reader remain unchanged.

## External catalogue adoption

`catalogue_adopt` takes `bundle` and an optional label. It first checks the sealed
catalogue, recovery kit, package receipts, manifests and complete declared object
closure. `recovery.package_objects` supplies artifacts, manifests, receipts,
optional PAR2 and native fork/ADS stream objects. It then performs full encoded
and decoded readback. A missing declared object or degraded parity cannot become
successful adoption. The root identity and catalogue digest must remain unchanged
through verification.

Only successful full verification records `CATALOGUE_VERIFIED`. Its stable local
catalogue ID derives from the exact catalogue digest; repeated adoption verifies
again and updates its observed location/time without duplicating its logical
identity. A failed refresh after source inspection marks existing catalogue
evidence historical while retaining the earlier successful verification report
and the new failed operation. A cancelled first attempt creates no catalogue.

The schema stores external build and plan identifiers as external data, with no
foreign key pretending they are locally reproducible source observations. Cached
catalogue/package/object metadata has a 64 MiB per-set bound. It includes codec,
preservation, member and byte counts, source namespace, immutable object paths
and seals. It does not duplicate source file contents or package payloads.

`catalogues`, `catalogue` and `catalogue_packages` expose this evidence. Package
pages are limited by the shared 1–1,000-row paging contract and do not access the
source medium. Availability and freshness still require a new check; a recorded
verification timestamp is historical evidence. This package/object catalogue is
not a new inventory of every individual filename inside an unavailable archive.

```sh
python archivist.py --workspace /new/workspace catalogue adopt /archive/set --label 'Original media'
python archivist.py --workspace /new/workspace catalogue list --json
python archivist.py --workspace /new/workspace catalogue packages CATALOGUE_ID --limit 100 --json
```

Catalogue adoption writes only workspace evidence, so it follows the existing
registration policy without an additional output approval. Direct CLI, queued
jobs and GUI all call the same service; queued paths freeze at admission.
Export/import preserves catalogue evidence but marks it historical on the new
machine. It does not restore source-path bindings or write permission.

## Scope and lineage

A copy source recipe includes the exact catalogue hash, plan fingerprint, source
root identity, selected package closure and a digest of every declared package
object's path, role, byte count and hash. Selecting payload packages includes
required directory metadata from the same source observations. Older sets without
a dependency declaration can infer directory-only package ownership from checked
manifests; their evidence is labeled `legacy_inferred`, rather than silently
claiming a declaration exists.

Byte-preserving replication means package artifacts, manifests, receipts, parity
and native stream objects keep their bytes. A selected-set catalogue envelope and
copy receipt may be newly published; this is not a bit-for-bit disk image. Lineage
records distinguish `REPLICATION` from `TRANSFORMATION`. Copy evidence must never
claim that a new encoding, preservation profile or archive format preserves the
original encoded package identity.
