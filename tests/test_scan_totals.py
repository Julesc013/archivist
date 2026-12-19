"""Live scan counters are a bounded observation, never completion evidence."""

from unittest.mock import patch

from approval_helpers import approved_call
from test_core import Fixture
from archivist import inventory
from archivist.progress import Progress


class ScanTotals(Fixture):
    def test_live_totals_come_from_metadata_without_reading_payloads(self):
        self.file("notes.txt", b"hello")
        self.file("photo.jpg", b"image")
        self.file("empty", b"")
        updates = []
        progress = Progress(updates.append)
        with patch.object(inventory, "regular_source", side_effect=AssertionError("payload read")):
            result = approved_call(
                self.app,
                "scan",
                {"root": str(self.source), "backend": "filesystem", "hash_files": False},
                progress,
            )
        self.assertEqual(result["counts"]["eligible_bytes"], 10)
        scan = next(
            p["inventory"]
            for p in updates
            if p["phase"] == "Scan" and p["overall"] and p["overall"]["done"] == 3
        )
        self.assertEqual(
            scan, {"files": 3, "logical_bytes": 10, "text": 5, "compressed": 5, "unknown": 0}
        )
        scan["files"] = 99
        self.assertEqual(progress.state()["inventory"]["files"], 3)
        self.assertNotIn("inventory", Progress().state())
