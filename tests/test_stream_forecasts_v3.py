"""Validate complete-frame estimates against actual archived bytes, including empty members."""

from pathlib import Path
import json
import os
import shutil
import sys
import time
from unittest import TestCase, mock

from approval_helpers import approved_call
from test_core import Fixture
from archivist import sampling, recovery, resources
from archivist.store import Store
from archivist.util import canonical


class CodecPipes(TestCase):
    @mock.patch("threading.Thread.start", side_effect=RuntimeError("can't start new thread"))
    def test_no_worker_stack_available_during_measurement(self, _start):
        child = (
            "import shutil,sys; sys.stderr.buffer.write(b'x'*131072); "
            "shutil.copyfileobj(sys.stdin.buffer,sys.stdout.buffer)"
        )
        data = bytes(range(256)) * 8192
        command = [sys.executable, "-I", "-c", child]
        with sampling.execution_evidence.scope(None, "sample") as trace:
            if os.name == "posix":
                self.assertEqual(sampling.run_codec(command, data, mock.Mock()), data)
            with mock.patch.object(sampling.codec_pipes, "POLLABLE", False), self.assertRaises(
                sampling.Problem
            ) as error:
                sampling.run_codec(command, data, mock.Mock())
            self.assertEqual(error.exception.code, "SAMPLE_LIMIT")
            for _, proc in trace.children:
                self.assertIsNotNone(proc.poll())
                self.assertTrue(all(p.closed for p in (proc.stdin, proc.stdout, proc.stderr)))

    def test_deadline_includes_child_exit_after_output_eof(self):
        child = "import os,time; os.close(1); os.close(2); time.sleep(30)"
        with mock.patch.object(sampling, "CODEC_TIMEOUT", 0.5), self.assertRaises(
            sampling.Problem
        ) as caught:
            sampling.run_codec([sys.executable, "-I", "-c", child], b"", mock.Mock())
        self.assertEqual(caught.exception.code, "SAMPLE_TIMEOUT")

    def test_compare_native_stream_through_eof(self):
        original = bytes(range(256)) * 9000
        echo = [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ]
        self.assertIsNone(sampling.run_codec(echo, original, mock.Mock(), expected=original))
        for payload in (original[:-1], original + b"!", b"!" + original[1:]):
            with self.subTest(size=len(payload)), self.assertRaises(sampling.Problem) as error:
                sampling.run_codec(echo, payload, mock.Mock(), expected=original)
            self.assertEqual(error.exception.code, "SAMPLE_ROUNDTRIP")

    def test_decoder_must_match_each_member_without_reading_the_entire_output(self):
        import io

        data = bytes(range(251)) * 20000

        class Chunked(io.BytesIO):
            def read(self, size=-1):
                if not 0 < size <= 1024**2:
                    raise AssertionError(size)
                return super().read(min(size, 40000))

        self.assertTrue(sampling._matches(Chunked(data), data, mock.Mock()))
        for payload in (data + b"x", data[:-1], data[:-1] + b"!"):
            self.assertFalse(sampling._matches(Chunked(payload), data, mock.Mock()))
        p = mock.Mock()
        p.check.side_effect = [None, InterruptedError()]
        with self.assertRaises(InterruptedError):
            sampling._matches(Chunked(data), data, p)

    def test_slow_reader_receives_each_byte_once_across_progress_checks(self):
        data = bytes(range(256)) * 8192
        child = (
            "import sys,time; time.sleep(.55); "
            "sys.stderr.buffer.write(b'x' * 131072); "
            "sys.stdout.buffer.write(sys.stdin.buffer.read())"
        )
        progress = mock.Mock()
        started = time.monotonic()

        def guard():
            if time.monotonic() - started > 10:
                self.fail("The child never received the complete payload")

        progress.check.side_effect = guard
        result = sampling.run_codec([sys.executable, "-I", "-c", child], data, progress)
        self.assertEqual(result, data)
        self.assertGreaterEqual(progress.check.call_count, 2)

    def test_cancel_and_deadline_reap_a_blocked_codec_and_keep_the_reason(self):
        command = [sys.executable, "-I", "-c", "import time; time.sleep(30)"]
        for cancel in (True, False):
            with self.subTest(cancel=cancel), sampling.execution_evidence.scope(
                None, "sample"
            ) as trace:
                progress = mock.Mock()
                if cancel:
                    progress.check.side_effect = [None, InterruptedError("cancelled")]
                with mock.patch.object(sampling, "CODEC_TIMEOUT", 10 if cancel else 0.35):
                    with self.assertRaises(
                        InterruptedError if cancel else sampling.Problem
                    ) as caught:
                        sampling.run_codec(command, bytes(2 * 1024**2), progress)
                    if not cancel:
                        self.assertEqual(caught.exception.code, "SAMPLE_TIMEOUT")
                child = trace.children[0][1]
                self.assertIsNotNone(child.poll())
                self.assertTrue(
                    all(pipe.closed for pipe in (child.stdin, child.stdout, child.stderr))
                )

    def test_codec_error_keeps_a_bounded_diagnostic(self):
        cmd = [sys.executable, "-I", "-c", "import sys; sys.stderr.write('x' * 70000); sys.exit(1)"]
        with self.assertRaises(sampling.Problem) as caught:
            sampling.run_codec(cmd, b"", mock.Mock())
        self.assertEqual(caught.exception.code, "SAMPLE_CODEC")
        self.assertEqual(caught.exception.detail["error"], "x" * 4096)


