"""Durable local execution shared by CLI and HTTP.

The OS lock owns a coordinator, not a time-limited lease. Progress and phase
records are observations; only existing artifact/replica protocols may establish
publication or verification. No restart automatically replays a started attempt.
"""

from __future__ import annotations
import concurrent.futures
import contextlib
import json
import secrets
import sqlite3
import threading
from .progress import Progress
from .store import Store
from .util import Problem, canonical, digest, locked, now, require, uid

READ_ACTIONS = frozenset(("jobs", "job", "job_events", "job_reconcile"))
CONTROL_ACTIONS = frozenset(("job_submit", "job_cancel", "job_pause", "job_resume"))
ACTIVE = ("QUEUED", "RUNNING")
STOPPED = ("COMPLETE", "FAILED", "CANCELLED", "PAUSED", "WAITING", "INTERRUPTED")
APPROVED = frozenset(
    (
        "build",
        "copy",
        "restore",
        "rebind_build",
        "replica_verify",
        "snapshot_create",
        "snapshot_remove",
    )
)
WAIT_CODES = {
    "STAGING_SPACE": "Free staging space, then retry with the same reviewed identities.",
    "DEST_SPACE": "Free destination space or select a new reviewed destination.",
    "BUSY": "Wait for the current workspace or destination owner to finish.",
    "ZSTD_MISSING": "Install the required zstd executable, then retry.",
    "SOURCE_OFFLINE": "Attach the recorded source and check its identity before retrying.",
}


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


def _page(limit, offset=0):
    require(
        isinstance(limit, int)
        and not isinstance(limit, bool)
        and 1 <= limit <= 1000
        and isinstance(offset, int)
        and offset >= 0,
        "PAGE",
        "Invalid page range",
    )


def _queueable(action):
    # Import only at the application boundary to keep schema and Store acyclic.
    from .application import HEAVY_READ_ACTIONS, READ_ACTIONS as reads, WRITE_ACTIONS

    return action not in CONTROL_ACTIONS and (
        action in WRITE_ACTIONS | HEAVY_READ_ACTIONS
        or (action in reads and action.startswith("preflight_"))
    )


