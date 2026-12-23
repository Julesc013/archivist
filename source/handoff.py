"""Portable, data-only plan handoffs and fresh local reconciliation.

The control stream is deliberately independent of AP20 and the workspace schema.
It contains no source bytes, executable code, jobs, destination grants or approvals.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

from . import compression, membership
from . import __version__, inventory, planning, preservation, recovery, selections, source_media
from .intent_files import checked_input
from .path_cache import PathCache
from .progress import Progress
from .recovery import publish_new
from .util import (
    Problem,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    no_links,
    now,
    require,
    root_identity,
    uid,
)

FORMAT = "ArchivistPortableHandoff/1"
BINDINGS = "ArchivistHandoffBindings/1"
FEATURES = ["complete-plan-v1", "local-reconciliation-v1"]
MAX_BYTES = 16 * 1024**3
MAX_RECORD = 1024 * 1024
MAX_RECORDS = 20_000_000
MAX_SOURCES = 256
MAX_PACKAGES = 1_000_000
PACKAGE_FIELDS = tuple(selections.FIELDS)
NODE_FIELDS = (
    "kind",
    "size",
    "mtime_ns",
    "ctime_ns",
    "mode",
    "attributes",
    "eligible",
    "sha256",
    "inferred",
    "digest",
)
COUNT_FIELDS = (
    "packages",
    "files",
    "directories",
    "excluded",
    "issues",
    "selected_packages",
    "selected_members",
    "selected_bytes",
)


def _check(condition, message, **details):
    require(condition, "HANDOFF_FORMAT", message, **details)


def _fields(value, expected):
    _check(isinstance(value, dict) and set(value) == set(expected), "Unexpected record fields")


def _string(value, limit=4096):
    return isinstance(value, str) and len(value) <= limit and "\0" not in value


def _identifier(value):
    return _string(value, 128) and bool(value) and not any(ord(c) < 32 for c in value)


def _sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _uint(value):
    return type(value) is int and 0 <= value < 2**63


def _path(value):
    # Portable relative evidence, not host path resolution. Ineligible names
    # can include backslashes or host-forbidden characters; they are not used
    # as filesystem paths by this reader. A member is looked up by SQL names.
    return _string(value, 32768) and (
        value == "" or all(part not in ("", ".", "..") for part in value.split("/"))
    )


def _options(preservation_profile, parity_percent, accept_exclusions):
    _check(
        preservation_profile in preservation.PROFILES
        and type(parity_percent) is int
        and 0 <= parity_percent <= 100
        and type(accept_exclusions) is bool,
        "Unsupported or invalid build options",
    )
    return {
        "preservation": preservation_profile,
        "parity_percent": parity_percent,
        "accept_exclusions": accept_exclusions,
    }


def _source_rows(store, plan_id):
    query = """SELECT ps.snapshot_id,ps.namespace,s.source_id,s.backend,s.completed,
        s.fingerprint,s.counts,so.label,so.root FROM plan_sources ps
        JOIN snapshots s ON s.id=ps.snapshot_id JOIN sources so ON so.id=s.source_id
        WHERE ps.plan_id=? ORDER BY ps.snapshot_id"""
    rows = []
    for row in store.db.execute(query, (plan_id,)):
        item = dict(row)
        counts = json.loads(item.pop("counts"))
        item["counts"] = {
            "observations": counts["observations"],
            "eligible_files": counts["eligible_files"] or 0,
            "eligible_dirs": store.db.execute(
                "SELECT COUNT(*) FROM observed_nodes WHERE snapshot_id=? AND kind='directory' AND eligible=1",
                (item["snapshot_id"],),
            ).fetchone()[0],
            "excluded": counts["excluded"] or 0,
            "issues": counts["issues"],
            "errors": counts["errors"],
        }
        rows.append(item)
        _check(len(rows) <= MAX_SOURCES, "Too many source observations")
    return rows


def review_export(
    store,
    plan_id,
    progress,
    criteria=None,
    preservation="logical-files-v1",
    parity_percent=0,
    accept_exclusions=False,
):
    plan = store.need("plans", plan_id)
    _check(
        _sha(plan["fingerprint"]) and plan["state"] in ("READY", "REVIEW", "BLOCKED"),
        "Only a finalized immutable plan can be exported",
    )
    selected = selections.create(store, plan_id, criteria or {}, progress)
    header = {
        "record": "header",
        "format": FORMAT,
        "required_features": FEATURES,
        "producer_version": __version__,
        "producer_host": sys.platform,
        "contains_payload": False,
        "grants_authority": False,
        "plan": {key: plan[key] for key in ("id", "label", "fingerprint", "parent_plan", "state")},
        "policy": json.loads(plan["policy"]),
        "sources": _source_rows(store, plan_id),
        "protection": source_media.read(store.root)["assignments"],
        "options": _options(preservation, parity_percent, accept_exclusions),
        "selection": {
            key: selected[key] for key in ("package_count", "package_digest", "metadata_count")
        },
    }
    _header(header)
    # The format exports every package, even for a partial selection.
    # The end record is outside the hashed record count.
    packages, largest = store.db.execute(
        "SELECT count(*),max(file_count+dir_count) FROM packages WHERE plan_id=?",
        (plan_id,),
    ).fetchone()
    _check(0 < packages <= MAX_PACKAGES, "Package count exceeds limit")
    _check(largest <= recovery.MAX_MEMBERS, "Package exceeds independent reader member limit")
    records = (
        1
        + packages
        + sum(s["counts"]["observations"] + s["counts"]["issues"] for s in header["sources"])
    )
    _check(records <= MAX_RECORDS, "Control stream exceeds record count limit", records=records)
    return header, selected


def _node(store, row):
    result = {key: row[key] for key in NODE_FIELDS}
    result["digest"] = inventory.node_digest(row).hex()
    result["path"] = store.observed_path(row)
    result["node_id"] = row["id"]
    result["snapshot_id"] = row["snapshot_id"]
    return result


def _records(store, header, selection, progress):
    plan_id = header["plan"]["id"]
    yield header
    sql, params = selections._query(store, plan_id, selection["criteria"])
    chosen = iter(store.db.execute(sql + "SELECT id FROM chosen ORDER BY id", params))
    current = next(chosen, None)
    for row in store.db.execute(
        """SELECT p.*,ps.namespace FROM packages p JOIN plan_sources ps
        ON ps.plan_id=p.plan_id AND ps.snapshot_id=p.snapshot_id
        WHERE p.plan_id=? ORDER BY p.id""",
        (plan_id,),
    ):
        selected = current is not None and current["id"] == row["id"]
        if selected:
            current = next(chosen, None)
        yield {
            "record": "package",
            **{key: row[key] for key in PACKAGE_FIELDS},
            "selected": selected,
        }
        with membership.ordered(store, plan_id, row["id"]) as member_rows:
            for node in member_rows:
                progress.check()
                yield {"record": "member", **_node(store, node)}
    _check(current is None, "Selection names a missing package")
    for source in header["sources"]:
        sid = source["snapshot_id"]
        for node in store.db.execute(
            "SELECT * FROM observed_nodes WHERE snapshot_id=? AND eligible=0 ORDER BY id", (sid,)
        ):
            yield {"record": "excluded", **_node(store, node)}
        for issue in store.db.execute(
            "SELECT snapshot_id,path,code,severity,detail FROM issues WHERE snapshot_id=? "
            "ORDER BY path,code,severity,id",
            (sid,),
        ):
            yield {"record": "issue", **dict(issue)}


def _header(value):
    _fields(
        value,
        (
            "record",
            "format",
            "required_features",
            "producer_version",
            "producer_host",
            "contains_payload",
            "grants_authority",
            "plan",
            "policy",
            "sources",
            "protection",
            "options",
            "selection",
        ),
    )
    _check(
        value["record"] == "header"
        and value["format"] == FORMAT
        and value["required_features"] == FEATURES
        and value["contains_payload"] is False
        and value["grants_authority"] is False
        and _identifier(value["producer_version"])
        and _identifier(value["producer_host"]),
        "Unknown control format, required features or authority claim",
    )
    p = value["plan"]
    _fields(p, ("id", "label", "fingerprint", "parent_plan", "state"))
    _check(
        _identifier(p["id"])
        and _string(p["label"])
        and _sha(p["fingerprint"])
        and (p["parent_plan"] is None or _identifier(p["parent_plan"]))
        and p["state"] in ("READY", "REVIEW", "BLOCKED"),
        "Invalid plan descriptor",
    )
    try:
        policy = planning.Policy(**value["policy"]).validate()
    except (TypeError, ValueError) as exc:
        raise Problem("HANDOFF_FORMAT", "Invalid plan policy") from exc
    _check(
        canonical(value["policy"]) == canonical(policy.record()),
        "Incomplete or noncanonical policy",
    )
    source_rows = value["sources"]
    _check(
        isinstance(source_rows, list) and 0 < len(source_rows) <= MAX_SOURCES,
        "Missing or excessive source observations",
    )
    ids, namespaces = set(), set()
    for row in source_rows:
        _fields(
            row,
            (
                "snapshot_id",
                "namespace",
                "source_id",
                "backend",
                "completed",
                "fingerprint",
                "label",
                "root",
                "counts",
            ),
        )
        _check(
            _identifier(row["snapshot_id"])
            and _identifier(row["source_id"])
            and _identifier(row["backend"])
            and _string(row["label"])
            and _string(row["root"])
            and bool(row["root"])
            and _sha(row["fingerprint"])
            and _string(row["completed"])
            and _identifier(row["namespace"])
            and re.fullmatch(r"[A-Za-z0-9._-]+", row["namespace"]) is not None
            and row["namespace"] not in (".", ".."),
            "Invalid source descriptor",
        )
        _check(
            row["snapshot_id"] not in ids and row["namespace"] not in namespaces,
            "Duplicate source or namespace",
        )
        ids.add(row["snapshot_id"])
        namespaces.add(row["namespace"])
        c = row["counts"]
        _fields(
            c, ("observations", "eligible_files", "eligible_dirs", "excluded", "issues", "errors")
        )
        _check(
            all(_uint(x) for x in c.values())
            and c["observations"] == c["eligible_files"] + c["eligible_dirs"] + c["excluded"]
            and c["errors"] <= c["issues"],
            "Invalid source observation totals",
        )
    roots = value["protection"]
    _check(
        isinstance(roots, list) and len(roots) <= source_media.MAX_ROOTS,
        "Invalid protected source designations",
    )
    recorded_roots = set()
    for item in roots:
        _fields(item, ("root", "identity"))
        _check(
            _string(item["root"]) and item["root"] and item["root"] not in recorded_roots,
            "Duplicate or invalid protected-source designation",
        )
        recorded_roots.add(item["root"])
        # The foreign identity is historical evidence only and is never passed to
        # the local policy validator or compared as if it were a native grant.
        _check(
            isinstance(item["identity"], dict) and len(canonical(item["identity"])) <= 64 * 1024,
            "Invalid historical identity evidence",
        )
    _fields(value["options"], ("preservation", "parity_percent", "accept_exclusions"))
    _options(
        value["options"]["preservation"],
        value["options"]["parity_percent"],
        value["options"]["accept_exclusions"],
    )
    sel = value["selection"]
    _fields(sel, ("package_count", "package_digest", "metadata_count"))
    _check(
        _uint(sel["package_count"])
        and 0 < sel["package_count"] <= MAX_PACKAGES
        and _uint(sel["metadata_count"])
        and sel["metadata_count"] <= sel["package_count"]
        and _sha(sel["package_digest"]),
        "Invalid selection evidence",
    )


def _record(data):
    _check(0 < len(data) <= MAX_RECORD and data.endswith(b"\n"), "Oversized or incomplete record")
    try:
        value = json.loads(data)
        _check(
            isinstance(value, dict) and canonical(value) + b"\n" == data,
            "Record must be canonical UTF-8 JSON with unique fields",
        )
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Problem("HANDOFF_FORMAT", "Malformed control record") from exc
    return value


class Validator:
    """Streaming grammar, plan fingerprint, membership and selection evidence."""

    def __init__(self, header):
        _header(header)
        self.header = header
        self.sources = {r["snapshot_id"]: r for r in header["sources"]}
        self.counts = dict.fromkeys(COUNT_FIELDS, 0)
        self.per_source = {
            sid: dict.fromkeys(("files", "directories", "excluded", "issues", "errors"), 0)
            for sid in self.sources
        }
        self.pending_locks = set(header["policy"].get("locked_packages", []))
        self.plan_hash = hashlib.sha256(canonical(header["policy"]))
        for sid in sorted(self.sources):
            r = self.sources[sid]
            self.plan_hash.update(canonical([sid, r["fingerprint"], r["namespace"]]))
        self.sel_hash = hashlib.sha256(b"ArchivistPackageSelectionMembers/1\n")
        self.selected_metadata = 0
        self.selected_sources, self.unselected_dirs = set(), set()
        self.package = None
        self.package_hash = None
        self.package_files = self.package_dirs = self.package_bytes = 0
        self.previous_package = ""
        self.previous_node = 0
        self.tail = False
        self.excluded_ids = {}
        self.records = 1

    def finish_package(self):
        if self.package is None:
            return
        p = self.package
        _check(
            self.package_files == p["file_count"]
            and self.package_dirs == p["dir_count"]
            and self.package_bytes == p["logical_bytes"]
            and self.package_hash.hexdigest() == p["logical_id"],
            "Package membership or logical digest differs",
            package=p["id"],
        )
        self.package = None

    def accept(self, value):
        self.records += 1
        _check(self.records <= MAX_RECORDS, "Control stream exceeds record count limit")
        record = value.get("record")
        if record == "package":
            self.finish_package()
            _fields(value, ("record", "selected", *PACKAGE_FIELDS))
            p = value
            sid = p["snapshot_id"]
            _check(
                not self.tail
                and isinstance(sid, str)
                and sid in self.sources
                and _identifier(p["id"])
                and p["id"] > self.previous_package
                and p["namespace"] == self.sources[sid]["namespace"]
                and p["kind"] in ("data", "directories")
                and p["codec"]
                in ("none", "gzip", "zstd") + recovery.TAR_FILTERS + recovery.CONTAINER_METHODS
                and (p["kind"] == "data" or p["codec"] == "none")
                and compression.valid_level(p["codec"], p["level"])
                and _string(p["anchor"], 32768)
                and _string(p["reason"])
                and _identifier(p["status"])
                and _sha(p["logical_id"])
                and all(
                    _uint(p[k])
                    for k in ("logical_bytes", "estimated_bytes", "file_count", "dir_count")
                )
                and 0
                < p["file_count"] + p["dir_count"]
                <= recovery.payload_member_limit(p["codec"])
                and type(p["selected"]) is bool,
                "Invalid or out-of-order package",
            )
            self.counts["packages"] += 1
            _check(self.counts["packages"] <= MAX_PACKAGES, "Package count exceeds limit")
            if p["kind"] == "data":
                self.pending_locks.discard(p["id"])
            self.previous_package = p["id"]
            self.package = p
            self.package_hash = hashlib.sha256(sid.encode())
            self.package_files = self.package_dirs = self.package_bytes = self.previous_node = 0
            self.plan_hash.update(
                canonical(
                    [p["id"], p["logical_id"], p["codec"], p["level"], p["anchor"], p["reason"]]
                )
            )
            if p["selected"]:
                self.sel_hash.update(canonical([p[k] for k in PACKAGE_FIELDS]) + b"\n")
                self.counts["selected_packages"] += 1
                self.selected_sources.add(sid)
                self.selected_metadata += p["kind"] == "directories"
            elif p["kind"] == "directories":
                self.unselected_dirs.add(sid)
            return
        if record == "issue":
            self.finish_package()
            self.tail = True
            _fields(value, ("record", "snapshot_id", "path", "code", "severity", "detail"))
            sid = value["snapshot_id"]
            _check(
                isinstance(sid, str)
                and sid in self.sources
                and _string(value["path"], 32768)
                and _identifier(value["code"])
                and _identifier(value["severity"])
                and _string(value["detail"], 65536),
                "Invalid issue evidence",
            )
            self.counts["issues"] += 1
            self.per_source[sid]["issues"] += 1
            self.per_source[sid]["errors"] += value["severity"] == "error"
            return
        _check(record in ("member", "excluded"), "Unrecognized control record")
        _fields(value, ("record", "snapshot_id", "path", "node_id", *NODE_FIELDS))
        sid = value["snapshot_id"]
        _check(
            isinstance(sid, str)
            and sid in self.sources
            and _uint(value["node_id"])
            and value["node_id"] > 0
            and _path(value["path"])
            and value["kind"] in ("file", "directory", "link", "special")
            and _uint(value["size"])
            and all(
                x is None or type(x) is int
                for x in (value["mtime_ns"], value["ctime_ns"], value["mode"])
            )
            and _uint(value["attributes"])
            and type(value["inferred"]) is int
            and value["inferred"] in (0, 1)
            and _sha(value["digest"])
            and (value["sha256"] is None or _sha(value["sha256"]))
            and type(value["eligible"]) is int
            and value["eligible"] == (record == "member"),
            "Invalid inventory member evidence",
        )
        if record == "excluded":
            self.finish_package()
            self.tail = True
            _check(value["node_id"] > self.excluded_ids.get(sid, 0), "Duplicate excluded node")
            self.excluded_ids[sid] = value["node_id"]
            self.counts["excluded"] += 1
            self.per_source[sid]["excluded"] += 1
            return
        p = self.package
        _check(
            p is not None
            and sid == p["snapshot_id"]
            and value["node_id"] > self.previous_node
            and value["kind"] == ("file" if p["kind"] == "data" else "directory"),
            "Unexpected or out-of-order package member",
        )
        self.previous_node = value["node_id"]
        self.package_hash.update(canonical([value["path"], value["digest"]]))
        kind = "files" if value["kind"] == "file" else "directories"
        self.counts[kind] += 1
        self.per_source[sid][kind] += 1
        self.package_files += kind == "files"
        self.package_dirs += kind == "directories"
        size = value["size"] if kind == "files" else 0
        self.package_bytes += size
        if p["selected"]:
            self.counts["selected_members"] += 1
            self.counts["selected_bytes"] += size

    def finish(self):
        self.finish_package()
        _check(not self.pending_locks, "Missing locked payload package")
        _check(
            self.plan_hash.hexdigest() == self.header["plan"]["fingerprint"],
            "Plan fingerprint differs",
        )
        sel = self.header["selection"]
        _check(
            self.counts["selected_packages"] == sel["package_count"]
            and self.selected_metadata == sel["metadata_count"]
            and self.sel_hash.hexdigest() == sel["package_digest"]
            and not (self.selected_sources & self.unselected_dirs),
            "Complete selection digest, counts or directory-metadata closure differ",
        )
        for sid, observed in self.per_source.items():
            expected = self.sources[sid]["counts"]
            _check(
                observed
                == {
                    "files": expected["eligible_files"],
                    "directories": expected["eligible_dirs"],
                    "excluded": expected["excluded"],
                    "issues": expected["issues"],
                    "errors": expected["errors"],
                },
                "Incomplete source coverage",
                snapshot_id=sid,
            )
        return self.counts


def inspect(path, progress=None, visitor=None):
    """Inspect the entire stream without probing source paths or opening a workspace."""
    progress = progress or Progress()
    path = no_links(Path(path))
    hasher = hashlib.sha256()
    total = 0
    with checked_input(path, MAX_BYTES, code="HANDOFF_FORMAT", nonempty=True) as (stream, before):
        progress.phase("Read portable control evidence", before.st_size, "bytes")

        def line():
            nonlocal total
            progress.check()
            data = stream.readline(MAX_RECORD + 1)
            total += len(data)
            _check(total <= MAX_BYTES, "Control stream exceeds byte limit")
            if total % (1024 * 1024) < len(data):
                progress.update(total)
            return data

        data = line()
        header = _record(data)
        validator = Validator(header)
        hasher.update(data)
        while True:
            data = line()
            _check(bool(data), "Missing completion record")
            value = _record(data)
            if value.get("record") == "end":
                _fields(value, ("record", "counts", "records", "sha256"))
                counts = validator.finish()
                _check(
                    canonical(value["counts"]) == canonical(counts)
                    and value["records"] == validator.records
                    and value["sha256"] == hasher.hexdigest(),
                    "Handoff record count or stream digest differs",
                )
                _check(not stream.read(1), "Unexpected content after completion record")
                break
            validator.accept(value)
            hasher.update(data)
            if visitor is not None:
                visitor(value)
        _check(total == before.st_size, "Handoff length changed while reading")
    progress.update(total)
    return {
        "format": FORMAT,
        "path": str(path),
        "header": header,
        "counts": counts,
        "records": validator.records,
        "sha256": hasher.hexdigest(),
        "bytes": total,
        "contains_payload": False,
        "execution_approved": False,
        "state": "INSPECTED",
    }


def export(
    store,
    plan_id,
    output,
    progress,
    criteria=None,
    preservation="logical-files-v1",
    parity_percent=0,
    accept_exclusions=False,
    _checked_header=None,
):
    header, receipt = review_export(
        store, plan_id, progress, criteria, preservation, parity_percent, accept_exclusions
    )
    require(
        _checked_header is None or _checked_header == header,
        "HANDOFF_CHANGED",
        "Portable plan or source policy changed after reviewed export",
    )
    target = no_links(Path(output), missing_ok=True)
    require(
        not target.exists() and target.parent.is_dir(),
        "HANDOFF_TARGET",
        "Choose a new export file under an existing directory",
    )
    partial = target.with_name("." + target.name + ".partial-" + uid("handoff"))
    hasher = hashlib.sha256()
    validator = Validator(header)
    total = 0
    progress.phase("Export complete plan membership", None, "records")
    with partial.open("xb") as out:
        for value in _records(store, header, receipt, progress):
            progress.check()
            if value is not header:
                validator.accept(value)
            data = canonical(value) + b"\n"
            _check(len(data) <= MAX_RECORD, "Control record exceeds bound")
            total += len(data)
            _check(total <= MAX_BYTES, "Control stream exceeds byte limit")
            out.write(data)
            hasher.update(data)
            if validator.records % 1024 == 0:
                progress.update(validator.records)
        counts = validator.finish()
        end = (
            canonical(
                {
                    "record": "end",
                    "counts": counts,
                    "records": validator.records,
                    "sha256": hasher.hexdigest(),
                }
            )
            + b"\n"
        )
        _check(total + len(end) <= MAX_BYTES, "Control stream exceeds byte limit")
        out.write(end)
        out.flush()
        os.fsync(out.fileno())
    checked = inspect(partial, progress)
    require(checked["sha256"] == hasher.hexdigest(), "HANDOFF_READBACK", "Export readback differs")
    progress.check()
    publish_new(partial, target)
    fsync_dir(target.parent)
    return {**checked, "path": str(target), "state": "EXPORTED"}


def _bindings(header, bindings):
    _fields(bindings, ("format", "sources", "protection"))
    _check(bindings["format"] == BINDINGS, "Unsupported local binding format")
    mapped = {}
    expected = {row["snapshot_id"] for row in header["sources"]}
    _check(
        isinstance(bindings["sources"], list) and len(bindings["sources"]) == len(expected),
        "Bind every historical source observation explicitly",
    )
    for item in bindings["sources"]:
        _fields(item, ("snapshot_id", "root"))
        sid = item["snapshot_id"]
        _check(
            isinstance(sid, str)
            and sid in expected
            and sid not in mapped
            and _string(item["root"])
            and Path(item["root"]).is_absolute(),
            "Unknown or duplicate source mapping; use absolute receiving-host paths",
        )
        mapped[sid] = str(no_links(Path(item["root"])))
        _check(Path(mapped[sid]).is_dir(), "Each source mapping must be an existing directory")
    historical = {row["root"] for row in header["protection"]}
    _check(
        isinstance(bindings["protection"], list) and len(bindings["protection"]) == len(historical),
        "Place every historical protected-source designation on current local media",
    )
    protected = {}
    for item in bindings["protection"]:
        _fields(item, ("original_root", "root"))
        old = item["original_root"]
        _check(
            isinstance(old, str)
            and old in historical
            and old not in protected
            and _string(item["root"])
            and Path(item["root"]).is_absolute(),
            "Missing, duplicate or unknown protected-source mapping",
        )
        protected[old] = str(no_links(Path(item["root"])))
        _check(
            Path(protected[old]).is_dir(), "A protected source must be available for current review"
        )
    # When the producing plan explicitly designated media, conservatively protect
    # every mapped source as well. Never guess cross-driver volume associations
    # from a foreign path, filesystem label, UUID or native identity.
    roots = sorted(set(protected.values()) | (set(mapped.values()) if protected else set()))
    _check(len(roots) <= source_media.MAX_ROOTS, "Receiving protection exceeds the supported bound")
    return mapped, roots


def prepare_bind(path, bindings, workspace, progress=None, expected_digest=None):
    """Required pre-bootstrap read-only validation; also used during execution."""
    report = inspect(path, progress)
    _check(
        expected_digest is None or report["sha256"] == expected_digest,
        "Portable handoff changed after inspection",
    )
    mapped, roots = _bindings(report["header"], bindings)
    workspace = no_links(Path(workspace), missing_ok=True)
    for root in list(mapped.values()) + roots + [report["path"]]:
        require(
            disjoint(Path(root), workspace),
            "HANDOFF_PROTECTION",
            "Receiving control storage must be separate from all inputs and mapped sources",
            source=root,
            workspace=str(workspace),
        )
    current = source_media.read(workspace)
    if current != source_media.empty():
        require(
            set(roots) <= {item["root"] for item in current["assignments"]},
            "HANDOFF_PROTECTION",
            "The existing workspace does not protect every required receiving source",
        )
        binding = source_media.binding(workspace, current)
    else:
        binding = source_media.bootstrap(workspace, roots if roots else None)
    source_media.require_targets([{"path": str(workspace), "role": "workspace"}], binding["policy"])
    return report, mapped, roots


def review_bind(
    store,
    input,
    bindings,
    progress,
    expected_digest,
    accept_metadata_differences=False,
    accept_unhashed=False,
):
    require(
        _sha(expected_digest),
        "HANDOFF_DIGEST",
        "Inspect the portable file and bind its exact digest",
    )
    require(
        type(accept_metadata_differences) is bool and type(accept_unhashed) is bool,
        "HANDOFF_ARGUMENTS",
        "Review difference choices explicitly",
    )
    report, mapped, roots = prepare_bind(input, bindings, store.root, progress, expected_digest)
    current = source_media.read(store.root)
    require(
        set(roots) <= {r["root"] for r in current["assignments"]},
        "HANDOFF_PROTECTION",
        "Establish all required current protection designations before importing; use the receiving-host procedure",
    )
    header = report["header"]
    require(
        header["plan"]["state"] != "BLOCKED",
        "HANDOFF_BLOCKED",
        "Resolve the producing plan's blocked groups or errors before binding",
    )
    require(
        header["options"]["preservation"] == "logical-files-v1",
        "HANDOFF_PROFILE",
        "This receiving-host procedure qualifies only the logical-files profile; other profiles require separate reviewed capture",
    )
    value = {
        "operation": "handoff_bind",
        "input": report["path"],
        "handoff_sha256": report["sha256"],
        "plan": header["plan"],
        "counts": report["counts"],
        "options": header["options"],
        "sources": [
            {"snapshot_id": sid, "root": root, "identity": root_identity(Path(root))}
            for sid, root in sorted(mapped.items())
        ],
        "required_protection": roots,
        "accept_unhashed": accept_unhashed,
        "accept_metadata_differences": accept_metadata_differences,
        "effect": "Scan current mapped paths and hash all eligible files; publish a new local plan only if complete membership reconciles. No archive or destination is written.",
    }
    return {**value, "approval": digest(value)}


def bind(
    store,
    input,
    bindings,
    expected_digest,
    progress,
    approval,
    accept_metadata_differences=False,
    accept_unhashed=False,
):
    reviewed = review_bind(
        store,
        input,
        bindings,
        progress,
        expected_digest,
        accept_metadata_differences,
        accept_unhashed,
    )
    require(
        approval == reviewed["approval"],
        "APPROVAL",
        "Current receiving identity or source plan changed",
    )
    report, mapped, roots = prepare_bind(input, bindings, store.root, progress, expected_digest)
    header = report["header"]
    reviewed_roots = {item["snapshot_id"]: item["identity"] for item in reviewed["sources"]}
    require(
        set(roots) <= {r["root"] for r in source_media.read(store.root)["assignments"]},
        "HANDOFF_PROTECTION",
        "Receiving protection is not established",
    )
    require(
        header["plan"]["state"] != "BLOCKED"
        and header["options"]["preservation"] == "logical-files-v1",
        "HANDOFF_BLOCKED",
        "Resolve blocked plans and unsupported preservation profiles before reconciliation",
    )
    local = {}
    root_ids = {}
    for source in header["sources"]:
        sid = source["snapshot_id"]
        require(
            root_identity(Path(mapped[sid])) == reviewed_roots[sid],
            "HANDOFF_ATTACHMENT",
            "Receiving source root changed after review",
            snapshot_id=sid,
        )
        scan = inventory.scan_filesystem(
            store, mapped[sid], source["label"], progress, hash_files=True
        )
        require(
            root_identity(Path(mapped[sid])) == reviewed_roots[sid],
            "HANDOFF_ATTACHMENT",
            "Receiving source root changed during scan",
            snapshot_id=sid,
        )
        counts = scan["counts"]
        for key in ("observations", "eligible_files", "excluded", "issues", "errors"):
            require(
                (counts[key] or 0) == source["counts"][key],
                "HANDOFF_CHANGED",
                "Receiving observation totals differ; inspect the new scan before preparing a revised plan",
                snapshot_id=sid,
                local_snapshot_id=scan["snapshot_id"],
                field=key,
                historical=source["counts"][key],
                observed=counts[key] or 0,
            )
        local[sid] = scan["snapshot_id"]
        root_ids[sid] = store.db.execute(
            "SELECT id FROM observed_nodes WHERE snapshot_id=? AND parent IS NULL",
            (scan["snapshot_id"],),
        ).fetchone()[0]
    plan_id = uid("plan")
    policy = planning.Policy(**header["policy"]).validate()
    store.db.execute("BEGIN IMMEDIATE")
    store.db.execute(
        "INSERT INTO plans VALUES (?,?,?,?,?,?,?,?,?)",
        (
            plan_id,
            header["plan"]["label"],
            now(),
            canonical(header["policy"]).decode(),
            "",
            None,
            "DRAFT",
            "{}",
            "{}",
        ),
    )
    for source in header["sources"]:
        store.db.execute(
            "INSERT INTO plan_sources VALUES (?,?,?)",
            (plan_id, local[source["snapshot_id"]], source["namespace"]),
        )
    store.db.execute("CREATE TEMP TABLE handoff_selected(id TEXT PRIMARY KEY)")
    store.db.execute("CREATE TEMP TABLE handoff_excluded(id INTEGER PRIMARY KEY)")
    dirs = PathCache()
    package = None
    draft = membership.Draft(store, plan_id)
    differences = {"metadata": 0, "unhashed": 0}
    examples = []
    issue_cursors = {
        sid: iter(
            store.db.execute(
                "SELECT path,code,severity FROM issues WHERE snapshot_id=? ORDER BY path,code,severity,id",
                (local[sid],),
            )
        )
        for sid in local
    }

    def lookup(sid, path):
        current = root_ids[sid]
        base = ""
        if path:
            for part in path.split("/"):
                base = (base + "/" + part).strip("/")
                key = sid + "\0" + base
                cached = dirs.get(key)
                if cached is not None:
                    current = cached
                    continue
                node = store.one(
                    "SELECT id,kind FROM nodes WHERE parent=? AND name=?", (current, part)
                )
                require(
                    node is not None,
                    "HANDOFF_CHANGED",
                    "Recorded name is not present in current source",
                    snapshot_id=sid,
                    path=path,
                )
                current = node["id"]
                if node["kind"] == "directory":
                    dirs[key] = current
        return store.one("SELECT * FROM observed_nodes WHERE id=?", (current,))

    def visit(row):
        nonlocal package
        progress.check()
        sid = row["snapshot_id"]
        if row["record"] == "package":
            package = row["id"]
            store.db.execute(
                "INSERT INTO packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    plan_id,
                    package,
                    "",
                    local[sid],
                    row["kind"],
                    row["anchor"],
                    row["reason"],
                    row["codec"],
                    row["level"],
                    0,
                    0,
                    0,
                    0,
                    "DRAFT",
                ),
            )
            if row["selected"]:
                store.db.execute("INSERT INTO handoff_selected VALUES (?)", (package,))
            return
        if row["record"] == "issue":
            observed = next(issue_cursors[sid], None)
            require(
                observed is not None
                and tuple(observed) == (row["path"], row["code"], row["severity"]),
                "HANDOFF_CHANGED",
                "Source issue disposition changed",
                snapshot_id=sid,
                path=row["path"],
            )
            return
        n = lookup(sid, row["path"])
        detail = {"snapshot_id": sid, "path": row["path"]}
        require(
            n["kind"] == row["kind"]
            and n["eligible"] == row["eligible"]
            and n["size"] == row["size"],
            "HANDOFF_CHANGED",
            "Current member kind, eligibility or size differs",
            **detail,
        )
        if row["record"] == "excluded":
            store.db.execute("INSERT INTO handoff_excluded VALUES (?)", (n["id"],))
            return
        if n["kind"] == "file":
            if row["sha256"] is not None:
                require(
                    n["sha256"] == row["sha256"],
                    "HANDOFF_CONTENT_CHANGED",
                    "Current file bytes differ from recorded content hash",
                    **detail,
                )
            else:
                require(
                    accept_unhashed
                    and (row["mtime_ns"] is None or row["mtime_ns"] == n["mtime_ns"]),
                    "HANDOFF_UNHASHED",
                    "No historical content hash; explicit acceptance and matching recorded timestamps are required",
                    **detail,
                )
                differences["unhashed"] += 1
        if any(n[field] != row[field] for field in ("mtime_ns", "mode")):
            differences["metadata"] += 1
            require(
                accept_metadata_differences,
                "HANDOFF_METADATA",
                "Receiving timestamp or ordinary mode differs; expressly review receiving metadata before proceeding",
                **detail,
                recorded={key: row[key] for key in ("mtime_ns", "mode")},
                observed={key: n[key] for key in ("mtime_ns", "mode")},
            )
            if len(examples) < 20:
                examples.append(
                    {
                        **detail,
                        "recorded": {key: row[key] for key in ("mtime_ns", "mode")},
                        "observed": {key: n[key] for key in ("mtime_ns", "mode")},
                    }
                )
        draft.add(package, n["id"])

    try:
        checked = inspect(input, progress, visitor=visit)
        require(
            checked["sha256"] == report["sha256"],
            "HANDOFF_CHANGED",
            "Portable input changed during reconciliation",
        )
        require(
            all(next(cursor, None) is None for cursor in issue_cursors.values()),
            "HANDOFF_CHANGED",
            "New observation contains unmatched issues",
        )
        provenance = {
            "handoff_sha256": report["sha256"],
            "origin_plan_id": header["plan"]["id"],
            "origin_plan_fingerprint": header["plan"]["fingerprint"],
            "observations": local,
            "accepted_differences": differences,
            "metadata_examples": examples,
            "historical_content_hashes_missing": differences["unhashed"],
        }
        plan = planning.finalize(store, plan_id, policy, progress, provenance, commit=False)
        require(
            plan["state"] != "BLOCKED",
            "HANDOFF_CHANGED",
            "Fresh local package limits or scan errors block the plan",
        )
        chosen = (row[0] for row in store.db.execute("SELECT id FROM handoff_selected ORDER BY id"))
        selection = selections.freeze_members(store, plan_id, chosen, progress)
        require(
            selection["package_count"] == header["selection"]["package_count"],
            "HANDOFF_CHANGED",
            "Reconciled selection count differs",
        )
        store.commit()
    except BaseException as exc:
        store.db.rollback()
        if isinstance(exc, sqlite3.IntegrityError):
            raise Problem(
                "HANDOFF_MEMBERSHIP",
                "Duplicate or invalid reconciled membership; no plan was published",
            ) from exc
        raise
    return {
        "state": "RECONCILED",
        "plan_id": plan_id,
        "plan_fingerprint": plan["fingerprint"],
        "source_observations": local,
        "selection": selection,
        "differences": differences,
        "metadata_examples": examples,
        "origin_plan_id": header["plan"]["id"],
        "handoff_sha256": report["sha256"],
        "build_arguments": {"plan_id": plan_id, "selection": selection, **header["options"]},
        "execution_approved": False,
        "next": "Choose current staging, review capacity and export a new local build intent; later copy and tape phases need measured artifacts.",
    }
