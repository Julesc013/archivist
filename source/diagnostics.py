"""Bounded, allowlisted support reports without executable or private job intent.

Reports summarize durable checkpoints, not current device liveness. They never
probe attached storage or execute optional tools. Path disclosure is opt-in;
arguments, tokens, free-text errors/events and setting strings stay excluded.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys

from . import __version__, preservation, recovery, settings
from .compat import runtime_capabilities
from .progress import Progress
from .util import (
    Problem,
    canonical,
    disjoint,
    fsync_dir,
    hash_file,
    no_links,
    now,
    require,
    root_identity,
    uid,
)

FORMAT = "ArchivistDiagnostics/1"
MAX_JOBS = 50
MAX_ACTIVE = 16
MAX_JSON = 256 * 1024
MAX_REPORT = 1024 * 1024
MAX_PATH = 4096
MAX_LOCATIONS = 12
STATES = {
    "QUEUED",
    "RUNNING",
    "WAITING",
    "PAUSED",
    "CANCELLED",
    "INTERRUPTED",
    "FAILED",
    "COMPLETE",
}
UNITS = {
    "bytes",
    "items",
    "files",
    "entries",
    "directories",
    "packages",
    "pages",
    "records",
    "rows",
    "steps",
}
# Unknown codes are withheld too: error.code is not an unrestricted string
# escape hatch. Add supported machine codes deliberately as troubleshooting grows.
ERROR_CODES = frozenset(
    "CANCELLED PAUSED BUSY SOURCE_OFFLINE SOURCE_CHANGED SOURCE_IDENTITY SOURCE_MISSING "
    "DEST_SPACE DEST_CHANGED DEST_IDENTITY DEST_MARKER DEST_READONLY STAGING_SPACE "
    "RESTORE_SPACE RESTORE_SOURCE RESTORE_OUTPUT RESTORE_FILE_LIMIT RESTORE_SIZE "
    "APPROVAL APPROVAL_REQUIRED APPROVAL_STALE JOB JOB_FAILED JOB_WAITING JOB_STATUS_BUSY "
    "JOB_STATUS_CORRUPT JOB_CONTROL_CORRUPT JOB_INTERRUPTED HASH CONTENT_CHANGED "
    "ZSTD_MISSING PAR2_MISSING XATTR_UNSUPPORTED LTFS_UNQUALIFIED NOT_LTFS "
    "SQLITE_CAPABILITY SQLITE_VERSION SQLITE_INTEGRITY SETTINGS_STALE SETTINGS_VALUE "
    "DIAGNOSTICS_OUTPUT DIAGNOSTICS_OVERLAP DIAGNOSTICS_PUBLICATION "
    "OSError IOError PermissionError FileNotFoundError TimeoutError ValueError RuntimeError".split()
)


def _number(value):
    return (
        value
        if type(value) in (int, float) and 0 <= value <= 2**63 - 1 and math.isfinite(value)
        else None
    )


def _object(raw):
    if not isinstance(raw, str) or len(raw) > MAX_JSON:
        return {}, "omitted_or_oversized"
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return {}, "invalid"
    return (value, "recorded") if isinstance(value, dict) else ({}, "invalid")


def _timestamp(value):
    return (
        value
        if isinstance(value, str)
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)", value)
        else None
    )


def _path(value):
    return (
        value if isinstance(value, str) and len(value) <= MAX_PATH and "\0" not in value else None
    )


def _counter(value):
    if not isinstance(value, dict):
        return {}
    result = {
        key: _number(value[key])
        for key in ("done", "total", "elapsed_seconds", "idle_seconds", "rate", "eta_seconds")
        if key in value
    }
    if isinstance(value.get("unit"), str) and value["unit"] in UNITS:
        result["unit"] = value["unit"]
    return result


def _job(row, known_actions, include_paths):
    progress, progress_state = _object(row["progress"])
    error_present = row["error_bytes"] is not None
    error, error_state = _object(row["error"]) if error_present else ({}, "absent")
    origins, origin_state = _object(row["settings_origins"])
    result = {
        "id": row["id"],
        "action": row["action"] if row["action"] in known_actions else "unknown",
        "state": row["state"] if row["state"] in STATES else "unknown",
        "created": _timestamp(row["created"]),
        "updated": _timestamp(row["updated"]),
        "completed": _timestamp(row["completed"]),
        "attempt_count": _number(row["attempt_count"]),
        "settings_revision": _number(row["settings_revision"]),
        "settings_origins": {
            key: value
            for key, value in origins.items()
            if key in settings.BY_KEY and value in ("default", "workspace", "job")
        },
        "settings_origins_state": origin_state,
        "progress": _counter(progress),
        "progress_record_state": progress_state,
        "error_record_state": error_state,
        "error_code": error.get("code")
        if isinstance(error.get("code"), str) and error["code"] in ERROR_CODES
        else "UNRECOGNIZED_REDACTED"
        if error_present
        else None,
        "progress_basis": "Last durable checkpoint; no assertion of current worker or device activity",
    }
    if isinstance(progress.get("overall"), dict):
        result["progress"]["overall"] = _counter(progress["overall"])
    if include_paths:
        result["recorded_progress_path"] = _path(progress.get("path"))
    return result


def _settings(store):
    row = store.one(
        "SELECT length(CAST(value AS BLOB)) AS size FROM settings WHERE key=?",
        (settings.DOCUMENT_KEY,),
    )
    if row and row["size"] > MAX_JSON:
        return {"state": "omitted_oversized", "fields": []}
    try:
        record = settings.read(store)
    except (Problem, ValueError, RecursionError):
        return {"state": "invalid", "fields": []}
    fields = []
    for field in settings.FIELDS:
        item = {"key": field.key, "kind": field.kind, "origin": record["origins"][field.key]}
        if field.kind == "string":
            item["value_state"] = "omitted_free_text"
        else:
            item["value_state"] = "included_typed_value"
            item["value"] = record["values"][field.key]
        fields.append(item)
    return {"state": "recorded", "revision": record["revision"], "fields": fields}


def _runtime(include_paths):
    runtime = runtime_capabilities()
    try:
        machine = os.uname().machine
    except (AttributeError, OSError):
        machine = "unknown"
    booleans = (
        "python_supported",
        "sqlite_version_supported",
        "sqlite_wal_concurrency_safe",
        "sqlite_upsert",
        "sqlite_backup",
        "sqlite_read_only",
        "compatible",
    )
    result = {key: bool(runtime.get(key)) for key in booleans}
    result.update(
        python_version=".".join(map(str, sys.version_info[:3])),
        python_implementation={"cpython": "CPython", "pypy": "PyPy"}.get(
            sys.implementation.name, "other"
        ),
        sqlite_version=runtime["sqlite_version"],
        operating_system=sys.platform
        if sys.platform in ("win32", "linux", "darwin", "freebsd", "aix", "sunos5")
        else "other",
        architecture=machine
        if machine
        in ("x86_64", "AMD64", "arm64", "aarch64", "i386", "i686", "ppc64", "ppc64le", "s390x")
        else "other",
        workspace_journal_mode=runtime["workspace_journal_mode"],
        user_xattrs_api=all(hasattr(os, name) for name in ("listxattr", "getxattr", "setxattr")),
        preservation_profiles=list(preservation.PROFILES),
    )
    tools = {}
    for name in ("zstd", "par2", "es.exe"):
        if name == "es.exe" and os.name != "nt":
            tools[name] = {"state": "not_applicable"}
            continue
        try:
            located = shutil.which(name)
            tools[name] = {"state": "present_not_exercised" if located else "not_found_on_path"}
            if include_paths and located:
                tools[name]["path"] = _path(located)
        except OSError:
            tools[name] = {"state": "unknown"}
    result["optional_tools"] = tools
    return result


def report(store, *, job_ids=None, include_paths=False, limit=20, progress=None):
    """Read bounded checkpoints; never load arguments, results or event tables."""
    p = progress or Progress()
    require(
        type(include_paths) is bool,
        "DIAGNOSTICS_OPTIONS",
        "Path disclosure must be explicitly true or false",
    )
    require(
        type(limit) is int and 1 <= limit <= MAX_JOBS,
        "DIAGNOSTICS_LIMIT",
        "Choose 1 to 50 recent jobs",
    )
    require(
        job_ids is None
        or isinstance(job_ids, list)
        and 1 <= len(job_ids) <= MAX_JOBS
        and all(
            isinstance(value, str) and re.fullmatch(r"task-[0-9a-f]{16}", value)
            for value in job_ids
        )
        and len(set(job_ids)) == len(job_ids),
        "DIAGNOSTICS_JOBS",
        "Choose at most 50 distinct durable job IDs",
    )
    # Imports stay at this boundary to avoid Application/Store import cycles.
    from .application import READ_ACTIONS, WRITE_ACTIONS

    p.phase("Prepare diagnostic report", None, "items")
    columns = "id,action,state,created,updated,completed,attempt_count,settings_revision"
    for name in ("progress", "error", "settings_origins"):
        columns += (
            ",CASE WHEN length(CAST("
            + name
            + " AS BLOB))<="
            + str(MAX_JSON)
            + " THEN "
            + name
            + " ELSE NULL END AS "
            + name
        )
    columns += ",length(CAST(error AS BLOB)) AS error_bytes"
    if job_ids is not None:
        rows = store.rows(
            "SELECT "
            + columns
            + " FROM jobs WHERE id IN ("
            + ",".join("?" for _ in job_ids)
            + ") ORDER BY created DESC,id DESC",
            tuple(job_ids),
        )
        more_history = False
    else:
        rows = store.rows(
            "SELECT " + columns + " FROM jobs ORDER BY created DESC,id DESC LIMIT ?", (limit + 1,)
        )
        more_history = len(rows) > limit
        rows = rows[:limit]
        seen = {row["id"] for row in rows}
        rows.extend(
            row
            for row in store.rows(
                "SELECT "
                + columns
                + " FROM jobs WHERE state IN ('QUEUED','RUNNING') ORDER BY created DESC,id DESC LIMIT ?",
                (MAX_ACTIVE,),
            )
            if row["id"] not in seen
        )
    summaries = []
    for row in rows:
        p.check()
        # Legacy/imported evidence can contain opaque text IDs. Exclude it from
        # a default-redacted report instead of treating arbitrary text as an ID.
        if isinstance(row["id"], str) and re.fullmatch(r"task-[0-9a-f]{16}", row["id"]):
            summaries.append(_job(row, READ_ACTIONS | WRITE_ACTIONS, include_paths))
    result = {
        "format": FORMAT,
        "created": now(),
        "product_version": __version__,
        "runtime": _runtime(include_paths),
        "settings": _settings(store),
        "jobs": summaries,
        "selection": {
            "scope": "selected_jobs" if job_ids is not None else "recent_plus_active",
            "recent_limit": limit,
            "active_limit": MAX_ACTIVE,
            "more_history": more_history,
            "missing_selected_ids": sorted(set(job_ids or []) - {row["id"] for row in summaries}),
            "excluded_invalid_id_count": len(rows) - len(summaries),
        },
        "privacy": {
            "paths_included": include_paths,
            "omitted_fields": [
                "job_arguments",
                "job_results",
                "approvals",
                "idempotency_keys",
                "session_tokens",
                "source_labels",
                "error_messages",
                "event_payloads",
                "free_text_settings",
                "environment_variables",
            ],
            "unknown_error_codes": "omitted unless present in the diagnostic machine-code allowlist",
            "path_scope": "workspace, bounded registered locations, selected durable progress paths and discovered tool paths"
            if include_paths
            else "all filesystem paths and filenames omitted",
            "not_a_workspace_backup": True,
        },
        "bounds": {
            "maximum_jobs": MAX_JOBS + MAX_ACTIVE,
            "maximum_json_field_bytes": MAX_JSON,
            "maximum_report_bytes": MAX_REPORT,
            "maximum_path_characters": MAX_PATH,
            "maximum_locations_per_kind": MAX_LOCATIONS,
        },
        "evidence_basis": "Recorded workspace checkpoints and local runtime capabilities; no source reads, payload verification, device probes or hardware qualification",
    }
    if include_paths:
        locations = {}
        for table, column in (
            ("sources", "root"),
            ("destinations", "path"),
            ("builds", "path"),
            ("replicas", "path"),
        ):
            p.check()
            paths = store.rows(
                "SELECT substr("
                + column
                + ",1,4097) AS path FROM "
                + table
                + " ORDER BY id LIMIT ?",
                (MAX_LOCATIONS + 1,),
            )
            locations[table] = {
                "paths": [_path(row["path"]) for row in paths[:MAX_LOCATIONS]],
                "more_recorded": len(paths) > MAX_LOCATIONS,
            }
        result["paths"] = {"workspace": _path(str(store.root)), "recorded_locations": locations}
    p.check()
    require(
        len(canonical(result)) + 1 <= MAX_REPORT,
        "DIAGNOSTICS_SIZE",
        "Diagnostic report exceeds the bounded export size; select fewer jobs",
    )
    return result


def export(store, output, *, progress=None, **options):
    """Create a new report with the same source/no-replace guards as reviews."""
    p = progress or Progress()
    target = no_links(Path(output), missing_ok=True)
    require(
        not target.exists() and target.parent.is_dir(),
        "DIAGNOSTICS_OUTPUT",
        "Choose a new diagnostic file under an existing directory",
    )
    require(
        disjoint(target, store.root),
        "DIAGNOSTICS_OVERLAP",
        "Diagnostic output must be outside the workspace",
    )
    for table, column in (
        ("sources", "root"),
        ("builds", "path"),
        ("replicas", "path"),
        ("destinations", "path"),
    ):
        for row in store.db.execute("SELECT " + column + " FROM " + table):
            p.check()
            require(
                disjoint(target, Path(row[0])),
                "DIAGNOSTICS_OVERLAP",
                "Diagnostic output must be outside recorded source, archive and destination roots",
            )
    parent_identity = root_identity(target.parent)
    value = report(store, progress=p, **options)
    content = canonical(value) + b"\n"
    partial = target.with_name(target.name + ".partial-" + uid("diagnostics"))
    try:
        p.check()
        require(
            root_identity(no_links(target.parent)) == parent_identity,
            "DIAGNOSTICS_OUTPUT",
            "Diagnostic destination parent changed",
        )
        with partial.open("xb") as stream:
            opened = os.fstat(stream.fileno())
            partial_identity = {
                "device": str(opened.st_dev),
                "inode": str(opened.st_ino),
                "platform": sys.platform,
            }
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        p.check()
        require(
            root_identity(no_links(target.parent)) == parent_identity
            and root_identity(no_links(partial)) == partial_identity,
            "DIAGNOSTICS_OUTPUT",
            "Diagnostic output identity changed before publication",
        )
        expected = hashlib.sha256(content).hexdigest()
        require(
            hash_file(partial) == expected,
            "DIAGNOSTICS_PUBLICATION",
            "Diagnostic partial failed readback",
        )
        recovery.publish_new(partial, target)
        fsync_dir(target.parent)
    except Problem as exc:
        exc.detail["partial"] = str(partial)
        raise
    except Exception as exc:
        raise Problem(
            "DIAGNOSTICS_PUBLICATION",
            "Could not publish diagnostics; existing output was not replaced",
            partial=str(partial),
            cause=str(exc),
        ) from exc
    return {
        "path": str(target),
        "format": FORMAT,
        "bytes": len(content),
        "sha256": expected,
        "jobs": len(value["jobs"]),
        "paths_included": value["privacy"]["paths_included"],
        "maximum_report_bytes": MAX_REPORT,
    }