class WholeTrials(Fixture):
    def test_best_sample_crosses_old_byte_and_member_digit_widths(self):
        prefix = sampling.composition.sample_key("payload", "namespace", "pax")
        with Store(self.workspace) as store:

            def add(size, count, kind="partial", level=3):
                results = [dict(codec="gzip", level=level, projection_method=kind)]
                key = sampling.composition.ranked_key(prefix, results, size, count, "stamp")
                store.db.execute(
                    "INSERT INTO measurements VALUES (?,?,?,?,?)", (key, "plan", "pkg", "now", "{}")
                )
                return key

            def best():
                return next(sampling.composition.matching_samples(store, prefix, "gzip", 3))["id"]

            add(99_999_999, 999)
            large = add(100_000_000, 123)
            self.assertEqual(best(), large)
            many = add(100_000_000, 1000)
            self.assertEqual(best(), many)
            larger = add(2**63 - 1, 1)
            self.assertEqual(best(), larger)
            add(2**63 - 1, 2000, "complete_tar", level=4)
            self.assertEqual(best(), larger)
            complete = add(1024, 2, "complete_tar")
            self.assertEqual(best(), complete)

    def test_legacy_sample_keys_find_a_complete_trial_behind_unrelated_recipes(self):
        self.file("example.txt", b"trial" * 2048)
        plan = self.plan(codec="gzip", level=6)
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True)
        approved_call(self.app, "sample", args)
        with Store(self.workspace) as store:
            row = store.db.execute("SELECT * FROM measurements WHERE id GLOB 'sample-*'").fetchone()
            report = json.loads(row["report"])
            prefix = sampling.composition.sample_key(
                report["logical_id"], report["namespace"], "pax"
            )
            store.db.execute("DELETE FROM measurements WHERE id=?", (row["id"],))
            for day in range(1, 12):
                report["id"] = prefix + f"2025-12-{day:02}T00:00:00Z"
                if day == 1:
                    wanted = report["id"]
                else:
                    report["results"][0]["level"] = 3
                store.db.execute(
                    "INSERT INTO measurements VALUES(?,?,?,?,?)",
                    (
                        report["id"],
                        row["plan_id"],
                        row["package_id"],
                        row["created"],
                        canonical(report).decode(),
                    ),
                )
            store.commit()
        self.source.rename(self.base / "offline")
        result = self.app.call("estimates", dict(plan_id=plan["id"], package_id="P000001"))
        self.assertEqual(result["rows"][0].get("sample_id"), wanted)

    def test_old_sample_scan_checks_each_read_and_reprices_reports(self):
        from archivist.progress import Progress
        from archivist.util import Problem

        prefix = sampling.composition.sample_key("payload", "namespace", "pax")
        with Store(self.workspace) as store:

            def candidates(progress):
                return sampling.composition.matching_samples(store, prefix, "gzip", 3, progress)

            for n in range(3):
                store.db.execute(
                    "INSERT INTO measurements VALUES(?,?,?,?,?)",
                    (prefix + str(n), "plan", "package", "now", " " * 4096 + "{}"),
                )
            progress = Progress()
            rows = candidates(progress)
            with mock.patch.object(resources, "window", return_value=resources.Window(1 << 24)):
                self.assertEqual(next(rows)["id"], prefix + "2")
            with mock.patch.object(resources, "window", return_value=resources.Window(0)):
                with self.assertRaises(Problem) as low:
                    next(rows)
                self.assertEqual(low.exception.code, "MEASUREMENT_MEMORY")
            progress.cancelled.set()
            with self.assertRaises(Problem) as stopped:
                next(candidates(progress))
            self.assertEqual(stopped.exception.code, "CANCELLED")

    def test_recheck_the_actual_selection_before_any_reads(self):
        self.file("a", b"a" * 8192)
        self.file("b", b"b" * 8192)
        plan = self.plan(codec="gzip")
        request = dict(plan_id=plan["id"], package_id="P000001", planned=True, max_bytes=8192)
        reviewed = self.app.call("preflight_sample", request)
        self.assertEqual(reviewed["files"], 2)
        apply, select = sampling.apply, sampling.composition.sample_windows

        def changed(*args, **kwargs):
            return list(reversed(select(*args, **kwargs)))

        def after_review(*args, **kwargs):
            with mock.patch.object(sampling.composition, "sample_windows", changed):
                return apply(*args, **kwargs)

        with mock.patch.object(sampling, "apply", after_review), mock.patch.object(
            sampling, "regular_source", side_effect=AssertionError("read before checking ranges")
        ):
            self.assert_problem("APPROVAL", "sample", dict(request, approval=reviewed["approval"]))

    def test_match_decoded_archives_without_extra_source_reads(self):
        for name, data in (
            ("a.json", b"hello" * 23000),
            ("b.mp4", bytes(range(256)) * 340),
            ("e", b""),
            ("c.txt", b"text" * 20),
            ("é.txt", b"repr" * 2050),
        ):
            self.file(name, data)
        sid = self.scan()["snapshot_id"]
        choices = [
            ("gzip", "pax"),
            ("gzip", "gnu"),
            ("gzip", "ustar"),
            ("none", "pax"),
            ("xz", "pax"),
            ("bzip2", "pax"),
            ("zip-deflate", "pax"),
            ("zip-store", "pax"),
            ("7z-lzma2", "pax"),
            ("7z-copy", "pax"),
        ]
        if shutil.which("zstd"):
            choices.append(("zstd", "pax"))
        for codec, dialect in choices:
            with self.subTest(codec=codec, dialect=dialect):
                plan = self.plan(sid, codec=codec, tar_format=dialect)
                args = dict(plan_id=plan["id"], package_id="P000001")
                before = self.app.call("preflight_sample", args)
                with mock.patch.object(
                    sampling, "regular_source", wraps=sampling.regular_source
                ) as opens, mock.patch.object(
                    sampling, "_measure", wraps=sampling._measure
                ) as runs:
                    result = approved_call(self.app, "sample", args)
                self.assertEqual(opens.call_count, before["files"])
                self.assertEqual(runs.call_count, len(before["experiments"]))
                self.assertEqual(before["read_bytes"], result["logical_bytes"])
                found = next(row for row in result["results"] if row["planned"])
                method = (
                    "complete_container" if codec in recovery.CONTAINER_METHODS else "complete_tar"
                )
                self.assertEqual(found["projection_method"], method)
                self.assertEqual(found["roundtrip_sha256"], result["sample_sha256"])
                if codec not in recovery.CONTAINER_METHODS:
                    self.assertEqual(found["framed_input_bytes"] % 10240, 0)
                a = self.app.call("estimates", dict(plan_id=plan["id"]))
                predicted = next(r for r in a["rows"] if r["package_id"] == "P000001")
                self.assertFalse(predicted["capacity_guarantee"])
                self.assertEqual(predicted["projection_method"], method)
                build = self.build(plan, output=str(self.base / (codec + "-" + dialect)))
                archive, _, refs = recovery.inspect(Path(build["path"]))
                _, artifact, _ = recovery.validate_receipt(
                    archive, next(r for r in refs if r["package_id"] == "P000001")
                )
                self.assertEqual(artifact.stat().st_size, found["forecast_encoded_bytes"])

    def test_whole_package_costs_one_round_trip_and_one_open_per_nonempty_file(self):
        for n in range(220):
            self.file(f"payload-{n}.txt" if n % 2 else f"untyped-{n}", bytes(range(191)) * 7)
        self.file("empty", b"")
        sid = self.scan()["snapshot_id"]
        for codec in ("gzip", "zip-deflate", "7z-lzma2"):
            with self.subTest(codec=codec):
                plan = self.plan(sid, codec=codec)
                args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=1024**2)
                default = self.app.call("preflight_sample", args)
                self.assertTrue(default["whole"])
                self.assertEqual(default["files"], 220)
                self.assertGreater(len(default["experiments"]), 1)
                request = dict(args, whole=True)
                with mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
                    before = self.app.call("preflight_sample", request)
                    self.assertEqual(before["files"], 220)
                    self.assertEqual(len(before["experiments"]), 1)
                    self.assert_problem(
                        "APPROVAL", "sample", dict(request, approval=default["approval"])
                    )
                    too_small = self.assert_problem(
                        "SAMPLE_WHOLE", "preflight_sample", dict(request, max_bytes=1024)
                    )
                    self.assertEqual(too_small.detail["limit"], 1024)
                    self.assertIn("294,140 bytes", str(too_small))
                    self.assertIn("1,024-byte", str(too_small))
                    self.assert_problem("SAMPLE_WHOLE", "preflight_sample", dict(request, whole=1))
                    with mock.patch.object(
                        sampling, "_trial_room", return_value=sampling._trial_bytes(294140, 220)
                    ):
                        self.assert_problem("SAMPLE_WHOLE", "preflight_sample", request)
                with mock.patch.object(
                    sampling, "regular_source", wraps=sampling.regular_source
                ) as opened, mock.patch.object(
                    sampling, "_measure", wraps=sampling._measure
                ) as runs, mock.patch.object(
                    sampling, "inspect_prefix", side_effect=AssertionError
                ):
                    trial = approved_call(self.app, "sample", request)
                self.assertEqual(opened.call_count, 220)
                self.assertEqual(runs.call_count, 1)
                self.assertEqual(trial["sample_bytes"], 220 * 191 * 7)
                self.assertEqual(trial["sample_bytes"], trial["logical_bytes"])
                self.assertFalse(
                    trial["positions"] or trial["content_signatures"] or trial["recommendation"]
                )
                comparison = approved_call(self.app, "sample", dict(args, max_bytes=65536))
                self.assertLess(comparison["sample_bytes"], trial["sample_bytes"])
                before_build = self.app.call("estimates", dict(plan_id=plan["id"]))
                row = next(r for r in before_build["rows"] if r["package_id"] == "P000001")
                self.assertFalse(row["capacity_guarantee"])
                self.assertEqual(row["sample_id"], trial["id"])
                built = self.build(plan, output=str(self.base / codec))
                archive, _, refs = recovery.inspect(Path(built["path"]))
                _, path, _ = recovery.validate_receipt(
                    archive, next(r for r in refs if r["package_id"] == "P000001")
                )
                self.assertEqual(path.stat().st_size, row["forecast_encoded_bytes"])

    def test_common_comparison_can_cover_all_files_without_repeating_the_source_read(self):
        for n in range(173):
            self.file(f"row-{n:04}.csv", b"row,column\n" * 79)
        plan = self.plan(codec="gzip", level=6)
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=173 * 11 * 79)
        before = self.app.call("preflight_sample", args)
        self.assertTrue(before["whole"])
        self.assertEqual(before["files"], 173)
        self.assertEqual(before["read_bytes"], args["max_bytes"])
        with mock.patch.object(sampling, "regular_source", wraps=sampling.regular_source) as opens:
            result = self.app.call("sample", dict(args, approval=before["approval"]))
        self.assertEqual(opens.call_count, 173)
        self.assertEqual(len(result["results"]), len(before["experiments"]))
        self.assertTrue(result["whole"])
        self.assertFalse(result["positions"])
        self.assertEqual(len(result["content_signatures"]), 1)
        self.assertTrue(all(r["projection_method"] == "complete_tar" for r in result["results"]))
        measured = next(r for r in result["results"] if r["planned"])
        archive, _, refs = recovery.inspect(self.build(plan)["path"])
        _, path, _ = recovery.validate_receipt(
            archive, next(r for r in refs if r["package_id"] == args["package_id"])
        )
        self.assertEqual(path.stat().st_size, measured["forecast_encoded_bytes"])
        # A reduced allowance must change the review before any source is read.
        with mock.patch.object(
            sampling, "_trial_room", return_value=before["estimated_working_bytes"] - 1
        ), mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
            self.assertFalse(self.app.call("preflight_sample", args)["whole"])
            self.assert_problem("APPROVAL", "sample", dict(args, approval=before["approval"]))

    def test_container_only_trials_skip_tar_and_verify_empty_members(self):
        self.file("z", b"")
        self.file("a.txt", b"abc" * 680)
        plan = self.plan(codec="zip-deflate")
        args = dict(
            plan_id=plan["id"], package_id="P000001", whole=True, trial={"codec": "7z-copy"}
        )
        with mock.patch.object(sampling, "tar_info", side_effect=AssertionError):
            report = approved_call(self.app, "sample", args)
        self.assertEqual(len(report["results"]), 2)
        for result in report["results"]:
            self.assertEqual(result["projection_method"], "complete_container")
            self.assertEqual(result["roundtrip_sha256"], report["sample_sha256"])
            self.assertNotIn("framed_input_bytes", result)

    def test_planned_mode_selects_coverage_before_approval_and_requests_no_other_methods(self):
        for i in range(64):
            self.file(f"{i}.txt", b"data" * 256)
        plan = self.plan(codec="gzip", level=7)
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True, max_bytes=65536)
        for budget, whole in [(65536, True), (65535, False), (1024, False)]:
            request = dict(args, max_bytes=budget)
            with self.subTest(budget=budget), mock.patch.object(
                sampling.shutil, "which", return_value=None
            ), mock.patch.object(sampling, "inspect_prefix", side_effect=AssertionError):
                with mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
                    before = self.app.call("preflight_sample", request)
                self.assertEqual(before["whole"], whole)
                self.assertEqual(before["experiments"], [{"codec": "gzip", "level": 7}])
                self.assertLessEqual(before["read_bytes"], budget)
                self.assertLessEqual(before["files"], 64 if whole else max(1, budget // 4096))
                with mock.patch.object(
                    sampling, "regular_source", wraps=sampling.regular_source
                ) as opened:
                    result = self.app.call("sample", dict(request, approval=before["approval"]))
                self.assertEqual(opened.call_count, before["files"])
                self.assertEqual(result["whole"], whole)
                self.assertEqual(result["sample_bytes"], before["read_bytes"])
                self.assertFalse(result["content_signatures"] or result["recommendation"])
                self.assertEqual([r["level"] for r in result["results"]], [7])
        with mock.patch.object(
            sampling, "_trial_room", return_value=sampling._trial_bytes(65536, 64, 128)
        ):
            self.assertFalse(self.app.call("preflight_sample", args)["whole"])
        first = self.app.call("preflight_sample", args)
        self.assert_problem(
            "APPROVAL", "sample", dict(args, planned=False, approval=first["approval"])
        )
        for option in (dict(whole=True), dict(planned=1)):
            self.assert_problem("SAMPLE_WHOLE", "preflight_sample", dict(args, **option))
        extra = approved_call(
            self.app, "sample", dict(args, max_bytes=1024, trial=dict(codec="zip-store"))
        )
        self.assertEqual([r["codec"] for r in extra["results"]], ["gzip", "zip-store"])
        self.assertIsNotNone(extra["recommendation"])

    def test_whole_read_boundary_and_one_optional_comparison(self):
        for n in range(512):
            self.file(str(n), b"hi")
        plan = self.plan(codec="gzip")
        args = dict(
            plan_id=plan["id"],
            package_id="P000001",
            max_bytes=1024,
            whole=True,
            trial={"codec": "none"},
        )
        report = approved_call(self.app, "sample", args)
        self.assertEqual(report["sampled_files"], 512)
        self.assertEqual([r["codec"] for r in report["results"]], ["gzip", "none"])
        self.assertTrue(report["recommendation"])
        self.file("extra", b"x")
        other = self.plan(codec="gzip")
        request = dict(args, plan_id=other["id"], max_bytes=2048)
        measured = approved_call(self.app, "sample", request)
        self.assertEqual(measured["sampled_files"], 513)
        auto = dict(request, whole=False, planned=True)
        before = self.app.call("preflight_sample", auto)
        self.assertTrue(before["whole"])
        self.assertEqual(before["files"], 513)
        with mock.patch.object(
            sampling, "_trial_room", return_value=before["estimated_working_bytes"] - 1
        ):
            partial = self.app.call("preflight_sample", auto)
            self.assertFalse(partial["whole"])
            self.assertEqual(partial["files"], 1)
            self.assert_problem("SAMPLE_WHOLE", "preflight_sample", request)
            with mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
                self.assert_problem("APPROVAL", "sample", dict(auto, approval=before["approval"]))
        with mock.patch.object(
            sampling, "_trial_room", return_value=before["estimated_working_bytes"]
        ):
            self.assertTrue(self.app.call("preflight_sample", auto)["whole"])

    def test_empty_headers_do_not_spend_payload_slots_or_escape_the_frame_bound(self):
        for n in range(512):
            self.file(str(n), b"ab")
        for n in range(256):
            self.file(f"empty-{n}", b"")
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=1024, planned=True)
        with mock.patch.object(sampling, "regular_source", wraps=sampling.regular_source) as opened:
            info = self.app.call("preflight_sample", args)
            self.assertTrue(info["whole"])
            self.assertEqual(info["read_bytes"], 1024)
            self.assertEqual(opened.call_count, 0)
            report = approved_call(self.app, "sample", args)
            self.assertEqual(opened.call_count, 512)
        self.assertEqual(report["total_files"], 768)
        result = report["results"][0]
        self.assertEqual(result["projection_method"], "complete_tar")
        self.assertLessEqual(result["framed_input_bytes"], 1024 + 2 * 1024**2)
        built = self.build(plan)
        root, _, refs = recovery.inspect(built["path"])
        _, path, _ = recovery.validate_receipt(
            root, next(r for r in refs if r["package_id"] == args["package_id"])
        )
        self.assertEqual(result["forecast_encoded_bytes"], path.stat().st_size)
        self.file("empty-one-more", b"")
        args["plan_id"] = self.plan(codec="gzip")["id"]
        expanded = self.app.call("preflight_sample", args)
        self.assertTrue(expanded["whole"])
        self.assertGreater(expanded["estimated_working_bytes"], info["estimated_working_bytes"])
        with mock.patch.object(
            sampling, "_trial_room", return_value=info["estimated_working_bytes"]
        ):
            fallback = self.app.call("preflight_sample", args)
            self.assertFalse(fallback["whole"])
            self.assertEqual(fallback["files"], 1)
            self.assert_problem(
                "SAMPLE_WHOLE", "preflight_sample", dict(args, planned=False, whole=True)
            )

    def test_trial_claim_covers_framing_and_releases_on_read_failure(self):
        self.file("file", b"ab" * 4096)
        args = dict(plan_id=self.plan(codec="gzip")["id"], package_id="P000001", whole=True)
        ledger = sampling.resources.Capacity()
        with mock.patch.object(sampling.resources, "image_claims", ledger):
            before = self.app.call("preflight_sample", args)
            self.assertEqual(ledger.pending("ram"), 0)

            def fail(*args, **kwargs):
                self.assertEqual(ledger.pending("ram"), before["estimated_working_bytes"])
                raise sampling.Problem("STOP", "interrupted")

            with mock.patch.object(sampling, "regular_source", fail):
                self.assert_problem("STOP", "sample", dict(args, approval=before["approval"]))
            self.assertEqual(ledger.pending("ram"), 0)
            result = approved_call(self.app, "sample", args)
            self.assertTrue(result["whole"])
            self.assertEqual(ledger.pending("ram"), 0)

    def test_nearly_complete_tar_keeps_order_without_charging_for_another_read(self):
        self.file("empty", b"")
        for i in range(16):
            self.file(
                f"line-{i:02}.csv", (f"{i},Melbourne,station,10,30\n".encode() * 2000)[:32768]
            )
        plan = self.plan(codec="gzip", level=6)
        total = 16 * 32768
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=total - 1, planned=True)
        before = self.app.call("preflight_sample", args)
        self.assertFalse(before["whole"])
        self.assertEqual(before["read_bytes"], total - 1)
        with mock.patch.object(
            sampling, "regular_source", wraps=sampling.regular_source
        ) as opens, mock.patch.object(sampling, "_measure", wraps=sampling._measure) as measures:
            trial = approved_call(self.app, "sample", args)
        self.assertEqual((opens.call_count, measures.call_count), (16, 1))
        self.assertEqual(sum(r["bytes"] for r in trial["positions"]), total - 1)
        self.assertEqual(len(trial["positions"]), 16)
        self.assertFalse(trial["whole"])
        (row,) = trial["results"]
        self.assertEqual(row["projection_method"], "sampled_tar")
        self.assertEqual(row["roundtrip_sha256"], trial["sample_sha256"])
        self.assertEqual(row["no_further_savings_bytes"], row["output_bytes"] + 1)
        self.assertIn("Partial", trial["basis"])

        def estimate():
            rows = self.app.call("estimates", dict(plan_id=plan["id"]))["rows"]
            return next(r for r in rows if r["package_id"] == args["package_id"])

        saved = estimate()
        self.assertEqual(saved["forecast_encoded_bytes"], row["forecast_encoded_bytes"])
        self.assertFalse(saved["capacity_guarantee"])
        self.assertLess(saved["sample_fraction"], 1)
        full = approved_call(self.app, "sample", dict(args, max_bytes=total))
        partial = approved_call(
            self.app, "sample", dict(args, trial=dict(codec="zip-deflate", level=5))
        )
        self.assertEqual(partial["results"][0]["projection_method"], "sampled_tar")
        self.assertNotIn("projection_method", partial["results"][1])
        self.source.rename(self.base / "detached")
        self.assertEqual(estimate()["sample_id"], full["id"])

    def test_partial_selection_grows_past_48_files_and_shrinks_under_memory_pressure(self):
        for i in range(128):
            self.file(f"{i:03}.txt", bytes([i]) * 16384)
        plan = self.plan(codec="zip-deflate")
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True, max_bytes=80 * 4096)
        normal = self.app.call("preflight_sample", args)
        self.assertFalse(normal["whole"])
        self.assertEqual((normal["files"], normal["read_bytes"]), (80, args["max_bytes"]))
        room = sampling._trial_bytes(12 * 4096, 12, 12 * 100)
        with mock.patch.object(sampling, "_trial_room", return_value=room):
            reduced = self.app.call("preflight_sample", args)
            self.assertEqual(reduced["files"], 12)
            self.assertLessEqual(reduced["estimated_working_bytes"], room)
            self.assertLess(reduced["read_bytes"], normal["read_bytes"])
            self.assertEqual(reduced, self.app.call("preflight_sample", args))
            with mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
                self.assert_problem("APPROVAL", "sample", dict(args, approval=normal["approval"]))
            result = self.app.call("sample", dict(args, approval=reduced["approval"]))
            self.assertEqual(result["sample_bytes"], reduced["read_bytes"])
            self.assertEqual(result["sampled_files"], reduced["files"])
        with mock.patch.object(sampling, "_trial_room", return_value=1), mock.patch.object(
            sampling, "regular_source", side_effect=AssertionError
        ):
            self.assert_problem("SAMPLE_LIMIT", "preflight_sample", args)
        self.assertEqual(normal, self.app.call("preflight_sample", args))

    def test_high_byte_coverage_does_not_substitute_for_an_unsampled_member(self):
        for i in range(49):
            self.file(f"{i}.txt", b"z" * 4096)
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True, max_bytes=48 * 4096)
        trial = approved_call(self.app, "sample", args)
        self.assertEqual(trial["sampled_files"], 48)
        self.assertGreater(trial["sample_bytes"] / trial["logical_bytes"], 0.97)
        self.assertNotIn("projection_method", trial["results"][0])

    def test_partial_record_cannot_be_promoted_to_complete(self):
        self.file("a.bin", b"z" * 100000)
        self.file("b.txt", b"x" * 5000)
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", planned=True)
        trial = approved_call(self.app, "sample", dict(args, max_bytes=104999))
        self.assertEqual(trial["results"][0]["projection_method"], "sampled_tar")
        with Store(self.workspace) as store:
            report = json.loads(
                store.one("SELECT report FROM measurements WHERE id=?", (trial["id"],))["report"]
            )
            report["results"][0]["projection_method"] = "complete_tar"
            store.db.execute(
                "UPDATE measurements SET report=? WHERE id=?",
                (canonical(report).decode(), trial["id"]),
            )
            store.commit()
        self.assert_problem("MEASUREMENT", "estimates", dict(plan_id=plan["id"]))

    def test_partial_sample_does_not_claim_complete_replay(self):
        self.file("doc", b"x" * 3000)
        self.file("other.log", b"log" * 3000)
        plan = self.plan(codec="gzip")
        args = dict(plan_id=plan["id"], package_id="P000001", max_bytes=1024)
        result = approved_call(self.app, "sample", args)
        self.assertLess(result["sample_bytes"], result["logical_bytes"])
        self.assertFalse(any("projection_method" in row for row in result["results"]))

    def test_best_evidence_survives_later_smaller_and_unrelated_experiments(self):
        self.file("note.txt", b"document" * 4096)
        plan = self.plan(codec="gzip", level=7)
        args = dict(plan_id=plan["id"], package_id="P000001")
        full = approved_call(
            self.app, "sample", dict(args, whole=True, trial=dict(codec="gzip", level=8))
        )
        larger = approved_call(
            self.app, "sample", dict(args, max_bytes=4096, trial=dict(codec="gzip", level=9))
        )
        for _ in range(9):
            approved_call(
                self.app, "sample", dict(args, max_bytes=1024, trial=dict(codec="gzip", level=9))
            )
        self.source.rename(self.base / "unplugged")
        for level, expected in [(7, full), (8, full), (9, larger)]:
            with self.subTest(level=level):
                revised = approved_call(
                    self.app,
                    "revise",
                    dict(plan_id=plan["id"], codec_changes={"P000001": dict(level=level)}),
                )
                with mock.patch.object(sampling, "regular_source", side_effect=AssertionError):
                    rows = self.app.call("estimates", {"plan_id": revised["id"]})["rows"]
                item = next(row for row in rows if row["package_id"] == "P000001")
                self.assertEqual(item["sample_id"], expected["id"])
                self.assertEqual(item["sample_logical_bytes"], expected["sample_bytes"])
        self.assertTrue(larger["positions"] and larger["content_signatures"])
        with Store(self.workspace) as store:
            saved = store.one("SELECT report FROM measurements WHERE id=?", (larger["id"],))[
                "report"
            ]
            self.assertNotIn("note.txt", saved)
            self.assertLess(len(saved), len(canonical(larger)))
            # A workspace made before evidence ranking has only the older report keys.
            old = dict(
                full,
                id=full["id"].split("-W", 1)[0] + "-2026-01-01T00:00:00.000+00:00-1234",
            )
            store.db.execute(
                "UPDATE measurements SET id=?,report=? WHERE id=?",
                (old["id"], canonical(old).decode(), full["id"]),
            )
            store.commit()
        rows = self.app.call("estimates", {"plan_id": plan["id"]})["rows"]
        self.assertEqual(
            next(row for row in rows if row["package_id"] == "P000001")["sample_id"], old["id"]
        )

    def test_rejects_an_inconsistent_saved_forecast(self):
        self.file("x.csv", b"foo" * 300)
        plan = self.plan(codec="gzip")
        result = approved_call(self.app, "sample", dict(plan_id=plan["id"], package_id="P000001"))
        with Store(self.workspace) as store:
            saved = json.loads(
                store.one("SELECT report FROM measurements WHERE id=?", (result["id"],))["report"]
            )
            next(row for row in saved["results"] if row["planned"])["forecast_encoded_bytes"] += 1
            store.db.execute(
                "UPDATE measurements SET report=? WHERE id=?",
                (canonical(saved).decode(), result["id"]),
            )
            store.commit()
        self.assert_problem("MEASUREMENT", "estimates", dict(plan_id=plan["id"]))
