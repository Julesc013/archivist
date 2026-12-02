"""Independent transport retains the canonical, narrowly scoped macOS guard."""

import ast
import contextlib
import inspect
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest import mock

from archivist import recovery, transport_reader


class StandalonePathParityTests(unittest.TestCase):
    def test_standalone_system_alias_guard_matches_canonical_recovery_source(self):
        # Each distributed reader must remain executable without Archivist.
        # Keeping this small copied guard identical is an explicit release gate.
        source = ast.parse(inspect.getsource(recovery.normalize_system_path))
        independent = ast.parse(inspect.getsource(transport_reader.normalize_system_path))
        self.assertEqual(ast.dump(source), ast.dump(independent))


@unittest.skipIf(os.name == "nt", "Models POSIX root aliases without touching host paths")
class TransportMacSystemAliasTests(unittest.TestCase):
    @contextlib.contextmanager
    def alias_model(self, platform="darwin"):
        def directory(mode=0o755, uid=0):
            return SimpleNamespace(st_mode=stat.S_IFDIR | mode, st_uid=uid, st_dev=1, st_ino=2)

        def link(uid=0, inode=3):
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_uid=uid, st_dev=1, st_ino=inode)

        entries = {"/": directory(), "/private": directory()}
        targets = {}
        for name in ("var", "tmp", "etc"):
            entries["/" + name] = link()
            entries["/private/" + name] = directory(0o1777 if name == "tmp" else 0o755)
            targets["/" + name] = "private/" + name

        def lstat(path):
            return entries.get(str(path), directory(uid=1000))

        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(transport_reader, "sys", SimpleNamespace(platform=platform))
            )
            stack.enter_context(mock.patch.object(Path, "lstat", lstat))
            stack.enter_context(
                mock.patch.object(transport_reader.os, "readlink", lambda path: targets[str(path)])
            )
            yield entries, targets, directory, link

    def test_only_trusted_standard_aliases_expand(self):
        for absolute in (False, True):
            with self.alias_model() as (_, targets, _, _):
                for name in ("var", "tmp", "etc"):
                    if absolute:
                        targets["/" + name] = "/private/" + name
                    with self.subTest(alias=name, absolute_target=absolute):
                        self.assertEqual(
                            transport_reader.no_links(Path("/") / name / "data"),
                            Path("/private") / name / "data",
                        )

    def test_untrusted_alias_or_directory_is_rejected(self):
        for change in (
            "owner",
            "target",
            "private-link",
            "writable-private",
            "target-owner",
            "writable-target",
            "nonsticky-tmp",
        ):
            with self.subTest(change=change), self.alias_model() as (
                entries,
                targets,
                directory,
                link,
            ):
                name = "tmp" if change == "nonsticky-tmp" else "var"
                if change == "owner":
                    entries["/var"] = link(uid=1000)
                elif change == "target":
                    targets["/var"] = "/Users/attacker"
                elif change == "private-link":
                    entries["/private"] = link()
                elif change == "writable-private":
                    entries["/private"] = directory(0o777)
                elif change == "target-owner":
                    entries["/private/var"] = directory(uid=1000)
                elif change == "writable-target":
                    entries["/private/var"] = directory(0o775)
                else:
                    entries["/private/tmp"] = directory(0o777)
                with self.assertRaises(transport_reader.TransportError):
                    transport_reader.no_links(Path("/") / name / "data")

    def test_user_descendant_links_and_reparse_points_remain_forbidden(self):
        for reparse in (False, True):
            with self.subTest(reparse=reparse), self.alias_model() as (entries, _, directory, link):
                item = directory(uid=1000) if reparse else link(uid=1000)
                if reparse:
                    item.st_file_attributes = 0x400
                entries["/private/var/data/link"] = item
                with self.assertRaises(transport_reader.TransportError):
                    transport_reader.no_links("/var/data/link/file", missing=True)

    def test_alias_expansion_is_macos_only(self):
        with self.alias_model(platform="linux"):
            with self.assertRaises(transport_reader.TransportError):
                transport_reader.no_links("/var/data")
