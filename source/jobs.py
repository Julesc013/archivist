"""Durable local execution shared by CLI and HTTP.

The OS lock owns a coordinator, not a time-limited lease. Progress and phase
records are observations; only existing artifact/replica protocols may establish
publication or verification. No restart automatically replays a started attempt.
"""

from __future__ import annotations
import contextlib
import json
import math
import re
import secrets
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from .compat import sql_bytes
from .progress import Progress
from . import operations, workspace_access, execution_evidence, resources
from .store import Store, default_workspace
from .util import (
    Problem,
    atomic_json,
    canonical,
    digest,
    json_read,
    locked,
    no_links,
    now,
    require,
    uid,
)

READ_ACTIONS = frozenset(("jobs", "job", "job_lookup", "job_events"))
CONTROL_ACTIONS = operations.JOB_CONTROLS
ACTIVE = ("QUEUED", "RUNNING")
STOPPED = ("COMPLETE", "FAILED", "CANCELLED", "PAUSED", "WAITING", "INTERRUPTED")
# Compatibility alias for callers; one policy supplies all client paths.
APPROVED = frozenset(operations.APPROVALS)
WAIT_CODES = {
    "JOB_MEMORY": "Free memory, then review and resume the same frozen job.",
    "STAGING_SPACE": "Free staging space, then retry with the same reviewed identities.",
    "DEST_SPACE": "Free destination space or select a new reviewed destination.",
    "BUSY": "Wait for the current workspace or destination owner to finish.",
    "ZSTD_MISSING": "Install the required zstd executable, then retry.",
    "SOURCE_OFFLINE": "Attach the recorded source and check its identity before retrying.",
}

# Host filesystem arguments only. IDs, labels, filters, pool-relative subdirs,
# settings documents and the foreign Windows root of an EFU import are not host
# paths. Preflight actions use the same argument contract as their executions.
PATH_ARGUMENTS = {
    "scan": ("root",),
    "import_efu": ("input",),
    "bind": ("root",),
    "destination": ("path",),
    "register_artifacts": ("bundle",),
    "catalogue_adopt": ("bundle",),
    "build": ("output", "from_archive"),
    "rebind_build": ("path",),
    "rebase_rebind": ("path",),
    "copy": ("bundle",),
    "verify": ("bundle",),
    "replica_verify": ("path",),
    "replica_finalize": ("path",),
    "restore": ("bundle", "output"),
    "collection_restore": ("output", "session"),
    "recovery_find": ("bundle",),
    "plan_review": ("bundle",),
    "export_review": ("bundle", "output"),
    "export_intent": ("output",),
    "handoff_export": ("output",),
    "sealed_copy_manifest": ("bundle", "output"),
    "handoff_bind": ("input",),
    "archive_open": ("input",),
    "archive_verify": ("input",),
    "archive_restore": ("input", "output"),
    "handoff_inspect": ("input",),
    "export_diagnostics": ("output",),
    "history_review": ("output",),
    "history_compact": ("output",),
    "history_inspect": ("path",),
    "freeze_allocation": ("bundle",),
    "allocate": ("bundle",),
    "duplicates": ("bundle",),
    "calibrate": ("bundle",),
    "snapshot_create": ("source", "output"),
    "export": ("root", "output"),
    "ram_plan": ("root",),
    "import": ("input", "output"),
    "migrate": ("input",),
    "export_inventory": ("root", "output"),
    "survey": ("root",),
    "transport_inspect": ("image",),
    "transport_read": ("image", "output"),
    "tape_write": ("image",),
    "tape_capture": ("output",),
}


def _freeze_paths(action, arguments):
    """Bind host paths to enqueue's cwd without resolving arbitrary user links.

    A stopped coordinator may restart from another directory. Stored intent and
    dependency checks must still refer to the caller's original paths. Missing
    sources/new outputs remain valid queued intent; execution retains all normal
    existence, ownership, identity and approval checks.
    """
    operation = action[len("preflight_") :] if action.startswith("preflight_") else action

    def freeze(value, field):
        if value is None or value == "":
            return value
        require(
            isinstance(value, str) and "\0" not in value,
            "JOB_PATH",
            "Job filesystem argument must be a path string",
            argument=field,
        )
        return str(no_links(Path(value), missing_ok=True))

    for key in PATH_ARGUMENTS.get(operation, ()):
        if key == "from_archive" and isinstance(arguments.get(key), list):
            arguments[key] = [freeze(item, key) for item in arguments[key]]
        elif key in arguments:
            arguments[key] = freeze(arguments[key], key)
    if operation == "handoff_bind" and isinstance(arguments.get("bindings"), dict):
        for group in ("sources", "protection"):
            for row in arguments["bindings"].get(group, []):
                row["root"] = freeze(row["root"], "root")
    if operation in ("collection_restore", "transport_write") and "bundles" in arguments:
        require(isinstance(arguments["bundles"], list), "ARGUMENTS", "bundles must be a list")
        arguments["bundles"] = [freeze(value, "bundles") for value in arguments["bundles"]]
    if operation == "transport_write" and "media" in arguments:
        require(
            isinstance(arguments["media"], list)
            and all(isinstance(item, dict) for item in arguments["media"]),
            "ARGUMENTS",
            "Transport media must be a list of descriptors",
        )
        for item in arguments["media"]:
            if "path" in item:
                item["path"] = freeze(item["path"], "media.path")
    if operation == "batch_plan" and "copies" in arguments:
        require(
            isinstance(arguments["copies"], list)
            and all(isinstance(item, dict) for item in arguments["copies"]),
            "ARGUMENTS",
            "Batch copies must be a list of objects",
        )
        for item in arguments["copies"]:
            if "bundle" in item:
                item["bundle"] = freeze(item["bundle"], "copies.bundle")
    if operation == "scan" and arguments.get("es"):
        executable = arguments["es"]
        require(isinstance(executable, str), "JOB_PATH", "ES executable must be a string")
        # A bare command is a PATH lookup, not a relative filesystem filename.
        # Freeze an observed executable; preserve an unavailable command token
        # so capability failure keeps its normal meaning. Empty retains auto.
        if (
            Path(executable).is_absolute()
            or any(char in executable for char in ("/", "\\"))
            or executable.startswith("~")
        ):
            arguments["es"] = freeze(executable, "es")
        else:
            found = shutil.which(executable)
            if found:
                arguments["es"] = freeze(found, "es")
    # Native tape endpoints already require absolute /dev/nstN names. Health
    # device identifiers may use tool-specific syntax. Neither becomes a more
    # permissive relative host path through this queue boundary.
    return arguments


def _json(value):
    return canonical(value).decode("utf-8")


def _error(exc):
    return (
        exc.record()
        if isinstance(exc, Problem)
        else {
            "code": type(exc).__name__,
            "message": str(exc),
        }
    )


def _queueable(action):
    # Import only at the application boundary to keep schema and Store acyclic.
    from .application import HEAVY_READ_ACTIONS, READ_ACTIONS as reads, WRITE_ACTIONS

    return operations.queueable(action, reads, WRITE_ACTIONS, HEAVY_READ_ACTIONS, CONTROL_ACTIONS)


def _check_control(row, expected_generation=None, expected_state=None):
    """Keep a delayed control attached to the attempt the operator saw."""
    if expected_generation is not None:
        require(
            type(expected_generation) is int and expected_generation > 0,
            "JOB_CONTROL",
            "Expected a positive queue generation",
        )
        require(
            expected_generation == row["control_generation"],
            "JOB_CHANGED",
            "A different attempt is current. Refresh Jobs before controlling it.",
        )
    if expected_state is not None:
        require(expected_state in ACTIVE + STOPPED, "JOB_CONTROL", "Unknown expected job state")
        # A queued job may start normally while the request is in transit.
        # A delayed stop must never abandon a now-interrupted attempt.
        require(
            expected_state == row["state"]
            or (expected_state == "QUEUED" and row["state"] == "RUNNING"),
            "JOB_CHANGED",
            "Job state changed. Check its current status before continuing.",
        )


def control_options(args):
    result = {}
    for key in ("expected_generation", "expected_state"):
        if key in args:
            require(args[key] is not None, "JOB_CONTROL", "Job control expectations cannot be null")
            result[key] = args[key]
    return result


# The live observation protocol bounds in-memory work. The durable
# SQLite queue and its history can be much larger.
LIVE_JOBS = 16
HISTORY_PAGE = 100
_SUMMARY = (
    "id,protocol,action,settings_revision,intent_digest,idempotency_key,state,control,"
    "created,updated,completed,attempt_count,control_generation,local_authority,"
    "progress,error,wait_reason"
)
_BINDING = "id,intent_digest,control_generation,attempt_count,state,control,created"


def _control_row(store, ident):
    """Controls need authority and progress, never a second copy of the payload."""
    return store.one(f"SELECT {_BINDING},local_authority,progress FROM jobs WHERE id=?", (ident,))


