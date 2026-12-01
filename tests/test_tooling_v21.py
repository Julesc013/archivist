"""Real child-process boundaries for optional native integrations."""

import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import test_core  # noqa: F401 -- Initializes the portable package import path.
from archivist import tooling
from archivist.progress import Progress
from archivist.util import Problem


class ToolingTests(unittest.TestCase):
    def test_arguments_are_literal_and_nonzero_status_is_returned(self):
        literal = "$(touch unexpected); quoted value"
        result = tooling.run_tool(
            [
                sys.executable,
                "-c",
                "import sys;print(sys.argv[1]);sys.stderr.write('detail');sys.exit(8)",
                literal,
            ]
        )
        self.assertEqual(result.stdout.strip(), literal)
        self.assertEqual(result.stderr, "detail")
        self.assertEqual(result.returncode, 8)
        self.assertFalse(result.truncated)

    def test_output_is_bounded_even_when_child_writes_forever(self):
        with self.assertRaises(Problem) as caught:
            tooling.run_tool(
                [sys.executable, "-c", "import os\nwhile True: os.write(1,b'x'*65536)"],
                output_limit=1024,
            )
        self.assertEqual(caught.exception.code, "TOOL_OUTPUT_LIMIT")
        evidence = caught.exception.detail["tool_result"]
        self.assertTrue(evidence["truncated"])
        self.assertLessEqual(len(evidence["stdout"]) + len(evidence["stderr"]), 1024)

    def test_timeout_terminates_and_reaps_owned_child(self):
        original = tooling.subprocess.Popen
        children = []

        def start(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            return child

        with mock.patch.object(tooling.subprocess, "Popen", side_effect=start):
            with self.assertRaises(Problem) as caught:
                tooling.run_tool([sys.executable, "-c", "import time;time.sleep(60)"], timeout=0.15)
        self.assertEqual(caught.exception.code, "TOOL_TIMEOUT")
        self.assertIsNotNone(children[0].poll())

    def test_cancellation_reaps_child_and_preserves_cancel_code(self):
        progress = Progress()
        original = tooling.subprocess.Popen
        children = []

        def start(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            return child

        def cancel():
            time.sleep(0.2)
            progress.cancelled.set()

        thread = threading.Thread(target=cancel)
        thread.start()
        try:
            with mock.patch.object(tooling.subprocess, "Popen", side_effect=start):
                with self.assertRaises(Problem) as caught:
                    tooling.run_tool(
                        [sys.executable, "-c", "import time;time.sleep(60)"], progress=progress
                    )
            self.assertEqual(caught.exception.code, "CANCELLED")
            self.assertIsNotNone(children[0].poll())
        finally:
            thread.join()

    def test_no_process_starts_after_cancellation(self):
        progress = Progress()
        progress.cancelled.set()
        with mock.patch.object(tooling.subprocess, "Popen") as start:
            with self.assertRaises(Problem) as caught:
                tooling.run_tool([sys.executable, "--version"], progress=progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        start.assert_not_called()

    def test_reader_start_failure_reaps_child_and_preserves_primary_error(self):
        native_process = tooling.subprocess.Popen
        native_start = threading.Thread.start
        children = []
        starts = []

        def start_process(*args, **kwargs):
            child = native_process(*args, **kwargs)
            children.append(child)
            return child

        def start_reader(thread):
            starts.append(thread)
            if len(starts) == 2:
                raise RuntimeError("fixture reader resource exhaustion")
            return native_start(thread)

        with mock.patch.object(
            tooling.subprocess, "Popen", side_effect=start_process
        ), mock.patch.object(threading.Thread, "start", start_reader):
            with self.assertRaisesRegex(RuntimeError, "fixture reader resource exhaustion"):
                tooling.run_tool([sys.executable, "-c", "import time;time.sleep(60)"])
        self.assertIsNotNone(children[0].poll())

    @unittest.skipUnless(os.name == "posix", "Explicit inherited descriptors are a POSIX boundary")
    def test_only_explicitly_allowed_descriptor_is_inherited(self):
        with tempfile.TemporaryFile() as included, tempfile.TemporaryFile() as excluded:
            included.write(b"owned descriptor")
            included.seek(0)
            result = tooling.run_tool(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-c",
                    "import os,sys\nprint(os.read(int(sys.argv[1]),64).decode())\n"
                    "try: os.fstat(int(sys.argv[2]))\n"
                    "except OSError: print('other descriptor closed')\n"
                    "else: raise RuntimeError('unexpected inherited descriptor')",
                    str(included.fileno()),
                    str(excluded.fileno()),
                ],
                pass_fds=(included.fileno(),),
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(), ["owned descriptor", "other descriptor closed"]
        )

    def test_unresponsive_killed_child_has_bounded_cleanup_and_preserves_cancel(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("fixture", 0)
        process.pid = 12345
        process.returncode = None
        process.stdout, process.stderr = io.BytesIO(), io.BytesIO()
        progress = mock.Mock()
        progress.check.side_effect = [None, Problem("CANCELLED", "fixture cancellation")]
        with mock.patch.object(tooling.subprocess, "Popen", return_value=process):
            with self.assertRaises(Problem) as caught:
                tooling.run_tool(["fixture-tool"], progress=progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertIn("has not exited", caught.exception.detail["tool_cleanup_error"])
        self.assertTrue(process.kill.called)
        self.assertTrue(
            all(call.kwargs.get("timeout") is not None for call in process.wait.call_args_list)
        )
