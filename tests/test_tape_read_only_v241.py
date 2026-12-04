"""Tape access-mode and write-boundary regressions; no physical tape is opened."""

import errno
import os
import stat
import sys
import types
import unittest
from unittest import mock

from test_core import Fixture
from test_linux_tape import observation
from archivist import linux_tape


def model_session(*, writing=False, controls=False, active=True):
    session = object.__new__(linux_tape.LinuxTape)
    session.fd, session.check_cancel = 123, None
    session.writing, session.controls = writing, writing or controls
    session.active, session.uncertain = active, False
    session.reserved, session.locked = True, False
    session.bound = linux_tape._identity_fields(observation())
    session.position = 0
    session.fcntl = mock.Mock()
    return session


def path_models(node):
    device, sysfs = mock.MagicMock(), mock.MagicMock()
    device.is_absolute.return_value = True
    device.__str__.return_value = "/dev/nst0"
    device.name = "nst0"
    device.lstat.return_value = node
    sysfs.__truediv__.return_value = sysfs
    sysfs.read_text.return_value = "9:128\n"
    return device, sysfs


class TapeReadOnlyTests(Fixture):
    def test_inspection_and_capture_controls_request_read_only_descriptors(self):
        node = types.SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=1234, st_ino=55)
        device, sysfs = path_models(node)
        fcntl = mock.Mock()
        fcntl.LOCK_EX, fcntl.LOCK_NB = 2, 4
        for options, expected_mode in (
            ({}, os.O_RDONLY),
            ({"controls": True}, os.O_RDONLY),
            ({"writing": True}, os.O_RDWR),
        ):
            with self.subTest(options=options), mock.patch.dict(
                sys.modules, {"fcntl": fcntl}
            ), mock.patch.object(linux_tape, "abi_supported", return_value=True), mock.patch.object(
                linux_tape, "Path", side_effect=(device, sysfs)
            ), mock.patch.object(
                linux_tape.os, "major", return_value=9, create=True
            ), mock.patch.object(
                linux_tape.os, "minor", return_value=128, create=True
            ), mock.patch.object(
                linux_tape.os, "O_NONBLOCK", 0x800, create=True
            ), mock.patch.object(
                linux_tape.os, "open", return_value=123
            ) as opening, mock.patch.object(
                linux_tape.os, "fstat", return_value=node
            ), mock.patch.object(linux_tape.os, "close"):
                with linux_tape.LinuxTape("/dev/nst0", **options) as session:
                    self.assertEqual(session.writing, options.get("writing", False))
                    self.assertEqual(session.controls, any(options.values()))
                opening.assert_called_once()
                self.assertEqual(opening.call_args[0][1] & (os.O_WRONLY | os.O_RDWR), expected_mode)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Native Linux descriptor oracle")
    def test_capture_descriptor_cannot_write_even_if_application_gate_is_bypassed(self):
        # Native ordinary-file access-mode proof, not a kernel tape-emulator
        # claim. Device/sysfs identity is modeled; open/write enforcement is real.
        import fcntl

        original = b"original owned descriptor fixture"
        target = self.base / "descriptor-fixture"
        target.write_bytes(original)
        actual = target.stat()
        node = types.SimpleNamespace(
            st_mode=stat.S_IFCHR, st_rdev=actual.st_rdev, st_ino=actual.st_ino
        )
        device, sysfs = path_models(node)
        native_open = os.open

        def open_owned_fixture(path, flags):
            self.assertEqual(path, "/dev/nst0")
            return native_open(str(target), flags)

        with mock.patch.object(linux_tape, "Path", side_effect=(device, sysfs)), mock.patch.object(
            linux_tape.os, "major", return_value=9
        ), mock.patch.object(linux_tape.os, "minor", return_value=128), mock.patch.object(
            linux_tape.os, "open", side_effect=open_owned_fixture
        ):
            with linux_tape.LinuxTape("/dev/nst0", controls=True) as session:
                self.assertEqual(fcntl.fcntl(session.fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)
                with self.assertRaises(OSError) as caught:
                    os.write(session.fd, b"unauthorized")
                self.assertEqual(caught.exception.errno, errno.EBADF)
        self.assertEqual(target.read_bytes(), original)

    def test_read_and_capture_sessions_refuse_every_write_boundary_before_io(self):
        for controls in (False, True):
            for operation in ("begin", "payload", "filemark", "filemark-ioctl", "blank"):
                session = model_session(controls=controls)
                with self.subTest(controls=controls, operation=operation), mock.patch.object(
                    linux_tape.os, "write"
                ) as writing:
                    with self.assertRaises(linux_tape.NativeTapeError):
                        if operation == "begin":
                            session.active = False
                            session.begin_file()
                        elif operation == "payload":
                            session.write_record(b"x" * 512)
                        elif operation == "filemark":
                            session.filemark(512, "0" * 64)
                        elif operation == "filemark-ioctl":
                            session._motion(linux_tape.MTWEOF)
                        else:
                            session.active = False
                            session.prove_blank()
                    writing.assert_not_called()
                    session.fcntl.ioctl.assert_not_called()

    def test_lost_ownership_or_binding_refuses_payload_and_filemark(self):
        for field, value in (("reserved", False), ("bound", None), ("active", False)):
            for operation in ("payload", "filemark", "filemark-ioctl"):
                session = model_session(writing=True)
                setattr(session, field, value)
                with self.subTest(field=field, operation=operation), mock.patch.object(
                    linux_tape.os, "write"
                ) as writing:
                    with self.assertRaises(linux_tape.NativeTapeError):
                        if operation == "payload":
                            session.write_record(b"x" * 512)
                        elif operation == "filemark":
                            session.filemark(512, "0" * 64)
                        else:
                            session._motion(linux_tape.MTWEOF)
                    writing.assert_not_called()
                    session.fcntl.ioctl.assert_not_called()

    def test_inspection_session_cannot_reserve_or_move_tape(self):
        for operation in ("acquire", "reserve-command", "rewind", "eod", "door"):
            session = model_session()
            with self.subTest(operation=operation), self.assertRaises(linux_tape.NativeTapeError):
                if operation == "acquire":
                    session.acquire()
                elif operation == "reserve-command":
                    session._command(bytes([0x16, 0, 0, 0, 0, 0]))
                else:
                    session._motion(
                        {
                            "rewind": linux_tape.MTREW,
                            "eod": linux_tape.MTEOM,
                            "door": linux_tape.MTLOCK,
                        }[operation]
                    )
            session.fcntl.ioctl.assert_not_called()

    def test_capture_session_retains_only_permitted_owned_controls(self):
        session = model_session(controls=True, active=False)
        for operation in (
            linux_tape.MTREW,
            linux_tape.MTEOM,
            linux_tape.MTLOCK,
            linux_tape.MTUNLOCK,
        ):
            session._motion(operation)
        self.assertEqual(session.fcntl.ioctl.call_count, 4)
        with self.assertRaises(linux_tape.NativeTapeError):
            session._motion(linux_tape.MTWEOF)
        self.assertEqual(session.fcntl.ioctl.call_count, 4)

    def test_truthy_write_options_cannot_request_a_writable_descriptor(self):
        for options in ({"writing": "yes"}, {"writing": 1}, {"controls": "yes"}):
            with self.subTest(options=options), mock.patch.object(linux_tape.os, "open") as opening:
                with self.assertRaisesRegex(linux_tape.NativeTapeError, "explicit boolean"):
                    linux_tape.LinuxTape("/dev/nst0", **options)
                opening.assert_not_called()

    def test_denied_read_open_never_falls_back_to_write_access(self):
        node = types.SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=1234, st_ino=55)
        device, sysfs = path_models(node)
        with mock.patch.dict(sys.modules, {"fcntl": mock.Mock()}), mock.patch.object(
            linux_tape, "abi_supported", return_value=True
        ), mock.patch.object(linux_tape, "Path", side_effect=(device, sysfs)), mock.patch.object(
            linux_tape.os, "major", return_value=9, create=True
        ), mock.patch.object(
            linux_tape.os, "minor", return_value=128, create=True
        ), mock.patch.object(linux_tape.os, "O_NONBLOCK", 0x800, create=True), mock.patch.object(
            linux_tape.os, "open", side_effect=PermissionError("mode denied")
        ) as opening:
            with self.assertRaisesRegex(PermissionError, "mode denied"):
                linux_tape.LinuxTape("/dev/nst0", controls=True)
        opening.assert_called_once()
        self.assertEqual(opening.call_args[0][1] & (os.O_WRONLY | os.O_RDWR), os.O_RDONLY)
