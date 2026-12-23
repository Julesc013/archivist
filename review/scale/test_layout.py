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


try:
    binary, _ = layout.codec("binary")
except ImportError:
    binary = None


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
                    modes = ("sql", "zlib") + (("zstd", "binary") if binary else ())
                    for mode in modes:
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

    @unittest.skipUnless(binary, "Optional Zstandard module is unavailable")
    def test_binary_round_trip_extremes_and_direct_name_lookup(self):
        # Exercise both 64-bit time deltas, full unsigned identities, text
        # identities, leading zeroes, mixed nulls and long UTF-8 components.
        low, high = -(1 << 63), (1 << 63) - 1
        for wide in (False, True):
            rows = []
            for i in range(4096):
                name = "頁" * (100 if wide and i == 0 else 3) + str(i)
                stamp = low if i % 2 else high
                rows.append(
                    (
                        i + 17,
                        4,
                        name,
                        i,
                        stamp,
                        None if i % 3 else stamp,
                        0o640,
                        ("0001", "dev", None)[i % 3],
                        str((1 << 64) - 1 if i % 2 else 0),
                        0,
                        1,
                        0,
                        None if i % 2 else "ab" * 32,
                    )
                )
            for n in (1, 3, 128, 4096):
                block = binary.encode(rows[:n])
                self.assertEqual(list(binary.decode(block)), rows[:n])
                for idx in (0, n // 2, n - 1):
                    self.assertEqual(binary.name(block, 17 + idx), rows[idx][2])
                with self.assertRaises(ValueError):
                    binary.name(block, 17 + n)

    @unittest.skipUnless(binary, "Optional Zstandard module is unavailable")
    def test_binary_block_refuses_changed_identity_length_trailer_and_checksum(self):
        row = (7, 2, "f", 42, -1, None, None, None, None, 0, 1, 0, None)
        first, parent, count, payload, seal = binary.encode([row])
        for changed in [
            (8, parent, count, payload, seal),
            (first, 3, count, payload, seal),
            (first, parent, 2, payload, seal),
            (first, parent, count, payload + b"x", seal),
            (first, parent, count, payload, bytes(32)),
            (first, parent, count, payload[:-1], seal),
        ]:
            with self.assertRaises(ValueError):
                list(binary.decode(changed))
            with self.assertRaises(ValueError):
                binary.name(changed, first)
        with self.assertRaises(ValueError):
            binary.encode([row, row])

    @unittest.skipUnless(binary, "Optional Zstandard module is unavailable")
    def test_hybrid_merges_singletons_with_blocks_in_ordinal_order(self):
        with tempfile.TemporaryDirectory(dir=fixture.ROOT.parent) as tmp, redirect_stdout(
            io.StringIO()
        ):
            base = Path(tmp).resolve()
            fixture.fixture(base, 17, 8, "mixed", True, extensions=True, fingerprints=True)
            with redirect_stdout(io.StringIO()) as report:
                layout.trial(base, "hybrid", 7)
            result = json.loads(report.getvalue())
            self.assertTrue(result["verified_all_rows"])
            self.assertEqual(result["entries"], 21)
            self.assertIn("name_only_lookup", result)
            self.assertTrue({"blocks", "facts"} <= result["bytes"].keys())

    def test_independent_lookup_handles_overlapping_extents_and_detects_damage(self):
        from archivist.owner_schema import encode

        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                PRAGMA user_version=8;
                CREATE TABLE nodes(id INTEGER PRIMARY KEY);
                INSERT INTO nodes VALUES(1),(2),(3),(4),(5),(6),(7),(8);
                CREATE TABLE members(plan_key, package_key, node_id, span);
                CREATE TABLE owner_keys(id, plan_key, plan_id, package_id);
                CREATE TABLE plan_keys(id, plan_id);
                INSERT INTO plan_keys VALUES(3,'parent');
                INSERT INTO owner_keys VALUES(9,3,'parent','a'),(10,3,'parent','b');
                INSERT INTO members VALUES(3,9,1,8);
            """)
            fixture.physical_owners(db)
            sql = "SELECT node_id,package_id FROM owned_members ORDER BY node_id"
            self.assertEqual(db.execute(sql).fetchall(), [(i, "a") for i in range(1, 9)])
            db.executescript("""
                DROP VIEW owned_members;
                PRAGMA user_version=9;
                ALTER TABLE members ADD COLUMN mask BLOB;
                UPDATE members SET span=7;
            """)
            db.execute("UPDATE members SET mask=?", (encode(3, 9, 1, 7, 85),))
            db.execute("INSERT INTO members VALUES(3,10,2,7,?)", (encode(3, 10, 2, 7, 85),))
            fixture.physical_owners(db)
            self.assertEqual(
                db.execute(sql).fetchall(), [(i, "a" if i % 2 else "b") for i in range(1, 9)]
            )
            db.execute("UPDATE members SET mask=? WHERE node_id=1", (encode(3, 10, 1, 7, 85),))
            with self.assertRaises(sqlite3.OperationalError):
                db.execute(sql).fetchall()

    def test_sparse_diagnostics_survive_repacking(self):
        with tempfile.TemporaryDirectory(dir=fixture.ROOT.parent) as tmp, redirect_stdout(
            io.StringIO()
        ):
            base = Path(tmp).resolve()
            fixture.fixture(base, 64, 8, "sparse", False)
            for mode in ("sql", "zlib"):
                layout.trial(base, mode, 4)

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
