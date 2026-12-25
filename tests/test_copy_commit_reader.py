"""Independent readers refuse incomplete or substituted LTFS publications."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_core import Fixture
from approval_helpers import reviewed_restore
from archivist import archive_html, artifacts, recovery
from archivist.util import canonical, hash_file, json_read


class CopyCommitReaderTests(Fixture):
    def setUp(self):
        super().setUp()
        self.file("payload.txt", b"preserved contents")
        self.plan_record = self.plan()
        self.bundle = Path(self.build(self.plan_record)["path"])
        self.base_index = json_read(self.bundle / "ARCHIVE.json")
        self.index = {
            **self.base_index,
            "format": "AP20Archive/2",
            "publication": "exclusive-copy-v1",
            "copy_approval": "a" * 64,
            "required_features": ["exclusive-copy-v1"],
        }
        self.marker = {
            "format": "AP20Copy/1",
            "approval": self.index["copy_approval"],
            "state": "INCOMPLETE",
            "transaction_id": "owned-transaction",
            "root_identity": "test-owned-dir",
        }
        self.replica = {
            "format": "AP20Replica/1",
            "approval": self.index["copy_approval"],
            "build_id": self.index["build_id"],
            "id": "replica-" + "b" * 16,
            "state": "COPY_READBACK",
        }
        self.write("ARCHIVE.json", self.index)
        self.write("COPY.json", self.marker)
        self.write("REPLICA.json", self.replica)
        self.seal()
        self.pending = {
            "root": str(recovery.no_links(self.bundle)),
            "approval": self.index["copy_approval"],
            "catalogue_sha256": hash_file(self.bundle / "ARCHIVE.json"),
            "copy_sha256": hash_file(self.bundle / "COPY.json"),
        }
        self.commit = {
            "format": "AP20Commit/1",
            "state": "COMMITTED",
            "approval": self.index["copy_approval"],
            "catalogue_sha256": hash_file(self.bundle / "ARCHIVE.json"),
            "seal_sha256": hash_file(self.bundle / "SHA256SUMS"),
            "copy_sha256": hash_file(self.bundle / "COPY.json"),
            "replica_sha256": hash_file(self.bundle / "REPLICA.json"),
        }

    def write(self, name, data):
        (self.bundle / name).write_bytes(canonical(data) + b"\n")

    def seal(self):
        names = [
            line.split("  ", 1)[1] for line in (self.bundle / "SHA256SUMS").read_text().splitlines()
        ]
        (self.bundle / "SHA256SUMS").write_text(
            "".join(hash_file(self.bundle / name) + "  " + name + "\n" for name in names)
        )

    def test_external_reader_refuses_missing_commit_even_with_valid_payloads(self):
        for call in (recovery.validate_kit, recovery.inspect, recovery.run):
            with self.subTest(call=call.__name__), self.assertRaisesRegex(
                recovery.RecoveryError, "Incomplete exclusive-copy"
            ):
                call(self.bundle)
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(self.bundle / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(self.bundle),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("COMMIT.json", result.stderr)

    def test_bound_internal_verification_remains_incomplete_and_cannot_restore(self):
        result = recovery.run(self.bundle, _pending_copy=self.pending)
        self.assertEqual(result["publication_state"], "INCOMPLETE")
        self.assertEqual(result["state"], "CONTENTS_VERIFIED")
        for field in self.pending:
            with self.subTest(field=field), self.assertRaises(recovery.RecoveryError):
                recovery.run(self.bundle, _pending_copy={**self.pending, field: "wrong"})
        with self.assertRaisesRegex(recovery.RecoveryError, "cannot restore"):
            reviewed_restore(self.bundle, self.base / "restore", _pending_copy=self.pending)
        self.assertFalse((self.base / "restore").exists())

    def test_complete_committed_set_recovers_with_standalone_reader(self):
        self.write("COMMIT.json", self.commit)
        self.assertEqual(recovery.validate_kit(self.bundle)["publication_state"], "COMMITTED")
        out = self.base / "restored"
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(self.bundle / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(self.bundle),
                "--to",
                str(out),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["publication_state"], "COMMITTED")
        self.assertEqual(next(out.rglob("payload.txt")).read_bytes(), b"preserved contents")

    def test_every_commit_binding_and_identity_is_checked(self):
        for field in self.commit:
            with self.subTest(field=field):
                self.write("COMMIT.json", {**self.commit, field: "bad"})
                with self.assertRaises(recovery.RecoveryError):
                    recovery.validate_kit(self.bundle)
        self.write("COMMIT.json", {**self.commit, "unknown": "field"})
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_kit(self.bundle)
        self.write("COMMIT.json", self.commit)
        self.write("REPLICA.json", {**self.replica, "approval": "c" * 64})
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_kit(self.bundle)
        # Even a recomputed receipt digest must agree with the catalogue's identity.
        self.write(
            "COMMIT.json",
            {**self.commit, "replica_sha256": hash_file(self.bundle / "REPLICA.json")},
        )
        with self.assertRaisesRegex(recovery.RecoveryError, "replica identity"):
            recovery.validate_kit(self.bundle)

    def test_changed_copy_marker_and_resealed_catalogue_do_not_reuse_commit(self):
        self.write("COMMIT.json", self.commit)
        self.write("COPY.json", {**self.marker, "transaction_id": "different"})
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_kit(self.bundle)
        self.write("COPY.json", self.marker)
        self.write("ARCHIVE.json", {**self.index, "producer": "different"})
        self.seal()
        with self.assertRaises(recovery.RecoveryError):
            recovery.validate_kit(self.bundle)

    def test_supplied_index_cannot_strip_the_commit_requirement(self):
        with self.assertRaisesRegex(recovery.RecoveryError, "Supplied catalogue differs"):
            recovery.validate_kit(self.bundle, index=self.base_index)

    def test_partial_commit_and_missing_helper_capability_fail_visibly(self):
        (self.bundle / "COMMIT.json").write_text('{"format":')
        with self.assertRaises((ValueError, recovery.RecoveryError)):
            recovery.validate_kit(self.bundle)
        self.write("COMMIT.json", self.commit)
        self.write("ARCHIVE.json", {**self.index, "helper_capabilities": []})
        self.seal()
        with self.assertRaisesRegex(recovery.RecoveryError, "helper does not declare"):
            recovery.validate_kit(self.bundle)

    @unittest.skipIf(os.name == "nt", "Symlink fixture requires native POSIX creation")
    def test_commit_symlink_is_rejected(self):
        target = self.base / "external-commit.json"
        target.write_bytes(canonical(self.commit))
        (self.bundle / "COMMIT.json").symlink_to(target)
        with self.assertRaisesRegex(recovery.RecoveryError, "Link/reparse"):
            recovery.validate_kit(self.bundle)


class HelperCapabilityTests(Fixture):
    def test_current_kit_instructions_execute_with_explicit_scratch_and_approval(self):
        self.file("payload.txt", b"payload")
        bundle = Path(self.build()["path"])
        index = json_read(bundle / "ARCHIVE.json")
        capability = recovery.WRITE_APPROVAL_CAPABILITY
        self.assertIn(capability, index["helper_capabilities"])
        self.assertNotIn(capability, index.get("required_features", []))
        self.assertEqual(index["format"], "AP20Archive/1")
        self.assertEqual(recovery.format_features(index, "Archive"), recovery.BASE_PROFILE)
        readme = (bundle / "README.txt").read_text(encoding="utf-8")
        catalogue = (bundle / "ARCHIVE.html").read_text(encoding="utf-8")
        self.assertIn("--scratch EXISTING_SCRATCH_DIRECTORY", catalogue)
        self.assertNotIn("--yes", catalogue)
        scratch = self.standalone_scratch()
        output = self.base / "documented-output"
        replacements = {
            "RESTORE.py": str(bundle / "RESTORE.py"),
            ".": str(bundle),
            "EXISTING_SCRATCH_DIRECTORY": str(scratch),
            "NEW_DIRECTORY": str(output),
        }
        commands = [
            line.split(": ", 1)[1]
            for line in readme.splitlines()
            if line.startswith(("2. Verify:", "3. Restore to a NEW directory:"))
        ]
        self.assertEqual(len(commands), 2)
        for command, state in zip(commands, ("CONTENTS_VERIFIED", "RESTORED_VERIFIED")):
            tokens = shlex.split(command)
            self.assertEqual(tokens[0], "python")
            process = subprocess.run(
                [sys.executable, "-I", "-S"]
                + [replacements.get(token, token) for token in tokens[1:]]
                + ["--yes"],  # The owned test explicitly approves this invocation.
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertEqual(json.loads(process.stdout)["state"], state)
        namespace = index["sources"][0]["namespace"]
        self.assertEqual((output / namespace / "payload.txt").read_bytes(), b"payload")

    def test_catalogue_keeps_preserved_reader_command_interface(self):
        self.file("payload.txt", b"payload")
        bundle = Path(self.build()["path"])
        index = json_read(bundle / "ARCHIVE.json")
        index["helper_capabilities"].remove(recovery.WRITE_APPROVAL_CAPABILITY)
        rendered = self.base / "preserved-reader-catalogue"
        rendered.mkdir()
        helper = (bundle / "RESTORE.py").read_bytes()
        archive_html.write_catalogue(bundle, index, output_root=rendered)
        catalogue = (rendered / "ARCHIVE.html").read_text(encoding="utf-8")
        self.assertIn("python RESTORE.py .\npython RESTORE.py . --to NEW_DIRECTORY", catalogue)
        self.assertNotIn("--scratch", catalogue)
        self.assertNotIn("--yes", catalogue)
        self.assertEqual((bundle / "RESTORE.py").read_bytes(), helper)

    def _legacy_build(self, plan, **options):
        original_publish = artifacts.publish_bundle

        def earlier_producer(output, *args, **kwargs):
            original_publish(output, *args, **kwargs)
            index = json_read(output / "ARCHIVE.json")
            index.pop("helper_capabilities", None)
            if index.pop("zip_payloads", None):
                # This earlier set contains only the directory package.
                index.pop("required_features")
                index.pop("parity_percent")
                index["format"] = "AP20Archive/1"
            (output / "ARCHIVE.json").write_bytes(canonical(index) + b"\n")
            helper = output / "RESTORE.py"
            suffix = b"\n# Frozen earlier sealed reader fixture.\n"
            if not helper.read_bytes().endswith(suffix):
                helper.write_bytes(helper.read_bytes() + suffix)
            names = [
                line.split("  ", 1)[1] for line in (output / "SHA256SUMS").read_text().splitlines()
            ]
            (output / "SHA256SUMS").write_text(
                "".join(hash_file(output / name) + "  " + name + "\n" for name in names)
            )

        # Construct the historical producer before its catalogue is recorded;
        # changing an already accepted generation is now correctly refused.
        with mock.patch.object(artifacts, "publish_bundle", earlier_producer):
            return Path(self.build(plan, **options)["path"])

    def test_incompatible_legacy_extension_is_refused_at_review_before_package_writes(self):
        self.file("payload.txt", b"payload")
        plan = self.plan(codec="zip-deflate")
        rows = self.app.call("packages", dict(plan_id=plan["id"]))["packages"]
        directories = [row["id"] for row in rows if row["kind"] == "directories"]
        self.assertTrue(directories)
        bundle = self._legacy_build(plan, packages=directories)
        previous = hash_file(bundle / "ARCHIVE.json")
        args = dict(plan_id=plan["id"], output=str(bundle))
        self.assert_problem("ZIP_HELPER", "preflight_build", args)
        self.assertEqual(hash_file(bundle / "ARCHIVE.json"), previous)
        # Reviewing the already sealed selection needs no new reader capabilities.
        self.app.call("preflight_build", dict(args, packages=directories))
        self.app.call("preflight_build", dict(args, output=str(self.base / "fresh")))

    def test_resumed_older_sealed_helper_is_not_promoted_to_new_capabilities(self):
        self.file("payload.txt", b"payload")
        plan = self.plan()
        bundle = self._legacy_build(plan)
        older_helper = (bundle / "RESTORE.py").read_bytes()
        recovery.validate_kit(bundle)
        self.build(plan)
        self.assertEqual((bundle / "RESTORE.py").read_bytes(), older_helper)
        self.assertNotIn("helper_capabilities", json_read(bundle / "ARCHIVE.json"))
        for name in ("README.txt", "ARCHIVE.html"):
            instructions = (bundle / name).read_text(encoding="utf-8")
            self.assertIn("python RESTORE.py .", instructions)
            self.assertNotIn("--scratch", instructions)
            self.assertNotIn("--yes", instructions)


if __name__ == "__main__":
    unittest.main()
