"""Reopen an explicitly saved private project using local, completed job receipts.

Only the compressed base contains a database. Later receipts contribute resolved
planning settings, declarative group edits and completed measurements.
Never replay a command, a source read or an approval.
"""

from __future__ import annotations

from array import array
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import struct
import sys
import zipfile
import zlib

from . import evidence, resources
from .compat import sql_bytes
from .store import Store
from .util import Problem, digest, no_links, require

MAX_CHANGES = (1 << 63) - 1  # One local SQLite job row per change.
PAGE = 32
# Page cheap identities only. A full local report is admitted individually.
_LOCAL = """ FROM jobs
    WHERE state='COMPLETE' AND local_authority=1 AND action IN ('export','ram_plan','revise','revert','sample')
    AND result IS NOT NULL"""
_HISTORY_SPACE = "Not enough working memory to inspect this job. Free memory and retry, or import the saved copy on disk."
_INVALID = "Incomplete or changed RAM recovery history. Choose an earlier save."


# Slots and records share one allowance. Never allocate by a raw database ID.
FRAME_LIMIT = resources.ADDRESSABLE
FRAME_ENTRIES = resources.ADDRESSABLE // struct.calcsize("P")
# Size, TAR cost, mtime, missing time, shared path, packed body, path and category widths.
# Only the private cache body can be packed. It contains the exact path (if needed),
# category and original digest input. No saved project or receipt uses this layout.
_FACT = struct.Struct("<qqq???II")


class _ReplayFiles:
    """File facts from the checked base, never package membership or order."""

    def __init__(self, store, snapshot, eligible):
        self.snapshot = snapshot
        self.allowance = min(
            FRAME_LIMIT, store.memory_limit // 8, resources.window(fresh=True).working // 8
        )
        self.remaining = self.allowance
        self.files = None
        self.ready = False
        self.count = 0
        first, last = store.db.execute(
            "SELECT (SELECT min(id) FROM nodes), (SELECT max(id) FROM nodes)"
        ).fetchone()
        if first is None:
            return
        slots = last - first + 1
        # Include gaps and directories. Fall back to the ordered SQL stream
        # for sparse identifiers, small allowances and obviously oversized scans.
        if (
            slots > FRAME_ENTRIES
            or slots * struct.calcsize("P") > eligible * _FACT.size
            or slots * struct.calcsize("P") + eligible * _FACT.size > self.remaining
        ):
            return
        self.first = first
        try:
            self.files = [None] * slots
            self.remaining -= sys.getsizeof(self.files)
            self.body_share = self.remaining // eligible - _FACT.size - sys.getsizeof(b"")
        except MemoryError:
            self.files = None

    def check_budget(self):
        """Drop the optional cache during fill or between complete ID streams."""
        if self.files is None:
            return
        used = self.allowance - self.remaining
        try:
            if self.remaining >= 0 and used <= resources.window().working // 8:
                return
        except MemoryError:
            pass  # Even a fresh host observation may need temporary memory.
        self.ready = False
        self.files = None

    def remember(self, node_id, entry):
        if self.files is None:
            return
        i = node_id - self.first
        if not 0 <= i < len(self.files) or self.files[i] is not None:
            self.files = None
            return
        path, frame, size, cost, mtime, band = entry
        try:
            name = path.encode("utf-8")
            key = band.encode("ascii")
            # The canonical frame often already holds the exact UTF-8 path.
            # Compare bytes once. Escaping or a different layout takes the literal path.
            shared = frame.startswith(b'["') and frame.startswith(name, 2)
            body = (b"" if shared else name) + key + frame
            packed = False
            # An escaped long name can consume several records' worth of space.
            # The share guides packing only. Admission uses actual retained bytes.
            if len(body) > self.body_share:
                candidate = zlib.compress(body, 1)
                if len(candidate) < len(body):
                    body = candidate
                    packed = True
            record = (
                _FACT.pack(
                    size, cost, mtime or 0, mtime is None, shared, packed, len(name), len(key)
                )
                + body
            )
            self.remaining -= sys.getsizeof(record)
        except (MemoryError, struct.error, zlib.error):
            self.files = None
            return
        self.check_budget()
        if self.files is None:
            return
        self.files[i] = record
        self.count += 1

    def seal(self, expected):
        self.ready = self.files is not None and self.count == expected
        if not self.ready:
            self.files = None

    def get(self, node_id):
        i = node_id - self.first
        if not 0 <= i < len(self.files):
            return None
        record = self.files[i]
        if record is None:
            return None
        size, cost, mtime, missing, shared, packed, length, width = _FACT.unpack_from(record)
        start = _FACT.size
        if packed:
            record = zlib.decompress(record[start:])
            start = 0
        stop = start if shared else start + length
        band = record[stop : stop + width].decode("ascii")
        frame = record[stop + width :]
        name = frame[2 : 2 + length] if shared else record[start:stop]
        return name.decode("utf-8"), frame, size, cost, None if missing else mtime, band


