"""Whole-folder assignment uses frozen graph edges, never string prefixes or live paths."""

from pathlib import Path
import shutil
import subprocess
import sys
from unittest import mock

from approval_helpers import approved_call
from archivist import group_edits, membership, planning, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem
from test_core import Fixture


class FolderEdits(Fixture):
    def rows(self, plan, kind="data"):
        return self.app.call("packages", {"plan_id": plan["id"], "kind": kind})["packages"]

    def paths(self, plan, package):
        return {
            r["path"]: r["id"]
            for r in self.app.call("members", {"plan_id": plan["id"], "package_id": package})[
                "rows"
            ]
        }

    def test_move_from_several_archives_then_standalone_restore_after_source_loss(self):
        contents = {
            "group/images/one": b"image",
            "group/notes/café": b"text",
            "group/zero": b"",
            "group-other/sibling": b"sibling",
            "dest/one": b"no collision",
        }
        for name, data in contents.items():
            self.file(name, data)
        (self.source / "group/empty").mkdir()
        base = self.plan(group_depth=2)
        before = self.rows(base)
        self.assertGreaterEqual(len(before), 5)
        dest = next(r["id"] for r in before if r["anchor"] == "dest")
        metadata = self.rows(base, "directories")[0]["id"]
        folders = self.paths(base, metadata)
        args = {
            "plan_id": base["id"],
            "codec_changes": {dest: {"codec": "zip-deflate"}},
            "move": {"node_ids": [folders["group"]], "target": dest},
        }
        self.source.rename(self.base / "offline")
        review = self.app.call("preflight_revise", args)
        self.assertEqual(review["movement"]["files"], 3)
        self.assertEqual(review["movement"]["logical_bytes"], 9)
        self.assertEqual(review["movement"]["codec"], "zip-deflate")
        child = self.app.call("revise", {**args, "approval": review["approval"]})
        self.assertEqual(self.rows(base), before)
        self.assertEqual(self.paths(child, metadata), folders)
        self.assertEqual(set(self.paths(child, dest)), set(contents) - {"group-other/sibling"})
        self.assertEqual(len(self.rows(child)), 2)
        self.assertTrue(child["counts"]["exact_once"])
        (self.base / "offline").rename(self.source)
        stage = Path(self.build(child)["path"])
        index = recovery.validate_kit(stage)["index"]
        host = self.base / "kit"
        shutil.copytree(stage, host)
        for path in (stage, self.source, self.workspace):
            shutil.rmtree(path)
        out = self.base / "out"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(host / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(host),
                "--to",
                str(out),
            ],
            capture_output=True,
            timeout=40,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        root = out / index["sources"][0]["namespace"]
        self.assertEqual(
            {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*")
                if p.is_file()
            },
            contents,
        )
        self.assertTrue((root / "group/empty").is_dir())

    def test_folder_exceptions_keep_locked_subtree_and_zero_byte_file_in_their_original_groups(
        self,
    ):
        for path, body in (
            ("group/frozen/one", b"locked"),
            ("group/frozen/two", b"locked2"),
            ("group/free/keep", b""),
            ("group/free/move", b"change"),
            ("group/other", b"also"),
            ("destination/file", b"previous"),
        ):
            self.file(path, body)
        base = self.plan(group_depth=2)
        folders = self.paths(base, self.rows(base, "directories")[0]["id"])
        groups = {row["anchor"]: row["id"] for row in self.rows(base)}
        locked = groups["group/frozen"]
        original = self.paths(base, locked)
        free = groups["group/free"]
        kept = self.paths(base, free)["group/free/keep"]
        target = groups["destination"]
        parent = approved_call(
            self.app, "revise", dict(plan_id=base["id"], lock=dict(packages=[locked], locked=True))
        )
        self.source.rename(self.base / "disconnected")
        args = dict(
            plan_id=parent["id"],
            move=dict(
                node_ids=[folders["group"]],
                target=target,
                keep_node_ids=[folders["group/frozen"], kept],
            ),
        )
        review = self.app.call("preflight_revise", args)
        move = review["movement"]
        self.assertEqual((move["files"], move["logical_bytes"]), (2, 10))
        self.assertEqual((move["kept"]["files"], move["kept"]["logical_bytes"]), (3, 13))
        child = self.app.call("revise", dict(args, approval=review["approval"]))
        self.assertEqual(child["provenance"]["movement"]["kept"], move["kept"])
        self.assertEqual(self.paths(child, locked), original)
        self.assertEqual(self.paths(child, free), {"group/free/keep": kept})
        self.assertEqual(
            set(self.paths(child, target)), {"destination/file", "group/free/move", "group/other"}
        )
        self.assertEqual(self.paths(child, self.rows(child, "directories")[0]["id"]), folders)
        self.assertTrue(child["counts"]["exact_once"])
        self.assertEqual(set(self.paths(parent, free)), {"group/free/keep", "group/free/move"})

    def test_exceptions_are_disjoint_descendants_and_approval_binds_each_exact_id(self):
        self.file("group/one/a")
        self.file("group/two/b")
        self.file("sibling/c")
        base = self.plan(group_depth=2)
        dirs = self.paths(base, self.rows(base, "directories")[0]["id"])
        group = dirs["group"]
        one = dirs["group/one"]
        two = dirs["group/two"]
        other = dirs["sibling"]
        file = next(
            self.paths(base, r["id"])["group/one/a"]
            for r in self.rows(base)
            if r["anchor"] == "group/one"
        )

        def request(keep):
            return dict(plan_id=base["id"], move=dict(node_ids=[group], keep_node_ids=keep))

        for code, keep in (
            ("MOVE_KEEP", []),
            ("MOVE_KEEP", [True]),
            ("MOVE_KEEP", [one, one]),
            ("MOVE_SCOPE", [other]),
            ("MOVE_SCOPE", [group]),
            ("MOVE_SCOPE", [dirs[""]]),
            ("MOVE_OVERLAP", [one, file]),
            ("MOVE_OVERLAP", [file, one]),
            ("MOVE_EMPTY", [one, two]),
        ):
            with self.subTest(keep=keep):
                self.assert_problem(code, "preflight_revise", request(keep))
        approval = self.app.call("preflight_revise", request([one]))["approval"]
        with self.assertRaises(Problem):
            self.app.call("revise", dict(request([two]), approval=approval))
        self.assertEqual(len(self.app.call("plans")), 1)
        child = self.app.call("revise", dict(request([one]), approval=approval))
        target = child["provenance"]["movement"]["target"]
        self.assertEqual(set(self.paths(child, target)), {"group/two/b"})

    def test_nested_selection_empty_folder_and_foreign_target_fail_before_save(self):
        self.file("aa/child/file")
        (self.source / "empty").mkdir()
        a, b = self.scan()["snapshot_id"], self.scan()["snapshot_id"]
        base = approved_call(self.app, "plan", {"snapshots": [a, b]})
        meta = next(p for p in self.rows(base, "directories") if p["snapshot_id"] == a)
        dirs = self.paths(base, meta["id"])
        other = next(p for p in self.rows(base) if p["snapshot_id"] == b)
        for code, ids, target in [
            ("MOVE_OVERLAP", [dirs["aa"], dirs["aa/child"]], None),
            ("MOVE_EMPTY", [dirs["empty"]], None),
            ("MOVE_SCOPE", [dirs["aa"]], other["id"]),
            ("MOVE_SCOPE", [dirs["aa"]], meta["id"]),
            ("MOVE", [dirs["aa"], dirs["aa"]], None),
        ]:
            self.assert_problem(
                code,
                "preflight_revise",
                {"plan_id": base["id"], "move": {"node_ids": ids, "target": target}},
            )
        self.assertEqual(len(self.app.call("plans")), 1)

    def test_deep_siblings_share_the_checked_ancestor_chain_only_for_this_review(self):
        depth = 96
        prefix = "D:\\team\\" + "folder\\" * depth
        listing = [[prefix + f"file-{i:04}", "1", "133000000000000000", "32"] for i in range(129)]
        sid = self.import_rows(listing)["snapshot_id"]
        base = self.plan(sid)
        with Store(self.workspace) as store:
            team = store.one("SELECT id FROM nodes WHERE name='team'")["id"]
            entries = [
                r[0] for r in store.db.execute("SELECT id FROM nodes WHERE kind='file' ORDER BY id")
            ]
            queries = 0

            def count(sql):
                nonlocal queries
                if "SELECT parent,name,kind FROM nodes" in sql:
                    queries += 1

            def review(keep):
                return planning.review_change(
                    store,
                    "revise",
                    {"plan_id": base["id"], "move": dict(node_ids=[team], keep_node_ids=keep)},
                )

            store.db.set_trace_callback(count)
            try:
                observed = review(entries[:-1])
            finally:
                store.db.set_trace_callback(None)
            self.assertGreater(queries, depth)
            self.assertLess(queries, len(entries) + 4 * depth)
            uncached = group_edits.PathCache(max_bytes=0)
            with mock.patch.object(group_edits, "PathCache", return_value=uncached):
                self.assertEqual(observed, review(entries[:-1]))
                self.assertFalse(uncached)
            self.assertEqual(observed["movement"]["files"], 1)
            self.assertEqual(observed["movement"]["kept"]["files"], 128)
            parent = store.one("SELECT parent FROM nodes WHERE id=?", (entries[0],))["parent"]
            with self.assertRaises(Problem) as conflict:
                review([*entries[:-1], parent])
            self.assertEqual(conflict.exception.code, "MOVE_OVERLAP")

    def test_large_exception_set_cancels_and_retries_without_losing_kept_members(self):
        listing = [[f"D:\\team\\file-{i:04}", "1", "133000000000000000", "32"] for i in range(1025)]
        sid = self.import_rows(listing)["snapshot_id"]
        base = self.plan(sid)
        with Store(self.workspace) as store:
            folder = store.one("SELECT id FROM nodes WHERE name='team'")["id"]
            ids = [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM nodes WHERE parent=? ORDER BY id", (folder,)
                )
            ]
            self.assertEqual(len(ids), 1025)
            move = dict(node_ids=[folder], keep_node_ids=ids[:1001])
            progress = Progress()
            real = membership.move

            def interrupt(*args):
                real(*args)
                progress.cancelled.set()
                progress.check()

            with mock.patch.object(membership, "move", side_effect=interrupt), self.assertRaises(
                Problem
            ) as error:
                planning.revise_plan(store, base["id"], progress, move=move)
            self.assertEqual(error.exception.code, "CANCELLED")
            self.assertEqual(store.one("SELECT COUNT(*) AS n FROM plans")["n"], 1)
            self.assertEqual(
                sum(len(b) for b in membership.folder_batches(store, folder, Progress())), 1025
            )
            child = planning.revise_plan(store, base["id"], Progress(), move=move)
            movement = child["provenance"]["movement"]
            self.assertEqual(movement["files"], 24)
            self.assertEqual(movement["kept"]["files"], 1001)
            self.assertTrue(child["counts"]["exact_once"])
            self.assertEqual(set(self.paths(child, movement["target"]).values()), set(ids[1001:]))

    def test_private_folder_picker_and_edit_reuse_the_disconnected_observation(self):
        self.file("folder/keep", b"one")
        self.file("folder/move", b"two")
        held = self.app.call("ram_plan", dict(root=str(self.source), retain=True))
        self.source.rename(self.base / "gone")
        args = {"plan_id": held["plan_ref"]}
        package = self.app.call("packages", dict(args, kind="directories"))["packages"][0]
        args["snapshot_id"] = package["snapshot_id"]
        root = self.app.call("browse", args)
        directory = root["rows"][0]["id"]
        items = self.app.call("browse", dict(args, node_id=directory))
        keep = next(row["id"] for row in items["rows"] if row["name"] == "keep")
        revised = approved_call(
            self.app,
            "revise",
            dict(plan_id=held["plan_ref"], move={"node_ids": [directory], "keep_node_ids": [keep]}),
        )
        groups = self.app.call("packages", dict(plan_id=revised["plan_ref"], kind="data"))
        self.assertEqual([p["file_count"] for p in groups["packages"]], [1, 1])
        self.assertEqual(self.app.call("plans"), [])

    def test_multibatch_cancel_rolls_back_and_retry_splits_only_selected_folder(self):
        # Interleave the scanned identities and leave holes between each pair.
        listing = [
            [f"D:\\{d}\\file-{i:03}", "1", "133000000000000000", "32"]
            for i in range(32)
            for d in ("a", "ab")
        ]
        sid = self.import_rows(listing)["snapshot_id"]
        base = self.plan(sid, codec="gzip", level=7, minimum=1000000)
        meta = self.rows(base, "directories")[0]["id"]
        args = {"node_ids": [self.paths(base, meta)["a"]]}
        real = membership.move
        progress = Progress()
        batches = []

        def cancel(*values):
            real(*values)
            batches.append(len(values[-2]))
            if len(batches) == 2:
                progress.cancelled.set()
                progress.check()

        with Store(self.workspace) as store, mock.patch.object(membership, "MAX_SPAN", 8):
            with mock.patch.object(membership, "move", side_effect=cancel), self.assertRaisesRegex(
                Problem, "cancelled"
            ):
                planning.revise_plan(store, base["id"], progress, move=args)
            self.assertEqual(batches, [8, 8])
            self.assertEqual(store.one("SELECT count(*) AS n FROM plans")["n"], 1)
            child = planning.revise_plan(store, base["id"], Progress(), move=args)
        target = child["provenance"]["movement"]["target"]
        row = next(r for r in self.rows(child) if r["id"] == target)
        self.assertEqual((row["codec"], row["level"], row["file_count"]), ("gzip", 7, 32))
        self.assertEqual(set(self.paths(child, target)), {f"a/file-{i:03}" for i in range(32)})
