"""Directory coverage with independently encoded ranges and missing media."""

import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase

from test_core import Fixture
from archivist import recovery, capacity, collection_restore, tape_transport
from archivist.util import hash_file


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