@contextmanager
def replay_frames(store, scan, changes):
    """One unpublished connection. Only plans and measurements change during replay."""
    require(
        store.root is None and store.replay_frames is None,
        "RAM_REPLAY",
        "Expected a private project",
    )
    eligible = scan["counts"]["eligible_files"] or 0
    if 0 < eligible <= FRAME_ENTRIES and changes.plans >= 2:
        store.replay_frames = _ReplayFiles(store, scan["snapshot_id"], eligible)
    try:
        yield
    finally:
        store.replay_frames = None


def record(value, progress, previous=None, *, revision=None, measurement=None):
    """Include a link in the existing job result. Never create a recovery file."""
    value.pop("checkpoint", None)
    value.pop("recovery_limit", None)
    value.pop("recovery_gap", None)
    if previous and previous.get("recovery_gap"):
        value["recovery_gap"] = True
        return
    if not progress.job_id:
        return
    prior = previous.get("checkpoint") if previous else None
    if previous and (not prior or prior["changes"] >= MAX_CHANGES):
        if prior or previous.get("recovery_limit"):
            value["recovery_limit"] = MAX_CHANGES
        return
    plan, scan = value["plan"], value["scan"]
    mark = {
        "job": progress.job_id,
        "base": prior["base"] if prior else progress.job_id,
        "changes": prior["changes"] + 1 if prior else 0,
        "proposals": value["proposals"],
        "snapshot": scan["snapshot_id"],
        "inventory": scan["fingerprint"],
        "plan": plan["id"],
        "fingerprint": plan["fingerprint"],
        "label": plan["label"],
        "limit": value["limit_per_database"],
        "queue": value["queue_bytes"],
    }
    if prior:
        mark.update(previous=prior["job"], parent=digest(prior), policy=digest(plan["policy"]))
        samples = prior.get("samples", 0) + int(measurement is not None)
        if samples:
            mark["samples"] = samples
        if measurement is not None:
            mark["measurement"] = digest(measurement)
        elif revision:
            action, edit = revision
            # A replayed parent has a different SQL ID. Bind the operation to
            # the preceding receipt and resolve its parent in the new store.
            value["revision"] = {"action": action, "edit": edit}
            mark["revision"] = digest(value["revision"])
    value["checkpoint"] = mark


def _check(ok):
    require(ok, "RAM_HISTORY", _INVALID)


def _load_entry(control, key, *, by_row=False, fresh=True):
    """Read one receipt within the current queue allowance, including during replay."""
    limit = min(resources.ADDRESSABLE, resources.window(fresh=fresh).queue)
    query = f"""SELECT rowid AS cursor,id,action,
               CASE WHEN {sql_bytes("result")} <= ? THEN result END AS result"""
    try:
        row = control.one(
            query + _LOCAL + (" AND rowid=?" if by_row else " AND id=?"), (limit, key)
        )
        _check(row is not None)
        require(
            row["result"] is not None,
            "RAM_LIMIT",
            _HISTORY_SPACE,
            job=row["id"],
            allowance=limit,
        )
        mark, data = _entry(row)
    except (MemoryError, sqlite3.DataError) as exc:
        raise Problem("RAM_LIMIT", _HISTORY_SPACE, allowance=limit) from exc
    return row["cursor"], mark, data


