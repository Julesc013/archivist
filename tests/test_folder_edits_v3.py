"""Whole-folder assignment uses frozen graph edges, never string prefixes or live paths."""

from pathlib import Path
import shutil
import subprocess
import sys
from unittest import mock

from approval_helpers import approved_call
from archivist import membership, planning, recovery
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
