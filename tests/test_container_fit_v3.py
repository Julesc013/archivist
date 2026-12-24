"""Automatic header and byte splits still use the independent reader's limits."""

from pathlib import Path
from unittest.mock import patch

from approval_helpers import reviewed_restore
from archivist import recovery, seven
from archivist.store import Store
from test_core import Fixture


class ContainerFit(Fixture):
    def groups(self, plan):
        with Store(self.workspace) as store:
            return store.rows(
                "SELECT * FROM packages WHERE plan_id=? AND kind='data' ORDER BY id",
                (plan["id"],),
            )

    def test_complete_names_at_the_header_boundary_split_and_restore(self):
        data = {f"Δ/part-{i}.txt": b"x" * i for i in range(7)}
        for name, contents in data.items():
            self.file(name, contents)
        sid = self.scan()["snapshot_id"]
        baseline = self.plan(sid)
        prefix = self.app.call("packages", {"plan_id": baseline["id"]})["sources"][0]["namespace"]
        path = prefix + "/" + next(iter(data))
        for codec, limit, bound, code in (
            ("zip-store", "MAX_ZIP_CENTRAL", 3 * (74 + len(path.encode())), "ZIP_LIMIT"),
            ("7z-copy", "MAX_SEVEN_HEADER", 128 + 3 * seven.header_cost(path), "SEVEN_LIMIT"),
        ):
            with self.subTest(codec=codec):
                for delta, expected in ((0, [3, 3, 1]), (-1, [2, 2, 2, 1])):
                    with patch.object(recovery, limit, bound + delta):
                        plan = self.plan(sid, codec=codec)
                        groups = self.groups(plan)
                        self.assertEqual([g["file_count"] for g in groups], expected)
                        self.assertTrue(plan["counts"]["exact_once"])
                        self.assertEqual(
                            self.plan(sid, codec=codec)["fingerprint"], plan["fingerprint"]
                        )
                        self.assertEqual({g["reason"] for g in groups}, {"CONTAINER_HEADER_LIMIT"})
                        self.assert_approved_problem(
                            code,
                            "revise",
                            dict(plan_id=plan["id"], merge=[g["id"] for g in groups[:2]]),
                        )
                # Build and independently restore after returning to the normal reader profile.
                built = self.build(plan, output=str(self.base / ("stage-" + codec)))
                out = self.base / ("restored-" + codec)
                reviewed_restore(Path(built["path"]), out)
                self.assertEqual(
                    {p.name: p.read_bytes() for p in out.rglob("*") if p.is_file()},
                    {Path(k).name: v for k, v in data.items()},
                )

    def test_byte_allowances_split_in_compressed_profiles_without_credit_for_savings(self):
        for name in ("group/a", "group/b"):
            self.file(name, b"x" * 800000)
        sid = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        for codec in ("zip-deflate", "7z-lzma2"):
            with self.subTest(codec=codec):
                limit = 1620000
                plan = self.plan(sid, codec=codec, target=limit, maximum=limit)
                self.assertEqual(plan["state"], "READY")
                rows = self.groups(plan)
                self.assertEqual([r["logical_bytes"] for r in rows], [800000, 800000])
                self.assertEqual({r["reason"] for r in rows}, {"CONTAINER_SIZE_LIMIT"})
                self.assertTrue(all(r["estimated_bytes"] <= limit for r in rows))
                blocked = self.plan(sid, codec=codec, target=790000, maximum=790000)
                self.assertEqual(blocked["state"], "BLOCKED")
                self.assertEqual(blocked["counts"]["blocked_packages"], 2)
