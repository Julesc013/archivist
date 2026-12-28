"""Complete portable handoff must preserve scope and fresh local write authority."""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

from archivist import handoff, source_media_native, source_media, cli, workspace_access
from archivist.application import Application
from archivist.util import Problem, canonical, root_identity
from approval_helpers import approved_call, reviewed_app
from test_core import Fixture, ROOT
from scripts import project_replay


class HandoffTests(Fixture):
    def export(self, plan, **options):
        path = self.base / "plan.handoff.jsonl"
        result = approved_call(
            self.app, "handoff_export", {"plan_id": plan["id"], "output": str(path), **options}
        )
        return path, result

    def bindings(self, report, root=None, protection=None):
        return {
            "format": handoff.BINDINGS,
            "sources": [
                {"snapshot_id": item["snapshot_id"], "root": str(root or self.source)}
                for item in report["header"]["sources"]
            ],
            "protection": protection or [],
        }

    def test_project_replay_covers_each_member_even_with_an_unchanged_control_header(self):
        for i in range(4):
            self.file("path/%s.bin" % i, bytes([i]) * 64)
        (self.source / "empty").mkdir()
        plan = self.plan(self.scan(hash_files=True)["snapshot_id"])
        path, report = self.export(plan)
        data = path.read_bytes().splitlines(keepends=True)
        header = dict(report["header"], producer_host="darwin", producer_version="3.0.0-beta.1")

        def expected(lines):
            return hashlib.sha256(canonical(header) + b"\n" + b"".join(lines[1:-1])).hexdigest()

        producer = {
            "host": header["producer_host"],
            "product_version": header["producer_version"],
            "handoff_sha256": expected(data),
            "counts": report["counts"],
        }
        self.assertEqual(
            project_replay.membership_digest(path, report, producer), producer["handoff_sha256"]
        )
        member = json.loads(data[-2])
        self.assertEqual(member["record"], "member")
        member["path"] += "-changed"
        data[-2] = canonical(member) + b"\n"
        producer["handoff_sha256"] = expected(data)
        with self.assertRaisesRegex(Problem, "complete membership"):
            project_replay.membership_digest(path, report, producer)

    def test_multpage_complete_membership_and_changed_attachment_reconciliation(self):
        for i in range(115):
            self.file("directory-%03d/data.bin" % i, bytes([i]) * 5000)
        (self.source / "empty").mkdir()
        plan = self.plan(
            self.scan(hash_files=True)["snapshot_id"], target=16400, maximum=20000, keep_whole=16400
        )
        path, exported = self.export(plan, criteria={"query": "directory-001"})
        self.assertGreater(exported["counts"]["packages"], 100)
        self.assertEqual(exported["counts"]["files"], 115)
        self.assertEqual(exported["counts"]["directories"], 117)
        self.assertFalse(exported["contains_payload"])
        self.assertFalse(exported["execution_approved"])
        self.assertEqual(handoff.inspect(path)["sha256"], exported["sha256"])
        new = self.base / "new-control"
        app = reviewed_app(new)
        result = approved_call(
            app,
            "handoff_bind",
            {
                "input": str(path),
                "bindings": self.bindings(exported),
                "expected_digest": exported["sha256"],
            },
        )
        self.assertEqual(result["state"], "RECONCILED")
        self.assertNotEqual(result["plan_id"], plan["id"])
        self.assertEqual(
            result["selection"]["package_count"], exported["counts"]["selected_packages"]
        )
        bound = app.call("packages", {"plan_id": result["plan_id"], "limit": 10})
        self.assertEqual(bound["total"], exported["counts"]["packages"])
        self.assertEqual(result["differences"], {"metadata": 0, "unhashed": 0})

    def test_cli_bind_creates_local_ready_intent_and_independent_restore(self):
        self.file("tree/hello.txt", b"new host handoff")
        (self.source / "empty").mkdir()
        scan = self.scan(hash_files=True)
        plan = self.plan(scan["snapshot_id"])
        path, report = self.export(plan)
        new_root = self.base / "mapped-root"
        shutil.copytree(self.source, new_root)
        binding_path = self.base / "bindings.json"
        binding_path.write_bytes(canonical(self.bindings(report, new_root)))
        new = self.base / "receiving"
        bundle = self.base / "stage"
        intent = self.base / "local-build.intent.json"

        def run(*args):
            return subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "archivist.py"),
                    "--json",
                    "--quiet",
                    "--yes",
                    *map(str, args),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )

        proc = run("--workspace", new, "handoff", "inspect", path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(new.exists())
        proc = run(
            "--workspace",
            new,
            "handoff",
            "bind",
            path,
            "--bindings",
            binding_path,
            "--expected-digest",
            report["sha256"],
            "--staging",
            bundle,
            "--output",
            intent,
            "--accept-metadata-differences",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["state"], "RECONCILED")
        self.assertTrue(intent.is_file())
        self.assertFalse(bundle.exists())
        proc = run("invoke", "--intent-file", intent)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        output = self.base / "recovered"
        scratch = self.base / "independent-scratch"
        scratch.mkdir()
        proc = subprocess.run(
            [
                sys.executable,
                str(bundle / "RESTORE.py"),
                str(bundle),
                "--to",
                str(output),
                "--scratch",
                str(scratch),
                "--yes",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        namespace = report["header"]["sources"][0]["namespace"]
        self.assertEqual((output / namespace / "tree/hello.txt").read_bytes(), b"new host handoff")
        self.assertTrue((output / namespace / "empty").is_dir())

    def test_modified_source_blocks_new_plan(self):
        self.file("file", b"first")
        path, report = self.export(self.plan(self.scan(hash_files=True)["snapshot_id"]))
        self.file("file", b"other")
        app = reviewed_app(self.base / "new-control")
        args = {
            "input": str(path),
            "bindings": self.bindings(report),
            "expected_digest": report["sha256"],
        }
        with self.assertRaises(Problem) as caught:
            approved_call(app, "handoff_bind", args)
        self.assertEqual(caught.exception.code, "HANDOFF_CONTENT_CHANGED")
        self.assertEqual(app.call("plans"), [])
        self.assertEqual(len(app.call("scans")), 1)

    def test_same_count_renamed_membership_refuses_without_publishing_plan(self):
        original = self.file("original", b"same contents")
        path, report = self.export(self.plan(self.scan(hash_files=True)["snapshot_id"]))
        original.rename(self.source / "renamed")
        app = reviewed_app(self.base / "receiver")
        args = {
            "input": str(path),
            "bindings": self.bindings(report),
            "expected_digest": report["sha256"],
            "accept_metadata_differences": True,
        }
        with self.assertRaises(Problem) as caught:
            approved_call(app, "handoff_bind", args)
        self.assertEqual(caught.exception.code, "HANDOFF_CHANGED")
        self.assertEqual(app.call("plans"), [])
        self.assertEqual(len(app.call("scans")), 1)

    def test_unavailable_root_and_wrong_digest_refuse_before_workspace(self):
        self.file("file")
        path, report = self.export(self.plan(self.scan(hash_files=True)["snapshot_id"]))
        target = self.base / "must-not-bootstrap"
        for bindings, expected, code in (
            (self.bindings(report, self.base / "offline"), report["sha256"], "MISSING_PATH"),
            (self.bindings(report), "a" * 64, "HANDOFF_FORMAT"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(Problem) as caught:
                    handoff.prepare_bind(path, bindings, target, expected_digest=expected)
                self.assertEqual(caught.exception.code, code)
                self.assertFalse(target.exists())

    def test_unhashed_acceptance_does_not_allow_changed_recorded_timestamp(self):
        original = self.file("unhashed", b"ordinary logical file")
        path, report = self.export(self.plan(self.scan(hash_files=False)["snapshot_id"]))
        app = reviewed_app(self.base / "receiving-unhashed")
        args = {
            "input": str(path),
            "bindings": self.bindings(report),
            "expected_digest": report["sha256"],
        }
        with self.assertRaises(Problem) as caught:
            approved_call(app, "handoff_bind", args)
        self.assertEqual(caught.exception.code, "HANDOFF_UNHASHED")
        self.assertEqual(app.call("plans"), [])
        result = approved_call(app, "handoff_bind", {**args, "accept_unhashed": True})
        self.assertEqual(result["differences"]["unhashed"], 1)
        modified = original.stat()
        os.utime(original, ns=(modified.st_atime_ns, modified.st_mtime_ns + 5_000_000_000))
        previous = {row["id"] for row in app.call("plans")}
        with self.assertRaises(Problem) as caught:
            approved_call(
                app,
                "handoff_bind",
                {
                    **args,
                    "accept_unhashed": True,
                    "accept_metadata_differences": True,
                },
            )
        self.assertEqual(caught.exception.code, "HANDOFF_UNHASHED")
        self.assertEqual({row["id"] for row in app.call("plans")}, previous)

    def test_hashed_metadata_difference_requires_separate_acceptance(self):
        original = self.file("hashed", b"same recorded bytes")
        path, report = self.export(self.plan(self.scan(hash_files=True)["snapshot_id"]))
        modified = original.stat()
        os.utime(original, ns=(modified.st_atime_ns, modified.st_mtime_ns + 5_000_000_000))
        app = reviewed_app(self.base / "receiving-metadata")
        args = {
            "input": str(path),
            "bindings": self.bindings(report),
            "expected_digest": report["sha256"],
        }
        with self.assertRaises(Problem) as caught:
            approved_call(app, "handoff_bind", args)
        self.assertEqual(caught.exception.code, "HANDOFF_METADATA")
        self.assertEqual(app.call("plans"), [])
        result = approved_call(app, "handoff_bind", {**args, "accept_metadata_differences": True})
        self.assertGreater(result["differences"]["metadata"], 0)
        self.assertEqual(result["differences"]["unhashed"], 0)
        self.assertFalse(result["execution_approved"])

    def test_incomplete_stream_refuses_before_workspace_bootstrap(self):
        self.file("file")
        path, report = self.export(self.plan())
        path.write_bytes(path.read_bytes().rsplit(b"\n", 2)[0] + b"\n")
        binding = self.base / "bindings.json"
        binding.write_bytes(canonical(self.bindings(report)))
        target = self.base / "must-stay-absent"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(Problem):
                cli.execute(
                    [
                        "--workspace",
                        str(target),
                        "--yes",
                        "handoff",
                        "bind",
                        str(path),
                        "--bindings",
                        str(binding),
                        "--expected-digest",
                        report["sha256"],
                    ]
                )
        self.assertFalse(target.exists())

    def test_protected_handoff_requires_current_separation_before_bootstrap(self):
        self.file("original")
        original = self.source

        def observe(path, *, device=False):
            path = Path(path)
            existing = path
            while not existing.exists():
                existing = existing.parent
            domain = "source" if original in (path, *path.parents) else "control"
            return {
                "platform": "model-host",
                "volume": domain,
                "backing": ["model:" + domain],
                "pool": None,
                "driver": "model",
                "kind": "filesystem",
                "node": root_identity(existing),
            }

        with mock.patch.object(source_media_native, "observe", side_effect=observe):
            policy = self.app.call("source_media")
            approved_call(
                self.app,
                "source_media_update",
                {"roots": [str(original)], "expected_revision": policy["revision"]},
            )
            path, report = self.export(self.plan(self.scan(hash_files=True)["snapshot_id"]))
            args = self.bindings(
                report, protection=[{"original_root": str(original), "root": str(original)}]
            )
            target = original / "must-stay-absent"
            with self.assertRaises(Problem) as caught:
                handoff.prepare_bind(path, args, target, expected_digest=report["sha256"])
            self.assertEqual(caught.exception.code, "HANDOFF_PROTECTION")
            self.assertFalse(target.exists())
            other = self.base / "receiver"
            _, _, roots = handoff.prepare_bind(path, args, other, expected_digest=report["sha256"])
            review = Application.review_workspace(other, protected_sources=roots)
            # Demonstrate protection exists before initialization starts,
            # including failure before the first database write.
            with mock.patch.object(
                Application, "_initialize", side_effect=RuntimeError("interrupted")
            ):
                with self.assertRaises(RuntimeError):
                    Application(
                        other, workspace_approval=review["approval"], protected_sources=roots
                    )
            self.assertFalse((other / "workspace.sqlite").exists())
            self.assertEqual(source_media.read(other)["assignments"][0]["root"], str(original))
            workspace_access.revoke(other)
