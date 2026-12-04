"""Native stream writes retain the ordinary owner's approval and identity."""

import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from test_core import Fixture
from archivist import write_access
from archivist.util import Problem


class NativeStreamWriteAccessTests(Fixture):
    def setUp(self):
        super().setUp()
        self.owner = self.workspace / "native-owner"
        self.owner.write_bytes(b"ordinary data remains")

    def platform(self, name):
        parse = write_access._native_stream_owner
        return mock.patch.object(
            write_access,
            "_native_stream_owner",
            side_effect=lambda value, _platform, **options: parse(value, name, **options),
        )

    def scope(self, path=None, *, kind="file", protected=()):
        access = write_access.review_targets(
            [{"path": str(path or self.owner), "kind": kind, "role": "restore"}]
        )
        return write_access.authorized_scope(access, access["approval"], protected=protected)

    def denied(self, function):
        with self.assertRaises(Problem):
            function()

    def test_darwin_fork_checks_owner_without_lstat_of_pseudo_directories(self):
        original = Path.lstat

        def ordinary_only(path, *args, **kwargs):
            if "..namedfork" in path.parts:
                raise AssertionError("Resource-fork suffix is not a traversable directory")
            return original(path, *args, **kwargs)

        with self.scope(), self.platform("darwin"), mock.patch.object(Path, "lstat", ordinary_only):
            self.assertEqual(
                write_access.require_write(str(self.owner) + "/..namedfork/rsrc", action="open"),
                str(self.owner),
            )

    def test_darwin_source_owner_stays_protected_even_with_broad_parent_grant(self):
        with self.scope(self.workspace, kind="directory", protected=[self.owner]):
            with self.platform("darwin"):
                self.denied(
                    lambda: write_access.require_write(str(self.owner) + "/..namedfork/rsrc")
                )
        self.assertEqual(self.owner.read_bytes(), b"ordinary data remains")

    def test_darwin_fork_cannot_borrow_another_owners_approval(self):
        source = self.file("unapproved-owner", b"source data")
        with self.scope(), self.platform("darwin"):
            self.denied(lambda: write_access.require_write(str(source) + "/..namedfork/rsrc"))
        self.assertEqual(source.read_bytes(), b"source data")

    def test_darwin_rejects_malformed_suffix_and_namespace_mutations(self):
        with self.scope(), self.platform("darwin"):
            for suffix in (
                "/..namedfork/data",
                "/..namedfork/rsrc/",
                "/..namedfork/rsrc/extra",
                "/..namedfork/rsrc/../rsrc",
                "/..namedfork/../rsrc",
                "/..namedfork/rsrc/..namedfork/rsrc",
                "/../native-owner/..namedfork/rsrc",
            ):
                with self.subTest(suffix=suffix):
                    self.denied(lambda: write_access.require_write(str(self.owner) + suffix))
            for action in ("mkdir", "rename", "remove", "chmod", "xattr"):
                with self.subTest(action=action):
                    self.denied(
                        lambda: write_access.require_write(
                            str(self.owner) + "/..namedfork/rsrc", action=action
                        )
                    )

    def test_darwin_requires_existing_regular_owner(self):
        missing = self.workspace / "missing-owner"
        with self.scope(self.workspace, kind="directory"), self.platform("darwin"):
            self.denied(lambda: write_access.require_write(str(missing) + "/..namedfork/rsrc"))
            self.denied(
                lambda: write_access.require_write(str(self.workspace) + "/..namedfork/rsrc")
            )
        self.assertFalse(missing.exists())

    def test_native_owner_cannot_be_a_link_or_hardlink(self):
        for link_kind in ("symbolic", "hard"):
            alias = self.workspace / (link_kind + "-owner")
            try:
                if link_kind == "symbolic":
                    os.symlink(self.owner, alias)
                else:
                    os.link(self.owner, alias)
            except (OSError, NotImplementedError):
                continue
            try:
                with self.scope(self.workspace, kind="directory"), self.platform("darwin"):
                    self.denied(
                        lambda: write_access.require_write(str(alias) + "/..namedfork/rsrc")
                    )
            finally:
                alias.unlink()

    def test_native_descriptor_is_bound_to_owner_inode(self):
        other = self.file("other-inode")
        with self.owner.open("rb") as owned, other.open("rb") as foreign:
            with self.scope(), self.platform("darwin"):
                fork = str(self.owner) + "/..namedfork/rsrc"
                self.assertEqual(
                    write_access._bound_descriptor_path(owned.fileno(), fork), self.owner
                )
                self.denied(lambda: write_access._bound_descriptor_path(foreign.fileno(), fork))

    def test_windows_data_stream_uses_file_or_directory_owner(self):
        with self.scope(), self.platform("win32"):
            self.assertEqual(
                write_access.require_write(str(self.owner) + ":named stream:$DATA", action="open"),
                str(self.owner),
            )
        with self.scope(self.workspace, kind="directory"), self.platform("win32"):
            self.assertEqual(
                write_access.require_write(
                    str(self.workspace) + ":named stream:$DATA", action="open"
                ),
                str(self.workspace),
            )

    def test_windows_data_stream_cannot_bypass_owner_source_protection(self):
        with self.scope(self.workspace, kind="directory", protected=[self.owner]):
            with self.platform("win32"):
                self.denied(lambda: write_access.require_write(str(self.owner) + ":stream:$DATA"))
        self.assertEqual(self.owner.read_bytes(), b"ordinary data remains")

    def test_windows_rejects_metadata_types_and_malformed_stream_paths(self):
        with self.scope(self.workspace, kind="directory"), self.platform("win32"):
            for suffix in (
                ":stream",
                "::$DATA",
                ":stream:$INDEX_ALLOCATION",
                ":stream:$EA",
                ":stream:$DATA:extra",
                ":stream:$DATA/extra",
                ":stream:$DATA/../native-owner:other:$DATA",
                ":invalid/name:$DATA",
            ):
                with self.subTest(suffix=suffix):
                    self.denied(lambda: write_access.require_write(str(self.owner) + suffix))

    def test_windows_kernel_short_stream_name_still_binds_owner_inode(self):
        with self.owner.open("rb") as owned:
            with self.scope(), self.platform("win32"):
                self.assertEqual(
                    write_access._bound_descriptor_path(
                        owned.fileno(), str(self.owner) + ":stream"
                    ),
                    self.owner,
                )

    @unittest.skipUnless(
        sys.platform in ("darwin", "win32"), "Native streams require their host OS"
    )
    def test_native_stream_open_and_fdopen_keep_ordinary_data_unchanged(self):
        suffix = "/..namedfork/rsrc" if sys.platform == "darwin" else ":fixture:$DATA"
        target = str(self.owner) + suffix
        with self.scope():
            descriptor = os.open(target, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(descriptor, "r+b") as stream:
                stream.write(b"native stream bytes")
                stream.flush()
                os.fsync(stream.fileno())
        with open(target, "rb") as stream:
            self.assertEqual(stream.read(), b"native stream bytes")
        self.assertEqual(self.owner.read_bytes(), b"ordinary data remains")

    @unittest.skipUnless(sys.platform == "win32", "Directory data streams require Windows")
    def test_native_directory_ads_descriptor_keeps_directory_owner_binding(self):
        directory = self.workspace / "directory-owner"
        directory.mkdir()
        target = str(directory) + ":fixture:$DATA"
        with self.scope(directory, kind="directory"):
            descriptor = os.open(target, os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
            with os.fdopen(descriptor, "r+b") as stream:
                stream.write(b"directory stream bytes")
                stream.flush()
                os.fsync(stream.fileno())
        with open(target, "rb") as stream:
            self.assertEqual(stream.read(), b"directory stream bytes")
        self.assertEqual(list(directory.iterdir()), [])
