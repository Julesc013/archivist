"""Performance and failure oracles on actual disposable directories."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
import sys
import tarfile
import unittest
from unittest.mock import patch

from test_core import Fixture
from approval_helpers import external_change
from archivist.traversal import DirectoryFrontier
from archivist.store import Store


@unittest.skipUnless(
    sys.platform.startswith("linux") and Path("/proc/self/fd").is_dir(), "Linux fd paths"
)
class CheckedDescent(Fixture):
    def test_root_rejection_does_not_build_every_prefix_of_a_deep_name(self):
        from archivist import recovery, util
        import tracemalloc

        path = self.source / ("d/" * 2048)
        for check in (util.no_links, recovery.no_links):
            with self.subTest(check=check), patch.object(
                Path, "lstat", side_effect=PermissionError
            ) as lookup:
                tracemalloc.start()
                try:
                    with self.assertRaises(PermissionError):
                        check(path)
                    self.assertLess(tracemalloc.get_traced_memory()[1], 2 << 20)
                finally:
                    tracemalloc.stop()
                lookup.assert_called_once_with()

    def test_repeated_names_have_bounded_prefix_checks_and_same_observation(self):
        self.file("d/" * 100 + "leaf")
        (self.source / "loop").symlink_to(self.source, target_is_directory=True)
        visited = []
        original = Path.lstat

        def count(path):
            if self.source in path.parents:
                visited.append(path)
            return original(path)

        with patch.object(Path, "lstat", count):
            result = self.scan()
        self.assertEqual(result["counts"]["eligible_files"], 1)
        self.assertEqual(result["counts"]["errors"], 0)
        self.assertEqual(result["counts"]["excluded"], 1)
        self.assertLess(len(visited), 300)
        with patch("archivist.traversal.can_anchor", return_value=False):
            reference = self.scan()
        self.assertEqual(result["fingerprint"], reference["fingerprint"])

    def test_directory_swap_is_recorded_and_the_replacement_is_never_visited(self):
        self.file("d/old")
        original = DirectoryFrontier.pop

        def replace(queue):
            path = original(queue)
            if path == self.source / "d":
                external_change(
                    lambda: (path.rename(self.base / "gone"), self.file("d/unexpected"))
                )
            return path

        with patch.object(DirectoryFrontier, "pop", replace):
            result = self.scan()
        self.assertEqual(result["counts"]["errors"], 1)
        self.assertEqual(result["counts"]["eligible_files"], 0)
        self.assertEqual(self.plan(result["snapshot_id"])["state"], "BLOCKED")

    def test_renamed_parent_never_publishes_outside_observations(self):
        self.file("a/b/leaf")
        original = DirectoryFrontier.pop

        def move(queue):
            path = original(queue)
            if path == self.source / "a" / "b":
                external_change(
                    lambda: (
                        (self.source / "a").rename(self.base / "gone"),
                        (self.source / "a").symlink_to(
                            self.base / "gone", target_is_directory=True
                        ),
                    )
                )
            return path

        with patch.object(DirectoryFrontier, "pop", move):
            result = self.scan()
        self.assertEqual(result["counts"]["errors"], 1)
        self.assertEqual(result["counts"]["files"], 0)

    def long_tree(self):
        # Create the tree using only directory handles, without relying on
        # the same traversal implementation that the test exercises.
        flags = os.O_RDONLY | os.O_DIRECTORY
        fd = os.open(self.source, flags)
        name = "d" * 199
        try:
            for _ in range(22):
                os.mkdir(name, dir_fd=fd)
                child = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            for leaf in ("left", "right"):
                os.mkdir(leaf, dir_fd=fd)
                child = os.open(leaf, flags, dir_fd=fd)
                try:
                    with os.fdopen(
                        os.open("leaf", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=child),
                        "wb",
                    ) as stream:
                        stream.write(leaf.encode())
                finally:
                    os.close(child)
        finally:
            os.close(fd)
        self.assertGreater(len(str(self.source / ((name + "/") * 22))), 4096)
        return name

    def test_long_components_beyond_path_max_are_not_silently_omitted(self):
        self.long_tree()
        result = self.scan()
        self.assertEqual(result["counts"]["errors"], 0, result)
        self.assertEqual(result["counts"]["eligible_files"], 2, result)
        self.assertEqual(result["counts"]["eligible_bytes"], 9, result)
        hashed = self.scan(hash_files=True)
        self.assertEqual(hashed["counts"]["errors"], 0, hashed)
        self.assertEqual(hashed["counts"]["eligible_files"], 2, hashed)
        with Store(self.workspace, create=False) as store:
            hashes = {
                row["sha256"]
                for row in store.rows(
                    "SELECT sha256 FROM observed_nodes WHERE snapshot_id=? AND kind='file'",
                    (hashed["snapshot_id"],),
                )
            }
        self.assertEqual(
            hashes, {hashlib.sha256(leaf.encode()).hexdigest() for leaf in ("left", "right")}
        )

    def test_allowing_mount_crossings_keeps_long_inventory_and_survey_coverage(self):
        self.long_tree()
        for crossing in (False, True):
            with self.subTest(cross_mounts=crossing):
                args = dict(root=str(self.source), cross_mounts=crossing)
                summary = self.app.call("survey", dict(args, depth=1))
                self.assertEqual(summary["totals"]["files"], 2)
                self.assertEqual(summary["totals"]["logical_bytes"], 9)
                exact = self.scan(hash_files=True, cross_mounts=crossing)
                self.assertEqual(exact["counts"]["errors"], 0)
                self.assertEqual(exact["counts"]["eligible_files"], 2)
                self.assertEqual(exact["counts"]["eligible_bytes"], 9)

    def test_complete_pax_build_contains_both_leaves_beyond_path_max(self):
        self.long_tree()
        result = self.scan(hash_files=True)
        plan = self.plan(result["snapshot_id"])
        build = self.build(plan)
        observed = {}
        for path in Path(build["path"]).rglob("payload.tar"):
            with tarfile.open(path, "r:") as archive:
                for member in archive:
                    if member.isfile():
                        with archive.extractfile(member) as stream:
                            observed[member.name] = stream.read()
        self.assertEqual(len(observed), 2)
        self.assertEqual(set(observed.values()), {b"left", b"right"})
        self.assertTrue(all(len(os.fsencode(name)) > 4096 for name in observed))
        sealed = Path(build["path"])
        self.source.rename(self.base / "offline")
        command = [
            sys.executable,
            "-I",
            "-S",
            str(sealed / "RESTORE.py"),
            str(sealed),
            "--scratch",
            str(self.standalone_scratch()),
            "--yes",
        ]
        verified = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        output = self.base / "restore"
        review = self.app.call("preflight_restore", {"bundle": str(sealed), "output": str(output)})
        self.assertTrue(
            review["destination_names"]["component_relative"], review["destination_names"]
        )
        self.workspace.rename(self.base / "offline-control")
        restored = subprocess.run(
            command + ["--to", str(output), "--permissions"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(restored.returncode, 0, restored.stderr)
        receipt = json.loads(restored.stdout)
        self.assertTrue(receipt["destination_names"]["component_relative"])
        self.assertEqual(
            receipt["destination_readback"],
            {"state": "DESTINATION_READBACK_VERIFIED", "files": 2, "logical_bytes": 9},
        )
        # Validate the published object without calling the reader again.
        for path, content in observed.items():
            components = path.split("/")
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            current = os.open(output, flags)
            try:
                for component in components[:-1]:
                    child = os.open(component, flags, dir_fd=current)
                    os.close(current)
                    current = child
                with os.fdopen(
                    os.open(components[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=current), "rb"
                ) as check:
                    self.assertEqual(check.read(), content)
            finally:
                os.close(current)

    def test_long_restore_checks_identity_before_member_creation_and_rehashes_output(self):
        from approval_helpers import reviewed_restore
        from archivist import recovery

        self.long_tree()
        archive = Path(self.build()["path"])
        real_create = recovery.RelativeRestore.create_file
        real_reopen = recovery.RelativeRestore.reopen

        def swap(writer, name):
            first = writer.root / name.split("/")[0]
            first.rename(self.base / "removed")
            first.mkdir()
            return real_create(writer, name)

        def damage(writer, name):
            with real_reopen(writer, name) as stream:
                stream.write(b"?")
            return real_reopen(writer, name)

        for method, change, error in (
            ("create_file", swap, FileNotFoundError),
            ("reopen", damage, recovery.RecoveryError),
        ):
            with self.subTest(method=method), patch.object(
                recovery.RelativeRestore, method, change
            ):
                output = self.base / method
                with self.assertRaises(error) as failure:
                    reviewed_restore(archive, output)
                if method == "reopen":
                    self.assertIn("checksum mismatch", str(failure.exception))
                self.assertFalse(output.exists())
                self.assertEqual(len(list(self.base.glob("." + method + ".partial-*"))), 1)

    def test_pax_build_refuses_overlong_directory_that_moves_after_open(self):
        from archivist import traversal

        name = self.long_tree()
        plan = self.plan(self.scan()["snapshot_id"])
        original = traversal.confirm_directory_components
        moved = []

        def move(fd, directory, flags):
            if not moved:
                external_change(lambda: (self.source / name).rename(self.base / "moved"))
                moved.append(True)
            return original(fd, directory, flags)

        with patch.object(traversal, "confirm_directory_components", move):
            with self.assertRaises(OSError):
                self.build(plan)
        self.assertTrue(moved)
        catalogue = self.base / "build" / "ARCHIVE.json"
        if catalogue.exists():
            self.assertEqual(json.loads(catalogue.read_text())["scope"], "PARTIAL_PLAN")
        self.assertNotEqual(self.app.call("history")[0]["state"], "COMPLETE")

    def test_overlong_moved_ancestry_is_not_accepted(self):
        name = self.long_tree()
        original = DirectoryFrontier.pop
        moved = []

        def move(queue):
            path = original(queue)
            if len(os.fsencode(path)) > 4096 and not moved:
                external_change(lambda: (self.source / name).rename(self.base / "moved"))
                moved.append(True)
            return path

        with patch.object(DirectoryFrontier, "pop", move):
            result = self.scan()
        self.assertTrue(moved)
        self.assertGreater(result["counts"]["errors"], 0, result)
        self.assertEqual(result["counts"]["eligible_files"], 0, result)
        self.assertEqual(self.plan(result["snapshot_id"])["state"], "BLOCKED")

    def test_opening_deep_file_does_not_retain_one_descriptor_per_directory(self):

        relative = "d/" * 100 + "leaf"
        self.file(relative, b"bounded")
        script = """
