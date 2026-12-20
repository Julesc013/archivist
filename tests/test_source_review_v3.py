"""Source relocation and offline listings are independently reviewed writes."""

import contextlib
import hashlib
import io
from unittest import mock

from test_core import Fixture
from approval_helpers import approved_call, external_change
from archivist import cli, inventory
from archivist.util import Problem


class SourceReviewTests(Fixture):
    def test_file_replacement_or_option_drift_prevents_import(self):
        export = self.efu([["D:\\a", "12", "133000000000000000", "32"]])
        args = {"input": str(export), "root": "D:\\"}
        self.assert_problem("APPROVAL_REQUIRED", "import_efu", args)
        with mock.patch.object(inventory, "import_efu", side_effect=AssertionError("import")):
            review = self.app.call("preflight_import_efu", args)
            self.assertEqual(review["write_targets"], [])
            self.assertEqual(review["arguments"]["root"], args["root"])
            self.assertEqual(self.app.call("sources"), [])
            frozen = dict(args, approval=review["approval"])
            self.assert_problem("APPROVAL", "import_efu", dict(frozen, label="different"))
            export.rename(self.base / "old.efu")
            self.efu([["D:\\b", "12", "133000000000000000", "32"]])
            self.assert_problem("APPROVAL", "import_efu", frozen)
        self.assertEqual(self.app.call("scans"), [])
        result = approved_call(self.app, "import_efu", args)
        scan = self.app.call("browse", {"snapshot_id": result["snapshot_id"]})["scan"]
        self.assertEqual(
            scan["provenance"]["input_sha256"], hashlib.sha256(export.read_bytes()).hexdigest()
        )

    def test_freeze_checks_approval_again_after_dispatch(self):
        export = self.efu([])
        args = {"root": "E:\\", "input": str(export)}
        review = self.app.call("preflight_import_efu", args)
        original = inventory.import_efu

        def replace(*a, **kw):
            external_change(lambda: export.write_bytes(b"changed"))
            return original(*a, **kw)

        with mock.patch.object(inventory, "import_efu", side_effect=replace):
            self.assert_problem(
                "EFU_CHANGED", "import_efu", dict(args, approval=review["approval"])
            )
        self.assertEqual(self.app.call("scans"), [])

    def test_binding_rechecks_both_the_old_binding_and_the_new_directory(self):
        sid = self.scan()["source_id"]
        target = self.base / "new"
        target.mkdir()
        args = {"source_id": sid, "root": str(target)}
        self.assert_problem("APPROVAL_REQUIRED", "bind", args)
        self.assert_problem(
            "APPROVAL_REQUIRED", "job_submit", {"action": "bind", "arguments": args}
        )
        review = self.app.call("preflight_bind", args)
        target.rename(self.base / "other")
        target.mkdir()
        self.assert_problem("APPROVAL", "bind", dict(args, approval=review["approval"]))
        self.assertEqual(self.app.call("sources")[0]["root"], str(self.source))
        fresh = self.app.call("preflight_bind", args)
        approved_call(self.app, "bind", dict(args, root=str(self.base / "other")))
        self.assert_problem("APPROVAL", "bind", dict(args, approval=fresh["approval"]))
        self.assertEqual(approved_call(self.app, "bind", args)["root"], str(target))

    def test_cli_decline_never_records_a_binding_or_listing(self):
        sid = self.scan()["source_id"]
        old = self.app.call("sources")
        target = self.base / "new"
        target.mkdir()
        for tail in (
            ["bind", sid, str(target)],
            ["import-efu", str(self.efu([])), "--root", "E:\\"],
        ):
            args = ["--workspace", str(self.workspace), "--quiet", "--json", *tail]
            with mock.patch.object(cli.sys.stdin, "isatty", return_value=True), mock.patch.object(
                cli, "_prompt", return_value="NO"
            ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(Problem) as caught:
                    cli.execute(args)
                self.assertEqual(caught.exception.code, "NOT_APPROVED")
            self.assertEqual(self.app.call("sources"), old)
            self.assertEqual(len(self.app.call("scans")), 1)
