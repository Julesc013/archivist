"""Immutable package boundaries and protection across revisions and portable plans."""

from unittest.mock import patch

from approval_helpers import approved_call, reviewed_restore
from test_core import Fixture
from archivist import handoff, membership, planning
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


class GroupEdits(Fixture):
    def prepare(self, count=9):
        self.contents = {f"A/{i:04d}.txt": bytes(i % 11) for i in range(count)}
        self.contents["B/other"] = b"other"
        for name, data in self.contents.items():
            self.file(name, data)
        base = self.plan()
        self.a, self.b = (p["id"] for p in sorted(self.groups(base), key=lambda p: p["anchor"]))
        return base

    def groups(self, plan):
        return self.app.call("packages", dict(plan_id=plan["id"], kind="data"))["packages"]

    def members(self, plan, pid):
        return self.app.call("members", dict(plan_id=plan["id"], package_id=pid, limit=500))["rows"]

    def ids(self, plan, pid):
        return [row["id"] for row in self.members(plan, pid)]

    def revise(self, parent, **args):
        return approved_call(self.app, "revise", dict(plan_id=parent["id"], **args))

    def test_split_reuses_override_and_anchor_without_mutating_parent(self):
        base = self.prepare()
        edited = self.revise(base, codec_changes={self.a: {"codec": "zip-deflate", "level": 8}})
        # Native directory enumeration can differ. Compare the two-row preview
        # to the saved order shown in the full list and then to both children.
        original = self.members(edited, self.a)
        ids = [row["id"] for row in original]
        args = dict(plan_id=edited["id"], split=dict(package_id=self.a, after=4))
        with patch.object(membership, "ordered", side_effect=AssertionError):
            review = self.app.call("preflight_revise", args)
        self.assertEqual(review["split"]["files"], [4, 5])
        self.assertEqual(review["split"]["last_kept"], original[3]["path"])
        self.assertEqual(review["split"]["first_moved"], original[4]["path"])
        self.assert_problem(
            "APPROVAL",
            "revise",
            dict(args, split=dict(package_id=self.a, after=3), approval=review["approval"]),
        )
        result = self.app.call("revise", dict(args, approval=review["approval"]))
        payloads = [p for p in self.groups(result) if p["id"] != self.b]
        self.assertEqual(len(payloads), 2)
        self.assertEqual(
            [(p["codec"], p["level"], p["anchor"]) for p in payloads], [("zip-deflate", 8, "A")] * 2
        )
        self.assertEqual(self.ids(result, self.a), ids[:4])
        self.assertEqual(self.ids(result, payloads[1]["id"]), ids[4:])
        self.assertEqual(self.ids(edited, self.a), ids)
        self.assertTrue(result["counts"]["exact_once"])
        merge = [p["id"] for p in payloads]
        proposal = self.app.call("preflight_revise", dict(plan_id=result["id"], merge=merge))
        self.assertEqual(proposal["merge"]["files"], 9)
        self.assertEqual(
            proposal["merge"]["logical_bytes"], sum(map(len, self.contents.values())) - 5
        )
        final = self.revise(result, merge=merge)
        self.assertEqual(self.ids(final, self.a), ids)
        self.build(result)
        self.source.rename(self.base / "offline")
        restored = self.base / "restored"
        reviewed_restore(self.base / "build", restored)
        (root,) = (p for p in restored.iterdir() if p.is_dir())
        self.assertEqual(
            {
                p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*")
                if p.is_file()
            },
            self.contents,
        )

    def test_split_interleaved_ownership_at_each_edge_and_reject_invalid_edits(self):
        base = self.prepare(120)
        ids = self.ids(base, self.a)
        mixed = self.revise(base, move=dict(node_ids=ids[1::2], target=self.b))
        for n in (1, 31, 59):
            with self.subTest(n=n):
                child = self.revise(mixed, split=dict(package_id=self.a, after=n))
                (other,) = {p["id"] for p in self.groups(child)} - {self.a, self.b}
                self.assertEqual(self.ids(child, self.a), ids[::2][:n])
                self.assertEqual(self.ids(child, other), ids[::2][n:])
                self.assertEqual(self.ids(mixed, self.a), ids[::2])
        for n in (0, True, "4", 60, -1, 2**63):
            self.assert_problem(
                "SPLIT",
                "preflight_revise",
                dict(plan_id=mixed["id"], split=dict(package_id=self.a, after=n)),
            )
        for merge in ([], [self.a], [self.a, {}], "ab", [self.a, self.a]):
            self.assert_problem("MERGE", "preflight_revise", dict(plan_id=base["id"], merge=merge))

    def test_lock_inheritance_batch_exceptions_move_guards_unlock_and_handoff(self):
        base = self.prepare()
        locked = self.revise(base, lock=dict(packages=[self.a], locked=True))
        self.assertNotEqual(base["fingerprint"], locked["fingerprint"])
        self.assertTrue(next(p for p in self.groups(locked) if p["id"] == self.a)["locked"])
        requested = dict(compression=dict(packages="all", codec="gzip", level=4))
        review = self.app.call("preflight_revise", dict(plan_id=locked["id"], **requested))
        self.assertEqual(review["encoding"]["locked_skipped"], 1)
        changed = self.revise(locked, **requested)
        self.assertEqual(
            {p["id"]: p["codec"] for p in self.groups(changed)}, {self.a: "none", self.b: "gzip"}
        )
        with Store(self.workspace) as store:
            self.assertEqual(
                store.one("SELECT COUNT(*) n FROM owned_members WHERE plan_id=?", (changed["id"],))[
                    "n"
                ],
                0,
            )
            folder = store.one("SELECT id FROM nodes WHERE name='A'")["id"]
            planning.validate_plan(store, changed["id"], Progress())
        for edit in (
            dict(move=dict(node_ids=[folder], target=self.b)),
            dict(move=dict(node_ids=self.ids(changed, self.b), target=self.a)),
            dict(move=dict(node_ids=self.ids(changed, self.a)[:1])),
            dict(split=dict(package_id=self.a, after=2)),
            dict(merge=[self.a, self.b]),
            dict(compression=dict(packages=[self.a], codec="gzip")),
            dict(codec_changes={self.a: dict(codec="gzip")}),
        ):
            with self.subTest(edit=edit):
                self.assert_problem(
                    "PACKAGE_LOCKED", "preflight_revise", dict(plan_id=changed["id"], **edit)
                )
        self.assert_problem(
            "PACKAGE_LOCKED",
            "preflight_revert",
            dict(plan_id=changed["id"], target_plan_id=base["id"]),
        )
        exported = self.base / "handoff.jsonl"
        approved_call(self.app, "handoff_export", dict(plan_id=changed["id"], output=str(exported)))
        self.assertEqual(handoff.inspect(exported, Progress())["counts"]["files"], 10)
        cleared = self.revise(changed, lock=dict(packages=[self.a], locked=False))
        self.assertNotIn("locked_packages", cleared["policy"])
        joined = self.revise(cleared, merge=[self.a, self.b], **requested)
        self.assertEqual(len(self.groups(joined)), 1)
        self.assertTrue(joined["counts"]["exact_once"])

    def test_lock_is_bound_to_approval_and_fingerprint(self):
        base = self.prepare()
        args = dict(plan_id=base["id"], lock=dict(packages=[self.a], locked=True))
        reviewed = self.app.call("preflight_revise", args)
        self.assert_problem(
            "APPROVAL",
            "revise",
            dict(args, lock=dict(packages=[self.b], locked=True), approval=reviewed["approval"]),
        )
        for request in (
            dict(packages=[self.a], locked=1),
            dict(packages=[], locked=True),
            {},
            dict(packages=[self.a, self.a], locked=False),
        ):
            self.assert_problem("LOCK", "preflight_revise", dict(args, lock=request))
        self.assert_problem("ARGUMENTS", "preflight_revise", dict(args, merge=[self.a, self.b]))
        locked = approved_call(self.app, "revise", args)
        with Store(self.workspace) as store:
            store.db.execute(
                "UPDATE plans SET policy=(SELECT policy FROM plans WHERE id=?) WHERE id=?",
                (base["id"], locked["id"]),
            )
            with self.assertRaises(Problem) as err:
                planning.validate_plan(store, locked["id"], Progress())
            self.assertEqual(err.exception.code, "PLAN_CHANGED")
