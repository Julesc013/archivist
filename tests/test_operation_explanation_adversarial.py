"""Independent regressions for copied intent versus the actual shared services.

Inputs are inert names and owned temporary fixtures; no real devices are opened.
The archive-read observer records actual Python open audit events rather than
accepting the explanation's own effect declarations as its oracle.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest import mock

from test_core import Fixture
from archivist import operation_explanation as explanation, source_media_native
from archivist.util import Problem, digest, root_identity


@contextmanager
def archive_reads(root):
    calls = []
    active = [True]
    ident = threading.get_ident()
    prefix = str(root) + os.sep

    def observed(event, arguments):
        if not active[0] or threading.get_ident() != ident or event != "open":
            return
        path = arguments[0]
        if not isinstance(path, (str, bytes, os.PathLike)):
            return
        spelling = os.path.abspath(os.fsdecode(path))
        if spelling.startswith(prefix) and len(calls) < 1000:
            calls.append(spelling)

    sys.addaudithook(observed)
    try:
        yield calls
    finally:
        active[0] = False


class ExplanationBoundaryTests(Fixture):
    def test_nested_home_paths_cannot_be_presented_as_frozen_runnable_intent(self):
        cases = (
            (
                "collection_restore",
                {"bundles": ["~/archive"], "output": str(self.base / "restore")},
            ),
            (
                "transport_write",
                {
                    "bundles": [str(self.base / "archive")],
                    "media": [{"path": "~/transport", "capacity": 1000000}],
                },
            ),
            ("batch_plan", {"copies": [{"bundle": "~/archive", "destination": "destination-id"}]}),
            ("source_media_update", {"roots": ["~/source"], "expected_revision": 0}),
        )
        for action, arguments in cases:
            with self.subTest(action=action):
                report = self.app.describe_operation(action, arguments)
                self.assertFalse(report["command"]["copyable"])
                self.assertIsNone(report["copy"]["command"])
                self.assertIn("PATH_UNRESOLVED", {item["code"] for item in report["blockers"]})

    def test_optional_tool_root_is_frozen_at_description_cwd(self):
        cwd = str(self.base / "description-cwd")
        result = explanation.describe(
            "settings_check",
            {"root": "relative-source"},
            workspace=str(self.workspace),
            cwd=cwd,
            settings_document=explanation.default_settings(),
        )
        self.assertEqual(result["arguments"]["root"], os.path.join(cwd, "relative-source"))
        self.assertTrue(result["command"]["copyable"])
        self.assertEqual(
            explanation.parse_intent(json.dumps(result["command"]["decoded_intent"]))["arguments"][
                "root"
            ],
            result["arguments"]["root"],
        )

    def test_bootstrap_copyable_means_its_own_parser_accepts_workspace_and_protection(self):
        cases = (
            {"workspace": str(self.workspace), "protected_sources": ["relative-source"]},
            {"workspace": str(self.base / "control\nworkspace")},
            {
                "workspace": str(self.workspace),
                "protected_sources": [str(self.base / "source\u202eidentity")],
            },
        )
        for options in cases:
            with self.subTest(options=options):
                report = explanation.describe("verify", {"bundle": str(self.source)}, **options)
                if report["command"]["copyable"]:
                    parsed = explanation.parse_intent(
                        json.dumps(report["command"]["decoded_intent"])
                    )
                    self.assertTrue(
                        all(os.path.isabs(path) for path in parsed["protected_sources"])
                    )
                else:
                    self.assertIsNone(report["copy"]["command"])

    def test_explicit_empty_source_designation_is_a_complete_clear_operation(self):
        report = self.app.describe_operation(
            "source_media_update", {"roots": [], "expected_revision": 0}
        )
        self.assertTrue(report["command"]["copyable"], report["blockers"])
        self.assertEqual(report["command"]["decoded_intent"]["arguments"]["roots"], [])
        self.assertNotIn("MISSING_INPUT", {item["code"] for item in report["blockers"]})

    def test_unsupported_selection_receipts_are_not_advertised_as_runnable(self):
        for action in ("verify", "restore", "collection_restore"):
            arguments = (
                {"bundle": str(self.source)}
                if action != "collection_restore"
                else {"bundles": [str(self.source)]}
            )
            if action != "verify":
                arguments["output"] = str(self.base / "restore")
            arguments["selection"] = {
                "format": "ArchivistPackageSelection/1",
                "plan_id": "p",
                "selection_digest": "a" * 64,
            }
            with self.subTest(action=action):
                try:
                    report = self.app.describe_operation(action, arguments)
                except Problem as exc:
                    self.assertIn(exc.code, ("ARGUMENTS", "SELECTION_ACTION"))
                else:
                    self.assertFalse(report["command"]["copyable"])

    def test_duplicate_cli_explanation_json_is_rejected_without_workspace_effect(self):
        from archivist import cli

        with mock.patch(
            "archivist.application.Application.describe_unopened",
            side_effect=AssertionError("Ambiguous JSON reached description"),
        ):
            with self.assertRaises(Problem):
                cli.execute(
                    [
                        "explain",
                        "verify",
                        "--arguments-json",
                        '{"bundle":"first","bundle":"second"}',
                    ]
                )

    def test_redacted_text_summary_keeps_curated_warnings_and_missing_input_blockers(self):
        reports = (
            self.app.describe_operation(
                "restore",
                {
                    "bundle": str(self.source),
                    "output": str(self.base / "private-restore"),
                    "native_metadata": "discard",
                },
            ),
            self.app.describe_operation("build", {}),
        )
        for report in reports:
            with self.subTest(action=report["action"]):
                self.assertTrue(report["warnings"] or report["blockers"])
                for detail in report["warnings"] + report["blockers"]:
                    self.assertIn(detail["message"], report["copy"]["summary"])
                self.assertNotIn(str(self.base), report["copy"]["summary"])

    def test_known_stale_copied_policy_refuses_before_control_workspace_review(self):
        from archivist import cli

        intent = self.app.describe_operation("verify", {"bundle": str(self.source)})["command"][
            "decoded_intent"
        ]
        unopened = self.base / "must-remain-unopened"
        intent["workspace"] = str(unopened)
        intent["source_policy"]["digest"] = "0" * 64
        intent["digest"] = digest({key: value for key, value in intent.items() if key != "digest"})
        with mock.patch(
            "archivist.cli.approve_workspace",
            side_effect=AssertionError("Stale policy reached write approval"),
        ):
            with self.assertRaises(Problem) as caught:
                cli.execute(["--yes", "invoke", "--intent-json", json.dumps(intent)])
        self.assertEqual(caught.exception.code, "INTENT_PROTECTION")
        self.assertFalse(unopened.exists())


class ExplanationServiceCorrespondenceTests(Fixture):
    def test_actual_frozen_receipt_digest_is_exposed_and_complete_receipt_is_copied(self):
        self.file("original", b"complete selection")
        plan = self.plan()
        receipt = self.app.call("package_selection", {"plan_id": plan["id"], "criteria": {}})
        report = self.app.describe_operation(
            "build", {"plan_id": plan["id"], "output": str(self.base / "out"), "selection": receipt}
        )
        self.assertEqual(report["scope"]["selection"]["digest"], receipt["selection_digest"])
        self.assertEqual(report["command"]["decoded_intent"]["arguments"]["selection"], receipt)

    def test_empty_package_list_cannot_display_zero_when_actual_review_selects_all(self):
        self.file("original", b"this must not be misrepresented as zero selected packages")
        plan = self.plan()
        arguments = {"plan_id": plan["id"], "output": str(self.base / "out"), "packages": []}
        actual = self.app.call("preflight_build", arguments)
        self.assertGreater(len(actual["packages"]), 0)
        report = self.app.describe_operation("build", arguments)
        selected = report["scope"]["selection"]
        self.assertFalse(
            report["command"]["copyable"]
            and selected.get("kind") == "EXPLICIT_PACKAGES"
            and selected.get("count") == 0
        )
        self.assertFalse((self.base / "out").exists())
        self.assertEqual(
            (self.source / "original").read_bytes(),
            b"this must not be misrepresented as zero selected packages",
        )

    def test_actual_archive_metadata_reads_are_declared_for_review_and_allocation(self):
        self.file("original", b"read-only archive metadata evidence")
        plan = self.plan()
        built = self.build(plan)
        bundle = Path(built["path"])
        cases = (
            ("plan_review", {"plan_id": plan["id"], "bundle": str(bundle)}),
            (
                "allocate",
                {
                    "plan_id": plan["id"],
                    "bundle": str(bundle),
                    "media": [{"id": "disk", "capacity": 10000000}],
                },
            ),
            ("duplicates", {"plan_id": plan["id"], "bundle": str(bundle)}),
        )
        for action, arguments in cases:
            with self.subTest(action=action):
                with archive_reads(bundle) as calls:
                    report = self.app.describe_operation(action, arguments)
                    self.assertEqual(calls, [])
                    self.app.call(action, arguments)
                self.assertGreater(
                    len(calls), 0, "The independent oracle did not observe archive access"
                )
                codes = {item["code"] for item in report["effects"]}
                self.assertIn("metadata_read", codes)
                self.assertIn("host_read_effects", codes)

    def test_source_policy_cache_tracks_explicit_update_without_description_io(self):
        def observe(path, *, device=False):
            current = Path(path)
            while not current.exists():
                current = current.parent
            kind = "source" if Path(path) == self.source else "control"
            return {
                "platform": "model-host",
                "volume": kind,
                "backing": [kind],
                "pool": None,
                "driver": "model-driver",
                "kind": "filesystem",
                "node": root_identity(current),
            }

        with mock.patch.object(source_media_native, "observe", side_effect=observe):
            arguments = {"roots": [str(self.source)], "expected_revision": 0}
            review = self.app.call("preflight_source_media_update", arguments)
            policy = self.app.call(
                "source_media_update", {**arguments, "approval": review["approval"]}
            )
            with mock.patch(
                "archivist.source_media.read", side_effect=AssertionError("Passive policy read")
            ), mock.patch.object(
                source_media_native, "observe", side_effect=AssertionError("Passive media query")
            ):
                report = self.app.describe_operation("verify", {"bundle": str(self.source)})
        intent = report["command"]["decoded_intent"]
        self.assertEqual(intent["protected_sources"], [str(self.source)])
        self.assertEqual(
            intent["source_policy"], {"revision": policy["revision"], "digest": digest(policy)}
        )
        for field in ("summary", "structured"):
            self.assertNotIn(str(self.source), report["copy"][field])


if __name__ == "__main__":
    unittest.main()
