"""Plan approvals bind frozen catalogue evidence without opening source media."""

from archivist import planning
from archivist.store import Store
from test_core import Fixture


class PlanReviewTests(Fixture):
    def test_review_uses_the_catalogue_and_covers_ordered_inputs(self):
        self.file("entry")
        a, b = self.scan()["snapshot_id"], self.scan()["snapshot_id"]
        base = self.plan(a)
        other = self.plan(a, codec="gzip")
        self.source.rename(self.base / "offline")
        with Store(self.workspace) as store:
            queries = []
            store.db.set_trace_callback(queries.append)
            request = {"snapshots": [a, b]}
            first = planning.review_change(store, "plan", request)
            swapped = planning.review_change(store, "plan", {"snapshots": [b, a]})
            self.assertNotEqual(first["approval"], swapped["approval"])
            self.assertEqual(first["arguments"]["label"], "Archive plan")
            self.assertEqual(request, {"snapshots": [a, b]})
            self.assertEqual([row["id"] for row in first["inputs"]], [a, b])
            ids = [base["id"], other["id"]]
            forward, backward = [
                planning.review_change(store, "revert", {"plan_id": left, "target_plan_id": right})
                for left, right in (ids, reversed(ids))
            ]
            self.assertNotEqual(forward["approval"], backward["approval"])
            self.assertEqual([row["id"] for row in forward["inputs"]], ids)
            self.assertTrue(queries)
            for query in queries:
                self.assertTrue(query.startswith("SELECT"), query)
                self.assertNotRegex(query.lower(), r"\b(nodes|plan_members|members|packages)\b")

    def test_preflight_and_execution_resolve_the_same_policy_and_reserve(self):
        self.file("example")
        request = {"snapshots": [self.scan()["snapshot_id"]]}
        self.source.rename(self.base / "offline")
        review = self.app.call("preflight_plan", request)
        self.assertEqual(review["write_targets"], [])
        self.assertEqual(review["arguments"]["workspace_reserve"], 0)
        self.assertEqual(review["arguments"]["policy"]["codec"], "zstd")
        self.assertEqual(review["arguments"]["policy"]["level"], 3)
        self.assertEqual(self.app.call("plans"), [])
        self.assertEqual(self.app.call("jobs"), [])
        for change in (
            {"label": "renamed"},
            {"policy": {"codec": "gzip"}},
            {"workspace_reserve": 9},
        ):
            self.assert_problem(
                "APPROVAL", "plan", {**request, **change, "approval": review["approval"]}
            )
        self.assert_problem("POLICY", "preflight_plan", {**request, "policy": {"imaginary": 1}})
        self.assert_problem("PLAN_SOURCES", "preflight_plan", {"snapshots": []})
        self.assert_problem("ARGUMENTS", "preflight_plan", {**request, "output": "unknown"})
        self.assertEqual(self.app.call("plans"), [])
        saved = self.app.call("plan", {**review["arguments"], "approval": review["approval"]})
        self.assertEqual(saved["state"], "READY")

    def test_only_the_reviewed_revision_and_revert_direction_can_be_saved(self):
        self.file("example")
        plan = self.plan()
        owner = next(
            row
            for row in self.app.call("packages", {"plan_id": plan["id"]})["packages"]
            if row["kind"] == "data"
        )["id"]
        revision = {"plan_id": plan["id"], "codec_changes": {owner: {"codec": "gzip"}}}
        review = self.app.call("preflight_revise", revision)
        self.assertEqual(review["write_targets"], [])
        self.assert_problem(
            "APPROVAL",
            "revise",
            {
                **revision,
                "codec_changes": {owner: {"codec": "none"}},
                "approval": review["approval"],
            },
        )
        child = self.app.call("revise", {**revision, "approval": review["approval"]})
        revert = {"plan_id": child["id"], "target_plan_id": plan["id"]}
        consent = self.app.call("preflight_revert", revert)
        self.assert_problem(
            "APPROVAL",
            "revert",
            {"plan_id": plan["id"], "target_plan_id": child["id"], "approval": consent["approval"]},
        )
        restored = self.app.call("revert", {**revert, "approval": consent["approval"]})
        self.assertEqual(restored["fingerprint"], plan["fingerprint"])
        self.assertEqual(len(self.app.call("plans")), 3)