def _intent_row(store, ident, *, executing=False):
    """A durable job can outlive the resources available when it was submitted."""
    # A request to read a receipt can follow an abrupt drop in memory.
    # Do not borrow the short-lived sample used by ordinary path caches.
    limit = resources.window(fresh=True).queue
    fields = (
        _SUMMARY + f",CASE WHEN {sql_bytes('arguments')}<=:limit THEN arguments END AS arguments"
    )
    if not executing:
        size = sql_bytes("result")
        fields += (
            f",settings_origins,{size} AS result_bytes,"
            f"CASE WHEN {size}<=:limit THEN result END AS result"
        )
    row = store.one(
        f"SELECT {fields} FROM jobs WHERE id=:ident",
        {"limit": limit, "ident": ident},
    )
    require(row is not None, "JOB", "Unknown job", job_id=ident)
    if not executing:
        if (row["result_bytes"] or 0) > limit:
            row["result_omitted"] = True
            del row["result"]
        else:
            del row["result_bytes"]
    if row["arguments"] is None:
        del row["arguments"]
        row["arguments_omitted"] = True
    return row


def _require_intent(row):
    require(not row.get("arguments_omitted"), "JOB_MEMORY", WAIT_CODES["JOB_MEMORY"])


def active_rows(store, columns, limit):
    """Always surface running work, then the front of the waiting queue."""
    for state in ("RUNNING", "QUEUED"):
        rows = store.rows(
            f"SELECT {columns} FROM jobs WHERE state=? ORDER BY created,id LIMIT ?",
            (state, limit),
        )
        yield from rows
        limit -= len(rows)
        if not limit:
            break


def _bindings(store, *states):
    """Page by immutable keys so applying a control cannot skip the next row."""
    for state in states:
        after = None
        while True:
            boundary = "" if after is None else "AND (created,id)>(?,?)"
            rows = store.rows(
                f"SELECT {_BINDING} FROM jobs WHERE state=? {boundary} ORDER BY created,id LIMIT ?",
                (state, *(after or ()), HISTORY_PAGE),
            )
            yield from rows
            if len(rows) < HISTORY_PAGE:
                break
            after = rows[-1]["created"], rows[-1]["id"]


