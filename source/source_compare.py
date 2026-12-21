"""A reviewed, additional original-content pass against a recorded stage generation."""

from __future__ import annotations

from contextlib import closing
from itertools import zip_longest
import json
import os
from pathlib import Path
import time

from . import artifacts, build_history, build_rebind, membership, recovery
from .util import (
    CHUNK,
    Problem,
    canonical,
    digest,
    no_links,
    now,
    regular_source,
    require,
    root_identity,
)

FORMAT = "ArchivistSourceComparison/1"
OUTCOMES = ("matched", "changed", "missing", "inaccessible", "unstable", "unchecked")


def _check_root(source):
    try:
        path = no_links(Path(source["root"]))
        require(path.is_dir(), "SOURCE_OFFLINE", "Reconnect the selected source", root=str(path))
        actual = root_identity(path)
    except (OSError, Problem) as exc:
        raise Problem(
            "SOURCE_OFFLINE", "Cannot open the selected source root", root=source["root"]
        ) from exc
    require(
        actual == source["identity"],
        "SOURCE_ROOT_CHANGED",
        "Source identity changed. Check the binding before comparing.",
        root=str(path),
    )
    return path


def _generation(store, build_id, progress):
    build = store.need("builds", build_id)
    build_rebind.require_idle(store, build_id)
    root = no_links(Path(build["path"]))
    proof = recovery.validate_kit(root, progress=progress.recovery_callback())
    index = proof["index"]
    plan = store.need("plans", build["plan_id"])
    require(
        index.get("build_id") == build_id
        and index.get("plan_id") == plan["id"]
        and index.get("plan_fingerprint") == plan["fingerprint"]
        and index.get("collection_id")
        == store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        "COMPARE_STAGE",
        "The staged catalogue does not belong to this recorded build and plan",
    )
    anchor = build_history.validate(store, index, proof["catalogue_sha256"])
    require(anchor is not None, "COMPARE_STAGE", "No accepted staging generation is recorded")
    return root, proof, anchor["generation"]


def _selected(index, packages):
    if packages is None:
        return index["packages"]
    require(
        isinstance(packages, list)
        and packages
        and all(isinstance(v, str) and v for v in packages)
        and len(set(packages)) == len(packages),
        "COMPARE_SCOPE",
        "Select distinct package IDs or omit the selection for all staged packages",
    )
    wanted = set(packages)
    refs = [r for r in index["packages"] if r["package_id"] in wanted]
    require(
        len(refs) == len(wanted),
        "COMPARE_SCOPE",
        "A requested package is absent from the staged generation",
    )
    return refs


def _resume(store, op, binding):
    previous = store.one(
        "SELECT state,result FROM operations WHERE id=? AND kind='compare_source'", (op,)
    )
    require(
        previous
        # After a process exit, the next writer marks RUNNING as INTERRUPTED
        # under the workspace lock. Execution repeats review after that fence.
        and previous["state"] in ("RUNNING", "INTERRUPTED", "CANCELLED", "PAUSED")
        and previous["result"],
        "COMPARE_RESUME",
        "Choose a stopped comparison with a saved cursor",
    )
    report = json.loads(previous["result"])
    require(
        report.get("format") == FORMAT
        and report.get("binding_sha256") == binding
        and report.get("state") == "INCOMPLETE"
        and report.get("cursor"),
        "COMPARE_RESUME",
        "The saved scope, generation or original binding differs. Review a new comparison.",
    )
    return report


