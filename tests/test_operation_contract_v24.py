"""Approval and CLI outcome contracts exercised through real and modeled clients."""

import csv
import json
import subprocess
import sys
from types import SimpleNamespace

from archivist.util import Problem
from approval_helpers import approved_arguments
from test_core import Fixture, ROOT
from archivist import cli, operations
from archivist.jobs import Journal


APPROVAL_ACTIONS = tuple(operations.APPROVALS)


class OperationContractTests(Fixture):
    def test_operation_inventory_matches_client_contracts_and_lifecycles(self):
        from archivist import operation_explanation as explanation

        path = ROOT / "docs/plans/3.0/operation-surfaces.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            records = list(csv.DictReader(stream))
        inventory = {row["operation"]: row for row in records}
        self.assertEqual(len(inventory), len(records), "duplicate operation")
        clients = {row["name"]: row for row in self.app.call("operations")["operations"]}
        self.assertEqual(set(inventory), set(clients) | set(explanation.LIFECYCLES))
        for name, row in inventory.items():
            with self.subTest(action=name):
                self.assertTrue(row["proposed_home"] and row["proposed_interaction"])
                if name in explanation.LIFECYCLES:
                    self.assertEqual(row["current_registry"], "lifecycle")
                    self.assertFalse(row["current_review_action"] or row["current_group"])
                    continue
                live = clients[name]
                self.assertEqual(row["current_registry"], "read" if live["read_only"] else "write")
                self.assertEqual(row["current_review_action"], live["preflight_action"] or "")
                action = name[len("preflight_") :] if name.startswith("preflight_") else name
                self.assertEqual(row["current_group"], explanation.GROUP[action])

    def invoke(self, *arguments):
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "archivist.py"),
                "--yes",
                "--workspace",
                str(self.workspace),
                "--quiet",
                "--json",
                *arguments,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_real_queued_transport_image_write_and_read_complete(self):
        self.file("project/payload", b"archive transport approval " * 50)
        built = self.build()
        image = self.base / "image"
        output = self.base / "extracted"
        cases = (
            (
                "transport_write",
                {
                    "bundles": [built["path"]],
                    "media": [{"id": "fixture", "path": str(image), "capacity": 10_000_000}],
                },
            ),
            ("transport_read", {"image": str(image), "output": str(output)}),
        )
        for action, arguments in cases:
            with self.subTest(action=action):
                document = self.base / (action + ".json")
                document.write_text(json.dumps(arguments))
                process = self.invoke(
                    "jobs", "submit", action, "--arguments", str(document), "--yes", "--run"
                )
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                row = json.loads(process.stdout)
                self.assertEqual(row["state"], "COMPLETE", row)
                self.assertTrue(row["arguments"]["approval"])
                self.assertIsNone(row["error"])
        self.assertTrue(list(output.rglob("ARCHIVE.json")))

    def test_approval_argument_policy_is_independent_of_operation_execution(self):
        from archivist.operations import require_approval

        for action in sorted(APPROVAL_ACTIONS):
            for args in ({}, {"approval": ""}, {"approval": False}):
                with self.subTest(action=action, arguments=args):
                    with self.assertRaises(Problem, msg="[oracle:approval-admission]") as caught:
                        require_approval(action, args)
                    self.assertEqual(
                        caught.exception.code,
                        "APPROVAL_REQUIRED",
                        msg="[oracle:approval-admission]",
                    )

    def test_every_approval_action_has_typed_direct_and_queue_admission(self):
        for action in APPROVAL_ACTIONS:
            for args in ({}, {"approval": ""}, {"approval": False}):
                with self.subTest(action=action, arguments=args):
                    self.assert_problem("APPROVAL_REQUIRED", action, args)
                    self.assert_problem(
                        "APPROVAL_REQUIRED", "job_submit", {"action": action, "arguments": args}
                    )
        self.assertEqual(self.app.call("jobs"), [])

    def test_queued_clients_use_same_current_preflight_for_every_approved_action(self):
        path = self.base / "arguments.json"
        path.write_text(json.dumps({"approval": "stale"}))
        options = SimpleNamespace(quiet=True, progress_jsonl=False)
        for action in APPROVAL_ACTIONS:
            calls = []

            class Client:
                def call(self, name, arguments, progress=None):
                    calls.append((name, arguments))
                    if name == "preflight_" + action:
                        return {"approval": "current-" + action}
                    return {"id": "observed", "state": "QUEUED"}

            cli.execute_jobs(
                Client(),
                {
                    "job_command": "submit",
                    "action": action,
                    "arguments": str(path),
                    "yes": True,
                    "run": False,
                },
                options,
            )
            self.assertEqual(calls[0], ("preflight_" + action, {}))
            self.assertEqual(calls[1][1]["arguments"]["approval"], "current-" + action)

    def test_transport_retry_rechecks_approval_but_native_retry_does_not_probe_device(self):
        journal = Journal(self.workspace)
        for action in ("transport_write", "transport_read", "tape_write", "tape_capture"):
            row = journal.enqueue(self.app, action, {"approval": "old"})
            journal.claim(row["id"], "stopped-owner")
            journal.recover()
            calls = []

            class Changed:
                def call(self, name, args, progress=None):
                    calls.append(name)
                    return {"approval": "new"}

            report = journal.reconcile(Changed(), row["id"])
            self.assertFalse(report["may_retry"])
            self.assertEqual(calls, [] if action.startswith("tape_") else ["preflight_" + action])
            self.assertEqual(journal.show(row["id"])["arguments"]["approval"], "old")

    def test_lookup_observes_committed_idempotency_without_submitting(self):
        self.assertIsNone(self.app.call("job_lookup", {"idempotency_key": "unknown"})["job"])
        row = self.app.call(
            "job_submit",
            {
                "action": "scan",
                "arguments": approved_arguments(
                    self.app, "scan", {"root": str(self.source), "backend": "filesystem"}
                ),
                "idempotency_key": "request-1",
            },
        )
        found = self.app.call("job_lookup", {"idempotency_key": "request-1"})["job"]
        self.assertEqual(found["id"], row["id"])
        self.assertEqual(found["state"], "QUEUED")
        self.assertEqual(len(self.app.call("jobs")), 1)
        for key in (None, "", "x" * 129, 1):
            self.assert_problem("IDEMPOTENCY_KEY", "job_lookup", {"idempotency_key": key})

    def test_every_write_uses_one_admission_policy_for_description_and_execution(self):
        from archivist import application, operation_explanation

        writes = application.WRITE_ACTIONS
        self.assertFalse(set(operations.APPROVALS) & set(operations.DIRECT))
        self.assertFalse(application.READ_ACTIONS & writes)
        self.assertEqual(
            operation_explanation.registry_actions(), application.READ_ACTIONS | writes
        )
        rows = {r["name"]: r for r in self.app.call("operations")["operations"]}
        for action in operations.DIRECT:
            with self.subTest(action=action):
                row = rows[action]
                self.assertFalse(row["approval_required"] or row["read_only"])
                self.assertEqual(row["queueable"], action not in operations.JOB_CONTROLS)
                report = self.app.describe_operation(action, {})
                self.assertEqual(row["admission"], report["authority"]["admission"])
                self.assertIn(row["admission"]["detail"], str(report["procedure"]))
                self.assertIn("control_write", {e["code"] for e in row["effects"]})
                self.assertFalse(
                    {"output_write", "deletion", "tape_write"} & {e["code"] for e in row["effects"]}
                )
        self.assertEqual(rows["job_reconcile"]["admission"]["basis"], "job")
        self.assertEqual(rows["verify"]["admission"]["basis"], "readback")
        self.assertEqual(rows["ram_discard"]["admission"]["basis"], "session")
        self.assertEqual(rows["copy"]["admission"]["basis"], "review")

    def test_operation_catalogue_matches_registered_clients_and_scan_review(self):
        result = self.invoke("operations")
        self.assertEqual(result.returncode, 0, result.stderr)
        catalogue = json.loads(result.stdout)
        self.assertEqual(catalogue["format"], "ArchivistOperationContracts/2")
        rows = {row["name"]: row for row in catalogue["operations"]}
        self.assertGreaterEqual(
            {name for name, row in rows.items() if row["approval_required"]}, set(APPROVAL_ACTIONS)
        )
        for action in APPROVAL_ACTIONS:
            self.assertEqual(rows[action]["preflight_action"], "preflight_" + action)
            self.assertIn(rows[action]["preflight_action"], rows)
            self.assertTrue(rows[action]["queueable"])
        for action in ("settings_update", "settings_reset"):
            self.assertTrue(rows[action]["approval_required"])
        self.assertEqual(rows["tape_write"]["retry_class"], "device_reconciliation")
        self.assertFalse(rows["job_cancel"]["queueable"])
