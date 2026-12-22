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

    def test_elastic_target_keeps_near_fit_then_descends_without_raising_hard_max(self):
        for path in ("A/B/C/D/E/x", "A/B/C/D/F/y"):
            self.file(path, b"a" * 49000)
        sid = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        for slack, maximum, expected in (
            (None, 150000, 1),
            (0, 150000, 2),
            (10, 150000, 2),
            (20, 150000, 1),
            (20, 100000, 2),
        ):
            plan = self.plan(
                sid,
                group_depth=4,
                target=100000,
                maximum=maximum,
                **({} if slack is None else dict(target_slack=slack)),
            )
            page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
            self.assertEqual(page["total"], expected)
            self.assertEqual(page["grouping"]["hard_maximum"], maximum)
            self.assertTrue(plan["counts"]["exact_once"])
            self.assertTrue(all(v["estimated_bytes"] <= maximum for v in page["packages"]))
            if expected == 1:
                self.assertEqual(page["packages"][0]["anchor"], "A/B/C/D")
            if slack == 20 and maximum > 100000:
                out = self.base / "slack.jsonl"
                approved_call(
                    self.app, "handoff_export", {"plan_id": plan["id"], "output": str(out)}
                )
                self.assertEqual(handoff.inspect(out)["header"]["policy"]["target_slack"], 20)

    def test_slack_range_floor_and_single_file_recommendation(self):
        self.assertNotIn("target_slack", planning.Policy().record())
        self.assertEqual(
            planning.Policy(target=100001, minimum=0, target_slack=10).preferred_limit(), 110001
        )
        for value in (False, -1, 101, 2.7, "10"):
            with self.assertRaises(Problem):
                planning.Policy(target_slack=value).validate()
        args = cli.parser().parse_args(
            ["plan", "x", "--group-depth", "auto", "--target-slack", "10"]
        )
        self.assertEqual((args.group_depth, args.target_slack), (0, 10))
        self.file("huge", b"x" * 120000)
        sid = self.scan()["snapshot_id"]
        for maximum, state in [(140000, "READY"), (120000, "BLOCKED")]:
            plan = self.plan(sid, target=100000, target_slack=10, maximum=maximum)
            self.assertEqual(plan["state"], state)
            page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
            row = page["packages"][0]
            self.assertEqual(row["file_count"], 1)
            self.assertEqual(
                row["size_advice"]["over_limit_bytes"], max(0, row["estimated_bytes"] - maximum)
            )
            self.assertTrue(row["size_advice"]["above_preference"])

    def test_pooling_obeys_flexibility_and_zero_is_distinct_from_auto(self):
        for name in "ab":
            self.file(name + "/file", b"x" * 50000)
        sid = self.scan()["snapshot_id"]
        for percent, count in [(0, 2), (20, 1)]:
            plan = self.plan(
                sid, minimum=60000, target=100000, maximum=200000, target_slack=percent
            )
            page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
            self.assertEqual(page["total"], count)
            self.assertEqual(plan["policy"]["target_slack"], percent)

    def test_skip_mix_cache_preserves_members_and_recalculates_offline(self):
        from archivist import composition
        from archivist.store import Store
        from archivist.progress import Progress

        for i in range(80):
            self.file(f"src/{i}.csv", b"alpha,beta")
        sid = self.scan(cache_extensions=False)["snapshot_id"]
        self.source.rename(self.base / "offline")
        mixes = []
        for cache in (False, True):
            plan = self.plan(sid, cache_mix=cache)
            with Store(self.workspace) as store:
                row = store.one(
                    "SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],)
                )
                self.assertEqual(
                    store.db.execute(
                        "SELECT COUNT(*) FROM measurements WHERE id LIKE 'mix1-%'"
                    ).fetchone()[0],
                    int(cache),
                )
                mixes.append((row["logical_id"], composition.lookup(store, row, Progress())))
        self.assertEqual(mixes[0], mixes[1])

    def test_8tb_branch_and_oversized_singleton_with_offline_sizes(self):
        rows = [[f"D:\\a\\b\\c\\d\\e\\f\\{i}\\file", 99 * 10**9, "", 32] for i in range(81)]
        rows.append(["D:\\a\\b\\c\\d\\e\\huge", 101 * 10**9, "", 32])
        scan = self.import_rows(rows)
        plan = self.plan(
            scan["snapshot_id"],
            group_depth=4,
            target=100 * 10**9,
            maximum=100 * 10**9,
            target_slack=20,
        )
        result = self.app.call("packages", {"plan_id": plan["id"], "kind": "data", "limit": 100})
        self.assertEqual(plan["state"], "BLOCKED")
        self.assertTrue(plan["counts"]["exact_once"])
        self.assertEqual(result["total"], 82)
        self.assertEqual(sum(p["estimated_bytes"] > 100 * 10**9 for p in result["packages"]), 1)
        self.assertTrue(all(p["anchor"].startswith("a/b/c/d/e") for p in result["packages"]))