def review(store, progress, build_id, packages=None, resume_from=None):
    """Validate the seal chain and selected manifests without opening source files."""
    root, proof, generation = _generation(store, build_id, progress)
    index = proof["index"]
    refs = _selected(index, packages)
    plan_id = index["plan_id"]
    sources = {}
    staged = {(s["snapshot_id"], s["namespace"], s["source_id"]) for s in index["sources"]}
    for ref in refs:
        progress.check()
        package = store.one(
            "SELECT * FROM packages WHERE plan_id=? AND id=?", (plan_id, ref["package_id"])
        )
        require(package is not None, "COMPARE_STAGE", "Unknown staged package")
        sid = package["snapshot_id"]
        if sid not in sources:
            row = store.one(
                """SELECT s.id,s.root,s.identity,ps.namespace,sn.provenance
              FROM plan_sources ps JOIN snapshots sn ON sn.id=ps.snapshot_id
              JOIN sources s ON s.id=sn.source_id WHERE ps.plan_id=? AND ps.snapshot_id=?""",
                (plan_id, sid),
            )
            require(
                row and (sid, row["namespace"], row["id"]) in staged,
                "COMPARE_STAGE",
                "Staged source namespace differs",
            )
            identity = json.loads(row["identity"])
            require(
                not identity.get("unbound"), "SOURCE_UNBOUND", "Bind the original before comparing"
            )
            sources[sid] = {
                "snapshot_id": sid,
                "source_id": row["id"],
                "namespace": row["namespace"],
                "root": row["root"],
                "identity": {k: identity.get(k) for k in ("platform", "device", "inode")},
                "scan_hashed": bool(json.loads(row["provenance"]).get("hash_files")),
                "files": 0,
                "logical_bytes": 0,
            }
        receipt, _, _ = recovery.validate_receipt(
            root, ref, progress.recovery_callback(), hash_payload=False
        )
        source = sources[sid]
        require(
            receipt.get("verification") == "DECODE_VERIFIED"
            and receipt["plan_id"] == plan_id
            and receipt["logical_package_id"] == package["logical_id"]
            and receipt["source_namespace"] == source["namespace"]
            and receipt["member_count"] == package["file_count"] + package["dir_count"]
            and receipt["logical_bytes"] == package["logical_bytes"],
            "COMPARE_STAGE",
            "Receipt does not match the frozen package",
            package_id=package["id"],
        )
        source["files"] += package["file_count"]
        source["logical_bytes"] += package["logical_bytes"]
    sources = {k: s for k, s in sources.items() if s["files"]}
    require(
        sources,
        "COMPARE_SCOPE",
        "Choose at least one staged data package. Directory metadata is outside content comparison.",
    )
    for source in sources.values():
        _check_root(source)
    scope = {
        "format": FORMAT,
        "build_id": build_id,
        "plan_id": plan_id,
        "plan_fingerprint": index["plan_fingerprint"],
        "generation": generation,
        "catalogue_sha256": proof["catalogue_sha256"],
        "seal_sha256": proof["seal_sha256"],
        "stage": str(root),
        "stage_identity": root_identity(root),
        "scope": index["scope"] if len(refs) == len(index["packages"]) else "PARTIAL_PLAN",
        "selected_packages": len(refs),
        "available_packages": len(index["packages"]),
        "selection_sha256": digest(refs),
        "packages": sorted(packages) if packages is not None else None,
        "sources": list(sources.values()),
    }
    scope["excluded_observations"] = index.get("excluded_observations")
    binding = digest(scope)
    prior = _resume(store, resume_from, binding) if resume_from is not None else None
    for source in sources.values():
        history = prior["per_source"][source["snapshot_id"]] if prior else None
        for key in ("files", "logical_bytes"):
            skipped = (
                0 if history is None else history["prior_" + key] + history["processed_" + key]
            )
            require(
                0 <= skipped <= source[key], "COMPARE_RESUME", "Invalid earlier comparison counts"
            )
            source["prior_" + key] = skipped
            source["remaining_" + key] = source[key] - skipped
    require(
        any(s["remaining_files"] for s in sources.values()),
        "COMPARE_RESUME",
        "All selected files were already visited. Start a fresh comparison.",
    )
    scope.update(
        binding_sha256=binding,
        resume_from=resume_from,
        cursor=prior["cursor"] if prior else None,
        files=sum(s["remaining_files"] for s in sources.values()),
        estimated_source_bytes=sum(s["remaining_logical_bytes"] for s in sources.values()),
        effect="Read selected current files once against staged SHA-256 manifests. Save a separate result in this workspace. No archive payload readback, metadata comparison or search for added files.",
    )
    return {**scope, "approval": digest(scope)}


