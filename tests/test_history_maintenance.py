"""Real transactional history export, failure retention and bounded compaction."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from test_core import Fixture, ROOT
from approval_helpers import approved_arguments, external_change
from archivist import history_maintenance as history
from archivist import jobs, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem, now


class HistoryMaintenanceTests(Fixture):
    def seed(self, state="COMPLETE", phases=12):
        job = self.app.call(
            "job_submit",
            {
                "action": "scan",
                "arguments": approved_arguments(self.app, "scan", {"root": str(self.source)}),
            },
        )
        journal = jobs.Journal(self.workspace)
        attempt = journal.claim(job["id"], "fixture-owner")
        with Store(self.workspace) as store:
            for index in range(phases):
                journal.event(
                    store,
                    job["id"],
                    "PHASE",
                    {"phase": "Scan " + str(index), "private_path": str(self.source)},
                    attempt,
                )
                store.db.execute(
                    "INSERT INTO job_steps(job_id,attempt_id,ordinal,phase,unit,total,done,state,started,updated) VALUES(?,?,?,?,?,?,?,'ENDED',?,?)",
                    (
                        job["id"],
                        attempt,
                        index,
                        "Scan " + str(index),
                        "files",
                        10,
                        10,
                        now(),
                        now(),
                    ),
                )
            journal.event(store, job["id"], state, {"retained_result": "verified"}, attempt)
            store.db.execute(
                "UPDATE jobs SET state=?,completed=?,result=? WHERE id=?",
                (state, now(), '{"immutable":"result"}', job["id"]),
            )
            store.db.execute(
                "UPDATE job_attempts SET state=?,completed=? WHERE id=?", (state, now(), attempt)
            )
            store.commit()
        return job["id"]

    def counts(self, ident):
        with Store(self.workspace) as store:
            return {
                "events": store.db.execute(
                    "SELECT COUNT(*) FROM job_events WHERE job_id=? AND kind='PHASE'", (ident,)
                ).fetchone()[0],
                "steps": store.db.execute(
                    "SELECT COUNT(*) FROM job_steps WHERE job_id=?", (ident,)
                ).fetchone()[0],
                "job": store.one("SELECT * FROM jobs WHERE id=?", (ident,)),
                "attempts": store.rows("SELECT * FROM job_attempts WHERE job_id=?", (ident,)),
                "lifecycle": store.rows(
                    "SELECT * FROM job_events WHERE job_id=? AND kind NOT IN ('PHASE','HISTORY_COMPACTED')",
                    (ident,),
                ),
            }

    def args(self, ident, name="progress.jsonl", **kw):
        return {"job_ids": [ident], "keep_steps": 3, "output": str(self.base / name), **kw}

    def compact(self, args):
        review = self.app.call("preflight_history_compact", args)
        return self.app.call("history_compact", {**args, "approval": review["approval"]})

    def test_export_readback_preserves_all_authoritative_rows_and_latest_progress(self):
        ident = self.seed()
        before = self.counts(ident)
        args = self.args(ident)
        review = self.app.call("preflight_history_compact", args)
        self.assertEqual(review["records_to_compact"], 18)
        self.assertFalse(Path(args["output"]).exists())
        result = self.compact(args)
        self.assertEqual(result["removed_progress_records"], 18)
        after = self.counts(ident)
        self.assertEqual((after["events"], after["steps"]), (3, 3))
        for field in ("job", "attempts", "lifecycle"):
            self.assertEqual(after[field], before[field])
        inspected = self.app.call("history_inspect", {"path": args["output"]})
        self.assertEqual(inspected["counts"], {"job_events": 9, "job_steps": 9})
        self.assertEqual(
            inspected["sha256"], hashlib.sha256(Path(args["output"]).read_bytes()).hexdigest()
        )
        repeated = self.compact(args)
        self.assertEqual(repeated["removed_progress_records"], 0)
        self.assertEqual(repeated["already_compacted_records"], 18)

    def test_waiting_failed_interrupted_active_and_paused_work_is_never_compacted(self):
        for state in ("WAITING", "FAILED", "INTERRUPTED", "QUEUED", "RUNNING", "PAUSED"):
            ident = self.seed(state)
            self.assert_problem(
                "HISTORY_ACTIVE", "preflight_history_compact", self.args(ident, state + ".jsonl")
            )
            self.assertEqual(self.counts(ident)["events"], 12)
        self.assertEqual(self.app.call("history_review", {"keep_steps": 3})["records"], 0)

    def test_cancelled_jobs_are_explicitly_eligible(self):
        ident = self.seed("CANCELLED")
        self.assertEqual(self.compact(self.args(ident))["removed_progress_records"], 18)

    def test_generation_change_invalidates_review_before_export(self):
        ident = self.seed()
        args = self.args(ident)
        review = self.app.call("preflight_history_compact", args)
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE jobs SET control_generation=control_generation+1 WHERE id=?", (ident,)
            )
            store.commit()
        self.assert_problem("APPROVAL", "history_compact", {**args, "approval": review["approval"]})
        self.assertFalse(Path(args["output"]).exists())
        self.assertEqual(self.counts(ident)["events"], 12)

    def test_late_output_conflict_retains_foreign_file_and_all_history(self):
        ident = self.seed()
        args = self.args(ident)
        original = recovery.publish_new

        def conflicting(source, target):
            target.write_bytes(b"foreign")
            return original(source, target)

        with patch.object(history.recovery, "publish_new", conflicting):
            self.assert_problem(
                "HISTORY_EXPORT",
                "history_compact",
                {**args, "approval": self.app.call("preflight_history_compact", args)["approval"]},
            )
        self.assertEqual(Path(args["output"]).read_bytes(), b"foreign")
        self.assertEqual(self.counts(ident)["events"], 12)
        self.assertEqual(len(list(self.base.glob("progress.jsonl.partial-*"))), 1)

    def test_changed_export_after_publish_never_deletes_history(self):
        ident = self.seed()
        args = self.args(ident)
        original = history._publish

        def damaged(*values):
            original(*values)
            with Path(args["output"]).open("ab") as stream:
                stream.write(b"foreign trailing bytes")

        with patch.object(history, "_publish", damaged):
            self.assert_problem(
                "HISTORY_FORMAT",
                "history_compact",
                {**args, "approval": self.app.call("preflight_history_compact", args)["approval"]},
            )
        self.assertEqual(self.counts(ident)["events"], 12)

    def test_primary_transaction_failure_rolls_back_deletion_and_retains_export(self):
        ident = self.seed()
        args = self.args(ident)
        original = Store.finish

        def failed_commit(store, op, result=None, error=None):
            if result and result.get("removed_progress_records"):
                raise OSError("injected journal failure")
            return original(store, op, result=result, error=error)

        with patch.object(Store, "finish", failed_commit):
            with self.assertRaisesRegex(OSError, "injected journal failure"):
                self.compact(args)
        self.assertTrue(Path(args["output"]).is_file())
        self.assertEqual(self.counts(ident)["events"], 12)
        self.assertEqual(self.compact(args)["removed_progress_records"], 18)

    def test_process_death_after_export_is_recoverable_without_prior_deletion(self):
        ident = self.seed()
        args = self.args(ident)
        script = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from archivist.application import Application
from archivist import history_maintenance as h
app=Application(sys.argv[2], workspace_approval=Application.review_workspace(sys.argv[2])["approval"])
args={'job_ids':[sys.argv[3]],'keep_steps':3,'output':sys.argv[4]}
original=h._publish
def crash(*a):
    original(*a)
    os._exit(77)
h._publish=crash
review=app.call('preflight_history_compact',args)
app.call('history_compact',dict(args,approval=review['approval']))
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(ROOT), str(self.workspace), ident, args["output"]],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 77, child.stderr)
        self.assertEqual(self.counts(ident)["events"], 12)
        self.assertEqual(self.compact(args)["removed_progress_records"], 18)

    def test_bounded_prefix_can_be_compacted_in_several_explicit_batches(self):
        ident = self.seed(phases=30)
        with patch.object(history, "MAX_RECORDS", 10):
            first = self.compact(self.args(ident, "first.jsonl"))
            self.assertEqual(first["removed_progress_records"], 10)
            self.assertTrue(first["bounded_prefix"])
        second = self.compact(self.args(ident, "second.jsonl"))
        self.assertEqual(second["removed_progress_records"], 44)
        self.assertEqual(self.counts(ident)["events"], 3)
        self.assertEqual(self.counts(ident)["steps"], 3)

    def test_source_workspace_and_external_archive_overlap_refuse_before_output(self):
        ident = self.seed()
        self.scan()
        for location in (self.source, self.workspace):
            args = self.args(ident, output=str(location / "history.jsonl"))
            self.assert_problem("HISTORY_OVERLAP", "preflight_history_compact", args)
            self.assertFalse(Path(args["output"]).exists())

    def test_cli_and_queue_share_review_and_absolute_output_binding(self):
        ident = self.seed()
        args = self.args(ident)
        command = [
            sys.executable,
            str(ROOT / "archivist.py"),
            "--workspace",
            str(self.workspace),
            "--json",
            "--quiet",
            "history",
            "compact",
            "--job",
            ident,
            "--keep-steps",
            "3",
            "--output",
            args["output"],
            "--yes",
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["removed_progress_records"], 18)
        self.assert_problem(
            "APPROVAL_REQUIRED", "job_submit", {"action": "history_compact", "arguments": args}
        )
        old = Path.cwd()
        try:
            os.chdir(self.base)
            review = self.app.call("preflight_history_compact", args)
            row = self.app.call(
                "job_submit",
                {
                    "action": "history_compact",
                    "arguments": {
                        **args,
                        "output": "progress.jsonl",
                        "approval": review["approval"],
                    },
                },
            )
        finally:
            os.chdir(old)
        self.assertEqual(row["arguments"]["output"], str(Path(args["output"]).resolve()))

    def test_foreign_missing_or_tampered_history_cannot_authorize_deletion(self):
        ident = self.seed()
        args = self.args(ident)
        original = history._publish

        def stop_after_export(*values):
            original(*values)
            raise RuntimeError("stop")

        with patch.object(history, "_publish", stop_after_export):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                self.compact(args)
        with Store(self.workspace) as store:
            store.db.execute(
                "DELETE FROM job_events WHERE cursor=(SELECT MIN(cursor) FROM job_events WHERE job_id=? AND kind='PHASE')",
                (ident,),
            )
            store.commit()
        self.assert_problem("HISTORY_MISSING", "preflight_history_compact", args)

    def test_cancel_before_export_leaves_all_records(self):
        ident = self.seed()
        args = self.args(ident)
        review = self.app.call("preflight_history_compact", args)
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as error:
            self.app.call("history_compact", {**args, "approval": review["approval"]}, progress)
        self.assertEqual(error.exception.code, "CANCELLED")
        self.assertEqual(self.counts(ident)["events"], 12)
        self.assertFalse(Path(args["output"]).exists())

    def test_export_changed_during_compaction_rolls_back_deleted_rows(self):
        ident = self.seed()
        args = self.args(ident)
        review = self.app.call("preflight_history_compact", args)

        class ChangeExport(Progress):
            export_changed = False

            def advance(inner, count=1, path=None):
                if (
                    inner.state()["phase"] == "Compact exported progress"
                    and not inner.export_changed
                ):
                    inner.export_changed = True
                    with Path(args["output"]).open("ab") as stream:
                        stream.write(b"changed during delete")
                return super().advance(count, path)

        with self.assertRaises(Problem) as error:
            self.app.call(
                "history_compact", {**args, "approval": review["approval"]}, ChangeExport()
            )
        self.assertIn(error.exception.code, ("HISTORY_FORMAT", "HISTORY_CHANGED"))
        self.assertEqual(self.counts(ident)["events"], 12)
        self.assertEqual(self.counts(ident)["steps"], 12)

    def test_self_consistent_export_cannot_bypass_latest_progress_retention(self):
        ident = self.seed()
        args = self.args(ident)
        original = history._publish

        def stop(*values):
            original(*values)
            raise RuntimeError("stop after export")

        with patch.object(history, "_publish", stop):
            with self.assertRaises(RuntimeError):
                self.compact(args)
        path = Path(args["output"])
        lines = [json.loads(line) for line in path.read_bytes().splitlines()]
        lines[0]["scope"]["keep_steps"] = 12
        lines[0]["scope_sha256"] = hashlib.sha256(history.canonical(lines[0]["scope"])).hexdigest()
        body = b"".join(history.canonical(line) + b"\n" for line in lines[:-1])
        lines[-1]["sha256"] = hashlib.sha256(body).hexdigest()
        path.write_bytes(body + history.canonical(lines[-1]) + b"\n")
        self.assert_problem(
            "HISTORY_RETENTION", "preflight_history_compact", {**args, "keep_steps": 12}
        )
        self.assertEqual(self.counts(ident)["events"], 12)

    def test_inspection_digest_comes_from_the_validated_stream(self):
        ident = self.seed()
        args = self.args(ident)
        self.compact(args)
        expected = hashlib.sha256(Path(args["output"]).read_bytes()).hexdigest()
        with patch.object(history, "hash_file", side_effect=AssertionError("Unbound second read")):
            result = self.app.call("history_inspect", {"path": args["output"]})
        self.assertEqual(result["sha256"], expected)

    def test_automatic_selection_continues_after_a_prefix_leaves_only_old_steps(self):
        ident = self.seed(phases=13)
        with patch.object(history, "MAX_RECORDS", 10):
            first = self.compact(self.args(ident, "first.jsonl"))
        self.assertEqual(first["removed_progress_records"], 10)
        self.assertEqual(self.counts(ident)["events"], 3)
        review = self.app.call("history_review", {"keep_steps": 3})
        self.assertEqual(review["job_ids"], [ident])
        self.assertEqual(review["records_to_compact"], 10)
        second = self.compact({"keep_steps": 3, "output": str(self.base / "second.jsonl")})
        self.assertEqual(second["removed_progress_records"], 10)
        self.assertEqual(self.app.call("history_review", {"keep_steps": 3})["records"], 0)

    def test_inspection_rejects_same_inode_changes_after_the_parser_returns(self):
        ident = self.seed()
        args = self.args(ident)
        self.compact(args)
        original = history._records_from_file

        def changing(*values):
            yield from original(*values)
            external_change(
                lambda: Path(args["output"]).write_bytes(b"not a valid history export\n")
            )

        with patch.object(history, "_records_from_file", changing):
            self.assert_problem("HISTORY_CHANGED", "history_inspect", {"path": args["output"]})
