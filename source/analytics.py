"""Measured planning advice and non-destructive, bounded content reports.

Advice never changes an immutable plan or authorizes a copy. Historical ratios
describe their measured inputs; even a matching class is not a capacity promise.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
import json
import math
import sqlite3
from typing import Any

from . import capacity, membership
from . import recovery
from .contracts import CompressionMeasurement, Page
from .progress import Progress
from .store import Store
from .util import canonical, digest, hash_file, now, require

# Keep the usual few suffixes in memory. A tree with a unique extension per
# file must not force a full SQLite GROUP BY / DISTINCT sort in temp_store=MEMORY.
TYPE_GROUPS = 4096
TYPE_TEXT_BYTES = 1024 * 1024


def file_types(store, snapshot_id, progress, limit, offset):
    from .inventory import classify

    scan = store.need("snapshots", snapshot_id)
    cached = json.loads(scan["provenance"]).get("cache_extensions", True)
    projection = "extension" if cached else "name"
    groups = {}
    text = 0
    with ExitStack() as contexts:
        db = None

        def flush():
            nonlocal db, text
            if db is None:
                db = contexts.enter_context(recovery.temporary_database("archivist-types-"))
                contexts.enter_context(progress.sqlite(db))
                db.execute(
                    "CREATE TABLE totals(extension TEXT PRIMARY KEY, class TEXT, files INTEGER, bytes INTEGER, excluded INTEGER) WITHOUT ROWID"
                )
                db.execute("CREATE INDEX ranking ON totals(bytes DESC, extension)")
            db.executemany(
                "INSERT INTO totals VALUES(?,?,?,?,?) ON CONFLICT(extension) DO UPDATE SET "
                "files=files+excluded.files, bytes=bytes+excluded.bytes, excluded=totals.excluded+excluded.excluded",
                ((suffix, *counts) for suffix, counts in groups.items()),
            )
            groups.clear()
            text = 0

        rows = store.db.execute(
            f"SELECT {projection},class,size,eligible FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
            (snapshot_id,),
        )
        for ordinal, (value, category, size, eligible) in enumerate(rows):
            if ordinal % 1024 == 0:
                progress.check()
            suffix = value if cached else classify(value)[0]
            stats = groups.get(suffix)
            if stats is None:
                stats = groups[suffix] = [category, 0, 0, 0]
                text += len(suffix.encode("utf-8"))
            stats[1] += 1
            stats[2] += size
            stats[3] += 1 - eligible
            if len(groups) >= TYPE_GROUPS or text >= TYPE_TEXT_BYTES:
                flush()
        progress.check()
        if db is None:
            ranked = sorted(groups, key=lambda key: (-groups[key][2], key))
            return {
                "total": len(groups),
                "rows": [
                    dict(
                        zip(
                            ("extension", "class", "files", "bytes", "excluded"),
                            (suffix, *groups[suffix]),
                        )
                    )
                    for suffix in ranked[offset : offset + limit]
                ],
            }
        flush()
        db.row_factory = sqlite3.Row
        return {
            "total": db.execute("SELECT COUNT(*) FROM totals").fetchone()[0],
            "rows": [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM totals ORDER BY bytes DESC,extension LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ],
        }


MEASUREMENT_FORMAT = "ArchivistCompressionMeasurement/1"
HISTORY_LIMIT = 4096
XATTR_TAR_ALLOWANCE_PER_MEMBER = 128 * 1024


def tar_estimate_bound(package, preservation="logical-files-v1") -> dict[str, Any]:
    """Conservative profile allowances from recorded counts; never read sources.

    One valid member has at most 64 KiB of raw xattr values and 64 names of
    at most 255 UTF-8 bytes. PAX keys, decimal framing, hdrcharset and block
    padding fit comfortably within another 64 KiB. The manifest's existing
    128 KiB line limit supplies a separate doubled allowance for gzip framing
    and expansion. These worst-case bounds are deliberately not measurements.
    """
    require(
        preservation in (recovery.BASE_PROFILE, recovery.XATTR_PROFILE) + recovery.NATIVE_PROFILES,
        "PRESERVATION",
        "Unknown preservation profile",
    )
    members = package["file_count"] + package["dir_count"]
    extended = preservation == recovery.XATTR_PROFILE
    tar_allowance = members * XATTR_TAR_ALLOWANCE_PER_MEMBER if extended else 0
    native = preservation in recovery.NATIVE_PROFILES
    manifest_allowance = members * recovery.MAX_LINE * 2 if extended or native else 0
    tar_bytes = package["estimated_bytes"] + tar_allowance
    margin = capacity.codec_allowance(package, tar_bytes)
    return {
        "base_tar_estimate_bytes": package["estimated_bytes"],
        "codec_allowance_bytes": margin,
        "estimated_artifact_bytes": tar_bytes + margin,
        "extended_metadata_allowance_bytes": tar_allowance,
        "extended_manifest_allowance_bytes": manifest_allowance,
        "extended_total_allowance_bytes": tar_allowance + manifest_allowance,
        "extended_metadata_allowance_basis": (
            "Profile limits, not source reads: 128 KiB extra PAX allowance per file/directory; "
            "a separate 256 KiB per-member manifest allowance is used for staging/media"
            if extended
            else "Native profile manifest-record bounds only; stream byte lengths require current metadata observation or measured package objects"
            if native
            else "Baseline profile; no user-xattr allowance requested"
        ),
        "native_stream_bytes_known": not native,
        "conservative_tar_bytes": tar_bytes,
    }


def data_basis(store: Store, plan_id: str, package_id: str) -> dict[str, Any]:
    counts = {"text": 0, "compressed": 0, "unknown": 0}
    for row in membership.class_sizes(store, plan_id, package_id):
        counts[row["class"] if row["class"] in counts else "unknown"] += row["amount"]
    total = sum(counts.values())
    dominant = max(counts, key=counts.get)
    bucket = "empty" if not total else dominant if counts[dominant] * 5 >= total * 4 else "mixed"
    return {
        "class": bucket,
        "class_bytes": counts,
        "classification": "Filename-extension classes; dominant requires at least 80% of logical bytes",
    }


def _checked_build(store: Store, bundle: str, progress: Progress):
    root, index, refs = recovery.inspect(bundle, progress=progress.recovery_callback())
    plan = store.need("plans", index.get("plan_id"))
    require(
        index.get("plan_fingerprint") == plan["fingerprint"],
        "MEASUREMENT_PLAN",
        "Archive set does not match the saved plan revision",
    )
    return root, index, refs


def _record(
    store: Store, root, index: dict, refs: list, progress: Progress, *, verify: bool
) -> dict[str, Any]:
    from .planning import Policy

    policy = Policy(**json.loads(store.need("plans", index["plan_id"])["policy"]))
    recorded = reused = ignored = ignored_zip = 0
    store.db.execute("SAVEPOINT compression_measurements")
    try:
        # Reserve the writer before reading a snapshot. Payload verification
        # reports durable progress through another connection; a deferred read
        # transaction cannot upgrade after that connection commits. This empty
        # update changes no rows and retains the existing savepoint semantics.
        store.db.execute("UPDATE measurements SET id=id WHERE 0")
        for ref in refs:
            progress.check()
            receipt, _, _ = recovery.validate_receipt(
                root, ref, progress=progress.recovery_callback(), hash_payload=False
            )
            package = store.one(
                "SELECT * FROM packages WHERE plan_id=? AND id=?",
                (index["plan_id"], receipt["package_id"]),
            )
            require(
                package is not None
                and receipt.get("plan_id") == index["plan_id"]
                and receipt.get("logical_package_id") == package["logical_id"]
                and receipt["codec"] == package["codec"]
                and receipt.get("level") == package["level"]
                and receipt.get("tar_format", "pax") == policy.headers(package)
                and receipt["logical_bytes"] == package["logical_bytes"],
                "MEASUREMENT_PACKAGE",
                "Receipt differs from the saved package",
            )
            if verify:
                recovery.verify_package(root, ref, progress=progress.recovery_callback())
            else:
                require(
                    receipt.get("verification") == "DECODE_VERIFIED",
                    "MEASUREMENT_BUILD",
                    "Fresh build receipt is not decode verified",
                )
            if receipt["codec"] in recovery.ZIP_METHODS:
                # An ordinary ZIP has no decoded TAR length. Keep this out of
                # the TAR-only calibration model even after a full verification.
                ignored_zip += 1
                continue
            if package["kind"] != "data" or not receipt["logical_bytes"]:
                ignored += 1
                continue
            basis = data_basis(store, index["plan_id"], package["id"])
            measured = CompressionMeasurement(
                receipt["artifact_sha256"],
                receipt["codec"],
                receipt["level"],
                receipt.get("preservation", "logical-files-v1"),
                basis["class"],
                receipt["logical_bytes"],
                receipt["tar_bytes"],
                receipt["artifact_bytes"],
            )
            # Replicas and repeated verification of the same encoded bytes must
            # not give one sample artificial statistical weight.
            identity = "compression-" + digest(asdict(measured))
            report = {
                "format": MEASUREMENT_FORMAT,
                "measurement": asdict(measured),
                "tar_format": policy.headers(package),
                "data_basis": basis,
                "build_id": index.get("build_id"),
                "receipt_sha256": ref["receipt_sha256"],
                "verified_at": now(),
                "verification": "Independent payload decode"
                if verify
                else "Immediate verified build",
            }
            cursor = store.db.execute(
                "INSERT OR IGNORE INTO measurements VALUES (?,?,?,?,?)",
                (identity, index["plan_id"], package["id"], now(), canonical(report).decode()),
            )
            recorded += cursor.rowcount
            reused += not cursor.rowcount
        store.db.execute("RELEASE SAVEPOINT compression_measurements")
    except BaseException as exc:
        try:
            store.db.execute("ROLLBACK TO SAVEPOINT compression_measurements")
            store.db.execute("RELEASE SAVEPOINT compression_measurements")
        except Exception as cleanup_error:
            # Keep the failed verification as the primary exception even when
            # the connection also fails while unwinding advisory measurements.
            exc.calibration_cleanup_error = str(cleanup_error)
        raise
    return {
        "format": "ArchivistCalibration/1",
        "plan_id": index["plan_id"],
        "build_id": index.get("build_id"),
        "recorded": recorded,
        "already_recorded": reused,
        "ignored_metadata_or_empty": ignored,
        "ignored_zip_packages": ignored_zip,
        "payload_verified": True,
        **recovery.selection_evidence(index, refs),
        "verified_package_ids": [ref["package_id"] for ref in refs],
        "basis": "Measured encoded/decoded TAR lengths, exact codec/level and recorded data class",
        "plan_changed": False,
    }


def record_build_measurements(
    store: Store, bundle: str, progress: Progress | None = None
) -> dict[str, Any]:
    """Explicit calibration re-verifies payloads; source disks may be offline."""
    p = progress or Progress()
    root, index, refs = _checked_build(store, bundle, p)
    return _record(store, root, index, refs, p, verify=True)


def _record_verified_build(
    store: Store, result: dict[str, Any], progress: Progress | None = None
) -> dict[str, Any]:
    """Private continuation of artifacts.build, never a public verification bypass.

    The caller must supply its immediate successful build result in the same
    writer operation. Persisting advice is separate from committed archive data.
    """
    p = progress or Progress()
    build = store.need("builds", result.get("build_id"))
    require(
        build["state"] in ("COMPLETE", "PARTIAL_PLAN")
        and result.get("state") == build["state"]
        and result.get("path") == build["path"],
        "MEASUREMENT_BUILD",
        "Calibration requires the immediate completed build result",
    )
    root, index, refs = _checked_build(store, build["path"], p)
    require(
        index.get("build_id") == build["id"]
        and result.get("catalogue_sha256") == hash_file(root / "ARCHIVE.json")
        and json.loads(build["detail"]).get("catalogue_sha256") == result.get("catalogue_sha256"),
        "MEASUREMENT_BUILD",
        "Completed build catalogue identity changed",
    )
    selected = result.get("verified_package_ids")
    require(
        isinstance(selected, list)
        and selected
        and all(isinstance(item, str) for item in selected)
        and len(selected) == len(set(selected))
        and set(selected) <= {ref["package_id"] for ref in refs},
        "MEASUREMENT_BUILD",
        "Fresh build result must identify exactly the packages verified by this invocation",
    )
    verified = set(selected)
    return _record(
        store, root, index, [ref for ref in refs if ref["package_id"] in verified], p, verify=False
    )


def _history(store: Store, progress: Progress) -> tuple[dict, int, bool]:
    """Bounded history; malformed explicit measurement records fail visibly."""
    groups: dict[tuple, list[CompressionMeasurement]] = {}
    scanned = 0
    rows = store.db.execute(
        "SELECT report FROM measurements WHERE id LIKE 'compression-%' "
        "ORDER BY created DESC,id DESC LIMIT ?",
        (HISTORY_LIMIT + 1,),
    )
    truncated = False
    for row in rows:
        progress.check()
        if scanned == HISTORY_LIMIT:
            truncated = True
            break
        report = json.loads(row["report"])
        require(
            isinstance(report, dict) and report.get("format") == MEASUREMENT_FORMAT,
            "MEASUREMENT",
            "Unsupported stored compression measurement",
        )
        try:
            measured = CompressionMeasurement(**report["measurement"])
        except (TypeError, KeyError) as exc:
            require(
                False, "MEASUREMENT", "Malformed stored compression measurement", error=str(exc)
            )
        dialect = report.get("tar_format", "pax")
        require(
            dialect in ("pax",) + recovery.TAR_HEADERS, "MEASUREMENT", "Unknown stored TAR format"
        )
        groups.setdefault((*measured.key, dialect), []).append(measured)
        scanned += 1
    return groups, scanned, truncated


def estimates(
    store: Store,
    plan_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
    preservation: str = "logical-files-v1",
    progress: Progress | None = None,
) -> dict[str, Any]:
    page, p = Page(limit, offset), progress or Progress()
    from .planning import Policy

    policy = Policy(**json.loads(store.need("plans", plan_id)["policy"]))
    history, samples, truncated = _history(store, p)
    total = store.db.execute(
        "SELECT COUNT(*) FROM packages WHERE plan_id=?", (plan_id,)
    ).fetchone()[0]
    require(
        preservation in (recovery.BASE_PROFILE, recovery.XATTR_PROFILE) + recovery.NATIVE_PROFILES,
        "PRESERVATION",
        "Unknown preservation profile",
    )
    profile = preservation
    rows = []
    for package in store.db.execute(
        "SELECT * FROM packages WHERE plan_id=? ORDER BY id LIMIT ? OFFSET ?",
        (plan_id, page.limit, page.offset),
    ):
        p.check()
        basis = data_basis(store, plan_id, package["id"])
        key = package["codec"], package["level"], profile, basis["class"], policy.headers(package)
        candidates = history.get(key, []) if package["kind"] == "data" else []
        # An order-of-magnitude workload change is not silently treated as the
        # same compression population. The precise restriction is disclosed.
        measured = [
            item
            for item in candidates
            if item.logical_bytes // 16 <= package["logical_bytes"] <= item.logical_bytes * 16
        ]
        bound = tar_estimate_bound(package, profile)
        upper = bound["conservative_tar_bytes"]
        value: dict[str, Any] = {
            "package_id": package["id"],
            "codec": package["codec"],
            "level": package["level"],
            "preservation": profile,
            "data_basis": basis,
            **bound,
            "forecast_encoded_bytes": upper,
            "basis": "HEURISTIC",
            "sample_count": len(measured),
            "reason": "No matching measured TAR format, codec, level, profile, data class and size band",
            "capacity_guarantee": False,
        }
        if measured and package["codec"] != "none":
            ratio = sum(item.encoded_bytes for item in measured) / sum(
                item.tar_bytes for item in measured
            )
            low, high = min(item.ratio for item in measured), max(item.ratio for item in measured)
            value.update(
                {
                    "basis": "CALIBRATED",
                    "reason": "Historical measured builds with matching parameters",
                    "forecast_encoded_bytes": math.ceil(upper * ratio),
                    "observed_ratio_range": [low, high],
                    "weighted_ratio": ratio,
                    "observed_projection_bytes": [math.floor(upper * low), math.ceil(upper * high)],
                    "sample_logical_bytes": sum(item.logical_bytes for item in measured),
                    "sample_tar_bytes": sum(item.tar_bytes for item in measured),
                    "sample_encoded_bytes": sum(item.encoded_bytes for item in measured),
                }
            )
        rows.append(value)
    return {
        "format": "ArchivistEstimates/1",
        "plan_id": plan_id,
        "rows": rows,
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
        "history_samples": samples,
        "history_truncated": truncated,
        "history_limit": HISTORY_LIMIT,
        "sample_match": "Exact TAR format, codec, level, preservation profile and data class; logical size within 16x",
        "uncertainty": "Observed ranges are not confidence intervals or limits for future data",
        "allocation_policy": "Authoritative allocation and copy use actual bytes or conservative bounds, never forecast savings",
    }


def duplicates(
    store: Store,
    plan_id: str,
    *,
    bundle: str | None = None,
    limit: int = 100,
    offset: int = 0,
    member_limit: int = 10,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Report observed equal SHA-256/length pairs without reading source payloads.

    A temporary disk-backed index bounds retained rows while allowing manifests
    to supply hashes that were not requested at inventory time.
    """
    page, p = Page(limit, offset), progress or Progress()
    require(
        type(member_limit) is int and 1 <= member_limit <= 100,
        "PAGE",
        "Use 1 to 100 members per group",
    )
    plan = store.need("plans", plan_id)
    files = membership.file_count(store, plan_id)
    scratch = recovery.temporary_database("archivist-duplicates-")
    db = scratch.__enter__()
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA cache_size=-4096")
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("CREATE TABLE content(sha TEXT,size INTEGER,package TEXT,path TEXT)")
    db.set_progress_handler(lambda: int(p.cancelled.is_set()), 10000)
    hashed = 0
    try:
        p.phase("Read content-hash evidence", None, "files")
        if bundle is None:
            with membership.recorded_hashes(store, plan_id) as member_rows:
                for node in member_rows:
                    p.check()
                    require(
                        recovery.sha_text(node["sha256"]),
                        "DUPLICATE_HASH",
                        "Invalid observed content hash",
                    )
                    db.execute(
                        "INSERT INTO content VALUES (?,?,?,?)",
                        (
                            node["sha256"],
                            node["size"],
                            node["package_id"],
                            node["namespace"] + "/" + store.path(node["id"]),
                        ),
                    )
                    hashed += 1
                    if hashed % 1024 == 0:
                        p.update(hashed)
            evidence = "Content hashes recorded in the selected immutable inventory observations"
        else:
            root, index, refs = _checked_build(store, bundle, p)
            require(
                index["plan_id"] == plan_id and index["plan_fingerprint"] == plan["fingerprint"],
                "DUPLICATE_PLAN",
                "Archive set belongs to another plan",
            )
            for ref in refs:
                p.check()
                receipt, _, manifest = recovery.validate_receipt(
                    root, ref, progress=p.recovery_callback(), hash_payload=False
                )
                package = store.one(
                    "SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, ref["package_id"])
                )
                require(
                    package and receipt.get("logical_package_id") == package["logical_id"],
                    "DUPLICATE_PACKAGE",
                    "Manifest does not match the saved package",
                )
                count = amount = 0
                for row in recovery.manifest_rows(manifest):
                    p.check()
                    count += 1
                    amount += row["size"]
                    if row["kind"] == "file":
                        db.execute(
                            "INSERT INTO content VALUES (?,?,?,?)",
                            (row["sha256"], row["size"], ref["package_id"], row["name"]),
                        )
                        hashed += 1
                        if hashed % 1024 == 0:
                            p.update(hashed)
                recovery.check(
                    count == receipt["member_count"] and amount == receipt["logical_bytes"],
                    "Manifest counts differ from receipt",
                )
            evidence = (
                "Sealed built member manifests; payloads have not been reread for this report"
            )
        require(hashed <= files, "DUPLICATE_COVERAGE", "More hashed entries than plan files")
        p.update(hashed)
        p.phase("Group equal content hashes", None, "groups")
        db.execute("CREATE INDEX content_hash ON content(sha,size,package,path)")
        grouped = "SELECT sha,size,COUNT(*) copies,COUNT(DISTINCT package) packages FROM content GROUP BY sha,size HAVING COUNT(*)>1"
        summary = db.execute(
            "SELECT COUNT(*),COALESCE(SUM(copies-1),0),COALESCE(SUM(size*(copies-1)),0) FROM ("
            + grouped
            + ")"
        ).fetchone()
        groups = []
        for row in db.execute(
            grouped + " ORDER BY size*(copies-1) DESC,sha LIMIT ? OFFSET ?",
            (page.limit, page.offset),
        ):
            p.check()
            members = [
                dict(item)
                for item in db.execute(
                    "SELECT package AS package_id,path FROM content WHERE sha=? AND size=? ORDER BY package,path LIMIT ?",
                    (row["sha"], row["size"], member_limit),
                )
            ]
            groups.append(
                {
                    "sha256": row["sha"],
                    "size": row["size"],
                    "copies": row["copies"],
                    "package_count": row["packages"],
                    "redundant_logical_bytes": row["size"] * (row["copies"] - 1),
                    "members": members,
                    "members_omitted": row["copies"] - len(members),
                }
            )
        p.check()
        return {
            "format": "ArchivistDuplicates/1",
            "plan_id": plan_id,
            "groups": groups,
            "total": summary[0],
            "limit": page.limit,
            "offset": page.offset,
            "redundant_files": summary[1],
            "redundant_logical_bytes": summary[2],
            "coverage": {
                "files": files,
                "hashed_files": hashed,
                "missing_hashes": files - hashed,
                "complete": hashed == files,
            },
            "basis": evidence,
            "source_currently_verified": False,
            "payload_verified": False,
            "membership_changed": False,
            "interpretation": "Equal recorded SHA-256 and length; logical redundancy is not guaranteed encoded-media savings. Independent packages remain intact.",
        }
    except sqlite3.OperationalError:
        p.check()
        raise
    finally:
        scratch.__exit__(None, None, None)
