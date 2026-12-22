"""Operator examples using decimal sizes and independent membership checks."""

from approval_helpers import approved_call
from test_core import Fixture
from archivist.store import Store


class AutomaticPacking(Fixture):
    def layout(self, sizes, **overrides):
        for name, size in sizes.items():
            with self.file(name, b"").open("wb") as stream:
                stream.truncate(size)
        sid = self.scan()["snapshot_id"]
        policy = dict(minimum=100000000, target=200000000, maximum=400000000)
        policy.update(overrides)
        plan = self.plan(sid, **policy)
        self.assertEqual(plan["state"], "READY")
        self.assertEqual(plan["counts"]["files"], len(sizes))
        self.assertEqual(plan["counts"]["logical_bytes"], sum(sizes.values()))
        self.assertEqual(self.plan(sid, **policy)["fingerprint"], plan["fingerprint"])
        groups = {}
        with Store(self.workspace) as store:
            for package in store.rows(
                "SELECT * FROM packages WHERE plan_id=? AND kind='data'", (plan["id"],)
            ):
                self.assertLessEqual(package["estimated_bytes"], policy["maximum"])
                paths = frozenset(
                    store.path(r[0])
                    for r in store.db.execute(
                        "SELECT node_id FROM owned_members WHERE plan_id=? AND package_id=?",
                        (plan["id"], package["id"]),
                    )
                )
                self.assertEqual(package["logical_bytes"], sum(sizes[x] for x in paths))
                groups[paths] = package
        self.assertCountEqual((x for group in groups for x in group), sizes.keys())
        return groups

    def test_new_plan_uses_zstd_unless_operator_chooses_otherwise(self):
        self.file("notes.txt", b"text")
        sid = self.scan()["snapshot_id"]

        def encodings(plan):
            rows = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            return [row["codec"] for row in rows if row["kind"] == "data"]

        def make(**options):
            return approved_call(
                self.app, "plan", {"snapshots": [sid], "policy": {"text_minimum": 1, **options}}
            )

        previous = make(codec="auto")
        self.assertEqual(encodings(previous), ["zstd"])
        self.assertEqual(encodings(make()), ["zstd"])
        self.assertEqual(encodings(make(codec="none")), ["none"])
        self.assertEqual(encodings(make(codec="gzip")), ["gzip"])
        self.assertEqual(encodings(previous), ["zstd"])

    def test_siblings_continue_toward_target_after_reaching_the_minimum(self):
        sizes = {"part-%02d/x" % i: 10000000 for i in range(38)}
        sizes["intact/a"] = 100000000
        groups = self.layout(sizes)
        self.assertIn(frozenset(["intact/a"]), groups)
        # Twenty 10 MB pieces would exceed the 200 MB target with TAR headers.
        self.assertEqual(sorted(len(g) for g in groups), [1, 19, 19])

    def test_nested_siblings_keep_the_same_locality_while_filling(self):
        sizes = {"volume/part-%02d/x" % i: 10000000 for i in range(38)}
        groups = self.layout(sizes, maximum=300000000)
        self.assertEqual(sorted(len(g) for g in groups), [19, 19])

    def test_explicit_target_keeps_filling_small_groups_across_nested_parents(self):
        sizes = {"tree/part-%02d/leaf/x" % i: 8000000 for i in range(26)}
        sizes["separate/intact"] = 104000000
        policy = dict(minimum=10000000, target=100000000, maximum=125000000, group_depth=3)
        # Without an explicit preference the original pairings stay reproducible.
        previous = self.layout(sizes, **policy)
        self.assertEqual(sorted(len(g) for g in previous), [1] + [2] * 13)
        planned = self.layout(sizes, target_slack=10, **policy)
        self.assertIn(frozenset(["separate/intact"]), planned)
        self.assertEqual(sorted(len(g) for g in planned), [1, 13, 13])
        self.assertTrue(all(p["estimated_bytes"] <= 110000000 for p in planned.values()))

    def test_filling_reserves_a_viable_tail_for_nested_groups(self):
        sizes = {"a/%02d/leaf/x" % i: 8000000 for i in range(27)}
        groups = self.layout(
            sizes,
            minimum=10000000,
            target=100000000,
            maximum=125000000,
            group_depth=3,
            target_slack=10,
        )
        self.assertEqual(sorted(len(g) for g in groups), [2, 12, 13])

    def test_residual_filling_checks_framing_and_reader_limits(self):
        from unittest.mock import patch
        from archivist import recovery

        sizes = {"a/%02d/leaf/x" % i: 8000000 for i in range(12)}
        policy = dict(
            minimum=10000000, target=48000000, maximum=48000000, group_depth=3, target_slack=20
        )
        groups = self.layout(sizes, **policy)
        self.assertEqual(sorted(len(g) for g in groups), [2, 5, 5])
        with patch.object(recovery, "payload_member_limit", return_value=3):
            limited = self.layout(sizes, **policy)
        self.assertEqual(sorted(len(g) for g in limited), [3, 3, 3, 3])

    def test_filled_plan_restores_from_a_frozen_offline_scan(self):
        from pathlib import Path
        from approval_helpers import reviewed_restore

        files = {"a/%02d/leaf/log" % i: bytes([i]) * 8000 for i in range(27)}
        for name, content in files.items():
            self.file(name, content)
        sid = self.scan()["snapshot_id"]
        detached = self.source.rename(self.base / "offline")
        plan = self.plan(
            sid,
            minimum=10000,
            target=130000,
            maximum=160000,
            group_depth=3,
            target_slack=10,
            codec="gzip",
        )
        page = self.app.call("packages", {"plan_id": plan["id"], "kind": "data"})
        self.assertTrue(plan["counts"]["exact_once"])
        self.assertLessEqual(page["total"], 3)
        self.assertTrue(
            all(
                10000 <= row["logical_bytes"] and row["estimated_bytes"] <= 143000
                for row in page["packages"]
            )
        )
        detached.rename(self.source)
        stage = Path(self.build(plan)["path"])
        self.source.rename(detached)
        dest = self.base / "restore"
        self.assertEqual(reviewed_restore(stage, dest)["state"], "RESTORED_VERIFIED")
        restored = dest / page["sources"][0]["namespace"]
        self.assertEqual(
            {
                p.relative_to(restored).as_posix(): p.read_bytes()
                for p in restored.rglob("*")
                if p.is_file()
            },
            files,
        )

    def test_root_and_88_bytes_join_nearest_under_target(self):
        groups = self.layout(
            {"root": 1420000, "misc/a": 342700000, "system/b": 88, "test/c": 135200000}
        )
        self.assertEqual(
            set(groups), {frozenset(["root", "system/b", "test/c"]), frozenset(["misc/a"])}
        )

    def test_88_mb_can_exceed_target(self):
        self.assertEqual(
            len(self.layout({"small/x": 88000000, "root": 2000000, "host/z": 150000000})), 1
        )

    def test_combine_siblings_first_and_preserve_healthy_projects(self):
        groups = self.layout({"a/x": 60000000, "b/y": 45000000, "c/z": 160000000, "d/k": 160000000})
        self.assertIn(frozenset(["a/x", "b/y"]), groups)
        self.assertEqual(len(groups), 3)

    def test_reopen_stranded_pool_without_breaking_individual_directories(self):
        groups = self.layout({"a/x": 40000000, "b/y": 30000000, "c/z": 354000000, "d/k": 364000000})
        self.assertEqual(set(groups), {frozenset(["a/x", "c/z"]), frozenset(["b/y", "d/k"])})

    def test_split_pool_preserves_room_for_its_remaining_units(self):
        groups = self.layout(
            {"a/x": 20000000, "b/x": 30000000, "c/x": 40000000, "d/x": 345000000, "e/x": 350000000}
        )
        self.assertEqual(set(groups), {frozenset(["a/x", "b/x", "d/x"]), frozenset(["c/x", "e/x"])})

    def test_explicit_threshold_and_zero_minimum(self):
        sizes = {"root": 10000000, "b/y": 45000000}
        self.assertEqual(len(self.layout(sizes, minimum=0)), 2)
        self.assertEqual(len(self.layout(sizes, merge_below=100)), 2)

    def test_small_group_explains_hard_limit(self):
        groups = self.layout({"root": 20000000, "large/x": 390000000})
        self.assertEqual(groups[frozenset(["root"])]["reason"], "SMALL_NO_CAPACITY")

    def test_incompatible_codec_and_empty_file(self):
        groups = self.layout({"empty": 0, "txt/a.txt": 150000000}, codec="auto", text_minimum=1)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[frozenset(["empty"])]["reason"], "SMALL_ENCODING")

    def test_charge_only_one_header_at_exact_ceiling(self):
        sizes = {"root": 1, "d/name": 1}
        self.assertEqual(len(self.layout(sizes, minimum=2, target=10000, maximum=16384)), 1)
        groups = self.layout({"root": 1, "d/name": 513}, minimum=1000, target=10000, maximum=16895)
        self.assertEqual(len(groups), 2)

    def test_pooled_tiny_tree_explains_source_and_keeps_empty_files(self):
        groups = self.layout({"empty": 0, "a/y": 1, "b/y": 2})
        self.assertEqual(len(groups), 1)
        self.assertEqual(next(iter(groups.values()))["reason"], "SMALL_SOURCE")