def _entry(row):
    try:
        _check(row is not None)
        result = json.loads(row["result"])
        mark = result["checkpoint"]
        n = mark["changes"]
        _check(
            mark["job"] == row["id"]
            and type(n) is int
            and 0 <= n <= MAX_CHANGES
            and type(mark["proposals"]) is int
            and type(mark.get("samples", 0)) is int
            and 0 <= mark.get("samples", 0) <= n
            and mark["proposals"] > n - mark.get("samples", 0)
            # The producer may have had a wider address space. Never reuse
            # its historical allowances as an allocation request here.
            and type(mark["limit"]) is int
            and 512 <= mark["limit"] < 2**63
            and type(mark["queue"]) is int
            and 1 <= mark["queue"] < 2**63
            and all(
                isinstance(mark[k], str) and mark[k]
                for k in ("base", "plan", "snapshot", "inventory", "fingerprint", "label")
            )
        )
        if n and "measurement" in mark:
            result.pop("checkpoint")
            _check(
                row["action"] == "sample"
                and result["format"] == "ArchivistSample/2"
                and result["plan_id"] == mark["plan"]
                and "revision" not in mark
                and mark["samples"] > 0
                and digest(result) == mark["measurement"]
            )
            # Keep only the compact projection while walking the chain.
            # Large position lists and signature reports stay in Jobs.
            from . import sampling

            return mark, sampling.observation(result)
        if n:
            plan = result["plan"]
            _check(
                result["saved"] is False
                and isinstance(mark["previous"], str)
                and isinstance(mark["parent"], str)
                and result["scan"]["snapshot_id"] == mark["snapshot"]
                and result["scan"]["fingerprint"] == mark["inventory"]
                and result["proposals"] == mark["proposals"]
                and all(plan[k] == mark[k] for k in ("label", "fingerprint"))
                and plan["id"] == mark["plan"]
                and isinstance(plan["policy"], dict)
                and digest(plan["policy"]) == mark["policy"]
            )
            if "revision" in mark:
                revision = result["revision"]
                action, edit = revision["action"], revision["edit"]
                _check(
                    action in ("revise", "revert")
                    and row["action"] == action
                    and digest(revision) == mark["revision"]
                    and isinstance(edit, dict)
                    and "plan_id" not in edit
                    and "target_plan_id" not in edit
                    and (action != "revert" or not edit)
                )
                return mark, (action, edit)
            _check(row["action"] == "ram_plan")
            return mark, plan["policy"]
        receipt = result.get("export", result)
        _check(
            row["action"] == "export"
            and mark["base"] == row["id"]
            and receipt["readback"] is True
            and receipt["contains_payload"] is False
            and evidence.PROJECT_SCHEMAS.get(receipt["format"], 0) >= 9
            and type(receipt["database_bytes"]) is int
            and 0 < receipt["database_bytes"] <= mark["limit"]
            and type(receipt["bytes"]) is int
            and receipt["bytes"] > 0
            and all(
                isinstance(receipt[k], str) and len(receipt[k]) == 64
                for k in ("sha256", "database_sha256")
            )
            and Path(receipt["path"]).is_absolute()
            and "\0" not in receipt["path"]
        )
        return mark, {k: v for k, v in receipt.items() if k != "checkpoint"}
    except (TypeError, KeyError, ValueError, AttributeError, RecursionError) as exc:
        raise Problem("RAM_HISTORY", _INVALID) from exc


def confirmed(control, value):
    """The job commits after the RAM change. Never extend a missing receipt."""
    mark = value.get("checkpoint")
    if not mark:
        return value
    try:
        _, recorded, _ = _load_entry(control, mark["job"])
        _check(mark == recorded)
    except Problem:
        # A reader can race the final commit. Keep the private marker intact
        # so that a subsequent read can observe successful completion.
        view = dict(value, recovery_gap=True)
        view.pop("checkpoint")
        view.pop("recovered", None)
        return view
    return value


