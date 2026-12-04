"""Bounded, reviewed progress compaction after a durable independent export."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from . import recovery, storage_capabilities
from .progress import Progress
from .util import (
    Problem,
    canonical,
    digest,
    disjoint,
    fsync_dir,
    hash_file,
    no_links,
    require,
    root_identity,
    uid,
    now,
)

FORMAT = "ArchivistProgressHistory/1"
MAX_JOBS = 50
MAX_RECORDS = 100000
MAX_BYTES = 64 * 1024 * 1024
MAX_LINE = 2 * 1024 * 1024
TABLES = {"job_events": ("cursor", "kind", "PHASE"), "job_steps": ("id", "state", "ENDED")}
STOPPED = ("COMPLETE", "CANCELLED")


def _job(store, ident):
    row = store.one(
        "SELECT id,action,state,intent_digest,attempt_count,control_generation,completed "
        "FROM jobs WHERE id=?",
        (ident,),
    )
    require(row is not None, "JOB", "Unknown job", job_id=ident)
    require(
        row["state"] in STOPPED,
        "HISTORY_ACTIVE",
        "Only completed or cancelled jobs can be compacted",
        job_id=ident,
        state=row["state"],
    )
    return row


def _options(job_ids, keep_steps):
    require(
        type(keep_steps) is int and 1 <= keep_steps <= 10000,
        "HISTORY_OPTIONS",
        "Keep between 1 and 10,000 recent phases and steps per job",
    )
    require(
        job_ids is None
        or isinstance(job_ids, list)
        and 1 <= len(job_ids) <= MAX_JOBS
        and all(isinstance(x, str) and 1 <= len(x) <= 128 for x in job_ids)
        and len(set(job_ids)) == len(job_ids),
        "HISTORY_OPTIONS",
        "Choose at most 50 distinct job IDs",
    )


def _select(store, job_ids, keep_steps, progress):
    _options(job_ids, keep_steps)
    if job_ids is None:
        job_ids = [
            row[0]
            for row in store.db.execute(
                "SELECT j.id FROM jobs j WHERE j.state IN ('COMPLETE','CANCELLED') AND (EXISTS "
                "(SELECT 1 FROM job_events e WHERE e.job_id=j.id AND e.kind='PHASE' "
                "ORDER BY e.cursor DESC LIMIT 1 OFFSET ?) OR EXISTS "
                "(SELECT 1 FROM job_steps s JOIN job_attempts a ON a.id=s.attempt_id "
                "WHERE a.job_id=j.id AND s.state='ENDED' ORDER BY s.id DESC LIMIT 1 OFFSET ?)) "
                "ORDER BY j.created,j.id LIMIT ?",
                (keep_steps, keep_steps, MAX_JOBS),
            )
        ]
    contexts = [_job(store, ident) for ident in sorted(job_ids)]
    ranges, count, byte_count = [], 0, 0
    hasher = hashlib.sha256()
    limited = False
    for context in contexts:
        for table, (key, field, value) in TABLES.items():
            progress.check()
            cutoff = store.one(
                "SELECT "
                + key
                + " AS boundary FROM "
                + table
                + " WHERE job_id=? AND "
                + field
                + "=? ORDER BY "
                + key
                + " DESC LIMIT 1 OFFSET ?",
                (context["id"], value, keep_steps - 1),
            )
            if cutoff is None:
                continue
            selected, high = 0, None
            for row in store.db.execute(
                "SELECT * FROM "
                + table
                + " WHERE job_id=? AND "
                + field
                + "=? AND "
                + key
                + "<? ORDER BY "
                + key
                + " LIMIT ?",
                (context["id"], value, cutoff["boundary"], MAX_RECORDS - count + 1),
            ):
                progress.check()
                record = {"table": table, "row": dict(row)}
                line = canonical(record) + b"\n"
                require(
                    len(line) <= MAX_LINE,
                    "HISTORY_RECORD",
                    "A progress record exceeds the export record limit; retain the workspace evidence",
                )
                if count >= MAX_RECORDS or byte_count + len(line) > MAX_BYTES - MAX_LINE:
                    limited = True
                    break
                high = row[key]
                count += 1
                selected += 1
                byte_count += len(line)
                hasher.update(line)
            if selected:
                ranges.append(
                    {"table": table, "job_id": context["id"], "through": high, "count": selected}
                )
            if limited:
                break
        if limited:
            break
    chosen = {entry["job_id"] for entry in ranges}
    scope = {
        "collection_id": store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        "jobs": [row for row in contexts if row["id"] in chosen],
        "keep_steps": keep_steps,
        "ranges": ranges,
        "records": count,
        "record_bytes": byte_count,
        "records_sha256": hasher.hexdigest(),
    }
    return scope, limited


def _rows(store, scope):
    for entry in scope["ranges"]:
        key, field, value = TABLES[entry["table"]]
        for row in store.db.execute(
            "SELECT * FROM "
            + entry["table"]
            + " WHERE job_id=? AND "
            + field
            + "=? AND "
            + key
            + "<=? ORDER BY "
            + key,
            (entry["job_id"], value, entry["through"]),
        ):
            yield {"table": entry["table"], "row": dict(row)}


def _target(store, output, progress):
    target = no_links(Path(output), missing_ok=True)
    storage_capabilities.require_role(target.parent, "scratch")
    require(
        target.parent.is_dir() and (not target.exists() or target.is_file()),
        "HISTORY_OUTPUT",
        "Choose a file under an existing export directory",
    )
    require(
        disjoint(target, store.root),
        "HISTORY_OVERLAP",
        "History export must be outside the workspace",
    )
    for table, column in (
        ("sources", "root"),
        ("builds", "path"),
        ("replicas", "path"),
        ("destinations", "path"),
        ("archive_catalogues", "root"),
    ):
        for row in store.db.execute("SELECT " + column + " FROM " + table):
            progress.check()
            require(
                disjoint(target, Path(row[0])),
                "HISTORY_OVERLAP",
                "History export must be outside all recorded source, archive and destination roots",
            )
    return target, root_identity(target.parent)


@contextmanager
def _regular_stream(path):
    target = no_links(Path(path))
    before = target.lstat()
    require(stat.S_ISREG(before.st_mode), "HISTORY_TYPE", "History export must be an ordinary file")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(str(target), flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(opened.st_mode), "HISTORY_TYPE", "History export must be an ordinary file"
        )
        require(
            # Windows path stat can expose birth time where fstat exposes
            # change time. Keep their common native identity fields here;
            # the parser compares full descriptor change times before/after.
            recovery._native_path_matches(before, opened),
            "HISTORY_CHANGED",
            "History export changed before its contents could be read",
        )
        yield stream


def _records_from_file(path, progress):
    """Yield validated bounded records, checking the closing seal on exhaustion."""
    hasher = hashlib.sha256()
    file_hasher = hashlib.sha256()
    records_hasher = hashlib.sha256()
    count = size = record_bytes = 0
    header = None
    progress.check()
    with _regular_stream(path) as stream:
        opened = _stat_identity(os.fstat(stream.fileno()))
        for line in iter(lambda: stream.readline(MAX_LINE + 1), b""):
            progress.check()
            size += len(line)
            file_hasher.update(line)
            require(
                len(line) <= MAX_LINE and line.endswith(b"\n") and size <= MAX_BYTES,
                "HISTORY_FORMAT",
                "History export exceeds a format bound or has an incomplete line",
            )
            try:
                record = json.loads(line)
            except (ValueError, RecursionError) as exc:
                raise Problem("HISTORY_FORMAT", "Invalid history JSON record") from exc
            require(isinstance(record, dict), "HISTORY_FORMAT", "History record must be an object")
            try:
                encoded = canonical(record) + b"\n"
            except (ValueError, TypeError, RecursionError) as exc:
                raise Problem("HISTORY_FORMAT", "Invalid canonical history record") from exc
            require(
                encoded == line,
                "HISTORY_FORMAT",
                "History records must use the canonical export encoding",
            )
            if header is None:
                require(
                    set(record) == {"format", "scope", "scope_sha256"}
                    and record["format"] == FORMAT
                    and isinstance(record["scope"], dict)
                    and record["scope_sha256"] == digest(record["scope"]),
                    "HISTORY_FORMAT",
                    "Invalid history export header",
                )
                header = record
                scope = header["scope"]
                require(
                    set(scope)
                    == {
                        "collection_id",
                        "jobs",
                        "keep_steps",
                        "ranges",
                        "records",
                        "record_bytes",
                        "records_sha256",
                    }
                    and isinstance(scope["collection_id"], str)
                    and isinstance(scope["jobs"], list)
                    and len(scope["jobs"]) <= MAX_JOBS
                    and all(
                        isinstance(job, dict) and isinstance(job.get("id"), str)
                        for job in scope["jobs"]
                    )
                    and len({job["id"] for job in scope["jobs"]}) == len(scope["jobs"])
                    and type(scope["keep_steps"]) is int
                    and 1 <= scope["keep_steps"] <= 10000
                    and type(scope["records"]) is int
                    and 0 <= scope["records"] <= MAX_RECORDS
                    and type(scope["record_bytes"]) is int
                    and 0 <= scope["record_bytes"] <= MAX_BYTES
                    and isinstance(scope["ranges"], list)
                    and len(scope["ranges"]) <= 2 * MAX_JOBS
                    and isinstance(scope["records_sha256"], str),
                    "HISTORY_FORMAT",
                    "Invalid bounded history selection",
                )
                hasher.update(line)
                yield "header", header
                continue
            if record.get("end") is True:
                require(
                    set(record) == {"end", "records", "sha256"}
                    and type(record["records"]) is int
                    and record["records"] == count
                    and record["sha256"] == hasher.hexdigest()
                    and count == header["scope"].get("records")
                    and record_bytes == header["scope"]["record_bytes"]
                    and records_hasher.hexdigest() == header["scope"]["records_sha256"]
                    and stream.read(1) == b"",
                    "HISTORY_FORMAT",
                    "History closing seal, selected records, byte count or trailing bytes disagree",
                )
                require(
                    _stat_identity(os.fstat(stream.fileno())) == opened,
                    "HISTORY_CHANGED",
                    "History export changed while its contents were checked",
                )
                yield "seal", {**record, "file_sha256": file_hasher.hexdigest(), "file_bytes": size}
                return
            require(
                set(record) == {"table", "row"}
                and isinstance(record.get("table"), str)
                and record["table"] in TABLES
                and isinstance(record["row"], dict),
                "HISTORY_FORMAT",
                "Invalid progress-history record",
            )
            key, field, value = TABLES[record["table"]]
            require(
                type(record["row"].get(key)) is int
                and record["row"][key] > 0
                and record["row"].get(field) == value
                and isinstance(record["row"].get("job_id"), str),
                "HISTORY_FORMAT",
                "History record is not eligible progress detail",
            )
            count += 1
            require(count <= MAX_RECORDS, "HISTORY_FORMAT", "Too many history records")
            hasher.update(line)
            records_hasher.update(encoded)
            record_bytes += len(encoded)
            yield "record", record
    raise Problem("HISTORY_FORMAT", "History export has no complete closing seal")


def _stat_identity(value):
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


def inspect(path, progress=None):
    progress = progress or Progress()
    target = no_links(Path(path))
    before = _stat_identity(target.stat())
    header = None
    seal = None
    counts = {name: 0 for name in TABLES}
    for kind, value in _records_from_file(target, progress):
        if kind == "header":
            header = value
        elif kind == "record":
            counts[value["table"]] += 1
        elif kind == "seal":
            seal = value
    require(
        _stat_identity(no_links(target).stat()) == before,
        "HISTORY_CHANGED",
        "History export identity changed during readback",
    )
    return {
        "path": str(target),
        "format": FORMAT,
        "sha256": seal["file_sha256"],
        "bytes": seal["file_bytes"],
        "header": header,
        "counts": counts,
        "contains_private_history": True,
        "execution_authority": False,
    }


def _receipt(store, job_id, path, sha):
    for row in store.db.execute(
        "SELECT data FROM job_events WHERE job_id=? AND kind='HISTORY_COMPACTED' ORDER BY cursor DESC",
        (job_id,),
    ):
        try:
            value = json.loads(row[0])
        except (ValueError, RecursionError):
            continue
        if (
            isinstance(value, dict)
            and value.get("path") == str(path)
            and value.get("sha256") == sha
        ):
            return True
    return False


def _check_existing(store, target, report, progress):
    scope = report["header"]["scope"]
    require(
        scope.get("collection_id")
        == store.one("SELECT value FROM meta WHERE key='collection_id'")["value"],
        "HISTORY_COLLECTION",
        "Export belongs to another workspace collection",
    )
    require(
        isinstance(scope.get("jobs"), list) and len(scope["jobs"]) <= MAX_JOBS,
        "HISTORY_FORMAT",
        "Invalid history job scope",
    )
    known, cutoffs = {}, {}
    for context in scope["jobs"]:
        require(
            isinstance(context, dict)
            and isinstance(context.get("id"), str)
            and _job(store, context["id"]) == context,
            "HISTORY_STALE",
            "Selected job generation changed after review or export",
        )
        known[context["id"]] = _receipt(store, context["id"], target, report["sha256"])
        for table, (key, field, value) in TABLES.items():
            cutoff = store.one(
                "SELECT "
                + key
                + " AS boundary FROM "
                + table
                + " WHERE job_id=? AND "
                + field
                + "=? ORDER BY "
                + key
                + " DESC LIMIT 1 OFFSET ?",
                (context["id"], value, scope["keep_steps"] - 1),
            )
            cutoffs[(context["id"], table)] = cutoff["boundary"] if cutoff else 0
    present = missing = 0
    previous = {}
    records_hash = hashlib.sha256()
    parsed_seal = None
    for kind, value in _records_from_file(target, progress):
        if kind == "seal":
            parsed_seal = value
        if kind != "record":
            continue
        table, row = value["table"], value["row"]
        key, _, _ = TABLES[table]
        ident = (row["job_id"], table)
        require(
            row["job_id"] in known and row[key] > previous.get(ident, 0),
            "HISTORY_FORMAT",
            "Unscoped, unordered or duplicate history row",
        )
        previous[ident] = row[key]
        records_hash.update(canonical(value) + b"\n")
        current = store.one("SELECT * FROM " + table + " WHERE " + key + "=?", (row[key],))
        if current is None:
            require(
                known[row["job_id"]],
                "HISTORY_MISSING",
                "Missing progress has no matching committed compaction receipt",
            )
            missing += 1
        else:
            require(
                current == row, "HISTORY_CHANGED", "Exported progress differs from the current row"
            )
            require(
                row[key] < cutoffs[ident],
                "HISTORY_RETENTION",
                "Export includes progress that must remain in the workspace under the selected retention policy",
            )
            present += 1
    require(
        records_hash.hexdigest() == scope.get("records_sha256"),
        "HISTORY_FORMAT",
        "History record digest differs from the selected scope",
    )
    require(
        parsed_seal is not None
        and parsed_seal["file_sha256"] == report["sha256"]
        and parsed_seal["file_bytes"] == report["bytes"],
        "HISTORY_CHANGED",
        "History validation read a different export from the reviewed bytes",
    )
    return present, missing


def review(store, *, job_ids=None, keep_steps=100, output=None, progress=None):
    p = progress or Progress()
    _options(job_ids, keep_steps)
    p.phase("Review progress history", None, "records")
    target = parent = existing = None
    if output is not None:
        target, parent = _target(store, output, p)
    if target is not None and target.exists():
        existing = inspect(target, p)
        scope = existing["header"]["scope"]
        require(
            scope.get("keep_steps") == keep_steps
            and (job_ids is None or set(job_ids) == {x["id"] for x in scope.get("jobs", [])}),
            "HISTORY_SCOPE",
            "Existing export has a different maintenance selection",
        )
        present, missing = _check_existing(store, target, existing, p)
        limited = False
    else:
        scope, limited = _select(store, job_ids, keep_steps, p)
        present, missing = scope["records"], 0
    result = {
        "format": FORMAT,
        "job_ids": [row["id"] for row in scope["jobs"]],
        "records": scope["records"],
        "records_to_compact": present,
        "already_compacted_records": missing,
        "keep_steps": keep_steps,
        "bounded_prefix": limited,
        "maximum_records": MAX_RECORDS,
        "maximum_export_bytes": MAX_BYTES,
        "contains_private_history": True,
        "retains": [
            "job intent",
            "attempts",
            "results",
            "errors",
            "controls",
            "lifecycle events",
            "archive receipts",
            "recovery state",
        ],
        "space_effect": "SQLite pages become reusable; database file size need not shrink",
        "scope_sha256": digest(scope),
    }
    if target is not None:
        result.update(
            output=str(target),
            parent_identity=parent,
            existing_export_sha256=existing["sha256"] if existing else None,
        )
        result["approval"] = digest(
            {"scope": digest(scope), "output": str(target), "parent": parent}
        )
    return result


def _publish(store, target, parent, scope, progress):
    partial = target.with_name(target.name + ".partial-" + uid("history"))
    header = {"format": FORMAT, "scope": scope, "scope_sha256": digest(scope)}
    body = hashlib.sha256()
    count = size = 0
    require(
        root_identity(no_links(target.parent)) == parent,
        "HISTORY_OUTPUT",
        "Export parent changed before writing",
    )
    try:
        with partial.open("xb") as stream:
            identity = root_identity(partial)
            for value in (header,):
                line = canonical(value) + b"\n"
                stream.write(line)
                body.update(line)
                size += len(line)
            for record in _rows(store, scope):
                progress.check()
                line = canonical(record) + b"\n"
                require(
                    len(line) <= MAX_LINE and size + len(line) < MAX_BYTES - 1024,
                    "HISTORY_LIMIT",
                    "History export exceeds its bounded size",
                )
                stream.write(line)
                body.update(line)
                count += 1
                size += len(line)
                progress.advance(1)
            require(
                count == scope["records"], "HISTORY_STALE", "Progress history changed during export"
            )
            stream.write(
                canonical({"end": True, "records": count, "sha256": body.hexdigest()}) + b"\n"
            )
            stream.flush()
            os.fsync(stream.fileno())
        # Validate both the framing/seal and current original row equality before
        # publishing. No database progress is deleted on an export failure.
        report = inspect(partial, progress)
        _check_existing(store, partial, report, progress)
        require(
            root_identity(no_links(partial)) == identity
            and root_identity(no_links(target.parent)) == parent,
            "HISTORY_OUTPUT",
            "History output or parent changed before publication",
        )
        recovery.publish_new(partial, target)
        fsync_dir(target.parent)
    except BaseException as exc:
        if isinstance(exc, Problem):
            exc.detail["partial"] = str(partial)
        elif isinstance(exc, Exception):
            raise Problem(
                "HISTORY_EXPORT",
                "Could not publish history export; existing files and history remain retained",
                partial=str(partial),
                cause=str(exc),
            ) from exc
        raise


def compact(store, output, approval, *, job_ids=None, keep_steps=100, progress=None):
    p = progress or Progress()
    current = review(store, job_ids=job_ids, keep_steps=keep_steps, output=output, progress=p)
    require(
        current["approval"] == approval,
        "APPROVAL_STALE",
        "Progress history or output changed; review maintenance again",
    )
    target = Path(current["output"])
    if not target.exists():
        scope, _ = _select(store, job_ids, keep_steps, p)
        require(
            digest(scope) == current["scope_sha256"],
            "HISTORY_STALE",
            "Selected progress changed during review",
        )
        p.phase("Export progress history", scope["records"], "records")
        _publish(store, target, current["parent_identity"], scope, p)
    exported = inspect(target, p)
    require(
        exported["header"]["scope_sha256"] == current["scope_sha256"],
        "HISTORY_CHANGED",
        "Export selection changed before compaction",
    )
    p.phase("Compact exported progress", current["records_to_compact"], "records")
    store.db.execute("BEGIN IMMEDIATE")
    present, missing = _check_existing(store, target, exported, p)
    require(
        root_identity(no_links(target.parent)) == current["parent_identity"]
        and hash_file(target, p) == exported["sha256"],
        "HISTORY_CHANGED",
        "Export changed before progress deletion",
    )
    removed = 0
    deletion_seal = None
    for kind, value in _records_from_file(target, p):
        if kind == "seal":
            deletion_seal = value
        if kind != "record":
            continue
        table, row = value["table"], value["row"]
        key, field, expected = TABLES[table]
        present_row = store.one("SELECT * FROM " + table + " WHERE " + key + "=?", (row[key],))
        require(
            present_row is None or present_row == row,
            "HISTORY_CHANGED",
            "History row changed before deletion",
        )
        changed = store.db.execute(
            "DELETE FROM " + table + " WHERE " + key + "=? AND job_id=? AND " + field + "=?",
            (row[key], row["job_id"], expected),
        ).rowcount
        removed += changed
        p.advance(changed)
    require(removed == present, "HISTORY_CHANGED", "Progress selection changed during compaction")
    require(
        deletion_seal is not None
        and deletion_seal["file_sha256"] == exported["sha256"]
        and deletion_seal["file_bytes"] == exported["bytes"],
        "HISTORY_CHANGED",
        "Progress deletion read a different export; the transaction will roll back",
    )
    p.check()
    require(
        root_identity(no_links(target.parent)) == current["parent_identity"]
        and hash_file(no_links(target)) == exported["sha256"],
        "HISTORY_CHANGED",
        "History export changed during compaction; progress deletion will roll back",
    )
    receipt = {
        "path": str(target),
        "sha256": exported["sha256"],
        "scope_sha256": current["scope_sha256"],
        "exported_records": exported["header"]["scope"]["records"],
    }
    if removed:
        for ident in current["job_ids"]:
            store.db.execute(
                "INSERT INTO job_events(job_id,created,kind,data) VALUES(?,?,'HISTORY_COMPACTED',?)",
                (ident, now(), canonical(receipt).decode()),
            )
    # Application.finish commits this deletion, its lifecycle receipts and the
    # authoritative operation result in the same transaction.
    return {
        **receipt,
        "removed_progress_records": removed,
        "already_compacted_records": missing,
        "job_ids": current["job_ids"],
        "retained_authoritative_history": True,
        "database_file_shrink_claimed": False,
        "bounded_prefix": current["bounded_prefix"],
    }
