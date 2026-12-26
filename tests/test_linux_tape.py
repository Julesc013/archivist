"""Native ABI and deterministic st-boundary tests; no physical device is opened."""

import ctypes
import collections
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock
from test_core import Fixture
from archivist import linux_tape, native_transport, transport_reader, web
from archivist.jobs import Journal
from archivist.progress import Progress
from archivist.store import Store
from archivist.util import Problem


def observation():
    return {
        "node": {"path": "/dev/nst0", "major": 9, "minor": 128, "inode": 123},
        "drive": {
            "vendor": "FIXTURE",
            "model": "st-record-model",
            "firmware": "1",
            "serial": "DRIVE-A",
        },
        "medium": {"manufacturer": "FIXTURE", "serial": "MEDIA-A", "type": 0},
        "status": {
            "file": 0,
            "block": 0,
            "partition": 0,
            "block_bytes": 0,
            "density": 0,
            "online": True,
            "door_open": False,
            "bot": True,
            "eof": False,
            "eod": False,
            "eot": False,
            "write_protected": False,
            "recovered_errors_since_query": 0,
        },
        "partitions": {"first": 0, "count": 1},
        "block_limits": {"minimum": 1, "maximum": 16777215, "granularity": 1},
        "encryption": {"encryption_mode": 0, "decryption_mode": 0},
        "position_lost_in_reset": "0",
        "driver_options": "0x0",
        "driver_defaults": {"defined": 1, "block_bytes": -1, "density": -1, "compression": -1},
    }


class MemoryDrive:
    """Record/filemark model, intentionally not a Linux kernel tape emulator."""

    def __init__(self):
        self.files, self.position, self.offset = [], 0, 0
        self.fail_at, self.used, self.events = None, 0, []

    def factory(self, device, writing=False, controls=False, check_cancel=None):
        return ModelSession(self, writing, check_cancel)


class ModelSession:
    def __init__(self, drive, writing, check_cancel):
        self.drive, self.writing, self.check_cancel = drive, writing, check_cancel
        self.bound, self.active, self.uncertain, self.reserved = None, False, False, False

    def observe(self):
        result = observation()
        result["status"].update(self.status())
        return result

    def bind(self, expected_drive_serial, expected_medium_serial, writing=False, require_bot=True):
        value = self.observe()
        linux_tape.check(
            expected_drive_serial == "DRIVE-A" and expected_medium_serial == "MEDIA-A",
            "Wrong fixture identity",
        )
        linux_tape.check(
            not linux_tape.readiness(value, writing=writing, require_bot=require_bot),
            "Fixture not ready",
        )
        self.bound = linux_tape._identity_fields(value)
        return value

    def acquire(self):
        self.reserved = True
        self.drive.events.append("reserve")

    def recheck(self):
        linux_tape.check(not self.uncertain, "Uncertain fixture session")
        return self.observe()

    def status(self):
        return {
            **observation()["status"],
            "file": self.drive.position,
            "block": 0,
            "bot": self.drive.position == 0 and self.drive.offset == 0,
            "eod": self.drive.position >= len(self.drive.files),
            "eof": False,
        }

    def prove_blank(self):
        linux_tape.check(not self.drive.files, "Fixture is not blank")
        self.drive.events.append("blank-read")
        return {"state": "EMPTY_AT_BOT", "fixture": True}

    def begin_file(self):
        self.recheck()
        self.active = True
        self.drive.files.append(bytearray())

    def write_record(self, data):
        self.drive.events.append("write")
        allowed = (
            len(data)
            if self.drive.fail_at is None
            else max(0, min(len(data), self.drive.fail_at - self.drive.used))
        )
        self.drive.files[-1].extend(data[:allowed])
        self.drive.used += allowed
        return allowed

    def filemark(self, length, sha):
        self.drive.events.append("filemark")
        self.active = False
        result = {"position": self.drive.position, "bytes": length, "sha256": sha}
        self.drive.position += 1
        return result

    def rewind(self):
        linux_tape.check(not self.uncertain and not self.active, "No rewind after uncertain write")
        self.drive.events.append("rewind")
        self.drive.position = self.drive.offset = 0

    def read_record(self):
        self.drive.events.append("read")
        if self.drive.position >= len(self.drive.files):
            return b""
        data = self.drive.files[self.drive.position]
        if self.drive.offset == len(data):
            self.drive.position += 1
            self.drive.offset = 0
            return b""
        block = bytes(data[self.drive.offset : self.drive.offset + linux_tape.RECORD_BYTES])
        self.drive.offset += len(block)
        return block

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.drive.events.append("close-uncertain" if self.uncertain else "close")


