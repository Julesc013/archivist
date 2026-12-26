"""Restore exact files or trees without weakening full-package verification."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch

from test_core import Fixture
from archivist import cli, recovery
from archivist.util import Problem


class MemberRestoreTests(Fixture):
    def prepare(self):
        self.file("A/arch.txt", b"keep")
        self.file("A/a", b"hidden")
        self.file("A-1/arch.txt", b"prefix")
        self.file("B/other", b"other")
        (self.source / "blank").mkdir()
        self.root = Path(self.build()["path"])
        self.ns = json.loads((self.root / "ARCHIVE.json").read_bytes())["sources"][0]["namespace"]
        self.target = self.base / "restored"
        self.args = {"bundle": str(self.root), "output": str(self.target)}

    def files(self):
        return {
            p.relative_to(self.target / self.ns).as_posix(): p.read_bytes()
            for p in self.target.rglob("*")
            if p.is_file()
        }

    def test_exact_name_preserves_parents_and_sizes_only_chosen_output(self):
        self.prepare()
        paths = [self.ns + "/A/arch.txt", self.ns + "/blank"]
        args = dict(self.args, member_paths=paths)
        review = self.app.call("preflight_restore", args)
        self.assertEqual(review["capacity"]["known_logical_bytes"], 4)
        self.assertEqual(review["logical_bytes"], 4)
        self.assertEqual(review["scope"], "PARTIAL_PLAN")
        wrong = dict(self.args, member_paths=[self.ns + "/A/a"], approval=review["approval"])
        self.assert_problem("APPROVAL", "restore", wrong)
        self.assertFalse(self.target.exists())
        result = self.app.call(
            "restore",
            dict(self.args, member_paths=list(reversed(paths)), approval=review["approval"]),
        )
        self.assertEqual(result["member_paths"], sorted(paths))
        self.assertEqual(result["scope"], "PARTIAL_PLAN")
        self.assertEqual(result["logical_bytes"], 4)
        self.assertEqual(result["members"], review["members"])
        self.assertEqual(sum(item["logical_bytes"] for item in result["results"]), 21)
        self.assertEqual(sum(item["selected_logical_bytes"] for item in result["results"]), 4)
        self.assertEqual(self.files(), {"A/arch.txt": b"keep"})
        self.assertTrue((self.target / self.ns / "blank").is_dir())
        self.assertFalse((self.target / self.ns / "B").exists())

    def test_independent_reader_subtree_has_segment_boundaries_and_no_duplicate_writes(self):
        self.prepare()
        self.source.rename(self.base / "offline")
        self.workspace.rename(self.base / "old-project")
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(self.root / "RESTORE.py"),
                str(self.root),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                "--to",
                str(self.target),
                "--member",
                self.ns + "/A",
                "--member",
                self.ns + "/A/arch.txt",
                "--member",
                self.ns + "/A",
            ],
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["logical_bytes"], 10)
        self.assertEqual(self.files(), {"A/a": b"hidden", "A/arch.txt": b"keep"})
        self.assertFalse((self.target / self.ns / "A-1").exists())

    def test_cli_and_operation_review_preserve_exact_paths(self):
        names = ["a/ x ", "a/b&c"]
        for command in ("restore", "collection-restore"):
            values = cli.parser().parse_args(
                [command, "set", "--output", "new", "--member", names[0], "--member", names[1]]
            )
            self.assertEqual(values.member_paths, names)
            args = {"bundle": "set"} if command == "restore" else {"bundles": ["set"]}
            details = self.app.describe_operation(
                command.replace("-", "_"), dict(args, output="new", member_paths=names)
            )
            self.assertEqual(details["scope"]["selection"]["kind"], "MEMBER_PATHS")
            self.assertEqual(details["scope"]["selection"]["count"], 2)

    def test_missing_or_invalid_cannot_widen_selection_to_all(self):
        self.prepare()
        for names in [
            [],
            "",
            [None],
            ["/"],
            ["."],
            ["root/../other"],
            [self.ns + "/A/"],
            [self.ns + "/A", self.ns + "/A/x"],
            [self.ns + "/A/ARCH.TXT"],
        ]:
            with self.subTest(names=names), self.assertRaises((Problem, recovery.RecoveryError)):
                self.app.call("preflight_restore", dict(self.args, member_paths=names))
        consent = recovery.write_review(self.root, self.target)
        with self.assertRaises(recovery.RecoveryError):
            recovery.run(
                self.root,
                self.target,
                member_paths=[self.ns + "/A"],
                write_approval=consent["approval"],
            )
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.base.glob(".restored.partial-*")))

    def test_standalone_approval_rejects_catalogue_change_at_same_root(self):
        self.prepare()
        consent = recovery.write_review(self.root, self.target)
        catalogue = self.root / "ARCHIVE.json"
        catalogue.write_bytes(catalogue.read_bytes() + b" ")
        with self.assertRaisesRegex(recovery.RecoveryError, "explicit destination approval"):
            recovery.run(self.root, self.target, write_approval=consent["approval"])
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.base.glob(".restored.partial-*")))

    def test_changed_catalogue_during_readback_cannot_publish_a_verified_tree(self):
        self.prepare()
        consent = recovery.write_review(self.root, self.target)
        verify = recovery.verify_package
        catalogue = self.root / "ARCHIVE.json"
        last = json.loads(catalogue.read_bytes())["packages"][-1]["package_id"]

        def changed(*args, **kwargs):
            item = verify(*args, **kwargs)
            if item["package_id"] == last:
                catalogue.write_bytes(catalogue.read_bytes() + b" ")
            return item

        with patch.object(recovery, "verify_package", changed), self.assertRaisesRegex(
            recovery.RecoveryError, "catalogue changed"
        ):
            recovery.run(self.root, self.target, write_approval=consent["approval"])
        self.assertFalse(self.target.exists())

    def test_control_files_must_stay_stable_during_the_final_pair_of_reads(self):
        self.prepare()
        root, kit, _ = recovery.inspect_kit(self.root)
        for name in ("ARCHIVE.json", "SHA256SUMS"):
            path = root / name
            original = path.read_bytes()
            changed = []

            def after_last_block(phase, done, total, reading):
                if Path(reading).name == "SHA256SUMS" and done == total and not changed:
                    path.write_bytes(original + b" ")
                    changed.append(name)

            with self.subTest(control=name):
                self.assertFalse(recovery.same_generation(root, kit, after_last_block))
                self.assertEqual(changed, [name])
            path.write_bytes(original)

    def test_same_catalogue_at_a_replaced_root_requires_a_new_restore_review(self):
        self.prepare()
        consent = recovery.write_review(self.root, self.target)
        replacement = self.base / "second-copy"
        shutil.copytree(self.root, replacement)
        verify = recovery.verify_package
        last = json.loads((self.root / "ARCHIVE.json").read_bytes())["packages"][-1]["package_id"]

        def change_root(*args, **kwargs):
            result = verify(*args, **kwargs)
            if result["package_id"] == last:
                self.root.rename(self.base / "original")
                replacement.rename(self.root)
            return result

        with patch.object(recovery, "verify_package", change_root), self.assertRaisesRegex(
            recovery.RecoveryError, "changed during readback"
        ):
            recovery.run(self.root, self.target, write_approval=consent["approval"])
        self.assertFalse(self.target.exists())

    def test_publication_never_needs_to_reopen_the_source_to_report_success(self):
        self.prepare()
        consent = recovery.write_review(self.root, self.target)
        publish = recovery.publish_new

        def unplug(partial, destination):
            publish(partial, destination)
            if destination == self.target:
                self.root.rename(self.base / "offline-after-publication")

        with patch.object(recovery, "publish_new", unplug):
            result = recovery.run(self.root, self.target, write_approval=consent["approval"])
        self.assertFalse(self.root.exists())
        self.assertEqual(result["state"], "RESTORED_VERIFIED")
        self.assertEqual(self.files()["A/arch.txt"], b"keep")

    def test_skipped_member_still_requires_content_checksum(self):
        self.prepare()
        paths = [self.ns + "/A/arch.txt"]
        consent = recovery.write_review(self.root, self.target, member_paths=paths)
        transfer = recovery.transfer_blocks

        def wrong_stream(source, *args, **kwargs):
            for block in transfer(source, *args, **kwargs):
                yield b"change" if block == b"hidden" else block

        with patch.object(recovery, "transfer_blocks", wrong_stream), self.assertRaisesRegex(
            recovery.RecoveryError, "Member content checksum mismatch"
        ):
            recovery.run(
                self.root, self.target, member_paths=paths, write_approval=consent["approval"]
            )
        self.assertFalse(self.target.exists())
