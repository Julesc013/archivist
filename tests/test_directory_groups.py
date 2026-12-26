"""Directory coverage with independently encoded ranges and missing media."""

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from test_core import Fixture
from archivist import recovery, capacity, collection_restore, tape_transport
from archivist import archive_catalogues, catalogue_format
from archivist.progress import Progress
from archivist.util import hash_file, Problem


def declaration(end=10**12):
    return dict(
        planned_packages=end + 2,
        sources=[dict(namespace="one"), dict(namespace="two")],
        directory_metadata_groups=[
            dict(namespace="one", payloads=[[1, 3], [7, end]], directories=["P000004"]),
            dict(
                namespace="two",
                payloads=[[5, 6]],
                directories=[f"P{end + 1:06d}", f"P{end + 2:06d}"],
            ),
        ],
    )


class DirectoryGroupReader(TestCase):
    def test_sparse_lookup_never_materialises_missing_members(self):
        groups, metadata = recovery.directory_dependencies(declaration())
        self.assertEqual(len(metadata), 3)
        self.assertEqual(groups.get("P000002"), ["P000004"])
        self.assertEqual(groups.get("P000006"), ["P1000000000001", "P1000000000002"])
        self.assertEqual(groups.get("P1000000000000"), ["P000004"])
        self.assertIsNone(groups.get("P000004"))
        self.assertFalse(groups.knows("P0000001"))
        self.assertFalse(groups.knows("P1000000000003"))

    def test_full_adoption_checks_only_directories_required_by_present_groups(self):
        groups, _ = recovery.directory_dependencies(declaration())

        def refs(*ids):
            return ({"package_id": ident} for ident in ids)

        archive_catalogues._group_coverage(refs("P000004", "P1000000000000"), groups, Progress())
        with self.assertRaises(Problem) as error:
            archive_catalogues._group_coverage(
                refs("P000004", "P000005", "P1000000000001"), groups, Progress()
            )
        self.assertEqual(error.exception.code, "ARCHIVE_METADATA_MISSING")

    def test_collection_does_not_expand_a_trillion_absent_packages(self):
        index = declaration()
        groups, _ = recovery.directory_dependencies(index)
        selected, known, _ = collection_restore._expected([index], index, ["P000005"])
        self.assertTrue(known)
        self.assertEqual(selected, {"P000005", "P1000000000001", "P1000000000002"})
        present = {"P000001", "P000002", "P000004", "P000006", "P000008"}
        self.assertEqual(
            groups.absent_ranges(present),
            [
                ["P000003", "P000003"],
                ["P000005", "P000005"],
                ["P000007", "P000007"],
                ["P000009", "P1000000000000"],
            ],
        )
        coverage = capacity.metadata_plan_selection(present, groups)
        self.assertEqual(
            coverage["missing_metadata_package_ids"], ["P1000000000001", "P1000000000002"]
        )
        self.assertEqual(coverage["metadata_completeness"], "missing")
        index["packages"] = [dict(package_id=i) for i in ("P000001", "P000004", "P000009")]
        self.assertEqual(
            tape_transport._selections(index), [["P000001", "P000004"], ["P000004", "P000009"]]
        )

    def test_real_size_boundary_uses_runs_without_constructing_the_cross_product(self):
        def package(n):
            return dict(
                id=f"P{n:06d}", snapshot_id="first", kind="data" if n <= 4096 else "directories"
            )

        packages = [package(n) for n in range(1, 5121)]
        index = dict(
            format="AP20Archive/1",
            sources=[dict(namespace="one", snapshot_id="first")],
            packages=[],
            planned_packages=len(packages),
            helper_capabilities=list(recovery.HELPER_CAPABILITIES),
        )
        prices = {
            "first": [package["id"] for package in packages if package["kind"] == "directories"]
        }
        expanded = catalogue_format._expanded_header_bytes(index, packages, prices)
        self.assertGreater(expanded, recovery.MAX_JSON)
        grouped = catalogue_format.with_dependencies(index, packages)
        self.assertLess(len(recovery.canonical(grouped)), 12000)
        self.assertEqual(grouped["directory_metadata_groups"][0]["payloads"], [[1, 4096]])
        lookup, metadata = recovery.directory_dependencies(grouped)
        self.assertEqual(lookup.get("P000001"), metadata)
        self.assertEqual(lookup.get("P004096"), metadata)
        self.assertEqual(len(metadata), 1024)
        with self.assertRaises(Problem) as error:
            catalogue_format.with_dependencies(dict(index, helper_capabilities=[]), packages)
        self.assertEqual(error.exception.code, "CATALOGUE_HELPER")
        with patch.object(recovery, "MAX_JSON", expanded):
            flat = catalogue_format.with_dependencies(index, packages)
            self.assertIn("directory_metadata_dependencies", flat)
            self.assertIs(
                flat["directory_metadata_dependencies"]["P000001"],
                flat["directory_metadata_dependencies"]["P004096"],
            )
        with patch.object(recovery, "MAX_JSON", expanded - 1):
            self.assertEqual(catalogue_format.with_dependencies(index, packages), grouped)

    def test_repeatable_database_keys_match_flat_and_grouped_bytes_across_id_widths(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute(
            "CREATE TABLE packages(plan_id,id,snapshot_id,kind,codec,PRIMARY KEY(plan_id,id))"
        )
        rows = [
            dict(id=f"P{n:06d}", snapshot_id=owner, kind=kind, codec="store")
            for n, owner, kind in (
                (1000000, "a", "data"),
                (999998, "b", "data"),
                (999999, "a", "data"),
                (1000002, "b", "directories"),
                (999996, "a", "directories"),
                (999997, "a", "data"),
            )
        ]
        for ident in ("current", "other"):
            db.executemany(
                "INSERT INTO packages VALUES(?, ?, ?, ?, ?)",
                ((ident, row["id"], row["snapshot_id"], row["kind"], row["codec"]) for row in rows),
            )
        index = dict(
            format="AP20Archive/1",
            planned_packages=len(rows),
            packages=[],
            sources=[
                dict(namespace="one", snapshot_id="a"),
                dict(namespace="two", snapshot_id="b"),
            ],
            helper_capabilities=list(recovery.HELPER_CAPABILITIES),
        )
        keys = catalogue_format.PlanPackages(SimpleNamespace(db=db), "current")
        for bound in (1, recovery.MAX_JSON):
            with self.subTest(bound=bound), patch.object(recovery, "MAX_JSON", bound):
                expected = catalogue_format.with_dependencies(index, rows)
                actual = catalogue_format.with_dependencies(index, keys)
                self.assertEqual(recovery.canonical(expected), recovery.canonical(actual))
        self.assertEqual(len(keys.formats()), 2)

    def test_noncontiguous_splits_and_seven_digit_ids_preserve_their_numbering(self):
        rows = [
            dict(id=f"P{n:06d}", snapshot_id="a", kind="data") for n in [1000000, 999997, 999999]
        ]
        index = dict(
            format="AP20Archive/1",
            planned_packages=3,
            packages=[],
            sources=[dict(namespace="one", snapshot_id="a")],
            helper_capabilities=list(recovery.HELPER_CAPABILITIES),
        )
        with patch.object(
            catalogue_format, "_expanded_header_bytes", return_value=recovery.MAX_JSON + 1
        ):
            value = catalogue_format.with_dependencies(index, rows)
        self.assertEqual(
            value["directory_metadata_groups"][0]["payloads"], [[999997, 999997], [999999, 1000000]]
        )
        self.assertFalse(recovery.directory_dependencies(value)[0].knows("P999998"))

    def test_collisions_counts_endpoints_and_unknown_sources_fail_closed(self):
        for key, value in (
            ("namespace", "unbound"),
            ("directories", ["P000005"]),
            ("directories", ["P000004", "P000004"]),
            ("directories", ["P0000004"]),
            ("payloads", [[True, 3], [7, 10**12]]),
            ("payloads", [[3, 1], [7, 10**12]]),
            ("payloads", [[1, 3], [3, 10**12]]),
            ("payloads", [[1, 3], [7, 10**12 - 1]]),
            ("payloads", [[1, 3], [7, 2**63]]),
        ):
            index = declaration()
            index["directory_metadata_groups"][0][key] = value
            with self.subTest(field=key, value=value), self.assertRaises(recovery.RecoveryError):
                recovery.directory_dependencies(index)


class DirectoryWireTests(Fixture):
    def test_independently_encoded_kit_restores_and_requires_its_capability(self):
        self.file("example", b"detached")
        root = Path(self.build()["path"])
        path = root / "ARCHIVE.json"
        original = json.loads(path.read_bytes())
        namespace = original["sources"][0]["namespace"]
        index = dict(original, format="AP20Archive/2")
        dependencies = index.pop("directory_metadata_dependencies")
        (data,) = dependencies
        n = int(data[1:])
        index["directory_metadata_groups"] = [
            dict(
                namespace=namespace,
                payloads=[[n, n]],
                directories=index.pop("directory_metadata_packages"),
            )
        ]
        index["required_features"] = sorted(
            index.get("required_features", []) + ["directory-groups-v1"]
        )
        before = hash_file(path)
        path.write_text(json.dumps(index), encoding="utf-8")
        sums = root / "SHA256SUMS"
        sums.write_bytes(sums.read_bytes().replace(before.encode(), hash_file(path).encode()))
        target = self.base / "restored"
        self.source.rename(self.base / "offline")
        self.workspace.rename(self.base / "disconnected")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "RESTORE.py",
                ".",
                "--to",
                str(target),
                "--scratch",
                str(self.standalone_scratch()),
                "--yes",
            ],
            cwd=root,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((target / namespace / "example").read_bytes(), b"detached")
        for change in (
            dict(required_features=[]),
            dict(helper_capabilities=[]),
            dict(directory_metadata_dependencies=dependencies),
            dict(directory_metadata_packages=[]),
        ):
            with self.assertRaises(recovery.RecoveryError):
                recovery.catalogue_references(dict(index, **change))
