"""Adversarial passive-description, frozen-input and real shell correspondence."""

import base64
import contextlib
import copy
import hashlib
import json
import ntpath
import os
import shutil
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from test_core import Fixture, ROOT
from archivist import application, operation_explanation as explanation
from archivist.application import Application
from archivist.store import Store
from archivist.util import Problem, canonical


class PassiveExplanationTests(Fixture):
    def no_operational_io(self):
        stack = contextlib.ExitStack()
        for target in (
            "builtins.open",
            "os.open",
            "os.stat",
            "os.scandir",
            "pathlib.Path.stat",
            "pathlib.Path.lstat",
            "sqlite3.connect",
            "subprocess.Popen",
            "subprocess.run",
            "archivist.jobs.Journal.enqueue",
            "archivist.source_media.read",
        ):
            stack.enter_context(
                mock.patch(
                    target, side_effect=AssertionError("Passive description attempted " + target)
                )
            )
        return stack

    def test_every_registered_action_has_effects_and_can_be_described_without_io(self):
        reads, writes = application.READ_ACTIONS, application.WRITE_ACTIONS
        explanation.assert_registry(reads, writes)
        with self.no_operational_io():
            for action in sorted(reads | writes):
                with self.subTest(action=action):
                    result = self.app.describe_operation(action, {})
                    self.assertEqual(result["format"], explanation.FORMAT)
                    self.assertFalse(result["authority"]["grants_authority"])
                    self.assertEqual(result["privacy"]["passive_io"], "NONE")
                    self.assertTrue(result["procedure"])
                    self.assertIn("structured", result["copy"])
            for action in explanation.LIFECYCLES:
                result = self.app.describe_operation(action, {})
                self.assertFalse(result["command"]["copyable"])

    def test_new_unclassified_action_refuses_registry(self):
        with self.assertRaises(Problem) as caught:
            explanation.assert_registry(
                application.READ_ACTIONS | {"surprise_read"}, application.WRITE_ACTIONS
            )
        self.assertEqual(caught.exception.code, "EXPLANATION_REGISTRY")

    def test_every_advertised_copy_is_accepted_by_its_actual_intent_parser(self):
        for action in sorted(application.READ_ACTIONS | application.WRITE_ACTIONS):
            with self.subTest(action=action):
                report = self.app.describe_operation(action, {})
                if report["command"]["copyable"]:
                    parsed = explanation.parse_intent(
                        json.dumps(report["command"]["decoded_intent"])
                    )
                    self.assertEqual(parsed["arguments"], report["arguments"])

    def test_duplicate_packages_and_missing_frozen_inputs_never_claim_complete_selection(self):
        with self.assertRaises(Problem):
            self.app.describe_operation(
                "verify", {"bundle": str(self.source), "packages": ["P1", "P1"]}
            )
        empty = self.app.describe_operation("verify", {"bundle": str(self.source), "packages": []})
        self.assertFalse(empty["command"]["copyable"])
        self.assertIn("EMPTY_SELECTION", {item["code"] for item in empty["blockers"]})
        absent = self.app.describe_operation("scan", {})["command"]["decoded_intent"]
        with self.assertRaises(Problem):
            explanation.parse_intent(json.dumps(absent))

    def test_incomplete_or_inconsistent_receipt_never_claims_complete_copy(self):
        self.file("receipt-original", b"selected evidence")
        plan = self.plan()
        receipt = self.app.call("package_selection", {"plan_id": plan["id"], "criteria": {}})
        values = [
            {"format": receipt["format"], "package_count": 1},
            {**receipt, "criteria": []},
            {**receipt, "criteria": {"unknown": True}},
            {**receipt, "package_count": True},
            {**receipt, "matched_count": receipt["package_count"] + 1},
            {**receipt, "plan_fingerprint": "not-an-immutable-plan"},
            {**receipt, "plan_id": "a-different-plan"},
            {**receipt, "unclassified": "extra"},
        ]
        for candidate in values:
            candidate["selection_digest"] = hashlib.sha256(
                canonical(
                    {key: item for key, item in candidate.items() if key != "selection_digest"}
                )
            ).hexdigest()
            with self.subTest(candidate=candidate), self.no_operational_io():
                report = self.app.describe_operation(
                    "build",
                    {
                        "plan_id": plan["id"],
                        "output": str(self.base / "review-output"),
                        "selection": candidate,
                    },
                )
                self.assertFalse(report["command"]["copyable"])
                self.assertFalse(report["scope"]["selection"]["complete_input"])
                self.assertIsNone(report["scope"]["selection"]["count"])
                self.assertIn("SELECTION_INCOMPLETE", {row["code"] for row in report["blockers"]})
                with self.assertRaises(Problem):
                    explanation.parse_intent(json.dumps(report["command"]["decoded_intent"]))

    def test_path_role_and_nested_input_bounds_refuse_without_resource_access(self):
        for arguments in ({"bundles": [str(self.source)] * 257, "output": str(self.base / "out")},):
            with self.no_operational_io(), self.assertRaises(Problem):
                self.app.describe_operation("collection_restore", arguments)
        nested = {}
        current = nested
        for _ in range(explanation.MAX_DEPTH + 1):
            current["child"] = {}
            current = current["child"]
        with self.no_operational_io(), self.assertRaises(Problem):
            self.app.describe_operation(
                "settings_update", {"changes": nested, "expected_revision": 0}
            )

    def test_app_explanation_entry_does_not_enter_workspace_or_scratch_scope(self):
        with self.no_operational_io(), mock.patch(
            "archivist.workspace_access.scope",
            side_effect=AssertionError("Unexpected authority scope"),
        ):
            report = self.app.call(
                "operation_explain",
                {
                    "action": "tape_capture",
                    "arguments": {"device": "/dev/nonexistent", "output": "/unavailable/output"},
                },
            )
        self.assertEqual(report["action"], "tape_capture")
        self.assertFalse(report["command"]["copyable"])
        self.assertIn("tape_motion", {row["code"] for row in report["effects"]})

    def test_unopened_description_leaves_workspace_and_sources_unobserved(self):
        chosen = self.base / "unopened"
        with self.no_operational_io():
            result = Application.describe_unopened(
                "scan", {"root": str(self.base / "offline")}, workspace=chosen
            )
        self.assertFalse(chosen.exists())
        self.assertEqual(result["scope"]["settings_basis"], "built-in defaults only")
        self.assertFalse(result["command"]["copyable"])

    def test_workspace_lifecycle_preserves_edited_choices_without_observation_or_share_leak(self):
        chosen = self.base / "private-edited-workspace"
        source = self.base / "private-protected-original"
        with self.no_operational_io():
            first = self.app.describe_operation(
                "workspace", {"path": str(chosen), "protected_sources": [str(source)]}
            )
            changed = self.app.describe_operation(
                "workspace",
                {"path": str(chosen), "protected_sources": []},
                previous_digest=first["digest"],
            )
        self.assertEqual(first["scope"]["workspace"], str(chosen))
        self.assertEqual(first["arguments"]["protected_sources"], [str(source)])
        self.assertEqual([row["role"] for row in first["roles"]], ["workspace", "protected_source"])
        self.assertEqual(changed["status"], "STALE")
        self.assertEqual(changed["arguments"]["protected_sources"], [])
        self.assertFalse(first["command"]["copyable"])
        self.assertFalse(first["scope"]["live_observations"])
        for text in (first["copy"]["summary"], first["copy"]["structured"]):
            self.assertNotIn("private-edited", text)
            self.assertNotIn("private-protected", text)
        self.assertFalse(chosen.exists())
        self.assertFalse(source.exists())

    def test_workspace_lifecycle_refuses_malformed_inputs_passively(self):
        for values in (
            {"path": {}},
            {"protected_sources": "source"},
            {"protected_sources": [1]},
            {"secret": "value"},
        ):
            with self.subTest(values=values), self.no_operational_io(), self.assertRaises(Problem):
                self.app.describe_operation("workspace", values)

    def test_false_zero_empty_and_cached_origins_use_shared_resolution(self):
        self.app.call(
            "settings_update",
            {
                "changes": {"defaults.scan.hash_files": True, "defaults.build.parity_percent": 12},
                "expected_revision": 0,
            },
        )
        scan = self.app.describe_operation(
            "scan", {"root": str(self.source), "hash_files": False, "es": ""}
        )
        self.assertIs(scan["arguments"]["hash_files"], False)
        self.assertEqual(scan["arguments"]["es"], "")
        self.assertEqual(
            scan["arguments"],
            self.app.resolve_arguments(
                "scan", {"root": str(self.source), "hash_files": False, "es": ""}
            ),
        )
        build = self.app.describe_operation(
            "build", {"plan_id": "p", "output": str(self.base / "out"), "parity_percent": 0}
        )
        self.assertEqual(build["arguments"]["parity_percent"], 0)
        rows = {row["name"]: row for row in build["parameters"]}
        self.assertEqual(rows["parity_percent"]["origin"], "input")
        fallback = self.app.describe_operation(
            "build", {"plan_id": "p", "output": str(self.base / "out")}
        )
        self.assertEqual(fallback["arguments"]["parity_percent"], 12)
        self.assertEqual(
            {row["name"]: row for row in fallback["parameters"]}["parity_percent"]["origin"],
            "cached workspace",
        )

    def test_parameters_and_selection_change_digest_without_making_readiness_claim(self):
        args = {"plan_id": "p", "output": str(self.base / "out"), "packages": ["P1", "P2"]}
        first = self.app.describe_operation("build", args)
        equal = self.app.describe_operation("build", args, previous_digest=first["digest"])
        changed = self.app.describe_operation(
            "build", {**args, "packages": ["P1"]}, previous_digest=first["digest"]
        )
        self.assertEqual(equal["status"], "DRAFT")
        self.assertEqual(changed["status"], "STALE")
        self.assertEqual(first["scope"]["selection"]["count"], 2)
        self.assertFalse(first["scope"]["selection"]["live_verified"])

    def test_unresolved_form_scope_never_copies_partial_page(self):
        report = self.app.describe_operation(
            "build",
            {"plan_id": "p", "output": str(self.base / "out")},
            draft={"selection_scope": "sources", "source_snapshot_ids": ["S1"]},
        )
        self.assertFalse(report["command"]["copyable"])
        self.assertIsNone(report["copy"]["command"])
        self.assertIn("SELECTION_UNRESOLVED", {row["code"] for row in report["blockers"]})

    def test_all_selected_ids_survive_copy_or_copy_is_disabled_without_truncation(self):
        ids = ["PACKAGE-" + str(index) for index in range(1300)]
        report = self.app.describe_operation(
            "verify", {"bundle": str(self.source), "packages": ids}
        )
        self.assertEqual(report["arguments"]["packages"], ids)
        self.assertEqual(report["command"]["decoded_intent"]["arguments"]["packages"], ids)
        self.assertEqual(report["scope"]["selection"]["count"], 1300)

    def test_read_classification_does_not_hide_scratch_or_job_reconciliation_writes(self):
        duplicate = self.app.describe_operation("duplicates", {"plan_id": "p"})
        self.assertIn("scratch_write", {row["code"] for row in duplicate["effects"]})
        reconcile = self.app.describe_operation("job_reconcile", {"job_id": "j"})
        self.assertIn("control_write", {row["code"] for row in reconcile["effects"]})
        review = self.app.describe_operation("preflight_tape_write", {})
        codes = {row["code"] for row in review["effects"]}
        self.assertIn("device_control", codes)
        self.assertNotIn("tape_motion", codes)
        self.assertNotIn("tape_write", codes)

    def test_source_and_control_equal_paths_keep_same_redacted_alias(self):
        token = "private-owner-unique-string"
        chosen = str(self.base / token)
        result = self.app.describe_operation(
            "restore", {"bundle": chosen, "output": chosen, "native_metadata": "portable"}
        )
        for field in ("summary", "structured"):
            self.assertNotIn(token, result["copy"][field])
            self.assertNotIn(str(self.base), result["copy"][field])
        shared = json.loads(result["copy"]["structured"])
        roles = [row for row in shared["roles"] if row["role"] in ("archive_source", "restore")]
        self.assertEqual(roles[0]["path"], roles[1]["path"])
        self.assertFalse(shared["executable"])
        self.assertNotIn("argv", shared)

    def test_approval_and_lookup_secrets_never_enter_copy_fields(self):
        marker = "do-not-disclose-approval"
        report = self.app.describe_operation(
            "build", {"plan_id": "p", "output": str(self.base / "out"), "approval": marker}
        )
        self.assertNotIn(marker, json.dumps(report))
        lookup = self.app.describe_operation("job_lookup", {"idempotency_key": marker})
        self.assertNotIn(marker, json.dumps(lookup))
        self.assertFalse(lookup["command"]["copyable"])
        with self.assertRaises(Problem):
            self.app.describe_operation(
                "job_submit", {"action": "build", "arguments": {"approval": marker}}
            )

    def test_nul_control_bidi_and_unknown_inputs_fail_visibly(self):
        with self.assertRaises(Problem):
            self.app.describe_operation("scan", {"root": "bad\0path"})
        for value in ("bad\npath", "bad\u202epath", "bad\x7fpath"):
            report = self.app.describe_operation("scan", {"root": value})
            self.assertFalse(report["command"]["copyable"])
            row = next(item for item in report["parameters"] if item["name"] == "root")
            self.assertNotIn(value, row["display_value"])
        for args in (
            {"root": str(self.source), "hash_files": "false"},
            {"root": {"path": "x"}},
            {"root": "x", "_faults": {}},
            {"root": "x", "pretend": True},
        ):
            with self.subTest(args=args), self.assertRaises(Problem):
                self.app.describe_operation("scan", args)


