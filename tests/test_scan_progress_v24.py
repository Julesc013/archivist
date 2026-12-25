"""Real source reads publish truthful bounded in-file progress."""

import contextlib
import hashlib
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import inventory
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class ScanProgressTests(Fixture):
    def observe_reads(self, progress, samples, cancel_at=None):
        original = inventory.regular_source

        class Observed:
            def __init__(self, stream):
                self.stream = stream
                self.bytes = 0

            def read(self, amount):
                block = self.stream.read(amount)
                if block:
                    self.bytes += len(block)
                    samples.append((self.bytes, progress.state()))
                    if cancel_at is not None and self.bytes >= cancel_at:
                        progress.cancelled.set()
                return block

            def fileno(self):
                return self.stream.fileno()

        @contextlib.contextmanager
        def opened(*args, **kwargs):
            with original(*args, **kwargs) as (stream, identity):
                yield Observed(stream), identity

        return mock.patch.object(inventory, "regular_source", opened)

    def test_large_file_reports_bytes_path_and_separate_enumeration_count(self):
        contents = b"H" * (8 * 1024 * 1024)
        self.file("large.bin", contents)
        p = Progress()
        samples = []
        with self.observe_reads(p, samples):
            result = approved_call(
                self.app,
                "scan",
                {
                    "root": str(self.source),
                    "backend": "filesystem",
                    "hash_files": True,
                },
                p,
            )
        self.assertEqual(result["state"], "COMPLETE")
        self.assertGreater(len(samples), 1)
        self.assertEqual(samples[-1][0], len(contents))
        previous = 0
        for actual, state in samples:
            self.assertGreater(actual, previous)
            self.assertEqual(
                (state["phase"], state["unit"], state["path"]),
                ("Hash source", "bytes", "large.bin"),
            )
            self.assertEqual(state["total"], len(contents))
            self.assertEqual(state["done"], previous)
            previous = actual
            self.assertEqual(state["overall"], {"done": 0, "total": None, "unit": "entries"})
        self.assertEqual(p.state()["overall"], {"done": 1, "total": 1, "unit": "entries"})
        with Store(self.workspace) as store:
            row = store.one(
                "SELECT sha256 FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
                (result["snapshot_id"],),
            )
        self.assertEqual(row["sha256"], hashlib.sha256(contents).hexdigest())

    def test_cancel_during_hash_retains_cooperative_failure(self):
        self.file("large.bin", b"C" * (8 * 1024 * 1024))
        p = Progress()
        samples = []
        with self.observe_reads(p, samples, cancel_at=2 * 1024 * 1024):
            with self.assertRaises(Problem) as stopped:
                approved_call(
                    self.app,
                    "scan",
                    {
                        "root": str(self.source),
                        "backend": "filesystem",
                        "hash_files": True,
                    },
                    p,
                )
        self.assertEqual(stopped.exception.code, "CANCELLED")
        # Stop on the first block to cross the threshold, at any read speed.
        self.assertGreaterEqual(samples[-1][0], 2 * 1024 * 1024)
        self.assertTrue(all(n < 2 * 1024 * 1024 for n, _ in samples[:-1]))
        self.assertEqual(samples[-1][1]["done"], samples[-2][0])
        self.assertEqual(samples[-1][1]["path"], "large.bin")
        self.assertEqual(self.app.call("history")[0]["state"], "CANCELLED")

    def test_small_file_phase_changes_do_not_force_a_durable_callback_per_file(self):
        for i in range(40):
            self.file("file-{}".format(i), b"short input")
        callbacks = []
        with mock.patch("archivist.progress.time.monotonic", return_value=1000):
            p = Progress(callbacks.append)
            approved_call(
                self.app,
                "scan",
                {
                    "root": str(self.source),
                    "backend": "filesystem",
                    "hash_files": True,
                },
                p,
            )
        self.assertEqual([s for s in callbacks if s["phase"] == "Hash source"], [])
        self.assertEqual(p.state()["overall"], {"done": 40, "total": 40, "unit": "entries"})
