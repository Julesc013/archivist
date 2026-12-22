"""Offline comparisons must work with and without optional physical caches."""

from contextlib import closing, redirect_stdout
import io
import json
from itertools import product
from pathlib import Path
import sqlite3
import tempfile
import unittest

import edits
import fixture
import layout


class LayoutTests(unittest.TestCase):
    def test_all_options_replay_after_reopen_and_match_real_edits(self):
        for hashes, fingerprints, extensions in product((False, True), repeat=3):
            with self.subTest(hashes=hashes, fingerprints=fingerprints, extensions=extensions):
                with tempfile.TemporaryDirectory(dir=fixture.ROOT.parent) as tmp, redirect_stdout(
                    io.StringIO()
                ):
                    base = Path(tmp).resolve()
                    fixture.fixture(
                        base,
                        64,
                        8,
                        "mixed",
                        hashes,
                        fingerprints=fingerprints,
                        extensions=extensions,
                    )
                    for mode in ("sql", "zlib"):
                        layout.trial(base, mode, 4)
                    for kind in ("move", "codec"):
                        with redirect_stdout(io.StringIO()) as report:
                            edits.trial(base, kind, 0)
                        result = json.loads(report.getvalue())
                        if kind == "codec":
                            self.assertEqual(result["new_physical_members"], 0)
                            self.assertEqual(result["new_logical_members"], 0)
                        else:
                            self.assertEqual(result["new_logical_members"], 16)
                            self.assertGreater(result["new_physical_members"], 0)
                            self.assertLess(result["new_physical_members"], 16)

    def test_missing_cache_is_not_excused_when_promised(self):
        with tempfile.TemporaryDirectory(dir=fixture.ROOT.parent) as tmp, redirect_stdout(
            io.StringIO()
        ):
            base = Path(tmp).resolve()
            fixture.fixture(base, 16, 4, "mixed", False, fingerprints=True)
            with closing(sqlite3.connect(base / "control/workspace.sqlite")) as db:
                db.execute("UPDATE nodes SET digest=NULL WHERE kind='file'")
                db.commit()
            with self.assertRaisesRegex(ValueError, "unexpected leaf digest storage"):
                layout.trial(base, "sql", 4)


if __name__ == "__main__":
    unittest.main()