class NativeTapeUnitTests(Fixture):
    @unittest.skipUnless(
        sys.platform.startswith("linux") and shutil.which("cc"),
        "Linux compiler/header oracle required",
    )
    def test_ioctl_and_sg_layout_match_the_actual_host_headers(self):
        source = self.base / "oracle.c"
        executable = self.base / "oracle"
        source.write_text(
            """#include <stdio.h>
#include <stddef.h>
#include <sys/mtio.h>
#include <scsi/sg.h>
int main(void) {
 printf("%lu %lu %zu %zu %zu %zu %zu %zu\\n", (unsigned long) MTIOCTOP,
        (unsigned long) MTIOCGET, sizeof(struct mtget), sizeof(struct mtop),
        sizeof(sg_io_hdr_t), offsetof(sg_io_hdr_t, dxferp), offsetof(sg_io_hdr_t, status),
        offsetof(struct mtget, mt_fileno));
 return 0;
}
""",
            encoding="ascii",
        )
        subprocess.run(
            [shutil.which("cc"), str(source), "-o", str(executable)],
            check=True,
            capture_output=True,
        )
        values = [
            int(value) for value in subprocess.check_output([str(executable)], text=True).split()
        ]
        self.assertEqual(
            values,
            [
                linux_tape.MTIOCTOP,
                linux_tape.MTIOCGET,
                ctypes.sizeof(linux_tape.MTGet),
                struct.calcsize("@hi"),
                ctypes.sizeof(linux_tape.SGHeader),
                linux_tape.SGHeader.dxferp.offset,
                linux_tape.SGHeader.status.offset,
                linux_tape.MTGet.mt_fileno.offset,
            ],
        )

    def test_attribute_encoding_and_bounded_truncation(self):
        cdb = linux_tape.attribute_cdb(0x400, 0, 4096)
        self.assertEqual(cdb, bytes.fromhex("8c000000000000000400000010000000"))
        record = b"\x04\x01\x81\x00\x04ABCD"
        parsed = linux_tape.attributes(
            (1000).to_bytes(4, "big") + record + b"\x04\x08\x80\x00\x02\x00"
        )
        self.assertEqual(parsed[0x401], {"kind": 1, "value": b"ABCD"})
        self.assertNotIn(0x408, parsed)
        with self.assertRaises(linux_tape.NativeTapeError):
            linux_tape.attributes((2 * len(record)).to_bytes(4, "big") + record + record)

    def test_bounded_sg_observation_decodes_the_status_page_not_key_control_layout(self):
        session = object.__new__(linux_tape.LinuxTape)
        session.fd, session.check_cancel = 123, None
        session.node = observation()["node"]
        session.sysfs = self.base / "sysfs-model"
        session.sysfs.mkdir()
        (session.sysfs / "position_lost_in_reset").write_text("0\n", encoding="ascii")
        (session.sysfs / "options").write_text("0x0\n", encoding="ascii")
        for name, value in (
            ("defined", "1"),
            ("default_blksize", "-1"),
            ("default_density", "-1"),
            ("default_compression", "-1"),
        ):
            (session.sysfs / name).write_text(value + "\n", encoding="ascii")
        inquiry = bytearray(96)
        inquiry[0], inquiry[8:16], inquiry[16:32], inquiry[32:36] = (
            1,
            b"FIXTURE ",
            b"LTO-RECORD-MODEL",
            b"0001",
        )

        def attribute(ident, kind, value):
            return ident.to_bytes(2, "big") + bytes([kind]) + len(value).to_bytes(2, "big") + value

        attrs = (
            attribute(0x400, 1, b"FIXTURE")
            + attribute(0x401, 1, b"MEDIA-A")
            + attribute(0x408, 0, b"\0")
        )
        encrypted = bytearray(24)
        encrypted[:4] = b"\0\x20\0\x14"
        # SPIN status byte 5 is encryption mode; byte 6 is decryption mode.
        # The neighboring SPOUT key-control layout uses a different offset.
        encrypted[5], encrypted[6] = 0, 2
        commands = []

        def ioctl(fd, request, raw, mutate):
            self.assertEqual((fd, request, mutate), (123, linux_tape.SG_IO, True))
            header = linux_tape.SGHeader.from_buffer(raw)
            cdb = ctypes.string_at(header.cmdp, header.cmd_len)
            self.assertEqual(header.interface_id, ord("S"))
            self.assertEqual(header.dxfer_direction, -3)
            self.assertLessEqual(header.dxfer_len, 4096)
            commands.append(cdb)
            if cdb[:3] == b"\x12\x01\x80":
                response = b"\x01\x80\0\x07DRIVE-A"
            elif cdb[0] == 0x12:
                response = bytes(inquiry)
            elif cdb[0] == 0x8C and cdb[1] == 3:
                response = b"\0\2\0\1"
            elif cdb[0] == 0x8C:
                response = len(attrs).to_bytes(4, "big") + attrs
            elif cdb[0] == 0x05:
                response = b"\0\xff\xff\xff\0\1"
            else:
                self.assertEqual(cdb, bytes.fromhex("a22000200000000010000000"))
                response = bytes(encrypted)
            ctypes.memmove(header.dxferp, response, len(response))
            header.resid = header.dxfer_len - len(response)

        session.fcntl = mock.Mock()
        session.fcntl.ioctl.side_effect = ioctl
        with mock.patch.object(session, "status", return_value=observation()["status"]):
            report = session.observe()
        self.assertEqual(report["drive"]["serial"], "DRIVE-A")
        self.assertEqual(report["medium"]["serial"], "MEDIA-A")
        self.assertEqual(report["partitions"], {"first": 0, "count": 1})
        self.assertEqual(report["encryption"]["encryption_mode"], 0)
        self.assertEqual(report["encryption"]["decryption_mode"], 2)
        self.assertEqual(report["write_blockers"], [])
        self.assertEqual(len(commands), 6)

    def test_unknown_and_unsafe_readiness_fail_closed(self):
        self.assertEqual(linux_tape.readiness(observation(), writing=True, require_bot=True), [])
        cases = [
            ("position_lost_in_reset", "unknown"),
            ("partitions", {"first": 0, "count": 2}),
            ("encryption", {"encryption_mode": None}),
            ("medium", {"type": 128}),
        ]
        for key, value in cases:
            with self.subTest(key=key):
                changed = observation()
                changed[key] = value
                self.assertTrue(linux_tape.readiness(changed, writing=True, require_bot=True))
        changed = observation()
        changed["status"]["write_protected"] = True
        self.assertTrue(linux_tape.readiness(changed, writing=True))
        self.assertFalse(linux_tape.readiness(changed, writing=False))

    def test_positive_short_native_write_sets_uncertain_and_is_never_retried(self):
        session = object.__new__(linux_tape.LinuxTape)
        session.fd, session.active, session.uncertain = 123, True, False
        session.writing, session.reserved, session.controls = True, True, True
        session.bound = linux_tape._identity_fields(observation())
        with mock.patch("archivist.linux_tape.os.write", return_value=512) as operation:
            self.assertEqual(session.write_record(b"x" * 1024), 512)
        operation.assert_called_once()
        self.assertTrue(session.uncertain)
        with self.assertRaisesRegex(linux_tape.NativeTapeError, "Uncertain"):
            session._motion(linux_tape.MTREW)
        with self.assertRaisesRegex(linux_tape.NativeTapeError, "allowlist"):
            session._motion(13)  # MTERASE is never exposed, including after failure.

    def test_primary_error_survives_failed_native_cleanup(self):
        session = object.__new__(linux_tape.LinuxTape)
        failure = RuntimeError("primary data failure")
        with mock.patch.object(session, "close", side_effect=OSError("cleanup failure")):
            self.assertFalse(session.__exit__(type(failure), failure, None))
        self.assertEqual(failure.native_cleanup_error, "cleanup failure")

    def test_empty_proof_uses_zero_objects_at_eod_not_a_blank_read(self):
        session = object.__new__(linux_tape.LinuxTape)
        session.fd, session.writing, session.reserved, session.active = 123, True, True, False
        session.uncertain = False
        session.bound = linux_tape._identity_fields(observation())
        at_end = observation()
        at_end["status"].update(eod=True, block=-1)
        position = {
            "bop": True,
            "eop": False,
            "file_unknown": False,
            "object_unknown": False,
            "partition": 0,
            "object": 0,
            "file": 0,
        }
        with mock.patch.object(session, "recheck", return_value=observation()), mock.patch.object(
            session, "observe", return_value=at_end
        ), mock.patch.object(session, "logical_position", return_value=position), mock.patch.object(
            session, "_motion"
        ) as movement, mock.patch("archivist.linux_tape.os.read") as read:
            result = session.prove_blank()
        self.assertEqual(result["state"], "EMPTY_AT_BOT")
        self.assertEqual(
            movement.call_args_list, [mock.call(linux_tape.MTEOM), mock.call(linux_tape.MTREW)]
        )
        read.assert_not_called()
        self.assertFalse(session.uncertain)

    def test_nonempty_or_unknown_eod_proof_never_rewinds_or_writes(self):
        for changed in (
            {"object": 1},
            {"file": 1},
            {"object_unknown": True},
            {"file_unknown": True},
            {"partition": 1},
            {"bop": False},
        ):
            with self.subTest(changed=changed):
                session = object.__new__(linux_tape.LinuxTape)
                session.fd, session.writing, session.reserved, session.active = (
                    123,
                    True,
                    True,
                    False,
                )
                session.uncertain = False
                session.bound = linux_tape._identity_fields(observation())
                at_end = observation()
                at_end["status"].update(eod=True, block=-1)
                position = {
                    "bop": True,
                    "eop": False,
                    "file_unknown": False,
                    "object_unknown": False,
                    "partition": 0,
                    "object": 0,
                    "file": 0,
                    **changed,
                }
                with mock.patch.object(
                    session, "recheck", return_value=observation()
                ), mock.patch.object(session, "observe", return_value=at_end), mock.patch.object(
                    session, "logical_position", return_value=position
                ), mock.patch.object(session, "_motion") as movement:
                    with self.assertRaisesRegex(linux_tape.NativeTapeError, "not proven empty"):
                        session.prove_blank()
                movement.assert_called_once_with(linux_tape.MTEOM)
                self.assertTrue(session.uncertain)

    def test_capture_reviews_the_whole_stream_and_bounds_each_file(self):
        from test_transport_reader import image

        self.assertEqual(linux_tape.MAX_TAPE_FILE_BYTES, transport_reader.MAX_BYTES)
        budget = 2 * transport_reader.MAX_BYTES + 1
        self.assertGreater(linux_tape.capture_space_required(budget), budget)
        for action in ("preflight_tape_capture", "tape_capture"):
            request = {"max_bytes": str(budget), "device": "1234"}
            self.assertEqual(
                web.desktop_arguments(action, request), {"max_bytes": budget, "device": "1234"}
            )
        for invalid in (True, 10239, linux_tape.MAX_CAPTURE_BYTES + 1):
            with self.assertRaises(linux_tape.NativeTapeError):
                linux_tape.capture_space_required(invalid)
        original = self.base / "fixture"
        image(original)
        for over in (False, True):
            drive = MemoryDrive()
            drive.files = [p.read_bytes() for p in sorted((original / "tape").glob("*.tar"))]
            maximum = max(map(len, drive.files))
            if over:
                drive.files[1] += b"x" * maximum
            session = drive.factory("/dev/nst0")
            session.bind("DRIVE-A", "MEDIA-A")
            session.acquire()
            target = self.base.resolve() / ("oversize" if over else "within")
            limit = sum(map(len, drive.files))
            with mock.patch.object(linux_tape, "MAX_TAPE_FILE_BYTES", maximum):
                review = linux_tape.write_review(session, target, limit)
                if over:
                    with self.assertRaisesRegex(linux_tape.NativeTapeError, "tape file"):
                        linux_tape.capture(
                            session, target, limit, write_approval=review["approval"]
                        )
                    self.assertTrue((target / "tape/000000.mark.json").exists())
                    self.assertFalse((target / "tape/000001.mark.json").exists())
                    self.assertLessEqual((target / "tape/000001.tar").stat().st_size, maximum)
                else:
                    result = linux_tape.capture(
                        session, target, limit, write_approval=review["approval"]
                    )
                    self.assertEqual(result["state"], "CAPTURED")
                    self.assertEqual(result["captured_bytes"], limit)
                    self.assertEqual(
                        transport_reader.inspect_volume(target)["state"], "READBACK_VERIFIED"
                    )

    def test_native_capture_charges_bounded_sidecars_before_creating_output(self):
        target = self.base.resolve() / "capture-space"
        limit = 10240 * 1000
        usage = collections.namedtuple("usage", "total used free")
        with mock.patch(
            "archivist.linux_tape.shutil.disk_usage",
            return_value=usage(2 * limit, 0, limit + 65536),
        ):
            with self.assertRaisesRegex(linux_tape.NativeTapeError, "bounded sidecars"):
                linux_tape.write_review(mock.Mock(), target, limit)
        self.assertFalse(target.exists())

    def test_native_capture_rejects_incomplete_tar_file_before_marking_it(self):
        drive = MemoryDrive()
        drive.files = [bytearray(b"x" * 512)]
        session = drive.factory("/dev/nst0")
        session.bind("DRIVE-A", "MEDIA-A")
        session.acquire()
        output = self.base.resolve() / "capture-short"
        review = linux_tape.write_review(session, output, 100000)
        with self.assertRaisesRegex(linux_tape.NativeTapeError, "complete TAR record"):
            linux_tape.capture(session, output, 100000, write_approval=review["approval"])
        self.assertTrue((output / "tape/000000.tar").exists())
        self.assertFalse((output / "tape/000000.mark.json").exists())

    def test_logical_position_decodes_large_values_and_unknown_flags(self):
        session = object.__new__(linux_tape.LinuxTape)
        data = bytearray(32)
        data[0] = 0x8C
        data[4:8] = (2).to_bytes(4, "big")
        data[8:16] = (2**40 + 3).to_bytes(8, "big")
        data[16:24] = (2**32 + 4).to_bytes(8, "big")
        with mock.patch.object(session, "_command", return_value=bytes(data)) as command:
            report = session.logical_position()
        command.assert_called_once_with(bytes.fromhex("34060000000000000000"), 32)
        self.assertEqual(report["object"], 2**40 + 3)
        self.assertEqual(report["file"], 2**32 + 4)
        self.assertTrue(report["file_unknown"] and report["object_unknown"])
        with mock.patch.object(session, "_command", return_value=bytes(data[:-1])):
            with self.assertRaisesRegex(linux_tape.NativeTapeError, "Truncated"):
                session.logical_position()

    def test_unknown_driver_modes_and_automatic_write_defaults_are_refused(self):
        for options in ("unknown", "-1", "0x2", "0x1000", "0x2000", "0x8000"):
            value = observation()
            value["driver_options"] = options
            self.assertTrue(linux_tape.readiness(value, writing=True), options)
        for key, changed in (
            ("defined", None),
            ("block_bytes", 1024),
            ("density", 0x58),
            ("compression", 0),
            ("compression", 1),
        ):
            value = observation()
            value["driver_defaults"][key] = changed
            self.assertTrue(linux_tape.readiness(value, writing=True), (key, changed))
        value = observation()
        value["status"]["partition"] = 1
        self.assertTrue(linux_tape.readiness(value))