def discover(control, args):
    before = args.get("before", 2**63 - 1)
    if isinstance(before, str) and len(before) <= 19 and before.isascii() and before.isdecimal():
        before = int(before)
    require(
        set(args) <= {"recoveries", "before"}
        and args.get("recoveries") is True
        and type(before) is int
        and 0 < before < 2**63,
        "RAM_OPTIONS",
        "Choose a valid page of saved projects",
    )
    items = []
    deferred = []
    bases = {}
    cursor = None
    for i, row in enumerate(
        control.db.execute(
            "SELECT rowid AS cursor,id,completed"
            + _LOCAL
            + " AND rowid < ? ORDER BY rowid DESC LIMIT ?",
            (before, PAGE + 1),
        )
    ):
        if i == PAGE:
            break
        cursor = str(row["cursor"])
        try:
            _, mark, data = _load_entry(control, row["id"], fresh=i == 0)
            if mark["changes"]:
                del data
                key = mark["base"]
                if key not in bases:
                    _, base, receipt = _load_entry(control, key, fresh=False)
                    _check(not base["changes"])
                    bases[key] = base["snapshot"], receipt["path"], receipt["database_bytes"]
                    del receipt
                snapshot, path, length = bases[key]
                _check(snapshot == mark["snapshot"])
            else:
                path, length = data["path"], data["database_bytes"]
                del data
        except Problem as exc:
            if exc.code == "RAM_LIMIT":
                deferred.append(row["id"])
            continue
        items.append(
            dict(
                job=mark["job"],
                completed=row["completed"],
                label=mark["label"],
                changes=mark["changes"],
                proposals=mark["proposals"],
                samples=mark.get("samples", 0),
                base=mark["base"],
                limit=mark["limit"],
                path=path,
                database_bytes=length,
            )
        )
    else:
        cursor = None
    return dict(
        recoveries=items,
        deferred=deferred,
        before=cursor,
        available=callable(getattr(sqlite3.Connection, "deserialize", None)),
    )


class _Changes:
    """Replay one checked job at a time. Keep only eight bytes per job in the index."""

    def __init__(self, control, progress):
        self.control = control
        self.progress = progress
        self.rows = array("q")
        self.plans = 0
        self.tip = None
        self.base = None

    def __bool__(self):
        return bool(self.rows)

    def __iter__(self):
        parent = self.base
        for i, rowid in enumerate(reversed(self.rows)):
            self.progress.check()
            _, mark, data = _load_entry(self.control, rowid, by_row=True, fresh=i == 0)
            _check(mark.get("parent") == digest(parent) and mark.get("previous") == parent["job"])
            yield mark, data
            del data
            parent = mark
        _check(parent == self.tip)


def history(control, job, progress):
    """Validate a branch before opening its saved image, then recheck links during replay."""
    _check(isinstance(job, str) and 1 <= len(job) <= 128)
    changes = _Changes(control, progress)
    child = None
    while True:
        progress.check()
        rowid, mark, data = _load_entry(control, job, fresh=child is None)
        if child is None:
            changes.tip = mark
        else:
            measured = "measurement" in child
            _check(
                digest(mark) == child.get("parent")
                and mark["changes"] + 1 == child["changes"]
                and mark["proposals"] + (0 if measured else 1) == child["proposals"]
                and mark.get("samples", 0) + int(measured) == child.get("samples", 0)
                and all(mark[k] == child[k] for k in ("base", "snapshot", "inventory"))
                and (not measured or mark["fingerprint"] == child["fingerprint"])
            )
        if not mark["changes"]:
            changes.base = mark
            return mark, data, changes
        del data
        changes.rows.append(rowid)
        changes.plans += int("measurement" not in mark)
        child = mark
        job = mark["previous"]


def _verify(ok):
    require(ok, "RAM_SAVE_CHANGED", "The compressed project differs from the checked local save.")