class Journal:
    def __init__(self, workspace, collection_id=None):
        self.workspace = workspace
        self.collection_id = collection_id

    @classmethod
    def for_app(cls, app):
        # Bare workers can expose just a workspace and call(). An open
        # Application also has a specific collection that must match.
        return cls(app.workspace, getattr(app, "collection_id", None))

    def observation_path(self):
        return no_links(self.workspace / "job-live.json", missing_ok=True)

    def live_observation(self):
        """Optional bounded liveness evidence, never execution/terminal authority."""
        path = self.observation_path()
        if not path.exists():
            return None
        value = json_read(path, limit=256 * 1024)
        require(
            isinstance(value, dict)
            and value.get("format") == "ArchivistLiveJobs/1"
            and isinstance(value.get("owner"), str)
            and re.fullmatch(r"coordinator-[0-9a-f]{16}", value["owner"]) is not None
            and type(value.get("observed_unix_seconds")) in (int, float)
            and -1e12 <= value["observed_unix_seconds"] <= 1e12
            and math.isfinite(value["observed_unix_seconds"])
            and type(value.get("closed")) is bool
            and isinstance(value.get("jobs"), list)
            and len(value["jobs"]) <= LIVE_JOBS,
            "JOB_OBSERVATION",
            "Invalid optional live-job observation",
        )
        seen = set()
        for row in value["jobs"]:
            require(
                isinstance(row, dict)
                and isinstance(row.get("id"), str)
                and re.fullmatch(r"task-[0-9a-f]{16}", row["id"]) is not None
                and row["id"] not in seen
                and row.get("state") in ACTIVE
                and isinstance(row.get("intent_digest"), str)
                and re.fullmatch(r"[0-9a-f]{64}", row["intent_digest"]) is not None
                and type(row.get("control_generation")) is int
                and row["control_generation"] > 0
                and type(row.get("attempt_count")) is int
                and row["attempt_count"] >= 0
                and isinstance(row.get("progress"), dict),
                "JOB_OBSERVATION",
                "Invalid live-job entry; observations cannot establish completion",
            )
            progress = row["progress"]
            require(
                all(
                    type(progress.get(key)) in (int, float) and 0 <= progress[key] <= 1e24
                    for key in ("done", "elapsed_seconds", "phase_seconds", "idle_seconds")
                )
                and type(progress.get("finished")) is bool
                and isinstance(progress.get("liveness"), dict)
                and isinstance(progress.get("path"), str)
                and len(progress["path"]) <= 2048
                and progress.get("events") == []
                and progress.get("events_omitted") is True,
                "JOB_OBSERVATION",
                "Invalid bounded progress observation",
            )
            seen.add(row["id"])
        return value

    def publish_observation(self, owner, rows, closed=False):
        with workspace_access.scope(self.workspace):
            self._publish_observation(owner, rows, closed)

    def _publish_observation(self, owner, rows, closed):
        path = self.observation_path()
        if path.exists():
            # A foreign/unrecognised file is retained. A failed observation
            # publisher cannot change the payload/job result.
            self.live_observation()
        value = {
            "format": "ArchivistLiveJobs/1",
            "owner": owner,
            "observed_unix_seconds": time.time(),
            "closed": closed,
            "jobs": rows,
        }
        require(
            len(canonical(value)) <= 256 * 1024,
            "JOB_OBSERVATION",
            "Live-job observation exceeds its bound",
        )
        atomic_json(path, value)

    @staticmethod
    def observed_progress(row, observation):
        if not observation or observation["closed"] or row["state"] not in ACTIVE:
            return
        match = next((value for value in observation["jobs"] if value["id"] == row["id"]), None)
        if not match or any(
            match.get(key) != row.get(key)
            for key in (
                "intent_digest",
                "control_generation",
                "attempt_count",
                "state",
            )
        ):
            return
        age = time.time() - observation["observed_unix_seconds"]
        progress = json.loads(_json(match["progress"]))
        fresh = 0 <= age <= 3
        if fresh and not progress.get("finished"):
            # Only time advances between bounded observations. Counters never
            # advance by extrapolation. Large/backwards wall-clock changes make
            # the relation unknown instead of inventing elapsed/ETA values.
            for key in ("elapsed_seconds", "phase_seconds", "idle_seconds"):
                if type(progress.get(key)) in (int, float):
                    progress[key] = round(progress[key] + age, 2)
            liveness = dict(progress.get("liveness") or {})
            for key in ("worker_checkpoint_age_seconds", "counter_age_seconds"):
                if type(liveness.get(key)) in (int, float):
                    liveness[key] = round(liveness[key] + age, 2)
            progress["liveness"] = liveness
        progress.setdefault("liveness", {}).update(
            coordinator_heartbeat_age_seconds=round(age, 2) if age >= 0 else None,
            observation_stale=not fresh,
            clock_relation="bounded_wall_interval" if fresh else "unknown_or_stale",
        )
        if not fresh or progress.get("idle_seconds", 0) >= 10:
            progress["eta_seconds"] = None
        row["progress"] = progress
        row["progress_source"] = "COORDINATOR_OBSERVATION"

    def overlay_observation(self, row):
        try:
            self.observed_progress(row, self.live_observation())
        except (OSError, Problem, ValueError, TypeError) as exc:
            row["observation_error"] = _error(exc)

    def observed_job(self, ident):
        observation = self.live_observation()
        require(
            observation is not None and not observation["closed"],
            "JOB_STATUS_BUSY",
            "The journal is busy and no current coordinator observation is available",
        )
        row = next((dict(value) for value in observation["jobs"] if value["id"] == ident), None)
        require(row is not None, "JOB_STATUS_BUSY", "No current observation for this job")
        binding = self.control_binding(ident)
        require(
            all(
                row.get(key) == binding.get(key)
                for key in (
                    "id",
                    "intent_digest",
                    "control_generation",
                    "attempt_count",
                    "state",
                )
            ),
            "JOB_STATUS_BUSY",
            "Live observation no longer matches the job binding",
        )
        self.observed_progress(row, observation)
        row.update(
            durable_status_stale=True,
            details_incomplete=True,
            arguments_omitted=True,
            result=None,
            error=None,
            attempts=[],
            steps=[],
        )
        self.overlay_control(row)
        return row

    @contextlib.contextmanager
    def connection(self, impatient=False):
        # Worker and monitor threads do not inherit Application.call's scope.
        # Keep the complete journal operation, including connection cleanup,
        # inside the separately approved control directory's current identity.
        with workspace_access.scope(self.workspace):
            with Store(
                self.workspace,
                create=False,
                expected_collection=self.collection_id,
                busy_timeout=30 if impatient else 10000,
            ) as store:
                yield store

    @contextlib.contextmanager
    def control_lock(self):
        with workspace_access.scope(self.workspace):
            with self._control_lock():
                yield

    @contextlib.contextmanager
    def _control_lock(self):
        deadline = time.monotonic() + 2
        while True:
            holder = locked(self.workspace / ".job-controls.lock")
            try:
                holder.__enter__()
                break
            except Problem as exc:
                if exc.code != "BUSY" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        try:
            yield
        finally:
            holder.__exit__(None, None, None)

    @staticmethod
    def generation(row):
        return row["control_generation"]

    def inbox_path(self, ident):
        require(
            re.fullmatch(r"task-[0-9a-f]{16}", ident) is not None, "JOB", "Invalid job identifier"
        )
        return no_links(self.workspace / "job-controls" / (ident + ".json"), missing_ok=True)

    def binding_path(self, ident):
        return self.inbox_path(ident).with_suffix(".binding.json")

    def publish_binding(self, row):
        with workspace_access.scope(self.workspace):
            self._publish_binding(row)

    def _publish_binding(self, row):
        value = {
            key: row[key]
            for key in (
                "id",
                "intent_digest",
                "control_generation",
                "attempt_count",
                "state",
                "control",
            )
        }
        value["format"] = "ArchivistJobControlBinding/1"
        path = no_links(self.binding_path(row["id"]), missing_ok=True)
        atomic_json(path, value)

    def read_binding(self, ident):
        path = no_links(self.binding_path(ident), missing_ok=True)
        cached = None
        if path.exists():
            row = json_read(path, limit=4096)
            require(
                isinstance(row, dict)
                and row.get("format") == "ArchivistJobControlBinding/1"
                and row.get("id") == ident
                and isinstance(row.get("intent_digest"), str)
                and re.fullmatch(r"[0-9a-f]{64}", row["intent_digest"]) is not None
                and type(row.get("control_generation")) is int
                and row["control_generation"] > 0
                and type(row.get("attempt_count")) is int
                and row["attempt_count"] >= 0
                and row.get("state") in ACTIVE + STOPPED,
                "JOB_CONTROL_CORRUPT",
                "Invalid control binding",
            )
            cached = row
        return cached

    def control_binding(self, ident):
        cached = self.read_binding(ident)
        try:
            with self.connection(impatient=True) as store:
                row = store.one(f"SELECT {_BINDING} FROM jobs WHERE id=?", (ident,))
                require(row is not None, "JOB", "Unknown job", job_id=ident)
                return row
        except sqlite3.OperationalError as exc:
            if cached and ("locked" in str(exc).lower() or "busy" in str(exc).lower()):
                return cached
            raise

    def inbox(self, row, generation=None):
        path = self.inbox_path(row["id"])
        if not path.exists():
            return None
        data = json_read(path, limit=16384)
        require(
            isinstance(data, dict)
            and data.get("format") == "ArchivistJobControl/1"
            and data.get("job_id") == row["id"]
            and data.get("intent_digest") == row["intent_digest"]
            and type(data.get("generation")) is int
            and isinstance(data.get("requests"), list)
            and 1 <= len(data["requests"]) <= 2,
            "JOB_CONTROL_CORRUPT",
            "Job control inbox is not bound to its immutable intent",
        )
        requests = data["requests"]
        require(
            all(
                isinstance(item, dict)
                and item.get("request") in ("PAUSE", "CANCEL")
                and isinstance(item.get("created"), str)
                and isinstance(item.get("id"), str)
                and re.fullmatch(r"control-[0-9a-f]{16}", item["id"]) is not None
                and ("observed_state" not in item or item["observed_state"] in ACTIVE + STOPPED)
                for item in requests
            )
            and len({item["request"] for item in requests}) == len(requests),
            "JOB_CONTROL_CORRUPT",
            "Invalid or duplicate job control records",
        )
        expected = self.generation(row) if generation is None else generation
        return data if data["generation"] == expected else None

    @staticmethod
    def inbox_request(data):
        return (
            ("CANCEL" if any(item["request"] == "CANCEL" for item in data["requests"]) else "PAUSE")
            if data
            else None
        )

    def poller(self, row, generation):
        # Polling can outlive execution on an interrupted job. Keep only
        # the immutable identity required to read this generation's inbox.
        binding = {"id": row["id"], "intent_digest": row["intent_digest"]}
        previous = [0.0, None]

        def poll():
            stamp = time.monotonic()
            if stamp - previous[0] >= 0.1:
                previous[:] = [stamp, self.inbox_request(self.inbox(binding, generation))]
            return previous[1]

        return poll

    def apply_inbox(self, store, row):
        """Import accepted controls after obtaining a short SQLite write transaction."""
        data = self.inbox(row)
        if not data:
            return row
        for item in data["requests"]:
            if store.one(
                "SELECT request_id FROM job_control_receipts WHERE request_id=?", (item["id"],)
            ):
                continue
            store.db.execute(
                "INSERT INTO job_control_receipts VALUES(?,?,?,?,?,?)",
                (
                    item["id"],
                    row["id"],
                    data["generation"],
                    item["request"],
                    item["created"],
                    now(),
                ),
            )
            self.event(
                store,
                row["id"],
                item["request"] + "_REQUESTED",
                {
                    "request_id": item["id"],
                    "generation": data["generation"],
                    "accepted": item["created"],
                    "observed_state": item.get("observed_state"),
                    "transport": "DURABLE_INBOX",
                },
            )
        request = self.inbox_request(data)
        interrupted_cancel = row["state"] == "INTERRUPTED" and any(
            item["request"] == "CANCEL" and item.get("observed_state") == "INTERRUPTED"
            for item in data["requests"]
        )
        accepted = row["state"] in ACTIVE or (
            request == "CANCEL" and (row["state"] in ("PAUSED", "WAITING") or interrupted_cancel)
        )
        if accepted:
            state = (
                row["state"]
                if row["state"] == "RUNNING"
                else ("CANCELLED" if request == "CANCEL" else "PAUSED")
            )
            progress = json.loads(row["progress"])
            progress.update(
                cancel_requested=request == "CANCEL", pause_requested=request == "PAUSE"
            )
            if state != "RUNNING":
                progress.update(finished=True, eta_seconds=None)
            store.db.execute(
                "UPDATE jobs SET state=?,control=?,updated=?,completed=?,progress=? WHERE id=?",
                (
                    state,
                    request,
                    now(),
                    now() if state != "RUNNING" else None,
                    _json(progress),
                    row["id"],
                ),
            )
            if row["state"] == "INTERRUPTED" and state == "CANCELLED":
                self.event(
                    store,
                    row["id"],
                    "CANCELLED",
                    {
                        "previous_state": "INTERRUPTED",
                        "reason": "Explicitly abandoned interrupted intent; outputs and attempt evidence retained",
                    },
                )
            return _control_row(store, row["id"])
        return row

    @staticmethod
    def event(store, ident, kind, data=None, attempt=None):
        store.db.execute(
            "INSERT INTO job_events(job_id,attempt_id,created,kind,data) VALUES(?,?,?,?,?)",
            (ident, attempt, now(), kind, _json(data or {})),
        )

    @staticmethod
    def decode(row, detail=True):
        for key in ("progress", "error", "result", "arguments", "settings_origins"):
            if key in row:
                row[key] = json.loads(row[key]) if row[key] is not None else None
        row["cancel_requested"] = row["control"] == "CANCEL"
        row["pause_requested"] = row["control"] == "PAUSE"
        if not detail:
            for key in ("arguments", "settings_origins", "result"):
                row.pop(key, None)
        return row

    @staticmethod
    def compact(row):
        value = dict(row)
        for key in (
            "arguments",
            "settings_origins",
            "result",
            "attempts",
            "steps",
            "operation_outcome",
        ):
            value.pop(key, None)
        progress = dict(value.get("progress") or {})
        progress["events"] = []
        progress["events_omitted"] = True
        progress.pop("execution_trace", None)
        value["progress"] = progress
        return value

    def show(self, ident, impatient=False):
        with self.connection(impatient=impatient) as store:
            row = self.decode(_intent_row(store, ident))
            self.overlay_control(row)
            row["attempts"] = store.rows(
                "SELECT * FROM job_attempts WHERE job_id=? ORDER BY ordinal DESC LIMIT 100",
                (ident,),
            )
            for attempt in row["attempts"]:
                attempt["error"] = json.loads(attempt["error"]) if attempt["error"] else None
            row["steps"] = []
            row["steps_truncated"] = False
            if row["attempts"]:
                steps = store.rows(
                    "SELECT * FROM job_steps WHERE attempt_id=? ORDER BY ordinal DESC LIMIT 101",
                    (row["attempts"][0]["id"],),
                )
                row["steps_truncated"] = len(steps) > 100
                row["steps"] = steps[:100]
            if row["state"] in ACTIVE:
                self.overlay_observation(row)
            row["operation_outcome"] = execution_evidence.outcome(row)
            return row

    def lookup(self, idempotency_key):
        require(
            isinstance(idempotency_key, str) and 1 <= len(idempotency_key) <= 128,
            "IDEMPOTENCY_KEY",
            "Idempotency key must contain 1 to 128 characters",
        )
        with self.connection() as store:
            row = store.one("SELECT id FROM jobs WHERE idempotency_key=?", (idempotency_key,))
        # Absence observes only current committed acceptance, never proves a
        # timed-out submission cannot still commit. This does not authorize replay.
        return {"job": self.show(row["id"]) if row else None}

    def list(
        self,
        limit=HISTORY_PAGE,
        offset=0,
        compact=False,
        include_active=False,
        impatient=False,
        job_ids=None,
    ):
        from .contracts import Page

        Page(limit, offset)
        require(
            type(compact) is bool and type(include_active) is bool,
            "ARGUMENTS",
            "Job list flags must be booleans",
        )
        if job_ids is not None:
            require(
                not offset
                and not include_active
                and isinstance(job_ids, list)
                and 0 < len(job_ids) <= limit
                and all(isinstance(ident, str) and ident for ident in job_ids)
                and len(set(job_ids)) == len(job_ids),
                "ARGUMENTS",
                "Supply one page of distinct job IDs without a history offset or active supplement",
            )
        with self.connection(impatient=impatient) as store:
            if job_ids is None:
                rows = store.rows(
                    f"SELECT {_SUMMARY} FROM jobs ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            else:
                # Preserve requested order. Even a large history page must
                # work with SQLite builds allowing only 999 bound variables.
                found = {}
                for start in range(0, len(job_ids), HISTORY_PAGE):
                    batch = job_ids[start : start + HISTORY_PAGE]
                    markers = ",".join("?" for _ in batch)
                    for row in store.rows(
                        f"SELECT {_SUMMARY} FROM jobs WHERE id IN ({markers})", batch
                    ):
                        found[row["id"]] = row
                rows = [found[ident] for ident in job_ids if ident in found]
            if include_active:
                present = {row["id"] for row in rows}
                rows.extend(
                    row
                    for row in active_rows(store, _SUMMARY, LIVE_JOBS)
                    if row["id"] not in present
                )
            rows = [self.decode(row, detail=False) for row in rows]
            for row in rows:
                self.overlay_control(row)
            return [self.compact(row) for row in rows] if compact else rows

    def overlay_control(self, row):
        if row["state"] in ACTIVE:
            request = self.inbox_request(self.inbox(row))
            if request:
                row["control"] = request
                row["cancel_requested"] = request == "CANCEL"
                row["pause_requested"] = request == "PAUSE"
                row["progress"].update(
                    cancel_requested=request == "CANCEL", pause_requested=request == "PAUSE"
                )

    def events(self, ident, after=0, limit=100, impatient=False):
        from .contracts import Page

        Page(limit, after)
        with self.connection(impatient=impatient) as store:
            require(
                store.one("SELECT id FROM jobs WHERE id=?", (ident,)) is not None,
                "JOB",
                "Unknown job",
                job_id=ident,
            )
            rows = store.rows(
                "SELECT * FROM job_events WHERE job_id=? AND cursor>? ORDER BY cursor LIMIT ?",
                (ident, after, limit + 1),
            )
            more = len(rows) > limit
            rows = rows[:limit]
            for row in rows:
                row["data"] = json.loads(row["data"])
            return {
                "job_id": ident,
                "events": rows,
                "next_cursor": rows[-1]["cursor"] if rows else after,
                "has_more": more,
            }

    def enqueue(self, app, action, arguments, idempotency_key=None, *, detail=True, _inline=None):
        require(_queueable(action), "ACTION", "Only work/review actions can be queued")
        require(isinstance(arguments, dict), "ARGUMENTS", "Job arguments must be an object")
        if idempotency_key is not None:
            require(
                isinstance(idempotency_key, str) and 1 <= len(idempotency_key) <= 128,
                "IDEMPOTENCY_KEY",
                "Idempotency key must contain 1 to 128 characters",
            )
        if hasattr(app, "resolve_arguments"):
            resolved = app.call("settings_resolve", {"action": action, "arguments": arguments})
        else:
            resolved = {"arguments": arguments, "settings_revision": None, "origins": {}}
        frozen = json.loads(_json(resolved["arguments"]))
        frozen = _freeze_paths(action, frozen)
        if action in (
            "catalogue_adopt",
            "register_artifacts",
            "freeze_allocation",
            "verify",
            "calibrate",
        ) and frozen.get("bundle"):
            from .intent_files import bind_archive

            selected = bind_archive(frozen["bundle"], frozen.get("expected_archive"))
            if selected is not None:
                frozen["expected_archive"] = selected
        if action == "migrate" and frozen.get("input"):
            from .legacy_input import select

            frozen["expected_legacy"], _, _ = select(frozen["input"], frozen.get("expected_legacy"))
        if action == "drive_health":
            from .health import bind_device

            node = bind_device(frozen.get("device"), frozen.get("expected_node"))
            if node is not None:
                frozen["expected_node"] = node
        if action == "staging_pool_save":
            from .staging import bind_attachments

            with self.connection() as store:
                frozen["expected_attachments"] = bind_attachments(
                    store, frozen.get("members"), frozen.get("expected_attachments")
                )
        if action == "collection_allocate" or (
            action == "freeze_allocation" and frozen.get("collection")
        ):
            from . import placement

            with self.connection() as store:
                binding = placement.bind_attachments(
                    store, frozen.get("media"), frozen.get("expected_attachments")
                )
                if binding is not None:
                    frozen["expected_attachments"] = binding
        if action == "replica_detached":
            from .ltfs_lifecycle import bind_finalization

            with self.connection() as store:
                frozen["expected_finalization"], _ = bind_finalization(
                    store, frozen.get("replica_id"), frozen.get("expected_finalization")
                )
        operations.require_approval(action, frozen)
        encoded = _json(frozen)  # Canonical JSON is ASCII, so length counts bytes.
        allowance = resources.window(fresh=True).queue
        require(
            len(encoded) <= allowance,
            "REQUEST_SIZE",
            "Job arguments exceed available memory. Free memory or submit a smaller selection.",
            requested=len(encoded),
            allowance=allowance,
        )
        fingerprint = digest({"action": action, "arguments": frozen})
        ident, timestamp = uid("task"), now()
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            if idempotency_key is not None:
                old = store.one(
                    f"SELECT {_SUMMARY} FROM jobs WHERE idempotency_key=?", (idempotency_key,)
                )
                if old:
                    require(
                        old["intent_digest"] == fingerprint,
                        "IDEMPOTENCY_CONFLICT",
                        "The key already identifies a different immutable job",
                    )
                    if detail:
                        old = _intent_row(store, old["id"])
                    return self.decode(old, detail=detail)
            progress = Progress()
            store.db.execute(
                "INSERT INTO jobs(id,action,arguments,settings_revision,settings_origins,"
                "intent_digest,idempotency_key,state,created,updated,progress) "
                "VALUES(?,?,?,?,?,?,?,'QUEUED',?,?,?)",
                (
                    ident,
                    action,
                    encoded,
                    resolved.get("settings_revision"),
                    _json(resolved.get("origins", {})),
                    fingerprint,
                    idempotency_key,
                    timestamp,
                    timestamp,
                    _json(progress.state()),
                ),
            )
            self.event(store, ident, "QUEUED", {"intent_digest": fingerprint})
            if _inline:
                # A shell-only project must never be left queued for a different
                # process, even if the owner dies immediately after this commit.
                self._start(store, ident, 1, *_inline)
            columns = _SUMMARY + ",settings_origins" if detail else _SUMMARY
            row = store.one(f"SELECT {columns} FROM jobs WHERE id=?", (ident,))
            store.db.commit()
        with self.control_lock():
            # A worker may already hold SQLite. Its claim/retry/finish publishes
            # a newer binding under this same short lock; never overwrite it or
            # reread SQL merely to acknowledge the committed acceptance.
            binding = self.read_binding(ident)
            if binding is None:
                self.publish_binding(row)
            else:
                require(
                    binding["intent_digest"] == row["intent_digest"]
                    and binding["control_generation"] >= row["control_generation"],
                    "JOB_CONTROL_CORRUPT",
                    "Existing control binding does not match the accepted intent",
                )
        # The normalized intent is already a private copy. Re-reading and
        # decoding it here would double peak memory for large submissions.
        row = self.decode(row, detail=detail)
        if detail:
            row.update(arguments=frozen, result=None)
        return row

    def claim(self, ident, owner):
        with self.control_lock(), self.connection(impatient=True) as store:
            store.db.execute("BEGIN IMMEDIATE")
            row = _control_row(store, ident)
            if row is None or row["state"] != "QUEUED":
                return None
            if not row["local_authority"]:
                error = {
                    "code": "IMPORTED_JOB",
                    "message": "Imported evidence requires an explicitly reviewed new local submission",
                }
                store.db.execute(
                    "UPDATE jobs SET state='INTERRUPTED',error=?,updated=? WHERE id=?",
                    (_json(error), now(), ident),
                )
                self.event(store, ident, "AUTHORITY_REVOKED", error)
                store.db.commit()
                return None
            row = self.apply_inbox(store, row)
            if row["state"] != "QUEUED":
                store.db.commit()
                self.publish_binding(row)
                return None
            attempt = uid("attempt")
            self._start(store, ident, row["attempt_count"] + 1, attempt, owner)
            row = _control_row(store, ident)
            store.db.commit()
            self.publish_binding(row)
            return attempt

    def _start(self, store, ident, ordinal, attempt, owner):
        timestamp = now()
        store.db.execute(
            "UPDATE jobs SET state='RUNNING',attempt_count=?,updated=?,completed=NULL,"
            "error=NULL,wait_reason=NULL WHERE id=?",
            (ordinal, timestamp, ident),
        )
        store.db.execute(
            "INSERT INTO job_attempts(id,job_id,ordinal,owner,state,started) "
            "VALUES(?,?,?,?,'RUNNING',?)",
            (attempt, ident, ordinal, owner, timestamp),
        )
        self.event(store, ident, "RUNNING", {"ordinal": ordinal, "owner": owner}, attempt)

    def run_session(self, app, action, arguments, progress):
        """Journal one foreground shell operation without draining unrelated queued work."""
        from .trial import temporary_ref

        require(
            action in ("export", "ram_plan")
            or (
                action in ("revise", "revert", "sample") and temporary_ref(arguments.get("plan_id"))
            ),
            "ACTION",
            "Choose a RAM project operation",
        )
        with workspace_access.scope(self.workspace), locked(self.workspace / ".jobs.lock"):
            attempt = uid("attempt")
            row = self.enqueue(app, action, arguments, _inline=(attempt, uid("shell")))
            ident = progress.job_id = row["id"]
            progress.control_poll = self.poller(row, row["control_generation"])
            try:
                progress.check()
                result = app.call(action, row["arguments"], progress)
            except BaseException as exc:
                error = _error(exc)
                state = {"CANCELLED": "CANCELLED", "PAUSED": "PAUSED"}.get(error["code"], "FAILED")
                try:
                    progress.finish()
                    self.finish(ident, attempt, state, progress.state(), error=error)
                except Exception as journal:
                    raise exc from journal
                raise
            progress.finish()
            self.finish(ident, attempt, "COMPLETE", progress.state(), result=result)
            return result

    def recover(self):
        """Called only after acquiring exclusive coordinator ownership."""
        with self.control_lock(), self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            for row in _bindings(store, "QUEUED", "RUNNING", "INTERRUPTED"):
                if self.inbox(row):
                    self.apply_inbox(store, _control_row(store, row["id"]))
            for row in _bindings(store, "RUNNING"):
                error = {
                    "code": "INTERRUPTED",
                    "message": "The previous coordinator stopped without a durable outcome. "
                    "Reconcile owned outputs before explicitly retrying.",
                }
                progress = json.loads(
                    store.one("SELECT progress FROM jobs WHERE id=?", (row["id"],))["progress"]
                )
                progress["finished"] = True
                progress["eta_seconds"] = None
                store.db.execute(
                    "UPDATE jobs SET state='INTERRUPTED',control=NULL,updated=?,completed=?,"
                    "error=?,progress=? WHERE id=?",
                    (now(), now(), _json(error), _json(progress), row["id"]),
                )
                store.db.execute(
                    "UPDATE job_attempts SET state='INTERRUPTED',completed=?,error=? "
                    "WHERE job_id=? AND state='RUNNING'",
                    (now(), _json(error), row["id"]),
                )
                store.db.execute(
                    "UPDATE job_steps SET state='INTERRUPTED',updated=? "
                    "WHERE job_id=? AND state='RUNNING'",
                    (now(), row["id"]),
                )
                self.event(store, row["id"], "INTERRUPTED", error)
            store.db.commit()
            for row in _bindings(store, "QUEUED", "INTERRUPTED"):
                self.publish_binding(row)

    def checkpoint(self, ident, attempt, state):
        """Best-effort progress. A busy payload transaction must not be stalled."""
        try:
            with self.connection(impatient=True) as store:
                store.db.execute("BEGIN IMMEDIATE")
                active = store.one(
                    "SELECT * FROM job_steps WHERE attempt_id=? ORDER BY ordinal DESC LIMIT 1",
                    (attempt,),
                )
                phase_changed = (
                    not active
                    or active["phase"] != state["phase"]
                    or active["total"] != state["total"]
                    or state["done"] < active["done"]
                )
                if phase_changed:
                    if active:
                        store.db.execute(
                            "UPDATE job_steps SET state='ENDED',updated=? WHERE id=?",
                            (now(), active["id"]),
                        )
                    store.db.execute(
                        "INSERT INTO job_steps(job_id,attempt_id,ordinal,phase,unit,total,done,"
                        "state,started,updated) VALUES(?,?,?,?,?,?,?,'RUNNING',?,?)",
                        (
                            ident,
                            attempt,
                            active["ordinal"] + 1 if active else 1,
                            state["phase"],
                            state["unit"],
                            state["total"],
                            state["done"],
                            now(),
                            now(),
                        ),
                    )
                    self.event(
                        store,
                        ident,
                        "PHASE",
                        {
                            "phase": state["phase"],
                            "unit": state["unit"],
                            "total": state["total"],
                        },
                        attempt,
                    )
                else:
                    store.db.execute(
                        "UPDATE job_steps SET done=?,updated=? WHERE id=?",
                        (state["done"], now(), active["id"]),
                    )
                store.db.execute(
                    "UPDATE jobs SET progress=?,updated=? WHERE id=?", (_json(state), now(), ident)
                )
                store.db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise

    def control(self, ident, request, *, expected_generation=None, expected_state=None):
        require(request in ("CANCEL", "PAUSE"), "JOB_CONTROL", "Unknown job control")
        # This lock serializes tiny inbox writes/queue-generation changes only.
        # It never spans payload work and requires no SQLite write transaction.
        with self.control_lock():
            row = self.control_binding(ident)
            _check_control(row, expected_generation, expected_state)
            data = self.inbox(row)
            existing = self.inbox_request(data) or row["control"]
            accepted = row["state"] in ACTIVE or (
                request == "CANCEL" and row["state"] in ("PAUSED", "WAITING", "INTERRUPTED")
            )
            if existing == "CANCEL" and request == "PAUSE":
                accepted = False
            if not accepted:
                return {
                    "id": ident,
                    "state": row["state"],
                    "cancel_requested": False,
                    "pause_requested": False,
                }
            data = data or {
                "format": "ArchivistJobControl/1",
                "job_id": ident,
                "intent_digest": row["intent_digest"],
                "generation": self.generation(row),
                "requests": [],
            }
            old_request = next(
                (item for item in data["requests"] if item["request"] == request), None
            )
            explicit_abandonment = (
                request == "CANCEL"
                and row["state"] == "INTERRUPTED"
                and old_request is not None
                and old_request.get("observed_state") != "INTERRUPTED"
            )
            if old_request is None or explicit_abandonment:
                if explicit_abandonment:
                    # Recovery already imported the old RUNNING control before
                    # recording INTERRUPTED. Keep its receipt/history; this is
                    # a new explicit decision to abandon that stopped intent.
                    data["requests"] = [
                        item for item in data["requests"] if item["request"] != request
                    ]
                data["requests"].append(
                    {
                        "id": uid("control"),
                        "request": request,
                        "created": now(),
                        "observed_state": row["state"],
                    }
                )
                atomic_json(self.inbox_path(ident), data)
        # Acceptance is durable in the inbox already. Importing its SQL audit may
        # wait until a held payload transaction observes the request and unwinds.
        try:
            with self.connection(impatient=True) as store:
                store.db.execute("BEGIN IMMEDIATE")
                current = _control_row(store, ident)
                self.apply_inbox(store, current)
                store.db.commit()
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
        return {
            "id": ident,
            "state": row["state"]
            if row["state"] == "RUNNING"
            else "CANCELLED"
            if request == "CANCEL"
            else "PAUSED",
            "cancel_requested": request == "CANCEL",
            "pause_requested": request == "PAUSE",
            "control_generation": data["generation"],
            "acceptance": "DURABLE_INBOX",
        }

    def requested(self, ident):
        with self.connection() as store:
            row = store.one("SELECT control FROM jobs WHERE id=?", (ident,))
            return row["control"] if row else "CANCEL"

    def finish(self, ident, attempt, state, progress, result=None, error=None):
        with self.control_lock(), self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            self.apply_inbox(store, _control_row(store, ident))
            store.db.execute(
                "UPDATE jobs SET state=?,updated=?,completed=?,progress=?,result=?,error=?,"
                "wait_reason=? WHERE id=?",
                (
                    state,
                    now(),
                    now(),
                    _json(progress),
                    _json(result) if result is not None else None,
                    _json(error) if error else None,
                    WAIT_CODES.get((error or {}).get("code"))
                    or (
                        result.get("next_action")
                        if state == "WAITING" and isinstance(result, dict)
                        else None
                    ),
                    ident,
                ),
            )
            store.db.execute(
                "UPDATE job_attempts SET state=?,completed=?,error=? WHERE id=?",
                (state, now(), _json(error) if error else None, attempt),
            )
            store.db.execute(
                "UPDATE job_steps SET state=?,updated=? WHERE attempt_id=? AND state='RUNNING'",
                ("ENDED" if state == "COMPLETE" else state, now(), attempt),
            )
            self.event(store, ident, state, {"error": error}, attempt)
            row = _control_row(store, ident)
            store.db.commit()
            self.publish_binding(row)

    def reconcile(self, app, ident, *, expected_generation=None, expected_state=None):
        row = self.show(ident)
        _check_control(row, expected_generation, expected_state)
        require(row["state"] not in ACTIVE, "JOB_ACTIVE", "Active work cannot be reconciled")
        _require_intent(row)
        report = {
            "job_id": ident,
            "state": row["state"],
            "action": row["action"],
            "attempt_count": row["attempt_count"],
            "control_generation": row["control_generation"],
            "payload_verified": False,
            "may_retry": row["state"] != "COMPLETE",
            "automatic_replay": False,
            "guidance": "Retry starts a new attempt. The previous attempt stays in Jobs.",
        }
        if row["action"] == "scan":
            report["guidance"] = "The scan will start again. The previous attempt stays in Jobs."
        elif row["action"] == "build":
            report["guidance"] = (
                "Completed packages must pass verification. Unfinished compression starts over."
            )
        if not row["local_authority"]:
            report["may_retry"] = False
            report["guidance"] = (
                "Imported evidence has no local execution authority. Review "
                "and submit a new local job; recorded approvals cannot be reused."
            )
        if operations.device_reconciliation_required(row["action"]):
            report["may_retry"] = False
            report["guidance"] = (
                "Device position/custody needs explicit adapter reconciliation. "
                "Inspect retained evidence and the selected device, then submit a newly reviewed "
                "operation. This job cannot authorize append, rewind, capture or rewrite."
            )
        preparation = operations.approval_action(row["action"])
        if preparation and report["may_retry"]:
            args = dict(row["arguments"])
            approval = args.pop("approval", None)
            try:
                progress = Progress()
                # A dependency review may exempt this exact stopped job, never
                # all work sharing its action/build. No caller-supplied identity
                # is accepted and the original attempt evidence remains intact.
                progress.job_id = row["id"]
                review = app.call(preparation, args, progress=progress)
                report["review"] = review
                report["approval_matches"] = approval == review.get("approval")
                if row["action"] == "copy" and report["approval_matches"]:
                    prefix = review.get("capacity_breakdown", {}).get("checked_prefix_bytes", 0)
                    report["guidance"] = (
                        f"{prefix:,} bytes matched staging. Retry checks them again before continuing. "
                        if prefix
                        else "Retry checks the existing copy and any completed objects. "
                    ) + "The full replica must pass readback."
                if not report["approval_matches"]:
                    report["may_retry"] = False
                    report["guidance"] = (
                        "Evidence changed. Review and submit a new job. The "
                        "original approval stays in the job history."
                    )
                    if (
                        row["action"] == "build"
                        and review.get("operation") == "build"
                        and review.get("plan_id") == args.get("plan_id")
                        and review.get("output") == args.get("output")
                        and review.get("approval")
                    ):
                        report["next_action"] = "review_build"
                        report["guidance"] = (
                            "Staging evidence changed. Review the same plan, package selection "
                            "and output again. A new job needs your confirmation. It checks "
                            "completed packages and restarts any unfinished package."
                        )
            except Exception as exc:
                report["may_retry"] = False
                report["error"] = _error(exc)
                report["guidance"] = "Retry unavailable. " + report["error"]["message"]
        # The caller needs the complete fresh review. Retain the decision and
        # its digest without duplicating the input routes or approval in SQLite.
        event = dict(report)
        if "review" in event:
            event["review_sha256"] = digest(event.pop("review"))
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            current = store.one("SELECT state,control_generation FROM jobs WHERE id=?", (ident,))
            _check_control(current, report["control_generation"], report["state"])
            self.event(store, ident, "RECONCILED", event)
            store.db.commit()
        if report.get("next_action") == "review_build":
            # The immutable job already stores the full selection. Return it only
            # for a fresh review, without duplicating it in each audit event.
            report["build_arguments"] = args
        return report

    def resume(self, app, ident, *, expected_generation=None, expected_state=None):
        report = self.reconcile(
            app, ident, expected_generation=expected_generation, expected_state=expected_state
        )
        require(report["may_retry"], "JOB_REVIEW", report["guidance"], reconciliation=report)
        with self.control_lock(), self.connection(impatient=True) as store:
            store.db.execute("BEGIN IMMEDIATE")
            current = _control_row(store, ident)
            current = self.apply_inbox(store, current)
            require(
                current["state"] == report["state"]
                and current["control_generation"] == report["control_generation"]
                and current["attempt_count"] == report["attempt_count"],
                "JOB_CHANGED",
                "Job changed during reconciliation; refresh before retrying",
            )
            store.db.execute(
                "UPDATE jobs SET state='QUEUED',control=NULL,control_generation=control_generation+1,updated=?,completed=NULL,error=NULL,"
                "wait_reason=NULL,progress=? WHERE id=?",
                (now(), _json(Progress().state()), ident),
            )
            self.event(store, ident, "REQUEUED", {"previous_attempts": report["attempt_count"]})
            row = _intent_row(store, ident)
            store.db.commit()
            self.publish_binding(row)
        return self.decode(row)


def dispatch(app, action, args):
    journal = Journal.for_app(app)
    if action == "jobs":
        return journal.list(**args)
    if action == "job":
        return journal.show(args["job_id"])
    if action == "job_lookup":
        return journal.lookup(args.get("idempotency_key"))
    if action == "job_events":
        return journal.events(args["job_id"], args.get("after", 0), args.get("limit", 100))
    if action == "job_submit":
        return journal.enqueue(
            app, args["action"], args.get("arguments", {}), args.get("idempotency_key")
        )
    if action in ("job_cancel", "job_pause"):
        return journal.control(
            args["job_id"], "CANCEL" if action == "job_cancel" else "PAUSE", **control_options(args)
        )
    if action == "job_reconcile":
        return journal.reconcile(app, args["job_id"], **control_options(args))
    if action == "job_resume":
        return journal.resume(app, args["job_id"], **control_options(args))
    raise Problem("ACTION", "Unknown job action")


class Coordinator:
    """Single local owner; durable queue remains usable without an open browser."""

    def __init__(self, app, *, ownership=None):
        import concurrent.futures

        self.app = app
        self.lock = threading.RLock()
        self.owner = uid("coordinator")
        self.journal = Journal.for_app(app)
        self._ownership = (
            ownership if ownership is not None else locked(app.workspace / ".jobs.lock")
        )
        if ownership is None:
            with workspace_access.scope(app.workspace):
                self._ownership.__enter__()
        try:
            self.journal.recover()
        except BaseException:
            if ownership is None:
                self._ownership.__exit__(None, None, None)
            raise
        self.executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="archivist-worker"
        )
        self.items = {}
        self._rows = {}
        self._backlog = False
        self._bound_requests = 0
        self._shutdown_lock = threading.Lock()
        self._last_observation = 0.0
        self._observation_lock = threading.Lock()
        self.closed = False
        self._released = False
        self.workspace_generation = secrets.token_urlsafe(24)
        self._wake = threading.Event()
        self._monitor = threading.Thread(target=self._watch, name="archivist-jobs", daemon=True)
        self._monitor.start()

    def require_workspace(self, generation):
        require(
            generation == self.workspace_generation,
            "WORKSPACE_CHANGED",
            "The workspace changed. Reload this page before submitting work; nothing was retried.",
        )

    def bound_app(self, generation):
        with self.lock:
            self.require_workspace(generation)
            return self.app

    @contextlib.contextmanager
    def _binding(self, generation=None, mutation=False):
        """Pin the workspace without holding the coordinator lock over I/O."""
        with self.lock:
            if generation is not None:
                self.require_workspace(generation)
            if mutation:
                require(not self.closed, "CLOSED", "The local service is stopping")
                self._bound_requests += 1
            app, journal = self.app, self.journal
        try:
            yield app, journal
        finally:
            if mutation:
                with self.lock:
                    self._bound_requests -= 1

    def _remember(self, row):
        previous = self._rows.get(row["id"])
        if (
            previous
            and previous["intent_digest"] == row["intent_digest"]
            and previous["control_generation"] > row["control_generation"]
        ):
            # A delayed worker/control observation cannot replace a retry
            # generation already read from the authoritative journal.
            return
        self._rows[row["id"]] = self.journal.compact(row)
        capacity = HISTORY_PAGE + LIVE_JOBS
        if len(self._rows) > capacity:
            for ident in sorted(self._rows, key=lambda key: self._rows[key]["created"]):
                if len(self._rows) <= capacity:
                    break
                if self._rows[ident]["state"] not in ACTIVE or ident not in self.items:
                    del self._rows[ident]

    def _can_schedule(self):
        # One local writer and one successor suffice. Further requests wait
        # in SQLite, without a Future or a second copy of their arguments.
        return sum(not item["future"].done() for item in self.items.values()) < 2

    def submit(self, action, args, workspace_generation=None, idempotency_key=None):
        with self._binding(workspace_generation, mutation=True) as (app, journal):
            row = journal.enqueue(app, action, args, idempotency_key, detail=False)
            with self.lock:
                if row["state"] == "QUEUED" and not self.closed:
                    if not self._backlog and self._can_schedule():
                        self._schedule(row)
                    else:
                        self._backlog = True
                        self._remember(row)
                        self._wake.set()
                else:
                    self._remember(row)
            return row["id"]

    def _schedule(self, row):
        old = self.items.get(row["id"])
        if old and not old["future"].done():
            return
        if old and old["row"]["intent_digest"] == row["intent_digest"]:
            previous = old["row"]
            if previous["control_generation"] > row["control_generation"] or (
                previous["control_generation"] == row["control_generation"]
                and previous["state"] != "QUEUED"
            ):
                # A committed enqueue snapshot can arrive after its adopted
                # worker finishes. A refused claim that now observes QUEUED
                # retry work is still schedulable once that Future has ended.
                return
        record = {
            "id": row["id"],
            "progress": Progress(),
            "app": self.app,
            "row": self.journal.compact(row),
        }
        self.items[row["id"]] = record
        self._remember(row)
        try:
            record["future"] = self.executor.submit(self.run, record)
        except BaseException:
            del self.items[row["id"]]
            raise
        self._prune_items()

    def _prune_items(self):
        for key in list(self.items):
            if len(self.items) <= HISTORY_PAGE:
                break
            record = self.items[key]
            if record["future"].done() and record["row"]["state"] not in ACTIVE:
                del self.items[key]

    def _poll_controls(self, journal, records):
        for record in records:
            if record["future"].done():
                continue
            try:
                with self.lock:
                    bound = record.get("control_row") is not None
                    row = dict(record.get("control_row") or record["row"])
                # Queued work has no control_row until claim. Its original
                # immutable intent/generation still binds an accepted inbox.
                request = journal.inbox_request(journal.inbox(row))
                if not request:
                    continue
                progress = record["progress"]
                with self.lock:
                    if (
                        journal is not self.journal
                        or self.items.get(record["id"]) is not record
                        or record["row"]["control_generation"] != row["control_generation"]
                    ):
                        continue
                    stopped = record["future"].cancel()
                    if not stopped and not bound:
                        # The worker may have started and claimed a newer
                        # explicitly resumed generation before publishing its
                        # control_row. Its own bound poller checks that claim;
                        # this old queued snapshot cannot cancel running work.
                        continue
                    (progress.cancelled if request == "CANCEL" else progress.paused).set()
                    record["row"].update(
                        control=request,
                        cancel_requested=request == "CANCEL",
                        pause_requested=request == "PAUSE",
                    )
                    if stopped:
                        progress.finish()
                        # A successfully cancelled pending Future never claimed
                        # this generation. Its exact durable inbox authorizes a
                        # stopped cache entry even while SQLite is unavailable.
                        record["row"].update(
                            state="CANCELLED" if request == "CANCEL" else "PAUSED",
                            progress=progress.state(),
                        )
                        self._prune_items()
                    self._remember(record["row"])
            except Exception as exc:
                self.monitor_error = _error(exc)

    def _watch(self):
        while True:
            with self.lock:
                if self.closed:
                    return
                journal = self.journal
                records = list(self.items.values())
            self._poll_controls(journal, records)
            try:
                with journal.connection(impatient=True) as store:
                    query = f"SELECT {_SUMMARY} FROM jobs WHERE state='QUEUED' ORDER BY created,id LIMIT ?"
                    rows = store.rows(query, (LIVE_JOBS,))
                    controlled = [
                        row["id"] for row in rows if journal.inbox_request(journal.inbox(row))
                    ]
                    if controlled:
                        # Pending futures may already have stopped from their
                        # durable inbox while SQL was locked. Import the exact
                        # current generation before adopting queue rows again.
                        store.db.execute("BEGIN IMMEDIATE")
                        for ident in controlled:
                            journal.apply_inbox(store, _control_row(store, ident))
                        store.db.commit()
                        rows = store.rows(query, (LIVE_JOBS,))
                with self.lock:
                    if self.closed:
                        return
                    if journal is not self.journal:
                        continue
                    self._backlog = False
                    for row in rows:
                        if not self._can_schedule():
                            self._backlog = True
                            break
                        self._schedule(journal.decode(row))
            except Exception as exc:
                # SQL may be busy while an owned payload runs. This does not
                # suppress its independent stop inbox or live status response.
                self.monitor_error = _error(exc)
            if time.monotonic() - self._last_observation >= 0.5:
                try:
                    self._publish_observation()
                except Exception as exc:
                    self.monitor_error = _error(exc)
            self._wake.wait(0.25)
            self._wake.clear()

    def _publish_observation(self):
        with self._observation_lock:
            with self.lock:
                if self.closed or not any(
                    record["row"]["state"] in ACTIVE for record in self.items.values()
                ):
                    # An idle heartbeat has no work to observe. In particular,
                    # do not make workspace switching intermittently BUSY.
                    self._last_observation = time.monotonic()
                    return
                journal = self.journal
                # Capture row fields while guarded. A worker may journal its
                # terminal outcome as soon as this lock is released; a stale
                # ACTIVE observation still has no completion authority.
                records = [
                    (
                        {
                            key: record["row"].get(key)
                            for key in (
                                "id",
                                "action",
                                "state",
                                "intent_digest",
                                "control_generation",
                                "attempt_count",
                                "created",
                                "started",
                                "control",
                            )
                        },
                        record["progress"],
                    )
                    for record in self.items.values()
                    if record["row"]["state"] in ACTIVE
                ]
                # Capture and pin this active workspace atomically. A terminal
                # transition may finish while the optional frame is flushed;
                # releasing ownership waits until that captured write returns.
                self._bound_requests += 1
            try:
                snapshots = []
                for snapshot, observer in records:
                    progress = observer.state(include_events=False)
                    if len(progress.get("path", "")) > 2048:
                        progress["path"] = progress["path"][:2048]
                        progress["path_truncated"] = True
                    snapshot["progress"] = progress
                    snapshots.append(snapshot)
                journal.publish_observation(self.owner, snapshots)
                self._last_observation = time.monotonic()
            finally:
                with self.lock:
                    self._bound_requests -= 1

    def run(self, record):
        with self.lock:
            if self.closed:
                # A predecessor may finish while shutdown is journalling a
                # pending stop. Leave the queued claim to the shutdown sweep.
                record["progress"].finish()
                return
        journal = Journal.for_app(record["app"])
        attempt = journal.claim(record["id"], self.owner)
        if attempt is None:
            record["progress"].finish()
            # Cancellation or authority revocation can win after the monitor
            # adopts a QUEUED row. Observe its durable outcome instead of
            # leaving that old queue snapshot active forever. A concurrent
            # explicit retry may already have advanced the generation; keep
            # the observed row, never infer CANCELLED merely from refusal.
            row = journal.show(record["id"])
            with self.lock:
                record["row"] = journal.compact(row)
                self._remember(row)
            self._wake.set()
            return
        p = record["progress"]
        # Retention must exclude only this exact durable attempt when checking
        # dependent work; a generic same-action exemption could retire data
        # required by another queued or interrupted job.
        p.job_id = record["id"]
        p.callback = lambda state: journal.checkpoint(record["id"], attempt, state)
        result, error, terminal = None, None, "COMPLETE"
        try:
            with journal.connection() as store:
                row = journal.decode(_intent_row(store, record["id"], executing=True))
            with self.lock:
                record["row"] = journal.compact(row)
                self._remember(row)
                record["control_row"] = record["row"]
            p.control_poll = journal.poller(row, row["control_generation"])
            p.check()
            _require_intent(row)
            try:
                # Publish the first bounded observation before an operation can
                # hold the database; later heartbeats belong to the monitor.
                self._publish_observation()
            except Exception as exc:
                self.monitor_error = _error(exc)
            result = record["app"].call(row["action"], row.pop("arguments"), p)
            if isinstance(result, dict) and result.get("execution_state") == "WAITING":
                terminal = "WAITING"
        except BaseException as exc:
            error = _error(exc)
            terminal = {"CANCELLED": "CANCELLED", "PAUSED": "PAUSED"}.get(
                error["code"], "WAITING" if error["code"] in WAIT_CODES else "FAILED"
            )
        finally:
            p.finish()
        # If terminal journaling fails, leave the durable RUNNING attempt for
        # startup reconciliation, never manufacture a successful task response.
        try:
            journal.finish(record["id"], attempt, terminal, p.state(), result, error)
        except BaseException as exc:
            record["terminal_journal_error"] = _error(exc)
            raise
        with self.lock:
            # This cache changes to a stopped state only after durable finish.
            record["row"].update(state=terminal, progress=p.state(), error=error)
            record["row"] = journal.compact(record["row"])
            record.pop("control_row", None)
            p.control_poll = p.callback = None
            self._remember(record["row"])
        self._wake.set()

    def list(self, details=None, workspace_generation=None):
        with self._binding(workspace_generation) as (_, journal):
            stale = False
            try:
                rows = (
                    [journal.show(details, impatient=True)]
                    if details
                    else journal.list(compact=True, include_active=True, impatient=True)
                )
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                stale = True
                with self.lock:
                    records = list(self.items.values())
                self._poll_controls(journal, records)
                with self.lock:
                    rows = (
                        [dict(self._rows[details])]
                        if details in self._rows
                        else ([dict(row) for row in self._rows.values()] if not details else [])
                    )
                require(
                    rows,
                    "JOB_STATUS_BUSY",
                    "The durable journal is busy and no cached status is available",
                )
            with self.lock:
                require(
                    journal is self.journal,
                    "WORKSPACE_CHANGED",
                    "Workspace changed during status read",
                )
                if workspace_generation is not None:
                    self.require_workspace(workspace_generation)
                for row in rows:
                    self._remember(row)
                active = dict(self.items)
                present = {row["id"] for row in rows}
                # A successful journal read includes the running job and
                # the head of the durable queue. Cached QUEUED
                # records may have been cancelled while waiting for a worker;
                # appending them would resurrect work and unbound this page.
                # Keep memory observations only when the journal is busy,
                # including finished workers whose terminal write failed.
                if stale and not details:
                    rows.extend(
                        dict(record["row"])
                        for ident, record in active.items()
                        if ident not in present and record["row"]["state"] in ACTIVE
                    )
                require(
                    details or len(rows) <= HISTORY_PAGE + LIVE_JOBS,
                    "JOB_STATUS_BUSY",
                    "The journal is busy and current queue controls could not be reconciled",
                )
            binding = ("intent_digest", "control_generation")
            for index, row in enumerate(rows):
                record = active.get(row["id"])
                with self.lock:
                    worker_row = dict(record["row"]) if record else None
                    if record and (
                        self.items.get(row["id"]) is not record
                        or any(worker_row[key] != row[key] for key in binding)
                    ):
                        record = None
                    if stale and record:
                        row.update(journal.compact(worker_row))
                row["progress_source"] = "CACHED_DURABLE" if stale else "DURABLE_JOURNAL"
                if record and row["state"] == "RUNNING":
                    # Progress capture does not hold the coordinator lock over
                    # a worker's observer callback. Recheck its binding after
                    # capture so a newly claimed retry cannot mix generations.
                    progress = record["progress"].state(include_events=bool(details))
                    with self.lock:
                        if self.items.get(row["id"]) is record and all(
                            record["row"][key] == worker_row[key] for key in binding
                        ):
                            row["progress"] = progress
                            row["progress_source"] = "WORKER_MEMORY"
                            if record.get("terminal_journal_error"):
                                row["terminal_outcome_recorded"] = False
                                row["status_error"] = record["terminal_journal_error"]
                row["durable_status_stale"] = stale
                row["coordinator_responded_at"] = now()
                if stale and details:
                    row["details_incomplete"] = True
                rows[index] = row if details else journal.compact(row)
            return rows

    def cancel(self, ident, workspace_generation=None, **expected):
        return self.control(ident, "cancel", workspace_generation, **expected)

    def control(self, ident, action, workspace_generation=None, **expected):
        with self._binding(workspace_generation, mutation=True) as (app, journal):
            require(
                action in ("cancel", "pause", "resume", "reconcile"),
                "JOB_CONTROL",
                "Unknown job control",
            )
            result = dispatch(app, "job_" + action, {"job_id": ident, **control_options(expected)})
            with self.lock:
                record = self.items.get(ident)
            if record and action in ("cancel", "pause"):
                # A delayed acknowledgement can describe a generation already
                # explicitly resumed by another client. Only the current bound
                # inbox may change this worker's flags or cached state.
                self._poll_controls(journal, [record])
            self._wake.set()
            return result

    def wait_for_receipts(self, generation):
        """Give finished work a chance to journal its outcome before quit."""
        with self.lock:
            self.require_workspace(generation)
            finishing = [
                record["future"]
                for record in self.items.values()
                if record["progress"].finished is not None and not record["future"].done()
            ]
        # Journal completion reacquires self.lock. Never wait under it.
        # A timeout grants nothing. The caller must still check busy().
        if finishing:
            import concurrent.futures

            concurrent.futures.wait(finishing, timeout=2)

    def busy(self):
        with self.lock:
            if self._bound_requests or any(
                not record["future"].done() for record in self.items.values()
            ):
                return True
            journal = self.journal
        try:
            with journal.connection(impatient=True) as store:
                return (
                    store.one("SELECT id FROM jobs WHERE state IN ('QUEUED','RUNNING') LIMIT 1")
                    is not None
                )
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                return True
            raise

    def switch_app(self, app, before_publish=None):
        """Caller holds lock and has completed all fallible UI preparation."""
        require(not self.busy(), "BUSY", "Finish or cancel work before changing workspace")
        trials = getattr(self.app, "trials", None)
        if trials is not None:
            require(
                trials.status()["state"] == "empty",
                "RAM_ACTIVE",
                "Open the RAM project, save any changes and close it before switching workspaces",
            )
        journal = Journal.for_app(app)
        if app.workspace == self.app.workspace:
            require(
                journal.collection_id == self.journal.collection_id,
                "WORKSPACE_CHANGED",
                "The collection changed. Restart Archivist to open it.",
            )
            if before_publish:
                before_publish()
            self.app = app
            return
        ownership = locked(app.workspace / ".jobs.lock")
        with workspace_access.scope(app.workspace):
            ownership.__enter__()
        try:
            journal.recover()
            if before_publish:
                before_publish()
        except BaseException:
            ownership.__exit__(None, None, None)
            raise
        previous = self._ownership
        self.app, self.journal, self._ownership = app, journal, ownership
        self.items.clear()
        self._rows.clear()
        self._backlog = False
        previous.__exit__(None, None, None)
        self._wake.set()

    def close(self):
        with self._shutdown_lock:
            with self.lock:
                if self._released:
                    return
                self.closed = True
                journal = self.journal
                records = list(self.items.values())

            def stop(row):
                try:
                    journal.control(
                        row["id"],
                        "CANCEL",
                        expected_generation=row["control_generation"],
                        expected_state=row["state"],
                    )
                except Exception as exc:
                    self.monitor_error = _error(exc)

            # Record the stop before exposing a cancelled Future. Even
            # under an exclusive payload lock, the independent inbox can
            # accept it. Revisit uncommitted queue rows after shutdown.
            for record in records:
                future = record["future"]
                if future.done():
                    continue
                stop(record["row"])
                if future.cancel():
                    record["progress"].finish()
                elif not future.done():
                    record["progress"].cancelled.set()
            self._wake.set()
            self._monitor.join()
            self.executor.shutdown(wait=True)

            # The payload has released its transaction. Read all waiting
            # generations in bounded pages while we still own the workspace.
            try:
                with journal.connection() as store:
                    for row in _bindings(store, "QUEUED"):
                        stop(row)
            except (Problem, OSError, sqlite3.Error) as exc:
                # If control storage was lost, never reacquire write authority
                # for its replacement or report a successful cancellation.
                self.monitor_error = _error(exc)
            trials = getattr(self.app, "trials", None)
            if trials is not None:
                trials.close()
            try:
                journal.publish_observation(self.owner, [], closed=True)
            except Exception as exc:
                self.monitor_error = _error(exc)
            try:
                # Unlock/close only release the already owned descriptor and
                # must still run when control authority has been revoked. The
                # lock helper checks its binding without mutating the pathname.
                self._ownership.__exit__(None, None, None)
            finally:
                self._released = True