class FrozenIntentTests(Fixture):
    def intent(self, action="scan", arguments=None):
        result = self.app.describe_operation(
            action, arguments or {"root": str(self.source), "hash_files": False}
        )
        return result["command"]["decoded_intent"]

    def invoke(self, intent, *, yes=True, encoded=False, workspace=None):
        text = json.dumps(intent)
        if encoded:
            text = base64.urlsafe_b64encode(text.encode()).decode()
        argv = [sys.executable, str(ROOT / "archivist.py"), "--json", "--quiet"]
        if yes:
            argv += ["--yes"]
        if workspace is not None:
            argv += ["--workspace", str(workspace)]
        argv += ["invoke", "--intent-base64" if encoded else "--intent-json", text]
        return subprocess.run(argv, capture_output=True, text=True, timeout=30)

    def reseal(self, value):
        value["digest"] = hashlib.sha256(
            canonical({key: item for key, item in value.items() if key != "digest"})
        ).hexdigest()
        return value

    def test_copy_omits_automatic_approval_and_refuses_without_fresh_workspace_consent(self):
        self.file("ordinary", b"original")
        result = self.app.describe_operation("scan", {"root": str(self.source)})
        self.assertNotIn("--yes", result["command"]["argv"])
        process = self.invoke(result["command"]["decoded_intent"], yes=False)
        self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
        self.assertIn("WORKSPACE_APPROVAL_REQUIRED", process.stderr)
        self.assertEqual(self.app.call("scans"), [])
        self.assertEqual((self.source / "ordinary").read_bytes(), b"original")

    def test_real_invocation_freezes_false_after_saved_defaults_change(self):
        self.file("ordinary", b"frozen source")
        intent = self.intent()
        self.app.call(
            "settings_update",
            {"changes": {"defaults.scan.hash_files": True}, "expected_revision": 0},
        )
        process = self.invoke(intent, encoded=True)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        report = json.loads(process.stdout)
        with Store(self.workspace) as store:
            hashes = store.db.execute(
                "SELECT sha256 FROM nodes WHERE snapshot_id=? AND kind='file'",
                (report["snapshot_id"],),
            ).fetchall()
        self.assertEqual([row[0] for row in hashes], [None])

    def test_real_build_invocation_gets_fresh_target_review_and_restorable_result(self):
        self.file("project/ordinary", b"independent exact command")
        plan = self.plan()
        target = self.base / "output with spaces"
        intent = self.intent(
            "build", {"plan_id": plan["id"], "output": str(target), "parity_percent": 0}
        )
        process = self.invoke(intent)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        built = json.loads(process.stdout)
        verified = self.app.call("verify", {"bundle": built["path"]})
        self.assertTrue(verified)
        self.assertEqual(
            (self.source / "project/ordinary").read_bytes(), b"independent exact command"
        )

    def test_corrupt_version_host_digest_unknown_fields_or_authority_refuse_before_open(self):
        baseline = self.intent()
        changes = [
            {"version": "0.0.0"},
            {"host": "foreign-host"},
            {"digest": "0" * 64},
            {"surprise": True},
            {"action": "__execute_shell"},
            {"arguments": {**baseline["arguments"], "approval": "old"}},
            {"arguments": {**baseline["arguments"], "_faults": {}}},
            {"arguments": {**baseline["arguments"], "hash_files": "false"}},
            {"arguments": {"root": str(self.source)}},
        ]
        for change in changes:
            intent = copy.deepcopy(baseline)
            intent.update(change)
            if "digest" not in change:
                self.reseal(intent)
            with self.subTest(change=change), mock.patch(
                "archivist.cli.approve_workspace",
                side_effect=AssertionError("Reached workspace review"),
            ):
                with self.assertRaises(Problem):
                    from archivist import cli

                    cli.execute(["invoke", "--intent-json", json.dumps(intent)])

    def test_duplicate_json_and_oversized_recursive_intent_are_rejected(self):
        text = json.dumps(self.intent())
        with self.assertRaises(Problem):
            explanation.parse_intent(text[:-1] + ', "action":"scan"}')
        with self.assertRaises(Problem):
            explanation.parse_intent("x" * (256 * 1024 + 1))
        with self.assertRaises(Problem):
            explanation.parse_intent("[" * 1000 + "]" * 1000)
        with self.assertRaises(Problem):
            explanation.parse_intent("!not-base64!", encoded=True)

    def test_wrong_workspace_and_changed_protection_binding_refuse(self):
        intent = self.intent()
        wrong = self.invoke(intent, workspace=self.base / "other")
        self.assertEqual(wrong.returncode, 2)
        self.assertIn("INTENT_WORKSPACE", wrong.stderr)
        self.assertFalse((self.base / "other").exists())
        intent["source_policy"]["digest"] = "0" * 64
        self.reseal(intent)
        stale = self.invoke(intent)
        self.assertEqual(stale.returncode, 2)
        self.assertIn("INTENT_PROTECTION", stale.stderr)


