"""Shared observable progress. A liveness pulse is not a promise of I/O progress."""

from __future__ import annotations
import contextlib
import json
import sqlite3
import sys
import threading
import time
from collections import deque
from .util import Problem, now, sizes


class Progress:
    def __init__(self, callback=None):
        self.callback = callback
        self.cancelled = threading.Event()
        self.paused = threading.Event()
        self.control_poll = None
        self.job_id = None
        self.operation_id = None
        self.batch = None
        self.lock = threading.RLock()
        self.started = time.monotonic()
        self.finished = None
        self.phase_started = self.started
        self.changed = self.started
        self.checked = None
        self.name, self.unit, self.done, self.total, self.path = "Ready", "items", 0, None, ""
        self.samples = deque(maxlen=100)
        self.events = deque(maxlen=200)
        self.last_emit = 0.0
        self.overall = None
        self.package = None
        self.execution_trace = None
        self.inventory = None
        self.workspace_budget = None

    def start_inventory(self):
        with self.lock:
            self.inventory = {
                "files": 0,
                "logical_bytes": 0,
                "text": 0,
                "compressed": 0,
                "unknown": 0,
            }

    def observe_file(self, category, size):
        # Updated from the row already being recorded. No new callbacks, paths
        # or I/O per file. The normal throttled progress publisher owns delivery.
        with self.lock:
            self.inventory["files"] += 1
            self.inventory["logical_bytes"] += size
            self.inventory[category] += size

    @contextlib.contextmanager
    def monitor_workspace(self, root, reserve):
        from .workspace_budget import WorkspaceBudget

        previous = self.workspace_budget
        budget = WorkspaceBudget(root, reserve)
        self.workspace_budget = budget
        try:
            budget.check(force=True)
            yield budget
        finally:
            self.workspace_budget = previous

    def check_space(self):
        if self.workspace_budget is not None:
            self.workspace_budget.check(force=True)

    def check(self):
        with self.lock:
            self.checked = time.monotonic()
        if self.control_poll is not None:
            request = self.control_poll()
            if request == "CANCEL":
                self.cancelled.set()
            elif request == "PAUSE":
                self.paused.set()
        if self.cancelled.is_set():
            raise Problem(
                "CANCELLED",
                "Operation cancelled; committed packages are reusable and partials were retained",
            )
        if self.paused.is_set():
            raise Problem(
                "PAUSED",
                "Operation paused at a cooperative boundary; retained completed packages will "
                "be checked on explicit retry and partial streams restart",
            )

        if self.workspace_budget is not None:
            self.workspace_budget.check()

    def finish(self):
        """Freeze timing once work terminates; later polling must not extend a job."""
        with self.lock:
            if self.finished is None:
                self.finished = time.monotonic()

    @contextlib.contextmanager
    def sqlite(self, connection):
        """Bound SQLite VM work to the same cooperative stop flags as file I/O."""
        failure = []

        def interrupt():
            try:
                self.check()
            except Problem as exc:
                failure.append(exc)
                return 1
            return 0

        connection.set_progress_handler(interrupt, 10000)
        try:
            yield
        except sqlite3.OperationalError as exc:
            if failure and "interrupt" in str(exc).lower():
                raise failure[0] from exc
            raise
        finally:
            connection.set_progress_handler(None, 0)

    def set_overall(self, done, total=None, unit="packages", force=True):
        """Publish known job-level counts separately from active-step counters."""
        with self.lock:
            self.overall = {"done": done, "total": total, "unit": unit}
        self.emit(force)

    def set_package(self, package_id, index=None, total=None):
        """Identify the current package; index is one-based when known."""
        with self.lock:
            self.package = (
                {"id": package_id, "index": index, "total": total}
                if package_id is not None
                else None
            )
        self.emit(True)

    def set_batch(self, batch_id, target_index, total, completed, destination_id):
        with self.lock:
            self.batch = {
                "id": batch_id,
                "target_index": target_index,
                "total": total,
                "completed": completed,
                "destination_id": destination_id,
            }
        self.emit(True)

    def recovery_callback(self):
        """Adapt standalone recovery notifications without retaining the reader.

        A repeated phase can start a new object with a different size. Reset the
        step in that case, even when both objects initially report zero bytes.
        """
        previous = [None, None]

        def update(name, done, total, path):
            self.check()
            with self.lock:
                restart = (
                    previous[0] != name
                    or self.name != name
                    or self.total != total
                    or done < self.done
                    or (done == 0 and previous[1] != path)
                )
            if restart:
                self.phase(
                    name, total, "bytes" if total is not None and name != "Check paths" else "items"
                )
            previous[:] = [name, path]
            self.update(done, path)

        return update

    def phase(self, name, total=None, unit="items", force=True):
        with self.lock:
            self.name, self.done, self.total, self.unit = name, 0, total, unit
            self.path = ""
            self.phase_started = self.changed = time.monotonic()
            self.samples.clear()
            self.samples.append((self.changed, 0))
        self.event("INFO", "PHASE", phase=name, total=total, unit=unit)
        self.emit(force)

    def update(self, done, path=""):
        self.check()
        with self.lock:
            if done != self.done:
                self.changed = time.monotonic()
                self.samples.append((self.changed, done))
            self.done, self.path = done, path
        self.emit()

    def advance(self, n, path=""):
        with self.lock:
            self.update(self.done + n, path)

    def event(self, level, code, **fields):
        with self.lock:
            self.events.append({"time": now(), "level": level, "code": code, **fields})

    def state(self, include_events=True):
        with self.lock:
            t = self.finished if self.finished is not None else time.monotonic()
            rate = None
            if len(self.samples) > 1:
                a, b = self.samples[0], self.samples[-1]
                if b[0] > a[0]:
                    rate = (b[1] - a[1]) / (b[0] - a[0])
            # Do not let a stale throughput estimate look like a progressing device.
            stale = t - self.changed
            eta = (
                max(0, self.total - self.done) / rate
                if self.finished is None and self.total is not None and rate and stale < 10
                else None
            )
            state = {
                "phase": self.name,
                "unit": self.unit,
                "done": self.done,
                "total": self.total,
                "elapsed_seconds": round(t - self.started, 2),
                "phase_seconds": round(t - self.phase_started, 2),
                "rate": rate,
                "eta_seconds": eta,
                "idle_seconds": round(stale, 2),
                "path": self.path,
                "cancel_requested": self.cancelled.is_set(),
                "pause_requested": self.paused.is_set(),
                "finished": self.finished is not None,
                "overall": dict(self.overall) if self.overall is not None else None,
                "batch": dict(self.batch) if self.batch is not None else None,
                "package": dict(self.package) if self.package is not None else None,
                "events": list(self.events) if include_events else [],
                "liveness": {
                    "worker_checkpoint_age_seconds": (
                        round(max(0, t - self.checked), 2) if self.checked is not None else None
                    ),
                    "counter_age_seconds": round(max(0, stale), 2),
                    "worker_finished": self.finished is not None,
                },
            }
            if self.workspace_budget is not None:
                state["control_space"] = dict(self.workspace_budget.summary)
            if self.inventory is not None:
                state["inventory"] = dict(self.inventory)
            if self.execution_trace is not None:
                state["execution_trace"] = self.execution_trace.snapshot()
            if not include_events:
                state["events_omitted"] = True
            return state

    def emit(self, force=False):
        t = time.monotonic()
        with self.lock:
            if not self.callback or (not force and t - self.last_emit < 0.5):
                return
            self.last_emit = t
            callback = self.callback
            state = self.state()
        try:
            callback(state)
        except Exception as exc:
            # An observer is not part of the archival transaction. Preserve the
            # worker's outcome and disable a broken observer after one warning.
            try:
                message = str(exc)[:500]
            except Exception:
                message = "Observer exception message could not be read"
            with self.lock:
                if self.callback is callback:
                    self.callback = None
                    self.events.append(
                        {
                            "time": now(),
                            "level": "WARNING",
                            "code": "PROGRESS_OBSERVER_FAILED",
                            "observer_error": type(exc).__name__,
                            "message": message,
                        }
                    )


