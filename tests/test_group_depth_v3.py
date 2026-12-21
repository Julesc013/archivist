"""Independent inventory, package grouping and staged outer layout."""

from __future__ import annotations

from pathlib import Path

from approval_helpers import approved_call, reviewed_restore
from test_core import Fixture
from archivist import cli, handoff, planning
from archivist.util import Problem


class GroupingTests(Fixture):
    def test_preference_works_offline_and_layout_matches_recovered_bytes(self):
        paths = ("root", "A/one", "A/B/C/two", "A/B/C/D/E/f", "A/B/C/D/g", "A/B/C/G/h")
        for path in paths:
            self.file(path, path.encode())
        (self.source / "A/empty").mkdir()
        sid = self.scan(hash_files=False)["snapshot_id"]
        away = self.source.rename(self.base / "offline")
        layouts = {}
        for depth, expected in [
            (0, {"", "A"}),
            (4, {"", "A", "A/B/C", "A/B/C/D", "A/B/C/G"}),
            (256, {"", "A", "A/B/C", "A/B/C/D", "A/B/C/D/E", "A/B/C/G"}),
        ]:
            plan = self.plan(sid, group_depth=depth, outer_depth=2)
            result = self.app.call("packages", {"plan_id": plan["id"]})
            groups = {p["anchor"]: p for p in result["packages"] if p["kind"] == "data"}
            self.assertEqual(set(groups), expected)
            self.assertEqual(sum(row["file_count"] for row in groups.values()), len(paths))
            if depth == 4:
                selected = plan
                layouts = result["layout"]
                self.assertEqual(groups["A/B/C/D"]["file_count"], 2)
                pid = groups["A/B/C/D"]["id"]
                namespace = result["sources"][0]["namespace"]
                self.assertEqual(layouts[pid], f"packages/{namespace}/A/B/{pid}")
                page = self.app.call("packages", {"plan_id": plan["id"], "offset": 2, "limit": 1})
                self.assertEqual(list(page["layout"]), [page["packages"][0]["id"]])
        away.rename(self.source)
        output = self.base / "handoff.jsonl"
        approved_call(
            self.app, "handoff_export", {"plan_id": selected["id"], "output": str(output)}
        )
        self.assertEqual(handoff.inspect(output)["header"]["policy"]["group_depth"], 4)
        root = Path(self.build(selected)["path"])
        for relative in layouts.values():
            self.assertTrue((root / relative / "receipt.json").is_file())
        self.source.rename(away)
        destination = self.base / "restored"
        report = reviewed_restore(root, destination)
        self.assertEqual(report["state"], "RESTORED_VERIFIED")
        for path in paths:
            self.assertEqual((destination / namespace / path).read_bytes(), path.encode())
        self.assertTrue((destination / namespace / "A/empty").is_dir())

    def test_limits_and_automatic_identity(self):
        self.assertNotIn("group_depth", planning.Policy(group_depth=0).record())
        self.assertEqual(
            planning.Policy(group_depth=65536).validate().record()["group_depth"], 65536
        )
        for bad in (True, -1, planning.MAX_GROUP_DEPTH + 1, 1.1, None):
            with self.subTest(value=bad), self.assertRaises(Problem):
                planning.Policy(group_depth=bad).validate()
        args = cli.parser().parse_args(["plan", "s", "--group-depth", "16", "--outer-depth", "0"])
        self.assertEqual((args.group_depth, args.outer_depth), (16, 0))

    def test_preferred_subtree_still_splits_and_small_siblings_merge(self):
        self.file("A/B/x/one", b"x" * 18000)
        self.file("A/B/y/two", b"y" * 18000)
        self.file("A/C/f")
        self.file("A/D/g")
        plan = self.plan(group_depth=2, minimum=20000, target=30000, maximum=36000)
        page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
        self.assertEqual(sorted(p["file_count"] for p in page["packages"]), [1, 1, 2])
        self.assertTrue(all(p["estimated_bytes"] <= 36000 for p in page["packages"]))
        self.assertNotIn("A/B", [p["anchor"] for p in page["packages"]])