import resource, sys
from pathlib import Path
from archivist.util import regular_source
resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
with regular_source(Path(sys.argv[1]), sys.argv[2]) as (stream, info):
    assert info.st_size == 7
    assert stream.read() == b"bounded"
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.source), relative],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_inventory_retains_a_65000_byte_relative_name_beyond_the_archive_limit(self):
        from archivist.util import Problem

        self.file("sibling")
        name = "d" * 199
        flags = os.O_RDONLY | os.O_DIRECTORY
        fd = os.open(self.source, flags)
        try:
            for _ in range(324):
                os.mkdir(name, dir_fd=fd)
                child = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            leaf = "f" * 200
            with os.fdopen(
                os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd), "wb"
            ) as stream:
                stream.write(b"retained")
        finally:
            os.close(fd)
        relative = (name + "/") * 324 + leaf
        self.assertEqual(len(os.fsencode(relative)), 65000)
        for hashed in (False, True):
            scan = self.scan(hash_files=hashed)
            self.assertEqual(scan["counts"]["errors"], 0)
            self.assertEqual(scan["counts"]["eligible_files"], 2)
            with Store(self.workspace) as store:
                node = store.one(
                    "SELECT id,sha256 FROM observed_nodes WHERE snapshot_id=? AND name=?",
                    (scan["snapshot_id"], leaf),
                )
                self.assertEqual(
                    node["sha256"], hashlib.sha256(b"retained").hexdigest() if hashed else None
                )
                self.assertEqual(store.path(node["id"]), relative)
            with self.assertRaises(Problem) as refusal:
                self.plan(scan["snapshot_id"])
            self.assertEqual(refusal.exception.code, "MEMBER_PATH_LIMIT")
            self.assertEqual(self.app.call("plans"), [])