class ShellRoundTripTests(unittest.TestCase):
    hostile = [
        "",
        "plain",
        "two words",
        "quote'one",
        'quote"two',
        "$HOME",
        "$(touch should-not-exist)",
        "`command`",
        "%PATH%",
        "!bang",
        "caret^",
        "--leading-option",
        "Unicode-Ω-雪",
        "\\\\server\\share\\folder",
        "space slash\\",
        "semi;pipe|and&star*",
    ]

    def echo_argv(self, values):
        return [
            sys.executable,
            "-c",
            "import json,sys;print(json.dumps(sys.argv[1:],ensure_ascii=True))",
            *values,
        ]

    @unittest.skipIf(os.name == "nt", "POSIX shell qualification runs on POSIX hosts")
    def test_real_posix_shell_roundtrip_preserves_hostile_arguments(self):
        process = subprocess.run(
            ["sh", "-c", explanation.render_posix(self.echo_argv(self.hostile))],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), self.hostile)

    @unittest.skipUnless(os.name == "nt", "Native PowerShell qualification runs on Windows")
    def test_real_windows_powershell_legacy_safe_subset_and_refusals(self):
        tool = shutil.which("powershell.exe")
        self.assertIsNotNone(tool, "Windows qualification requires Windows PowerShell")
        values = [
            value
            for value in self.hostile
            if value and '"' not in value and not value.endswith("\\")
        ]
        command = explanation.render_powershell(self.echo_argv(values), legacy=True)
        process = subprocess.run(
            [tool, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), values)
        for value in ("", 'quote"two', "space slash\\"):
            with self.assertRaises(Problem):
                explanation.render_powershell([sys.executable, value], legacy=True)

    @unittest.skipUnless(os.name == "nt", "Native PowerShell qualification runs on Windows")
    def test_real_modern_powershell_standard_roundtrip(self):
        tool = shutil.which("pwsh.exe") or shutil.which("pwsh")
        self.assertIsNotNone(tool, "Windows qualification requires PowerShell 7.3+")
        process = subprocess.run(
            [
                tool,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                explanation.render_powershell(self.echo_argv(self.hostile)),
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), self.hostile)

    def test_shell_renderers_refuse_nul_control_and_bidi(self):
        for value in ("x\0y", "x\ny", "x\u202ey"):
            for renderer in (explanation.render_posix, explanation.render_powershell):
                with self.subTest(value=value, renderer=renderer), self.assertRaises(Problem):
                    renderer([sys.executable, value])


