"""Exercise the production publication transaction on both sides of the inline boundary."""

from pathlib import Path
from unittest.mock import patch

import test_build_generations
import test_copy_commit_reader
from approval_helpers import approved_call
from test_core import Fixture

from archivist import catalogue_format, kit_publication, recovery
from archivist.util import Problem


def controls(root):
    return {name: (root / name).read_bytes() for name in kit_publication.FILES}


class PagedPublicationTests(Fixture):
    def test_interrupted_promotion_restores_sealed_prefix_then_resumes(self):
        plan, result = test_build_generations.BuildGenerationTests.partial(self)
        root = Path(result["path"])
        before = controls(root)
        original = kit_publication.replace_file
        injected = []

        def interrupt(source, destination, expected):
            if source.parent.name == "new" and destination.name == "SHA256SUMS":
                injected.append((root / "ARCHIVE.json").read_bytes())
                raise OSError("interrupted before seal")
            return original(source, destination, expected)

        with patch.object(catalogue_format, "_fits_inline", return_value=False):
            with patch.object(kit_publication, "replace_file", interrupt):
                with self.assertRaises((OSError, Problem)):
                    self.build(plan)
            self.assertEqual(len(injected), 1)
            self.assertTrue(injected[0].startswith(recovery.CATALOGUE_PREFIX))
            self.assertEqual(controls(root), before)
            self.assertFalse((root / kit_publication.TRANSACTION).exists())
            self.assertEqual(recovery.validate_kit(root)["index"]["scope"], "PARTIAL_PLAN")
            self.build(plan)
        after = controls(root)
        index = recovery.validate_kit(root)["index"]
        self.assertIsInstance(index["packages"], recovery.PackagePages)
        self.assertEqual(index["scope"], "COMPLETE_PLAN")
        self.build(plan)
        self.assertEqual(controls(root), after)

    def test_extension_cannot_give_an_old_helper_new_capabilities(self):
        self.file("payload", b"data")
        plan = self.plan()
        rows = self.app.call("packages", {"plan_id": plan["id"]})["packages"]
        dirs = [row["id"] for row in rows if row["kind"] == "directories"]
        root = test_copy_commit_reader.HelperCapabilityTests._legacy_build(
            self, plan, packages=dirs
        )
        before = controls(root)
        with patch.object(catalogue_format, "_fits_inline", return_value=False):
            with self.assertRaises(Problem) as failure:
                self.build(plan)
        self.assertEqual(failure.exception.code, "CATALOGUE_HELPER")
        self.assertEqual(controls(root), before)
        self.assertEqual(recovery.validate_kit(root)["index"]["scope"], "PARTIAL_PLAN")

    def test_disk_copy_preserves_full_and_selected_kits_on_retry(self):
        self.file("payload", b"data")
        with patch.object(catalogue_format, "_fits_inline", return_value=False):
            root = Path(self.build()["path"])
        source = recovery.validate_kit(root)["index"]
        refs = source["packages"]
        self.assertGreater(len(refs), 1)
        dest = approved_call(
            self.app, "destination", {"path": str(self.base / "disk"), "label": "disk"}
        )
        for selection in ({}, {"packages": [refs[0]["package_id"]]}):
            args = dict(bundle=str(root), destination=dest["id"], **selection)
            review = self.app.call("preflight_copy", args)
            result = self.app.call("copy", dict(args, approval=review["approval"]))
            self.assertEqual(result["state"], "COPY_READBACK")
            target = Path(result["path"])
            index = recovery.validate_kit(target)["index"]
            self.assertEqual(index["scope"], "PARTIAL_PLAN" if selection else "COMPLETE_PLAN")
            self.assertEqual(index["packages"], refs[:1] if selection else refs)
            self.assertTrue(
                self.app.call("copy", dict(args, approval=review["approval"]))["reused"]
            )
