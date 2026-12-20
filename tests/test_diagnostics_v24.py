"""Support bundles are bounded projections, never private execution evidence."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from test_core import Fixture, ROOT
from approval_helpers import approved_call
from archivist import diagnostics, jobs, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, canonical


class DiagnosticFixture(Fixture):
    secret = "PRIVATE_VALUE_do_not_export"

    def seed_native_trace_job(self):
        private = ("PRIVATE_NATIVE_ARGV_242", "PRIVATE_NATIVE_CWD_242", "PRIVATE_STAGE_242")
        command = {
            "id": "native-1",
            "argv": ["decoder", str(self.base / private[0] / "private-input")],
            "cwd": "C:\\" + private[1] + "\\private-working-directory",
            "arguments_complete": True,
            "argument_count": 2,
            "state": "exit_observed",
            "returncode": 0,
            "copyable": False,
        }
        trace = {
            "format": "ArchivistExecutionTrace/1",
            "action": "scan",
            "intent_digest": "b" * 64,
            "stages": [{"id": "dispatch_entered", "evidence": {"path": private[2]}}],
            "native_commands": [command],
            "commands_omitted": 0,
            "stages_omitted": 0,
            "closed": True,
        }
        progress = {
            "done": 42,
            "total": 100,
            "unit": "bytes",
            "path": str(self.base / "explicitly-disclosable-progress-path"),
            "execution_trace": trace,
            # Unknown future aliases must not become an export escape hatch.
            "native_commands": [command],
            "operation_outcome": {"native_commands": [command]},
        }
        ident = self.seed_job(
            progress=json.dumps(progress),
            result=json.dumps({"operation_outcome": {"native_commands": [command]}}),
        )
        return ident, private, progress

    def seed_job(self, ordinal=1, state="FAILED", **changes):
        ident = "task-" + format(ordinal, "016x")
        record = {
            "id": ident,
            "action": "scan",
            "arguments": json.dumps({"root": str(self.source), "approval": self.secret}),
            "settings_revision": 3,
            "settings_origins": json.dumps(
                {"defaults.scan.backend": "job", self.secret: "workspace"}
            ),
            "intent_digest": "a" * 64,
            "idempotency_key": self.secret + str(ordinal),
            "state": state,
            "created": "2026-12-03T00:00:" + format(ordinal % 60, "02d") + "Z",
            "updated": "2026-12-03T00:01:00Z",
            "progress": json.dumps(
                {
                    "phase": self.secret,
                    "path": str(self.source / self.secret),
                    "done": 42,
                    "total": 100,
                    "unit": "bytes",
                    "overall": {"done": 1, "total": None, "unit": "files"},
                    "events": [{"message": self.secret}],
                    "secret": self.secret,
                }
            ),
            "result": json.dumps({"token": self.secret}),
            "error": json.dumps(
                {
                    "code": "SOURCE_CHANGED",
                    "message": self.secret,
                    "detail": {"path": str(self.source)},
                }
            ),
            "wait_reason": self.secret,
        }
        record.update(changes)
        with Store(self.workspace) as store:
            store.db.execute(
                "INSERT INTO jobs("
                + ",".join(record)
                + ") VALUES("
                + ",".join("?" for _ in record)
                + ")",
                tuple(record.values()),
            )
            store.commit()
        return ident


class DiagnosticReportTests(DiagnosticFixture):
    def test_native_trace_paths_remain_private_even_with_named_path_opt_in(self):
        ident, private, progress = self.seed_native_trace_job()
        for include_paths in (False, True):
            with self.subTest(include_paths=include_paths):
                report = self.app.call(
                    "diagnostics_report", {"job_ids": [ident], "include_paths": include_paths}
                )
                encoded = canonical(report).decode()
                for value in private:
                    self.assertNotIn(value, encoded)
                self.assertEqual(
                    report["jobs"][0]["progress"], {"done": 42, "total": 100, "unit": "bytes"}
                )
                if include_paths:
                    self.assertEqual(report["jobs"][0]["recorded_progress_path"], progress["path"])
                else:
                    self.assertNotIn(progress["path"], encoded)
        with Store(self.workspace) as store:
            retained = json.loads(
                store.one("SELECT progress FROM jobs WHERE id=?", (ident,))["progress"]
            )
        self.assertEqual(retained, progress)

    def test_default_report_never_exports_private_job_intent_or_free_text(self):
        ident = self.seed_job()
        self.file(self.secret, b"payload")
        self.scan(label=self.secret)
        current = self.app.call("settings")
        approved_call(
            self.app,
            "settings_update",
            {
                "changes": {
                    "tools.everything.executable": str(self.source / self.secret),
                    "tools.everything.instance": self.secret,
                },
                "expected_revision": current["revision"],
            },
        )
        report = self.app.call("diagnostics_report", {"job_ids": [ident]})
        encoded = canonical(report).decode()
        self.assertNotIn(self.secret, encoded)
        self.assertNotIn(str(self.base), encoded)
        self.assertNotIn(str(self.base.resolve()), encoded)
        self.assertNotIn("arguments", report["jobs"][0])
        self.assertEqual(report["jobs"][0]["error_code"], "SOURCE_CHANGED")
        self.assertEqual(report["jobs"][0]["progress"]["done"], 42)
        self.assertEqual(report["jobs"][0]["settings_origins"], {"defaults.scan.backend": "job"})
        field = next(
            row for row in report["settings"]["fields"] if row["key"] == "tools.everything.instance"
        )
        self.assertEqual(
            field,
            {
                "key": "tools.everything.instance",
                "kind": "string",
                "origin": "workspace",
                "value_state": "omitted_free_text",
            },
        )
        self.assertFalse(report["privacy"]["paths_included"])

    def test_path_opt_in_is_bounded_and_does_not_disclose_arguments_or_error_text(self):
        ident = self.seed_job(
            progress=json.dumps(
                {"path": str(self.source / "visible-name"), "events": [{"message": self.secret}]}
            )
        )
        self.scan()
        report = self.app.call("diagnostics_report", {"job_ids": [ident], "include_paths": True})
        self.assertEqual(report["paths"]["workspace"], str(self.app.workspace))
        self.assertIn(
            str(self.source.resolve()), report["paths"]["recorded_locations"]["sources"]["paths"]
        )
        self.assertEqual(
            report["jobs"][0]["recorded_progress_path"], str(self.source / "visible-name")
        )
        self.assertNotIn(self.secret, canonical(report).decode())

    def test_recent_limit_does_not_lose_an_older_active_job(self):
        active = self.seed_job(1, "RUNNING", created="2000-01-01T00:00:00Z")
        for index in range(2, 62):
            self.seed_job(index)
        report = self.app.call("diagnostics_report", {"limit": 3})
        self.assertEqual(len(report["jobs"]), 4)
        self.assertIn(active, {row["id"] for row in report["jobs"]})
        self.assertTrue(report["selection"]["more_history"])
        self.assertLess(len(canonical(report)), report["bounds"]["maximum_report_bytes"])

    def test_invalid_and_oversized_checkpoint_fields_are_omitted_without_leaking(self):
        ident = self.seed_job(
            progress=self.secret * diagnostics.MAX_JSON,
            settings_origins="[bad",
            error=json.dumps({"code": self.secret, "message": self.secret}),
        )
        row = self.app.call("diagnostics_report", {"job_ids": [ident]})["jobs"][0]
        self.assertEqual(row["progress"], {})
        self.assertEqual(row["progress_record_state"], "omitted_or_oversized")
        self.assertEqual(row["settings_origins_state"], "invalid")
        self.assertEqual(row["error_code"], "UNRECOGNIZED_REDACTED")
        self.assertNotIn(self.secret, canonical(row).decode())

    def test_nested_or_nonfinite_counters_and_unhashable_code_do_not_break_redaction(self):
        ident = self.seed_job(
            progress=json.dumps(
                {
                    "done": float("nan"),
                    "total": 10**1000,
                    "unit": {"secret": self.secret},
                    "overall": {"done": -1},
                }
            ),
            error=json.dumps({"code": {"secret": self.secret}}),
        )
        report = self.app.call("diagnostics_report", {"job_ids": [ident]})
        self.assertIsNone(report["jobs"][0]["progress"]["done"])
        self.assertIsNone(report["jobs"][0]["progress"]["total"])
        self.assertNotIn(self.secret, canonical(report).decode())

    def test_invalid_options_and_missing_selection_are_explicit(self):
        for args, code in (
            ({"include_paths": "false"}, "DIAGNOSTICS_OPTIONS"),
            ({"limit": 51}, "DIAGNOSTICS_LIMIT"),
            ({"job_ids": []}, "DIAGNOSTICS_JOBS"),
            ({"job_ids": [self.secret]}, "DIAGNOSTICS_JOBS"),
            ({"job_ids": ["task-0000000000000001"] * 2}, "DIAGNOSTICS_JOBS"),
        ):
            with self.subTest(args=args):
                self.assert_problem(code, "diagnostics_report", args)
        report = self.app.call("diagnostics_report", {"job_ids": ["task-000000000000ffff"]})
        self.assertEqual(report["selection"]["missing_selected_ids"], ["task-000000000000ffff"])

    def test_queries_do_not_select_private_intent_results_or_event_rows(self):
        self.seed_job()
        trace = []
        with Store(self.workspace) as store:
            store.db.set_trace_callback(trace.append)
            diagnostics.report(store)
        job_queries = [query for query in trace if "FROM jobs" in query]
        self.assertTrue(job_queries)
        for query in job_queries:
            self.assertNotIn("SELECT *", query)
            self.assertNotIn("arguments", query)
            self.assertNotIn("result", query)
            self.assertNotIn("idempotency_key", query)
        self.assertFalse(any("FROM job_events" in query for query in trace))


class DiagnosticExportTests(DiagnosticFixture):
    def test_exported_support_reports_exclude_native_argv_cwd_and_outcome_aliases(self):
        ident, private, progress = self.seed_native_trace_job()
        for include_paths in (False, True):
            with self.subTest(include_paths=include_paths):
                output = self.base / (
                    "support-paths.json" if include_paths else "support-redacted.json"
                )
                receipt = approved_call(
                    self.app,
                    "export_diagnostics",
                    {"output": str(output), "job_ids": [ident], "include_paths": include_paths},
                )
                content = output.read_bytes()
                self.assertEqual(hashlib.sha256(content).hexdigest(), receipt["sha256"])
                for value in private:
                    self.assertNotIn(value.encode(), content)
                report = json.loads(content)
                self.assertEqual(report["privacy"]["paths_included"], include_paths)
                self.assertEqual(report["jobs"][0]["progress"]["done"], 42)
                if include_paths:
                    self.assertEqual(report["jobs"][0]["recorded_progress_path"], progress["path"])
        with Store(self.workspace) as store:
            retained = json.loads(
                store.one("SELECT progress FROM jobs WHERE id=?", (ident,))["progress"]
            )
        self.assertEqual(retained, progress)

    def test_export_readback_hash_and_registered_overlap_guards(self):
        self.seed_job()
        self.file("document", b"bytes")
        built = self.build()
        output = self.base / "support.json"
        receipt = approved_call(self.app, "export_diagnostics", {"output": str(output)})
        self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), receipt["sha256"])
        self.assertEqual(json.loads(output.read_text())["format"], diagnostics.FORMAT)
        self.assertFalse(receipt["paths_included"])
        self.assert_approved_problem(
            "WRITE_TARGET_EXISTS", "export_diagnostics", {"output": str(output)}
        )
        for path in (
            self.workspace / "support.json",
            self.source / "support.json",
            Path(built["path"]) / "support.json",
        ):
            with self.subTest(path=path):
                self.assert_approved_problem(
                    "WRITE_TARGET_OVERLAP", "export_diagnostics", {"output": str(path)}
                )
                self.assertFalse(path.exists())
        self.source.rename(self.base / "offline-source")
        self.source.mkdir()
        self.assert_approved_problem(
            "WRITE_TARGET_OVERLAP",
            "export_diagnostics",
            {"output": str(self.source / "support.json")},
        )

    def test_late_conflicting_file_is_retained_with_partial_evidence(self):
        output = self.base / "support.json"
        publish = recovery.publish_new

        def conflict(partial, target):
            target.write_bytes(b"foreign output")
            return publish(partial, target)

        with patch.object(diagnostics.recovery, "publish_new", conflict):
            self.assert_approved_problem(
                "DIAGNOSTICS_PUBLICATION", "export_diagnostics", {"output": str(output)}
            )
        self.assertEqual(output.read_bytes(), b"foreign output")
        self.assertEqual(len(list(self.base.glob("support.json.partial-*"))), 1)

    def test_changed_parent_is_refused_before_report_file_creation(self):
        parent = self.base / "support-medium"
        parent.mkdir()
        arguments = {"output": str(parent / "support.json")}
        review = self.app.call("preflight_export_diagnostics", arguments)
        parent.rename(self.base / "old-support-medium")
        parent.mkdir()
        self.assert_problem(
            "APPROVAL", "export_diagnostics", {**arguments, "approval": review["approval"]}
        )
        self.assertEqual(list(parent.iterdir()), [])
        self.assertEqual(list((self.base / "old-support-medium").iterdir()), [])

    def test_cancelled_export_creates_no_output(self):
        output = self.base / "support.json"
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as raised:
            approved_call(self.app, "export_diagnostics", {"output": str(output)}, progress)
        self.assertEqual(raised.exception.code, "CANCELLED")
        self.assertFalse(output.exists())

    def test_cli_report_and_no_replace_export_use_same_contract(self):
        self.seed_job()
        output = self.base / "support.json"
        base = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--yes",
            "--workspace",
            str(self.workspace),
            "--json",
            "--quiet",
            "diagnostics",
        ]
        report = subprocess.run(base, capture_output=True, text=True, timeout=30)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertEqual(json.loads(report.stdout)["format"], diagnostics.FORMAT)
        self.assertNotIn(self.secret, report.stdout)
        exported = subprocess.run(
            base + ["--output", str(output)], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(exported.returncode, 0, exported.stderr)
        self.assertEqual(json.loads(exported.stdout)["path"], str(output.resolve()))
        refused = subprocess.run(
            base + ["--output", str(output)], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("WRITE_TARGET_EXISTS", refused.stderr)

    def test_queue_freezes_output_path_after_current_explicit_approval(self):
        contracts = self.app.call("operations")
        descriptors = {row["name"]: row for row in contracts["operations"]}
        self.assertTrue(descriptors["diagnostics_report"]["read_only"])
        self.assertFalse(descriptors["diagnostics_report"]["queueable"])
        self.assertTrue(descriptors["export_diagnostics"]["queueable"])
        self.assertTrue(descriptors["export_diagnostics"]["approval_required"])
        self.assertFalse(descriptors["export_diagnostics"]["automatic_replay_after_interruption"])
        original = Path.cwd()
        try:
            os.chdir(self.base)
            arguments = {"output": "support.json"}
            self.assert_problem(
                "APPROVAL_REQUIRED",
                "job_submit",
                {"action": "export_diagnostics", "arguments": arguments},
            )
            review = self.app.call("preflight_export_diagnostics", arguments)
            row = self.app.call(
                "job_submit",
                {
                    "action": "export_diagnostics",
                    "arguments": {**arguments, "approval": review["approval"]},
                },
            )
        finally:
            os.chdir(original)
        self.assertEqual(row["arguments"]["output"], str((self.base / "support.json").resolve()))
        self.assertIn("export_diagnostics", jobs.PATH_ARGUMENTS)
