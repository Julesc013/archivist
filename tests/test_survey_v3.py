"""Live and saved summaries must agree without turning a summary into a plan."""

import gzip
import hashlib
import io
import json
from contextlib import redirect_stdout
from unittest import mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import cli, evidence, inventory, survey
from archivist.progress import Progress
from archivist.util import Problem


class SummaryTests(Fixture):
    def tree(self):
        data = {
            "loose.csv": 0,
            "one/a.txt": 17,
            "one/two/p.png": 65536,
            "one/two/other/file": 9000,
            "three/name.bin": 512,
            "four/深/data.json": 256,
        }
        for name, n in data.items():
            self.file(name, b"x" * n)
        (self.source / "empty").mkdir()
        return data

    def test_all_boundaries_match_exact_inventory_with_original_offline(self):
        files = self.tree()
        sid = self.scan(cache_extensions=False)["snapshot_id"]
        answers = {}
        with mock.patch.object(inventory, "regular_source", side_effect=AssertionError):
            for depth in (0, 1, 2, 3, 4, 16, 524288, "all"):
                args = {"root": str(self.source), "depth": depth}
                live = self.app.call("survey", args)
                answers[depth] = live
                self.assertFalse(live["executable"])
                self.assertEqual(live["totals"]["files"], len(files))
                self.assertEqual(live["totals"]["logical_bytes"], sum(files.values()))
                self.assertEqual(
                    live["totals"]["tar_padding"], sum((-s) % 512 for s in files.values())
                )
                self.assertEqual(
                    live["named_files"],
                    sum(depth == "all" or name.count("/") < depth for name in files),
                )
                if depth:
                    self.assertEqual(
                        sum(r.get("size", r.get("logical_bytes", 0)) for r in live["preview"]),
                        sum(files.values()),
                    )
            self.source.rename(self.base / "offline")
            for depth, live in answers.items():
                saved = self.app.call("survey", {"snapshot_id": sid, "depth": depth})
                self.assertEqual(saved["totals"], live["totals"])
                self.assertCountEqual(saved["preview"], live["preview"])
                self.assertEqual(saved["state"], "COMPLETE")
        self.assertEqual(answers[1]["collapsed_folders"], 4)
        self.assertEqual(answers[1]["totals"]["directories"], 8)
        self.assertEqual(answers[2]["collapsed_folders"], 2)

    def test_totals_only_creates_no_workspace_writes_and_skips_classification(self):
        self.tree()
        output = io.StringIO()
        with mock.patch(
            "archivist.store.sqlite3.connect", side_effect=AssertionError
        ), mock.patch.object(inventory, "classify", side_effect=AssertionError), redirect_stdout(
            output
        ):
            cli.execute(
                ["survey", str(self.source), "--depth", "0", "--no-mix", "--quiet", "--json"]
            )
        row = json.loads(output.getvalue())
        self.assertEqual(row["preview"], [])
        self.assertNotIn("groups", row["totals"])
        self.assertNotIn("one", output.getvalue())
        self.assertNotIn(str(self.source), output.getvalue())

    def test_stream_full_listing_instead_of_truncating_on_export(self):
        for index in range(143):
            self.file("folder/" + str(index))
        sid = self.scan()["snapshot_id"]
        for args in ({"root": str(self.source)}, {"snapshot_id": sid}):
            args.update(depth="all", mix=False)
            page = self.app.call("survey", args)
            self.assertTrue(page["truncated"])
            self.assertEqual(len(page["preview"]), 100)
            dest = self.base / ("live.gz" if "root" in args else "saved.gz")
            request = dict(args, output=str(dest))
            receipt = approved_call(self.app, "export_inventory", request)
            self.assertTrue(receipt["readback"])
            self.assertEqual(receipt["sha256"], hashlib.sha256(dest.read_bytes()).hexdigest())
            with gzip.open(dest, "rt") as f:
                rows = list(map(json.loads, f))
            self.assertEqual(rows[0]["format"], survey.FORMAT)
            self.assertEqual(rows[-1]["totals"], page["totals"])
            self.assertEqual(len(rows), 146)
            self.assertFalse(any("sha256" in r or "inode" in r for r in rows))
            self.assert_problem("WRITE_TARGET_EXISTS", "preflight_export_inventory", request)
        request = {"root": str(self.source), "depth": 0, "output": str(self.source / "lost.gz")}
        self.assert_problem("WRITE_TARGET_OVERLAP", "preflight_export_inventory", request)
        self.assertFalse((self.source / "lost.gz").exists())

    def test_interrupted_reports_only_remove_the_current_unpublished_file(self):
        def generate(emit):
            emit({"payload": "report"})
            return {}

        for summary in (True, False):
            with self.subTest(summary=summary):
                output = self.base / "report.gz"
                earlier = self.base / ".report.gz.partial-earlier"
                earlier.write_bytes(b"evidence")
                progress = Progress()
                progress.control_poll = lambda: (
                    "CANCEL" if progress.name.startswith("Check compressed") else None
                )
                with self.assertRaises(Problem) as stopped:
                    evidence.export_report(output, progress, generate, summary=summary)
                self.assertEqual(stopped.exception.code, "CANCELLED")
                self.assertFalse(output.exists())
                self.assertEqual(list(self.base.glob(".report.gz.partial-*")), [earlier])
                self.assertEqual(earlier.read_bytes(), b"evidence")

    def test_valid_gzip_with_changed_records_never_reaches_the_destination(self):
        self.file("test")
        sid = self.scan()["snapshot_id"]
        write = gzip.GzipFile.write

        def change(stream, data):
            return write(stream, data.replace(b'"record":', b'"altered":'))

        for code, args in [
            ("SUMMARY_OUTPUT", {"depth": 2}),
            ("INVENTORY_OUTPUT", {}),
        ]:
            dest = self.base / (code + ".gz")
            request = dict(args, output=str(dest), snapshot_id=sid)
            with mock.patch.object(gzip.GzipFile, "write", change):
                self.assert_approved_problem(code, "export_inventory", request)
            self.assertFalse(dest.exists())
            self.assertFalse(list(self.base.glob("." + dest.name + ".partial-*")))

    def test_queue_refusal_and_errors_are_not_empty_trees(self):
        for index in range(8):
            (self.source / str(index)).mkdir()
        request = {"root": str(self.source), "queue_bytes": 1024}
        self.assert_problem("SUMMARY_LIMIT", "survey", request)
        with mock.patch.object(inventory.DirectoryCursor, "entries", side_effect=PermissionError):
            result = self.app.call("survey", request)
        self.assertEqual(result["state"], "INCOMPLETE")
        self.assertEqual(result["issues"], {"ENUMERATION_ERROR": 1})
        self.assertEqual(result["errors"], 1)
        for bad in (-1, 524289, False, "1", None, 1.5):
            self.assert_problem("SUMMARY_DEPTH", "survey", dict(request, depth=bad))
        self.assert_problem("SUMMARY_OPTIONS", "survey", dict(request, snapshot_id="fake"))

    def test_cancellation_and_write_failure_never_publish(self):
        self.tree()
        progress = Progress()
        progress.cancelled.set()
        with self.assertRaises(Problem) as e:
            survey.run(None, {"root": str(self.source)}, progress)
        self.assertEqual(e.exception.code, "CANCELLED")
        dest = self.base / "failure.gz"
        request = {"root": str(self.source), "depth": 2, "output": str(dest)}
        write = gzip.GzipFile.write

        def fail(stream, data):
            if b'"record":"file"' in data:
                raise OSError("no space")
            return write(stream, data)

        with mock.patch.object(gzip.GzipFile, "write", fail):
            self.assert_approved_problem("SUMMARY_OUTPUT", "export_inventory", request)
        self.assertFalse(dest.exists())
