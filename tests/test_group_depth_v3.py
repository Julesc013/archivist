"""Independent inventory, package grouping and staged outer layout."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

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

    def test_deep_outer_layout_survives_build_copy_and_source_free_restore(self):
        anchor = "/".join(["d"] * 40)
        member = anchor + "/x"
        self.file(member, b"deep archive")
        plan = self.plan(group_depth=40, outer_depth=40)
        page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
        namespace = page["sources"][0]["namespace"]
        pid = page["packages"][0]["id"]
        self.assertEqual(page["layout"][pid], f"packages/{namespace}/{anchor}/{pid}")
        stage = Path(self.build(plan)["path"])
        medium = approved_call(
            self.app, "destination", {"path": str(self.base / "disk"), "label": "second"}
        )
        replica = approved_call(self.app, "copy", dict(bundle=str(stage), destination=medium["id"]))
        self.assertEqual(replica["state"], "COPY_READBACK")
        self.assertTrue((Path(replica["path"]) / page["layout"][pid] / "receipt.json").is_file())
        stage.rename(self.base / "away")
        self.source.rename(self.base / "disconnected")
        self.workspace.rename(self.base / "absent")
        output = self.base / "restored"
        kit = Path(replica["path"])
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                str(kit / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(kit),
                "--to",
                str(output),
            ],
            capture_output=True,
            timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"RESTORED_VERIFIED", result.stdout)
        self.assertEqual((output / namespace / member).read_bytes(), b"deep archive")

    def test_limits_and_automatic_identity(self):
        self.assertNotIn("group_depth", planning.Policy(group_depth=0).record())
        self.assertEqual(
            planning.Policy(group_depth=65536).validate().record()["group_depth"], 65536
        )
        limit = self.app.call("status")["max_folder_depth"]
        self.assertEqual(limit, planning.MAX_GROUP_DEPTH)
        self.assertEqual(planning.Policy(outer_depth=limit).validate().outer_depth, limit)
        for bad in (True, -1, planning.MAX_GROUP_DEPTH + 1, 1.1, None):
            with self.subTest(value=bad), self.assertRaises(Problem):
                planning.Policy(group_depth=bad).validate()
            with self.subTest(outer_depth=bad), self.assertRaises(Problem):
                planning.Policy(outer_depth=bad).validate()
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

    def test_flexible_floor_controls_merge_and_status_without_moving_the_hard_limit(self):
        for name in ("a", "b"):
            self.file(name + "/item", b"x" * 90000)
        sid = self.scan()["snapshot_id"]
        args = dict(minimum=100000, target=200000, maximum=210000, target_slack=10)
        old = self.plan(sid, **args)
        self.assertNotIn("minimum_slack", old["policy"])
        for floor, merge, count in [(10, 0, 2), (9, 0, 1), (10, 95000, 1), (0, 0, 1)]:
            plan = self.plan(sid, minimum_slack=floor, merge_below=merge, **args)
            result = self.app.call("packages", dict(plan_id=plan["id"], kind="data"))
            self.assertEqual(result["total"], count)
            self.assertEqual(result["grouping"]["minimum_payload_bytes"], 1000 * (100 - floor))
            self.assertEqual(result["grouping"]["preferred_bytes"], 210000)
            self.assertTrue(all(p["status"] == "READY" for p in result["packages"]))
            self.assertTrue(plan["counts"]["exact_once"])
            if floor == 0:
                self.assertEqual(plan["fingerprint"], old["fingerprint"])
        self.assertEqual(planning.Policy(minimum=101, minimum_slack=10).preferred_minimum(), 91)
        for bad in (-1, 101, 1.1, False, "10", None):
            with self.assertRaises(Problem):
                planning.Policy(minimum_slack=bad).validate()

    def test_factory_sizes_and_frozen_policy_follow_different_entry_paths(self):
        self.file("folder/data")
        sid = self.scan()["snapshot_id"]
        disk = approved_call(self.app, "plan", {"snapshots": [sid]})
        ram = self.app.call("ram_plan", {"root": str(self.source)})
        for row in (disk, ram["plan"]):
            self.assertEqual(row["policy"]["target_slack"], 10)
            self.assertEqual(row["policy"]["minimum_slack"], 10)
        self.assertEqual(disk["policy"], ram["plan"]["policy"])
        policy = planning.Policy(**disk["policy"])
        self.assertEqual(ram["grouping"]["minimum_payload_bytes"], policy.preferred_minimum())
        self.assertEqual(ram["grouping"]["preferred_bytes"], policy.preferred_limit())
        self.assertLess(policy.target, 1024**2)
        self.assertEqual(planning.resolve_policy(planning.Policy().record()).minimum_slack, 0)
        self.assertEqual(planning.new_sizes({"minimum": 0})["minimum"], 0)
        self.assertIsNone(planning.new_sizes({"target_slack": None})["target_slack"])

    def test_auto_is_resolved_from_frozen_roots_across_sizes_and_overrides(self):
        self.file("leaf", b"x" * 4096)
        sid = self.scan()["snapshot_id"]
        small = self.app.call("preflight_plan", dict(snapshots=[sid]))["arguments"]
        self.file("large", b"y" * 1000000)
        second = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        larger = self.app.call("preflight_plan", dict(snapshots=[sid, second]))["arguments"]
        self.assertGreater(larger["policy"]["target"], small["policy"]["target"])
        self.assertEqual(self.app.resolve_arguments("plan", small), small)
        frozen = approved_call(self.app, "plan", small)
        self.assertEqual(frozen["policy"]["target"], small["policy"]["target"])
        constrained = self.app.resolve_arguments(
            "plan", dict(snapshots=[second], policy=dict(maximum=20000))
        )
        self.assertEqual(constrained["policy"]["target"], 20000)
        near = planning.package_sizes({}, 200 * 10**12, 100)
        self.assertGreater(near["target"], 200 * 10**9)
        self.assertEqual(near["maximum"], planning.recovery.MAX_BYTES)

    def test_direct_planner_resolves_partial_policy_against_the_same_offline_roots(self):
        from archivist.progress import Progress
        from archivist.store import Store

        self.file("file", b"x" * 29000)
        sid = self.scan()["snapshot_id"]
        self.source.rename(self.base / "offline")
        for policy in ({}, {"maximum": 65536}, {"target": 32768}, {"minimum": 32000}):
            with self.subTest(policy=policy):
                expected = self.app.call("preflight_plan", dict(snapshots=[sid], policy=policy))
                original = policy.copy()
                with Store(self.workspace) as store:
                    plan = planning.create_plan(store, [sid], Progress(), policy=policy)
                self.assertEqual(policy, original)
                expected_policy = planning.resolve_policy(expected["arguments"]["policy"]).record()
                self.assertEqual(plan["policy"], expected_policy)
        with Store(self.workspace) as store, self.assertRaises(Problem) as caught:
            planning.create_plan(store, [sid], Progress(), policy=dict(target=32768, maximum=16384))
        self.assertEqual(caught.exception.code, "POLICY_LIMIT")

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
