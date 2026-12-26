"""Exercise the production publication transaction on both sides of the inline boundary."""

import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import test_build_generations
import test_copy_commit_reader
from approval_helpers import approved_call
from test_core import Fixture

from archivist import archive_html, artifacts, catalogue_format, kit_publication, recovery
from archivist.util import Problem, canonical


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
            detail = result["verification"]
            stored = json.loads((target / "REPLICA.json").read_bytes())["verification"]
            self.assertNotIn("results", stored)
            self.assertNotIn("selected_package_ids", stored)
            self.assertEqual(stored["catalogue_sha256"], detail["catalogue_sha256"])
            self.assertEqual(stored["scope"], detail["scope"])
            expected = b"".join(canonical(row) + b"\n" for row in detail["results"])
            self.assertEqual(
                stored["package_results_jsonl_sha256"], hashlib.sha256(expected).hexdigest()
            )
            self.assertEqual(index["scope"], "PARTIAL_PLAN" if selection else "COMPLETE_PLAN")
            self.assertEqual(index["packages"], refs[:1] if selection else refs)
            self.assertTrue(
                self.app.call("copy", dict(args, approval=review["approval"]))["reused"]
            )

    def test_large_html_alone_negotiates_paging_before_sealing(self):
        self.file("payload")
        render = archive_html.write_catalogue

        def expanded(root, index, *, output_root):
            render(root, index, output_root=output_root)
            with (output_root / "ARCHIVE.html").open("ab") as stream:
                stream.write(b" " * (recovery.MAX_JSON + 1 - stream.tell()))

        budget = 2 * recovery.MAX_LINE - 1
        with patch.object(recovery, "MAX_JSON", budget), patch.object(
            archive_html, "write_catalogue", expanded
        ):
            root = Path(self.build()["path"])
            self.assertLess((root / "ARCHIVE.json").stat().st_size, budget)
            self.assertEqual((root / "ARCHIVE.html").stat().st_size, budget + 1)
            self.assertIsInstance(
                recovery.validate_kit(root)["index"]["packages"], recovery.PackagePages
            )

    def test_allocation_and_copy_size_the_selected_controls_before_file_limit_checks(self):
        self.file("A/file", b"a" * 65536)
        self.file("B/file", b"b" * 65536)
        plan = self.plan()
        original = artifacts.build_package
        helper_size = Path(recovery.__file__).stat().st_size

        def annotated(*args, **kwargs):
            ref = original(*args, **kwargs)
            if ref["logical_bytes"]:
                ref["fixture_note"] = "x" * helper_size
            return ref

        with patch.object(artifacts, "build_package", annotated), patch.object(
            catalogue_format, "_fits_inline", return_value=False
        ):
            root = Path(self.build(plan)["path"])
        maximum = helper_size + 16384
        self.assertGreater((root / "ARCHIVE.json").stat().st_size, maximum)
        media = [dict(id=f"disk-{n}", capacity=10_000_000, max_file=maximum) for n in range(2)]
        result = self.app.call("allocate", dict(plan_id=plan["id"], media=media))
        self.assertFalse(result["unallocated"])
        self.assertTrue(result["metadata_dependencies_complete"])
        for medium in result["media"]:
            self.assertEqual(len(medium["payload_package_ids"]), 1)
            dest = approved_call(
                self.app,
                "destination",
                dict(
                    path=str(self.base / medium["id"]),
                    label=medium["id"],
                    capacity=medium["used"],
                    max_file=maximum,
                ),
            )
            args = dict(bundle=str(root), destination=dest["id"])
            self.assert_problem("DEST_FILE_LIMIT", "preflight_copy", args)
            args["packages"] = medium["packages"]
            review = self.app.call("preflight_copy", args)
            self.assertEqual(review["estimated_additional_bytes"], medium["used"])
            copied = self.app.call("copy", dict(args, approval=review["approval"]))
            actual = controls(Path(copied["path"]))
            self.assertEqual(sum(map(len, actual.values())), medium["recovery_kit_bytes"])
            self.assertLessEqual(max(map(len, actual.values())), maximum)
