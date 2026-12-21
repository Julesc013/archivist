"""Equivalent join ordering preserves pages, plan identities and archive bytes."""

import json
from pathlib import Path
from unittest import mock

from test_core import Fixture
from archivist import membership, planning, recovery
from archivist.progress import Progress
from archivist.store import Store


class PreviousOrdering:
    """Run the previous equivalent SQL as a behavioral reference."""

    def __init__(self, connection):
        self.connection = connection
        self.replacements = 0

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, sql, *arguments):
        if membership._PACKAGE + membership._ORDER in sql:
            sql = sql.replace(
                membership._PACKAGE + membership._ORDER,
                " FROM owned_members m JOIN observed_nodes n ON n.id=m.node_id "
                "WHERE m.plan_id=? AND m.package_id=? ORDER BY n.id",
            )
            self.replacements += 1
        return self.connection.execute(sql, *arguments)


class QueryOrderingTests(Fixture):
    def query_fixture(self):
        for index, name in enumerate(
            ("Z/end.bin", "A/日本語.txt", "A/alpha.txt", "A/zero", "middle.dat")
        ):
            self.file(name, bytes([index]) * (index * 17))
        (self.source / "empty").mkdir()
        snapshot = self.scan(hash_files=True, cache_extensions=True)
        return self.plan(snapshot["snapshot_id"]), self.plan(snapshot["snapshot_id"], codec="gzip")

    def test_all_members_and_paged_values_match_previous_order_with_plan_scope(self):
        first, second = self.query_fixture()
        columns = "n.id,n.parent,n.name,n.kind,n.size,n.total_files,n.total_bytes,n.mtime_ns,n.mode,n.class,n.extension,n.sha256"
        join = " FROM owned_members m JOIN nodes n ON n.id=m.node_id WHERE m.plan_id=? AND m.package_id=?"
        with Store(self.workspace) as store:
            for plan in (first, second):
                for package in store.rows("SELECT id FROM packages WHERE plan_id=?", (plan["id"],)):
                    args = (plan["id"], package["id"])
                    old = [
                        tuple(row)
                        for row in store.db.execute("SELECT n.*" + join + " ORDER BY n.id", args)
                    ]
                    new = [
                        tuple(row)
                        for row in store.db.execute(
                            "SELECT n.*" + join + " ORDER BY m.node_id", args
                        )
                    ]
                    self.assertEqual(old, new)
                    metadata = [
                        tuple(row)
                        for row in store.db.execute(
                            "SELECT n.id,n.kind" + join + " ORDER BY n.id", args
                        )
                    ]
                    self.assertEqual(metadata, [(row[0], row[4]) for row in new])
                    expected = [
                        dict(row)
                        for row in store.db.execute(
                            "SELECT " + columns + join + " ORDER BY n.id", args
                        )
                    ]
                    for row in expected:
                        if row["sha256"] is not None:
                            row["sha256"] = row["sha256"].hex()
                        row["path"] = store.path(row["id"])
                    for offset in range(0, len(expected) + 2, 2):
                        page = self.app.call(
                            "members",
                            {
                                "plan_id": plan["id"],
                                "package_id": package["id"],
                                "limit": 2,
                                "offset": offset,
                            },
                        )
                        self.assertEqual(page["rows"], expected[offset : offset + 2])
                        self.assertEqual(page["total"], len(expected))

    def test_previous_order_produces_identical_plan_and_encoded_package_bytes(self):
        plan, _ = self.query_fixture()
        with Store(self.workspace) as store:
            policy = planning.Policy(**json.loads(store.need("plans", plan["id"])["policy"]))
            current = planning.finalize(store, plan["id"], policy, Progress(), persist=False)
            previous = PreviousOrdering(store.db)
            with mock.patch.object(store, "db", previous):
                reference = planning.finalize(store, plan["id"], policy, Progress(), persist=False)
            self.assertGreater(previous.replacements, 0)
            self.assertEqual(current, reference)
        candidate = self.build(plan)
        connections = []
        original_init = Store.__init__

        def reference_init(store, *args, **kwargs):
            original_init(store, *args, **kwargs)
            store.db = PreviousOrdering(store.db)
            connections.append(store.db)

        with mock.patch.object(Store, "__init__", reference_init):
            reference_build = self.build(plan, output=str(self.base / "previous-order-build"))
        self.assertGreater(sum(item.replacements for item in connections), 0)
        candidate_index = recovery.validate_kit(Path(candidate["path"]))["index"]
        reference_index = recovery.validate_kit(Path(reference_build["path"]))["index"]
        self.assertEqual(candidate_index["plan_fingerprint"], reference_index["plan_fingerprint"])
        self.assertEqual(
            [ref["package_id"] for ref in candidate_index["packages"]],
            [ref["package_id"] for ref in reference_index["packages"]],
        )
        for first, second in zip(candidate_index["packages"], reference_index["packages"]):
            self.assertEqual(first["package_id"], second["package_id"])
            for field in ("artifact_sha256", "actual_bytes", "logical_bytes"):
                self.assertEqual(first[field], second[field])
            left, _, _ = recovery.validate_receipt(Path(candidate["path"]), first)
            right, _, _ = recovery.validate_receipt(Path(reference_build["path"]), second)
            self.assertEqual(left["manifest_sha256"], right["manifest_sha256"])
        self.assertEqual(recovery.run(candidate["path"])["state"], "CONTENTS_VERIFIED")
        self.assertEqual(recovery.run(reference_build["path"])["state"], "CONTENTS_VERIFIED")
