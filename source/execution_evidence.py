"""Bounded observations of shared dispatch and actual native launch seams.

Evidence is descriptive, never authorization. It records no process environment,
stdin, stdout or stderr contents. Child completion means an observed return code,
not archive verification or physical-media durability.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import hashlib
import re
import subprocess
import threading

from .util import canonical

_current = contextvars.ContextVar("archivist_execution_evidence", default=None)
MAX_COMMANDS = 16
MAX_COMMAND_BYTES = 4096
MAX_STAGES = 16


def _code(value):
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value)
        else "UNCLASSIFIED"
    )


class Trace:
    def __init__(self, action):
        self.lock = threading.RLock()
        self.action = action
        self.intent_digest = None
        self.stages = []
        self.commands = []
        self.children = []
        self.omitted_commands = 0
        self.omitted_stages = 0
        self.closed = False
        self.result_state = None
        self.recording_errors = 0

    def stage(self, name, state="executed", **evidence):
        with self.lock:
            if len(self.stages) >= MAX_STAGES:
                self.omitted_stages += 1
                return
            self.stages.append(
                {
                    "id": name,
                    "title": name.replace("_", " ").capitalize(),
                    "state": state,
                    "evidence": evidence,
                }
            )

    def bind(self, action, arguments):
        # The digest binds the complete effective arguments without exporting
        # a token, free-text log, path list, or reusable authority.
        safe = {
            key: value
            for key, value in arguments.items()
            if key
            not in ("approval", "workspace_approval", "idempotency_key", "token", "session_token")
        }
        self.intent_digest = hashlib.sha256(
            canonical({"action": action, "arguments": safe})
        ).hexdigest()
        self.stage("effective_intent_resolved", argument_count=len(safe))

    def requested(self, argv, kwargs):
        with self.lock:
            if len(self.commands) >= MAX_COMMANDS:
                self.omitted_commands += 1
                return None
            # Never interpolate this evidence into a shell. Bound all retained
            # arguments; truncation disables any claim that the list is complete.
            values = list(argv) if isinstance(argv, (tuple, list)) else []
            retained, budget, complete = [], MAX_COMMAND_BYTES, bool(values)
            for value in values[:256]:
                text = str(value)
                encoded = canonical(text)
                if len(encoded) > budget:
                    complete = False
                    break
                retained.append(text)
                budget -= len(encoded)
            complete = complete and len(retained) == len(values)
            row = {
                "id": "native-" + str(len(self.commands) + 1),
                "argv": retained,
                "arguments_complete": complete,
                "argument_count": len(values),
                "state": "launch_requested",
                "returncode": None,
                "shell": bool(kwargs.get("shell", False)),
                "copyable": False,
                "environment": "explicit mapping (values withheld)"
                if kwargs.get("env") is not None
                else "inherited (values withheld)",
                "cwd": _bounded_text(str(kwargs["cwd"]), 4096)
                if kwargs.get("cwd") is not None
                else None,
                "cwd_complete": kwargs.get("cwd") is None
                or len(canonical(str(kwargs["cwd"]))) <= 4096,
                "routing": {
                    name: self._route(kwargs.get(name)) for name in ("stdin", "stdout", "stderr")
                },
                "inherited_descriptor_count": len(kwargs.get("pass_fds", ())),
            }
            self.commands.append(row)
            return row

    @staticmethod
    def _route(value):
        if value is None:
            return "inherited"
        if isinstance(value, int):
            return {-1: "pipe", -2: "stdout", -3: "null"}.get(value, "explicit descriptor")
        return "explicit stream/descriptor"

    def close(self):
        with self.lock:
            for row, process in self.children:
                try:
                    code = process.poll()
                except Exception:
                    row["state"] = "completion_unobserved"
                else:
                    if type(code) is int:
                        row.update(state="exit_observed", returncode=code)
                    else:
                        row["state"] = "completion_unobserved"
            self.children = []
            self.closed = True

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(
                {
                    "format": "ArchivistExecutionTrace/1",
                    "action": self.action,
                    "intent_digest": self.intent_digest,
                    "stages": self.stages,
                    "native_commands": self.commands,
                    "commands_omitted": self.omitted_commands,
                    "stages_omitted": self.omitted_stages,
                    "closed": self.closed,
                    "result_state": self.result_state,
                    "recording_errors": self.recording_errors,
                    "evidence_basis": "Observed shared-dispatch milestones and native launch seams; not a syscall transcript.",
                }
            )


def _bounded_text(value, maximum):
    if len(canonical(value)) <= maximum:
        return value
    low, high = 0, len(value)
    while low < high:
        mid = (low + high + 1) // 2
        if len(canonical(value[:mid])) <= maximum:
            low = mid
        else:
            high = mid - 1
    return value[:low]


def _observe(callback, *args, **kwargs):
    try:
        return callback(*args, **kwargs)
    except Exception:
        current = _current.get()
        if current is not None:
            current.recording_errors += 1
        return None


@contextlib.contextmanager
def scope(progress, action):
    parent = _current.get()
    if parent is not None:
        yield parent
        return
    trace = Trace(action)
    token = _current.set(trace)
    if progress is not None:
        progress.execution_trace = trace
    _observe(trace.stage, "dispatch_entered")
    try:
        yield trace
    except BaseException as exc:
        _observe(
            trace.stage,
            "operation_failed",
            "failed",
            code=_code(getattr(exc, "code", type(exc).__name__)),
        )
        raise
    finally:
        # Observation errors must not replace an archival worker's result/error.
        try:
            _observe(trace.close)
        finally:
            _current.reset(token)


def bind_intent(action, arguments):
    current = _current.get()
    if current is not None:
        _observe(current.bind, action, arguments)


def stage(name, state="executed", **evidence):
    current = _current.get()
    if current is not None:
        _observe(current.stage, name, state, **evidence)


def returned(result):
    current = _current.get()
    if current is not None:
        current.result_state = (
            _code(result.get("state"))
            if isinstance(result, dict) and result.get("state") is not None
            else None
        )
        state = (
            "waiting"
            if isinstance(result, dict) and result.get("execution_state") == "WAITING"
            else "executed"
        )
        _observe(current.stage, "operation_returned", state, result_state=current.result_state)


def start(argv, **kwargs):
    current = _current.get()
    row = _observe(current.requested, argv, kwargs) if current is not None else None
    try:
        process = subprocess.Popen(argv, **kwargs)
    except BaseException as exc:
        if row is not None:
            row.update(state="launch_failed", error_type=_code(type(exc).__name__))
        raise
    if row is not None:
        row["state"] = "started"
        current.children.append((row, process))
    return process


def run(argv, **kwargs):
    current = _current.get()
    routing = dict(kwargs)
    if kwargs.get("capture_output"):
        routing.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if kwargs.get("input") is not None:
        routing["stdin"] = subprocess.PIPE
    row = _observe(current.requested, argv, routing) if current is not None else None
    try:
        result = subprocess.run(argv, **kwargs)
    except BaseException as exc:
        if row is not None:
            # Timeout/error does not prove the child never started.
            row.update(state="failed_or_uncertain", error_type=_code(type(exc).__name__))
        raise
    if row is not None:
        row.update(state="exit_observed", returncode=result.returncode)
    return result


def _retained_trace(progress):
    """Refuse malformed historical evidence instead of breaking job inspection.

    A journal can outlive the code which emitted it. A format marker alone is
    insufficient evidence that the required fields and size limits are valid.
    """
    trace = progress.get("execution_trace") if isinstance(progress, dict) else None
    if not isinstance(trace, dict) or trace.get("format") != "ArchivistExecutionTrace/1":
        return None
    for key, maximum in (("stages", MAX_STAGES), ("native_commands", MAX_COMMANDS)):
        rows = trace.get(key)
        if not isinstance(rows, list) or len(rows) > maximum:
            return None
        if any(not isinstance(item, dict) for item in rows):
            return None
    for key in ("commands_omitted", "stages_omitted", "recording_errors"):
        if type(trace.get(key, 0)) is not int or trace.get(key, 0) < 0:
            return None
    if not isinstance(trace.get("evidence_basis"), str) or type(trace.get("closed")) is not bool:
        return None
    try:
        if len(canonical(trace)) > 192 * 1024:
            return None
    except (ValueError, TypeError, RecursionError):
        return None
    return trace


def outcome(row):
    """Project retained bounded evidence; never infer unrecorded branch success."""
    trace = _retained_trace(row.get("progress"))
    result = row.get("result") if isinstance(row.get("result"), dict) else {}
    state = row.get("state", "UNKNOWN")
    return {
        "format": "ArchivistOperationOutcome/1",
        "action": row.get("action"),
        "intent_digest": row.get("intent_digest"),
        "effective_intent_digest": trace.get("intent_digest") if trace else None,
        "state": state,
        "evidence_basis": trace["evidence_basis"]
        if trace
        else "No retained execution trace; job records remain available. Missing evidence is not a skipped step.",
        "steps": copy.deepcopy(trace["stages"]) if trace else [],
        "native_commands": copy.deepcopy(trace["native_commands"]) if trace else [],
        "commands_omitted": trace.get("commands_omitted", 0) if trace else 0,
        "steps_omitted": trace.get("stages_omitted", 0) if trace else 0,
        "recording_errors": trace.get("recording_errors", 0) if trace else 0,
        "trace_available": trace is not None,
        "trace_closed": trace.get("closed") if trace else None,
        "unobserved_procedure_steps": True,
        "completion": {
            "job_state": state,
            "result_state": _code(result.get("state")) if result.get("state") is not None else None,
            "result_evidence_available": bool(result),
            "uncertain": state in ("RUNNING", "WAITING", "INTERRUPTED"),
            "physical_media_qualification": "NOT_ESTABLISHED",
        },
    }
