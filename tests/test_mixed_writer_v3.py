"""A retained mixed generation must survive loss of the entire working host."""

import inspect
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest import mock

import test_recovery_v2 as legacy
from approval_helpers import approved_arguments, approved_call, reviewed_restore
from test_core import Fixture
from archivist import preservation, recovery


class MixedWriterTests(Fixture):
    def data(self, plan):
        return {
            p["anchor"]: p
            for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if p["kind"] == "data"
        }

    def test_decoder_checks_are_local_to_the_current_review(self):
        zstd = {"package_id": "P000003", "codec": "zstd"}
        with mock.patch.object(recovery.shutil, "which", return_value="/tools/zstd") as which:
            checked = set()
            recovery.require_decoder(zstd, checked)
            recovery.require_decoder(zstd, checked)
            which.assert_called_once_with("zstd")
            which.return_value = None
            with self.assertRaisesRegex(recovery.RecoveryError, "P000003.*zstd"):
                recovery.require_decoder(zstd, set())

        with mock.patch.dict(sys.modules, {"lzma": None}):
            lzma = {"package_id": "P000004", "codec": "7z-lzma2"}
            checked = set()
            recovery.require_decoder(dict(lzma, logical_bytes=0), checked)
            with self.assertRaisesRegex(recovery.RecoveryError, "P000004.*7z-lzma2"):
                recovery.require_decoder(dict(lzma, logical_bytes=1), checked)

    def test_absent_decoder_names_its_package_before_output_and_leaves_siblings_readable(self):
        self.file("Ready/a", b"ready without xz")
        self.file("Later/b", b"retrieve with xz")
        initial = self.plan()
        packages = self.data(initial)
        blocked = packages["Later"]["id"]
        ready = packages["Ready"]["id"]
        plan = approved_call(
            self.app,
            "revise",
            {"plan_id": initial["id"], "codec_changes": {blocked: {"codec": "xz", "level": 3}}},
        )
        root = Path(self.build(plan)["path"])
        output = self.base / "fresh"
        args = {"bundle": str(root), "output": str(output)}
        collection = {"bundles": [str(root)], "output": str(output)}
        self.source.rename(self.base / "offline-source")
        with recovery.scratch_scope(self.standalone_scratch()), mock.patch.dict(
            sys.modules, {"lzma": None}
        ):
            for action, options in (
                ("preflight_restore", args),
                ("preflight_collection_restore", collection),
            ):
                with self.subTest(action=action), self.assertRaisesRegex(
                    recovery.RecoveryError, blocked + ".*xz"
                ):
                    self.app.call(action, options)
                self.app.call(action, {**options, "packages": [ready]})
                self.assertFalse(output.exists())
            self.workspace.rename(self.base / "offline-workspace")
            with self.assertRaisesRegex(recovery.RecoveryError, blocked + ".*xz"):
                reviewed_restore(root, output)
            self.assertFalse(output.exists())
            self.assertFalse(list(self.base.glob(".fresh.partial-*")))
            result = reviewed_restore(root, output, packages=[ready])
        self.assertEqual(result["selected_package_ids"], [ready])
        self.assertEqual(
            [p.read_bytes() for p in output.rglob("*") if p.is_file()], [b"ready without xz"]
        )
        with recovery.scratch_scope(self.standalone_scratch()):
            self.assertEqual(recovery.run(root)["state"], "CONTENTS_VERIFIED")

    def test_reprice_move_extend_compare_interrupt_and_restore_away_from_originals(self):
        self.file("Images/a.bin", os.urandom(19041))
        self.file("Text/notes.txt", b"repeat me " * 6000)
        self.file("More/zero", b"")
        self.file("More/café.txt", b"unicode")
        (self.source / "Empty").mkdir()
        expected = {
            p.relative_to(self.source).as_posix(): p.read_bytes() if p.is_file() else None
            for p in self.source.rglob("*")
        }
        initial = self.plan(self.scan(hash_files=True)["snapshot_id"])
        packages = self.data(initial)
        src, dst = packages["More"]["id"], packages["Text"]["id"]
        member = self.app.call("members", {"plan_id": initial["id"], "package_id": src})["rows"][0]
        image = packages["Images"]["id"]
        plan = approved_call(
            self.app,
            "revise",
            {
                "plan_id": initial["id"],
                "codec_changes": {
                    image: {"codec": "zip-store"},
                    dst: {"codec": "zip-deflate", "level": 9},
                },
                "move": {"node_ids": [member["id"]], "target": dst},
            },
        )
        self.assertTrue(plan["counts"]["exact_once"])
        self.assertEqual(self.data(initial), packages)
        self.assertEqual(self.build(plan, packages=[image])["state"], "PARTIAL_PLAN")
        result = self.build(plan)
        self.assertEqual(result["state"], "COMPLETE")
        stage = Path(result["path"])
        index = recovery.validate_kit(stage)["index"]
        self.assertIn(
            "python RESTORE.py . --scratch", (stage / "README.txt").read_text(encoding="utf-8")
        )
        self.assertIn(
            "python RESTORE.py . --scratch", (stage / "ARCHIVE.html").read_text(encoding="utf-8")
        )
        ns = index["sources"][0]["namespace"]
        codecs = []
        for ref in index["packages"]:
            receipt, artifact, _ = recovery.validate_receipt(stage, ref)
            codecs.append(receipt["codec"])
            if artifact.suffix == ".zip":
                self.assertNotIn("tar_bytes", receipt)
                with zipfile.ZipFile(artifact) as z:
                    self.assertIsNone(z.testzip())
                    for filename in z.namelist():
                        self.assertEqual(z.read(filename), expected[filename[len(ns) + 1 :]])
                if shutil.which("unzip"):
                    subprocess.run(
                        ["unzip", "-tqq", str(artifact)],
                        check=True,
                        capture_output=True,
                        timeout=30,
                    )
        self.assertCountEqual(codecs, ["none", "none", "zip-deflate", "zip-store"])
        self.assertEqual(
            approved_call(self.app, "compare_source", {"build_id": result["build_id"]})["state"],
            "SOURCE_MATCH",
        )
        self.source.rename(self.base / "offline-source")
        args = approved_arguments(self.app, "copy", legacy.RecoveryV2Tests.copy_args(self, stage))
        original = recovery.publish_new

        def interrupted(source, target):
            original(source, target)
            if Path(target).name.startswith("replica-"):
                raise OSError("Interrupted after publication")

        with mock.patch.object(recovery, "publish_new", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "Interrupted after publication"):
                self.app.call("copy", args)
        self.assertEqual(self.app.call("status")["counts"]["replicas"], 0)
        copied = self.app.call("copy", args)
        self.assertTrue(copied["catalogue_reconciled"] and copied["reused"])
        replica = Path(copied["path"])
        stage.rename(self.base / "offline-stage")
        self.workspace.rename(self.base / "offline-control")
        target = self.base / "restored"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(replica / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(replica),
                "--to",
                str(target),
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        root = target / ns
        self.assertEqual(
            {
                p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
                for p in root.rglob("*")
            },
            expected,
        )

    def test_manifest_closes_on_cancel_even_with_a_retained_traceback(self):
        self.file("A/sample", b"actual payload")
        original = recovery.manifest_rows

        def stop(phase, done, total, path):
            if phase == "Decode verify" and done:
                raise recovery.RecoveryError("Stopped during member read")

        for codec in ("none", "zip-store", "zip-deflate", "7z-copy", "7z-lzma2"):
            plan = self.plan(codec=codec)
            result = self.build(plan, output=str(self.base / codec))
            root = Path(result["path"])
            ref = next(
                ref
                for ref in recovery.validate_kit(root)["index"]["packages"]
                if recovery.validate_receipt(root, ref)[0]["logical_bytes"]
            )
            readers = []

            def keep(path):
                readers.append(original(path))
                return readers[-1]

            try:
                with self.subTest(codec=codec), mock.patch.object(
                    recovery, "manifest_rows", side_effect=keep
                ):
                    try:
                        recovery.verify_package(root, ref, progress=stop)
                    except recovery.RecoveryError as exc:
                        self.assertIn("Stopped during member read", str(exc))
                        self.assertTrue(readers)
                        for reader in readers:
                            self.assertEqual(inspect.getgeneratorstate(reader), inspect.GEN_CLOSED)
                    else:
                        self.fail("Cancellation was ignored")
            finally:
                for reader in readers:
                    reader.close()

    def test_reader_cleanup_preserves_primary_error_and_reports_sole_failure(self):
        reader = mock.Mock()
        reader.close.side_effect = OSError("secondary failure")
        with self.assertRaisesRegex(recovery.RecoveryError, "cancelled"), recovery._reader_scope(
            reader
        ):
            raise recovery.RecoveryError("cancelled")
        reader.close.assert_called_once()
        with self.assertRaisesRegex(OSError, "secondary failure"), recovery._reader_scope(reader):
            pass
        self.assertEqual(reader.close.call_count, 2)

    def test_zip_metadata_refusal_precedes_host_capability_probe(self):
        self.file("data")
        plan = self.plan(codec="zip-store")
        with mock.patch.object(preservation, "os") as host:
            host.name = "nt"
            self.assert_problem(
                "ZIP_PROFILE",
                "preflight_build",
                {
                    "plan_id": plan["id"],
                    "output": str(self.base / "stage"),
                    "preservation": recovery.XATTR_PROFILE,
                },
            )
        self.assertFalse((self.base / "stage").exists())

    def test_split_limit_before_read_and_reject_oversized_merge(self):
        for i in range(5):
            self.file(str(i), b"")
        with mock.patch.object(recovery, "MAX_ZIP_MEMBERS", 3):
            plan = self.plan(codec="zip-store")
            packages = [
                p
                for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
                if p["kind"] == "data"
            ]
            self.assertEqual(sorted(p["file_count"] for p in packages), [2, 3])
            self.assert_approved_problem(
                "ZIP_LIMIT", "revise", {"plan_id": plan["id"], "merge": [p["id"] for p in packages]}
            )
            self.assertEqual(self.build(plan)["state"], "COMPLETE")

    def test_refuse_central_limit_bad_level_and_native_capture_before_publication(self):
        self.file("large-name.txt")
        sid = self.scan()["snapshot_id"]
        with mock.patch.object(recovery, "MAX_ZIP_CENTRAL", 30):
            self.assert_approved_problem(
                "ZIP_LIMIT", "plan", {"snapshots": [sid], "policy": {"codec": "zip-store"}}
            )
        self.assert_approved_problem(
            "CODEC_LEVEL",
            "plan",
            {"snapshots": [sid], "policy": {"codec": "zip-deflate", "level": 10}},
        )
        plan = self.plan(sid, codec="zip-deflate")
        self.assert_problem(
            "ZIP_PROFILE",
            "preflight_build",
            {
                "plan_id": plan["id"],
                "output": str(self.base / "build"),
                "preservation": recovery.XATTR_PROFILE,
            },
        )
        self.assertFalse((self.base / "build").exists())
