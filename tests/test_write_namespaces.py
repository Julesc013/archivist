"""Owned partial/probe names retain identity and cannot override source protection."""

import os

from test_core import Fixture
from approval_helpers import external_change
from archivist import write_access
from archivist.util import Problem


class WriteNamespaceTests(Fixture):
    def access(self):
        return write_access.review_targets(
            [
                {
                    "path": str(self.base / "restored"),
                    "role": "restore",
                    "sibling_prefixes": [".restored.partial-"],
                }
            ]
        )

    def assert_denied(self, callback):
        with self.assertRaises(Problem) as caught:
            callback()
        self.assertEqual(caught.exception.code, "WRITE_ACCESS_REQUIRED")

    def replace(self, path):
        def other_actor():
            path.rename(self.base / "original-owned-root")
            path.mkdir()

        external_change(other_actor)

    def test_partial_directory_replacement_is_denied_before_next_write(self):
        access = self.access()
        partial = self.base / ".restored.partial-owned"
        with write_access.authorized_scope(access, access["approval"]):
            partial.mkdir()
            (partial / "owned").write_bytes(b"approved partial")
            self.replace(partial)
            self.assert_denied(lambda: (partial / "leak").write_bytes(b"no"))
        self.assertEqual(list(partial.iterdir()), [])

    def test_probe_directory_replacement_is_denied_before_next_write(self):
        access = write_access.review_targets(
            [{"path": str(self.base), "role": "staging", "kind": "probe"}]
        )
        probe = self.base / ".archivist-storage-check-owned"
        with write_access.authorized_scope(access, access["approval"]):
            probe.mkdir()
            (probe / "owned").write_bytes(b"approved probe")
            self.replace(probe)
            self.assert_denied(lambda: (probe / "leak").write_bytes(b"no"))
        self.assertEqual(list(probe.iterdir()), [])

    def test_broader_control_grant_cannot_bypass_a_replaced_partial_root(self):
        access = write_access.review_targets(
            [
                {
                    "path": str(self.workspace / "restored"),
                    "role": "restore",
                    "sibling_prefixes": [".restored.partial-"],
                }
            ]
        )
        control = write_access.review_targets([{"path": str(self.workspace), "role": "workspace"}])
        partial = self.workspace / ".restored.partial-owned"
        with write_access.authorized_scope(access, access["approval"], control=control):
            partial.mkdir()
            (partial / "owned").write_bytes(b"approved partial")
            self.replace(partial)
            self.assert_denied(lambda: (partial / "leak").write_bytes(b"no"))
        self.assertEqual(list(partial.iterdir()), [])

    def test_probe_pin_is_used_when_its_parent_has_an_earlier_directory_grant(self):
        access = write_access.review_targets(
            [
                {"path": str(self.base), "role": "staging", "kind": "directory"},
                {"path": str(self.base), "role": "staging", "kind": "probe"},
            ]
        )
        probe = self.base / ".archivist-storage-check-owned"
        with write_access.authorized_scope(access, access["approval"]):
            probe.mkdir()
            (probe / "owned").write_bytes(b"approved probe")
            self.replace(probe)
            self.assert_denied(lambda: (probe / "leak").write_bytes(b"no"))
        self.assertEqual(list(probe.iterdir()), [])

    def test_source_named_like_a_partial_stays_read_only(self):
        source = self.base / ".restored.partial-source"
        source.mkdir()
        payload = source / "original"
        payload.write_bytes(b"retained source")
        access = self.access()
        with write_access.authorized_scope(access, access["approval"], protected=[source]):
            self.assert_denied(lambda: payload.write_bytes(b"changed"))
            self.assert_denied(lambda: payload.unlink())
            self.assert_denied(lambda: source.rename(self.base / ".restored.partial-other"))
        self.assertEqual(payload.read_bytes(), b"retained source")

    def test_hardlinked_source_alias_in_partial_is_never_writable(self):
        payload = self.file("source-owner", b"retained source")
        partial = self.base / ".restored.partial-owned"
        partial.mkdir()
        alias = partial / "source-alias"
        try:
            os.link(payload, alias)
        except (OSError, NotImplementedError):
            self.skipTest("This host cannot create hardlinks in the owned fixture")
        access = self.access()
        with write_access.authorized_scope(access, access["approval"], protected=[self.source]):
            self.assert_denied(lambda: alias.write_bytes(b"changed"))
        self.assertEqual(payload.read_bytes(), b"retained source")