class ConsoleProgress:
    def __init__(self, quiet=False, json_lines=False):
        self.quiet = quiet
        self.json_lines = json_lines
        self.last = 0.0
        self.stop = threading.Event()
        self.progress = Progress(self.output)
        self.thread = threading.Thread(target=self.heartbeat, daemon=True)

    def output(self, state):
        if self.quiet:
            return
        t = time.monotonic()
        if t - self.last < 1:
            return
        self.last = t
        if self.json_lines:
            print(
                json.dumps(
                    {"type": "progress", "time": now(), "progress": state},
                    ensure_ascii=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ),
                file=sys.stderr,
                flush=True,
            )
            return
        done, total = state["done"], state["total"]
        fraction = min(1, done / total) if total is not None and total > 0 else None
        unit = state["unit"]
        amount = sizes(done) if unit == "bytes" else f"{done:,} {unit}"
        if total is None:
            amount += " (total unknown)"
        elif unit == "bytes":
            amount += f" of {sizes(total)}"
        else:
            amount = f"{done:,} of {total:,} {unit}"
        if fraction is not None:
            amount += f" ({fraction:.1%} of step)"
        eta = f" | ETA {state['eta_seconds']:.0f}s" if state["eta_seconds"] is not None else ""
        phase = json.dumps(state["phase"], ensure_ascii=True)[1:-1]
        # JSON escaping prevents control sequences in paths from forging console output.
        path = json.dumps(state["path"], ensure_ascii=True)[1:-1]
        batch = state.get("batch")
        target = ""
        if batch is not None:
            destination = json.dumps(batch["destination_id"], ensure_ascii=True)
            target = (
                f" [target {batch['target_index']}/{batch['total']}; "
                f"verified {batch['completed']}/{batch['total']}; destination {destination}]"
            )
        print(
            f"{time.strftime('%H:%M:%S')} +{state['elapsed_seconds']:.1f}s | {phase} | {amount}{eta}{target}"
            + (f" | {path}" if path else ""),
            file=sys.stderr,
            flush=True,
        )

    def heartbeat(self):
        while not self.stop.wait(2):
            self.progress.emit(True)

    def __enter__(self):
        self.thread.start()
        return self.progress

    def __exit__(self, *args):
        self.progress.finish()
        self.stop.set()
        self.thread.join(timeout=3)