def _read(stream, length, expected, progress, image=None):
    h = hashlib.sha256()
    for start in range(0, length, 1024**2):
        progress.check()
        size = min(length - start, 1024**2)
        block = stream.read(size)
        _verify(len(block) == size)
        h.update(block)
        if image is not None:
            image[start : start + size] = block
        progress.advance(size)
    _verify(not stream.read(1) and h.hexdigest() == expected)


def _image_room(claim, length, copies):
    room = resources.window(fresh=True)
    require(
        claim.resize(length * copies, room.memory_limit(explicit=True)),
        "RAM_LIMIT",
        "Insufficient room to reopen this project. Free memory or import it on disk.",
        needed=length * copies,
        available=room.available,
    )


def open_saved(receipt, limit, progress):
    """Check both byte streams against local evidence before SQLite sees the image."""
    length = receipt["database_bytes"]
    require(
        resources.fits_database(limit) and length <= limit,
        "RAM_LIMIT",
        "Allow room for the saved database on this host or import it on disk.",
        database_bytes=length,
    )
    require(
        callable(getattr(sqlite3.Connection, "deserialize", None)),
        "RAM_READER",
        "This runtime cannot load a RAM image. Import the saved file into a new disk workspace.",
    )
    progress.check()
    with resources.image_claims.claim("ram") as claim:
        return _load_saved(receipt, limit, progress, claim)


def _load_saved(receipt, limit, progress, claim):
    length = receipt["database_bytes"]
    try:
        path = no_links(Path(receipt["path"]))
        info = path.lstat()
        _verify(stat.S_ISREG(info.st_mode) and info.st_size == receipt["bytes"])
        with path.open("rb") as stream:
            _verify(os.path.samestat(info, os.fstat(stream.fileno())))
            progress.phase("Verify saved project", info.st_size, "bytes")
            _read(stream, info.st_size, receipt["sha256"], progress)
            progress.phase("Load database into RAM", length, "bytes")
            with evidence._project_zip(stream) as archive:
                header = evidence.project_header(archive)
                _verify(
                    header["format"] == receipt["format"]
                    and header["bytes"] == length
                    and header.get("sha256") == receipt["database_sha256"]
                )
                _image_room(claim, length, 2)
                image = bytearray(length)
                # Only the SQLite copy remains to be allocated. Recheck
                # fresh headroom after decompression, immediately before it.
                claim.resize(length, None)
                with archive.open("workspace.sqlite") as saved:
                    _read(saved, length, receipt["database_sha256"], progress, image)
            current = os.fstat(stream.fileno())
            _verify(
                info.st_size == current.st_size
                and info.st_mtime_ns == current.st_mtime_ns
                and os.path.samestat(info, no_links(path).lstat())
            )
        progress.check()
        # SQLite user_version is big endian at byte 60. Compare the saved
        # schema before opening a private copy can upgrade the layout.
        evidence._check_pages(image, length)
        _image_room(claim, length, 1)
        _verify(int.from_bytes(image[60:64], "big") == evidence.PROJECT_SCHEMAS[header["format"]])
        return Store.in_memory(limit, serialised=True, image=image, progress=progress)
    except (MemoryError, OverflowError) as exc:
        raise Problem(
            "RAM_LIMIT",
            "Insufficient room for the image and its SQLite copy. Free memory or import the saved project on disk.",
        ) from exc
    except (OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
        raise Problem(
            "RAM_SAVE_READ",
            "Could not read the checked project. Reconnect its storage or choose another save.",
        ) from exc


def validate(store, mark, progress):
    progress.phase("Check saved project", None, "pages")
    evidence.check_schema(store.db)
    evidence.check_database(store.db)
    _check(
        store.one("SELECT COUNT(*) n FROM snapshots")["n"] == 1
        and store.one("SELECT COUNT(*) n FROM plans")["n"] == mark["proposals"]
        and store.one(
            "SELECT 1 FROM plan_sources WHERE plan_id=? AND snapshot_id=?",
            (mark["plan"], mark["snapshot"]),
        )
    )
