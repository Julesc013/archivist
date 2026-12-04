"""Native boundary semantics with simulated kernel responses, without mutation.

The native C header oracle and real disposable Btrfs deletion are separately
required by qualify_extensions.py. These tests never invoke a deletion ioctl.
"""

import contextlib
import io
import json
import struct
import sys
import types
import unittest
import uuid
from unittest import mock

import test_core  # noqa: F401 -- Portable package bootstrap.
from archivist import snapshot_ioctl
from archivist.util import Problem


class SnapshotIoctlTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "container_inode": "4321",
            "filesystem_uuid": "11111111-1111-1111-1111-111111111111",
            "snapshot_uuid": "22222222-2222-2222-2222-222222222222",
            "source_uuid": "33333333-3333-3333-3333-333333333333",
            "subvolume_id": 257,
            "source_id": 256,
            "generation": 100,
        }
        self.mutations = []
        self.flag_queries = []

    def worker(
        self,
        *,
        generation=100,
        filesystem=None,
        snapshot_uuid=None,
        readonly=True,
        identifier=257,
        mode="delete",
        delete_error=None,
    ):
        abi = snapshot_ioctl.ABI
        module = types.ModuleType("fcntl")

        def ioctl(descriptor, request, data=None, mutable=None):
            if request == abi["fs_info"]:
                value = filesystem or self.expected["filesystem_uuid"]
                start = abi["fsid_offset"]
                data[start : start + 16] = uuid.UUID(value).bytes
            elif request == abi["subvolume_info"]:
                for key, value in (
                    ("snapshot_id_offset", identifier),
                    ("snapshot_generation_offset", generation),
                ):
                    struct.pack_into("=Q", data, abi[key], value)
                # The kernel's root-item readonly flag is 1, while the public
                # SUBVOL_GETFLAGS readonly flag is 2. Never conflate the two.
                struct.pack_into("=Q", data, 288, 1)
                for key, value in (
                    ("snapshot_uuid_offset", snapshot_uuid or self.expected["snapshot_uuid"]),
                    ("snapshot_parent_uuid_offset", self.expected["source_uuid"]),
                ):
                    data[abi[key] : abi[key] + 16] = uuid.UUID(value).bytes
            elif request == abi["subvolume_flags"]:
                self.flag_queries.append(descriptor)
                self.assertEqual(len(data), abi["subvolume_flags_size"])
                struct.pack_into("=Q", data, 0, abi["read_only"] if readonly else 0)
            elif request == abi["destroy"]:
                self.mutations.append(("delete", descriptor, bytes(data)))
                if delete_error:
                    raise delete_error
            elif request == abi["sync"]:
                self.mutations.append(("sync", descriptor))
            else:
                raise AssertionError("Unexpected ioctl")
            return 0

        module.ioctl = ioctl
        arguments = [
            "isolated-worker",
            json.dumps({"abi": abi, "expected": self.expected}),
            "10",
            "11",
            mode,
        ]
        captured = io.StringIO()
        with mock.patch.dict(sys.modules, {"fcntl": module}), mock.patch.object(
            sys, "argv", arguments
        ), mock.patch(
            "os.fstat", return_value=types.SimpleNamespace(st_ino=4321)
        ), contextlib.redirect_stdout(captured):
            exec(snapshot_ioctl.WORKER, {"__name__": "__main__"})
        return json.loads(captured.getvalue())

    def test_success_deletes_only_the_bound_id_then_syncs_same_filesystem(self):
        result = self.worker()
        self.assertEqual(result["state"], "REMOVED_AND_SYNCED")
        self.assertEqual([row[0] for row in self.mutations], ["delete", "sync"])
        self.assertEqual(self.flag_queries, [11])
        deletion = self.mutations[0]
        self.assertEqual(deletion[1], self.mutations[1][1])
        self.assertEqual(len(deletion[2]), 4096)
        self.assertEqual(struct.unpack_from("=Q", deletion[2], 16)[0], 16)
        self.assertEqual(struct.unpack_from("=Q", deletion[2], 56)[0], 257)
        self.assertEqual(sum(deletion[2]), sum(struct.pack("=Q", 16)) + sum(struct.pack("=Q", 257)))

    def test_changed_identity_never_issues_delete_or_sync(self):
        for changes in (
            {"generation": 101},
            {"filesystem": "44444444-4444-4444-4444-444444444444"},
            {"snapshot_uuid": "44444444-4444-4444-4444-444444444444"},
            {"readonly": False},
            {"identifier": 256},
        ):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                self.worker(**changes)
            self.assertEqual(self.mutations, [])

    def test_root_item_flags_cannot_substitute_for_public_readonly_flags(self):
        # GET_SUBVOL_INFO still reports the root-item readonly bit (1), while
        # the fresh public flags query says writable. Deletion must stop.
        with self.assertRaisesRegex(RuntimeError, "Snapshot is writable"):
            self.worker(readonly=False)
        self.assertEqual(self.flag_queries, [11])
        self.assertEqual(self.mutations, [])

    def test_sync_retry_cannot_issue_a_second_delete(self):
        result = self.worker(mode="sync")
        self.assertEqual(result["state"], "SYNCED")
        self.assertEqual(self.mutations, [("sync", 10)])

    def test_kernel_delete_failure_is_not_reported_as_durable_success(self):
        with self.assertRaisesRegex(OSError, "fixture deletion error"):
            self.worker(delete_error=OSError("fixture deletion error"))
        self.assertEqual([row[0] for row in self.mutations], ["delete"])

    def test_unsupported_kernel_or_architecture_has_no_cleanup_fallback(self):
        for release, machine in (("5.6.19", "x86_64"), ("6.8.0", "mips"), ("unknown", "x86_64")):
            with self.subTest(release=release, machine=machine), mock.patch.object(
                snapshot_ioctl.os,
                "uname",
                return_value=types.SimpleNamespace(release=release, machine=machine),
                create=True,
            ):
                with self.assertRaises(Problem) as caught:
                    snapshot_ioctl.require_available()
                self.assertEqual(caught.exception.code, "SNAPSHOT_CLEANUP_UNSUPPORTED")
