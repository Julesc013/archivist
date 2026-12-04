"""Retention counters describe the current hashed file, including empty files."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from unittest import mock

import test_retention_v23 as retention_fixture
from test_core import Fixture
from archivist import retention, util
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class RecordedProgress(Progress):
    def __init__(self):
        super().__init__()
        self.observations = []

    def update(self, done, path=""):
        super().update(done, path)
        state = self.state(include_events=False)
        if state["phase"] == "Hash retention file" and path:
            state["observed_file_bytes"] = Path(path).stat().st_size
        self.observations.append(state)


class RetentionProgressTests(Fixture):
    prepare = retention_fixture.RetentionTests.prepare
    review = retention_fixture.RetentionTests.review
    execute = retention_fixture.RetentionTests.execute

    def record(self, path):
        identity, size = retention._file_identity(path, "file")
        return {
            "name": path.name,
            "identity": json.dumps(identity),
            "bytes": size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    def test_retire_and_reclaim_hashes_have_file_scoped_progress(self):
        self.prepare()
        observations = []
        with self.domains:
            for action, expected in (("retire", "RETIRED"), ("reclaim", "RECLAIMED")):
                progress = RecordedProgress()
                result = self.execute(action, progress=progress)
                self.assertEqual(result["state"], expected)
                observations.extend(progress.observations)
        overruns = [
            (row["phase"], row["done"], row["total"], row["path"])
            for row in observations
            if row["unit"] == "bytes"
            and row["total"] is not None
            and not 0 <= row["done"] <= row["total"]
        ]
        self.assertEqual(overruns, [], str(overruns[:3]))
        hashes = [row for row in observations if row["phase"] == "Hash retention file"]
        self.assertTrue(hashes)
        self.assertTrue(
            {"BUILD.json", "SHA256SUMS", "RESTORE.py", "REPLICA.json", "ARCHIVE.json"}
            <= {Path(row["path"]).name for row in hashes}
        )
        for row in hashes:
            self.assertEqual(row["unit"], "bytes")
            self.assertEqual(row["total"], row["observed_file_bytes"])
        self.assertTrue(any(row["overall"] for row in hashes))
        self.assertTrue((self.source / "one.txt").is_file())

    def test_empty_and_chunked_hashes_reset_the_previous_phase(self):
        progress = RecordedProgress()
        for data in (b"payload bytes" * 7, b""):
            with self.subTest(size=len(data)):
                target = self.base / "owned-file"
                target.write_bytes(data)
                item = self.record(target)
                progress.phase("Check TAR trailer", 10240, "bytes")
                progress.update(10240, "previous archive")
                progress.observations.clear()
                with mock.patch.object(util, "CHUNK", 16):
                    retention._check_file(target, item, progress)
                rows = progress.observations
                self.assertTrue(rows)
                self.assertEqual(rows[0]["done"], 0)
                self.assertEqual(rows[-1]["done"], len(data))
                self.assertTrue(all(row["phase"] == "Hash retention file" for row in rows))
                self.assertTrue(all(row["total"] == len(data) for row in rows))
                self.assertTrue(all(row["path"] == str(target) for row in rows))
                self.assertEqual(target.read_bytes(), data)
                if data:
                    self.assertGreater(len(rows), 2)

    def test_cancelled_empty_file_check_stops_before_opening_the_stream(self):
        target = self.base / "empty-owned-file"
        target.write_bytes(b"")
        item = self.record(target)
        progress = Progress()
        progress.cancelled.set()
        with mock.patch.object(retention, "hash_file", wraps=retention.hash_file) as hasher:
            with self.assertRaises(Problem) as caught:
                retention._check_file(target, item, progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        hasher.assert_not_called()
        self.assertTrue(target.is_file())

    def test_phase_callback_replacement_is_refused_before_hash_open(self):
        target = self.base / "owned-file"
        data = b"identical replacement bytes"
        target.write_bytes(data)
        item = self.record(target)
        retained = self.base / "retained-original"
        replaced = []

        def replace(state):
            if state["phase"] == "Hash retention file" and not replaced:
                target.rename(retained)
                target.write_bytes(data)
                replaced.append(target)

        with mock.patch.object(retention, "hash_file", wraps=retention.hash_file) as hasher:
            with self.assertRaises(Problem) as caught:
                retention._check_file(target, item, Progress(callback=replace))
        self.assertEqual(caught.exception.code, "RETENTION_CHANGED")
        hasher.assert_not_called()
        self.assertEqual(replaced, [target])
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(retained.read_bytes(), data)

    def replaced_before_open(self, replacement, expected_error):
        target = self.base / "owned-file"
        target.write_bytes(b"retained bytes")
        item = self.record(target)
        retained = self.base / "retained-original"
        progress, replaced = Progress(), []

        def replace():
            if progress.name == "Hash retention file" and not replaced:
                target.rename(retained)
                replacement(target)
                replaced.append(target)

        progress.control_poll = replace
        with mock.patch.object(retention, "hash_file", side_effect=AssertionError("Unsafe open")):
            with self.assertRaises(Problem) as caught:
                retention._check_file(target, item, progress)
        self.assertEqual(caught.exception.code, expected_error)
        self.assertEqual(replaced, [target])
        self.assertEqual(retained.read_bytes(), b"retained bytes")

    def test_zero_update_callback_cannot_redirect_the_hash_through_a_symlink(self):
        foreign = self.base / "foreign-file"
        foreign.write_bytes(b"do not read")
        probe = self.base / "symlink-probe"
        try:
            probe.symlink_to(foreign)
        except OSError as error:
            self.skipTest("Fixture symlinks unavailable: " + str(error))
        probe.unlink()
        self.replaced_before_open(lambda target: target.symlink_to(foreign), "LINK_PATH")
        self.assertEqual(foreign.read_bytes(), b"do not read")

    def test_zero_update_callback_cannot_open_a_fifo(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO fixture requires os.mkfifo")
        self.replaced_before_open(os.mkfifo, "RETENTION_OBJECT")

    def test_same_length_in_place_change_after_hash_chunk_is_refused(self):
        for restore_mtime in (False, True):
            with self.subTest(restore_mtime=restore_mtime):
                target = self.base / "owned-file"
                target.write_bytes(b"original")
                timestamp = 1600000000000000000
                os.utime(target, ns=(timestamp, timestamp))
                item = self.record(target)
                changed = []

                class ChangeAfterHash(Progress):
                    def advance(self, amount, path=""):
                        super().advance(amount, path)
                        if not changed:
                            Path(path).write_bytes(b"changed!")
                            if restore_mtime:
                                os.utime(path, ns=(timestamp, timestamp))
                            changed.append(path)

                with self.assertRaises(Problem) as caught:
                    retention._check_file(target, item, ChangeAfterHash())
                self.assertEqual(caught.exception.code, "RETENTION_CHANGED")
                self.assertEqual(changed, [str(target)])
                self.assertEqual(target.read_bytes(), b"changed!")

    def later_replica_change(self, replace_root):
        self.prepare()
        with self.domains, Store(self.workspace) as store:
            report = retention.preflight(
                store, self.built["build_id"], replica_ids=self.replica_ids, minimum_copies=2
            )
            first = Path(report["replicas"][0]["path"])
            displaced = self.base / "retained-replica"
            replacement = self.base / "replacement-replica"
            if replace_root:
                shutil.copytree(first, replacement)
                index = json.loads((first / "ARCHIVE.json").read_text())
                receipt = json.loads((first / index["packages"][0]["receipt"]).read_text())
                payload = replacement / receipt["artifact"]
                data = payload.read_bytes()
                payload.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            else:
                os.utime(first / "REPLICA.json", ns=(1600000000000000000,) * 2)
            observed = {
                name: hashlib.sha256((first / name).read_bytes()).hexdigest()
                for name in ("REPLICA.json", "ARCHIVE.json")
            }
            progress, starts, changed = Progress(), [], []

            def change_earlier_copy():
                if progress.name == "Hash retention file" and not progress.path:
                    starts.append(True)
                    if len(starts) == 3:
                        if replace_root:
                            first.rename(displaced)
                            replacement.rename(first)
                        else:
                            target = first / "REPLICA.json"
                            data = target.read_bytes()
                            target.write_bytes(b" " + data[1:])
                        changed.append(first)

            progress.control_poll = change_earlier_copy
            with self.assertRaises(Problem) as caught:
                retention._guard_replicas(store, report, progress)
            self.assertEqual(caught.exception.code, "RETENTION_REPLICA")
            self.assertEqual(changed, [first])
            if replace_root:
                # Identical control bytes cannot qualify another root/payload.
                self.assertEqual(
                    {
                        name: hashlib.sha256((first / name).read_bytes()).hexdigest()
                        for name in observed
                    },
                    observed,
                )
                self.assertTrue(displaced.is_dir())
                self.assertIn("root changed", str(caught.exception))
            else:
                self.assertIn("control file changed", str(caught.exception))
        self.assertTrue(self.root.is_dir())

    def test_later_replica_callback_cannot_replace_an_earlier_copy_root(self):
        self.later_replica_change(replace_root=True)

    def test_later_replica_callback_cannot_change_an_earlier_control_file(self):
        self.later_replica_change(replace_root=False)

    def test_windows_change_time_uses_native_field_and_fails_closed(self):
        import ctypes

        calls = []

        def query(handle, information_class, buffer, size):
            calls.append((handle, information_class, size))
            information = buffer._obj
            information.CreationTime = 100
            information.LastWriteTime = 200
            information.ChangeTime = 300
            return 1

        kernel = SimpleNamespace(GetFileInformationByHandleEx=query)
        crt = SimpleNamespace(get_osfhandle=mock.Mock(return_value=1234))
        with mock.patch.dict(sys.modules, {"msvcrt": crt}):
            with mock.patch.object(ctypes, "WinDLL", return_value=kernel, create=True):
                self.assertEqual(retention._windows_change_time(7), 300)
                self.assertEqual(calls, [(1234, 0, 40)])
                crt.get_osfhandle.assert_called_once_with(7)
                kernel.GetFileInformationByHandleEx = mock.Mock(return_value=0)
                with mock.patch.object(
                    ctypes, "WinError", return_value=OSError("native query failed"), create=True
                ) as native_error, mock.patch.object(
                    ctypes, "get_last_error", return_value=5, create=True
                ):
                    with self.assertRaisesRegex(OSError, "native query failed"):
                        retention._windows_change_time(7)
                    native_error.assert_called_once_with(5)
