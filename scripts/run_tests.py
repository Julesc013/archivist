#!/usr/bin/env python3
"""Run the actual implementation suite and optionally save a machine-readable result."""

import argparse
import faulthandler
import json
import math
import os
import sqlite3
import shutil
import sys
import time
import unittest
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from archivist import __version__
from archivist.compat import platform_description


class Result(unittest.TextTestResult):
    _priority = {"PASS": 0, "SKIP": 1, "XFAIL": 2, "FAIL": 3, "ERROR": 4}

    def __init__(self, *args, stall_seconds=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []
        self.stall_seconds = stall_seconds
        self._stall_armed = False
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
            faulthandler.dump_traceback_later(
                self.stall_seconds, repeat=True, file=self.stream, exit=False
            )
            self._stall_armed = True

    def _cancel_stall_dump(self):
        if self._stall_armed:
            faulthandler.cancel_dump_traceback_later()
            self._stall_armed = False

    def _exc_info_to_string(self, error, test):
        # Keep asynchronous native stack sampling outside exception-frame
        # formatting. Join the watchdog first, then restore it for any remaining
        # subtests, teardown or cleanup, even if the formatter itself raises.
        armed, active_test = self._stall_armed, self._active_test
        self._cancel_stall_dump()
        try:
            return super()._exc_info_to_string(error, test)
        finally:
            if armed and self._active_test is active_test:
                self._arm_stall_dump()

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
    return seconds


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json-out")
    p.add_argument("--quiet", action="store_true")
    p.add_argument(
        "--stall-seconds",
        type=positive_seconds,
        help="Repeat all-thread stack dumps while one case exceeds this interval; show case names",
    )
    a = p.parse_args()
    started = time.perf_counter()
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(
        verbosity=1 if a.quiet and a.stall_seconds is None else 2,
        resultclass=partial(Result, stall_seconds=a.stall_seconds),
    ).run(suite)
    counts = {
        "passed": sum(item["status"] == "PASS" for item in result.records),
        "failed": sum(item["status"] in ("FAIL", "XFAIL") for item in result.records),
        "errors": sum(item["status"] == "ERROR" for item in result.records),
        "skipped": sum(item["status"] == "SKIP" for item in result.records),
    }
    data = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform_description(),
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "product_version": __version__,
        "source_commit": os.environ.get("GITHUB_SHA"),
        "runtime": {"zstd": shutil.which("zstd"), "tar": shutil.which("tar")},
        "run": len(result.records),
        **counts,
        "unittest_tests_run": result.testsRun,
        "unittest_outcomes": {
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
            "expected_failures": len(result.expectedFailures),
            "unexpected_successes": len(result.unexpectedSuccesses),
        },
        "seconds": time.perf_counter() - started,
        "tests": result.records,
    }
    if a.json_out:
        out = Path(a.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return 0 if result.wasSuccessful() and not counts["failed"] and not counts["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