class Journal:
    def __init__(self, workspace):
        self.workspace = workspace

    @contextlib.contextmanager
    def connection(self, impatient=False):
        with Store(self.workspace, create=False) as store:
            if impatient:
                store.db.execute("PRAGMA busy_timeout=30")
            yield store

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

    def show(self, ident):
        with self.connection() as store:
            row = store.one("SELECT * FROM jobs WHERE id=?", (ident,))
            require(row is not None, "JOB", "Unknown job", job_id=ident)
            row = self.decode(row)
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
            return row

    def list(self, limit=100, offset=0):
        _page(limit, offset)
        with self.connection() as store:
            return [
                self.decode(row, detail=False)
                for row in store.rows(
                    "SELECT * FROM jobs ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]

    def events(self, ident, after=0, limit=100):
        _page(limit, after)
        with self.connection() as store:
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

    def enqueue(self, app, action, arguments, idempotency_key=None):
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
        require(len(canonical(frozen)) <= 1024 * 1024, "REQUEST_SIZE", "Job arguments exceed 1 MiB")
        fingerprint = digest({"action": action, "arguments": frozen})
        ident, timestamp = uid("task"), now()
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            if idempotency_key is not None:
                old = store.one("SELECT * FROM jobs WHERE idempotency_key=?", (idempotency_key,))
                if old:
                    require(
                        old["intent_digest"] == fingerprint,
                        "IDEMPOTENCY_CONFLICT",
                        "The key already identifies a different immutable job",
                    )
                    return self.decode(old)
            count = store.db.execute(
                "SELECT COUNT(*) FROM jobs WHERE state IN ('QUEUED','RUNNING')"
            ).fetchone()[0]
            require(count < 16, "QUEUE_FULL", "Queue limit reached")
            progress = Progress()
            store.db.execute(
                "INSERT INTO jobs(id,action,arguments,settings_revision,settings_origins,"
                "intent_digest,idempotency_key,state,created,updated,progress) "
                "VALUES(?,?,?,?,?,?,?,'QUEUED',?,?,?)",
                (
                    ident,
                    action,
                    _json(frozen),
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
            store.db.commit()
        return self.show(ident)

    def claim(self, ident, owner):
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            row = store.one("SELECT * FROM jobs WHERE id=?", (ident,))
            if row is None or row["state"] != "QUEUED":
                return None
            attempt, ordinal, timestamp = uid("attempt"), row["attempt_count"] + 1, now()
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
            store.db.commit()
            return attempt

    def recover(self):
        """Called only after acquiring exclusive coordinator ownership."""
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            for row in store.rows("SELECT id,progress FROM jobs WHERE state='RUNNING'"):
                error = {
                    "code": "INTERRUPTED",
                    "message": "The previous coordinator stopped without a durable outcome. "
                    "Reconcile owned outputs before explicitly retrying.",
                }
                progress = json.loads(row["progress"])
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

    def control(self, ident, request):
        require(request in ("CANCEL", "PAUSE"), "JOB_CONTROL", "Unknown job control")
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            row = store.one("SELECT * FROM jobs WHERE id=?", (ident,))
            require(row is not None, "JOB", "Unknown job", job_id=ident)
            accepted = row["state"] in ACTIVE or (
                request == "CANCEL" and row["state"] in ("PAUSED", "WAITING")
            )
            if row["control"] == "CANCEL" and request == "PAUSE":
                accepted = False
            if accepted:
                state = row["state"]
                progress = json.loads(row["progress"])
                if state != "RUNNING":
                    state = "CANCELLED" if request == "CANCEL" else "PAUSED"
                    progress.update(finished=True, eta_seconds=None)
                progress.update(
                    cancel_requested=request == "CANCEL", pause_requested=request == "PAUSE"
                )
                store.db.execute(
                    "UPDATE jobs SET state=?,control=?,updated=?,completed=?,progress=? WHERE id=?",
                    (
                        state,
                        request,
                        now(),
                        now() if state != "RUNNING" else None,
                        _json(progress),
                        ident,
                    ),
                )
                if row["control"] != request:
                    self.event(store, ident, request + "_REQUESTED", {"state": state})
                store.db.commit()
            return {
                "id": ident,
                "state": state if accepted else row["state"],
                "cancel_requested": accepted and request == "CANCEL",
                "pause_requested": accepted and request == "PAUSE",
            }

    def requested(self, ident):
        with self.connection() as store:
            row = store.one("SELECT control FROM jobs WHERE id=?", (ident,))
            return row["control"] if row else "CANCEL"

    def finish(self, ident, attempt, state, progress, result=None, error=None):
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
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
                    WAIT_CODES.get((error or {}).get("code")),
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
            store.db.commit()

    def reconcile(self, app, ident):
        row = self.show(ident)
        require(row["state"] not in ACTIVE, "JOB_ACTIVE", "Active work cannot be reconciled")
        report = {
            "job_id": ident,
            "state": row["state"],
            "action": row["action"],
            "attempt_count": row["attempt_count"],
            "payload_verified": False,
            "may_retry": row["state"] != "COMPLETE",
            "automatic_replay": False,
            "guidance": "Retry is explicit. Completed owned packages are checked by the "
            "operation's existing recovery protocol; partial streams restart.",
        }
        if row["action"] in APPROVED and report["may_retry"]:
            args = dict(row["arguments"])
            approval = args.pop("approval", None)
            try:
                review = app.call("preflight_" + row["action"], args)
                report["review"] = review
                report["approval_matches"] = approval == review.get("approval")
                if not report["approval_matches"]:
                    report["may_retry"] = False
                    report["guidance"] = (
                        "Evidence changed. Review and submit a new job; the "
                        "original immutable approval is retained for audit."
                    )
            except Exception as exc:
                report["may_retry"] = False
                report["error"] = _error(exc)
        # Future device writers must supply their own read-only reconciliation.
        if row["action"].startswith(("tape_", "raw_", "robot_")):
            report["may_retry"] = False
            report["guidance"] = "Device position/custody needs explicit adapter reconciliation."
        with self.connection() as store:
            self.event(store, ident, "RECONCILED", report)
            store.db.commit()
        return report

    def resume(self, app, ident):
        report = self.reconcile(app, ident)
        require(report["may_retry"], "JOB_REVIEW", report["guidance"], reconciliation=report)
        with self.connection() as store:
            store.db.execute("BEGIN IMMEDIATE")
            current = store.one("SELECT state,attempt_count FROM jobs WHERE id=?", (ident,))
            require(
                current["state"] == report["state"]
                and current["attempt_count"] == report["attempt_count"],
                "JOB_CHANGED",
                "Job changed during reconciliation; refresh before retrying",
            )
            count = store.db.execute(
                "SELECT COUNT(*) FROM jobs WHERE state IN ('QUEUED','RUNNING')"
            ).fetchone()[0]
            require(count < 16, "QUEUE_FULL", "Queue limit reached")
            store.db.execute(
                "UPDATE jobs SET state='QUEUED',control=NULL,updated=?,completed=NULL,error=NULL,"
                "wait_reason=NULL,progress=? WHERE id=?",
                (now(), _json(Progress().state()), ident),
            )
            self.event(store, ident, "REQUEUED", {"previous_attempts": report["attempt_count"]})
            store.db.commit()
        return self.show(ident)


def dispatch(app, action, args):
    journal = Journal(app.workspace)
    if action == "jobs":
        return journal.list(**args)
    if action == "job":
        return journal.show(args["job_id"])
    if action == "job_events":
        return journal.events(args["job_id"], args.get("after", 0), args.get("limit", 100))
    if action == "job_submit":
        return journal.enqueue(
            app, args["action"], args.get("arguments", {}), args.get("idempotency_key")
        )
    if action in ("job_cancel", "job_pause"):
        return journal.control(args["job_id"], "CANCEL" if action == "job_cancel" else "PAUSE")
    if action == "job_reconcile":
        return journal.reconcile(app, args["job_id"])
    if action == "job_resume":
        return journal.resume(app, args["job_id"])
    raise Problem("ACTION", "Unknown job action")


class Coordinator:
    """Single local owner; durable queue remains usable without an open browser."""

    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.owner = uid("coordinator")
        self.journal = Journal(app.workspace)
        self._ownership = locked(app.workspace / ".jobs.lock")
        self._ownership.__enter__()
        try:
            self.journal.recover()
        except BaseException:
            self._ownership.__exit__(None, None, None)
            raise
        self.executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="archivist-worker"
        )
        self.items = {}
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

    def submit(self, action, args, workspace_generation=None, idempotency_key=None):
        with self.lock:
            if workspace_generation is not None:
                self.require_workspace(workspace_generation)
            require(not self.closed, "CLOSED", "The local service is stopping")
            row = self.journal.enqueue(self.app, action, args, idempotency_key)
            if row["state"] == "QUEUED":
                self._schedule(row)
            return row["id"]

    def _schedule(self, row):
        old = self.items.get(row["id"])
        if old and not old["future"].done():
            return
        record = {"id": row["id"], "progress": Progress(), "app": self.app}
        self.items[row["id"]] = record
        try:
            record["future"] = self.executor.submit(self.run, record, row["arguments"])
        except BaseException:
            del self.items[row["id"]]
            raise
        for key in list(self.items):
            if len(self.items) <= 100:
                break
            if self.items[key]["future"].done():
                del self.items[key]

    def _watch(self):
        while True:
            with self.lock:
                if self.closed:
                    return
                try:
                    with self.journal.connection() as store:
                        rows = store.rows(
                            "SELECT * FROM jobs WHERE state='QUEUED' ORDER BY created,id LIMIT 16"
                        )
                    for row in rows:
                        self._schedule(self.journal.decode(row))
                    for ident, record in list(self.items.items()):
                        if record["future"].done():
                            continue
                        request = self.journal.requested(ident)
                        if request:
                            if request == "CANCEL":
                                record["progress"].cancelled.set()
                            else:
                                record["progress"].paused.set()
                            if record["future"].cancel():
                                record["progress"].finish()
                except Exception as exc:
                    # No claims or replay after journal failure. Existing workers
                    # keep their payload protocol and durable terminal journaling.
                    self.monitor_error = _error(exc)
            self._wake.wait(0.25)
            self._wake.clear()

    def run(self, record, args):
        journal = Journal(record["app"].workspace)
        attempt = journal.claim(record["id"], self.owner)
        if attempt is None:
            record["progress"].finish()
            return
        p = record["progress"]
        p.callback = lambda state: journal.checkpoint(record["id"], attempt, state)
        result, error, terminal = None, None, "COMPLETE"
        try:
            p.check()
            row = journal.show(record["id"])
            result = record["app"].call(row["action"], args, p)
        except BaseException as exc:
            error = _error(exc)
            terminal = {"CANCELLED": "CANCELLED", "PAUSED": "PAUSED"}.get(
                error["code"], "WAITING" if error["code"] in WAIT_CODES else "FAILED"
            )
        finally:
            p.finish()
        # If terminal journaling fails, leave the durable RUNNING attempt for
        # startup reconciliation, never manufacture a successful task response.
        journal.finish(record["id"], attempt, terminal, p.state(), result, error)

    def list(self, details=None, workspace_generation=None):
        with self.lock:
            if workspace_generation is not None:
                self.require_workspace(workspace_generation)
            if details:
                rows = [self.journal.show(details)]
            else:
                rows = self.journal.list()
            for row in rows:
                active = self.items.get(row["id"])
                if active and row["state"] == "RUNNING":
                    row["progress"] = active["progress"].state()
            return rows

    def cancel(self, ident, workspace_generation=None):
        return self.control(ident, "cancel", workspace_generation)

    def control(self, ident, action, workspace_generation=None):
        with self.lock:
            if workspace_generation is not None:
                self.require_workspace(workspace_generation)
            require(
                action in ("cancel", "pause", "resume", "reconcile"),
                "JOB_CONTROL",
                "Unknown job control",
            )
            result = dispatch(self.app, "job_" + action, {"job_id": ident})
            record = self.items.get(ident)
            if record and action in ("cancel", "pause"):
                if result["state"] in ACTIVE or result.get(action + "_requested"):
                    if action == "cancel":
                        record["progress"].cancelled.set()
                    else:
                        record["progress"].paused.set()
                    if record["future"].cancel():
                        record["progress"].finish()
            self._wake.set()
            return result

    def busy(self):
        with self.journal.connection() as store:
            return (
                store.one("SELECT id FROM jobs WHERE state IN ('QUEUED','RUNNING') LIMIT 1")
                is not None
            )

    def switch_app(self, app, before_publish=None):
        """Caller holds lock and has completed all fallible UI preparation."""
        require(not self.busy(), "BUSY", "Finish or cancel work before changing workspace")
        if app.workspace == self.app.workspace:
            if before_publish:
                before_publish()
            self.app = app
            return
        ownership = locked(app.workspace / ".jobs.lock")
        ownership.__enter__()
        journal = Journal(app.workspace)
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
        previous.__exit__(None, None, None)
        self._wake.set()

    def close(self):
        with self.lock:
            if self._released:
                return
            self.closed = True
            for row in self.journal.list():
                if row["state"] in ACTIVE:
                    self.cancel(row["id"])
            self._wake.set()
        self._monitor.join()
        self.executor.shutdown(wait=True)
        self._ownership.__exit__(None, None, None)
        self._released = True
