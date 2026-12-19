"""Performance and failure oracles on actual disposable directories."""

import hashlib
import os
from pathlib import Path
import sys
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
                    "SELECT sha256 FROM nodes WHERE snapshot_id=? AND kind='file'",
                    (hashed["snapshot_id"],),
                )
            }
        self.assertEqual(
            hashes, {hashlib.sha256(leaf.encode()).hexdigest() for leaf in ("left", "right")}
        )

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
        import subprocess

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
