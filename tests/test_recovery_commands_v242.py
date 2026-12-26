"""Emitted recovery arguments exercise real new and frozen historical readers."""

from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
from unittest import mock

from test_core import Fixture
from archivist import recovery, recovery_commands, review
from archivist.store import Store
from archivist.util import canonical, hash_file, json_read


class RecoveryCommandTests(Fixture):
    def report(self, plan, bundle):
        with Store(self.workspace) as store:
            return review.plan_review(store, plan["id"], bundle=str(bundle))

    def exercise(self, commands, bundle, *, current):
        self.assertTrue(commands["available"])
        self.assertFalse(commands["runnable"])
        self.assertEqual("--scratch" in commands["verify_argv"], current)
        self.assertNotIn("--yes", commands["verify_argv"])
        scratch = self.standalone_scratch()
        output = self.base / "independent-output"
        substitutions = {
            "EXISTING_SCRATCH_DIRECTORY": str(scratch),
            "NEW_DIRECTORY": str(output),
        }
        # The harness explicitly chooses disposable scratch for the old helper
        # and approves current-reader invocations. Generated guidance grants none.
        env = dict(os.environ, TMPDIR=str(scratch), TEMP=str(scratch), TMP=str(scratch))
        for key, state in (
            ("verify_argv", "CONTENTS_VERIFIED"),
            ("restore_argv", "RESTORED_VERIFIED"),
        ):
            argv = [substitutions.get(arg, arg) for arg in commands[key][1:]]
            result = subprocess.run(
                [sys.executable, "-I", "-S"] + argv + (["--yes"] if current else []),
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["state"], state)
        namespace = json_read(bundle / "ARCHIVE.json")["sources"][0]["namespace"]
        self.assertEqual((output / namespace / "payload.txt").read_bytes(), b"preserved payload")

    def test_current_review_commands_verify_and_restore_without_originals(self):
        self.file("payload.txt", b"preserved payload")
        plan = self.plan()
        bundle = Path(self.build(plan)["path"])
        report = self.report(plan, bundle)
        self.source.rename(self.base / "offline-original")
        self.exercise(report["recovery_commands"], bundle, current=True)

    def reseal_fixture(self, bundle):
        names = [
            line.split("  ", 1)[1] for line in (bundle / "SHA256SUMS").read_text().splitlines()
        ]
        (bundle / "SHA256SUMS").write_text(
            "".join(hash_file(bundle / name) + "  " + name + "\n" for name in names)
        )

    def test_frozen_240_reader_keeps_original_interface_and_bytes(self):
        self.file("payload.txt", b"preserved payload")
        plan = self.plan()
        bundle = Path(self.build(plan)["path"])
        frozen = (Path(__file__).parent / "fixtures/readers/RESTORE-v2.4.0.py.txt").read_bytes()
        self.assertEqual(
            hashlib.sha256(frozen).hexdigest(),
            "4117e4903c1641ef0a182289295f37d356ff583c92dc8f487e537883699c5a07",
        )
        (bundle / "RESTORE.py").write_bytes(frozen)
        index = json_read(bundle / "ARCHIVE.json")
        index["helper_capabilities"].remove(recovery.WRITE_APPROVAL_CAPABILITY)
        (bundle / "ARCHIVE.json").write_bytes(canonical(index) + b"\n")
        self.reseal_fixture(bundle)
        self.exercise(self.report(plan, bundle)["recovery_commands"], bundle, current=False)
        self.assertEqual((bundle / "RESTORE.py").read_bytes(), frozen)

    def test_additional_promises_do_not_hide_a_known_reader_or_grant_new_features(self):
        extra = [f"optional-{n}" for n in range(64)] + ["provider-" + "x" * 1024]
        caps = [recovery.WRITE_APPROVAL_CAPABILITY, *extra]
        index = dict(format="AP20Archive/1", helper_capabilities=caps)
        recovery.format_features(index, "Archive")
        commands = recovery_commands.commands(index)
        self.assertTrue(commands["available"])
        self.assertFalse(commands["runnable"])
        self.assertIn("--scratch", commands["restore_argv"])
        self.assertNotIn("--yes", commands["restore_argv"])
        self.assertFalse(
            recovery_commands.commands(dict(index, helper_capabilities=extra))["available"]
        )
        for invalid in (caps + [caps[0]], caps + ["bad token"], caps + [""], caps + [None], "abc"):
            broken = dict(index, helper_capabilities=invalid)
            with self.subTest(invalid=invalid), self.assertRaises(recovery.RecoveryError):
                recovery.format_features(broken, "Archive")
            self.assertFalse(recovery_commands.commands(broken)["available"])
        with self.assertRaises(recovery.RecoveryError):
            recovery.format_features(dict(index, required_features=[extra[0]]), "Archive")

    def test_helper_promises_do_not_enable_unsupported_required_features(self):
        for feature in ("future-fidelity-v1", "future-parts-v1", "future-protection-v1"):
            index = dict(
                format="AP20Archive/2",
                helper_capabilities=[recovery.WRITE_APPROVAL_CAPABILITY, feature],
                required_features=[feature],
            )
            with self.subTest(feature=feature):
                result = recovery_commands.commands(index, root="set", scratch="tmp", output="new")
                self.assertFalse(result["available"])
                self.assertFalse(result["runnable"])
                self.assertIn(feature, result["reason"])
                self.assertNotIn("restore_argv", result)
                self.assertEqual(recovery_commands.guidance(index), (result, None, None))
                with self.assertRaisesRegex(recovery.RecoveryError, feature):
                    recovery.format_features(index, "Archive")

    def test_isolated_reader_refuses_unknown_requirement_before_any_output(self):
        self.file("payload.txt", b"preserved payload")
        bundle = Path(self.build()["path"])
        catalogue = bundle / "ARCHIVE.json"
        original = catalogue.read_bytes()
        package = bundle / json_read(catalogue)["packages"][-1]["receipt"]
        receipt = package.read_bytes()
        scratch = self.standalone_scratch()
        target = self.base / "new-output"
        self.source.rename(self.base / "offline-original")
        recovery.validate_kit(bundle)
        for level in ("Archive", "Package"):
            for feature in ("future-fidelity-v1", "future-parts-v1", "future-protection-v1"):
                with self.subTest(level=level, feature=feature):
                    index = json.loads(original)
                    index["helper_capabilities"].append(feature)
                    if level == "Package":
                        document = json.loads(receipt)
                        document["format"] = "AP20Package/2"
                        document.setdefault("required_features", []).append(feature)
                        package.write_bytes(canonical(document) + b"\n")
                        index["packages"][-1]["receipt_sha256"] = hash_file(package)
                    else:
                        index["format"] = "AP20Archive/2"
                        index.setdefault("required_features", []).append(feature)
                    catalogue.write_bytes(canonical(index) + b"\n")
                    self.reseal_fixture(bundle)
                    with self.assertRaisesRegex(recovery.RecoveryError, feature):
                        recovery.validate_kit(bundle)
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-I",
                            "-S",
                            "-B",
                            str(bundle / "RESTORE.py"),
                            str(bundle),
                            "--scratch",
                            str(scratch),
                            "--to",
                            str(target),
                            "--yes",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn("ERROR: Unsupported or contradictory", result.stderr)
                    self.assertIn(feature, result.stderr)
                    self.assertIn("use a matching reader", result.stderr)
                    self.assertFalse(target.exists())
                    self.assertEqual(list(scratch.iterdir()), [])
                    package.write_bytes(receipt)

    def test_unknown_or_incomplete_interface_never_claims_runnable(self):
        for index, packages, complete in (
            (None, ["P000001"], True),
            ({"helper_capabilities": ["unknown-future-helper"]}, None, True),
            ({"helper_capabilities": []}, [], True),
            ({"helper_capabilities": []}, ["P000001"], False),
            ({"helper_capabilities": [], "packages": []}, ["P000001"], True),
        ):
            with self.subTest(index=index, packages=packages, complete=complete):
                with mock.patch.object(
                    subprocess, "Popen", side_effect=AssertionError("executed helper")
                ):
                    result = recovery_commands.commands(index, packages=packages, complete=complete)
                self.assertFalse(result["available"])
                self.assertFalse(result["runnable"])

    def test_validated_archive_metadata_never_executes_the_supplied_helper(self):
        self.file("payload.txt", b"preserved payload")
        plan = self.plan()
        bundle = Path(self.build(plan)["path"])
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("executed helper")):
            commands = self.report(plan, bundle)["recovery_commands"]
        self.assertTrue(commands["available"])
        self.assertIn("--scratch", commands["verify_argv"])