def _signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _compare_file(root, relative, entry, progress, report):
    try:
        with regular_source(root, relative) as (stream, opened):
            if getattr(opened, "st_file_attributes", 0) & (
                0x400 | 0x1000 | 0x4000 | 0x40000 | 0x400000
            ):
                return "inaccessible", "SOURCE_ATTRIBUTE"
            if opened.st_size != entry["size"]:
                return "changed", "SIZE"
            reader = artifacts.HashReader(stream, progress, relative)
            try:
                while reader.done < entry["size"]:
                    if not reader.read(min(CHUNK, entry["size"] - reader.done)):
                        return "unstable", "SHORT_READ"
            finally:
                report["source_bytes_read"] += reader.done
            if _signature(opened) != _signature(os.fstat(stream.fileno())):
                return "unstable", "CHANGED_DURING_READ"
            if reader.hash.hexdigest() != entry["sha256"]:
                return "changed", "SHA256"
            return "matched", None
    except FileNotFoundError:
        return "missing", "NOT_FOUND"
    except OSError as exc:
        return "inaccessible", type(exc).__name__
    except Problem as exc:
        if exc.code == "MISSING_PATH":
            return "missing", "NOT_FOUND"
        if exc.code not in ("LINK_PATH", "NOT_REGULAR"):
            raise
        return "inaccessible", exc.code


def _members(store, review, package_id):
    """Close each bounded read transaction before updating the durable cursor."""
    after = 0
    while True:
        batch = store.rows(
            """SELECT n.id,n.size,n.sha256,n.kind,n.snapshot_id,n.eligible"""
            + membership._PACKAGE
            + "AND m.node_id>? AND n.id>? "
            + membership._ORDER
            + " LIMIT 256",
            (review["plan_id"], package_id, after - membership.MAX_SPAN + 1, after),
        )
        if not batch:
            return
        yield from batch
        after = batch[-1]["id"]


def _checkpoint(store, report):
    report["observed_until"] = now()
    changed = store.db.execute(
        "UPDATE operations SET updated=?,result=? WHERE id=? AND kind='compare_source' AND state='RUNNING'",
        (report["observed_until"], canonical(report).decode(), report["operation_id"]),
    )
    require(changed.rowcount == 1, "COMPARE_JOURNAL", "Comparison operation is no longer active")
    store.commit()


def _new_report(review, op):
    report = {k: v for k, v in review.items() if k not in ("approval", "effect", "sources")}
    report.update(
        state="INCOMPLETE",
        operation_id=op,
        started=now(),
        source_bytes_read=0,
        examples=[],
        files_by_outcome=dict.fromkeys(OUTCOMES, 0),
        bytes_by_outcome=dict.fromkeys(OUTCOMES, 0),
        per_source={
            s["snapshot_id"]: {**s, "processed_files": 0, "processed_logical_bytes": 0}
            for s in review["sources"]
        },
        archive_payload_verified=False,
        added_files_checked=False,
        metadata_compared=False,
        basis="Current regular-file contents against staged member SHA-256. Each file is observed separately. Earlier attempts are excluded from these results.",
    )
    report["files_by_outcome"]["unchecked"] = review["files"]
    report["bytes_by_outcome"]["unchecked"] = review["estimated_source_bytes"]
    return report


def _record(report, source, cursor, size, outcome, reason, path):
    source["processed_files"] += 1
    source["processed_logical_bytes"] += size
    for counts, n in ((report["files_by_outcome"], 1), (report["bytes_by_outcome"], size)):
        counts["unchecked"] -= n
        counts[outcome] += n
    if reason and len(report["examples"]) < 20:
        report["examples"].append(
            {
                **cursor,
                "name": path[:512],
                "truncated": len(path) > 512,
                "outcome": outcome,
                "reason": reason,
            }
        )
    report["cursor"] = cursor


