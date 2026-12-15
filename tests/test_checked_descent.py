"""Performance and failure oracles on actual disposable directories."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_core import Fixture
from approval_helpers import external_change
from archivist.traversal import DirectoryFrontier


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
