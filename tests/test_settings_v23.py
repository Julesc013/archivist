"""Settings contracts exercised through the shared public operation boundary."""

from types import SimpleNamespace
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_arguments, approved_call, reviewed_app
from receipt_helpers import interrupt_write
from archivist import acquisition, application, web
from archivist.store import Store
from archivist.util import MAX_AGGREGATE, Problem


class PreferenceAtomicityTests(Fixture):
    def test_reopening_an_unavailable_selection_keeps_other_preferences(self):
        self.file("keep.txt")
        scan = self.scan()["snapshot_id"]
        plan = self.plan(scan)["id"]
        for saved_scan, saved_plan in ((scan, "missing"), ("missing", plan)):
            saved = dict(selected_snapshot=saved_scan, selected_plan=saved_plan, appearance="dark")
            self.app.call("set_preferences", saved)
            actual = reviewed_app(self.workspace).call("status")["preferences"]
            self.assertEqual(actual["appearance"], "dark")
            self.assertEqual(actual["selected_snapshot"], scan if saved_scan == scan else None)
            self.assertEqual(actual["selected_plan"], plan if saved_plan == plan else None)
            with Store(self.workspace) as store:
                for key, value in saved.items():
                    self.assertEqual(store.settings()[key], value)

    def test_preferences_and_reviewed_settings_commit_with_their_receipts(self):
        self.app.call("set_preferences", {"appearance": "light", "view": "sources"})
        before = self.app.call("settings")
        preferences = self.app.call("preferences")
        revision = before["revision"]
        for action, args in (
            ("set_preferences", {"appearance": "dark", "view": "jobs"}),
            (
                "settings_update",
                dict(changes={"interface.appearance": "dark"}, expected_revision=revision),
            ),
            ("settings_reset", dict(keys=["interface.appearance"], expected_revision=revision)),
        ):
            if action != "set_preferences":
                args = approved_arguments(self.app, action, args)
            for state in ("FAILED", "CANCELLED", "PAUSED"):
                with self.subTest(action=action, state=state):
                    interrupt_write(self, action, args, "INSERT INTO settings", state)
                    reopened = reviewed_app(self.workspace)
                    self.assertEqual(reopened.call("settings"), before)
                    self.assertEqual(reopened.call("preferences"), preferences)

    def test_invalid_later_preference_does_not_persist_earlier_field(self):
        self.app.call("set_preferences", {"appearance": "light", "view": "sources"})
        self.assert_problem(
            "VIEW", "set_preferences", {"appearance": "dark", "view": "invalid-view"}
        )
        reopened = reviewed_app(self.workspace)
        self.assertEqual(reopened.call("preferences"), {"appearance": "light", "view": "sources"})
        self.assertTrue(any(row["state"] == "FAILED" for row in reopened.call("history")))

    def test_unknown_later_preference_does_not_persist_earlier_field(self):
        self.app.call("set_preferences", {"appearance": "light"})
        self.assert_problem(
            "SETTING", "set_preferences", {"appearance": "dark", "unexpected": "value"}
        )
        self.assertEqual(self.app.call("preferences"), {"appearance": "light"})

    def test_valid_batch_commits_every_field(self):
        result = self.app.call(
            "set_preferences", {"appearance": "dark", "view": "plan", "selected_plan": None}
        )
        self.assertEqual(result, reviewed_app(self.workspace).call("preferences"))
        self.assertEqual(result["appearance"], "dark")
        self.assertEqual(result["view"], "plan")