def _compare(store, review, report, progress):
    root, proof, generation = _generation(store, review["build_id"], progress)
    require(
        proof["catalogue_sha256"] == review["catalogue_sha256"]
        and proof["seal_sha256"] == review["seal_sha256"]
        and root_identity(root) == review["stage_identity"]
        and generation == review["generation"],
        "COMPARE_STAGE",
        "Stage changed after approval",
    )
    refs = _selected(proof["index"], review["packages"])
    require(
        digest(refs) == review["selection_sha256"], "COMPARE_SCOPE", "Staged membership changed"
    )
    pending = review["cursor"]
    skip = {
        sid: [s["prior_files"], s["prior_logical_bytes"]] for sid, s in report["per_source"].items()
    }
    checkpoint = time.monotonic()
    processed = 0
    for ref in refs:
        progress.check()
        pid = ref["package_id"]
        receipt, _, manifest = recovery.validate_receipt(
            root, ref, progress.recovery_callback(), hash_payload=False
        )
        package = store.one(
            "SELECT * FROM packages WHERE plan_id=? AND id=?", (review["plan_id"], pid)
        )
        if package["kind"] == "directories":
            continue
        sid = package["snapshot_id"]
        source = report["per_source"][sid]
        path = _check_root(source)
        progress.phase("Compare current source", review["estimated_source_bytes"], "bytes")
        progress.update(report["source_bytes_read"])
        count = total = 0
        with closing(recovery.manifest_rows(manifest)) as entries:
            for entry, node in zip_longest(entries, _members(store, review, pid)):
                progress.check()
                require(
                    entry and node,
                    "COMPARE_SCOPE",
                    "Frozen package and staged manifest have different member counts",
                    package_id=pid,
                )
                relative = store.path(node["id"])
                require(
                    node["snapshot_id"] == sid
                    and node["eligible"]
                    and node["kind"] == entry["kind"] == "file"
                    and entry["name"] == source["namespace"] + "/" + relative
                    and entry["size"] == node["size"]
                    and (
                        node["sha256"] == entry["sha256"]
                        or (node["sha256"] is None and not source["scan_hashed"])
                    ),
                    "COMPARE_SCOPE",
                    "Staged content evidence differs from the selected inventory",
                    package_id=pid,
                    node_id=node["id"],
                )
                count += 1
                total += entry["size"]
                cursor = {"package_id": pid, "node_id": node["id"]}
                if pending:
                    skip[sid][0] -= 1
                    skip[sid][1] -= entry["size"]
                    if cursor == pending:
                        require(
                            not any(n for pair in skip.values() for n in pair),
                            "COMPARE_RESUME",
                            "Comparison checkpoint no longer reconciles",
                        )
                        pending = None
                    continue
                _check_root(source)
                outcome, reason = _compare_file(path, relative, entry, progress, report)
                _check_root(source)
                _record(report, source, cursor, entry["size"], outcome, reason, entry["name"])
                processed += 1
                if processed % 1024 == 0 or time.monotonic() - checkpoint >= 5:
                    _checkpoint(store, report)
                    checkpoint = time.monotonic()
        require(
            count == receipt["member_count"] and total == receipt["logical_bytes"],
            "COMPARE_SCOPE",
            "Manifest totals changed",
        )
        # Check the exact manifest again after streaming it. A result cannot
        # become final if its evidence was replaced during the comparison.
        recovery.validate_receipt(root, ref, progress.recovery_callback(), hash_payload=False)
    require(
        not pending
        and processed == review["files"]
        and report["bytes_by_outcome"]["unchecked"] == 0
        and all(
            s["processed_files"] == s["remaining_files"]
            and s["processed_logical_bytes"] == s["remaining_logical_bytes"]
            for s in report["per_source"].values()
        ),
        "COMPARE_SCOPE",
        "Comparison has unchecked members or an unresolved cursor",
    )
    final = recovery.validate_kit(root, progress=progress.recovery_callback())
    require(
        final["seal_sha256"] == review["seal_sha256"]
        and root_identity(root) == review["stage_identity"],
        "COMPARE_STAGE",
        "Stage changed during comparison",
    )
    progress.check()


def execute(store, review, progress):
    report = _new_report(review, progress.operation_id)
    _checkpoint(store, report)
    try:
        _compare(store, review, report, progress)
    except BaseException as exc:
        report["observed_until"] = now()
        # The outer operation journal owns rollback and preserves the primary error.
        exc.comparison_checkpoint = report
        raise
    outcomes = report["files_by_outcome"]
    report["observed_until"] = now()
    report["state"] = (
        "SOURCE_INDETERMINATE"
        if outcomes["inaccessible"] or outcomes["unstable"]
        else "SOURCE_DIFFERENCES"
        if outcomes["changed"] or outcomes["missing"]
        else "CONTINUATION_MATCH"
        if review["resume_from"]
        else "SOURCE_MATCH"
    )
    return report
