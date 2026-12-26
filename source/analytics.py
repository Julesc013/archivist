"""Measured planning advice and non-destructive, bounded content reports.

Advice never changes an immutable plan or authorizes a copy. Historical ratios
describe their measured inputs; even a matching class is not a capacity promise.
"""

from __future__ import annotations

from bisect import bisect_left
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
import json
import math
import sqlite3
import sys
from typing import Any

from . import capacity, composition, intent_files, membership, quantities, resources
from . import recovery
from .compat import sql_bytes
from .contracts import CompressionMeasurement, Page
from .progress import Progress
from .store import Store
from .util import MAX_AGGREGATE, canonical, digest, hash_file, now, require

# Charge each suffix for three counters, its eventual ranking key and a
# negated byte total. Strings, list and dictionary storage are measured below.
_TYPE_COUNTERS = 4 * sys.getsizeof(MAX_AGGREGATE) + sys.getsizeof((0, ""))


def _type_budget():
    return resources.window().cache


def file_types(store, snapshot_id, progress, limit, offset):
    from .inventory import classify

    scan = store.need("snapshots", snapshot_id)
    cached = json.loads(scan["provenance"]).get("cache_extensions", True)
    projection = "extension" if cached else "name"
    groups = {}
    retained = 0
    with ExitStack() as contexts:
        db = None

        def over_budget():
            return retained + sys.getsizeof(groups) > _type_budget()

        def flush():
            nonlocal db, retained
            if db is None:
                db = contexts.enter_context(recovery.temporary_database("archivist-types-"))
                contexts.enter_context(progress.sqlite(db))
                db.execute(
                    "CREATE TABLE totals(extension TEXT PRIMARY KEY, class TEXT, files INTEGER, bytes INTEGER, excluded INTEGER) WITHOUT ROWID"
                )
                # SQLite sorts BLOBs above integers. The canonical wide encodings
                # have equal width and compare in unsigned byte order.
                db.create_function("ap2_add", 2, quantities.add)
                db.execute("CREATE INDEX ranking ON totals(bytes DESC, extension)")
            db.executemany(
                "INSERT INTO totals VALUES(?,?,?,?,?) ON CONFLICT(extension) DO UPDATE SET "
                "files=files+excluded.files, bytes=ap2_add(totals.bytes,excluded.bytes), excluded=totals.excluded+excluded.excluded",
                (
                    (suffix, kind, files, quantities.encode(size), excluded)
                    for suffix, (kind, files, size, excluded) in groups.items()
                ),
            )
            groups.clear()
            retained = 0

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
                retained += (
                    _TYPE_COUNTERS
                    + sys.getsizeof(suffix)
                    + sys.getsizeof(category)
                    + sys.getsizeof(stats)
                )
            stats[1] += 1
            stats[2] += size
            stats[3] += 1 - eligible
            # Poll on new distinct keys and during long runs of the same type.
            if (stats[1] == 1 or ordinal % 1024 == 0) and over_budget():
                flush()
        progress.check()
        if groups and (db is not None or over_budget()):
            flush()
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
        db.row_factory = sqlite3.Row
        return {
            "total": db.execute("SELECT COUNT(*) FROM totals").fetchone()[0],
            "rows": [
                dict(row, bytes=quantities.decode(row["bytes"]))
                for row in db.execute(
                    "SELECT * FROM totals ORDER BY bytes DESC,extension LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ],
        }


MEASUREMENT_FORMAT = "ArchivistCompressionMeasurement/1"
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


def _checked_build(store: Store, bundle: str, progress: Progress):
    root, index, refs = recovery.inspect(bundle, progress=progress.recovery_callback())
    plan = store.need("plans", index.get("plan_id"))
    require(
        index.get("plan_fingerprint") == plan["fingerprint"],
        "MEASUREMENT_PLAN",
        "Archive set does not match the saved plan revision",
    )
    return root, index, refs


def _comparison(projection, actual):
    """Score only a new prediction. An exact observation is already measured."""
    if projection.get("exact_observation"):
        return {}
    predicted = projection["forecast_encoded_bytes"]
    return {
        "forecast_check": {
            "basis": projection["basis"],
            "projected_bytes": predicted,
            "actual_bytes": actual,
            "actual_minus_projected_bytes": actual - predicted,
            "sample_bytes": projection.get("sample_logical_bytes", 0)
            if projection["basis"] == "SAMPLED"
            else 0,
        }
    }


def _validated_check(report, actual):
    check = report.get("forecast_check")
    if check is None:
        return {}
    require(
        isinstance(check, dict)
        and check.get("basis") in ("HEURISTIC", "SAMPLED", "CALIBRATED", "RECORDED")
        and all(
            type(check.get(k)) is int
            for k in (
                "projected_bytes",
                "actual_bytes",
                "actual_minus_projected_bytes",
                "sample_bytes",
            )
        )
        and check["projected_bytes"] >= 0
        and check["sample_bytes"] >= 0
        and check["actual_bytes"] == actual
        and check["actual_minus_projected_bytes"] == actual - check["projected_bytes"],
        "MEASUREMENT",
        "Inconsistent recorded forecast comparison",
    )
    return {"forecast_check": check}


def _record(
    store: Store,
    root,
    index: dict,
    refs: list,
    progress: Progress,
    *,
    verify: bool,
    expected_archive=None,
) -> dict[str, Any]:
    from .planning import Policy

    policy = Policy(**json.loads(store.need("plans", index["plan_id"])["policy"]))
    recorded = reused = ignored = verified_zip = verified_seven = 0
    contexts = ExitStack()
    store.db.execute("SAVEPOINT compression_measurements")
    try:
        # Reserve the writer before reading a snapshot. Payload verification
        # reports durable progress through another connection; a deferred read
        # transaction cannot upgrade after that connection commits. This empty
        # update changes no rows and retains the existing savepoint semantics.
        store.db.execute("UPDATE measurements SET id=id WHERE 0")
        # Freeze previous history before learning *any* member of this build.
        # Reconstruct the forecast with the same offline code used for review.
        # Later manual calibration cannot recover a historical prediction.
        history = None if verify else contexts.enter_context(_history(store, progress))[1]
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
            comparison = {}
            basis = None
            if (
                not verify
                and package["kind"] == "data"
                and receipt.get("preservation", recovery.BASE_PROFILE) == recovery.BASE_PROFILE
            ):
                forecast = _estimate(
                    store, package, recovery.BASE_PROFILE, policy, history, progress
                )
                basis = forecast["data_basis"]
                comparison = _comparison(forecast, receipt["artifact_bytes"])
            if receipt["codec"] in recovery.CONTAINER_METHODS:
                # These containers have no decoded TAR length. Keep a separate exact-match
                # observation instead of inventing a TAR ratio for it.
                key = _container_key(store, package)
                observation = {
                    **comparison,
                    "format": _measurement_format(package),
                    "logical_id": package["logical_id"],
                    "artifact_bytes": receipt["artifact_bytes"],
                    "artifact_sha256": receipt["artifact_sha256"],
                    "receipt_sha256": ref["receipt_sha256"],
                }
                cursor = store.db.execute(
                    "INSERT OR IGNORE INTO measurements VALUES (?,?,?,?,?)",
                    (key, index["plan_id"], package["id"], now(), canonical(observation).decode()),
                )
                if package["codec"] in recovery.SEVEN_METHODS:
                    verified_seven += 1
                else:
                    verified_zip += 1
                recorded += cursor.rowcount
                reused += not cursor.rowcount
                continue
            if package["kind"] != "data" or not receipt["logical_bytes"]:
                ignored += 1
                continue
            basis = basis or composition.lookup(store, package, progress)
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
                **comparison,
                "format": MEASUREMENT_FORMAT,
                "measurement": asdict(measured),
                "logical_id": package["logical_id"],
                "namespace": _namespace(store, package),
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
        contexts.close()
        if verify:
            # A final package may finish after a remount or a stop request.
            # Keep every new observation provisional until the selection agrees.
            intent_files.bind_archive(root, expected_archive)
            progress.check()
        store.db.execute("RELEASE SAVEPOINT compression_measurements")
    except BaseException as exc:
        try:
            contexts.close()
        except Exception as cleanup_error:
            exc.history_cleanup_error = str(cleanup_error)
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
        "verified_zip_packages": verified_zip,
        "verified_seven_packages": verified_seven,
        "ignored_zip_packages": 0,
        "payload_verified": True,
        **recovery.selection_evidence(index, refs),
        "verified_package_ids": [ref["package_id"] for ref in refs],
        "basis": "Verified TAR lengths and mix, or matching ZIP and 7z artifact sizes",
        "plan_changed": False,
    }


def record_build_measurements(
    store: Store, bundle: str, progress: Progress | None = None, *, expected_archive=None
) -> dict[str, Any]:
    """Explicit calibration re-verifies payloads; source disks may be offline."""
    p = progress or Progress()
    with intent_files.checked_archive(bundle, expected_archive) as selected:
        root, index, refs = _checked_build(store, bundle, p)
    return _record(store, root, index, refs, p, verify=True, expected_archive=selected)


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


def _history_budget():
    return resources.window().cache


def _measurement(raw):
    require(
        raw is not None,
        "MEASUREMENT_MEMORY",
        "Not enough memory to read a saved measurement. Free memory and retry.",
    )
    report = json.loads(raw)
    require(
        isinstance(report, dict) and report.get("format") == MEASUREMENT_FORMAT,
        "MEASUREMENT",
        "Unsupported stored compression measurement",
    )
    try:
        measured = CompressionMeasurement(**report["measurement"])
    except (TypeError, KeyError) as exc:
        require(False, "MEASUREMENT", "Malformed stored compression measurement", error=str(exc))
    dialect = report.get("tar_format", "pax")
    require(dialect in ("pax",) + recovery.TAR_HEADERS, "MEASUREMENT", "Unknown stored TAR format")
    return (*measured.key, dialect), measured, report


def _history_ids(scratch, groups, key, scope):
    """Seek the latest exact observation first. All other ranges are unordered evidence."""
    if scratch is not None:
        for comparison, order in (("=", " ORDER BY created DESC,id DESC"), ("<>", "")):
            for (ident,) in scratch.execute(
                "SELECT id FROM history WHERE kind=? AND scope" + comparison + "?" + order,
                (key, scope),
            ):
                yield ident
        return
    rows = groups.get(key, ())
    first = bisect_left(rows, (scope,))
    end = first
    while end < len(rows) and rows[end][0] == scope:
        end += 1
    for i in range(end - 1, first - 1, -1):
        yield rows[i][2]
    for i in range(first):
        yield rows[i][2]
    for i in range(end, len(rows)):
        yield rows[i][2]


@contextmanager
def _history(store, progress):
    """Freeze the pre-build selection. Keep only lookup keys and ordering, never decoded reports."""
    groups = {}
    retained = scanned = 0
    scratch = None
    report = f"CASE WHEN {sql_bytes('report')}<=? THEN report END"
    with ExitStack() as stack:

        def spill():
            nonlocal scratch, retained
            if scratch is None:
                scratch = stack.enter_context(store.temporary_database("archivist-history-"))
                stack.enter_context(progress.sqlite(scratch))
                scratch.execute(
                    "CREATE TABLE history(kind BLOB,scope BLOB,created TEXT,id TEXT,"
                    "PRIMARY KEY(kind,scope,created,id)) WITHOUT ROWID"
                )
            scratch.executemany(
                "INSERT INTO history VALUES(?,?,?,?)",
                ((key, *entry) for key, rows in groups.items() for entry in rows),
            )
            groups.clear()
            retained = 0

        for created, ident, raw in store.db.execute(
            f"SELECT created,id,{report} FROM measurements WHERE id GLOB 'compression-*'",
            (resources.window().queue,),
        ):
            progress.check()
            kind, _, observed = _measurement(raw)
            key = canonical(kind)
            scope = canonical([observed.get("logical_id"), observed.get("namespace")])
            del raw, observed
            if key not in groups:
                groups[key] = []
                retained += sys.getsizeof(key) + sys.getsizeof(groups[key])
            entries = groups[key]
            before = sys.getsizeof(entries)
            entry = scope, created, ident
            entries.append(entry)
            retained += (
                sys.getsizeof(entries)
                - before
                + sys.getsizeof(entry)
                + sys.getsizeof(scope)
                + sys.getsizeof(created)
                + sys.getsizeof(ident)
            )
            del entries
            scanned += 1
            if retained + sys.getsizeof(groups) > _history_budget():
                spill()
        if scratch is not None:
            spill()
        else:
            for key in groups:
                groups[key].sort()

        def candidates(kind, package):
            if not scanned:
                return
            if groups and retained + sys.getsizeof(groups) > _history_budget():
                spill()
            scope = canonical([package["logical_id"], _namespace(store, package)])
            for ident in _history_ids(scratch, groups, canonical(kind), scope):
                progress.check()
                row = store.db.execute(
                    f"SELECT {report} FROM measurements WHERE id=?",
                    (resources.window().queue, ident),
                ).fetchone()
                require(
                    row is not None, "MEASUREMENT", "Saved measurement disappeared during review"
                )
                actual, item, data = _measurement(row[0])
                require(actual == kind, "MEASUREMENT", "Saved measurement changed during review")
                yield item, data

        yield scanned, candidates


def _namespace(store, package):
    return store.one(
        "SELECT namespace FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
        (package["plan_id"], package["snapshot_id"]),
    )["namespace"]


def _measurement_format(package):
    return (
        "ArchivistSevenMeasurement/1"
        if package["codec"] in recovery.SEVEN_METHODS
        else "ArchivistZipMeasurement/1"
    )


def _container_key(store, package):
    prefix = "7z-" if package["codec"] in recovery.SEVEN_METHODS else "zip-"
    return prefix + digest(
        [package["logical_id"], _namespace(store, package), package["codec"], package["level"]]
    )


def _sample(store, package, basis, dialect, layout=None):
    namespace = _namespace(store, package)
    key = composition.sample_key(package["logical_id"], namespace, dialect)
    # Seek directly into the measurement primary key. Do not parse every path in
    # every sample in the project just to display one page of estimates.
    partial = None
    for row in composition.matching_samples(store, key, package["codec"], package["level"]):
        report = json.loads(row["report"])
        require(
            report.get("format") in ("ArchivistSample/2", "ArchivistProjection/1")
            and report.get("id") == row["id"]
            and report.get("logical_id") == package["logical_id"]
            and report.get("namespace") == namespace
            and report.get("tar_format") == dialect
            and composition.same_population(report.get("population"), basis)
            and report.get("logical_bytes") == package["logical_bytes"],
            "MEASUREMENT",
            "Saved sample does not match the package population",
        )
        for result in report["results"]:
            if (result["codec"], result["level"]) != (package["codec"], package["level"]):
                continue
            method = result.get("projection_method")
            complete = method in ("complete_container", "complete_tar")
            seen, logical = report["sample_bytes"], package["logical_bytes"]
            bands = result["bands"]
            require(
                result["roundtrip_sha256"] == report["sample_sha256"]
                and recovery.sha_text(report["sample_sha256"])
                and 0 < result["input_bytes"] == seen <= logical
                and all(
                    key in bands
                    and 0 < bands[key]["input_bytes"] <= group["bytes"]
                    and (
                        composition.stream_coverage(bands[key]["input_bytes"], group["bytes"])
                        if method is not None
                        else bands[key]["encoded_payload_bytes"] > 0
                    )
                    for key, group in report["population"]["groups"].items()
                    if group["bytes"]
                ),
                "MEASUREMENT",
                "Saved sample has incomplete coverage",
            )
            if result.get("recorded_layout"):
                require(
                    layout
                    and method is None
                    and layout["forecast_encoded_bytes"] == result.get("forecast_encoded_bytes"),
                    "MEASUREMENT",
                    "Saved container layout is inconsistent",
                )
                # Archived byte lengths take precedence over any partial trial.
                continue
            if method is not None:
                container = package["codec"] in recovery.CONTAINER_METHODS
                framed = result.get("framed_input_bytes")
                length = framed if package["codec"] == "none" else result.get("output_bytes")
                require(
                    report["total_files"] == package["file_count"]
                    and sum(b["input_bytes"] for b in bands.values()) == seen
                    and sum(b["files"] for b in bands.values()) == report["sampled_files"]
                    and (seen == logical or package["codec"] != "none")
                    and (
                        container
                        or (
                            type(framed) is int
                            and framed % 10240 == 0
                            and seen < framed <= seen + 2 * 1024**2
                            and recovery.sha_text(result.get("framed_roundtrip_sha256"))
                        )
                    )
                    and type(length) is int
                    and 0 < length <= 2 * seen + 4 * 1024**2,
                    "MEASUREMENT",
                    "Saved stream measurement is inconsistent",
                )
                projection = composition.stream_projection(
                    length, seen, logical, container=container
                )
                require(
                    all(result.get(k) == v for k, v in projection.items()),
                    "MEASUREMENT",
                    "Saved stream projection is inconsistent",
                )
                reason = (
                    "All payload bytes and member names were covered. A different source or encoder can change the output."
                    if complete
                    else "Observed portions in archive order. Unread content and framing may differ."
                )
            else:
                projection = composition.project(
                    report["population"],
                    package["codec"],
                    dialect,
                    result["bands"],
                    level=package["level"],
                )
                require(
                    report["format"] == "ArchivistSample/2"
                    or projection["forecast_encoded_bytes"] == result.get("forecast_encoded_bytes"),
                    "MEASUREMENT",
                    "Saved sample projection is inconsistent",
                )
                reason = "Reviewed sample of the same frozen membership and recipe. Unread regions and framing can differ."
            estimate = {
                **projection,
                "basis": "SAMPLED",
                "reason": reason,
                "sample_id": report["id"],
                "sample_count": 1,
                "sample_logical_bytes": report["sample_bytes"],
                "sampled_files": report["sampled_files"],
                "sample_fraction": report["sample_bytes"] / package["logical_bytes"],
            }
            # A later comparison on a small sample should not replace a complete
            # measurement of the same membership, writer profile and recipe.
            if complete:
                return estimate
            if partial is None or (estimate["sample_logical_bytes"], estimate["sampled_files"]) > (
                partial["sample_logical_bytes"],
                partial["sampled_files"],
            ):
                partial = estimate
    return partial


def _observed_container(store, package):
    row = store.one("SELECT report FROM measurements WHERE id=?", (_container_key(store, package),))
    if row:
        report = json.loads(row["report"])
        require(
            report.get("format") == _measurement_format(package)
            and report.get("logical_id") == package["logical_id"]
            and recovery.sha_text(report.get("artifact_sha256"))
            and type(report.get("artifact_bytes")) is int
            and report["artifact_bytes"] > 0,
            "MEASUREMENT",
            "Invalid container measurement",
        )
        return report
    return None


def _plain_tar(store, package, dialect, basis, progress):
    """Use recorded padding and the path component of the planner's allowance."""
    from .inventory import tar_cost
    from .planning import PACKAGE_OVERHEAD

    members = package["file_count"] + package["dir_count"]
    padded = package["logical_bytes"] + sum(group["padding"] for group in basis["groups"].values())
    headers = members * (1536 if dialect == "pax" else 512)
    # tar_cost reserves extra path blocks beyond the normal header. Subtract
    # the fixed reserve, keeping the variable part as a long-name estimate.
    # PAX keys, numeric records and names near a block edge can still differ.
    if dialect == "pax":
        normal = PACKAGE_OVERHEAD + padded + members * tar_cost(0, 80)
        headers += max(0, package["estimated_bytes"] - normal)
    elif dialect == "gnu":
        # GNU adds an auxiliary header for names exceeding the fixed field.
        # Only GNU needs actual path lengths even for ordinary short trees.
        prefix = len(_namespace(store, package).encode()) + 1
        with membership.ordered(store, package["plan_id"], package["id"]) as rows:
            for row in rows:
                progress.check()
                width = prefix + len(store.observed_path(row).encode())
                if width > 100:
                    headers += 512 + (width // 512 + 1) * 512
    size = padded + headers + 1024
    size += -size % 10240
    return dict(
        forecast_encoded_bytes=size,
        projected_framed_groups_bytes=0,
        projected_data_bytes=package["logical_bytes"],
        assumed_framing_bytes=size - package["logical_bytes"],
        reason="Recorded lengths, TAR headers, padding and end records. Long names can change framing.",
    )


def _estimate(store, package, profile, policy, history, p):
    p.check()
    layout = None
    if (
        package["kind"] == "data"
        and profile == recovery.BASE_PROFILE
        and package["codec"] in composition.STORED
    ):
        basis, layout = composition.stored_layout(
            store, package, _namespace(store, package), package["codec"], p
        )
    else:
        basis = composition.lookup(store, package, p)
    key = package["codec"], package["level"], profile, basis["class"], policy.headers(package)
    candidates = history(key, package) if package["kind"] == "data" else ()
    samples = logical = encoded = tar = 0
    low, high = math.inf, 0.0
    exact = None
    comparison = {}
    for item, report in candidates:
        if not (
            item.logical_bytes <= package["logical_bytes"] * 16
            and package["logical_bytes"] <= item.logical_bytes * 16
        ):
            continue
        if report.get("logical_id") == package["logical_id"] and report.get(
            "namespace"
        ) == _namespace(store, package):
            exact = item.encoded_bytes
            comparison = _validated_check(report, exact)
            break
        if composition.similar(basis, report.get("data_basis", {})):
            samples += 1
            logical += item.logical_bytes
            encoded += item.encoded_bytes
            tar += item.tar_bytes
            ratio = item.ratio
            low, high = min(low, ratio), max(high, ratio)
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
        "sample_count": 0,
        "reason": "No applicable baseline projection. Showing the planning allowance.",
        "capacity_guarantee": False,
    }
    baseline = package["kind"] == "data" and profile == recovery.BASE_PROFILE
    if baseline and package["codec"] in recovery.CONTAINER_METHODS:
        observed = _observed_container(store, package)
        if observed:
            exact = observed["artifact_bytes"]
            comparison = _validated_check(observed, exact)
    trial = (
        _sample(store, package, basis, policy.tar_format, layout)
        if baseline and exact is None
        else None
    )
    if exact is not None:
        value.update(
            basis="CALIBRATED",
            forecast_encoded_bytes=exact,
            sample_count=1,
            exact_observation=True,
            **comparison,
            reason="Verified build of the same observation, paths and setting. A new build can differ.",
        )
    elif layout and (not trial or trial.get("projection_method") != "complete_container"):
        value.update(
            **layout,
            basis="RECORDED",
            reason="Calculated from each recorded path, file size and the current container layout. No source content is required.",
        )
    elif trial:
        value.update(trial)
    elif profile == recovery.BASE_PROFILE and package["codec"] == "none":
        value.update(_plain_tar(store, package, policy.headers(package), basis, p))
    elif samples and package["codec"] != "none":
        ratio = encoded / tar
        decoded = (
            composition.project(basis, "none", policy.tar_format)["forecast_encoded_bytes"]
            if baseline
            else upper
        )
        value.update(
            basis="CALIBRATED",
            sample_count=samples,
            reason="Verified builds with matching parameters and overlapping file mix",
            forecast_encoded_bytes=math.ceil(decoded * ratio),
            observed_ratio_range=[low, high],
            weighted_ratio=ratio,
            observed_projection_bytes=[math.floor(decoded * low), math.ceil(decoded * high)],
            sample_logical_bytes=logical,
            sample_tar_bytes=tar,
            sample_encoded_bytes=encoded,
        )
    elif baseline:
        value.update(composition.project(basis, package["codec"], policy.tar_format))
        value["reason"] = (
            "Assumed ratios by extension and size plus framing. No measured evidence for level differences. Sample before choosing."
        )
    return value


def plan_projection(store, plan_id, progress=None):
    """Summarise a whole plan through one ordered cursor, including every page."""
    from .planning import Policy

    p = progress or Progress()
    policy = Policy(**json.loads(store.need("plans", plan_id)["policy"]))
    with _history(store, p) as (_, history):
        return _project(store, plan_id, policy, history, p)


def _project(store, plan_id, policy, history, p):
    from . import staging_space

    controls = staging_space.Controls(store, plan_id, outer_depth=policy.outer_depth)
    projected = budget = reserved = logical = sampled = files = control_rows = 0
    counts = {"assumed": 0, "sampled": 0, "verified": 0, "history": 0, "metadata": 0, "recorded": 0}
    stored = {"text": 0, "compressed": 0, "unknown": 0}
    encoded = 0
    for package in store.db.execute(
        "SELECT * FROM packages WHERE plan_id=? ORDER BY id", (plan_id,)
    ):
        row = _estimate(store, package, recovery.BASE_PROFILE, policy, history, p)
        key = "assumed"
        if package["kind"] != "data":
            key = "metadata"
        elif row.get("exact_observation"):
            key = "verified"
        elif row["basis"] == "RECORDED":
            key = "recorded"
        elif row["basis"] == "CALIBRATED":
            key = "history"
        elif row["basis"] == "SAMPLED":
            key = "sampled"
            sampled += row["sample_logical_bytes"]
        # Use the same population already priced above. No probes of media,
        # new file opens, extra history rows or additional membership walks.
        if package["kind"] == "data":
            if package["codec"] in ("none", "zip-store", "7z-copy"):
                for family, amount in row["data_basis"]["class_bytes"].items():
                    stored[family] += amount
            else:
                encoded += package["logical_bytes"]
        counts[key] += 1
        logical += package["logical_bytes"]
        files += package["file_count"]
        projected += row["forecast_encoded_bytes"]
        budget += row["estimated_artifact_bytes"]
        reserved += capacity.estimated_footprint(package)["package_bytes"]
        control_rows += controls.row(package)
    # An illustration restricted to stored text. Treat every other byte,
    # including framing, as unchanged. Never feed this into an allowance.
    text = min(stored["text"], projected)
    return dict(
        drive_scenarios=dict(
            stored_payload_bytes=stored,
            software_compressed_input_bytes=encoded,
            native_archive_bytes=projected,
            text_only=[
                dict(
                    ratio=rate / 10, archive_bytes=projected - text + (10 * text + rate - 1) // rate
                )
                for rate in (15, 20, 25)
            ]
            if text
            else [],
            measured=False,
            affects_capacity=False,
        ),
        archive_projection_bytes=projected,
        archive_budget_bytes=budget,
        staging_allowance_bytes=reserved + controls.reserve(control_rows),
        logical_bytes=logical,
        files=files,
        packages=sum(counts.values()),
        evidence=counts,
        sampled_payload_bytes=sampled,
        history_truncated=False,
        capacity_guarantee=False,
    )


def estimates(
    store: Store,
    plan_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
    package_id: str | None = None,
    preservation: str = "logical-files-v1",
    progress: Progress | None = None,
) -> dict[str, Any]:
    page, p = Page(limit, offset), progress or Progress()
    from .planning import Policy

    policy = Policy(**json.loads(store.need("plans", plan_id)["policy"]))
    where, keys = "plan_id=?", (plan_id,)
    if package_id is not None:
        require(isinstance(package_id, str) and package_id, "ARGUMENTS", "Choose one package")
        where, keys = "plan_id=? AND id=?", (plan_id, package_id)
    total = store.db.execute("SELECT COUNT(*) FROM packages WHERE " + where, keys).fetchone()[0]
    require(package_id is None or total, "NOT_FOUND", "Package not found in this plan")
    require(
        preservation in (recovery.BASE_PROFILE, recovery.XATTR_PROFILE) + recovery.NATIVE_PROFILES,
        "PRESERVATION",
        "Unknown preservation profile",
    )
    profile = preservation
    rows = []
    with _history(store, p) as (samples, history):
        for package in store.db.execute(
            "SELECT * FROM packages WHERE " + where + " ORDER BY id LIMIT ? OFFSET ?",
            (*keys, page.limit, page.offset),
        ):
            rows.append(_estimate(store, package, profile, policy, history, p))
    return {
        "format": "ArchivistEstimates/1",
        "plan_id": plan_id,
        "rows": rows,
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
        "history_samples": samples,
        "history_truncated": False,
        "history_limit": None,
        "sample_match": "Same verified package, then matching reviewed sample, then verified TAR history with matching method, level, profile, headers and class, at least half the byte mix in common and size within 16x",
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
        # SQLite promotes an overflowing product to REAL before SUM or ORDER BY.
        # Native integers sort before the canonical big-endian wide byte counts.
        db.create_function(
            "redundancy", 2, lambda size, copies: quantities.encode(size * (copies - 1))
        )
        db.create_aggregate("ap2_sum", 1, quantities.ByteSum)
        grouped = (
            "SELECT sha,size,COUNT(*) copies,COUNT(DISTINCT package) packages,"
            "redundancy(size,COUNT(*)) savings FROM content "
            "GROUP BY sha,size HAVING COUNT(*)>1"
        )
        summary = db.execute(
            "SELECT COUNT(*),COALESCE(SUM(copies-1),0),COALESCE(ap2_sum(savings),0) FROM ("
            + grouped
            + ")"
        ).fetchone()
        groups = []
        for row in db.execute(
            grouped + " ORDER BY savings DESC,sha,size LIMIT ? OFFSET ?",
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
                    "redundant_logical_bytes": quantities.decode(row["savings"]),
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
            "redundant_logical_bytes": quantities.decode(summary[2]),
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
