"""Limits at the public inventory and planning boundary."""

from unittest.mock import patch

from test_core import Fixture
from archivist import inventory
from archivist.store import Store


class InventoryLimits(Fixture):
    def with_stat(self, **values):
        original = inventory.entry_stat

        def substitute(entry):
            current = original(entry)

            class Stat:
                def __getattr__(self, key):
                    return values[key] if key in values else getattr(current, key)

            return Stat()

        with patch.object(inventory, "entry_stat", substitute):
            return self.scan()

    def test_file_and_parent_keep_membership_and_explain_wide_times(self):
        self.file("folder/data", b"x")
        for field, value in (("st_mtime_ns", 2**63), ("st_ctime_ns", -11644473600000000000)):
            with self.subTest(field=field):
                scan = self.with_stat(**{field: value})
                self.assertEqual(scan["state"], "REVIEW")
                self.assertEqual(scan["counts"]["observed_bytes"], 1)
                self.assertEqual(scan["counts"]["errors"], 2)
                sid = scan["snapshot_id"]
                with Store(self.workspace) as store:
                    issues = store.rows("SELECT * FROM issues WHERE snapshot_id=?", (sid,))
                    self.assertEqual({i["path"] for i in issues}, {"folder", "folder/data"})
                    for issue in issues:
                        self.assertIn(str(value), issue["detail"])
                        self.assertIn(field[3:], issue["detail"])
                        self.assertIsNotNone(issue["node_id"])
                self.assertEqual(self.plan(sid)["state"], "BLOCKED")
        self.assertEqual(self.scan()["state"], "COMPLETE")

    def test_signed_boundaries_and_wide_file_identity_are_lossless(self):
        self.file("data")
        result = self.with_stat(st_mtime_ns=-(2**63), st_ctime_ns=2**63 - 1, st_ino=2**127)
        self.assertEqual(result["counts"]["errors"], 0)
        with Store(self.workspace) as store:
            row = store.one("SELECT * FROM nodes WHERE name='data'")
            self.assertEqual(row["inode"], str(2**127))
            self.assertEqual((row["mtime_ns"], row["ctime_ns"]), (-(2**63), 2**63 - 1))

    def test_wide_root_is_a_visible_gap(self):
        self.file("ordinary")
        original = type(self.source).stat
        source = self.source

        def stat(path, *args, **kwargs):
            current = original(path, *args, **kwargs)
            if path != source:
                return current

            class WideRoot:
                st_mtime_ns = -(2**63) - 1

                def __getattr__(self, key):
                    return getattr(current, key)

            return WideRoot()

        with patch.object(type(self.source), "stat", stat):
            result = self.scan()
        self.assertEqual(result["counts"]["errors"], 1)
        self.assertEqual(result["counts"]["files"], 1)
        self.assertEqual(self.plan(result["snapshot_id"])["state"], "BLOCKED")

    def test_unrepresentable_single_member_cost_is_still_an_explicit_gap(self):
        result = self.import_rows(
            [
                (r"D:\too-large", 2**63 - 1, 132537600000000000, 32),
                (r"D:\small", 1, 132537600000000000, 32),
            ]
        )
        self.assertEqual(result["state"], "REVIEW")
        self.assertEqual(result["counts"]["errors"], 1)
        self.assertEqual(result["counts"]["invalid_rows"], 1)
        self.assertEqual(result["counts"]["eligible_files"], 1)
        self.assertEqual(self.plan(result["snapshot_id"])["state"], "BLOCKED")

    def test_wide_subtrees_keep_every_row_even_when_only_padding_overflows(self):
        from approval_helpers import approved_call, reviewed_app
        from archivist import web

        for suffix, sizes in enumerate(((2**62, 2**62), (2**62, 2**62 - 4096))):
            rows = [
                (r"D:\docs\file%d.txt" % i, size, 132537600000000000, 32)
                for i, size in enumerate(sizes)
            ]
            rows.append((r"D:\tiny.txt", 1, 132537600000000000, 32))
            scan = self.import_rows(rows)
            self.assertEqual(scan["state"], "COMPLETE")
            self.assertEqual(scan["counts"]["eligible_files"], 3)
            self.assertEqual(scan["counts"]["observed_bytes"], sum(sizes) + 1)
            sid = scan["snapshot_id"]
            tree = self.app.call("browse", {"snapshot_id": sid})
            self.assertEqual(tree["directory"]["total_bytes"], sum(sizes) + 1)
            self.assertEqual(tree["rows"][0]["total_bytes"], sum(sizes))
            self.assertEqual(web.desktop_values(tree)["rows"][0]["total_bytes"], str(sum(sizes)))
            proposal = approved_call(self.app, "plan", dict(snapshots=[sid]))
            self.assertEqual(proposal["state"], "READY")
            self.assertTrue(proposal["counts"]["exact_once"])
            groups = self.app.call("packages", dict(plan_id=proposal["id"], kind="data"))[
                "packages"
            ]
            self.assertEqual(sum(p["logical_bytes"] for p in groups), sum(sizes) + 1)
            self.assertTrue(all(p["estimated_bytes"] < 2**63 for p in groups))
            self.assertGreaterEqual(len(groups), 2)
            previous = self.plan(sid, target=1 << 48, maximum=1 << 48)
            self.assertEqual(previous["state"], "BLOCKED")
            path = str(self.base / f"wide-{suffix}.ap2")
            approved_call(self.app, "export", {"output": path})
            copied = self.base / f"copy-{suffix}"
            approved_call(self.app, "import", dict(input=path, output=str(copied)))
            other = reviewed_app(copied)
            self.assertEqual(other.call("browse", {"snapshot_id": sid})["rows"], tree["rows"])
            self.assertEqual(
                {row["fingerprint"] for row in other.call("plans")},
                {row["fingerprint"] for row in self.app.call("plans")},
            )
