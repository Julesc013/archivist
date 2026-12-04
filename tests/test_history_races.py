"""Bind maintenance decisions to the exact independently validated export bytes."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_history_maintenance as fixtures
import test_native_identity as native_identity
from test_core import Fixture, ROOT
from archivist import history_maintenance as history
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical, digest


class HistoryStreamTests(Fixture):
    seed = fixtures.HistoryMaintenanceTests.seed
    counts = fixtures.HistoryMaintenanceTests.counts
    args = fixtures.HistoryMaintenanceTests.args
    compact = fixtures.HistoryMaintenanceTests.compact
    windows_stat_model = native_identity.NativeIdentityTests.windows_stat_model

    def test_inspection_accepts_windows_path_birthtime_and_handle_change_time(self):
        ident = self.seed()
        args = self.args(ident)
        self.compact(args)
        target = Path(args["output"])
        expected = hashlib.sha256(target.read_bytes()).hexdigest()
        with self.windows_stat_model(target):
            # Model the file API, not a live process switching its host OS.
            result = history.inspect(target)
        self.assertEqual(result["sha256"], expected)

    def test_windows_history_read_keeps_descriptor_change_time_guard(self):
        ident = self.seed()
        args = self.args(ident)
        self.compact(args)
        target = Path(args["output"])
        progress = Progress()
        check = progress.check
        calls = []
        with self.windows_stat_model(target) as state:

            def change_during_read():
                check()
                calls.append(True)
                if len(calls) == 3:
                    state["ctime"] += 1_000_000_000

            progress.check = change_during_read
            with self.assertRaises(Problem) as changed:
                history.inspect(target, progress)
        self.assertGreater(len(calls), 3)
        self.assertEqual(changed.exception.code, "HISTORY_CHANGED")

    @staticmethod
    def sealed(header, records):
        header["scope_sha256"] = digest(header["scope"])
        body = canonical(header) + b"\n"
        body += b"".join(canonical(row) + b"\n" for row in records)
        return (
            body
            + canonical(
                {"end": True, "records": len(records), "sha256": hashlib.sha256(body).hexdigest()}
            )
            + b"\n"
        )

    def export_before_delete(self, args):
        publish = history._publish

        def stop(*values):
            publish(*values)
            raise RuntimeError("owned fixture interruption after durable export")

        with patch.object(history, "_publish", stop):
            with self.assertRaisesRegex(RuntimeError, "owned fixture interruption"):
                self.compact(args)

    def test_transient_other_job_export_during_delete_rolls_back_all_rows(self):
        selected = self.seed(phases=6)
        other = self.seed(phases=6)
        args = self.args(selected)
        self.export_before_delete(args)
        target = Path(args["output"])
        original_bytes = target.read_bytes()
        header = json.loads(original_bytes.splitlines()[0])
        with Store(self.workspace) as store:
            replacement = [
                {"table": "job_events", "row": row}
                for row in store.rows(
                    "SELECT * FROM job_events WHERE job_id=? AND kind='PHASE' ORDER BY cursor",
                    (other,),
                )
            ]
        payload = b"".join(canonical(row) + b"\n" for row in replacement)
        header["scope"]["records"] = len(replacement)
        header["scope"]["record_bytes"] = len(payload)
        header["scope"]["records_sha256"] = hashlib.sha256(payload).hexdigest()
        substituted_bytes = self.sealed(header, replacement)
        parser = history._records_from_file
        deletion_reads = []

        def substitute_then_restore(path, progress):
            if Path(path) == target and progress.state()["phase"] == "Compact exported progress":
                deletion_reads.append(path)
                # The first pass checks existing rows. The second supplies the
                # rows actually deleted, between the before/after file hashes.
                if len(deletion_reads) == 2:
                    target.write_bytes(substituted_bytes)
                    try:
                        yield from parser(path, progress)
                    finally:
                        target.write_bytes(original_bytes)
                    return
            yield from parser(path, progress)

        before = {ident: self.counts(ident) for ident in (selected, other)}
        review = self.app.call("preflight_history_compact", args)
        with patch.object(history, "_records_from_file", substitute_then_restore):
            with self.assertRaises(Problem) as error:
                self.app.call(
                    "history_compact", {**args, "approval": review["approval"]}, Progress()
                )
        self.assertIn(error.exception.code, ("HISTORY_FORMAT", "HISTORY_CHANGED"))
        self.assertEqual(len(deletion_reads), 2)
        self.assertEqual(target.read_bytes(), original_bytes)
        for ident in (selected, other):
            self.assertEqual(self.counts(ident), before[ident])

    def test_inspection_rejects_self_consistent_seal_with_wrong_record_digest(self):
        self.assert_scope_contradiction("records_sha256", "0" * 64)

    def test_inspection_rejects_self_consistent_seal_with_wrong_record_byte_count(self):
        self.assert_scope_contradiction("record_bytes", 1)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO boundary; no Windows named-pipe claim")
    def test_inspection_rejects_fifo_before_blocking_on_open(self):
        path = self.base / "progress-fifo.jsonl"
        os.mkfifo(path)
        script = """
import sys
sys.path.insert(0, sys.argv[1])
from archivist.history_maintenance import inspect
from archivist.util import Problem
try:
    inspect(sys.argv[2])
except Problem as exc:
    print(exc.code)
else:
    raise SystemExit('A FIFO must never be accepted as a history export')
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(ROOT), str(path)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertIn(child.stdout.strip(), ("HISTORY_FORMAT", "HISTORY_TYPE"))

    def assert_scope_contradiction(self, field, value):
        ident = self.seed()
        args = self.args(ident)
        self.compact(args)
        target = Path(args["output"])
        records = [json.loads(line) for line in target.read_bytes().splitlines()]
        records[0]["scope"][field] = value
        target.write_bytes(self.sealed(records[0], records[1:-1]))
        self.assert_problem("HISTORY_FORMAT", "history_inspect", {"path": str(target)})