class WindowsPathModelTests(unittest.TestCase):
    """Exercise drive-dependent path grammar on every host without accessing it."""

    def windows_os(self):
        return mock.patch.object(
            explanation, "os", SimpleNamespace(name="nt", path=ntpath, getcwd=lambda: r"C:\review")
        )

    def test_rooted_path_freezes_current_drive_but_drive_relative_path_stays_blocked(self):
        with self.windows_os():
            for path in (r"\source", "/source"):
                self.assertEqual(explanation._absolute_path(path, r"C:\review"), r"C:\source")
                self.assertFalse(explanation._fully_qualified_path(path))
            self.assertEqual(explanation._absolute_path(r"D:source", r"C:\review"), r"D:source")
            self.assertFalse(explanation._fully_qualified_path(r"D:source"))
            self.assertEqual(
                explanation._absolute_path(r"\source", r"\\server\share\review"),
                r"\\server\share\source",
            )
            self.assertTrue(explanation._fully_qualified_path(r"\\server\share\source"))
            self.assertTrue(explanation._fully_qualified_path(r"C:\source"))
            values = explanation._freeze_paths(
                "collection_restore",
                {"bundles": [r"\archive"], "output": r"\restore"},
                r"C:\review",
            )
            self.assertEqual(values, {"bundles": [r"C:\archive"], "output": r"C:\restore"})

    def test_copied_intent_refuses_unfrozen_windows_drive_context_before_execution(self):
        with self.windows_os():
            valid = explanation._intent(
                "verify", {"bundle": r"C:\archive"}, r"C:\control", 0, [], None
            )
            self.assertEqual(explanation.parse_intent(json.dumps(valid)), valid)
            for field in ("source", "workspace", "protection"):
                for path in (r"\relative-to-current-drive", r"C:relative-to-drive-directory"):
                    value = copy.deepcopy(valid)
                    if field == "source":
                        value["arguments"]["bundle"] = path
                    elif field == "workspace":
                        value["workspace"] = path
                    else:
                        value["protected_sources"] = [path]
                    value["digest"] = hashlib.sha256(
                        canonical({key: item for key, item in value.items() if key != "digest"})
                    ).hexdigest()
                    with self.subTest(field=field, path=path), self.assertRaises(Problem):
                        explanation.parse_intent(json.dumps(value))

    def test_invoke_refuses_control_characters_even_in_manually_resealed_arguments(self):
        workspace = os.path.abspath("control-model")
        for character in ("\n", "\t", "\u202e"):
            intent = explanation._intent(
                "verify", {"bundle": os.path.abspath("archive" + character)}, workspace, 0, [], None
            )
            with self.subTest(character=character), self.assertRaises(Problem):
                explanation.parse_intent(json.dumps(intent))


if __name__ == "__main__":
    unittest.main()
