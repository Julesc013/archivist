"""Retention counters describe the current hashed file, including empty files."""

import contextlib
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
                hashes = [row for row in rows if row["phase"] == "Hash retention file"]
                self.assertEqual(hashes[-1]["done"], len(data))
                self.assertEqual(rows[-1]["phase"], "Verify retention file")
                self.assertEqual(rows[-1]["done"], 0)
                self.assertTrue(all(row["total"] == len(data) for row in rows))
                self.assertTrue(all(row["path"] == str(target) for row in rows))
                self.assertEqual(progress.state()["phase"], "Verify retention file")
                self.assertEqual(progress.state()["done"], len(data))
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

    def test_changed_bytes_are_refused_when_all_metadata_observations_stay_equal(self):
        target = self.base / "owned-file"
        target.write_bytes(b"original")
        item = self.record(target)
        before = retention._hash_observation(target)
        changed = []

        class ChangeAfterHash(Progress):
            def advance(self, amount, path=""):
                super().advance(amount, path)
                if not changed:
                    Path(path).write_bytes(b"changed!")
                    changed.append(path)

        with mock.patch.object(retention, "_hash_observation", return_value=before):
            with self.assertRaises(Problem) as caught:
                retention._check_file(target, item, ChangeAfterHash())
        self.assertEqual(caught.exception.code, "RETENTION_CHANGED")
        self.assertEqual(changed, [str(target)])
        self.assertEqual(target.read_bytes(), b"changed!")

    def test_final_phase_callback_change_precedes_and_fails_content_verification(self):
        target = self.base / "owned-file"
        target.write_bytes(b"original")
        item = self.record(target)
        before = retention._hash_observation(target)
        changed = []

        class ChangeBeforeProof(Progress):
            def phase(self, name, *args, **kwargs):
                super().phase(name, *args, **kwargs)
                if name == "Verify retention file":
                    target.write_bytes(b"changed!")
                    changed.append(target)

        with mock.patch.object(retention, "_hash_observation", return_value=before):
            with self.assertRaises(Problem) as caught:
                retention._check_file(target, item, ChangeBeforeProof())
        self.assertEqual(caught.exception.code, "RETENTION_CHANGED")
        self.assertEqual(changed, [target])
        self.assertEqual(target.read_bytes(), b"changed!")

    def observe_reads(self, target, observe):
        actual = Path.open
        passes = []

        @contextlib.contextmanager
        def opened(path, mode="r", *args, **kwargs):
            with actual(path, mode, *args, **kwargs) as stream:
                if path != target or mode != "rb":
                    yield stream
                    return
                reads = []
                passes.append(reads)
                number = len(passes)

                class Reader:
                    def read(self, size=-1):
                        block = stream.read(size)
                        reads.append((size, len(block)))
                        observe(number, block)
                        return block

                yield Reader()

        return mock.patch.object(Path, "open", opened), passes

    def test_final_read_is_bounded_visible_and_invokes_no_caller_hooks(self):
        target = self.base / "owned-file"
        data = b"payload bytes" * 300
        target.write_bytes(data)
        item = self.record(target)
        proving, observed = [], []
        test = self

        class HookProgress(RecordedProgress):
            def check(self):
                test.assertFalse(proving, "Final proof invoked the caller's check method")
                super().check()

            def advance(self, amount, path=""):
                test.assertFalse(proving, "Final proof invoked the caller's advance method")
                super().advance(amount, path)

        progress = HookProgress()
        progress.callback = lambda state: self.assertFalse(proving, "Final proof called observer")
        progress.control_poll = lambda: self.assertFalse(proving, "Final proof polled caller")

        def observe(number, block):
            if number == 2:
                proving.append(True)
                observed.append(progress.state(include_events=False))

        probe, passes = self.observe_reads(target, observe)
        with probe, mock.patch.object(util, "CHUNK", 16):
            retention._check_file(target, item, progress)
        self.assertEqual(len(passes), 2)
        self.assertEqual([sum(size for _, size in run) for run in passes], [len(data)] * 2)
        self.assertTrue(all(requested == 16 for run in passes for requested, _ in run))
        self.assertGreater(len(observed), 100)
        self.assertEqual(observed[0]["done"], 0)
        self.assertEqual(observed[-1]["done"], len(data))
        self.assertTrue(all(row["phase"] == "Verify retention file" for row in observed))
        self.assertTrue(all(row["total"] == len(data) for row in observed))
        self.assertTrue(all(row["path"] == str(target) for row in observed))
        self.assertTrue(all(0 <= row["done"] <= len(data) for row in observed))
        self.assertIsNotNone(observed[-1]["liveness"]["worker_checkpoint_age_seconds"])
        self.assertLessEqual(len(progress.samples), 100)
        self.assertEqual(target.read_bytes(), data)

    def test_final_read_honors_shared_cancel_and_pause_on_the_next_chunk(self):
        target = self.base / "owned-file"
        target.write_bytes(b"payload bytes" * 7)
        item = self.record(target)
        for flag, code in (("cancelled", "CANCELLED"), ("paused", "PAUSED")):
            with self.subTest(flag=flag):
                progress = Progress()

                def request_stop(number, block):
                    if number == 2 and block:
                        getattr(progress, flag).set()

                probe, passes = self.observe_reads(target, request_stop)
                with probe, mock.patch.object(util, "CHUNK", 16):
                    with self.assertRaises(Problem) as caught:
                        retention._check_file(target, item, progress)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(len(passes), 2)
                self.assertEqual(passes[1], [(16, 16)])
                self.assertTrue(getattr(progress, flag).is_set())
                self.assertEqual(progress.state()["phase"], "Verify retention file")
                self.assertEqual(target.read_bytes(), b"payload bytes" * 7)

    def test_empty_final_read_honors_stop_requested_by_the_phase_callback(self):
        target = self.base / "owned-file"
        target.write_bytes(b"")
        item = self.record(target)
        for flag, code in (("cancelled", "CANCELLED"), ("paused", "PAUSED")):
            with self.subTest(flag=flag):

                class StopBeforeProof(Progress):
                    def phase(self, name, *args, **kwargs):
                        super().phase(name, *args, **kwargs)
                        if name == "Verify retention file":
                            getattr(self, flag).set()

                with mock.patch.object(retention, "hash_file", wraps=retention.hash_file) as hasher:
                    with self.assertRaises(Problem) as caught:
                        retention._check_file(target, item, StopBeforeProof())
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(hasher.call_count, 1)
                self.assertEqual(target.read_bytes(), b"")

    def test_final_read_preserves_the_io_error_after_an_observer_failure(self):
        target = self.base / "owned-file"
        target.write_bytes(b"retained payload")
        item = self.record(target)
        primary = OSError("final verification read failed")

        def fail_read(number, block):
            if number == 2:
                raise primary

        observer = mock.Mock(side_effect=ValueError("observer failed first"))
        progress = Progress(callback=observer)
        probe, passes = self.observe_reads(target, fail_read)
        with probe:
            with self.assertRaises(OSError) as caught:
                retention._check_file(target, item, progress)
        self.assertIs(caught.exception, primary)
        self.assertEqual(len(passes), 2)
        self.assertEqual(observer.call_count, 1)
        self.assertTrue(
            any(event["code"] == "PROGRESS_OBSERVER_FAILED" for event in progress.events)
        )
        self.assertEqual(target.read_bytes(), b"retained payload")

    def later_replica_change(self, replace_root, stable_metadata=False):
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
                            if stable_metadata:
                                os.utime(target, ns=(1600000000000000000,) * 2)
                        changed.append(first)

            progress.control_poll = change_earlier_copy
            actual_observation, cached = retention._hash_observation, {}

            def unchanged_observation(path):
                if path not in cached:
                    cached[path] = actual_observation(path)
                return cached[path]

            observation = unchanged_observation if stable_metadata else actual_observation
            with mock.patch.object(retention, "_hash_observation", side_effect=observation):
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

    def test_later_replica_change_is_refused_even_when_metadata_stays_equal(self):
        self.later_replica_change(replace_root=False, stable_metadata=True)

    def test_reclaim_has_no_late_caller_hook_after_member_content_proof(self):
        self.prepare()
        actual_member = retention._guard_member
        armed, changed, polls, checked = [], [], [], []

        def guard_member(*args, **kwargs):
            path = actual_member(*args, **kwargs)
            if kwargs.get("contents", True) and path.is_file():
                armed[:] = [path]
                checked.append(path)
            return path

        def change_after_proof():
            polls.append(True)
            if armed and armed[0].exists():
                target = armed.pop()
                data = target.read_bytes()
                if data:
                    target.write_bytes(bytes([data[0] ^ 1]) + data[1:])
                    changed.append(target)

        with self.domains:
            retired = self.execute()
            progress = Progress()
            progress.control_poll = change_after_proof
            with mock.patch.object(retention, "_guard_member", side_effect=guard_member):
                result = self.execute("reclaim", progress=progress)
        self.assertEqual(result["state"], "RECLAIMED")
        self.assertTrue(checked)
        self.assertTrue(polls)
        self.assertEqual(changed, [])
        self.assertFalse(Path(retired["quarantine_path"]).exists())

    def later_staged_file_change(self, action):
        self.prepare()
        actual_check, actual_observation = retention._check_file, retention._hash_observation
        armed, changed, cached = [], [], {}

        def remember_first_read(path, item, progress, observations=None):
            result = actual_check(path, item, progress, observations)
            if observations is not None and not armed and not changed:
                armed.append(path)
            return result

        def change_earlier_file():
            if armed:
                target = armed.pop()
                value = target.stat()
                data = target.read_bytes()
                replacement = bytes([data[0] ^ 1]) + data[1:]
                target.write_bytes(replacement)
                os.utime(target, ns=(value.st_atime_ns, value.st_mtime_ns))
                changed.append((target, replacement))

        def unchanged_observation(path):
            if path not in cached:
                cached[path] = actual_observation(path)
            return cached[path]

        with self.domains:
            if action == "undo":
                retired = self.execute()
                present = Path(retired["quarantine_path"])
            else:
                present = self.root
            progress = Progress()
            progress.control_poll = change_earlier_file
            with mock.patch.object(retention, "_check_file", side_effect=remember_first_read):
                with mock.patch.object(
                    retention, "_hash_observation", side_effect=unchanged_observation
                ):
                    with self.assertRaises(Problem) as caught:
                        self.execute(action, progress=progress)
        self.assertEqual(caught.exception.code, "RETENTION_CHANGED")
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0][0].read_bytes(), changed[0][1])
        self.assertTrue(present.is_dir())
        if action == "undo":
            self.assertFalse(self.root.exists())

    def test_retire_deferred_proof_refuses_a_later_callback_changing_an_earlier_file(self):
        self.later_staged_file_change("retire")

    def test_undo_deferred_proof_refuses_a_later_callback_changing_an_earlier_file(self):
        self.later_staged_file_change("undo")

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
