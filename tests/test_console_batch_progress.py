"""Foreground progress keeps target completion distinct from the active byte step."""

import contextlib
import io
import json
import unittest

from archivist.progress import ConsoleProgress, Progress


class ConsoleBatchProgressTests(unittest.TestCase):
    def test_human_progress_does_not_turn_one_finished_step_into_batch_success(self):
        progress = Progress()
        progress.phase("Read back replica", 10, "bytes")
        progress.advance(10)
        progress.set_batch("batch-a", 2, 3, 1, "medium\n\x1b[31m")
        console = ConsoleProgress()
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            console.output(progress.state())
        line = output.getvalue()
        self.assertIn("target 2/3; verified 1/3", line)
        self.assertIn('destination "medium\\n\\u001b[31m"', line)
        self.assertEqual(len(line.splitlines()), 1)
        self.assertNotIn("\x1b", line)

    def test_human_progress_keeps_full_phase_and_known_zero_distinct_from_unknown(self):
        lines = []
        for total in (0, None, 10):
            progress = Progress()
            progress.phase("Verify complete archive contents", total, "files")
            output = io.StringIO()
            with contextlib.redirect_stderr(output):
                ConsoleProgress().output(progress.state())
            lines.append(output.getvalue())
        self.assertTrue(all("Verify complete archive contents" in line for line in lines))
        self.assertIn("0 of 0 files", lines[0])
        self.assertIn("total unknown", lines[1])
        self.assertIn("0 of 10 files", lines[2])
        self.assertNotIn("total unknown", lines[0])
        self.assertNotIn("ETA", lines[1])

    def test_json_progress_preserves_the_shared_batch_evidence(self):
        progress = Progress()
        progress.set_batch("batch-a", 2, 3, 1, "medium-a")
        console = ConsoleProgress(json_lines=True)
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            console.output(progress.state())
        report = json.loads(output.getvalue())
        self.assertEqual(report["progress"]["batch"], progress.state()["batch"])
        self.assertEqual(report["progress"]["done"], 0)
