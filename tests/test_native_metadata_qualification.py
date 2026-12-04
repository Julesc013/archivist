"""Qualification-oracle regressions do not stand in for native API execution."""

import hashlib
import json
from types import SimpleNamespace
from unittest import mock

from test_core import Fixture
from archivist import recovery
from archivist.util import Problem
from scripts import qualify_native_metadata as qualification


class NativeMetadataQualificationTests(Fixture):
    def portable_fixture(self):
        output = self.base / "export"
        ordinary = output / "source-namespace" / "document"
        ordinary.parent.mkdir(parents=True)
        ordinary.write_bytes(b"ordinary")
        member = "source-namespace/document"
        body = b"native bytes\0"
        streams = {"details": {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}}
        fixture = {
            "profile": recovery.WINDOWS_PROFILE,
            "namespace": "source-namespace",
            "files": {"document": {"bytes": 8, "sha256": hashlib.sha256(b"ordinary").hexdigest()}},
            "directories": [""],
            "metadata": {"document": {"attributes": {}, "streams": streams}},
        }
        folder = output / ".archivist-native-metadata" / hashlib.sha256(member.encode()).hexdigest()
        folder.mkdir(parents=True)
        mapping = {
            "format": "ArchivistNativeMetadataExport/1",
            "member": member,
            "profile": recovery.WINDOWS_PROFILE,
            "attributes": {},
            "streams": [{"name": "details", "file": "stream-0000.bin"}],
        }
        (folder / "metadata.json").write_text(json.dumps(mapping))
        (folder / "stream-0000.bin").write_bytes(body)
        return output, folder, fixture

    def test_portable_oracle_checks_original_bytes_and_exact_stream_mapping(self):
        output, folder, fixture = self.portable_fixture()
        report = qualification.verify_fixture(output, fixture, policy="portable")
        self.assertEqual(report["ordinary_files"], 1)
        self.assertEqual(report["native_streams"], 1)
        (folder / "stream-0000.bin").write_bytes(b"changed bytes")
        with self.assertRaises(Problem) as caught:
            qualification.verify_fixture(output, fixture, policy="portable")
        self.assertEqual(caught.exception.code, "FIXTURE_STREAM")

    def test_portable_oracle_refuses_a_mapping_to_arbitrary_paths(self):
        output, folder, fixture = self.portable_fixture()
        mapping = json.loads((folder / "metadata.json").read_text())
        mapping["streams"][0]["file"] = "../../outside"
        (folder / "metadata.json").write_text(json.dumps(mapping))
        with self.assertRaises(Problem) as caught:
            qualification.verify_fixture(output, fixture, policy="portable")
        self.assertEqual(caught.exception.code, "FIXTURE_EXPORT")

    def test_required_native_host_is_refused_before_fixture_creation(self):
        row = {}
        with mock.patch.object(qualification, "sys", SimpleNamespace(platform="linux")):
            with self.assertRaises(Problem) as caught:
                qualification.exercise_metadata(self.base, self.base, row, native_supported=True)
        self.assertEqual(caught.exception.code, "FIXTURE_PLATFORM")
        self.assertFalse((self.base / "native-metadata").exists())
        self.assertNotIn("native_metadata", row)
