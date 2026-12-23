"""Expanded physical rows are the oracle, including shared descendants."""

import hashlib
import sqlite3
from unittest.mock import Mock, patch

from archivist import membership, planning, recovery
from archivist.progress import Progress
from archivist.store import Store
from test_core import Fixture


class MembershipReaderTests(Fixture):
    def test_order_and_manifest_match_base_ownership_after_recipe_edit(self):
        payload = {"b.bin": b"abc", "a.txt": b"", "é": b"two"}
        for name, data in payload.items():
            self.file(name, data)
        (self.source / "empty").mkdir()
        base = self.plan(self.scan(hash_files=True)["snapshot_id"])
        with Store(self.workspace) as store:
            data_id = store.one("SELECT id FROM packages WHERE kind='data'")["id"]
            child = planning.revise_plan(
                store,
                base["id"],
                Progress(),
                codec_changes={data_id: {"codec": "gzip", "level": 2}},
            )
            expected = {}
            for group in store.rows("SELECT id FROM packages WHERE plan_id=?", (base["id"],)):
                pid = group["id"]
                rows = store.db.execute(
                    "SELECT n.* FROM members m JOIN nodes n ON n.id BETWEEN m.node_id AND m.node_id+(m.span-1) "
                    "JOIN owner_keys k ON k.id=m.package_key AND k.plan_key=m.plan_key "
                    "WHERE k.plan_id=? AND k.package_id=? ORDER BY n.id",
                    (base["id"], pid),
                ).fetchall()
                expected[pid] = [r["name"] for r in rows]
                with membership.ordered(store, child["id"], pid) as cursor:
                    oracle = []
                    for raw in rows:
                        entry = dict(raw)
                        local = entry.pop("snapshot_key")
                        entry["snapshot_id"] = store.one(
                            "SELECT snapshot_id FROM observation_keys WHERE id=?", (local,)
                        )["snapshot_id"]
                        for field in ("device", "inode"):
                            if entry[field] is not None:
                                entry[field] = str(entry[field])
                        if entry["sha256"] is not None:
                            entry["sha256"] = entry["sha256"].hex()
                        oracle.append(entry)
                    self.assertEqual([dict(r) for r in cursor], oracle)
                with self.assertRaises(sqlite3.ProgrammingError):
                    cursor.fetchone()
        result = self.build(child)
        root, _, refs = recovery.inspect(result["path"])
        actual = {}
        for ref in refs:
            _, _, path = recovery.validate_receipt(root, ref)
            entries = list(recovery.manifest_rows(path))
            actual[ref["package_id"]] = [r["name"].partition("/")[2] for r in entries]
            for item in entries:
                if item["kind"] == "file":
                    data = payload[item["name"].partition("/")[2]]
                    self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(actual, expected)

    def test_interleaved_hash_walk_uses_bounded_work_per_range(self):
        # Interleaved listing records create singleton runs. Counting files
        # and walking absent hashes must not rescan the snapshot for each run.
        count = 2048
        observation = self.import_rows(
            [
                [f"D:\\group-{i % 8}\\file-{i:04}.dat", "3", "133000000000000000", "32"]
                for i in range(count)
            ]
        )
        with patch.object(membership, "compact_draft"):
            control = self.plan(observation["snapshot_id"])
        compact = self.plan(observation["snapshot_id"])
        with Store(self.workspace) as store:
            for plan in (control, compact):
                physical = store.one(
                    "SELECT count(*) n FROM owned_ranges WHERE plan_id=?", (plan["id"],)
                )["n"]
                if plan is control:
                    self.assertGreaterEqual(physical, count)
                else:
                    self.assertLess(physical, count // 10)
                calls = 0

                def limit_vm_steps():
                    nonlocal calls
                    calls += 1
                    return int(calls > 1000)

                store.db.set_progress_handler(limit_vm_steps, 1000)
                try:
                    self.assertEqual(membership.file_count(store, plan["id"]), count)
                    with membership.recorded_hashes(store, plan["id"]) as hashes:
                        self.assertEqual(list(hashes), [])
                finally:
                    store.db.set_progress_handler(None, 0)

    def test_early_close_preserves_primary_failure(self):
        for probe in (None, {"span": 8, "mask": bytes([129]) + bytes(8)}):
            with self.subTest(probe=probe):
                store = Mock()
                store.one.return_value = probe
                cursor = store.db.execute.return_value
                cursor.close.side_effect = sqlite3.OperationalError("secondary")
                with self.assertRaisesRegex(RuntimeError, "primary"):
                    with membership.ordered(store, "plan", "group"):
                        raise RuntimeError("primary")
                cursor.close.assert_called_once_with()
