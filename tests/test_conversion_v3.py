"""Archive-to-archive conversion uses accepted evidence and the ordinary writer."""

import hashlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from approval_helpers import approved_call
from test_core import Fixture
from archivist import artifacts, recovery
from archivist.util import hash_file, Problem


class Conversion(Fixture):
    def seed(self, hashed=False):
        self.files = {
            "Docs/日本語.txt": b"paper" * 230000,
            "Docs/empty": b"",
            "Media/opaque": hashlib.shake_256(b"film").digest(140030),
            "Box/old": b"1" * 1200,
            "Copy/note": b"preserve",
        }
        for name, content in self.files.items():
            self.file(name, content)
        (self.source / "Empty").mkdir()
        self.initial = self.plan(self.scan(hash_files=hashed)["snapshot_id"])
        self.ids = {
            p["anchor"]: p["id"]
            for p in self.app.call("packages", {"plan_id": self.initial["id"]})["packages"]
            if p["kind"] == "data"
        }
        self.mixed = self.revise(self.initial, ["7z-lzma2", "7z-copy", "zip-deflate", "gzip"])
        self.parent = Path(self.build(self.mixed)["path"])
        self.child = self.revise(self.mixed, ["zip-deflate", "gzip", "7z-lzma2", "7z-copy"])
        self.output = self.base / "repacked"
        self.args = dict(
            plan_id=self.child["id"], output=str(self.output), from_archive=str(self.parent)
        )

    def revise(self, plan, codecs):
        changes = {
            self.ids[anchor]: dict(codec=codec)
            for anchor, codec in zip(("Docs", "Media", "Box", "Copy"), codecs)
        }
        return approved_call(self.app, "revise", dict(plan_id=plan["id"], codec_changes=changes))

    def test_conversion_alone_restores_all_content(self):
        self.seed()
        before = {p: hash_file(p) for p in self.parent.rglob("*") if p.is_file()}
        self.source.rename(self.base / "offline")
        with patch.object(artifacts, "regular_source", side_effect=AssertionError), patch.object(
            artifacts, "directory_stat", side_effect=AssertionError
        ):
            review = self.app.call("preflight_build", self.args)
            self.assertEqual(review["conversion"]["original_payload_passes"], 0)
            result = self.app.call("build", dict(self.args, approval=review["approval"]))
            self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(before, {p: hash_file(p) for p in self.parent.rglob("*") if p.is_file()})
        index = recovery.validate_kit(self.output)["index"]
        parent = recovery.validate_kit(self.parent)
        self.assertEqual(index["converted_from"]["catalogue_sha256"], parent["catalogue_sha256"])
        for ref in index["packages"]:
            receipt, _, _ = recovery.validate_receipt(self.output, ref)
            prior = next(
                x for x in parent["index"]["packages"] if x["package_id"] == ref["package_id"]
            )
            for k in ("artifact_sha256", "receipt_sha256"):
                self.assertEqual(receipt["converted_from"][k], prior[k])
            self.assertNotIn("path", receipt["converted_from"])
        self.parent.rename(self.base / "detached")
        self.workspace.rename(self.base / "gone")
        saved = self.base / "restored"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(self.output / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(self.output),
                "--to",
                str(saved),
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        root = saved / index["sources"][0]["namespace"]
        self.assertTrue((root / "Empty").is_dir())
        self.assertEqual(
            {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*")
                if p.is_file()
            },
            self.files,
        )

    def test_wrong_snapshot_different_membership_unknown_set_and_overlapping_outputs(self):
        from archivist.store import Store

        self.seed()
        for output in (self.parent, self.parent / "new"):
            self.assert_problem(
                "CONVERSION_OVERLAP", "preflight_build", dict(self.args, output=str(output))
            )
        self.assert_problem(
            "OUTPUT_OVERLAP", "preflight_build", dict(self.args, output=str(self.base))
        )
        with Store(self.workspace) as store:
            node = store.one("SELECT id FROM nodes WHERE name='empty'")["id"]
        moved = approved_call(
            self.app,
            "revise",
            dict(plan_id=self.child["id"], move={"node_ids": [node], "target": self.ids["Copy"]}),
        )
        self.assert_problem(
            "CONVERSION_MEMBERSHIP", "preflight_build", dict(self.args, plan_id=moved["id"])
        )
        new = self.plan()
        self.assert_problem(
            "CONVERSION_SOURCE", "preflight_build", dict(self.args, plan_id=new["id"])
        )
        with patch("archivist.build_history.latest", return_value=None):
            self.assert_problem("CONVERSION_HISTORY", "preflight_build", self.args)
        self.assertFalse(self.output.exists())

    def test_input_bytes_must_still_match_at_execution(self):
        self.seed()
        review = self.app.call("preflight_build", self.args)
        first = review["packages"][0]
        ref = next(
            r
            for r in recovery.validate_kit(self.parent)["index"]["packages"]
            if r["package_id"] == first
        )
        _, artifact, _ = recovery.validate_receipt(self.parent, ref)
        data = artifact.read_bytes()
        artifact.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaisesRegex((Problem, recovery.RecoveryError), "Archive checksum"):
            self.app.call("build", dict(self.args, approval=review["approval"]))
        self.assertFalse((self.output / "ARCHIVE.json").exists())
        self.assertFalse(list(self.output.rglob("receipt.json")))

    def test_partial_publish_then_interrupt_reverify_and_resume_from_same_archive(self):
        self.seed(hashed=True)
        args = dict(self.args, packages=[self.ids["Docs"]])
        result = approved_call(self.app, "build", args)
        self.assertEqual(result["state"], "PARTIAL_PLAN")
        earlier = recovery.validate_kit(self.output)["index"]["packages"]
        resume = self.app.call("build_resume", {"build_id": result["build_id"]})
        self.assertEqual(resume["from_archive"], str(self.parent))
        self.assert_problem(
            "CONVERSION_RESUME",
            "preflight_build",
            dict(plan_id=self.child["id"], output=str(self.output)),
        )
        self.source.rename(self.base / "unplugged")
        with patch.object(artifacts, "publish_bundle", side_effect=Problem("STOP", "interrupted")):
            self.assert_approved_problem(
                "STOP", "build", dict(self.args, packages=[self.ids["Media"]])
            )
        self.assertEqual(earlier, recovery.validate_kit(self.output)["index"]["packages"])
        completed = approved_call(self.app, "build", self.args)
        self.assertEqual(completed["state"], "COMPLETE")
        refs = recovery.validate_kit(self.output)["index"]["packages"]
        for item in earlier:
            self.assertIn(item, refs)

    def test_cli_and_replay_preserve_input_when_originals_are_offline(self):
        from archivist import jobs

        self.seed()
        self.source.rename(self.base / "offline")
        operation = self.app.describe_operation("build", self.args)
        self.assertTrue(operation["command"]["copyable"], operation["blockers"])
        self.assertEqual(operation["arguments"]["from_archive"], str(self.parent))
        self.assertIn(str(self.parent), operation["command"]["alternatives"]["posix"]["argv"][-1])
        queued = dict(self.args, from_archive="relative-input")
        jobs._freeze_paths("build", queued)
        self.assertEqual(queued["from_archive"], str(Path.cwd() / "relative-input"))
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "build",
                self.child["id"],
                "--output",
                str(self.output),
                "--from-archive",
                str(self.parent),
                "--yes",
            ],
            cwd=self.base,
            timeout=60,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-1400:] + proc.stdout[-500:])
        self.assertEqual(recovery.validate_kit(self.output)["index"]["scope"], "COMPLETE_PLAN")