class NativeTransportWorkflowTests(Fixture):
    def prepare_image(self, capacity=10000000):
        self.file("Native café/file.txt", b"native tape fixture data " * 200)
        built = self.build()
        media = [
            {"id": "A", "path": str(self.base / "image"), "capacity": capacity, "reserve": 1000}
        ]
        args = {"bundles": [built["path"]], "media": media}
        review = self.app.call("preflight_transport_write", args)
        self.app.call("transport_write", {**args, "approval": review["approval"]})
        return media[0]["path"]

    def test_native_write_and_independent_capture_preserve_exact_tape_files(self):
        capacity = 8 * 10**21 + 1
        image = self.prepare_image(capacity)
        drive = MemoryDrive()
        args = {
            "image": image,
            "device": "/dev/nst0",
            "expected_drive_serial": "DRIVE-A",
            "expected_medium_serial": "MEDIA-A",
            "blank_medium": True,
            "experimental": True,
        }
        with Store(self.workspace) as store, mock.patch(
            "archivist.native_transport.linux_tape.LinuxTape", side_effect=drive.factory
        ):
            review = native_transport.preflight_write(store, **args)
            self.assertEqual(review["configured_native_capacity"], capacity)
            self.assertEqual(review["configured_reserve"], 1000)
            result = native_transport.write(store, approval=review["approval"], **args)
            self.assertEqual(result["state"], "NATIVE_TAPE_READBACK_VERIFIED")
            self.assertFalse(result["physical_tape_qualified"])
            self.assertLess(drive.events.index("filemark"), drive.events.index("rewind"))
            for position, data in enumerate(drive.files):
                self.assertEqual(
                    data, (Path(image) / "tape" / ("%06d.tar" % position)).read_bytes()
                )
            capture = {
                "device": "/dev/nst0",
                "expected_drive_serial": "DRIVE-A",
                "expected_medium_serial": "MEDIA-A",
                "output": str(self.base.resolve() / "captured"),
                "max_bytes": 10000000,
                "rewind": True,
                "experimental": True,
            }
            reviewed = native_transport.preflight_capture(store, **capture)
            recovered = native_transport.capture(store, approval=reviewed["approval"], **capture)
        self.assertEqual(recovered["state"], "NATIVE_CAPTURE_VERIFIED")
        self.assertEqual(recovered["volume"]["terminal_sha256"], result["terminal_sha256"])

    def test_short_native_write_has_no_automatic_rewind_retry_or_success(self):
        image = self.prepare_image()
        drive = MemoryDrive()
        drive.fail_at = 512
        args = {
            "image": image,
            "device": "/dev/nst0",
            "expected_drive_serial": "DRIVE-A",
            "expected_medium_serial": "MEDIA-A",
            "blank_medium": True,
            "experimental": True,
        }
        with Store(self.workspace) as store, mock.patch(
            "archivist.native_transport.linux_tape.LinuxTape", side_effect=drive.factory
        ):
            review = native_transport.preflight_write(store, **args)
            with self.assertRaises(Problem) as caught:
                native_transport.write(store, approval=review["approval"], **args)
        self.assertEqual(caught.exception.code, "NATIVE_UNCERTAIN")
        self.assertEqual(drive.events.count("write"), 1)
        self.assertNotIn("filemark", drive.events)
        self.assertNotIn("rewind", drive.events)
        self.assertIn("close-uncertain", drive.events)

    def test_interrupted_native_jobs_never_replay_or_touch_a_device_on_reconcile(self):
        journal = Journal(self.workspace)
        for action in ("tape_write", "tape_capture"):
            with self.subTest(action=action):
                row = journal.enqueue(
                    self.app,
                    action,
                    {
                        "device": "/dev/nst0",
                        "experimental": True,
                        # Model an already accepted reviewed intent, never an
                        # executable device authorization. Reconcile must refuse
                        # before inspecting or comparing it against live media.
                        "approval": "unexecuted-reviewed-fixture",
                    },
                )
                attempt = journal.claim(row["id"], "stopped-coordinator-fixture")
                self.assertIsNotNone(attempt)
                journal.recover()
                with mock.patch(
                    "archivist.native_transport.linux_tape.LinuxTape"
                ) as device, mock.patch(
                    "archivist.native_transport.call",
                    side_effect=AssertionError("Generic reconciliation must not probe a device"),
                ):
                    report = journal.reconcile(self.app, row["id"])
                    self.assertFalse(report["automatic_replay"])
                    self.assertFalse(report["may_retry"])
                    self.assertIn("newly reviewed", report["guidance"])
                    with self.assertRaises(Problem) as refused:
                        journal.resume(self.app, row["id"])
                    self.assertEqual(refused.exception.code, "JOB_REVIEW")
                device.assert_not_called()
                saved = journal.show(row["id"])
                self.assertEqual(saved["state"], "INTERRUPTED")
                self.assertEqual(saved["attempt_count"], 1)
                self.assertEqual(saved["attempts"][0]["state"], "INTERRUPTED")
                self.assertEqual(saved["arguments"], row["arguments"])
                self.assertEqual(saved["intent_digest"], row["intent_digest"])

    def test_matching_image_readback_remains_available_across_unrelated_history(self):
        image = self.prepare_image()
        with Store(self.workspace) as store, mock.patch(
            "archivist.native_transport.linux_tape.LinuxTape"
        ) as device:
            event = store.one("SELECT id FROM operations WHERE kind='transport_write'")["id"]
            store.db.executemany(
                "INSERT INTO operations(id,kind,state,created,updated,arguments,result)"
                " VALUES(?,'transport_read','COMPLETE','2099','2099','{}',?)",
                ((f"later-{n}", '{"volume":{"volume_id":"elsewhere"}}') for n in range(1001)),
            )
            store.commit()
            *_, match = native_transport._source(store, image, Progress())
            self.assertEqual(match, event)
            store.db.execute("UPDATE operations SET state='INTERRUPTED' WHERE id=?", (event,))
            with self.assertRaises(Problem) as caught:
                native_transport._source(store, image, Progress())
            self.assertEqual(caught.exception.code, "NATIVE_CONTENT_EVIDENCE")
        device.assert_not_called()

    def test_native_enablement_and_content_evidence_are_required_before_device_open(self):
        image = self.prepare_image()
        args = {
            "image": image,
            "device": "/dev/nst0",
            "expected_drive_serial": "DRIVE-A",
            "expected_medium_serial": "MEDIA-A",
            "blank_medium": True,
        }
        with Store(self.workspace) as store, mock.patch(
            "archivist.native_transport.linux_tape.LinuxTape"
        ) as device:
            with self.assertRaises(Problem) as caught:
                native_transport.preflight_write(store, **args)
            self.assertEqual(caught.exception.code, "NATIVE_OPT_IN")
            store.db.execute("DELETE FROM operations WHERE kind='transport_write'")
            store.commit()
            with self.assertRaises(Problem) as caught:
                native_transport.preflight_write(store, experimental=True, **args)
            self.assertEqual(caught.exception.code, "NATIVE_CONTENT_EVIDENCE")
        device.assert_not_called()
