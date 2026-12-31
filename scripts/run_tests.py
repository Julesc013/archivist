#!/usr/bin/env python3
"""Run the actual implementation suite and optionally save a machine-readable result."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import faulthandler
import json
import math
import sqlite3
import shutil
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__
from archivist._version import REVISION, revision
from archivist.compat import platform_description
from scripts.release_support import require_ci_revision


class Result(unittest.TextTestResult):
    _priority = {"PASS": 0, "SKIP": 1, "XFAIL": 2, "FAIL": 3, "ERROR": 4}

    def __init__(self, *args, stall_seconds=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []
        self.stall_seconds = stall_seconds
        self._stall_watchdog = None
        self._stall_failure = None
        self._active_test = None
        self._active_record = None

    def startTest(self, test):
        self.clock = time.perf_counter()
        self._active_test = test
        self._active_record = {"test": test.id()}
        super().startTest(test)
        # The verbose test description is flushed before the watchdog is
        # armed, so a blocked interpreter still has an identifiable case.
        self._arm_stall_dump()

    def _arm_stall_dump(self):
        if self.stall_seconds is not None:
            stopped = threading.Event()
            worker = threading.Thread(
                target=self._dump_stalled_case,
                args=(stopped, self.stall_seconds, self._active_record["test"]),
                name="archivist-stall-watchdog",
                daemon=True,
            )
            self._stall_watchdog = (stopped, worker, self._active_test)
            self._stall_failure = None
            try:
                worker.start()
            except BaseException:
                stopped.set()
                self._stall_watchdog = None
                if worker.ident is not None:
                    worker.join()
                raise

    def _dump_stalled_case(self, stopped, seconds, label):
        # Calling synchronously from a Python thread keeps stack traversal under
        # the interpreter's synchronization, unlike the native timeout watcher.
        # A C stall holding the GIL, or blocked diagnostic output, can still
        # prevent sampling; the external CI job timeout remains the backstop.
        try:
            while not stopped.wait(seconds):
                self.stream.write("Timeout (%ss)! %s\n" % (seconds, label))
                self.stream.flush()
                faulthandler.dump_traceback(file=self.stream, all_threads=True)
        except BaseException:
            self._stall_failure = sys.exc_info()

    def _cancel_stall_dump(self):
        if self._stall_watchdog is not None:
            stopped, worker, owner = self._stall_watchdog
            stopped.set()
            worker.join()
            failure = self._stall_failure
            self._stall_watchdog = self._stall_failure = None
            if failure is not None:
                # A surfaced diagnostic failure cannot leave a passing native
                # report. Record it only after joining, while its owner is active.
                self.addError(owner, failure)

    def stopTest(self, test):
        try:
            self._cancel_stall_dump()
        finally:
            record = self._active_record
            if record is not None:
                if "status" not in record:
                    record.update(status="ERROR", reason="Test ended without a recorded outcome")
                record["seconds"] = time.perf_counter() - self.clock
                self.records.append(record)
                self._active_record = self._active_test = None
            super().stopTest(test)

    def stopTestRun(self):
        try:
            self._cancel_stall_dump()
        finally:
            super().stopTestRun()

    def _outcome(self, test, status, **details):
        parent = getattr(test, "test_case", test)
        record = self._active_record if parent is self._active_test else None
        if record is None:
            # setUpClass/tearDownClass events have no started parent test.
            # Keep them visible; a skipped fixture cannot qualify missing tests.
            record = {"test": parent.id(), "fixture": True}
            self.records.append(record)
            if status == "SKIP":
                record.update(status="ERROR", reason="Fixture skipped without executing its tests")
        if self._priority[status] > self._priority.get(record.get("status"), -1):
            record["status"] = status
        if "reason" in details:
            record.setdefault("reason", details["reason"])
        if parent is not test:
            record.setdefault("subtests", []).append(
                {"test": test.id(), "status": status, **details}
            )
        elif details:
            record.setdefault("outcomes", []).append({"status": status, **details})

    def addSuccess(self, test):
        self._outcome(test, "PASS")
        super().addSuccess(test)

    def addFailure(self, test, error):
        self._outcome(test, "FAIL", traceback=self._exc_info_to_string(error, test))
        super().addFailure(test, error)

    def addError(self, test, error):
        self._outcome(test, "ERROR", traceback=self._exc_info_to_string(error, test))
        super().addError(test, error)

    def addSkip(self, test, reason):
        self._outcome(test, "SKIP", reason=reason)
        super().addSkip(test, reason)

    def addSubTest(self, test, subtest, error):
        if error is not None:
            status = "FAIL" if issubclass(error[0], test.failureException) else "ERROR"
            self._outcome(subtest, status, traceback=self._exc_info_to_string(error, subtest))
        super().addSubTest(test, subtest, error)

    def addExpectedFailure(self, test, error):
        self._outcome(test, "XFAIL", traceback=self._exc_info_to_string(error, test))
        super().addExpectedFailure(test, error)

    def addUnexpectedSuccess(self, test):
        self._outcome(test, "FAIL", unexpected_success=True)
        super().addUnexpectedSuccess(test)


def positive_seconds(value):
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("stall seconds must be positive and finite") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("stall seconds must be positive and finite")
    if seconds > threading.TIMEOUT_MAX:
        raise argparse.ArgumentTypeError(
            "stall seconds exceed this platform's maximum of %s" % threading.TIMEOUT_MAX
        )
    return seconds


def _run(suite, quiet, stall_seconds):
    result = unittest.TextTestRunner(
        verbosity=1 if quiet and stall_seconds is None else 2,
        resultclass=partial(Result, stall_seconds=stall_seconds),
    ).run(suite)
    return (
        result.records,
        result.testsRun,
        result.wasSuccessful(),
        {
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
            "expected_failures": len(result.expectedFailures),
            "unexpected_successes": len(result.unexpectedSuccesses),
        },
    )


def _module_worker(names, quiet, stall_seconds):
    sys.path.insert(0, str(ROOT / "tests"))
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    return _run(suite, quiet, stall_seconds)


def _tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _tests(item)
        else:
            yield item


def _module_rounds(sizes, workers):
    # These tests measure a real process deadline or wait on a worker that
    # publishes durable state. Spare them the concurrent filesystem workload
    # of the other suites. Keep every deadline and the normal discovery check.
    timed = ("test_collection_restore", "test_gui_v2", "test_jobs", "test_retention_application")
    isolated = [name for name in timed if name in sizes]
    if isolated:
        yield [isolated]
    remaining = [name for name, _ in sizes.most_common() if name not in timed]
    if remaining:
        groups = [[] for _ in range(min(workers, len(remaining)))]
        for name in remaining:
            min(groups, key=lambda names: sum(sizes[item] for item in names)).append(name)
        yield groups


def _parallel(suite, workers, quiet, stall_seconds):
    # Keep fixtures together. Re-discover by module in fresh interpreters.
    cases = list(_tests(suite))
    expected = [test.id() for test in cases]
    sizes = Counter(type(test).__module__ for test in cases)
    if len(sizes) < 2:
        return _run(suite, quiet, stall_seconds)
    records = []
    run = 0
    passed = True
    totals = Counter()
    for assignments in _module_rounds(sizes, workers):
        with ProcessPoolExecutor(
            max_workers=len(assignments), mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            futures = [
                pool.submit(_module_worker, modules, quiet, stall_seconds)
                for modules in assignments
            ]
            for future in futures:
                batch, count, ok, stats = future.result()
                records.extend(batch)
                run += count
                passed &= ok
                totals.update(stats)
    observed = Counter(r["test"] for r in records if not r.get("fixture"))
    wanted = Counter(expected)
    if observed != wanted:
        passed = False
        print(
            "Test discovery mismatch",
            "missing",
            dict(wanted - observed),
            "unexpected",
            dict(observed - wanted),
            file=sys.stderr,
        )
    order = {key: index for index, key in enumerate(expected)}
    records.sort(key=lambda item: order.get(item["test"], len(order)))
    return records, run, passed, dict(totals)


def main(*, verify_checkout=False):
    # Embedded callers can run synthetic suites without Git. Only a complete
    # checkout run is eligible to supply native release evidence.
    if verify_checkout:
        require_ci_revision(REVISION)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json-out")
    p.add_argument("--quiet", action="store_true")
    p.add_argument(
        "--workers",
        type=int,
        choices=range(1, 17),
        default=1,
        help="Run whole test modules in isolated processes (default 1)",
    )
    p.add_argument(
        "--stall-seconds",
        type=positive_seconds,
        help="Repeat all-thread stack dumps while one case exceeds this interval; show case names",
    )
    a = p.parse_args()
    started = time.perf_counter()
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    if a.workers > 1:
        records, run, passed, outcomes = _parallel(suite, a.workers, a.quiet, a.stall_seconds)
    else:
        records, run, passed, outcomes = _run(suite, a.quiet, a.stall_seconds)
    counts = {
        "passed": sum(item["status"] == "PASS" for item in records),
        "failed": sum(item["status"] in ("FAIL", "XFAIL") for item in records),
        "errors": sum(item["status"] == "ERROR" for item in records),
        "skipped": sum(item["status"] == "SKIP" for item in records),
    }
    final = revision(ROOT) if verify_checkout else None
    data = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform_description(),
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "product_version": __version__,
        "source_commit": REVISION.partition(".")[0] if REVISION != "unknown" else None,
        "source_dirty": REVISION.endswith(".dirty"),
        "source_unchanged_during_run": final == REVISION and REVISION != "unknown",
        "runtime": {"zstd": shutil.which("zstd"), "tar": shutil.which("tar")},
        "run": len(records),
        **counts,
        "unittest_tests_run": run,
        "unittest_outcomes": outcomes,
        "workers": a.workers,
        "seconds": time.perf_counter() - started,
        "tests": records,
    }
    if a.workers > 1:
        print(f"Combined {run} tests in {data['seconds']:.1f}s · {counts}", file=sys.stderr)
    if a.json_out:
        out = Path(a.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if verify_checkout:
        require_ci_revision(final)
    return 0 if passed and not counts["failed"] and not counts["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main(verify_checkout=True))
