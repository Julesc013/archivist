"""Archive-to-archive conversion uses accepted evidence and the ordinary writer."""

import base64
from contextlib import contextmanager
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from approval_helpers import approved_call
from test_core import Fixture
from archivist import artifacts, capacity, conversion, conversion_cache, recovery
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import canonical, hash_file, Problem


class Conversion(Fixture):
    def seed(self, hashed=False):
        self.files = {
            "Docs/日本語.txt": b"paper" * 230000,
            "Docs/empty": b"",
            "Media/opaque": hashlib.shake_256(b"film").digest(140030),
            "Box/old": b"1" * 1200,
            "Copy/note": b"preserve",
        }
        for name, content in self.files.items():
            self.file(name, content)
        (self.source / "Empty").mkdir()
        self.initial = self.plan(self.scan(hash_files=hashed)["snapshot_id"])
        self.ids = {
            p["anchor"]: p["id"]
            for p in self.app.call("packages", {"plan_id": self.initial["id"]})["packages"]
            if p["kind"] == "data"
        }
        self.mixed = self.revise(self.initial, ["7z-lzma2", "7z-copy", "zip-deflate", "gzip"])
        self.parent = Path(self.build(self.mixed)["path"])
        self.child = self.revise(self.mixed, ["zip-deflate", "gzip", "7z-lzma2", "7z-copy"])
        self.output = self.base / "repacked"
        self.args = dict(
            plan_id=self.child["id"], output=str(self.output), from_archive=str(self.parent)
        )

    def revise(self, plan, codecs):
        changes = {
            self.ids[anchor]: dict(codec=codec)
            for anchor, codec in zip(("Docs", "Media", "Box", "Copy"), codecs)
        }
        return approved_call(self.app, "revise", dict(plan_id=plan["id"], codec_changes=changes))

    def test_conversion_alone_restores_all_content(self):
        self.seed()
        before = {p: hash_file(p) for p in self.parent.rglob("*") if p.is_file()}
        self.source.rename(self.base / "offline")
        with patch.object(artifacts, "regular_source", side_effect=AssertionError), patch.object(
            artifacts, "directory_stat", side_effect=AssertionError
        ):
            review = self.app.call("preflight_build", self.args)
            self.assertEqual(review["conversion"]["original_payload_passes"], 0)
            result = self.app.call("build", dict(self.args, approval=review["approval"]))
            self.assertEqual(result["state"], "COMPLETE")
        self.assertEqual(before, {p: hash_file(p) for p in self.parent.rglob("*") if p.is_file()})
        index = recovery.validate_kit(self.output)["index"]
        parent = recovery.validate_kit(self.parent)
        self.assertEqual(index["converted_from"]["catalogue_sha256"], parent["catalogue_sha256"])
        for ref in index["packages"]:
            receipt, _, _ = recovery.validate_receipt(self.output, ref)
            prior = next(
                x for x in parent["index"]["packages"] if x["package_id"] == ref["package_id"]
            )
            for k in ("artifact_sha256", "receipt_sha256"):
                self.assertEqual(receipt["converted_from"][k], prior[k])
            self.assertNotIn("path", receipt["converted_from"])
        self.restore_without_parent(index)

    def restore_without_parent(self, index):
        self.parent.rename(self.base / "detached")
        self.workspace.rename(self.base / "gone")
        saved = self.base / "restored"
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(self.output / "RESTORE.py"),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
                str(self.output),
                "--to",
                str(saved),
            ],
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        root = saved / index["sources"][0]["namespace"]
        self.assertTrue((root / "Empty").is_dir())
        self.assertEqual(
            {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*")
                if p.is_file()
            },
            self.files,
        )

    def test_wrong_snapshot_unknown_set_and_overlapping_outputs(self):

        self.seed()
        for output in (self.parent, self.parent / "new"):
            self.assert_problem(
                "CONVERSION_OVERLAP", "preflight_build", dict(self.args, output=str(output))
            )
        self.assert_problem(
            "OUTPUT_OVERLAP", "preflight_build", dict(self.args, output=str(self.base))
        )
        new = self.plan()
        self.assert_problem(
            "CONVERSION_SOURCE", "preflight_build", dict(self.args, plan_id=new["id"])
        )
        with patch("archivist.build_history.latest", return_value=None):
            self.assert_problem("CONVERSION_HISTORY", "preflight_build", self.args)
        self.assertFalse(self.output.exists())

    def moved(self, target, name="日本語.txt"):
        with Store(self.workspace) as store:
            node = store.one("SELECT id FROM nodes WHERE name=?", (name,))["id"]
        moved = approved_call(
            self.app,
            "revise",
            dict(plan_id=self.child["id"], move={"node_ids": [node], "target": target}),
        )
        return dict(self.args, plan_id=moved["id"])

    def test_move_between_two_formats_counts_repeated_reads_and_survives_resume(self):
        self.seed()
        docs, other = self.ids["Docs"], self.ids["Copy"]
        args = self.moved(other)
        self.source.rename(self.base / "offline")
        reads = self.app.call("preflight_build", args)["conversion_reads"]
        self.assertEqual(reads["repartitioned"], {docs: [docs], other: sorted([docs, other])})
        self.assertEqual(reads["repeated_inputs"], {docs: 2})
        self.assertEqual(reads["maximum_passes_per_input"], 4)
        inputs = {
            r["package_id"]: r for r in recovery.validate_kit(self.parent)["index"]["packages"]
        }
        self.assertEqual(
            reads["input_payload_bytes_upper"],
            2 * (sum(i["actual_bytes"] for i in inputs.values()) + inputs[docs]["actual_bytes"]),
        )
        partial = approved_call(self.app, "build", dict(args, packages=[docs]))
        self.assertEqual(partial["state"], "PARTIAL_PLAN")
        before = recovery.validate_kit(self.output)["index"]["packages"]
        with patch.object(artifacts, "regular_source", side_effect=AssertionError), patch.object(
            artifacts, "directory_stat", side_effect=AssertionError
        ):
            complete = approved_call(self.app, "build", args)
        self.assertEqual(complete["state"], "COMPLETE")
        index = recovery.validate_kit(self.output)["index"]
        self.assertTrue(all(r in index["packages"] for r in before))
        receipt, _, _ = recovery.validate_receipt(
            self.output, next(r for r in index["packages"] if r["package_id"] == other)
        )
        self.assertEqual(
            receipt["converted_from"]["inputs"],
            [
                {k: inputs[p][k] for k in ("package_id", "receipt_sha256", "artifact_sha256")}
                for p in sorted((docs, other))
            ],
        )
        self.restore_without_parent(index)

    def test_split_to_new_package_and_verify_remainder_even_after_last_selected_member(self):
        self.seed(hashed=True)
        args = self.moved(None, "empty")
        self.source.rename(self.base / "offline")
        routes = self.app.call("preflight_build", args)["conversion_reads"]["repartitioned"]
        (target,) = set(routes) - {self.ids["Docs"]}
        args["packages"] = [target]
        with patch.object(
            conversion, "_verify_input", side_effect=Problem("INVALID", "input mismatch")
        ):
            self.assert_approved_problem("INVALID", "build", args)
        self.assertFalse((self.output / "ARCHIVE.json").exists())
        self.assertFalse(list(self.output.rglob("receipt.json")))
        args.pop("packages")
        self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_limit_admits_six_interleaved_groups_with_four_decoders(self):
        self.files = {
            "group-%d/member-%d" % (i, j): bytes([i, j]) * 7 for i in range(6) for j in range(6)
        }
        for name, contents in self.files.items():
            self.file(name, contents)
        (self.source / "Empty").mkdir()
        plan = self.plan(codec="gzip")
        ids = {
            p["anchor"]: p["id"]
            for p in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if p["kind"] == "data"
        }
        # Directory enumeration order varies by host. Pick the group that
        # finishes first, keep its last file, and give one earlier file to
        # every other group. All six intervals include that last ordinal.
        positions = {name: [] for name in ids}
        with Store(self.workspace) as store:
            for row in store.rows("SELECT * FROM nodes WHERE kind='file' ORDER BY id"):
                positions[store.observed_path(row).split("/")[0]].append(row["id"])
        self.assertEqual(len(positions), 6)
        first = min(positions, key=lambda name: positions[name][-1])
        others = sorted(set(ids) - {first})
        for node, target in zip(positions[first][:-1], others):
            plan = approved_call(
                self.app,
                "revise",
                dict(
                    plan_id=plan["id"],
                    move={"node_ids": [node], "target": ids[target]},
                ),
            )
        self.parent = Path(self.build(plan)["path"])
        self.source.rename(self.base / "offline")
        merged = approved_call(
            self.app, "revise", dict(plan_id=plan["id"], merge=list(ids.values()))
        )
        self.output = self.base / "merged"
        args = dict(plan_id=merged["id"], from_archive=str(self.parent), output=str(self.output))
        self.assert_problem("CONVERSION_FAN_IN", "preflight_build", args)
        args["conversion_scratch"] = 1
        error = self.assert_problem("CONVERSION_SCRATCH", "preflight_build", args)
        args["conversion_scratch"] = error.detail["required_bytes"]
        review = self.app.call("preflight_build", args)
        reads = review["conversion_reads"]
        self.assertEqual(reads["maximum_simultaneous_inputs"], 4)
        self.assertEqual(reads["scratch"]["maximum_open_manifests"], 6)
        self.assertEqual(len(reads["scratch"]["inputs"]), 2)
        self.assertEqual(reads["scratch"]["bytes"], args["conversion_scratch"])
        self.assert_problem(
            "APPROVAL", "build", dict(args, conversion_scratch=4096, approval=review["approval"])
        )
        live = peak = 0
        original = recovery.decoded_members

        @contextmanager
        def counted(*values):
            nonlocal live, peak
            live += 1
            peak = max(live, peak)
            try:
                with original(*values) as members:
                    yield members
            finally:
                live -= 1

        with patch.object(recovery, "decoded_members", counted):
            self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.assertEqual(peak, 4)
        self.assertEqual(live, 0)
        self.assertEqual(list(self.workspace.glob("archivist-conversion-*")), [])
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_scratch_reuses_one_decode_across_a_split_and_is_removed_before_completion(self):
        self.seed()
        args = self.moved(self.ids["Copy"])
        self.source.rename(self.base / "offline")
        before = self.app.call("preflight_build", args)["conversion_reads"]
        args["conversion_scratch"] = 1150000
        reads = self.app.call("preflight_build", args)["conversion_reads"]
        scratch = reads["scratch"]
        self.assertEqual(scratch["inputs"], [self.ids["Docs"]])
        self.assertEqual(scratch["bytes"], 1150000)
        self.assertEqual(reads["maximum_passes_per_input"], 2)
        self.assertGreater(scratch["archive_read_bytes_saved"], 0)
        self.assertEqual(
            reads["input_payload_bytes_upper"] + scratch["archive_read_bytes_saved"],
            before["input_payload_bytes_upper"],
        )
        original = recovery.decoded_members
        parents = []

        @contextmanager
        def counted(artifact, manifest, receipt, progress):
            if self.parent in artifact.parents:
                parents.append(receipt["package_id"])
            with original(artifact, manifest, receipt, progress) as rows:
                yield rows

        with patch.object(recovery, "decoded_members", counted):
            self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.assertEqual(parents.count(self.ids["Docs"]), 1)
        self.assertEqual(list(self.workspace.glob("archivist-conversion-*")), [])
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_scratch_limits_shared_volume_cancellation_and_retry(self):
        self.seed()
        for value in (-1, True, 3.5, 2**63):
            self.assert_problem(
                "CONVERSION_SCRATCH", "preflight_build", dict(self.args, conversion_scratch=value)
            )
        args = dict(self.moved(self.ids["Copy"]), conversion_scratch=1150000)
        self.source.rename(self.base / "offline")
        review = self.app.call("preflight_build", args)
        scratch = review["conversion_reads"]["scratch"]
        limit = review["estimated_required_bytes"]
        with patch.object(conversion_cache.shutil, "disk_usage") as usage:
            usage.return_value.free = limit + scratch["bytes"] - 1
            with self.assertRaises(Problem) as caught:
                conversion_cache.check_space(scratch, self.base, limit)
            self.assertEqual(caught.exception.code, "CONVERSION_SPACE")
            self.assertEqual(caught.exception.detail["shared_staging_bytes"], limit)
        progress = Progress()

        def cancel():
            if progress.name.startswith("Decode input ") and progress.done:
                return "CANCEL"
            return None

        progress.control_poll = cancel
        with self.assertRaises(Problem) as caught:
            approved_call(self.app, "build", args, progress)
        self.assertEqual(caught.exception.code, "CANCELLED")
        self.assertEqual(list(self.workspace.glob("archivist-conversion-*")), [])
        self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_changed_cache_fails_and_a_fresh_review_can_resume(self):
        self.seed()
        args = dict(self.moved(self.ids["Copy"]), conversion_scratch=1150000)
        self.source.rename(self.base / "offline")
        replay = conversion_cache.replay

        def corrupt(stream, start, length, rows):
            stream.seek(start)
            stream.write(b"X")
            yield from replay(stream, start, length, rows)

        with patch.object(conversion_cache, "replay", corrupt):
            self.assert_approved_problem("CONVERSION_CONTENT", "build", args)
        self.assertEqual(list(self.workspace.glob("archivist-conversion-*")), [])
        self.assertEqual(
            json.loads((self.output / "BUILD.json").read_text())["state"], "INTERRUPTED"
        )
        self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_merge_four_distinct_mixed_inputs_with_one_decoder(self):
        self.seed()
        ids = list(self.ids.values())
        merged = approved_call(
            self.app,
            "revise",
            dict(
                plan_id=self.child["id"],
                compression={"packages": "all", "codec": "gzip"},
                merge=ids,
            ),
        )
        args = dict(self.args, plan_id=merged["id"])
        self.source.rename(self.base / "offline")
        with patch.object(conversion, "MAX_INPUTS", 1):
            self.assertEqual(approved_call(self.app, "build", args)["state"], "COMPLETE")
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def test_many_sequential_packages_do_not_keep_their_readers_open(self):
        self.files = {
            "dir-%02d/file-%02d" % (d, f): bytes([d, f]) * 97 for d in range(12) for f in range(3)
        }
        for name, content in self.files.items():
            self.file(name, content)
        (self.source / "Empty").mkdir()
        original = self.plan(codec="gzip")
        self.parent = Path(self.build(original)["path"])
        self.source.rename(self.base / "offline")
        ids = [
            p["id"]
            for p in self.app.call("packages", {"plan_id": original["id"]})["packages"]
            if p["kind"] == "data"
        ]
        self.assertEqual(len(ids), 12)
        merged = approved_call(self.app, "revise", dict(plan_id=original["id"], merge=ids[::-1]))
        self.output = self.base / "repacked"
        args = dict(plan_id=merged["id"], output=str(self.output), from_archive=str(self.parent))
        review = self.app.call("preflight_build", args)
        self.assertEqual(review["conversion_reads"]["maximum_simultaneous_inputs"], 1)
        extra = review["conversion_reads"]["receipt_lineage_bytes"]
        self.assertEqual(
            review["capacity_breakdown"]["receipt_bytes"],
            len(extra) * capacity.RECEIPT_ESTIMATE_BYTES + sum(extra.values()),
        )
        with patch.object(
            capacity, "RECEIPT_ESTIMATE_BYTES", recovery.MAX_JSON - max(extra.values()) + 1
        ):
            self.assert_problem("RECEIPT_LIMIT", "preflight_build", args)
        self.assertFalse(self.output.exists())
        real = conversion.members
        active = set()
        seen = []

        @contextmanager
        def tracked(binding, ref, progress):
            self.assertFalse(active)
            key = ref["package_id"]
            active.add(key)
            seen.append(key)
            try:
                with real(binding, ref, progress) as rows:
                    yield rows
            finally:
                active.remove(key)

        with patch.object(conversion, "members", tracked):
            self.assertEqual(
                self.app.call("build", dict(args, approval=review["approval"]))["state"], "COMPLETE"
            )
        self.assertFalse(active)
        self.assertCountEqual([k for k in seen if k in ids], ids)
        index = recovery.validate_kit(self.output)["index"]
        for ref in index["packages"]:
            receipt, _, _ = recovery.validate_receipt(self.output, ref)
            full = len(canonical(receipt))
            receipt.pop("converted_from")
            self.assertEqual(extra[ref["package_id"]], full - len(canonical(receipt)))
        self.restore_without_parent(index)

    def test_changed_membership_requires_all_contributing_input_receipts(self):
        self.seed()
        partial = self.base / "incomplete"
        self.build(self.mixed, output=str(partial), packages=[self.ids["Copy"]])
        args = self.moved(self.ids["Copy"])
        args.update(from_archive=str(partial), packages=[self.ids["Copy"]])
        self.assert_problem("CONVERSION_MISSING", "preflight_build", args)
        self.assertFalse(self.output.exists())

    def test_validate_skipped_payload_and_trailing_members_before_finishing_a_split(self):
        # Deliver only the centre item. A bad final input must prevent
        # publication even after the writer has consumed all selected bytes.
        progress = Progress()
        for damaged in (1, 3):
            rows = iter(
                (
                    {"size": 1, "sha256": hashlib.sha256(b"x").hexdigest()},
                    io.BytesIO(b"y" if i == damaged else b"x"),
                )
                for i in (1, 2, 3)
            )
            selected = conversion._merge(
                ((i, "A") for i in (1, 2, 3)), iter([{"id": 2}]), {"A": rows}, progress
            )
            with self.assertRaisesRegex(Problem, "Unselected input"):
                if damaged == 3:
                    self.assertEqual(next(selected)[1].read(), b"x")
                next(selected)

    def test_many_interleaved_members_and_a_whole_subtree_keep_their_recorded_names(self):
        self.files = {"root/subtree/file-%03d" % i: str(i).encode() for i in range(127)}
        self.files.update({"root/left": b"left", "other/right": b"right"})
        for name, data in self.files.items():
            self.file(name, data)
        (self.source / "Empty").mkdir()
        parent = self.plan()
        ids = {
            p["anchor"]: p["id"]
            for p in self.app.call("packages", {"plan_id": parent["id"]})["packages"]
            if p["kind"] == "data"
        }
        with Store(self.workspace) as store:
            files = [
                r[0]
                for r in store.db.execute(
                    "SELECT id FROM nodes WHERE name LIKE 'file-%' ORDER BY id"
                )
            ]
            folder = store.one("SELECT id FROM nodes WHERE name='subtree'")["id"]
        fragmented = approved_call(
            self.app,
            "revise",
            dict(plan_id=parent["id"], move={"node_ids": files[::2], "target": ids["other"]}),
        )
        self.parent = Path(self.build(fragmented)["path"])
        self.source.rename(self.base / "unplugged")
        subtree = approved_call(
            self.app,
            "revise",
            dict(plan_id=fragmented["id"], move={"node_ids": [folder], "target": None}),
        )
        self.output = self.base / "new"
        args = dict(plan_id=subtree["id"], from_archive=str(self.parent), output=str(self.output))
        with patch.object(conversion, "MAX_INPUTS", 1):
            self.assert_problem("CONVERSION_FAN_IN", "preflight_build", args)
        self.assertFalse(self.output.exists())
        self.assertEqual(
            self.app.call("preflight_build", args)["conversion_reads"][
                "maximum_simultaneous_inputs"
            ],
            2,
        )
        out = self.build(subtree, from_archive=str(self.parent), output=str(self.output))
        self.assertEqual(out["state"], "COMPLETE")
        self.restore_without_parent(recovery.validate_kit(self.output)["index"])

    def separate_inputs(self):
        self.seed()
        self.north = self.base / "north"
        self.south = self.base / "south"
        for path, names in [(self.north, ["Docs", "Media"]), (self.south, ["Copy", "Box"])]:
            part = self.build(self.mixed, output=str(path), packages=[self.ids[n] for n in names])
            self.assertEqual(part["state"], "PARTIAL_PLAN")
        self.parent.rename(self.base / "not-in-scope")
        self.parent = self.north
        self.source.rename(self.base / "unplugged")
        return [str(self.north), str(self.south)]

    def test_cross_location_move_resume_and_restore_without_any_input(self):
        paths = self.separate_inputs()
        other = self.ids["Copy"]
        docs = self.ids["Docs"]
        args = dict(self.moved(other), from_archive=paths)
        review = self.app.call("preflight_build", args)
        self.assertEqual(review["conversion_reads"]["input_locations"][docs], 0)
        self.assertEqual(review["conversion_reads"]["input_locations"][other], 1)
        self.assertEqual(review["conversion_reads"]["repeated_inputs"], {docs: 2})
        self.assert_problem(
            "APPROVAL", "build", dict(args, from_archive=paths[::-1], approval=review["approval"])
        )
        self.assertFalse(self.output.exists())
        part = approved_call(self.app, "build", dict(args, packages=[other]))
        self.assertEqual(part["state"], "PARTIAL_PLAN")
        resume = self.app.call("build_resume", dict(build_id=part["build_id"]))
        self.assertEqual(resume["from_archive"], paths)
        previous = recovery.validate_kit(self.output)["index"]
        self.assert_problem(
            "CONVERSION_RESUME", "preflight_build", dict(args, from_archive=paths[::-1])
        )
        self.south.rename(self.base / "detached-other")
        self.assert_problem("MISSING_PATH", "preflight_build", args)
        self.assertEqual(previous, recovery.validate_kit(self.output)["index"])
        (self.base / "detached-other").rename(self.south)
        result = approved_call(self.app, "build", args)
        self.assertEqual(result["state"], "COMPLETE")
        index = recovery.validate_kit(self.output)["index"]
        self.assertTrue(all(i in index["packages"] for i in previous["packages"]))
        digs = [recovery.validate_kit(Path(path))["catalogue_sha256"] for path in paths]
        self.assertEqual([p["catalogue_sha256"] for p in index["converted_from"]["sets"]], digs)
        ref = next(r for r in index["packages"] if r["package_id"] == other)
        receipt, _, _ = recovery.validate_receipt(self.output, ref)
        self.assertEqual(
            {r["package_id"]: r["catalogue_sha256"] for r in receipt["converted_from"]["inputs"]},
            {docs: digs[0], other: digs[1]},
        )
        self.assertNotIn(str(self.base), str(receipt["converted_from"]))
        self.south.rename(self.base / "detached-other")
        self.restore_without_parent(index)

    def split_parents(self, *, include_empty=True, overlap=False):
        self.seed()
        # Each revision adds a different file under the same new package ID.
        north = self.moved(None, "empty")["plan_id"]
        south = self.moved(None, "note")["plan_id"]
        added = []
        paths = []
        for revision, names in [(north, ["Docs"]), (south, ["Box", "Media"])]:
            rows = self.app.call("packages", dict(plan_id=revision, kind="data"))["packages"]
            (new,) = {r["id"] for r in rows} - set(self.ids.values())
            added.append(new)
            packages = [self.ids[n] for n in names]
            if revision == south or include_empty:
                packages.append(new)
            if overlap:
                if revision == south:
                    packages.remove(self.ids["Box"])
                    packages.append(self.ids["Docs"])
                else:
                    packages.append(self.ids["Box"])
            path = str(self.base / ("part-" + revision))
            out = approved_call(
                self.app, "build", dict(plan_id=revision, output=path, packages=packages)
            )
            self.assertEqual(out["state"], "PARTIAL_PLAN")
            paths.append(path)
        self.assertEqual(*added)
        self.source.rename(self.base / "offline")
        self.parent.rename(self.base / "other-sets")
        self.parent = Path(paths[0])
        return paths, [north, south], added[0]

    def test_two_parent_revisions_disambiguate_package_ids_and_restore_independently(self):
        paths, plans, added = self.split_parents()
        other = self.ids["Copy"]
        args = dict(self.moved(other), from_archive=paths)
        with patch.object(artifacts, "regular_source", side_effect=AssertionError), patch.object(
            artifacts, "directory_stat", side_effect=AssertionError
        ), patch.object(conversion, "members", side_effect=AssertionError):
            review = self.app.call("preflight_build", args)
        self.assertEqual(review["conversion"]["parent"]["plan_ids"], plans)
        reads = review["conversion_reads"]
        for position, plan in enumerate(plans):
            self.assertEqual(reads["input_locations"][plan + "/" + added], position)
        self.assertEqual(len(reads["repartitioned"][other]), 2)
        self.assertEqual(review["conversion"]["original_payload_passes"], 0)
        self.assert_problem(
            "APPROVAL", "build", dict(args, from_archive=paths[::-1], approval=review["approval"])
        )
        partial = approved_call(self.app, "build", dict(args, packages=[other]))
        self.assertEqual(partial["state"], "PARTIAL_PLAN")
        resume = self.app.call("build_resume", dict(build_id=partial["build_id"]))
        self.assertEqual(resume["from_archive"], paths)
        self.assert_problem(
            "CONVERSION_RESUME", "preflight_build", dict(args, from_archive=paths[::-1])
        )
        before = recovery.validate_kit(self.output)["index"]["packages"]
        result = approved_call(self.app, "build", args)
        self.assertEqual(result["state"], "COMPLETE")
        index = recovery.validate_kit(self.output)["index"]
        self.assertTrue(all(item in index["packages"] for item in before))
        self.assertEqual(index["converted_from"]["plan_ids"], plans)
        ref = next(r for r in index["packages"] if r["package_id"] == other)
        receipt, _, _ = recovery.validate_receipt(self.output, ref)
        evidence = receipt["converted_from"]["inputs"]
        self.assertEqual({r["plan_id"] for r in evidence}, set(plans))
        self.assertEqual(
            {r["catalogue_sha256"] for r in evidence},
            {recovery.validate_kit(Path(p))["catalogue_sha256"] for p in paths},
        )
        self.assertNotIn(str(self.base), str(receipt["converted_from"]))
        Path(paths[1]).rename(self.base / "removed-south")
        self.restore_without_parent(index)

    def test_distinct_plans_refuse_a_missing_empty_member_before_payload_reads(self):
        paths, _, _ = self.split_parents(include_empty=False)
        with patch.object(conversion, "members", side_effect=AssertionError):
            self.assert_problem(
                "CONVERSION_MISSING", "preflight_build", dict(self.args, from_archive=paths)
            )
        self.assertFalse(self.output.exists())

    def test_distinct_plans_refuse_partial_overlap_before_payload_reads(self):
        paths, _, _ = self.split_parents(overlap=True)
        with patch.object(conversion, "members", side_effect=AssertionError):
            self.assert_problem(
                "CONVERSION_PLAN", "preflight_build", dict(self.args, from_archive=paths)
            )
        self.assertFalse(self.output.exists())

    def test_combining_inputs_refuses_overlapping_plans_conflicts_and_repeated_paths(self):
        self.seed()
        self.assert_problem("CONVERSION_PATH", "preflight_build", dict(self.args, from_archive=[]))
        self.assert_problem(
            "CONVERSION_OVERLAP",
            "preflight_build",
            dict(self.args, from_archive=[str(self.parent)] * 2),
        )
        other = self.base / "earlier"
        self.build(self.initial, output=str(other))
        self.assert_problem(
            "CONVERSION_PLAN",
            "preflight_build",
            dict(self.args, from_archive=[str(self.parent), str(other)]),
        )
        # A second set has the same observations and memberships. Force a
        # conflicting manifest digest in the comparison
        # after both sealed input catalogues have been independently checked.
        part = self.base / "same-plan"
        self.build(self.mixed, output=str(part), packages=[self.ids["Copy"]])
        args = dict(self.args, from_archive=[str(self.parent), str(part)])
        self.assertTrue(
            all(
                i == 0
                for i in self.app.call("preflight_build", args)["conversion_reads"][
                    "input_locations"
                ].values()
            )
        )
        real = conversion._receipt

        def different(location, ref):
            receipt = real(location, ref)
            if location["path"] == str(part) and ref["package_id"] == self.ids["Copy"]:
                receipt["manifest_sha256"] = "a" * 64
            return receipt

        with patch.object(conversion, "_receipt", different):
            self.assert_problem("CONVERSION_CONFLICT", "preflight_build", args)
        self.assertFalse(self.output.exists())

    def test_secondary_input_damage_prevents_publication_of_merged_output(self):
        paths = self.separate_inputs()
        target = self.ids["Copy"]
        args = dict(self.moved(target), from_archive=paths, packages=[target])
        review = self.app.call("preflight_build", args)
        references = recovery.validate_kit(self.south)["index"]["packages"]
        ref = next(r for r in references if r["package_id"] == target)
        _, artifact, _ = recovery.validate_receipt(self.south, ref)
        data = artifact.read_bytes()
        artifact.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaisesRegex((Problem, recovery.RecoveryError), "Archive checksum"):
            self.app.call("build", dict(args, approval=review["approval"]))
        self.assertFalse((self.output / "ARCHIVE.json").exists())
        self.assertFalse((self.output / ref["receipt"]).exists())
        artifact.write_bytes(data)
        self.assertEqual(approved_call(self.app, "build", args)["state"], "PARTIAL_PLAN")

    def assert_replay_input(self, operation, expected):
        self.assertTrue(operation["command"]["copyable"], operation["blockers"])
        self.assertEqual(operation["arguments"]["from_archive"], expected)
        variants = operation["command"]["alternatives"]
        # Compare decoded transport arguments. JSON escapes Windows separators
        # and non-ASCII characters even when no shell quoting is involved.
        for shell in ("posix", "powershell"):
            with self.subTest(shell=shell):
                argv = variants[shell]["argv"]
                if shell == "powershell":
                    self.assertEqual(argv[-2], "--intent-base64")
                    data = base64.urlsafe_b64decode(argv[-1])
                else:
                    self.assertEqual(argv[-2], "--intent-json")
                    data = argv[-1]
                arguments = json.loads(data)["arguments"]
                self.assertEqual(arguments["from_archive"], expected)
                self.assertEqual(
                    arguments.get("conversion_scratch"),
                    operation["arguments"].get("conversion_scratch"),
                )

    def test_multilocation_replay_job_freeze_and_repeated_cli_input(self):
        from archivist import jobs

        paths = self.separate_inputs()
        args = dict(self.args, from_archive=paths)
        description = self.app.describe_operation("build", args)
        self.assert_replay_input(description, paths)
        relative = dict(args, from_archive=["disk1", "disk2"])
        jobs._freeze_paths("build", relative)
        self.assertEqual(
            relative["from_archive"], [str(Path.cwd() / p) for p in ["disk1", "disk2"]]
        )
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "build",
                self.child["id"],
                "--output",
                str(self.output),
                "--from-archive",
                paths[0],
                "--from-archive",
                paths[1],
                "--yes",
            ],
            cwd=self.base,
            timeout=60,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-1300:] + proc.stdout[-500:])
        self.assertEqual(recovery.validate_kit(self.output)["index"]["scope"], "COMPLETE_PLAN")

    def test_input_bytes_must_still_match_at_execution(self):
        self.seed()
        review = self.app.call("preflight_build", self.args)
        first = review["packages"][0]
        ref = next(
            r
            for r in recovery.validate_kit(self.parent)["index"]["packages"]
            if r["package_id"] == first
        )
        _, artifact, _ = recovery.validate_receipt(self.parent, ref)
        data = artifact.read_bytes()
        artifact.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        with self.assertRaisesRegex((Problem, recovery.RecoveryError), "Archive checksum"):
            self.app.call("build", dict(self.args, approval=review["approval"]))
        self.assertFalse((self.output / "ARCHIVE.json").exists())
        self.assertFalse(list(self.output.rglob("receipt.json")))

    def test_partial_publish_then_interrupt_reverify_and_resume_from_same_archive(self):
        self.seed(hashed=True)
        args = dict(self.args, packages=[self.ids["Docs"]])
        result = approved_call(self.app, "build", args)
        self.assertEqual(result["state"], "PARTIAL_PLAN")
        earlier = recovery.validate_kit(self.output)["index"]["packages"]
        resume = self.app.call("build_resume", {"build_id": result["build_id"]})
        self.assertEqual(resume["from_archive"], str(self.parent))
        self.assert_problem(
            "CONVERSION_RESUME",
            "preflight_build",
            dict(plan_id=self.child["id"], output=str(self.output)),
        )
        self.source.rename(self.base / "unplugged")
        with patch.object(artifacts, "publish_bundle", side_effect=Problem("STOP", "interrupted")):
            self.assert_approved_problem(
                "STOP", "build", dict(self.args, packages=[self.ids["Media"]])
            )
        self.assertEqual(earlier, recovery.validate_kit(self.output)["index"]["packages"])
        completed = approved_call(self.app, "build", self.args)
        self.assertEqual(completed["state"], "COMPLETE")
        refs = recovery.validate_kit(self.output)["index"]["packages"]
        for item in earlier:
            self.assertIn(item, refs)

    def test_cli_and_replay_preserve_input_when_originals_are_offline(self):
        from archivist import jobs

        self.seed()
        self.source.rename(self.base / "offline")
        self.args = dict(self.moved(self.ids["Copy"]), conversion_scratch=2 * 1024**2)
        operation = self.app.describe_operation("build", self.args)
        self.assertEqual(operation["arguments"]["conversion_scratch"], 2 * 1024**2)
        self.assert_replay_input(operation, str(self.parent))
        escaped = str(self.base / "Média 東京")
        self.assert_replay_input(
            self.app.describe_operation("build", dict(self.args, from_archive=escaped)), escaped
        )
        queued = dict(self.args, from_archive="relative-input")
        jobs._freeze_paths("build", queued)
        self.assertEqual(queued["from_archive"], str(Path.cwd() / "relative-input"))
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "archivist.py"),
                "--workspace",
                str(self.workspace),
                "--json",
                "build",
                self.args["plan_id"],
                "--output",
                str(self.output),
                "--from-archive",
                str(self.parent),
                "--conversion-scratch",
                "2MiB",
                "--yes",
            ],
            cwd=self.base,
            timeout=60,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-1400:] + proc.stdout[-500:])
        self.assertEqual(recovery.validate_kit(self.output)["index"]["scope"], "COMPLETE_PLAN")
