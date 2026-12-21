"""Extra source reads require a reviewed, sealed staging generation."""

import json
import os
from unittest.mock import patch

from approval_helpers import approved_call
from archivist import artifacts, recovery, source_compare
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem
from test_core import Fixture


class CompareTests(Fixture):
    def args(self):
        return {"build_id": self.build()["build_id"]}

    def compare(self, args, progress=None):
        return approved_call(self.app, "compare_source", args, progress)

    def test_mixed_early_evidence_partial_offline_scope_and_no_implicit_payload_pass(self):
        self.file("a", b"abc")
        self.file("empty", b"")
        a = self.scan(hash_files=True)
        second = self.base / "second"
        second.mkdir()
        (second / "b").write_bytes(b"defg")
        b = approved_call(
            self.app, "scan", {"backend": "filesystem", "hash_files": False, "root": str(second)}
        )
        plan = approved_call(
            self.app,
            "plan",
            {"snapshots": [a["snapshot_id"], b["snapshot_id"]], "policy": {"codec": "none"}},
        )
        built = self.build(plan)
        args = {"build_id": built["build_id"]}
        with patch.object(
            source_compare, "regular_source", side_effect=AssertionError("preflight read")
        ):
            self.assert_problem("APPROVAL_REQUIRED", "compare_source", args)
            review = self.app.call("preflight_compare_source", args)
            self.assertEqual(review["estimated_source_bytes"], 7)
            self.assertCountEqual(
                [(s["scan_hashed"], s["files"], s["logical_bytes"]) for s in review["sources"]],
                [(True, 2, 3), (False, 1, 4)],
            )
        report = self.compare(args)
        self.assertEqual(report["state"], "SOURCE_MATCH")
        self.assertEqual(report["files_by_outcome"]["matched"], 3)
        self.assertEqual(report["source_bytes_read"], 7)
        self.assertFalse(report["archive_payload_verified"])
        with Store(self.workspace) as store:
            self.assertIsNone(store.one("SELECT sha256 FROM nodes WHERE name='b'")["sha256"])
            pid = store.one(
                "SELECT id FROM packages WHERE kind='data' AND snapshot_id=?", (a["snapshot_id"],)
            )["id"]
        self.assert_problem(
            "APPROVAL",
            "compare_source",
            {**args, "packages": [pid], "approval": review["approval"]},
        )
        self.assert_problem("COMPARE_SCOPE", "preflight_compare_source", {**args, "packages": []})
        self.assert_problem(
            "COMPARE_SCOPE", "preflight_compare_source", {**args, "packages": [pid, pid]}
        )
        second.rename(self.base / "offline")
        self.assert_problem("SOURCE_OFFLINE", "preflight_compare_source", args)
        partial = self.compare({**args, "packages": [pid]})
        self.assertEqual(
            (partial["files"], partial["source_bytes_read"], partial["scope"]),
            (2, 3, "PARTIAL_PLAN"),
        )

    def test_same_metadata_changed_bytes_missing_size_and_addition(self):
        original = self.file("x", b"first")
        absent = self.file("missing")
        longer = self.file("longer", b"123")
        self.file("same", b"abcd")
        args = self.args()
        st = original.stat()
        original.write_bytes(b"other")
        os.utime(original, ns=(st.st_atime_ns, st.st_mtime_ns))
        absent.unlink()
        longer.write_bytes(b"1234")
        self.file("extra")
        result = self.compare(args)
        self.assertEqual(result["state"], "SOURCE_DIFFERENCES")
        self.assertEqual(result["source_bytes_read"], 9)
        self.assertEqual(
            result["files_by_outcome"],
            dict(matched=1, changed=2, missing=1, unchecked=0, unstable=0, inaccessible=0),
        )
        self.assertFalse(result["added_files_checked"])
        self.assertCountEqual(
            [x["reason"] for x in result["examples"]], ["SIZE", "SHA256", "NOT_FOUND"]
        )
        self.assertEqual(self.app.call("history")[0]["result"], result)
        self.assertEqual(recovery.run(self.base / "build")["state"], "CONTENTS_VERIFIED")

    def test_missing_path_from_checked_open_has_the_same_report_as_missing_file(self):
        self.file("vanished")
        args = self.args()
        for cause in (Problem("MISSING_PATH", "gone"), FileNotFoundError("gone")):
            with self.subTest(cause=type(cause)), patch.object(
                source_compare, "regular_source", side_effect=cause
            ):
                report = self.compare(args)
                self.assertEqual(report["files_by_outcome"]["missing"], 1)
                self.assertEqual(report["examples"][0]["reason"], "NOT_FOUND")
                self.assertEqual(report["source_bytes_read"], 0)

    def test_bad_seals_and_missing_receipt_refuse_before_source_open(self):
        self.file("payload")
        args = self.args()
        root, index, refs = recovery.inspect(self.base / "build")
        receipt, _, manifest = recovery.validate_receipt(root, refs[0])
        data = manifest.read_bytes()
        with patch.object(
            source_compare, "regular_source", side_effect=AssertionError("opened original")
        ):
            manifest.write_bytes(b"?" * len(data))
            with self.assertRaises(recovery.RecoveryError):
                self.compare(args)
            manifest.write_bytes(data)
            (root / refs[0]["receipt"]).unlink()
            with self.assertRaises((recovery.RecoveryError, FileNotFoundError)):
                self.compare(args)

    def test_unstable_short_read_unavailable_and_zero_length(self):
        for name in ("unstable", "denied", "empty"):
            self.file(name, b"" if name == "empty" else b"text")
        args = self.args()
        opening = source_compare.regular_source

        def selective(root, name):
            if name == "denied":
                raise PermissionError()
            return opening(root, name)

        with patch.object(source_compare, "regular_source", side_effect=selective), patch.object(
            artifacts.HashReader, "read", return_value=b""
        ):
            result = self.compare(args)
        self.assertEqual(result["state"], "SOURCE_INDETERMINATE")
        self.assertEqual(
            [result["files_by_outcome"][k] for k in ("unstable", "inaccessible", "matched")],
            [1, 1, 1],
        )
        self.assertEqual(result["source_bytes_read"], 0)

    def test_cancel_inside_file_reconciles_prior_cursor_and_reads_only_remainder(self):
        for name in ("a", "b", "c"):
            self.file(name, b"abc")
        args = self.args()
        progress = Progress()
        read = artifacts.HashReader.read

        def stop(reader, n):
            data = read(reader, n)
            if progress.done >= 6:
                progress.cancelled.set()
                progress.check()
            return data

        with patch.object(artifacts.HashReader, "read", stop), self.assertRaisesRegex(
            Problem, "cancelled"
        ):
            self.compare(args, progress)
        row = self.app.call("history")[0]
        self.assertEqual(row["state"], "CANCELLED")
        partial = row["result"]
        self.assertEqual(partial["state"], "INCOMPLETE")
        self.assertEqual(partial["files_by_outcome"]["unchecked"], 2)
        self.assertEqual(partial["source_bytes_read"], 6)
        self.assertTrue(partial["cursor"])
        retry = {**args, "resume_from": row["id"]}
        self.assert_problem("APPROVAL_REQUIRED", "compare_source", retry)
        result = self.compare(retry)
        self.assertEqual(result["state"], "CONTINUATION_MATCH")
        self.assertEqual((result["source_bytes_read"], result["files"]), (6, 2))
        self.assertEqual(result["resume_from"], row["id"])
        self.assertEqual(self.compare(args)["files"], 3)
        with Store(self.workspace) as store:
            stopped = json.loads(
                store.one("SELECT result FROM operations WHERE id=?", (row["id"],))["result"]
            )
            self.assertEqual(stopped, partial)
            stopped["binding_sha256"] = "0" * 64
            store.db.execute(
                "UPDATE operations SET result=? WHERE id=?", (json.dumps(stopped), row["id"])
            )
            store.commit()
        self.assert_problem("COMPARE_RESUME", "preflight_compare_source", retry)

    def test_live_root_substitution_and_incomplete_hashed_evidence(self):
        self.file("x")
        built = self.build(self.plan(self.scan(hash_files=True)["snapshot_id"]))
        args = {"build_id": built["build_id"]}
        review = self.app.call("preflight_compare_source", args)
        moved = self.source.rename(self.base / "detached")
        self.source.mkdir()
        self.assert_problem(
            "SOURCE_ROOT_CHANGED", "compare_source", {**args, "approval": review["approval"]}
        )
        self.source.rmdir()
        moved.rename(self.source)
        with Store(self.workspace) as store:
            store.db.execute("UPDATE nodes SET sha256=NULL WHERE kind='file'")
            store.commit()
        with patch.object(
            source_compare, "regular_source", side_effect=AssertionError("opened original")
        ):
            self.assert_approved_problem("COMPARE_SCOPE", "compare_source", args)

    def test_persisted_checkpoint_across_process_exit_and_real_worker(self):
        from archivist.jobs import Coordinator, Journal
        from approval_helpers import approved_arguments
        import subprocess
        import sys
        from test_core import ROOT

        for i in range(3):
            self.file(f"original-{i}", bytes([i]))
        args = self.args()
        # Stop the child immediately after a real journal commit. Trigger the
        # checkpoint deterministically without a timer or a 1,024-file setup.
        child = """
import os,sys
from pathlib import Path
sys.path.insert(0,"tests")
from approval_helpers import reviewed_app,approved_call
from archivist import source_compare
app=reviewed_app(Path(sys.argv[1]))
record=source_compare._record
from archivist.store import Store
def stop(*args):
    record(*args)
    with Store(app.workspace) as store:
        source_compare._checkpoint(store,args[0])
    os._exit(73)
source_compare._record=stop
approved_call(app,"compare_source",{"build_id":sys.argv[2]})
"""
        worker = subprocess.run(
            [sys.executable, "-c", child, str(self.workspace), args["build_id"]],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(worker.returncode, 73, worker.stderr)
        previous = self.app.call("history")[0]
        self.assertEqual(previous["result"]["files_by_outcome"]["unchecked"], 2)
        retry = {**args, "resume_from": previous["id"]}
        checked = approved_arguments(self.app, "compare_source", retry)
        coordinator = Coordinator(self.app)
        try:
            ident = coordinator.submit("compare_source", checked)
            coordinator.items[ident]["future"].result(timeout=60)
            row = Journal(self.workspace).show(ident)
            self.assertEqual(row["state"], "COMPLETE", row.get("error"))
            self.assertEqual(row["result"]["state"], "CONTINUATION_MATCH")
            self.assertEqual(row["result"]["source_bytes_read"], 2)
        finally:
            coordinator.close()
        self.assertEqual(self.app.call("history")[1]["state"], "INTERRUPTED")

    def test_progress_and_stable_file_change(self):
        self.file("payload", b"abcdef")
        args = self.args()
        signature = source_compare._signature
        calls = []

        def changed(value):
            calls.append(value)
            return (*signature(value), len(calls))

        with patch.object(source_compare, "_signature", side_effect=changed):
            result = self.compare(args)
        self.assertEqual(result["files_by_outcome"]["unstable"], 1)
        self.assertEqual(result["examples"][0]["reason"], "CHANGED_DURING_READ")

    def test_cli_review_copied_intent_and_difference_exit_code(self):
        from test_core import ROOT
        import subprocess
        import sys

        item = self.file("source-one", b"source")
        args = self.args()

        def call(*cmd, code=0):
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "archivist.py"),
                    "--workspace",
                    str(self.workspace),
                    "--json",
                    "--quiet",
                    "--yes",
                    *cmd,
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
            return json.loads(result.stdout)

        preview = call("compare-source", args["build_id"], "--review-only")
        self.assertEqual(preview["estimated_source_bytes"], 6)
        self.assertEqual(
            preview["approval"], self.app.call("preflight_compare_source", args)["approval"]
        )
        self.assertFalse(any(h["kind"] == "compare_source" for h in self.app.call("history")))
        direct = call("compare-source", args["build_id"])
        self.assertEqual(direct["state"], "SOURCE_MATCH")
        described = self.app.describe_operation("compare_source", args)
        item.write_bytes(b"change")
        copied = call(
            "invoke", "--intent-json", json.dumps(described["command"]["decoded_intent"]), code=1
        )
        self.assertEqual(copied["state"], "SOURCE_DIFFERENCES")
        self.assertEqual(copied["binding_sha256"], direct["binding_sha256"])