class OperationalSettingsTests(Fixture):
    def test_defaults_require_current_approval_and_reject_changed_keys(self):
        args = {"changes": {"defaults.scan.hash_files": True}, "expected_revision": 0}
        self.assert_problem("APPROVAL_REQUIRED", "settings_update", args)
        before = self.app.call("settings")
        original = self.app.call("preflight_settings_update", args)
        self.assertEqual(original["write_targets"], [])
        self.assertEqual(original["changes"][0]["before"], False)
        self.assertEqual(original["changes"][0]["after"], True)
        self.assertEqual(before, self.app.call("settings"))
        altered = dict(
            args, changes={"defaults.scan.cache_fingerprints": True}, approval=original["approval"]
        )
        self.assert_problem("APPROVAL", "settings_update", altered)
        saved = self.app.call("settings_update", dict(args, approval=original["approval"]))
        self.assertEqual(saved["revision"], 1)
        self.assert_problem(
            "SETTINGS_STALE", "settings_update", dict(args, approval=original["approval"])
        )
        reset = {"expected_revision": 1, "keys": ["defaults.scan.hash_files"]}
        self.assert_problem("APPROVAL_REQUIRED", "settings_reset", reset)
        review = self.app.call("preflight_settings_reset", reset)
        self.assertEqual(review["changes"][0]["after"], False)
        self.assert_problem(
            "APPROVAL", "settings_reset", {"expected_revision": 1, "approval": review["approval"]}
        )
        self.assertTrue(self.app.call("settings")["values"]["defaults.scan.hash_files"])

    def save(self, changes, revision=None):
        if revision is None:
            revision = self.app.call("settings")["revision"]
        return approved_call(
            self.app, "settings_update", {"changes": changes, "expected_revision": revision}
        )

    def test_large_workspace_reserve_previews_persists_and_stops_before_scan(self):
        key = "resources.workspace_reserve"
        amount = 8 * 10**21 + 1
        args = {
            "changes": {key: str(amount), "tools.everything.instance": "00013"},
            "expected_revision": 0,
        }
        reviewed = web.desktop_arguments("preflight_settings_update", args)
        self.assertEqual(web.desktop_arguments("settings_update", args), reviewed)
        self.assertEqual(reviewed["changes"], {key: amount, "tools.everything.instance": "00013"})
        self.assertEqual(args["changes"][key], str(amount))
        approved_call(self.app, "settings_update", reviewed)
        self.assertEqual(web.desktop_values(self.app.call("settings"))["values"][key], str(amount))
        scan = {"root": str(self.source), "backend": "filesystem"}
        proposal = self.app.call("preflight_scan", scan)
        self.assertEqual(proposal["arguments"]["workspace_reserve"], amount)
        self.assert_problem("WORKSPACE_SPACE", "scan", {**scan, "approval": proposal["approval"]})
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual(self.scan(workspace_reserve=0)["state"], "COMPLETE")
        self.assertEqual(self.app.call("settings")["values"][key], amount)
        self.save({key: MAX_AGGREGATE})
        with self.assertRaises(Problem):
            self.save({key: MAX_AGGREGATE + 1})
        self.assertEqual(self.app.call("settings")["values"][key], MAX_AGGREGATE)

    def test_only_typed_reserves_accept_decimal_text_over_the_browser_range(self):
        for action in ("scan", "preflight_scan", "plan", "preflight_plan"):
            value = {"workspace_reserve": str(2**53 + 1), "label": "0003"}
            decoded = web.desktop_arguments(action, value)
            self.assertEqual(decoded, {"workspace_reserve": 2**53 + 1, "label": "0003"})
            with self.assertRaises(Problem):
                web.desktop_arguments(action, decoded)
            outer = {"action": action, "arguments": value}
            self.assertEqual(web.desktop_arguments("settings_resolve", outer)["arguments"], decoded)
        for bad in (2**53, "1e20", "-5", "5.0", str(MAX_AGGREGATE + 1), True):
            with self.assertRaises(Problem):
                web.desktop_arguments(
                    "settings_update", {"changes": {"resources.workspace_reserve": bad}}
                )

    def test_large_planning_thresholds_round_trip_without_raising_the_reader_limit(self):
        self.file("small", b"one")
        sid = self.scan()["snapshot_id"]
        values = dict(merge_below=8 * 10**21 + 1, keep_whole=2**63 + 5, text_minimum=MAX_AGGREGATE)
        self.save({"defaults.plan." + key: value for key, value in values.items()})
        plan = self.plan(sid)
        self.assertEqual(plan["state"], "READY")
        self.assertTrue(plan["counts"]["exact_once"])
        self.assertEqual({key: plan["policy"][key] for key in values}, values)
        wire = web.desktop_values({"workspace_reserve": 2**64, "policy": values, "label": "0004"})
        for action in ("plan", "preflight_plan", "ram_plan", "export", "preflight_export"):
            payload = (
                dict(wire) if action in ("plan", "preflight_plan") else {"policy": wire["policy"]}
            )
            args = web.desktop_arguments(action, payload)
            self.assertEqual(args["policy"], values)
            if "workspace_reserve" in args:
                self.assertEqual(args["workspace_reserve"], 2**64)
                self.assertEqual(args["label"], "0004")
            with self.assertRaises(Problem):
                web.desktop_arguments(action, {"policy": values})
        with self.assertRaises(Problem):
            self.save({"defaults.plan.maximum": 8 * 10**21})
        with self.assertRaises(Problem):
            self.plan(sid, merge_below=MAX_AGGREGATE + 1)

    def test_defaults_do_not_enable_installed_everything_on_windows(self):
        self.file("data", b"source")
        with mock.patch.object(application, "os", SimpleNamespace(name="nt")), mock.patch(
            "archivist.inventory.scan_everything"
        ) as indexed:
            scan = approved_call(self.app, "scan", {"root": str(self.source)})
        indexed.assert_not_called()
        self.assertEqual(self.app.call("scans")[0]["backend"], "filesystem")
        self.assertEqual(scan["counts"]["eligible_files"], 1)
        self.assertEqual(self.app.call("settings")["revision"], 0)

    def test_batch_validation_is_atomic_and_persists_on_reopen(self):
        original = self.save(
            {
                "defaults.plan.minimum": 100,
                "defaults.plan.target": 20000,
                "defaults.plan.maximum": 30000,
            }
        )
        self.assert_approved_problem(
            "POLICY_LIMIT",
            "settings_update",
            {
                "changes": {"defaults.scan.hash_files": True, "defaults.plan.target": 40000},
                "expected_revision": original["revision"],
            },
        )
        actual = reviewed_app(self.workspace).call("settings")
        self.assertEqual(actual, original)
        self.assertFalse(actual["values"]["defaults.scan.hash_files"])

    def test_stale_revision_cannot_overwrite_settings_from_another_client(self):
        self.save({"defaults.scan.hash_files": True}, revision=0)
        other = reviewed_app(self.workspace)
        with self.assertRaises(Problem) as caught:
            approved_call(
                other,
                "settings_update",
                {"expected_revision": 0, "changes": {"defaults.scan.hash_files": False}},
            )
        self.assertEqual(caught.exception.code, "SETTINGS_STALE")
        self.assertTrue(self.app.call("settings")["values"]["defaults.scan.hash_files"])

    def test_explicit_false_zero_and_empty_string_override_workspace_defaults(self):
        self.save(
            {
                "defaults.scan.hash_files": True,
                "tools.everything.instance": "custom",
                "defaults.build.parity_percent": 5,
            }
        )
        scan = self.app.call(
            "settings_resolve",
            {
                "action": "scan",
                "arguments": {"root": str(self.source), "hash_files": False, "instance": ""},
            },
        )
        build = self.app.resolve_arguments("build", {"parity_percent": 0})
        self.assertIs(scan["arguments"]["hash_files"], False)
        self.assertEqual(scan["arguments"]["instance"], "")
        self.assertEqual(scan["origins"]["defaults.scan.hash_files"], "job")
        self.assertEqual(scan["origins"]["defaults.scan.backend"], "default")
        self.assertEqual(build["parity_percent"], 0)
        self.assertTrue(self.app.call("settings")["values"]["defaults.scan.hash_files"])

    def test_resolved_plan_is_detached_and_does_not_follow_later_defaults(self):
        self.save({"defaults.plan.codec": "gzip"})
        self.file("sample")
        sid = self.scan()["snapshot_id"]
        args = {"snapshots": [sid], "policy": {"minimum": 0}}
        frozen = self.app.resolve_arguments("plan", args)
        self.save({"defaults.plan.codec": "none"})
        self.assertEqual(frozen["policy"]["codec"], "gzip")
        self.assertEqual(self.app.resolve_arguments("plan", frozen), frozen)
        frozen["snapshots"].append("another")
        self.assertEqual(args["snapshots"], [sid])
        self.assertEqual(args["policy"], {"minimum": 0})

    def test_unknown_and_wrong_type_settings_are_rejected(self):
        for changes, code in (
            ({"verification.enabled": False}, "SETTINGS_KEY"),
            ({"defaults.scan.hash_files": 1}, "SETTINGS_VALUE"),
            ({"defaults.plan.target": True}, "SETTINGS_VALUE"),
            ({"defaults.scan.backend": "detected"}, "SETTINGS_VALUE"),
        ):
            self.assert_approved_problem(
                code, "settings_update", {"changes": changes, "expected_revision": 0}
            )
        self.assertEqual(self.app.call("settings")["revision"], 0)

    def test_reset_preserves_other_overrides_and_checks_revision(self):
        current = self.save({"defaults.scan.hash_files": True, "defaults.scan.timeout": 30})
        reset = approved_call(
            self.app,
            "settings_reset",
            {"expected_revision": current["revision"], "keys": ["defaults.scan.hash_files"]},
        )
        self.assertFalse(reset["values"]["defaults.scan.hash_files"])
        self.assertEqual(reset["origins"]["defaults.scan.hash_files"], "default")
        self.assertEqual(reset["values"]["defaults.scan.timeout"], 30)

    def test_legacy_preferences_and_settings_share_appearance_without_leaking_document(self):
        self.app.call("set_preferences", {"appearance": "dark", "view": "sources"})
        current = self.app.call("settings")
        self.assertEqual(current["values"]["interface.appearance"], "dark")
        self.save({"interface.appearance": "light"})
        self.assertEqual(self.app.call("preferences"), {"appearance": "light", "view": "sources"})
        self.assert_approved_problem(
            "SETTINGS_STALE",
            "settings_update",
            {"expected_revision": current["revision"], "changes": {"interface.appearance": "dark"}},
        )
        self.assertEqual(self.app.call("status")["preferences"], self.app.call("preferences"))

    def test_upgrade_reads_existing_appearance_without_changing_workspace(self):
        with Store(self.workspace) as store:
            # Seed a workspace from before revisioned preferences.
            store.db.execute("INSERT INTO settings VALUES (?,?)", ("appearance", '"light"'))
            store.commit()
        settings = self.app.call("settings")
        self.assertEqual(settings["revision"], 0)
        self.assertEqual(settings["values"]["interface.appearance"], "light")
        self.assertEqual(settings["values"]["defaults.scan.backend"], "filesystem")

    def test_unchanged_appearance_preference_does_not_invalidate_a_settings_draft(self):
        before = self.app.call("settings")
        self.app.call("set_preferences", {"appearance": "system", "view": "settings"})
        self.assertEqual(self.app.call("settings")["revision"], before["revision"])
        self.save({"defaults.scan.timeout": 15}, revision=before["revision"])

    def test_rescan_keeps_source_and_prior_observation_immutable(self):
        self.file("before.txt", b"first")
        first = self.scan()
        plan = self.plan(first["snapshot_id"])
        old = self.app.call("scans")[0]
        self.file("after.txt", b"second")
        second = self.scan(source_id=first["source_id"])
        self.assertEqual(first["source_id"], second["source_id"])
        self.assertNotEqual(first["snapshot_id"], second["snapshot_id"])
        self.assertEqual(len(self.app.call("sources")), 1)
        self.assertEqual(
            next(row for row in self.app.call("scans") if row["id"] == first["snapshot_id"]), old
        )
        self.assertEqual(self.app.call("plans")[0]["fingerprint"], plan["fingerprint"])

    def test_required_index_completeness_never_silently_enumerates_filesystem(self):
        with mock.patch("archivist.inventory.scan_filesystem") as filesystem:
            self.assert_approved_problem(
                "INDEX_COVERAGE_UNPROVEN",
                "scan",
                {
                    "root": str(self.source),
                    "backend": "everything",
                    "index_policy": "require-complete",
                },
            )
        filesystem.assert_not_called()
        self.assertEqual(self.app.call("scans"), [])

    def test_explicit_reconciliation_enumerates_and_records_missing_index_limit(self):
        self.file("omitted-from-an-index.txt", b"real filesystem entry")
        with mock.patch("archivist.inventory.scan_everything") as indexed:
            result = approved_call(
                self.app,
                "scan",
                {
                    "root": str(self.source),
                    "backend": "everything",
                    "index_policy": "reconcile",
                    "hash_files": True,
                },
            )
        indexed.assert_not_called()
        self.assertEqual(result["backend"], "filesystem")
        self.assertEqual(result["counts"]["eligible_files"], 1)
        provenance = self.app.call("scans")[0]["provenance"]
        self.assertEqual(provenance["backend_requested"], "everything")
        self.assertEqual(provenance["acquisition_policy"], "reconcile")

    def test_explicit_check_does_not_enable_provider(self):
        before = self.app.call("settings")
        report = self.app.call("settings_check", {"tool": "everything"})
        self.assertFalse(report["enabled_by_check"])
        self.assertFalse(report["complete"])
        self.assertEqual(self.app.call("settings"), before)

    def test_ready_ipc_report_keeps_coverage_and_freshness_unknown(self):
        executable = self.base / "es.exe"
        executable.write_bytes(b"fixture; not executed")
        calls = []

        def run(argv, **options):
            calls.append((argv, options))
            text = "1.1.0.30" if "-version" in argv else "1.5.0.1405"
            return SimpleNamespace(
                stdout=text,
                stderr="",
                returncode=0,
                record=lambda: {"argv": argv, "stdout": text, "returncode": 0},
            )

        with mock.patch.object(
            acquisition, "sys", SimpleNamespace(platform="win32")
        ), mock.patch.object(acquisition, "run_tool", side_effect=run):
            report = acquisition.everything(str(executable), "literal & instance", self.source)
        self.assertEqual(report["status"], "AVAILABLE_WITH_UNPROVEN_COVERAGE")
        self.assertEqual(report["ipc"], "available")
        for key in ("database_loaded", "coverage", "freshness", "indexed_fields", "exclusions"):
            self.assertEqual(report[key], "unknown")
        self.assertFalse(report["complete"])
        self.assertIn("literal & instance", calls[1][0])
        self.assertTrue(all(options["output_limit"] == 16384 for _, options in calls))

    def test_old_everything_version_is_visible_and_does_not_query_root(self):
        executable = self.base / "es.exe"
        executable.write_bytes(b"fixture; not executed")
        responses = [
            SimpleNamespace(stdout=text, stderr="", returncode=0, record=lambda: {})
            for text in ("1.1.0.30", "1.4.1.1026")
        ]
        with mock.patch.object(
            acquisition, "sys", SimpleNamespace(platform="win32")
        ), mock.patch.object(acquisition, "run_tool", side_effect=responses) as run:
            report = acquisition.everything(str(executable), root=self.source)
        self.assertEqual(report["status"], "UNSUPPORTED")
        self.assertEqual(run.call_count, 2)
