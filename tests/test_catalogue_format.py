"""Automatic transitions preserve inline bytes and sealed helper obligations."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from archivist import capacity, catalogue_format, recovery
from archivist.util import canonical, Problem


def fixture(count=8):
    refs = [
        dict(
            package_id=f"P{i:06d}",
            receipt=f"packages/name/P{i:06d}/receipt.json",
            receipt_sha256="1" * 64,
            logical_bytes=i,
            name="雪",
        )
        for i in range(1, count + 1)
    ]
    return dict(
        format="AP20Archive/1",
        helper_capabilities=list(recovery.HELPER_CAPABILITIES),
        planned_packages=count,
        scope="COMPLETE_PLAN",
        packages=refs,
    )


class CatalogueWire(unittest.TestCase):
    def test_exact_fit_and_one_byte_over(self):
        value = fixture()
        data = canonical(value) + b"\n"
        with patch.object(recovery, "MAX_JSON", len(data)):
            self.assertIs(catalogue_format.for_publication(value), value)
            self.assertEqual(b"".join(catalogue_format.chunks(value)), data)
        with patch.object(recovery, "MAX_JSON", len(data) - 1):
            large = catalogue_format.for_publication(value)
            self.assertEqual(large["catalogue_layout"], recovery.PAGED_CATALOGUE)
            self.assertNotIn("catalogue_layout", value)
            encoded = b"".join(catalogue_format.chunks(large))
            self.assertEqual(json.loads(encoded), large)
            self.assertEqual(catalogue_format.checksum(large), hashlib.sha256(encoded).hexdigest())
            with tempfile.TemporaryDirectory() as base:
                path = Path(base).resolve() / "ARCHIVE.json"
                catalogue_format.write(path, large)
                read, digest = recovery.read_catalogue(path)
                self.assertEqual(large, read)
                self.assertEqual(
                    catalogue_format.selection_digest(read),
                    hashlib.sha256(canonical(large)).hexdigest(),
                )
                self.assertEqual(digest, catalogue_format.checksum(read))
                self.assertEqual(list(recovery.catalogue_references(read)), value["packages"])

    def test_copy_record_size_does_not_grow_with_detailed_results(self):
        count = 10_000
        ids = [f"P{i:06d}" for i in range(1, count + 1)]
        rows = [dict(package_id=ident, detail="a" * 500) for ident in ids]
        report = dict(
            state="CONTENTS_VERIFIED",
            verification_selection_scope="ALL_AVAILABLE_PACKAGES",
            packages=count,
            available_packages=count,
            selected_package_ids=ids,
            results=rows,
            catalogue_sha256="b" * 64,
            parity_state="VERIFIED",
        )
        self.assertGreater(len(canonical(rows[0])) * count, capacity.COPY_SET_ALLOWANCE_BYTES)
        record = catalogue_format.verification_record(report)
        self.assertLess(len(canonical(record)), 1024)
        self.assertEqual(record["parity_state"], "VERIFIED")
        self.assertEqual(record["catalogue_sha256"], report["catalogue_sha256"])
        self.assertEqual(len(report["results"]), count)
        for changed in (
            dict(results=rows[:-1]),
            dict(selected_package_ids=ids[::-1]),
            dict(verification_selection_scope="SELECTED_PACKAGES"),
        ):
            with self.assertRaises(Problem) as error:
                catalogue_format.verification_record(dict(report, **changed))
            self.assertEqual(error.exception.code, "READBACK_COVERAGE")

    def test_sealed_legacy_helper_cannot_gain_an_unadvertised_layout(self):
        value = fixture()
        del value["helper_capabilities"]
        with patch.object(recovery, "MAX_JSON", 1024), self.assertRaises(Problem) as error:
            catalogue_format.for_publication(value)
        self.assertEqual(error.exception.code, "CATALOGUE_HELPER")
        self.assertNotIn("catalogue_layout", value)

    def test_oversized_row_does_not_replace_an_existing_catalogue(self):
        value = fixture()
        value["packages"][-1]["detail"] = "a" * 2048
        with tempfile.TemporaryDirectory() as base, patch.object(recovery, "MAX_JSON", 1024):
            large = catalogue_format.for_publication(value)
            path = Path(base).resolve() / "ARCHIVE.json"
            path.write_bytes(b"previous")
            with self.assertRaisesRegex(recovery.RecoveryError, "Oversized package reference"):
                catalogue_format.write(path, large, replace=True)
            self.assertEqual(path.read_bytes(), b"previous")
            self.assertEqual(list(path.parent.iterdir()), [path])
