"""Requested completion, queue acceptance and runner health have different exits."""

import contextlib
import io
import json
import subprocess
import sys
from unittest import mock

from approval_helpers import approved_arguments
from test_core import Fixture, ROOT
from archivist import cli
from archivist.jobs import Journal
from archivist.progress import Progress


class JobExitTests(Fixture):
    def invoke(self, *args):
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--yes",
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                "jobs",
                *args,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_foreground_failure_has_nonzero_exit_and_one_final_result(self):
        args = self.base / "scan.json"
        args.write_text(
            json.dumps({"root": str(self.source), "backend": "everything", "hash_files": True})
        )
        result = self.invoke("submit", "scan", "--arguments", str(args), "--run")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        row = json.loads(result.stdout)
        self.assertEqual(row["state"], "FAILED")
        self.assertEqual(row["error"]["code"], "INDEX_HASH_MODE")
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "JOB_FAILED")
        self.assertEqual(error["detail"]["job_id"], row["id"])
        # Inspecting the historical failure, or running a healthy idle service,
        # does not inherit the child failure's process exit status.
        self.assertEqual(self.invoke("show", row["id"]).returncode, 0)
        self.assertEqual(self.invoke("run").returncode, 0)

    def test_enqueue_success_is_distinct_from_foreground_success(self):
        self.file("ok", b"contents")
        args = self.base / "scan.json"
        args.write_text(json.dumps({"root": str(self.source), "backend": "filesystem"}))
        queued = self.invoke("submit", "scan", "--arguments", str(args))
        self.assertEqual(queued.returncode, 0, queued.stderr)
        self.assertEqual(json.loads(queued.stdout)["state"], "QUEUED")
        done = self.invoke("submit", "scan", "--arguments", str(args), "--run")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["state"], "COMPLETE")

    def test_follow_exit_table_is_observed_by_actual_subprocesses(self):
        journal = Journal(self.workspace)
        expected = {
            "COMPLETE": (0, None),
            "FAILED": (2, "JOB_FAILED"),
            "INTERRUPTED": (2, "JOB_FAILED"),
            "WAITING": (3, "JOB_WAITING"),
            "PAUSED": (3, "JOB_PAUSED"),
            "CANCELLED": (130, "JOB_CANCELLED"),
        }
        for state, (code, error_code) in expected.items():
            with self.subTest(state=state):
                row = journal.enqueue(
                    self.app,
                    "scan",
                    approved_arguments(self.app, "scan", {"root": str(self.source)}),
                )
                attempt = journal.claim(row["id"], "controlled-terminal-fixture")
                progress = Progress()
                progress.finish()
                journal.finish(
                    row["id"],
                    attempt,
                    state,
                    progress.state(),
                    {"observed": state} if state == "COMPLETE" else None,
                    None if state == "COMPLETE" else {"code": state, "message": "fixture"},
                )
                result = self.invoke("follow", row["id"])
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["state"], state)
                if error_code:
                    self.assertEqual(json.loads(result.stderr)["error"]["code"], error_code)
                else:
                    self.assertEqual(result.stderr, "")

    def test_submit_foreground_uses_same_terminal_mapping_without_changing_acceptance(self):
        for state, expected in (
            ("FAILED", 2),
            ("INTERRUPTED", 2),
            ("WAITING", 3),
            ("PAUSED", 3),
            ("CANCELLED", 130),
            ("QUEUED", 3),
        ):
            with self.subTest(state=state):
                row = {"id": "controlled-outcome", "state": state, "error": None}
                output, errors = io.StringIO(), io.StringIO()
                with mock.patch.object(
                    cli, "execute_jobs", return_value=row
                ), contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                    with self.assertRaises(SystemExit) as stopped:
                        cli.main(
                            [
                                "--yes",
                                "--workspace",
                                str(self.workspace),
                                "--quiet",
                                "--json",
                                "jobs",
                                "submit",
                                "scan",
                                "--arguments",
                                "unused",
                                "--run",
                            ]
                        )
                self.assertEqual(stopped.exception.code, expected)
                self.assertEqual(json.loads(output.getvalue()), row)