class JobObserver:
    """Status observer without initialization locks; SQLite needs control authority."""

    def __init__(self, workspace=None, *, workspace_approval=None):
        from .compat import require_runtime

        require_runtime()
        self.workspace = no_links(Path(workspace or default_workspace()))
        require(
            (self.workspace / "workspace.sqlite").is_file(),
            "WORKSPACE_MISSING",
            "Workspace not found",
        )
        if workspace_approval is not None:
            workspace_access.approve(self.workspace, workspace_approval)
        workspace_access.authority(self.workspace)
        self.journal = Journal(self.workspace)

    def call(self, action, arguments):
        ident = arguments["job_id"]
        try:
            if action == "job":
                return self.journal.show(ident, impatient=True)
            if action == "job_events":
                return self.journal.events(
                    ident, arguments.get("after", 0), arguments.get("limit", 100), impatient=True
                )
            raise Problem("ACTION", "Unsupported read-only job observation")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            if action == "job":
                return self.journal.observed_job(ident)
            # Preserve the cursor while SQL is unavailable; do not claim that
            # no later event exists, and do not consume or discard any history.
            return {
                "job_id": ident,
                "events": [],
                "next_cursor": arguments.get("after", 0),
                "has_more": False,
                "durable_status_stale": True,
            }


def request_job_control(workspace, job_id, action, *, workspace_approval=None, **expected):
    """Stop-only entry that works even while a payload holds SQLite EXCLUSIVE."""
    from .compat import require_runtime

    require_runtime()
    require(action in ("pause", "cancel"), "JOB_CONTROL", "Only stop requests are accepted")
    root = no_links(Path(workspace or default_workspace()))
    require((root / "workspace.sqlite").is_file(), "WORKSPACE_MISSING", "Workspace not found")
    workspace_access.approve(root, workspace_approval)
    with workspace_access.scope(root):
        return Journal(root).control(
            job_id, "PAUSE" if action == "pause" else "CANCEL", **control_options(expected)
        )
