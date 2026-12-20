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
