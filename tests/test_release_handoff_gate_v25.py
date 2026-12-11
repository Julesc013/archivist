"""Admission cannot treat local or differently sourced rehearsal as native."""

import json
import tempfile
import unittest
from pathlib import Path

from archivist import __version__
from scripts import prepare_release


class HandoffReleaseGateTests(unittest.TestCase):
    def test_missing_native_reports_refuse(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises((FileNotFoundError, ValueError)):
                prepare_release.handoff_evidence(Path(temp), "a" * 40)

    def test_same_host_rehearsal_is_not_native_qualification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in (
                "extension-handoff-windows/producer.json",
                "extension-cross-host-linux/handoff-linux.json",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    json.dumps(
                        {
                            "source_commit": "a" * 40,
                            "source_head_sha": "a" * 40,
                            "source_tree_sha": "b" * 40,
                            "source_dirty": False,
                            "product_version": __version__,
                            "state": "PASS",
                            "cleanup": "PASS",
                            "host": "linux",
                            "qualification": "local-rehearsal",
                        }
                    )
                )
            with self.assertRaisesRegex(ValueError, "native Windows production"):
                prepare_release.handoff_evidence(root, "a" * 40)
